"""The music library: <root>/<Artist>/<Artist> - <Title>.<ext>, unreleased songs in <root>/Unreleased/.

An unreleased file is its own song's alone (by stem): it is never matched by names, and an unreleased song has
no other file.
"""

import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echolot.library import rules
from echolot.library.audio import AUDIO, LOSSLESS, LOSSPRINT_FAKE, probe
from echolot.library.rules import artist_keys, mix_cut, same_feat, same_length, title_key, version_words

# files.quality, best first
QUALITY = [
    ("lossless", "FLAC"),
    ("fake", "Fake FLAC"),
    ("lossy-high", "Lossy, high"),
    ("lossy-mid", "Lossy, medium"),
    ("lossy-low", "Lossy, low"),
]
# files.tier, what the pages count by: a fake FLAC counts as the lossy file it was made from
TIERS = [t for t in QUALITY if t[0] != "fake"]
# measured kbps for high and medium, a little under the nominal rates because files measure below them
# (high: MP3 V0/320, AAC/Vorbis 192, Opus 128; medium: MP3 V2/192, AAC 128-160, Opus 96)
LIMITS = {"mp3": (240, 160), "aac": (190, 120), "vorbis": (190, 120), "opus": (120, 80)}
CODECS = {"mp3": "mp3", "m4a": "aac", "aac": "aac", "ogg": "vorbis", "opus": "opus", "webm": "opus"}
_SOURCE = re.compile(r"(?:(mp3|aac|opus|vorbis)\s*)?~(\d+)(?:-\d+)?\s*kbps", re.I)


def lossy_tier(codec: str, kbps: float) -> str:
    high, mid = LIMITS.get(codec, LIMITS["mp3"])
    return "lossy-high" if kbps >= high else "lossy-mid" if kbps >= mid else "lossy-low"


def source_tier(source: str | None) -> str | None:
    """From a check's estimate such as "Opus ~131 kbps" or "~256 kbps / V0" (MP3); a range by its lower end."""
    m = _SOURCE.search(source or "")
    return lossy_tier((m[1] or "mp3").lower(), int(m[2])) if m else None


LOCAL = "local"  # songs.service of unreleased songs
YOURS = "../"  # files.path prefix of your music folder (read-only), relative to tracks/
OWN = f"NOT path LIKE '{YOURS}%'"  # SQL: a files row of Echolot's own
COUNTED = f"({OWN} OR path IN (SELECT file FROM songs))"  # the library's figures: your files only as a song's copy
UNRELEASED = "Unreleased"


def unreleased(path: str) -> bool:
    return path.startswith(UNRELEASED + "/")


_FOLDER = re.compile(r"\bUnreleased/(?=[^/\n]+ - )|([^/\n]+)/(?=\1\.? - )")  # "Artist/" before "Artist - Title.flac"
_ONLY_PATH = re.compile(rf"(?:\.\./)?(?:[^/\n]+/)+([^/\n]+\.(?:{'|'.join(AUDIO)}))", re.I)


NO_ARTIST = "Unknown artist"


def named(path: str) -> tuple[str, str]:
    """(artist, title) of a library file, filed as "Artist/Artist - Title"."""
    folder, _, name = path.rpartition("/")
    artist = folder.rpartition("/")[2] or NO_ARTIST
    return artist, name.rpartition(".")[0].removeprefix(f"{artist} - ")


def unfoldered(text: str) -> str:
    """A line for the pages: its files without their folder, which nearly always repeats the artist."""
    said = _FOLDER.sub("", text)
    return m[1] if (m := _ONLY_PATH.fullmatch(said)) else said


# what filing appends to another version of the same name: " (3m43s)", " (3m43s) (2)"
LENGTH_SUFFIX = re.compile(r"\s\(\d+m\d{2}s\)(?:\s\(\d+\))?$")


def _akeys(artist: str) -> set[str]:
    """Like rules.artist_keys, but a name of signs alone ("!!!") is its own key."""
    return artist_keys(artist) or {rules.fold(artist).strip()} - {""}


def _tkey(title: str) -> str:
    """Like rules.title_key, but a title of signs alone ("★") is its own key."""
    return title_key(title) or rules.fold(title).strip()


def title_part(stem: str, artist_dir: str) -> str:
    stem = LENGTH_SUFFIX.sub("", stem)
    if stem.lower().startswith(artist_dir.lower() + " - "):
        return stem[len(artist_dir) + 3 :]
    return stem.split(" - ", 1)[1] if " - " in stem else stem


@dataclass
class Entry:
    path: str  # relative to the library root
    duration: float
    kbps: int
    fake: bool  # made from a lossy file, only possible for a lossless format
    source: str = ""  # a fake's estimated source
    isrc: str = ""  # your music folder's files: the ISRC tag
    ext: str = field(init=False)
    stem: str = field(init=False)
    title: str = field(init=False)
    akeys: set[str] = field(init=False)
    tkey: str = field(init=False)
    tkeys: set[str] = field(init=False)  # the title keys it is found by
    vwords: set[str] | None = field(init=False)  # your music folder's files: version words of tag and file name
    artists: list[str] = field(init=False, default_factory=list)
    apart: bool = field(init=False, default=False)  # the user said what it is: never found by names
    picked: str = field(init=False, default="")  # the song key the user chose for it

    def __post_init__(self) -> None:
        folder, _, name = self.path.rpartition("/")
        base, _, ext = name.rpartition(".")
        self.ext = ext.lower()
        self.fake = self.fake and self.ext in LOSSLESS  # a lossy file named .flac is not a fake FLAC
        self.stem = f"{folder}/{base}"
        self.title = title_part(base, folder)
        self.akeys = _akeys(folder)
        self.tkey = _tkey(self.title)
        self.tkeys, self.vwords = {self.tkey}, None

    def name(self, artists: list[str], titles: list[str], isrc: str = "") -> None:
        """Matched by these names instead of the path (your music folder: tags and file name). A song needs the
        version words of both, so "Despacito - Remix.flac" tagged "Despacito" is not the original."""
        self.title, self.tkey, self.isrc = titles[0], _tkey(titles[0]), isrc
        self.tkeys = {k for t in titles if (k := _tkey(t))}
        self.vwords = {w for t in titles for w in version_words(t)}
        self.akeys, self.artists = {k for a in artists for k in _akeys(a)}, artists

    @property
    def own(self) -> bool:
        """Echolot's file, else one of your music folder."""
        return not self.path.startswith(YOURS)

    @property
    def genuine(self) -> bool:
        return self.ext in LOSSLESS and not self.fake

    @property
    def quality(self) -> str:
        if self.genuine:
            return "lossless"
        if self.fake:
            return "fake"
        return lossy_tier(CODECS.get(self.ext, "mp3"), self.kbps)

    @property
    def tier(self) -> str:
        """files.tier; a fake FLAC with an unknown source counts as medium."""
        return (source_tier(self.source) or "lossy-mid") if self.fake else self.quality

    def rank(self) -> tuple[int, int, int, int, int]:
        """Genuine lossless first and among those Echolot's own (even downsampled from hi-res), then bitrate."""
        own, kbps = int(self.own), 0 if self.fake else self.kbps
        return (int(self.genuine), own if self.genuine else 0, kbps, own, -AUDIO.index(self.ext))


class Catalog:
    def __init__(self, entries: list[Entry]) -> None:
        self.entries = entries
        self.by_key: dict[tuple[str, str], list[Entry]] = {}
        self.by_stem: dict[str, Entry] = {}
        self.folders: dict[str, dict[str, int]] = {}  # artist key -> {folder: files}, Echolot's own
        self.by_isrc: dict[str, list[Entry]] = {}  # your music folder's files
        self.picked: dict[str, Entry] = {}  # song key -> your file the user chose
        for e in entries:
            if e.picked:
                self.picked[e.picked] = max(e, self.picked.get(e.picked, e), key=Entry.rank)
            if e.apart:
                continue
            if not unreleased(e.path):
                self._index(e)
            if not e.own:
                if e.isrc:
                    self.by_isrc.setdefault(e.isrc, []).append(e)
                continue
            other = self.by_stem.get(e.stem)
            if other is None or AUDIO.index(e.ext) < AUDIO.index(other.ext):
                self.by_stem[e.stem] = e

    def _index(self, e: "Entry") -> None:
        for k in e.akeys:
            for tk in e.tkeys:
                self.by_key.setdefault((k, tk), []).append(e)
            if not e.own:
                continue
            folders = self.folders.setdefault(k, {})
            folder = e.path.partition("/")[0]
            folders[folder] = folders.get(folder, 0) + 1

    @classmethod
    def from_db(cls, con: sqlite3.Connection, theirs: bool = False) -> "Catalog":
        """`theirs` adds your music folder's files, only for matching songs: nothing else may act on them."""
        from echolot.library import existing

        fakes = dict(con.execute("SELECT stem, source FROM lossy_sourced").fetchall())
        rows = con.execute(f"SELECT path, duration, kbps FROM files WHERE {OWN} ORDER BY path")
        checked = _estimates(con)
        entries = [
            Entry(p, d, k, (stem := p.rpartition(".")[0]) in fakes, fakes.get(stem) or checked.get(p, ""))
            for p, d, k in rows
        ]
        return cls([e for e in entries if e.ext in AUDIO] + (existing.entries(con) if theirs else []))

    def song(
        self,
        artist: str,
        title: str,
        length: float = 0,
        artists: list[str] | None = None,
        link: list[str] | None = None,
        isrc: str = "",
    ) -> list[Entry]:
        """A review link wins, then the artist, then the other artists (a collaboration listed swapped), then the
        ISRC in your files. The link's length matters: "Megator (Original Mix)" 6:59 and "Megator" 5:30 share a
        title key."""
        if link and (hits := self.find(link[0], link[1], link[2] if len(link) > 2 else 0)):
            return hits
        for a in dict.fromkeys([artist, *(artists or [])]):
            if hits := self.find(a, title, length):
                return hits
        same = self.by_isrc.get(re.sub(r"[^0-9A-Z]", "", (isrc or "").upper()), []) if self.by_isrc else []
        versions = version_words(title)
        same = [e for e in same if same_length(e.duration, length) and e.vwords == versions]
        return sorted(same, key=Entry.rank, reverse=True)

    def find(self, artist: str, title: str, length: float = 0) -> list[Entry]:
        """Best first; any length for a DJ-mix cut. Also tries the names as filed (rules.file_part)."""
        if mix_cut(title):
            length = 0
        versions = version_words(title)
        hits = {
            e.path: e
            for k in _akeys(artist) | _akeys(rules.file_part(artist))
            for tk in {_tkey(title), _tkey(rules.file_part(title))}
            for e in self.by_key.get((k, tk), [])
            if same_length(e.duration, length) and same_feat(e.title, title) and e.vwords in (None, versions)
        }
        return sorted(hits.values(), key=Entry.rank, reverse=True)


def entry(con: sqlite3.Connection, path: str) -> Entry | None:
    row = con.execute(f"SELECT duration, kbps FROM files WHERE path = ? AND {OWN}", (path,)).fetchone()
    if row is None:
        return None
    stem = path.rpartition(".")[0]
    fake = con.execute("SELECT source FROM lossy_sourced WHERE stem = ?", (stem,)).fetchone()
    source = (fake[0] if fake else "") or _estimates(con, path).get(path, "")
    e = Entry(path, row[0], row[1], fake is not None, source)
    return e if e.ext in AUDIO else None


def _estimates(con: sqlite3.Connection, path: str | None = None) -> dict[str, str]:
    """path -> a lossy check's source estimate: lossprint's where it is sure (as in audio.judge), else the
    spectrum's."""
    sql = "SELECT path, lossprint, spectrum FROM lossy_checks WHERE verdict != 'ok'"
    rows = con.execute(sql + " AND path = ?", (path,)) if path else con.execute(sql)
    out = {}
    for p, lossprint, spectrum in rows.fetchall():
        try:
            lp, sp = json.loads(lossprint or "null") or {}, json.loads(spectrum or "null") or {}
        except ValueError:
            continue
        if (lp.get("p") or 0) >= LOSSPRINT_FAKE and lp.get("kbps"):
            out[p] = f"{lp.get('encoder') or ''} ~{round(lp['kbps'])} kbps"
        elif sp.get("source"):
            out[p] = sp["source"]
    return out


Known = dict[str, tuple[int, int, float, int]]  # path -> (size, mtime, duration, kbps)


# a scan finding fewer than this share of the last scan's files (once there are SHRINK_FROM) is refused
SHRINK = 0.5
SHRINK_FROM = 100


def scan(con: sqlite3.Connection, root: Path, known: Known | None = None, accept: bool = False) -> str:
    """Updates the files table, probing only new or changed files. A scan that sees no or far fewer files changes
    nothing (not or half mounted): songs would lose files, hearts and playlist places and be searched again.
    `accept`: the files really were deleted."""
    if not root.is_dir():
        raise FileNotFoundError(f"library not found: {root}")
    rows = {r[0]: (r[1], r[2]) for r in con.execute("SELECT path, size, mtime FROM files WHERE path NOT LIKE '../%'")}
    known = known or {}
    seen: set[str] = set()
    changed: list[tuple[str, int, int, float, int]] = []
    unnamed = 0  # names that are not UTF-8, the database can't hold them
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        for p in sorted(folder.iterdir()):
            if p.suffix.lower().lstrip(".") not in AUDIO or not p.is_file():
                continue
            rel = f"{folder.name}/{p.name}"
            try:
                rel.encode()
            except UnicodeEncodeError:
                unnamed += 1
                continue
            st = p.stat()
            size, mtime = st.st_size, int(st.st_mtime)
            seen.add(rel)
            if rows.get(rel) == (size, mtime):
                continue
            k = known.get(rel)
            if k and k[:2] == (size, mtime):
                duration, kbps = k[2], k[3]
            else:
                duration, kbps = probe(p)
            changed.append((rel, size, mtime, duration, kbps))
    if rows and not seen:
        raise RuntimeError(f"no audio files under {root} (not mounted?), keeping the last scan")
    if not accept and len(rows) >= SHRINK_FROM and len(seen) < SHRINK * len(rows):
        found = f"only {len(seen)} of the last scan's {len(rows)} audio files under {root} (not all mounted?)"
        raise RuntimeError(f"{found}, keeping the last scan; gone for good: echolot library rescan --accept-missing")
    gone = rows.keys() - seen
    with con:
        con.executemany(
            "INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (path) DO UPDATE SET size = excluded.size, mtime = excluded.mtime, "
            "duration = excluded.duration, kbps = excluded.kbps, pages = NULL",  # pages = NULL: tags are read again
            changed,
        )
        con.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in gone])
        con.executemany("DELETE FROM tag_originals WHERE path = ?", [(p,) for p in gone])
    out = f"{len(seen)} files, {len(changed)} new or changed, {len(gone)} gone"
    return out + (f", {unnamed} left out: their names are not UTF-8" if unnamed else "")


def link_file(con: sqlite3.Connection, key: str, rel: str) -> bool:
    """Links the song to that file as an exact match, never searched. False if the library has no such file."""
    e = entry(con, rel)
    if e is None:
        return False
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        link = json.dumps([e.path.partition("/")[0], e.title, round(e.duration)])
        con.execute("UPDATE songs SET link = ?, close_match = 0 WHERE key = ?", (link, key))
    return True


def match_songs(con: sqlite3.Connection) -> str:
    from echolot.library import existing

    cat = Catalog.from_db(con, theirs=True)
    songs = con.execute(f"SELECT {MATCHED} FROM songs").fetchall()
    found: list[tuple[str | None, str]] = []
    changed: list[tuple[str | None, str]] = []
    yours: dict[str, list[str]] = {}  # your file -> the songs it matches
    for song in songs:
        hits = copies(cat, song)
        for e in hits:
            if not e.own:
                yours.setdefault(e.path, []).append(song["key"])
        found.append((path := hits[0].path if hits else None, song["key"]))
        if path != song["file"]:
            changed.append((path, song["key"]))
    tiers = {path: (quality, tier) for path, quality, tier in con.execute("SELECT path, quality, tier FROM files")}
    retiered = [(e.quality, e.tier, e.path) for e in cat.entries if tiers.get(e.path) != (e.quality, e.tier)]
    with con:
        con.executemany("UPDATE files SET quality = ?, tier = ? WHERE path = ?", retiered)
        con.executemany("UPDATE songs SET file = ? WHERE key = ?", changed)
    existing.pair(con, cat, yours)
    have = sum(1 for path, _ in found if path)
    return f"{have} of {len(songs)} songs in the library"


MATCHED = "key, service, artist, title, length, stem, artists, link, file, isrc"


def best(cat: Catalog, song: Mapping[str, Any]) -> str | None:
    hits = copies(cat, song)
    return hits[0].path if hits else None


def copies(cat: Catalog, song: Mapping[str, Any]) -> list[Entry]:
    """Best first; an unreleased song has only its own file."""
    stem = song["stem"] or ""
    if song["service"] == LOCAL:
        own = cat.by_stem.get(stem)
        return [own] if own and unreleased(own.path) else []
    artists, link = json.loads(song["artists"] or "[]"), json.loads(song["link"] or "null")
    hits = cat.song(song["artist"], song["title"], song["length"], artists, link, song["isrc"])
    if picked := cat.picked.get(song["key"]):
        hits = sorted({e.path: e for e in [*hits, picked]}.values(), key=Entry.rank, reverse=True)
    if not hits and (own := cat.by_stem.get(stem)):  # SoundCloud: its own download
        hits = [own]
    return [] if hits and unreleased(hits[0].path) else hits


def link(
    con: sqlite3.Connection, key: str, artist: str, title: str, *, close: bool = False, seconds: float = 0
) -> None:
    """Link the song to <artist> - <title>, whatever the length its list gives. With `seconds` to the version of that
    length: a close match's title can reduce to the song's."""
    names = [artist, title, round(seconds)] if seconds else [artist, title]
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        con.execute("UPDATE songs SET link = ?, close_match = ? WHERE key = ?", (json.dumps(names), int(close), key))


def match_song(con: sqlite3.Connection, key: str) -> None:
    """match_songs for one song just found, so it has its file before the next upkeep."""
    song = con.execute(f"SELECT {MATCHED} FROM songs WHERE key = ?", (key,)).fetchone()
    if song is not None and (path := best(Catalog.from_db(con, theirs=True), song)) != song["file"]:
        with con:
            con.execute("UPDATE songs SET file = ? WHERE key = ?", (path, key))


def refresh(con: sqlite3.Connection, root: Path, accept: bool = False) -> str:
    return f"{scan(con, root, accept=accept)}; {match_songs(con)}"
