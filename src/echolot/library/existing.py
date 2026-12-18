"""Your own library, in a folder of the music directory beside Echolot's (Server settings, Your library).
Echolot reads it and never writes there (audio.guard refuses, the jobs pass its files by, and the folder
should be mounted read-only too). Each audio file is a row of files, its path relative to tracks/
("../<folder>/..."), and of existing with the names it is matched by: its tags, else its path.

The songs of your lists match these files as they match Echolot's own (catalog.Catalog), by artist, title
and length, or by ISRC. Beside: a song found there counts as in the library, is not downloaded, and its
playlist plays your file. Echolot still looks for a FLAC of a lossy one, filed in its own folder. Copy: the
song gets a copy of your file in Echolot's folder (take_in), named, tagged and upgraded as its own."""

import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path

from echolot import db
from echolot.library import audio, catalog
from echolot.settings import options

log = logging.getLogger(__name__)
PREFIX, OWN, COUNTED = catalog.YOURS, catalog.OWN, catalog.COUNTED
VARIOUS = {"various artists", "various", "va"}  # album artists that name no artist
COPIED = "existing_copied"  # meta: {path: size} of your files Copy mode filed a copy of (jobs/existing.take_in)
_NUMBER = re.compile(r"^\d{1,3}(?:[-.]\d{1,3})?\s*[-._)]?\s+")  # "01 ", "01 - ", "1-02. ": a track number


def theirs(path: str | None) -> bool:
    """A file of your own library (not Echolot's)."""
    return bool(path) and path.startswith(PREFIX)


def setup(con: sqlite3.Connection, music: Path) -> None:
    """Guard the folders Echolot only reads (audio.READ_ONLY): the setting's and those with files indexed.
    Never one less while the process runs: a folder set apart once stays guarded."""
    rel = f"substr(path, {len(PREFIX) + 1})"
    top = f"SELECT DISTINCT substr({rel}, 1, instr({rel}, '/') - 1) FROM existing"
    names = {options.get(con, options.Existing).folder, *(n for (n,) in con.execute(top))}
    audio.READ_ONLY.update((music / n).resolve() for n in names if n)


def file_name(rel: str) -> tuple[str, str]:
    """(artist, title) a file name names: "Artist - Title" without a track number, else ('', the name)."""
    stem = _NUMBER.sub("", rel.rpartition("/")[2].rpartition(".")[0]).strip()
    artist, sep, title = stem.partition(" - ")
    return (artist.strip(), title.strip()) if sep and artist.strip() and title.strip() else ("", stem)


def names_of(rel: str, artists: list[str], title: str) -> tuple[list[str], str]:
    """The artists and title a file is matched by: its tags; else "Artist - Title" in its file name; else the
    title its file name names and the artist its first folder names (<Artist>/<Album>/01 Title.flac)."""
    artists = [a for a in dict.fromkeys(a.strip() for a in artists) if a and a.lower() not in VARIOUS]
    if artists and title.strip():
        return artists, title.strip()
    artist, named = file_name(rel)
    if artist:
        return artists or [artist], title.strip() or named
    top = rel.split("/")[0] if "/" in rel else ""
    return artists or ([top] if top and top.lower() not in VARIOUS else []), title.strip() or named


def read(path: Path, rel: str) -> tuple[float, int, list[str], str, str]:
    """(duration s, kbps, artists, title, ISRC) of a file of your library, from one read of its header."""
    from mutagen import File

    try:
        m = File(path, easy=True)
    except Exception:
        m = None
    info = m.info if m is not None else None
    duration = float(getattr(info, "length", 0) or 0)
    kbps = int((getattr(info, "bitrate", 0) or 0) / 1000)
    tags = m.tags if m is not None and m.tags is not None else {}

    def get(k: str) -> list[str]:
        try:
            return [str(v) for v in (tags.get(k) or []) if str(v).strip()]
        except Exception:  # (a tag type without that key)
            return []

    artists = get("artist") or get("albumartist")
    artists, title = names_of(rel, artists, (get("title") or [""])[0])
    isrc = re.sub(r"[^0-9A-Z]", "", (get("isrc") or [""])[0].upper())
    return duration, kbps, artists, title, isrc


SHRINK, SHRINK_FROM = catalog.SHRINK, catalog.SHRINK_FROM  # a walk seeing far fewer files changes nothing
_FILE = (
    "INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, ?, ?, ?, ?) ON CONFLICT (path) DO UPDATE SET "
    "size = excluded.size, mtime = excluded.mtime, duration = excluded.duration, kbps = excluded.kbps"
)


def scan(
    con: sqlite3.Connection, music: Path, folder: str, say: Callable[[str], None] | None = None, accept: bool = False
) -> str:
    """Bring the index of your library up to date, reading only new or changed files. A folder not found, or
    with far fewer files than the last scan (not or half mounted), changes nothing; no folder set forgets
    them all. `accept`: a real deletion of that many."""
    old = {r[0]: (r[1], r[2]) for r in con.execute(f"SELECT path, size, mtime FROM files WHERE NOT {OWN}")}
    if not folder:
        forget(con, list(old))
        return f"no folder set, {len(old)} files forgotten" if old else "off until a folder is set in Server settings"
    root = music / folder
    if not root.is_dir():
        raise FileNotFoundError(f"your library not found: {root} (not mounted?), keeping the last scan")
    prefix = f"{PREFIX}{folder}/"
    seen: set[str] = set()
    changed: list[tuple[str, int, int, float, int, list[str], str, str]] = []
    for here, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(names):
            if name.startswith(".") or name.rpartition(".")[2].lower() not in audio.AUDIO:
                continue
            p = Path(here, name)
            rel = p.relative_to(root).as_posix()
            try:
                st = p.stat()
            except OSError:
                continue
            path, size, mtime = prefix + rel, st.st_size, int(st.st_mtime)
            seen.add(path)
            if old.get(path) != (size, mtime):
                changed.append((path, size, mtime, *read(p, rel)))
                if say and len(changed) % 500 == 0:
                    say(f"{len(seen)} files, {len(changed)} read")
    mine = [p for p in old if p.startswith(prefix)]
    if mine and not seen:
        raise RuntimeError(f"no audio files under {root} (not mounted?), keeping the last scan")
    if not accept and len(mine) >= SHRINK_FROM and len(seen) < SHRINK * len(mine):
        found = f"only {len(seen)} of the last scan's {len(mine)} files under {root}"
        raise RuntimeError(f"{found}, keeping the last scan. Gone for good: echolot library rescan --accept-missing")
    named = [(c[0], json.dumps(c[5], ensure_ascii=False), c[6], c[7]) for c in changed]
    with con:
        con.executemany(_FILE, [c[:5] for c in changed])
        con.executemany("INSERT OR REPLACE INTO existing (path, artists, title, isrc) VALUES (?, ?, ?, ?)", named)
    gone = [p for p in old if p not in seen]
    forget(con, gone)
    return f"{len(seen)} files, {len(changed)} new or changed, {len(gone)} gone"


def forget(con: sqlite3.Connection, paths: list[str]) -> None:
    """Drop files of your library from the index (only from it: the files stay)."""
    rows = [(p,) for p in paths if theirs(p)]
    with con:
        for table, column in (("files", "path"), ("existing", "path"), ("lossy_checks", "path")):
            con.executemany(f"DELETE FROM {table} WHERE {column} = ?", rows)
        con.executemany("DELETE FROM lossy_sourced WHERE stem = ?", [(p.rpartition(".")[0],) for (p,) in rows])


def entries(con: sqlite3.Connection) -> list[catalog.Entry]:
    """Your library's files as the catalog matches them: by the names in existing, not by their path. In Copy
    mode without the files copied in: their copy stands in for them, whatever the ranks say (a copy found a
    fake FLAC, or converted, must not send its song back to your file), until the file changes."""
    fakes = dict(con.execute(f"SELECT stem, source FROM lossy_sourced WHERE stem LIKE '{PREFIX}%'").fetchall())
    copy = options.get(con, options.Existing).mode == "copy"
    copied = json.loads(db.get_meta(con, COPIED) or "{}") if copy else {}
    sql = "SELECT f.path, f.size, f.duration, f.kbps, e.artists, e.title, e.isrc FROM files f JOIN existing e USING (path)"
    out = []
    for path, size, duration, kbps, artists, title, isrc in con.execute(sql):
        if copied.get(path) == size:
            continue
        stem = path.rpartition(".")[0]
        e = catalog.Entry(path, duration, kbps, stem in fakes, fakes.get(stem) or "")
        if e.ext in audio.AUDIO:  # (by its tags, and by its file name: tags of another release are common)
            artist, named = file_name(path)
            e.name([*json.loads(artists or "[]"), *([artist] if artist else [])], [title, named], isrc)
            out.append(e)
    return out


def counts(con: sqlite3.Connection) -> tuple[int, int]:
    """(files indexed, songs whose copy is one of them)."""
    files = con.execute(f"SELECT count(*) FROM files WHERE NOT {OWN}").fetchone()[0]
    songs = con.execute(f"SELECT count(*) FROM songs WHERE file LIKE '{PREFIX}%'").fetchone()[0]
    return files, songs
