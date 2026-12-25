"""The YouTube playlists job: followed playlists and Liked Music through YouTube Music and yt-dlp, songs named as
on
Spotify where it has them."""

import hashlib
import json
import logging
import re
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs import availability
from echolot.jobs.lists import last_read, read_lists, store, store_song, unchanged
from echolot.library import catalog, filing, rules, spotify_links, tagging, takes
from echolot.library.titles import VERSION, plain_title, versions_in
from echolot.services import spotify, ytdlp
from echolot.services import youtube as youtube_api
from echolot.settings import sources
from echolot.settings.sources import Source, default_title

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)


def run(run: "Run") -> str:
    """YouTube reports no changes, so every list is read."""
    ydl = ytdlp.YtDlp(run.data / "ytdlp")

    def read(con: sqlite3.Connection, sp: spotify.Spotify | None, s: Source) -> bool:
        return _fetch_youtube_list(run, con, ydl, sp, s)

    return read_lists(run, "youtube", youtube_api.YouTubeError, read)


def _fetch_youtube_list(
    run: "Run", con: sqlite3.Connection, ydl: ytdlp.YtDlp, sp: spotify.Spotify | None, s: Source
) -> bool:
    """True if songs or states changed. Dead videos stay until known unplayable, songs leave once two reads agree."""
    data, login = _youtube_read(run, con, s)
    order = ydl.video_ids(s.url, run.stop) if not login else None  # yt-dlp has no login
    if order is None and not login:
        raise youtube_api.YouTubeError("yt-dlp could not list it")
    order = data["listed"] if order is None else order
    playing = {t["id"]: t for t in data["songs"]}
    ids = list(dict.fromkeys(order + list(playing)))  # keeps YouTube Music's songs yt-dlp misses
    stored = {r[0] for r in last_read(con, s.key)}
    if not ids and stored:
        raise youtube_api.YouTubeError("no songs listed although it had some")
    snapshot = hashlib.sha1(f"{' '.join(ids)}|{' '.join(sorted(playing))}".encode()).hexdigest()[:16]
    likes = s.name in sources.LIKES
    title, cover = (default_title(s), youtube_api.LIKES_IMAGE) if likes else (data["title"], data["image"])
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    retry = set()  # songs without Spotify names, looked up again when LOOKUP changes
    if db.get_meta(con, f"youtube_lookup:{s.key}") != LOOKUP:
        sql = "SELECT key FROM songs WHERE key IN (SELECT value FROM json_each(?)) AND isrc IS NULL"
        retry = {r[0] for r in con.execute(sql, (json.dumps(sorted(stored)),))}
    waiting = con.execute("SELECT 1 FROM list_held WHERE list_key = ? AND why = ?", (s.key, takes.WAIT)).fetchone()
    if row and row["fetched"] and row["snapshot"] == snapshot and not retry and not waiting:
        with con:
            con.execute("DELETE FROM meta WHERE key = ?", (GONE + s.key,))  # the songs a read lacked are back
            unchanged(con, s.key, s.title or title, cover, data.get("author"))
        return False
    known = {r[0] for r in con.execute("SELECT key FROM songs WHERE service = 'youtube'")}
    resting = False  # Spotify asked to wait: the rest keep YouTube's names until the next read
    named = False
    for vid, t in playing.items():
        key = f"youtube:{vid}"
        if (key not in known or key in retry) and not run.stop.is_set():
            try:
                meta = _youtube_song(None if resting else sp, t)
            except spotify.SpotifyResting as e:
                log.info("spotify lookups of %s: %s", s.key, e)
                resting, meta = True, _youtube_song(None, t)
            if key in retry and not meta.get("isrc"):
                continue
            old = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
            with con:
                if store_song(con, key, "youtube", **meta):
                    known.add(key)
                    named = True
                if meta.get("isrc"):
                    takes.mark(con, [("release", key)])  # Spotify has it: a song
            if key in known and (meta.get("spotify") or {}).get("id"):
                spotify_links.keep(con, key, meta["spotify"], "names")  # refresh checks whether it plays here
            if old is not None and old["file"]:
                _rename_file(con, run, old, meta)
    if run.stop.is_set():
        raise youtube_api.YouTubeError("stopped while reading")
    with con:
        if not resting:
            db.set_meta(con, f"youtube_lookup:{s.key}", LOOKUP)
        sql = (
            "INSERT INTO song_uploads (song_key, video_title) VALUES (?, ?) "
            "ON CONFLICT (song_key) DO UPDATE SET video_title = excluded.video_title"
        )
        titles = [(f"youtube:{vid}", t["title"]) for vid, t in playing.items()]
        con.executemany(sql, [(k, title) for k, title in titles if k in known])
    keys = [f"youtube:{vid}" for vid in ids]
    if not _gone_twice(con, s.key, stored - set(keys), len(stored)):
        return False
    takes.judge(con, s.key, [k for k in keys if k in known], {f"youtube:{vid}": t for vid, t in playing.items()})
    sql = "SELECT song_key, state FROM availability WHERE song_key LIKE 'youtube:%'"
    unplayable = {k for k, state in con.execute(sql) if state in availability.UNPLAYABLE}
    states: dict[str, tuple[str, str | None]] = {}
    for vid in ids:
        key = f"youtube:{vid}"
        if vid in playing:
            states[key] = ("available", None)
        elif key in known and key not in unplayable and (found := youtube_api.state(vid)):
            states[key] = found  # a never-playing song has no names
    taken = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    before = con.execute(taken, (s.key,)).fetchall()
    store(con, s, keys, title, cover, snapshot, data.get("author"))
    availability.apply(con, states)
    after = con.execute(taken, (s.key,)).fetchall()
    return named or before != after or not (row and row["fetched"] and row["snapshot"] == snapshot)


GONE = "youtube_gone:"  # meta GONE<list key>: hash of the songs the last read lacked
DROP = "list_drop:"  # meta DROP<list key>: JSON [before, after, when] of the last big drop
BIG_DROP = 10, 0.2  # (songs, share of the list) for the card to tell


def _gone_twice(con: sqlite3.Connection, key: str, gone: set[str], had: int) -> bool:
    """Drop songs only once two reads lack them: YouTube Music sometimes hands out part of a list (300 of 413) or
    drops
    a song for an hour. A big drop is kept for the list's card."""
    mark = hashlib.sha1(" ".join(sorted(gone)).encode()).hexdigest()[:16]
    with con:
        if gone and db.get_meta(con, GONE + key) != mark:
            db.set_meta(con, GONE + key, mark)
            log.info("%s: %d songs gone, kept until the next read agrees", key, len(gone))
            return False
        con.execute("DELETE FROM meta WHERE key = ?", (GONE + key,))
        if len(gone) >= BIG_DROP[0] and len(gone) >= BIG_DROP[1] * had:
            when = db.now()
            db.set_meta(con, DROP + key, json.dumps([had, had - len(gone), when]))
    return True


def _youtube_read(run: "Run", con: sqlite3.Connection, s: Source) -> tuple[dict[str, Any], bool]:
    """(list, whether it took a login): as nobody if possible, else the oldest follower's (Liked Music: its
    user's)."""
    pid = youtube_api.playlist_id(s.url) or ""
    likes = s.name in sources.LIKES
    if not likes:
        try:
            return youtube_api.playlist(pid), False
        except youtube_api.YouTubeError:
            pass  # private or no answer: a login may read it
    users = [s.user_id] if likes else sources.followers(con, s.key)
    logins = [login for uid in users if uid is not None and (login := youtube_api.login_of(con, run.vault, uid))]
    if not logins:
        why = "" if likes else "not readable as nobody (private, deleted or no answer) and "
        raise youtube_api.YouTubeError(f"{why}no YouTube Music login of who syncs it")
    for login in logins[:-1]:
        try:
            return youtube_api.playlist(pid, login), True
        except youtube_api.YouTubeError:
            continue
    return youtube_api.playlist(pid, logins[-1]), True


LOOKUP = "4"  # version of _on_spotify: a new one retries the songs not found


def _rename_file(con: sqlite3.Connection, run: "Run", old: sqlite3.Row, meta: dict[str, Any]) -> None:
    """A YouTube song found on Spotify: its file takes the new names, or is linked like a Review decision when the
    length
    no longer fits (a video cut from the release)."""
    if con.execute("SELECT 1 FROM songs WHERE file = ? AND key != ?", (old["file"], old["key"])).fetchone():
        return
    entry = catalog.entry(con, old["file"])
    if entry is not None and (run.paths.tracks / entry.path).is_file():
        dest = filing.rename(con, run.paths, entry, meta["artist"], meta["title"], "named as on Spotify")
        rel = dest.relative_to(run.paths.tracks).as_posix()
        cut = not rules.same_length(entry.duration, meta["length"])
        link = json.dumps([meta["artist"], meta["title"], entry.duration]) if cut else None
        with con:
            con.execute("UPDATE songs SET file = ?, link = coalesce(?, link) WHERE key = ?", (rel, link, old["key"]))
        try:
            with filing.LOCK:
                if tags := tagging.for_file(con, rel, dest, old["key"]):
                    tagging.write(dest, tags)
        except Exception as e:  # unreadable by mutagen: renamed all the same
            log.warning("tags of %s not written: %s", dest, e)


def _youtube_song(sp: spotify.Spotify | None, t: dict[str, Any]) -> dict[str, Any]:
    """YouTube Music's names without video decoration (uploads: _upload_names), then Spotify's with ISRC, album,
    length."""
    if t["kind"] == "ugc":
        artists, title = _upload_names((t["artists"] or [""])[0], t["title"])
    else:
        artists, title = t["artists"], plain_title(t["title"])
        head, *rest = PARTS.split(title)
        if rest and rules.artist_keys(head) & {rules.artist_key(a) for a in artists}:
            title = " - ".join(rest)  # a video's "Artist - Title (Official Video)"
    artist = artists[0] if artists else ""
    meta = {"artist": artist, "title": title, "album": t["album"], "length": t["length"], "isrc": None}
    meta |= {"artists": json.dumps(artists), "url": youtube_api.watch_url(t["id"])}
    if sp is None or not artist or not title:
        return meta
    try:
        hit = _on_spotify(sp, t, artists, title)
    except spotify.SpotifyResting:
        raise
    except spotify.SpotifyError as e:
        log.info("spotify lookup of %s - %s: %s", artist, title, e)
        return meta
    if hit is None:
        return meta
    names = [a["name"] for a in hit.get("artists") or [] if a.get("name")]
    album = (hit.get("album") or {}).get("name") or t["album"]
    found = {"artist": names[0], "title": hit["name"], "album": album, "length": hit["duration_ms"] / 1000}
    found |= {"artists": json.dumps(names), "isrc": (hit.get("external_ids") or {}).get("isrc")}
    return meta | found | spotify.release_facts(hit) | {"spotify": hit}  # the track: spotify_links


PARTS = re.compile(r"\s+[-–—|]\s+(?![^\(\[]*[\)\]])")  # "Artist - Title": a spaced dash outside brackets


def _upload_names(channel: str, video_title: str) -> tuple[list[str], str]:
    """ "Artist - Title", also hyphenated names ("D-Block & S-Te-Fan - Supernova") and "Label 003 - Artist - Title"
    (last
    two parts unless the last is a version). Else the channel."""
    parts = PARTS.split(plain_title(video_title))
    if len(parts) > 2 and not VERSION.search(rules.fold(parts[-1])):
        parts = parts[-2:]
    if len(parts) < 2:
        parts = [channel.removesuffix(" - Topic"), parts[0]]
    artists = [a for a in ytdlp.ARTISTS.split(parts[0]) if a] or [channel]
    title = " - ".join(parts[1:])
    return [rules.tidy_name(a) for a in artists], rules.tidy_name(title)


def _on_spotify(sp: spotify.Spotify, t: dict[str, Any], artists: list[str], title: str) -> dict[str, Any] | None:
    """Spotify's track: by artist and title, then video words, then without featured artists. It must match the
    video's
    length: 5 s for an upload, an official video up to a minute longer or shorter (NCS videos are edits)."""
    queries = [f"track:{plain_title(title)} artist:{artists[0]}", _words(t["title"])]
    if len(parts := PARTS.split(plain_title(t["title"]))) > 2:
        queries.append(_words(" ".join(parts[-2:])))
    # Spotify search finds podcasts with "(feat. X)" ("Warriyo Mortals feat Laura Brehm")
    queries += [f"{artists[0]} {rules.search_title(title)}", _words(rules.search_title(plain_title(t["title"])))]
    words = rules.title_key(" ".join([*t["artists"], t["title"]]))
    for q in dict.fromkeys(q for q in queries if q):
        time.sleep(0.25)  # gently: a new list asks per song
        for hit in sp.search(q):
            longer = t["length"] - (hit.get("duration_ms") or 0) / 1000
            limit = {"atv": (-3, 3), "omv": (-60, 60)}.get(t["kind"], (-5, 5))
            fits = not t["length"] or limit[0] <= longer <= limit[1]
            if hit.get("artists") and hit.get("name") and fits and _same_song(hit, artists, title, words):
                return hit
    return None


def _words(text: str) -> str:
    """A video title's words without decoration."""
    return " ".join(re.findall(r"[\w']+", plain_title(text)))


def _same_song(track: dict[str, Any], artists: list[str], title: str, words: str) -> bool:
    """An artist and the title in common (rules.title_key), or first artist and title both in `words`. A version
    the video
    names must be in the track's title too."""
    theirs = [a.get("name") or "" for a in track["artists"]]
    name = rules.title_key(rules.release_title(track["name"]))
    if any(v not in name.split() for v in VERSION.findall(words)) or versions_in(title) - set(name.split()):
        return False
    ours = {rules.artist_key(a) for a in artists} - {""}
    if name == rules.title_key(rules.release_title(title)) and {rules.artist_key(a) for a in theirs} & ours:
        return True
    first = rules.title_key(theirs[0])
    return bool(name and first) and f" {first} " in f" {words} " and f" {name} " in f" {words} "
