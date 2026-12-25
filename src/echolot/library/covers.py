"""Covers from your lists: a library file carries its song's cover, not the one its uploader embedded.

The first that applies (Covers.of):
1. A SoundCloud song's artwork.
2. Its own release on Spotify (own_release). With covers as listed, the list's release when that is the artist's
   own single or album.
3. A Spotify song's list release when it is its artist's own.
4. Its own release on Deezer by ISRC: a single or EP, an album only where Spotify knows no release of the ISRC
   (Deezer calls a best-of an album).
5. A Discover song: the picture Search showed.
6. The list's release on Spotify, or for another service's song the first release of its ISRC there.
7. A YouTube song's video picture, squared.
8. None: the file keeps its own.
"""

import datetime
import http.client
import json
import logging
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.request import Request, urlopen

import numpy as np

from echolot.library import discover, rules, tagging
from echolot.services import deezer, spotify
from echolot.services import soundcloud as sc_api

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
RELEASES = 50  # releases one search fetches, a hit has dozens on compilations
OWN_YEARS = 2  # a single or album this much after the first release is a re-release
NAMES_LENGTH = 3  # s: a release found by names must be this close in length
SINGLE_TRACKS = 6  # Spotify calls some albums singles, real singles and EPs have up to 6 tracks
# what a release adds to a song's title (" - Remastered 2011", " - Single Version", "(2011 Remaster)")
_ADDED = re.compile(
    r"\s+-\s+(?:[^-]*\b(?:remaster(?:ed)?|from|mono|stereo|single version|album version)\b[^-]*|\d{4})$"
    r"|\s*[\(\[][^\)\]]*\bremaster(?:ed)?\b[^\)\]]*[\)\]]",
    re.I,
)
COVER = 1000  # px a Deezer cover is fetched at
VIDEO = re.compile(r"[\w-]{11}")
# Spotify's 640 px and SoundCloud's 500 px addresses, and those of the upload
ORIGINALS = (("ab67616d0000b273", "ab67616d000082c1"), ("-t500x500.", "-original."))
MAX_PICTURE = 6 << 20  # bytes: a larger original (a print scan) is not fetched
SAME_PICTURE = 4  # mean difference (0-255) of 16x16 grey pixels up to which two pictures are the same
SEARCHED = ("spotify", "youtube", "deezer", "discover")  # services whose releases are looked up
NO_RELEASE = {"id": "", "name": "", "image": ""}  # listed_kind without an own release
DEEZER_KINDS = {"single": "single", "ep": "single", "album": "album"}  # Deezer record types as Spotify's


def journal(data: Path) -> Path:
    return data / "cover-backups" / "done.txt"


def note_done(data: Path, rel: str) -> None:
    """So the covers job leaves the file out."""
    path = journal(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(rel + "\n")


def forget_done(data: Path, rel: str) -> None:
    """So the next run does a file filed without a cover at the path of a done one."""
    path = journal(data)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if rel in lines:  # a line a run appends meanwhile may be lost, that file is only done again
        path.write_text("".join(f"{line}\n" for line in lines if line != rel), encoding="utf-8")


def download(url: str) -> bytes:
    try:
        with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            return r.read()
    except http.client.HTTPException as e:  # cut off, callers expect OSError
        raise OSError(f"{url}: {e!r}") from e


def largest(url: str) -> bytes:
    """The uploaded original where Spotify or SoundCloud keep one, else the picture at `url`."""
    for small, big in ORIGINALS:
        if small in url:
            try:
                jpg = download(url.replace(small, big))
            except OSError:
                break
            if jpg[:3] == b"\xff\xd8\xff" and len(jpg) <= MAX_PICTURE:
                return jpg
            break
    return download(url)


def width(picture: bytes) -> int:
    if picture[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(picture[16:20])
    i = 2
    while picture[:2] == b"\xff\xd8" and i + 9 <= len(picture) and picture[i] == 0xFF:
        marker = picture[i + 1]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # a frame header: height, width
            return int.from_bytes(picture[i + 7 : i + 9])
        i += 2 + int.from_bytes(picture[i + 2 : i + 4])
    return 0


def _grey(picture: bytes) -> np.ndarray | None:
    cmd = ["ffmpeg", "-v", "error", "-i", "-", "-vf", "scale=16:16:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, input=picture, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return np.frombuffer(out.stdout, np.uint8).astype(int) if out.returncode == 0 and len(out.stdout) == 256 else None


def keeps(old: bytes | None, new: bytes) -> bool:
    """Whether `old` stays: the same picture, larger."""
    if not old or width(old) <= width(new):
        return False
    a, b = _grey(old), _grey(new)
    return a is not None and b is not None and float(np.abs(a - b).mean()) <= SAME_PICTURE


class Covers:
    """Finds covers, fetching each album and picture once. `resting`: Spotify asks to wait."""

    def __init__(self, con: sqlite3.Connection, run: "Run", resting: bool = False) -> None:
        self.con = con
        self.as_listed = tagging.as_listed(con)
        self.cache: dict[str, bytes | None] = {}
        self.found: dict[str, dict] = {}  # Spotify id -> track from the last song's searches
        self.token = sc_api.any_token(con, run.vault)
        try:
            self.sp: spotify.Spotify | None = None if resting else spotify.Spotify(con, run.vault)
        except spotify.SpotifyError:
            self.sp = None

    def of(self, song: sqlite3.Row | dict) -> bytes | None:
        """By the module's rule, None if it has none."""
        key = song["key"]
        service, _, sid = key.partition(":")
        if service == "soundcloud":
            return self._fetch(key, sc_api.artwork(self.token, sid)) if self.token else None
        if service not in SEARCHED:
            return None
        if service == "discover" and (album := self.chosen(song)):
            return self._fetch(album["album_id"], album["image"])
        hits: list[dict] = []
        listed: dict = {}
        if self.sp:
            own, hits = self.release(song)
            if own and not (self.as_listed and own["listed"] == "own"):
                return self._fetch(own["album_id"], own["image"])
            listed = (self.track(sid).get("album") or {}) if service == "spotify" else {}
            if listed and (own or listed_kind(listed, song, NO_RELEASE) == "own"):
                return self._album(listed, sid)
        else:
            kept = self.con.execute("SELECT album_id, image FROM song_releases WHERE song_key = ?", (key,)).fetchone()
            if kept:
                return self._fetch(kept[0], kept[1])
        if found := self.on_deezer(song, listed, albums=not hits):
            return self._fetch(found["album_id"], found["image"])
        if service == "discover" and (url := self._discovered(sid)):
            return self._fetch(key, url)
        if album := listed or (self.track(hits[0]["id"]).get("album") or {} if hits else {}):
            return self._album(album, sid)
        if service == "youtube" and VIDEO.fullmatch(sid):
            if key not in self.cache:
                self.cache[key] = thumbnail(sid)
            return self.cache[key]
        return None

    def on_deezer(self, song: sqlite3.Row | dict, listed: dict, albums: bool) -> dict | None:
        """Its release on Deezer by ISRC, stored as its own, unless OWN_YEARS after the list's or the list's release
        by name (Spotify has that picture). albums: an album counts too. `listed`: the list's Spotify release."""
        field = dict(song)
        found = deezer.by_isrc(field["isrc"]) if field.get("isrc") else None
        track, named = pick([as_track(found)], field) if found else (None, False)
        if track is None or (named and listed) or (found["album"].get("record_type") == "album" and not albums):
            return None
        if _year(track["album"]) - _year({"release_date": field.get("released")}) > OWN_YEARS:
            return None
        return store(self.con, field["key"], track, "deezer", "other" if listed else None)

    def release(self, song: sqlite3.Row) -> tuple[dict | None, list[dict]]:
        """(Its own release as stored in song_releases, or None for the list's, and the ISRC search's tracks.)"""
        assert self.sp is not None
        hits: list[dict] = []
        self.found = {}
        if song["isrc"]:
            time.sleep(0.25)  # gently: thousands of songs
            hits = self._seen(self.sp.search(f"isrc:{song['isrc']}", RELEASES))
        track, listed = pick(hits, song)
        how = "isrc"
        if track is None and not listed and (q := by_names(song)):
            time.sleep(0.25)
            track, how = own_release(self._seen(self.sp.search(q, RELEASES)), song, names=True), "names"
        kind, shown = ("same", None) if listed and track is not None else self.listed(song, track)
        return store(self.con, song["key"], track, how, kind, shown), hits

    def listed(self, song: sqlite3.Row, own: dict | None) -> tuple[str | None, str | None]:
        """listed_kind of a Spotify song's list release beside `own`, and its cover where that is "own"."""
        service, _, sid = song["key"].partition(":")
        if own is None or service != "spotify":
            return None, None
        if own.get("id") == sid:
            return "same", None
        album = own["album"]
        mine = {"id": album["id"], "name": album.get("name") or "", "image": _image(album)}
        theirs = self.track(sid).get("album") or {}
        kind = listed_kind(theirs, song, mine)
        return kind, (_image(theirs) or None) if kind == "own" else None

    def track(self, sid: str) -> dict:
        """From the song's search, else asked."""
        assert self.sp is not None
        if sid not in self.found:
            time.sleep(0.25)
            self.found[sid] = self.sp.track(sid)
        return self.found[sid]

    def _seen(self, tracks: list[dict]) -> list[dict]:
        """Remembers a search's whole tracks."""
        self.found.update({t["id"]: t for t in tracks if t and t.get("id") and "album" in t and "artists" in t})
        return tracks

    def chosen(self, song: sqlite3.Row | dict) -> dict | None:
        """The release a download was chosen on (an album's page), stored as the song's own."""
        row = self.con.execute("SELECT data FROM discover_songs WHERE id = ?", (f"ex-{song['key'][9:]}",)).fetchone()
        r = (json.loads(row[0]).get("release") if row else None) or {}
        if not r.get("cover") or not r.get("title"):
            return None
        album = {"id": f"deezer:{r['id']}", "name": r["title"], "release_date": r["released"]}
        album |= {"total_tracks": r["tracks"], "images": [{"url": deezer.sized(r["cover"], COVER)}]}
        track = {"album": album, "track_number": r["track"], "disc_number": r["disc"]}
        return store(self.con, song["key"], track, "chosen")

    def _discovered(self, sid: str) -> str | None:
        row = self.con.execute("SELECT data FROM discover_songs WHERE id = ?", (f"ex-{sid}",)).fetchone()
        url = json.loads(row[0]).get("cover") if row else None
        return url.replace("250x250", "1000x1000").replace("-t300x300.", "-t500x500.") if url else None

    def _fetch(self, key: str, url: str | None) -> bytes | None:
        if key not in self.cache:
            self.cache[key] = largest(url) if url else None
        return self.cache[key]

    def _album(self, album: dict, sid: str) -> bytes | None:
        images = album.get("images") or []
        return self._fetch(album.get("id") or sid, images[0]["url"] if images else None)


def own_release(tracks: list[dict], song: sqlite3.Row | dict, names: bool = False) -> dict | None:
    return pick(tracks, song, names)[0]


def pick(tracks: list[dict], song: sqlite3.Row | dict, names: bool = False) -> tuple[dict | None, bool]:
    """(The track of the song's own release, whether the list's release is it). tracks: of its ISRC, or found by
    `names`. A single, else album, by its artist and within OWN_YEARS of the first, the earliest, but the list's
    release if of that kind. (None, False) with only compilations or late releases."""
    field = dict(song)
    artists = _artists(field)
    isrc, core, length = (field.get("isrc") or "").upper(), _core(field.get("title")), field.get("length") or 0

    def same_song(t: dict) -> bool:
        if not names:
            return ((t.get("external_ids") or {}).get("isrc") or "").upper() == isrc
        by = {rules.fold(a.get("name")) for a in t.get("artists") or []}
        return (
            bool(by)
            and by <= artists
            and rules.feat_keys(t.get("name")) <= {rules.artist_key(a) for a in artists}
            and _core(t.get("name")) == core
            and rules.same_feat(t.get("name"), field.get("title"))
            and bool(length)
            and abs((t.get("duration_ms") or 0) / 1000 - length) <= NAMES_LENGTH
        )

    same = [t for t in tracks if (t.get("album") or {}).get("images") and same_song(t)]
    if not same:
        return None, False
    first = min(_year(t["album"]) for t in same)

    def kind(album: dict) -> int:  # 0 single, 1 album, 2 neither
        own = artists & {rules.fold(a.get("name")) for a in album.get("artists") or []}
        if not own or _year(album) - first > OWN_YEARS:
            return 2
        typ = album.get("album_type") or ""
        if typ == "single" and (album.get("total_tracks") or 0) > SINGLE_TRACKS:
            typ = "album"
        return {"single": 0, "album": 1}.get(typ, 2)

    best = min(kind(t["album"]) for t in same)
    if best == 2:
        return None, False
    own = [t for t in same if kind(t["album"]) == best]
    listed = rules.fold(field.get("album"))
    if found := next((t for t in own if listed and rules.fold(t["album"].get("name")) == listed), None):
        return found, True
    earliest = min(own, key=lambda t: _year(t["album"]))
    if best == 1 and _year({"release_date": field.get("released")}) < _year(earliest["album"]):
        return None, True  # the album came first (the search shows one release of several)
    return earliest, False


def _artists(field: dict) -> set[str]:
    """Folded names, splitting a Discover song's "VIZE, Joker Bra & Leony"."""
    listed = json.loads(field.get("artists") or "[]")
    parts = [] if listed else discover.ARTISTS.split(field.get("artist") or "")
    return {rules.fold(a) for a in [field.get("artist"), *listed, *parts] if a}


def as_track(t: dict) -> dict:
    """A Deezer song as a Spotify track, for pick and store. A compilation is neither single nor album."""
    a, credits = t.get("album") or {}, t.get("contributors") or [t.get("artist") or {}]
    cover = a.get("cover_xl") or a.get("cover_big")
    album = {"id": f"deezer:{a.get('id')}", "name": a.get("title") or "", "release_date": a.get("release_date")}
    album |= {"album_type": DEEZER_KINDS.get(a.get("record_type")), "total_tracks": a.get("nb_tracks")}
    album |= {"artists": [a.get("artist") or {}], "images": [{"url": cover}] if cover else []}
    track = {"id": str(t.get("id")), "name": t.get("title") or "", "artists": credits, "album": album}
    track |= {"external_ids": {"isrc": t.get("isrc") or ""}, "duration_ms": (t.get("duration") or 0) * 1000}
    return track | {"track_number": t.get("track_position"), "disc_number": t.get("disk_number")}


def by_names(song: sqlite3.Row | dict) -> str:
    """The Spotify search by names, '' without a length to compare."""
    field = dict(song)
    title = _ADDED.sub("", field.get("title") or "").strip()
    return f"track:{title} artist:{field.get('artist')}" if title and field.get("length") else ""


def _core(title: str | None) -> str:
    return rules.title_key(_ADDED.sub("", title or "").strip())


def store(
    con: sqlite3.Connection, key: str, track: dict | None, how: str, listed: str | None = None, shown: str | None = None
) -> dict | None:
    """Stores a song's own release in song_releases (track None: deletes it)."""
    with con:
        if track is None:
            con.execute("DELETE FROM song_releases WHERE song_key = ?", (key,))
            return None
        album, facts = track["album"], spotify.release_facts(track)
        row = {"song_key": key, "album_id": album["id"], "album": album.get("name") or "", **facts}
        row |= {"image": album["images"][0]["url"], "how": how, "checked": datetime.date.today().isoformat()}
        row |= {"listed": listed, "listed_image": shown}
        con.execute(
            f"INSERT OR REPLACE INTO song_releases ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            tuple(row.values()),
        )
        return row


def thumbnail(video: str) -> bytes | None:
    for name, crop in (
        ("maxresdefault", "ih:ih"),
        ("hqdefault", "270:270:105:45"),
    ):  # hqdefault is 4:3 with the 16:9 picture inside
        try:
            jpg = download(f"https://i.ytimg.com/vi/{video}/{name}.jpg")
        except OSError:
            continue
        cmd = ["ffmpeg", "-v", "error", "-f", "jpeg_pipe", "-i", "-", "-vf", f"crop={crop}", "-q:v", "2"]
        try:
            out = subprocess.run(
                [*cmd, "-f", "image2pipe", "-c:v", "mjpeg", "-"], input=jpg, capture_output=True, timeout=30
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return out.stdout if out.returncode == 0 and out.stdout[:3] == b"\xff\xd8\xff" else None
    return None


def listed_kind(album: dict, song: sqlite3.Row | dict, own: dict) -> str:
    """same (also a per-market copy: same name and picture), own (its artist's single or album, any year) or other
    (never used)."""
    if album.get("id") == own["id"]:
        return "same"
    artists = _artists(dict(song))
    by = {rules.fold(a.get("name")) for a in album.get("artists") or []}
    if album.get("album_type") not in ("single", "album") or not artists & by:
        return "other"
    image = _image(album)
    named = rules.title_key(album.get("name")) == rules.title_key(own["name"])
    return "same" if named and image and own["image"] and same_picture(image, own["image"]) else "own"


def _image(album: dict) -> str:
    return ((album.get("images") or [{}])[0] or {}).get("url") or ""


def same_picture(a: str, b: str) -> bool:
    small = [url.replace("ab67616d0000b273", "ab67616d00004851") for url in (a, b)]
    try:
        x, y = (_grey(download(url)) for url in small)
    except OSError:
        return False
    return x is not None and y is not None and float(np.abs(x - y).mean()) <= SAME_PICTURE


def _year(album: dict) -> float:
    """In years, unknown: inf."""
    parts = (album.get("release_date") or "").split("-")
    try:
        year = int(parts[0])
    except ValueError:
        return float("inf")
    month = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
    day = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
    return year + (month - 1) / 12 + (day - 1) / 365


BATCH = 50  # Spotify's limit of tracks per request


def fill_listed(con: sqlite3.Connection, covers: Covers) -> int:
    """Fills song_releases.listed and listed_image where unknown. Returns how many were asked about."""
    if covers.sp is None:
        return 0
    sql = (
        "SELECT r.song_key, r.album_id, r.album, r.image, s.artist, s.artists FROM song_releases r JOIN songs s "
        "ON s.key = r.song_key WHERE (r.listed IS NULL OR (r.listed = 'own' AND r.listed_image IS NULL)) "
        "AND r.song_key LIKE 'spotify:%'"
    )
    rows = con.execute(sql).fetchall()
    for n in range(0, len(rows), BATCH):
        part = {r["song_key"].removeprefix("spotify:"): r for r in rows[n : n + BATCH]}
        kinds = []
        for t in covers.sp.get(f"/tracks?ids={','.join(part)}").get("tracks") or []:
            if t and (r := part.get(t.get("id"))) is not None:
                own, theirs = {"id": r["album_id"], "name": r["album"], "image": r["image"]}, t.get("album") or {}
                kind = listed_kind(theirs, r, own)
                kinds.append((kind, (_image(theirs) or None) if kind == "own" else None, r["song_key"]))
        with con:
            con.executemany("UPDATE song_releases SET listed = ?, listed_image = ? WHERE song_key = ?", kinds)
    return len(rows)
