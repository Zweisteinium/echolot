"""A library file's tags come from its song, never its uploader: ARTIST (the artists shown), ARTISTS (listed),
the album artist (the main one), the title, the album (the release its cover is of: release_of, the list's or
the original; else the file keeps its own), SOURCE (the songs' pages) and DOWNLOAD ("Soulseek" or the page it
came from). A close match gets the name given in
review. The comment, the cover and the other fields stay, but what the File tags setting cleans (library/cleaning,
in a file whose own tags are saved: library/originals).

Written when a song is filed (arrivals.finish) and for the whole library (normalize: backs the old tags up,
leaves a file alone whose tags name another song, changes nothing on a second run)."""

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
SOURCES["mitschnitt"] = "Mitschnitt"  # recorded by the user's recorder (web/recorders)
OLD_PAGE = re.compile(r"YouTube ([\w-]{11})")  # how an older pipeline noted a YouTube download
# where yt-dlp notes the page it downloaded (_page: only a value that is the link alone)
PAGE_FIELDS = {"vorbis": ["purl", "comment", "description"], "mp4": ["\xa9cmt"], "id3": ["COMM", "TXXX:purl"]}
LINK = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/watch\?v=[\w-]+|youtu\.be/[\w-]+|soundcloud\.com/[^\s\"']+)"
)
# never part of a SoundCloud title: release decoration, not the song (version words stay)
_DECOR = r"free\s*(?:dl|d/l|download)|out\s*now|premiere|lyrics?(?:\s+video)?|visuali[sz]er|hq|hd|4k(?:\s+upgrade)?"
_OFFICIAL = r"official(?:\s+(?:music\s+)?(?:video|audio|visuali[sz]er))?"
_VERSION = r"(?:remix|edit|mix|vip|version|rework|bootleg|flip|live)\b"
JUNK = [
    rf"\s*[\(\[]\s*(?:{_DECOR}|{_OFFICIAL})\s*[\)\]]",
    rf"\s*\[\s*(?!{_VERSION})[A-Za-z]{{2,10}}\s?-?\d{{2,5}}\s*\]",  # catalogue numbers: [ARONAVA08], [HAK003]
    rf"\s+[|•]\s+(?:{_DECOR}|{_OFFICIAL})\b.*$",  # "| Free Download"; not a set's "Day 2 | Mix Mission 2023"
    r"\s*\[[^\]]{0,40}\breleased?\s*\]",  # a label's tag: "[NCS Release]", "[Monstercat Release]"
    # "[NOW ON SPOTIFY]", "( deleting soon save it on spotify )"; not a version ("(Spotify Singles)")
    r"\s*[\(\[](?![^\)\]]*\b(?:remix|edit|mix|vip|version|rework|bootleg|flip|live|singles?|sessions?|studios?)\b)[^\)\]]*\b(?:spotify|deleting|deleted)\b[^\)\]]*[\)\]]",
]
LAST_FILED = "SELECT source, url FROM events WHERE path = ? AND action IN ('new', 'upgrade', 'linked') ORDER BY id DESC"
# fields players read beside or before ours (Navidrome's aliases): album artist spellings and lists, author, the
# uploader's sort names; removed on write
STALE = {
    "vorbis": [
        *("album artist", "album_artist", "albumartists", "author", "artistsort", "artistssort"),
        *("albumartistsort", "albumartistssort", "titlesort", "albumsort"),
    ],
    "id3": ["TSOP", "TSO2", "TSOT", "TSOA", "TXXX:album artists", "TXXX:albumartists", "TXXX:albumartistsort"],
    "mp4": ["soar", "soaa", "sonm", "soal", "----:com.apple.iTunes:ALBUMARTISTS"],
}
# fields players show as the remixer (Navidrome: tpe4, remixer, mixartist): DJ tools put their notes there ("Peak",
# "06A"); cleaning keeps only the names the song has (in its title or artists)
CREDITS = {
    "vorbis": ["remixer", "mixartist"],
    "id3": ["TPE4", "TXXX:REMIXER", "TXXX:MIXARTIST"],
    "mp4": [f"----:com.apple.iTunes:{k}" for k in ("REMIXER", "MIXARTIST")],
}
FORMATS = ("flac", "ogg", "opus", "mp3", "wav", "m4a")  # what the writer handles (others keep their tags)
# the uploader's spellings of the release facts (another release's): they go when the song has facts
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
    download: str = ""  # "" when unknown: the file keeps what it has
    facts: dict[str, str] = field(default_factory=dict)  # isrc, date, track ("n/total"), disc; empty: the file's stay
    mode: str = "keep"  # what the File tags setting cleans (library/cleaning): keep, clean, reset
    album_facts: bool = False  # the file's album facts are its album's (originals.agrees): cleaning keeps them
    page: str = ""  # the song's page, for an empty comment (cleaning)
    original: dict | None = None  # the file's own tags, put back first (it was cleaned before: originals.put_back)
    noting: Callable[[], None] | None = field(default=None, compare=False, repr=False)  # once the file is so (_plan)

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)


def clean_title(title: str, artist: str) -> str:
    """A SoundCloud title without release decoration ("ANNIE - 10 out 10 [ARONAVA08]" -> "10 out 10")."""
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
    """The songs a library file is (and the song `key` it was just filed for)."""
    sql = "SELECT * FROM songs WHERE file = ? OR stem = ? OR key = ?"
    return con.execute(sql, (rel, rel.rsplit(".", 1)[0], rules.norm_key(key))).fetchall()


def names(s: sqlite3.Row) -> list[str]:
    return [s["artist"], *json.loads(s["artists"] or "[]")]


def _lead(songs: list[sqlite3.Row], rel: str, lists: dict[str, int] | None = None) -> sqlite3.Row:
    """The song a file's names and cover come from: a close match first, then (covers as listed: `lists`, song
    key -> the lists that have it) one on a list, by service (NAMED), named as the file's folder, on the most
    lists, with the most artists, of the earliest release (the album before its compilations)."""
    folder = rules.artist_keys(rel.partition("/")[0])
    on = lists or {}

    def order(s: sqlite3.Row) -> tuple:
        named, first, n = bool(rules.artist_keys(s["artist"]) & folder), s["released"] or "9999", on.get(s["key"], 0)
        unlisted = lists is not None and not n
        return not s["close_match"], unlisted, NAMED.index(s["service"]), not named, -n, -len(names(s)), first, s["key"]

    return sorted(songs, key=order)[0]


def lead(con: sqlite3.Connection, rel: str, key: str = "", listed: bool | None = None) -> sqlite3.Row | None:
    """The song whose names and cover a library file carries; None for a file no song has. `listed`: covers as
    listed or not (None: the setting)."""
    songs = _songs(con, rel, key)
    return _lead(songs, rel, _lists(con, songs, listed)) if songs else None


def as_listed(con: sqlite3.Connection) -> bool:
    """Covers and album tags of the release on the lists (else the original release): options.Files."""
    return options.get(con, options.Files).covers_as_listed


def _lists(con: sqlite3.Connection, songs: list[sqlite3.Row], listed: bool | None) -> dict[str, int] | None:
    """Covers as listed: song key -> how many lists have it (_lead); None: by the original release."""
    if not (as_listed(con) if listed is None else listed):
        return None
    keys = [s["key"] for s in songs]
    sql = f"SELECT song_key, count(DISTINCT list_key) FROM list_songs WHERE song_key IN ({', '.join('?' * len(keys))})"
    return dict(con.execute(f"{sql} GROUP BY song_key", keys).fetchall())


def release_of(con: sqlite3.Connection, song: sqlite3.Row, listed: bool | None = None) -> sqlite3.Row | None:
    """The release a file of the song is tagged with and has the cover of: its original release (song_releases,
    library/covers), or the list's (None): when it has none, or, covers as listed (`listed`; None: the setting),
    when the list's is its artist's own single or album (not a compilation)."""
    own = con.execute("SELECT * FROM song_releases WHERE song_key = ?", (song["key"],)).fetchone()
    if own is not None and own["listed"] == "own" and (as_listed(con) if listed is None else listed):
        return None
    return own


def for_file(con: sqlite3.Connection, rel: str, path: Path, key: str = "", note: bool = True) -> Tags | None:
    """A library file's tags (rel: relative to tracks/), from the songs it is and the song `key` it was just
    filed for; None for a file no song has, and for an unreleased song's (its tags stay as written at upload:
    library/unreleased). What writing them cleans is noted beside its own tags (`note`: not for a dry run)."""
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
    _plan(con, rel, path, tags, "" if lead["close_match"] else page(lead), note)  # (a close match: another version's)
    return tags


def _plan(con: sqlite3.Connection, rel: str, path: Path, tags: Tags, link: str, note: bool) -> None:
    """What writing the tags cleans (the File tags setting), in a file whose own tags are saved, noted beside them
    (originals.note: the album it is in at once, how it is cleaned once the file is so: written, or nothing to
    write; a file cleaned before has its own tags put back first, so a change of the setting or of its album's
    facts applies, Keep brings them back)."""
    row = originals.state(con, rel)
    if row is None:
        return
    name = tags.album if tags.album is not None else read(path)["album"] or tags.title
    album = originals.album_key(tags.albumartist, name)
    if note:
        originals.note(con, rel, album)  # (first: its album's facts count it)
    setting = options.get(con, options.Files).tags
    mode = "" if setting == "keep" else setting
    if row["mode"]:
        tags.original = originals.load(con, rel)
    if not mode and not tags.original:
        return
    tags.mode, tags.page = setting, link
    tags.album_facts = bool(mode) and originals.agrees(con, album)
    if note:  # (not before: a write that fails or is left out leaves the file as it was)
        tags.noting = lambda: originals.note(con, rel, album, mode, tags.album_facts)


def facts(song: sqlite3.Row, own: sqlite3.Row | None = None) -> dict[str, str]:
    """The release facts a file of the song gets: those of the release its cover is of (`own`: release_of),
    else its Spotify release's (also a YouTube song's Spotify has), never a close match's (another version) or a
    SoundCloud upload's."""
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
    """Where a file was downloaded from, by the best evidence: the link Echolot recorded, the page yt-dlp
    left in its tags (one of the song's own: what Echolot noted before), the source Echolot recorded, a SoundCloud
    song's own download; a FLAC or a file with an uploader's album tags came from Soulseek. '' when nothing tells."""
    e = con.execute(LAST_FILED, (rel,)).fetchone()
    if e and e["url"]:
        return e["url"]
    existing = read(path)
    if existing["page"] and (not e or e["source"] != "soulseek"):
        if existing["download"] and existing["page"] in existing["sources"]:
            return existing["download"]  # (the song's own page, also what cleaning gives an empty comment)
        return existing["page"]
    if e and e["source"] in SOURCES:
        if e["source"] != "soulseek" and LINK.fullmatch(existing["download"]):
            return existing["download"]  # (the page noted from yt-dlp's fields, which cleaning took since)
        return SOURCES[e["source"]]
    if existing["download"]:
        return existing["download"]
    own = [s for s in songs if s["service"] == "soundcloud" and s["stem"] == rel.rsplit(".", 1)[0]]
    if own:
        return own[0]["url"] or "SoundCloud"
    if path.suffix.lower() == ".flac":
        return "Soulseek"
    if (existing["album"] or existing["track"]) and "lavf" not in existing["text"].lower():
        return "Soulseek"  # an uploader's album tags; one remuxed by ffmpeg (yt-dlp) has them too: unknown
    return ""


# ---------------------------------------------------------------- reading and writing


def _raw(path: Path) -> Any:
    from mutagen import File

    return File(path)


def read(path: Path) -> dict[str, Any]:
    """What a file's tags hold, in Tags terms, plus 'page': the page yt-dlp downloaded it from, 'stale': the
    STALE fields it has, 'credits': its CREDITS fields, and 'text': every text value."""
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
    """The file's release facts in Tags.facts form (only those it has)."""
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
    """The first of yt-dlp's page fields that is a link and nothing else."""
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
    """The tags' fields of `fields` (STALE, CREDITS), with their values (names compared ignoring case)."""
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
    """The fields that writing these tags would change (empty: nothing to do, the file is as the File tags
    setting has it: noted, tags.noting)."""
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
    except Exception:  # (as read: a file mutagen can't read)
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
    """The fields putting back leaves alone: Echolot's and those it always takes (STALE; FACT_STALE come back,
    writing the song's facts takes them again)."""
    gone = {k.lower() for k in STALE[kind]}
    return lambda key: key.lower() in gone or cleaning.ours(cleaning.name(kind, key))


def write(path: Path, tags: Tags) -> None:
    """Write the tags; the comment, the cover and other fields stay (but STALE, FACT_STALE when the song has facts,
    and what the File tags setting cleans: tags.mode)."""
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
    """Put back what cleaning took from a file Echolot doesn't tag any more (originals.put_back): the keys."""
    audio.guard(path)
    if not snap.get("kind"):  # (none saved: a file without tags, or one mutagen can't read)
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
    """The tags into `t` (in memory): what cleaning took, by reason (cleaning.clean)."""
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
    """An unreleased song's tags, written when it is uploaded or edited by hand (library/unreleased; for_file
    has none for it): its names as given (`artists`: each one, `artist` the shown name), the album (empty: the
    title, as a single's), the download source "by hand", the comment "Unreleased · <note>", the year and the
    genre (None: the file's stay; '': none); the cover stays."""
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
    """The year (DATE) or the genre, in tags of `kind`; '' takes it out."""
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
    """An unreleased song's year, genre and note (its comment without "Unreleased · "), as its file has them."""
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


PICTURES = {"APIC", "covr", "metadata_block_picture"}  # (tags that are pictures: not listed as text)
# what a tag is called in players, by its name in each format (all_tags: shown beside it)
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
    """Every tag of the file but its pictures, as (what players call it, its name in the file, its value as text),
    each value cut to `longest` characters."""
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
    """The release facts (Tags.facts form) into tags of `kind`; FACT_STALE goes. The date is the release date too
    (Navidrome reads an M4A's as that, a FLAC's or MP3's as the recording's: one album would split by it)."""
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
    """One JSON line with a file's current tags (to undo a normalize run)."""
    now = read(path)
    now.pop("text")
    return json.dumps({"file": rel, **now}, ensure_ascii=False)


PLACEHOLDER = re.compile(r"(track|cd|disc|title|name|unavailable|unknown|untitled)?\d*")  # (words of conflict)


def conflict(current: str, wanted: str, artists: Iterable[str] = ()) -> bool:
    """The tags' title names another song: no word of the wanted title's core in it, nor in either side of
    an "A - B" title ("Artist - Title", "Title - Original Mix", "Title - Artist"), and the other way round
    ("I Want It" for "Come & Go (with Marshmello)"). Decoration or a missing title is no conflict, nor a
    title of only the song's `artists` and a number ("Redlight, Memphis Lk (Original Mix) 134": the BPM), nor
    a ripper's placeholder ("Track03", "CD Track 03", "Title Name Unavailable")."""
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
    """conflict() for a library file's title tag and the tags its song gives it."""
    return conflict(current, tags.title, [*tags.artists, tags.albumartist])


def supported(path: Path) -> bool:
    return path.suffix.lower().lstrip(".") in FORMATS


# ---------------------------------------------------------------- the whole library


def normalize(con: sqlite3.Connection, tracks: Path, *, dry_run: bool, backup: Path | None, limit: int = 0) -> dict:
    """Give every library file its song's tags; a dry run only reports. Each file's old tags go to `backup`
    before it is written. Files whose tags name another song are left alone and reported as conflicts (with
    their song keys, for review); files no song has keep their tags."""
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
