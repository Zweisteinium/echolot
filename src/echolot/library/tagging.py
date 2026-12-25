"""A library file's tags come from its song, never its uploader: artists, title, the album (release_of; else
the file keeps its own), the song's pages (SOURCE) and where it came from (DOWNLOAD). The comment, cover and
other fields stay, but what the File tags setting cleans (library/cleaning)."""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echolot.library import audio, cleaning, originals, rules
from echolot.settings import options

SOURCES = {"soulseek": "Soulseek", "youtube": "YouTube", "soundcloud": "SoundCloud", "manual": "by hand"}
SOURCES["soundcloud-search"] = "SoundCloud"
SOURCES["mitschnitt"] = "Mitschnitt"
OLD_PAGE = re.compile(r"YouTube ([\w-]{11})")  # how an older pipeline noted a YouTube download
# where yt-dlp notes the page it downloaded
PAGE_FIELDS = {"vorbis": ["purl", "comment", "description"], "mp4": ["\xa9cmt"], "id3": ["COMM", "TXXX:purl"]}
LINK = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+|soundcloud\.com/[^\s\"']+)"
)
# release decoration in a SoundCloud title (version words stay)
_DECOR = r"free\s*(?:dl|d/l|download)|out\s*now|premiere|lyrics?(?:\s+video)?|visuali[sz]er|hq|hd|4k(?:\s+upgrade)?"
_OFFICIAL = r"official(?:\s+(?:music\s+)?(?:video|audio|visuali[sz]er))?"
_VERSION = r"(?:remix|edit|mix|vip|version|rework|bootleg|flip|live)\b"
JUNK = [
    rf"\s*[\(\[]\s*(?:{_DECOR}|{_OFFICIAL})\s*[\)\]]",
    rf"\s*\[\s*(?!{_VERSION})[A-Za-z]{{2,10}}\s?-?\d{{2,5}}\s*\]",  # catalogue numbers: [HAK003]
    rf"\s+[|•]\s+(?:{_DECOR}|{_OFFICIAL})\b.*$",  # not a set's "Day 2 | Mix Mission 2023"
    r"\s*\[[^\]]{0,40}\breleased?\s*\]",  # a label's "[NCS Release]"
    # "[NOW ON SPOTIFY]", not a version like "(Spotify Singles)"
    r"\s*[\(\[](?![^\)\]]*\b(?:remix|edit|mix|vip|version|rework|bootleg|flip|live|singles?|sessions?|studios?)\b)[^\)\]]*\b(?:spotify|deleting|deleted)\b[^\)\]]*[\)\]]",
]
LAST_FILED = "SELECT source, url FROM events WHERE path = ? AND action IN ('new', 'upgrade', 'linked') ORDER BY id DESC"
# removed on write: fields players read beside or before ours (Navidrome's aliases)
STALE = {
    "vorbis": [
        *("album artist", "album_artist", "albumartists", "author", "artistsort", "artistssort"),
        *("albumartistsort", "albumartistssort", "titlesort", "albumsort"),
    ],
    "id3": ["TSOP", "TSO2", "TSOT", "TSOA", "TXXX:album artists", "TXXX:albumartists", "TXXX:albumartistsort"],
    "mp4": ["soar", "soaa", "sonm", "soal", "----:com.apple.iTunes:ALBUMARTISTS"],
}
# players show these as the remixer (Navidrome: tpe4, remixer, mixartist), DJ tools put notes there ("06A"):
# cleaning keeps only the song's names
CREDITS = {
    "vorbis": ["remixer", "mixartist"],
    "id3": ["TPE4", "TXXX:REMIXER", "TXXX:MIXARTIST"],
    "mp4": [f"----:com.apple.iTunes:{k}" for k in ("REMIXER", "MIXARTIST")],
}
FORMATS = ("flac", "ogg", "opus", "mp3", "wav", "m4a")  # what the writer handles
# the uploader's spellings of release facts, removed when the song has facts
FACT_STALE = {
    "vorbis": ["year", "totaltracks", "tracktotal", "totaldiscs", "disctotal"],
    "id3": ["TYER", "TDAT"],
    "mp4": [],
}


@dataclass
class Tags:
    artists: list[str]
    albumartist: str
    title: str
    album: str | None  # None: the file keeps its own
    sources: list[str] = field(default_factory=list)
    download: str = ""  # "": the file keeps what it has
    facts: dict[str, str] = field(default_factory=dict)  # isrc, date, track ("n/total"), disc
    mode: str = "keep"  # File tags setting: keep, clean, reset
    album_facts: bool = False  # the file's album facts are its album's (originals.agrees): cleaning keeps them
    page: str = ""  # for an empty comment
    original: dict | None = None  # the file's own tags, put back before cleaning again
    noting: Callable[[], None] | None = field(default=None, compare=False, repr=False)  # once the file is so

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)


def clean_title(title: str, artist: str) -> str:
    """A SoundCloud title without release decoration."""
    t = title
    for pat in JUNK:
        t = re.sub(pat, "", t, flags=re.I).strip()
    head, sep, rest = t.partition(" - ")
    if sep and rest and rules.artist_key(head) == rules.artist_key(artist):
        t = rest.strip()
    return t or title


NAMED = ("spotify", "deezer", "youtube", "discover", "soundcloud", "local")  # the order a file takes their names in


def page(song: sqlite3.Row) -> str:
    if song["service"] == "spotify":
        return f"https://open.spotify.com/track/{song['key'].split(':', 1)[1]}"
    return song["url"] or ""


def _songs(con: sqlite3.Connection, rel: str, key: str = "") -> list[sqlite3.Row]:
    """The songs a library file is, and the song `key`."""
    sql = "SELECT * FROM songs WHERE file = ? OR stem = ? OR key = ?"
    return con.execute(sql, (rel, rel.rsplit(".", 1)[0], rules.norm_key(key))).fetchall()


def names(s: sqlite3.Row) -> list[str]:
    return [s["artist"], *json.loads(s["artists"] or "[]")]


def _lead(songs: list[sqlite3.Row], rel: str, lists: dict[str, int] | None = None) -> sqlite3.Row:
    """The song a file's names and cover come from. A close match wins, then (`lists`: song key -> how many lists)
    one on a list, then NAMED."""
    folder = rules.artist_keys(rel.partition("/")[0])
    on = lists or {}

    def order(s: sqlite3.Row) -> tuple:
        named, first, n = bool(rules.artist_keys(s["artist"]) & folder), s["released"] or "9999", on.get(s["key"], 0)
        unlisted = lists is not None and not n
        return not s["close_match"], unlisted, NAMED.index(s["service"]), not named, -n, -len(names(s)), first, s["key"]

    return sorted(songs, key=order)[0]


def lead(con: sqlite3.Connection, rel: str, key: str = "", listed: bool | None = None) -> sqlite3.Row | None:
    """The song whose names and cover a file carries, None for a file of no song."""
    songs = _songs(con, rel, key)
    return _lead(songs, rel, _lists(con, songs, listed)) if songs else None


def as_listed(con: sqlite3.Connection) -> bool:
    """Covers and album tags of the release on the lists, not the original one."""
    return options.get(con, options.Files).covers_as_listed


def _lists(con: sqlite3.Connection, songs: list[sqlite3.Row], listed: bool | None) -> dict[str, int] | None:
    if not (as_listed(con) if listed is None else listed):
        return None
    keys = [s["key"] for s in songs]
    sql = f"SELECT song_key, count(DISTINCT list_key) FROM list_songs WHERE song_key IN ({', '.join('?' * len(keys))})"
    return dict(con.execute(f"{sql} GROUP BY song_key", keys).fetchall())


def release_of(con: sqlite3.Connection, song: sqlite3.Row, listed: bool | None = None) -> sqlite3.Row | None:
    """The song's original release (song_releases), or None for the list's: without one, or with covers as listed
    when the list's is the artist's own single or album."""
    own = con.execute("SELECT * FROM song_releases WHERE song_key = ?", (song["key"],)).fetchone()
    if own is not None and own["listed"] == "own" and (as_listed(con) if listed is None else listed):
        return None
    return own


def for_file(con: sqlite3.Connection, rel: str, path: Path, key: str = "", note: bool = True) -> Tags | None:
    """A library file's tags (rel: relative to tracks/). None for a file of no song or of an unreleased one.
    `note` (not for a dry run): record what writing cleans."""
    songs = _songs(con, rel, key)
    if not songs:
        return None
    lead = _lead(songs, rel, _lists(con, songs, None))
    if lead["service"] == "local":
        return None
    link = json.loads(lead["link"]) if lead["close_match"] and lead["link"] else None
    own = None
    if link:
        artists, title, album = [link[0]], link[1], None
    elif lead["service"] != "soundcloud":  # songs sharing a file are one recording: all their artists
        same = [s for s in songs if s["service"] != "soundcloud" and not s["close_match"]]
        artists = list(dict.fromkeys([*names(lead), *(a for s in same for a in names(s))]))
        own = release_of(con, lead)
        title, album = lead["title"], (own["album"] if own else lead["album"]) or None
    else:
        artists, title, album = [lead["artist"]], clean_title(lead["title"], lead["artist"]), None
    sources = [p for p in dict.fromkeys(page(s) for s in songs) if p]
    tags = Tags(artists, artists[0], title, album, sources, download_of(con, rel, path, songs), facts(lead, own))
    _plan(con, rel, path, tags, "" if lead["close_match"] else page(lead), note)  # not a close match's page
    return tags


def _plan(con: sqlite3.Connection, rel: str, path: Path, tags: Tags, link: str, note: bool) -> None:
    """What writing cleans (File tags setting), only in a file whose own tags are saved. A file cleaned before gets
    its own tags back first, so a changed setting applies and Keep restores them."""
    row = originals.state(con, rel)
    if row is None:
        return
    name = tags.album if tags.album is not None else read(path)["album"] or tags.title
    album = originals.album_key(tags.albumartist, name)
    if note:
        originals.note(con, rel, album)  # first: its album's facts count it
    setting = options.get(con, options.Files).tags
    mode = "" if setting == "keep" else setting
    if row["mode"]:
        tags.original = originals.load(con, rel)
    if not mode and not tags.original:
        return
    tags.mode, tags.page = setting, link
    tags.album_facts = bool(mode) and originals.agrees(con, album)
    if note:  # not before: a failed write leaves the file as it was
        tags.noting = lambda: originals.note(con, rel, album, mode, tags.album_facts)


def facts(song: sqlite3.Row, own: sqlite3.Row | None = None) -> dict[str, str]:
    """From the release the cover is of, else the Spotify release. Never a close match's or a SoundCloud upload's."""
    if song["service"] == "soundcloud" or song["close_match"]:
        return {}
    release = own or song
    if not release["released"]:
        return {}
    n, total = release["track"], release["tracks"]
    out = {
        "isrc": (song["isrc"] or "").upper(),
        "date": release["released"],
        "track": f"{n}/{total}" if n and total else str(n or ""),
        "disc": str(release["disc"] or ""),
    }
    return {k: v for k, v in out.items() if v}


def download_of(con: sqlite3.Connection, rel: str, path: Path, songs: list[sqlite3.Row]) -> str:
    """Where a file was downloaded from, by the best evidence, '' when nothing tells."""
    e = con.execute(LAST_FILED, (rel,)).fetchone()
    if e and e["url"]:
        return e["url"]
    existing = read(path)
    if existing["page"] and (not e or e["source"] != "soulseek"):
        if existing["download"] and existing["page"] in existing["sources"]:
            return existing["download"]  # the song's own page, also what cleaning gives an empty comment
        return existing["page"]
    if e and e["source"] in SOURCES:
        if e["source"] != "soulseek" and LINK.fullmatch(existing["download"]):
            return existing["download"]  # noted from yt-dlp's fields, which cleaning took since
        return SOURCES[e["source"]]
    if existing["download"]:
        return existing["download"]
    own = [s for s in songs if s["service"] == "soundcloud" and s["stem"] == rel.rsplit(".", 1)[0]]
    if own:
        return own[0]["url"] or "SoundCloud"
    if path.suffix.lower() == ".flac":
        return "Soulseek"
    if (existing["album"] or existing["track"]) and "lavf" not in existing["text"].lower():
        return "Soulseek"  # an uploader's album tags, unknown if remuxed by ffmpeg (yt-dlp)
    return ""


# ---------------------------------------------------------------- reading and writing


def _raw(path: Path) -> Any:
    from mutagen import File

    return File(path)


def read(path: Path) -> dict[str, Any]:
    """Tags in Tags terms, plus page (yt-dlp's), stale, credits and text."""
    out: dict[str, Any] = {"artists": [], "albumartist": "", "title": "", "album": "", "sources": [], "download": ""}
    out |= {"track": "", "facts": {}, "page": "", "stale": {}, "credits": {}, "text": ""}
    try:
        m = _raw(path)
    except Exception:
        return out
    t = m.tags if m is not None else None
    if t is None:
        return out
    get = _getter(t)
    artists = get("ARTISTS") or get("ARTIST")
    out |= {"artists": artists, "albumartist": " ".join(get("ALBUMARTIST")), "title": " ".join(get("TITLE"))}
    out |= {"album": " ".join(get("ALBUM")), "sources": get("SOURCE"), "download": " ".join(get("DOWNLOAD"))}
    out["track"] = " ".join(get("TRACK"))
    out["facts"] = _read_facts(t)
    out["text"] = " ".join(str(v) for v in _values(t))
    out["page"] = _page(t)
    out["stale"] = _fields(t, STALE)
    out["credits"] = _fields(t, CREDITS)
    return out


ID3 = {"ARTIST": "TPE1", "ALBUMARTIST": "TPE2", "TITLE": "TIT2", "ALBUM": "TALB", "TRACK": "TRCK"}
MP4 = {"ARTIST": "\xa9ART", "ALBUMARTIST": "aART", "TITLE": "\xa9nam", "ALBUM": "\xa9alb", "TRACK": "trkn"}
MP4_FREE = "----:com.apple.iTunes:"


def _kind(t: Any) -> str:
    """id3 (MP3, WAV), mp4 (M4A) or vorbis (FLAC, Ogg, Opus)."""
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

    return "id3" if isinstance(t, ID3) else "mp4" if isinstance(t, MP4Tags) else "vorbis"


def _getter(t: Any) -> Callable[[str], list[str]]:
    kind = _kind(t)

    def get(key: str) -> list[str]:
        if kind == "id3":
            frames = t.getall(ID3[key]) if key in ID3 else t.getall(f"TXXX:{key}")
            return [str(v) for f in frames for v in getattr(f, "text", [])]
        if kind == "mp4":
            if key in MP4:
                return [str(v) if not isinstance(v, tuple) else str(v[0]) for v in t.get(MP4[key], [])]
            return [bytes(v).decode("utf-8", "replace") for v in t.get(MP4_FREE + key, [])]
        return [str(v) for v in t.get(key.lower(), []) or t.get(key, [])]

    return get


def _read_facts(t: Any) -> dict[str, str]:
    kind = _kind(t)
    if kind == "id3":
        text = {k: str(t[k].text[0]) if k in t and t[k].text else "" for k in ("TSRC", "TDRC", "TRCK", "TPOS")}
        out = {"isrc": text["TSRC"], "date": text["TDRC"], "track": text["TRCK"], "disc": text["TPOS"].split("/")[0]}
    elif kind == "mp4":
        n, total = (t.get("trkn") or [(0, 0)])[0]
        isrc = [bytes(v).decode("utf-8", "replace") for v in t.get(MP4_FREE + "ISRC", [])]
        out = {"isrc": isrc[0] if isrc else "", "date": str((t.get("\xa9day") or [""])[0])}
        out |= {
            "track": f"{n}/{total}" if n and total else str(n or ""),
            "disc": str((t.get("disk") or [(0, 0)])[0][0] or ""),
        }
    else:
        first = lambda k: str((t.get(k) or [""])[0])  # noqa: E731
        n, total = first("tracknumber"), first("tracktotal") or first("totaltracks")
        track = n if "/" in n or not total else f"{n}/{total}"
        out = {"isrc": first("isrc"), "date": first("date"), "track": track, "disc": first("discnumber").split("/")[0]}
    return {k: v.strip() for k, v in out.items() if v and v.strip() not in ("0", "")}


def _page(t: Any) -> str:
    """The first yt-dlp page field that is a link and nothing else."""
    kind = _kind(t)
    for key in PAGE_FIELDS[kind]:
        values = [v for f in t.getall(key) for v in f.text] if kind == "id3" else t.get(key, [])
        for v in map(str, values):
            if LINK.fullmatch(v.strip()):
                return v.strip()
            if m := OLD_PAGE.fullmatch(v.strip()):
                return f"https://www.youtube.com/watch?v={m[1]}"
    return ""


def _fields(t: Any, fields: dict[str, list[str]]) -> dict[str, list[str]]:
    """The fields of STALE or CREDITS the tags have, ignoring case."""
    kind = _kind(t)
    names = {k.lower() for k in fields[kind]}
    out = {}
    for key in [k for k in t.keys() if k.lower() in names]:  # noqa: SIM118 (Vorbis comments iterate as pairs)
        values = t[key].text if kind == "id3" else t[key]
        out[key] = [bytes(v).decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in values]
    return out


def _values(t: Any) -> list[Any]:
    kind = _kind(t)
    if kind == "id3":
        return [v for f in t.values() for v in (getattr(f, "text", None) or [getattr(f, "url", "")])]
    if kind == "mp4":
        return [v for vs in t.values() for v in (vs if isinstance(vs, list) else [vs])]
    return [v for _, vs in t.items() for v in vs]


def differs(path: Path, tags: Tags) -> list[str]:
    """The fields writing would change. None to change: tags.noting runs."""
    fields = _differs(path, tags)
    if not fields and tags.noting:
        tags.noting()
    return fields


def _differs(path: Path, tags: Tags) -> list[str]:
    now = read(path)
    album = tags.album if tags.album is not None else now["album"]
    wanted = {"artists": tags.artists, "albumartist": tags.albumartist, "title": tags.title, "album": album}
    wanted |= {"sources": tags.sources, "download": tags.download or now["download"]}
    fields = [name for name, value in wanted.items() if now[name] != value] + (["stale"] if now["stale"] else [])
    fields += [k for k, v in tags.facts.items() if now["facts"].get(k) != v]
    try:
        m = _raw(path)
    except Exception:  # a file mutagen can't read
        return fields
    if m is None or m.tags is None:
        return fields
    kind = _kind(m.tags)
    before = cleaning.state(m.tags, kind)
    why = _apply(m.tags, kind, tags)
    if cleaning.state(m.tags, kind) == before:
        return fields
    return fields + (sorted(why - set(fields)) or ([] if fields else ["tags"]))


def _ours(kind: str) -> Callable[[str], bool]:
    """The fields putting back leaves alone: ours and STALE."""
    gone = {k.lower() for k in STALE[kind]}
    return lambda key: key.lower() in gone or cleaning.ours(cleaning.name(kind, key))


def write(path: Path, tags: Tags) -> None:
    """The comment, cover and other fields stay."""
    audio.guard(path)
    m = _raw(path)
    if m is None:
        raise ValueError(f"not an audio file mutagen knows: {path.name}")
    if m.tags is None:
        m.add_tags()
    _apply(m.tags, _kind(m.tags), tags)
    m.save()
    if tags.noting:
        tags.noting()


def restore(path: Path, snap: dict[str, Any]) -> list[str]:
    """Put back what cleaning took, for a file Echolot no longer tags. Returns the keys."""
    audio.guard(path)
    if not snap.get("kind"):  # none saved
        return []
    m = _raw(path)
    if m is None or m.tags is None:
        return []
    t, kind = m.tags, _kind(m.tags)
    pages = [str(v) for v in _getter(t)("SOURCE")]
    cleaning.unfill(t, kind, pages, lambda key: originals.values(snap, key))
    back = originals.put_back(t, snap, _ours(kind))
    if back:
        m.save()
    return back


def _apply(t: Any, kind: str, tags: Tags) -> set[str]:
    """Tags into `t` in memory, returns why cleaning took something."""
    for key in _fields(t, STALE):
        del t[key]
    if tags.original:
        cleaning.unfill(t, kind, tags.sources, lambda key: originals.values(tags.original or {}, key))
        originals.put_back(t, tags.original, _ours(kind))
    why = cleaning.clean(t, kind, tags)
    if tags.facts:
        _write_facts(t, kind, tags.facts)
    values = {"ARTIST": [tags.artist], "ARTISTS": tags.artists, "ALBUMARTIST": [tags.albumartist]}
    values |= {"TITLE": [tags.title], "SOURCE": tags.sources}
    if tags.album is not None:
        values["ALBUM"] = [tags.album]
    if tags.download:
        values["DOWNLOAD"] = [tags.download]
    if kind == "id3":
        from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TXXX, WOAS

        frames = {"ARTIST": TPE1, "ALBUMARTIST": TPE2, "TITLE": TIT2, "ALBUM": TALB}
        for key, vals in values.items():
            if key in frames:
                t.setall(frames[key].__name__, [frames[key](encoding=3, text=vals)])
            else:
                t.setall(f"TXXX:{key}", [TXXX(encoding=3, desc=key, text=vals)] if vals else [])
        t.setall("WOAS", [WOAS(url=tags.sources[0])] if tags.sources else [])
    elif kind == "mp4":
        from mutagen.mp4 import MP4FreeForm

        for key, vals in values.items():
            if key in MP4:
                t[MP4[key]] = vals
            elif vals:
                t[MP4_FREE + key] = [MP4FreeForm(v.encode("utf-8")) for v in vals]
            else:
                t.pop(MP4_FREE + key, None)
    else:
        for key, vals in values.items():
            if vals:
                t[key] = vals
            elif key in t:
                del t[key]
    return why


UNRELEASED = "Unreleased"  # an unreleased song's comment starts so (write_unreleased)


def write_unreleased(
    path: Path,
    artist: str,
    title: str,
    album: str,
    note: str,
    artists: list[str] | None = None,
    year: str | None = None,
    genre: str | None = None,
) -> None:
    """Tags of an unreleased upload, written by hand. An empty album is the title, year and genre None keep the
    file's, '' clears them."""
    audio.guard(path)
    write(path, Tags(artists or [artist], artist, title, album or title, [], SOURCES["manual"]))
    m = _raw(path)
    t, text = m.tags, " · ".join(p for p in (UNRELEASED, note.strip()) if p)
    kind = _kind(t)
    for key, value in (("DATE", year), ("GENRE", genre)):
        if value is not None:
            _set_extra(t, kind, key, value.strip())
    if kind == "id3":
        from mutagen.id3 import COMM

        t.setall("COMM", [COMM(encoding=3, lang="eng", desc="", text=[text])])
    elif kind == "mp4":
        t["\xa9cmt"] = [text]
    else:
        t["comment"] = [text]
    m.save()


_EXTRA = {"id3": {"DATE": "TDRC", "GENRE": "TCON"}, "mp4": {"DATE": "\xa9day", "GENRE": "\xa9gen"}}
_COMMENT = {"id3": "COMM", "mp4": "\xa9cmt", "vorbis": "comment"}


def _set_extra(t: Any, kind: str, key: str, value: str) -> None:
    """'' removes it."""
    if kind == "id3":
        from mutagen.id3 import TCON, TDRC

        frame = {"DATE": TDRC, "GENRE": TCON}[key]
        t.setall(frame.__name__, [frame(encoding=3, text=[value])] if value else [])
    elif kind == "mp4":
        name = _EXTRA["mp4"][key]
        if value:
            t[name] = [value]
        elif name in t:
            del t[name]
    elif value:
        t[key.lower()] = [value]
    elif key.lower() in t:
        del t[key.lower()]


def _first(t: Any, kind: str, name: str) -> str:
    if kind == "id3":
        return next((str(v) for f in t.getall(name) for v in getattr(f, "text", [])), "")
    values = t.get(name) or []
    return str(values[0]) if values else ""


def unreleased_extras(path: Path) -> dict[str, str]:
    """Year, genre and note as the file has them."""
    out = {"year": "", "genre": "", "note": ""}
    try:
        m = _raw(path)
    except Exception:
        return out
    t = m.tags if m is not None else None
    if t is None:
        return out
    kind = _kind(t)
    names = _EXTRA.get(kind, {"DATE": "date", "GENRE": "genre"})
    out["year"] = _first(t, kind, names["DATE"])[:4]
    out["genre"] = _first(t, kind, names["GENRE"])
    note = _first(t, kind, _COMMENT[kind])
    out["note"] = note.removeprefix(UNRELEASED).removeprefix(" · ") if note.startswith(UNRELEASED) else note
    return out


PICTURES = {"APIC", "covr", "metadata_block_picture"}  # not listed as text
# what players call a tag, by its name in each format
NAMES = {
    "artist": "Artist",
    "tpe1": "Artist",
    "\xa9art": "Artist",
    "artists": "Artists",
    "txxx:artists": "Artists",
    "title": "Title",
    "tit2": "Title",
    "\xa9nam": "Title",
    "album": "Album",
    "talb": "Album",
    "\xa9alb": "Album",
    "albumartist": "Album artist",
    "tpe2": "Album artist",
    "aart": "Album artist",
    "date": "Year",
    "tdrc": "Year",
    "\xa9day": "Year",
    "genre": "Genre",
    "tcon": "Genre",
    "\xa9gen": "Genre",
    "comment": "Comment",
    "comm::eng": "Comment",
    "\xa9cmt": "Comment",
    "download": "Download",
    "txxx:download": "Download",
    "encoder": "Encoder",
    "tsse": "Encoder",
    "\xa9too": "Encoder",
    "isrc": "ISRC",
    "tsrc": "ISRC",
}


def all_tags(path: Path, longest: int = 200) -> list[tuple[str, str, str]]:
    """(player's name, name in the file, value cut to `longest`) of every tag but pictures."""
    try:
        m = _raw(path)
    except Exception:
        return []
    t = m.tags if m is not None else None
    if t is None:
        return []
    out = []
    if _kind(t) == "id3":
        for frame in t.values():
            if frame.FrameID not in PICTURES:
                out.append((NAMES.get(frame.HashKey.lower(), ""), frame.HashKey, str(frame)[:longest]))
        return sorted(out, key=lambda t: (not t[0], t[0], t[1]))
    for key, values in t.items():
        if key.split(":")[0] in PICTURES or key.lower() in PICTURES:
            continue
        text = ", ".join(v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in values)
        name = key.removeprefix(MP4_FREE)
        out.append((NAMES.get(name.lower(), ""), name, text[:longest]))
    return sorted(out, key=lambda t: (not t[0], t[0], t[1]))


def _write_facts(t: Any, kind: str, facts: dict[str, str]) -> None:
    """The date is the release date too: Navidrome reads an M4A's as that, a FLAC's or MP3's as the recording's,
    and one album would split by it."""
    for key in [k for k in t.keys() if k.lower() in {s.lower() for s in FACT_STALE[kind]}]:  # noqa: SIM118
        del t[key]
    n, _, total = facts.get("track", "").partition("/")
    if kind == "id3":
        from mutagen.id3 import TDRC, TDRL, TPOS, TRCK, TSRC

        for frame, key in ((TSRC, "isrc"), (TDRC, "date"), (TDRL, "date"), (TRCK, "track"), (TPOS, "disc")):
            if facts.get(key):
                t.setall(frame.__name__, [frame(encoding=3, text=[facts[key]])])
    elif kind == "mp4":
        from mutagen.mp4 import MP4FreeForm

        if facts.get("isrc"):
            t[MP4_FREE + "ISRC"] = [MP4FreeForm(facts["isrc"].encode("utf-8"))]
        if facts.get("date"):
            t["\xa9day"] = [facts["date"]]
        if n:
            t["trkn"] = [(int(n), int(total or 0))]
        if facts.get("disc"):
            t["disk"] = [(int(facts["disc"]), 0)]
    else:
        values = {
            "isrc": facts.get("isrc"),
            "date": facts.get("date"),
            "releasedate": facts.get("date"),
            "tracknumber": n,
            "discnumber": facts.get("disc"),
        }
        values["tracktotal"] = total
        for key, value in values.items():
            if value:
                t[key] = [value]


def backup_line(rel: str, path: Path) -> str:
    """A file's current tags as one JSON line, to undo a normalize run."""
    now = read(path)
    now.pop("text")
    return json.dumps({"file": rel, **now}, ensure_ascii=False)


PLACEHOLDER = re.compile(r"(track|cd|disc|title|name|unavailable|unknown|untitled)?\d*")  # words of conflict()


def conflict(current: str, wanted: str, artists: Iterable[str] = ()) -> bool:
    """The title tag names another song: no word of the wanted core in it or in either side of "A - B". Not for
    decoration, only artists and a number (BPM) or a ripper's "Track03"."""
    if not current.strip():
        return False
    want = set(rules.words(rules.title_key(rules.release_title(wanted))).split())
    if not want:
        return False
    whole = rest = rules.words(rules.title_key(current))
    for name in sorted({rules.words(rules.title_key(a)) for a in artists if a.strip()}, key=len, reverse=True):
        rest = rest.replace(name, " ") if name.strip() else rest
    if rest != whole and all(w.isdigit() for w in rest.split()):
        return False
    if any(not w.isdigit() for w in whole.split()) and all(PLACEHOLDER.fullmatch(w) for w in whole.split()):
        return False
    parts = [current, *current.split(" - ", 1)] if " - " in current else [current]
    return not any(want & set(rules.words(rules.title_key(part)).split()) for part in parts)


def names_another(current: str, tags: Tags) -> bool:
    """conflict() against a song's tags."""
    return conflict(current, tags.title, [*tags.artists, tags.albumartist])


def supported(path: Path) -> bool:
    return path.suffix.lower().lstrip(".") in FORMATS


# ---------------------------------------------------------------- the whole library


def normalize(con: sqlite3.Connection, tracks: Path, *, dry_run: bool, backup: Path | None, limit: int = 0) -> dict:
    """Give every library file its song's tags, old ones saved to `backup`. A file whose tags name another song is
    reported as a conflict and left alone."""
    report: dict[str, Any] = {"files": 0, "unchanged": 0, "changed": 0, "fields": {}, "no song": 0}
    report |= {"not supported": 0, "conflicts": [], "errors": [], "examples": []}
    files = sorted(p for p in tracks.glob("*/*") if p.is_file() and not p.name.startswith("."))
    files = [p for p in files if p.suffix.lower().lstrip(".") in (*FORMATS, "aiff", "webm", "aac")]
    out = backup.open("a", encoding="utf-8") if backup and not dry_run else None
    try:
        for p in files[:limit] if limit else files:
            report["files"] += 1
            rel = p.relative_to(tracks).as_posix()
            if not supported(p):
                report["not supported"] += 1
                continue
            tags = for_file(con, rel, p, note=not dry_run)
            if tags is None:
                report["no song"] += 1
                continue
            now = read(p)
            if not now["download"] and names_another(now["title"], tags):
                keys = [r[0] for r in con.execute("SELECT key FROM songs WHERE file = ?", (rel,))]
                report["conflicts"].append({"file": rel, "keys": keys, "tags": now["title"], "song": tags.title})
                continue
            changes = differs(p, tags)
            if not changes:
                report["unchanged"] += 1
                continue
            report["changed"] += 1
            for name in changes:
                report["fields"][name] = report["fields"].get(name, 0) + 1
            if len(report["examples"]) < 25:
                before = {k: now[k] for k in ("artists", "albumartist", "title", "album", "download")}
                after = {k: v for k, v in tags.__dict__.items() if k != "original"}
                report["examples"].append({"file": rel, "changes": changes, "before": before, "after": after})
            if out:
                out.write(backup_line(rel, p) + "\n")
                out.flush()
                try:
                    write(p, tags)
                except Exception as e:
                    report["errors"].append({"file": rel, "error": str(e)})
    finally:
        if out:
            out.close()
    return report
