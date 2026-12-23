"""The music library: <root>/<Artist>/<Artist> - <Title>.<ext>, and the unreleased songs' files in
<root>/Unreleased/<Artist> - <Title>.<ext> (library/unreleased).

scan() keeps the files table in step with the disk; match_songs() finds each song's best copy by the
same-song rules (rules.py). Only filing.py puts files in or takes them out (an unreleased song's:
library/unreleased). An unreleased file is its own song's alone: no song is matched to it by names
(match_songs, Catalog.find), and an unreleased song has no file but its own (its stem).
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

# files.quality, best first: (key, label); a fake FLAC is a tier of its own here (upgrades, review and recording
# decide by it)
QUALITY = [
    ("lossless", "FLAC"),
    ("fake", "Fake FLAC"),
    ("lossy-high", "Lossy, high"),
    ("lossy-mid", "Lossy, medium"),
    ("lossy-low", "Lossy, low"),
]
# what the pages count by (files.tier): a fake FLAC in the tier of the lossy file it was made from
TIERS = [t for t in QUALITY if t[0] != "fake"]
# measured kbps a format needs for high and for medium, a little under the nominal rates (files measure below
# them): high is transparent for nearly everyone (MP3 V0/320, AAC and Vorbis 192, Opus 128), medium good (MP3
# V2/192, AAC 128-160, Opus 96)
LIMITS = {"mp3": (240, 160), "aac": (190, 120), "vorbis": (190, 120), "opus": (120, 80)}
CODECS = {"mp3": "mp3", "m4a": "aac", "aac": "aac", "ogg": "vorbis", "opus": "opus", "webm": "opus"}
_SOURCE = re.compile(r"(?:(mp3|aac|opus|vorbis)\s*)?~(\d+)(?:-\d+)?\s*kbps", re.I)


def lossy_tier(codec: str, kbps: float) -> str:
    """The tier of lossy audio of a codec (CODECS' values; others count as MP3) at a bitrate."""
    high, mid = LIMITS.get(codec, LIMITS["mp3"])
    return "lossy-high" if kbps >= high else "lossy-mid" if kbps >= mid else "lossy-low"


def source_tier(source: str | None) -> str | None:
    """The tier of the lossy file a fake FLAC was made from, by the checks' estimate ("Opus ~131 kbps"; the
    spectrum's "~256 kbps / V0" as MP3; a range by its lower end)."""
    m = _SOURCE.search(source or "")
    return lossy_tier((m[1] or "mp3").lower(), int(m[2])) if m else None


LOCAL = "local"  # the unreleased songs' service (songs.service; their lists' too)
YOURS = "../"  # how files.path names a file of your music folder (library/existing): relative to tracks/
OWN = f"NOT path LIKE '{YOURS}%'"  # SQL: a files row of Echolot's own (path: the files column)
COUNTED = f"({OWN} OR path IN (SELECT file FROM songs))"  # the library's figures: yours only as a song's copy
UNRELEASED = "Unreleased"  # the folder of the unreleased songs' files (library/unreleased)


def unreleased(path: str) -> bool:
    """An unreleased song's file (a path relative to the library root)."""
    return path.startswith(UNRELEASED + "/")


# what filing appends to another version's file of the same name: " (3m43s)", " (3m43s) (2)"
LENGTH_SUFFIX = re.compile(r"\s\(\d+m\d{2}s\)(?:\s\(\d+\))?$")


def _akeys(artist: str) -> set[str]:
    """rules.artist_keys; a name of signs alone ("!!!") is its own key."""
    return artist_keys(artist) or {rules.fold(artist).strip()} - {""}


def _tkey(title: str) -> str:
    """rules.title_key; a title of signs alone ("★") is its own key."""
    return title_key(title) or rules.fold(title).strip()


def title_part(stem: str, artist_dir: str) -> str:
    """Title from '<Artist> - <Title>[ (3m43s)]'."""
    stem = LENGTH_SUFFIX.sub("", stem)
    if stem.lower().startswith(artist_dir.lower() + " - "):
        return stem[len(artist_dir) + 3 :]
    return stem.split(" - ", 1)[1] if " - " in stem else stem


@dataclass
class Entry:
    path: str  # relative to the library root
    duration: float
    kbps: int
    fake: bool  # made from a lossy file (lossy_sourced); only a lossless format can be
    source: str = ""  # a fake's source as the checks estimate it (source_tier)
    isrc: str = ""  # a file of your music folder: its ISRC tag (name)
    ext: str = field(init=False)
    stem: str = field(init=False)
    title: str = field(init=False)
    akeys: set[str] = field(init=False)
    tkey: str = field(init=False)
    tkeys: set[str] = field(init=False)  # the title keys it is found by: its own name's, or its tag's and file name's
    vwords: set[str] | None = field(init=False)  # a file of your music folder: the version words of both its names
    artists: list[str] = field(init=False, default_factory=list)  # and its artists
    apart: bool = field(init=False, default=False)  # and never found by its names: the user said what it is
    picked: str = field(init=False, default="")  # the song they said ('': none)

    def __post_init__(self) -> None:
        folder, _, name = self.path.rpartition("/")
        base, _, ext = name.rpartition(".")
        self.ext = ext.lower()
        self.fake = self.fake and self.ext in LOSSLESS  # (a lossy file under a fake FLAC's name is what it is)
        self.stem = f"{folder}/{base}"
        self.title = title_part(base, folder)
        self.akeys = _akeys(folder)
        self.tkey = _tkey(self.title)
        self.tkeys, self.vwords = {self.tkey}, None

    def name(self, artists: list[str], titles: list[str], isrc: str = "") -> None:
        """Match it by these names, not by its path (a file of your music folder, library/existing: its tags and
        its file name). A song must have the version words of both (a remix tagged with the original's title,
        "Despacito - Remix.flac" titled "Despacito", is no file of the original)."""
        self.title, self.tkey, self.isrc = titles[0], _tkey(titles[0]), isrc
        self.tkeys = {k for t in titles if (k := _tkey(t))}
        self.vwords = {w for t in titles for w in version_words(t)}
        self.akeys, self.artists = {k for a in artists for k in _akeys(a)}, artists

    @property
    def own(self) -> bool:
        """Echolot's file (else one of your music folder, read-only: library/existing)."""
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
        """The tier the pages count it in: a fake FLAC's source's (medium if unknown)."""
        return (source_tier(self.source) or "lossy-mid") if self.fake else self.quality

    def rank(self) -> tuple[int, int, int, int, int]:
        """Genuine lossless first, Echolot's own before yours among those (a copy it made of yours, even
        downsampled from hi-res), then the bitrate (yours first only when it is higher)."""
        own, kbps = int(self.own), 0 if self.fake else self.kbps
        return (int(self.genuine), own if self.genuine else 0, kbps, own, -AUDIO.index(self.ext))


class Catalog:
    def __init__(self, entries: list[Entry]) -> None:
        self.entries = entries
        self.by_key: dict[tuple[str, str], list[Entry]] = {}
        self.by_stem: dict[str, Entry] = {}
        self.folders: dict[str, dict[str, int]] = {}  # artist key -> {folder: files} (Echolot's own)
        self.by_isrc: dict[str, list[Entry]] = {}  # (your music folder's files: their tags)
        self.picked: dict[str, Entry] = {}  # (your music folder's: the song's key the user said)
        for e in entries:
            if e.picked:
                self.picked[e.picked] = max(e, self.picked.get(e.picked, e), key=Entry.rank)
            if e.apart:
                continue
            if not unreleased(e.path):  # (named by its song, never found by names)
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
        """Echolot's own files; `theirs`: your music folder's too (only to match songs: nothing else may act on
        them)."""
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
        """Library files for a wanted song: a review link wins, then the song's artist, then its other artists
        (a collaboration listed with the artists swapped), then its ISRC in your music folder's tags. A link's
        length tells a close match from the song: "Megator (Original Mix)" 6:59 and "Megator" 5:30 share a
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
        """Library files that are the same song, best quality first (any length for a DJ-mix cut). By the names its
        own file gets too (rules.file_part): "Song | Series" is filed as "Song Series"."""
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
    """One of Echolot's own files by its path, as Catalog.from_db has it; None if the library has no such file."""
    row = con.execute(f"SELECT duration, kbps FROM files WHERE path = ? AND {OWN}", (path,)).fetchone()
    if row is None:
        return None
    stem = path.rpartition(".")[0]
    fake = con.execute("SELECT source FROM lossy_sourced WHERE stem = ?", (stem,)).fetchone()
    source = (fake[0] if fake else "") or _estimates(con, path).get(path, "")
    e = Entry(path, row[0], row[1], fake is not None, source)
    return e if e.ext in AUDIO else None


def _estimates(con: sqlite3.Connection, path: str | None = None) -> dict[str, str]:
    """path -> the lossy check's source estimate (for fakes without their own): lossprint's format and bitrate
    where it is sure (as audio.judge trusts it), else the spectrum's. `path`: that file's only."""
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


SHRINK = 0.5  # a walk seeing fewer than this share of the last scan's files (of at least SHRINK_FROM) is refused
SHRINK_FROM = 100


def scan(con: sqlite3.Connection, root: Path, known: Known | None = None, accept: bool = False) -> str:
    """Bring the files table up to date, probing only new or changed files; `known` may supply their duration
    and bitrate (size and mtime must match). A walk that sees no files, or far fewer than the last one (a
    library not or half mounted), changes nothing: its songs would lose their files, their hearts and
    playlist places, and be searched again. `accept`: a real deletion of that many (echolot library rescan)."""
    if not root.is_dir():
        raise FileNotFoundError(f"library not found: {root}")
    rows = {r[0]: (r[1], r[2]) for r in con.execute("SELECT path, size, mtime FROM files WHERE path NOT LIKE '../%'")}
    known = known or {}
    seen: set[str] = set()
    changed: list[tuple[str, int, int, float, int]] = []
    unnamed = 0  # files whose name is no text (another encoding): the database can't hold it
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
            "duration = excluded.duration, kbps = excluded.kbps, pages = NULL",  # (its tags are read again)
            changed,
        )
        con.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in gone])
        con.executemany("DELETE FROM tag_originals WHERE path = ?", [(p,) for p in gone])  # (library/originals)
    out = f"{len(seen)} files, {len(changed)} new or changed, {len(gone)} gone"
    return out + (f", {unnamed} left out: their names are not UTF-8" if unnamed else "")


def link_file(con: sqlite3.Connection, key: str, rel: str) -> bool:
    """The song is that library file: linked by its name and length (Catalog.song), as an exact match, never
    searched. False if the file is not in the library."""
    e = entry(con, rel)
    if e is None:
        return False
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        link = json.dumps([e.path.partition("/")[0], e.title, round(e.duration)])
        con.execute("UPDATE songs SET link = ?, close_match = 0 WHERE key = ?", (link, key))
    return True


def match_songs(con: sqlite3.Connection) -> str:
    """Set each file's quality tier and each song's best library copy (an unreleased song: its own file); only
    what changed is written (the upkeep matches every few minutes, mostly to the same)."""
    from echolot.library import existing

    cat = Catalog.from_db(con, theirs=True)
    songs = con.execute(f"SELECT {MATCHED} FROM songs").fetchall()
    found: list[tuple[str | None, str]] = []
    changed: list[tuple[str | None, str]] = []
    yours: dict[str, list[str]] = {}  # a file of your music folder -> the songs it matches, played from it or not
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


# what best needs of a song, and its file
MATCHED = "key, service, artist, title, length, stem, artists, link, file, isrc"


def best(cat: Catalog, song: Mapping[str, Any]) -> str | None:
    """A song's best library copy (an unreleased song: its own file)."""
    hits = copies(cat, song)
    return hits[0].path if hits else None


def copies(cat: Catalog, song: Mapping[str, Any]) -> list[Entry]:
    """A song's library copies, the best first (an unreleased song: its own file)."""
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


def match_song(con: sqlite3.Connection, key: str) -> None:
    """match_songs for one song just found: it has its file at once (the pages show it, the player plays it),
    not only after the next Library upkeep."""
    song = con.execute(f"SELECT {MATCHED} FROM songs WHERE key = ?", (key,)).fetchone()
    if song is not None and (path := best(Catalog.from_db(con, theirs=True), song)) != song["file"]:
        with con:
            con.execute("UPDATE songs SET file = ? WHERE key = ?", (path, key))


def refresh(con: sqlite3.Connection, root: Path, accept: bool = False) -> str:
    """Rescan the library and match the songs to files (`accept`: scan)."""
    return f"{scan(con, root, accept=accept)}; {match_songs(con)}"
