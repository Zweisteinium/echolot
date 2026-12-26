"""Your music folder: music you already have, beside Echolot's. Echolot reads it and never writes there
(audio.guard refuses). Its files are rows of files, path "../<folder>/...", and of existing, with the names they
are matched by. Lists' songs match them like Echolot's own files. Copy mode files a copy in Echolot's folder."""

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echolot import db
from echolot.library import audio, catalog, rules
from echolot.settings import options

log = logging.getLogger(__name__)
PREFIX, OWN, COUNTED = catalog.YOURS, catalog.OWN, catalog.COUNTED
VARIOUS = {"various artists", "various", "va"}  # album artists that name no artist
OFFER = "existing_offer"  # meta: folders with music found while none is set
STATE = "existing_state"  # meta: what the last scan could not take
FIRST = "existing_first"  # meta: folder whose first scan is done, files seen later are new
SKIPPED = {"@eadir", "#recycle", "$recycle.bin", "lost+found", "system volume information"}  # a NAS's own folders
OTHERS = {
    "wma",
    "ape",
    "wv",
    "mpc",
    "dsf",
    "dff",
    "tta",
    "aif",
    "mka",
    "alac",
    "m4b",
}  # music the player has no part for
BATCH = 200  # files read, then stored
COPIED = "existing_copied"  # meta: {path: size} of files Copy mode filed a copy of
_NUMBER = re.compile(r"^\d{1,3}(?:[-.]\d{1,3})?\s*[-._)]?\s+")  # "01 ", "01 - ", "1-02. ": a track number


def theirs(path: str | None) -> bool:
    return bool(path) and path.startswith(PREFIX)


def setup(con: sqlite3.Connection, music: Path) -> None:
    """Guards the folders Echolot only reads (audio.READ_ONLY). Never one less while the process runs.
    Folder ".": all of the music directory but Echolot's own folders."""
    rel = f"substr(path, {len(PREFIX) + 1})"
    top = f"SELECT DISTINCT substr({rel}, 1, instr({rel}, '/') - 1) FROM existing WHERE instr({rel}, '/') > 1"
    names = {options.get(con, options.Existing).folder, *(n for (n,) in con.execute(top))}
    audio.OURS.update(p for o in options.OWN_FOLDERS for p in ((music / o).resolve(), (music / o).absolute()))
    for n in names:
        if n:
            audio.READ_ONLY.update(((music / n).resolve(), Path(os.path.abspath(music / n))))


def file_name(rel: str) -> tuple[str, str]:
    stem = _NUMBER.sub("", rel.rpartition("/")[2].rpartition(".")[0]).strip()
    artist, sep, title = stem.partition(" - ")
    return (artist.strip(), title.strip()) if sep and artist.strip() and title.strip() else ("", stem)


def names_of(rel: str, artists: list[str], title: str) -> tuple[list[str], str]:
    """From the tags, else "Artist - Title" in the file name, else the file name and first folder
    (<Artist>/<Album>/01 Title.flac)."""
    artists = [a for a in dict.fromkeys(a.strip() for a in artists) if a and a.lower() not in VARIOUS]
    if artists and title.strip():
        return artists, title.strip()
    artist, named = file_name(rel)
    if artist:
        return artists or [artist], title.strip() or named
    top = rel.split("/")[0] if "/" in rel else ""
    return artists or ([top] if top and top.lower() not in VARIOUS else []), title.strip() or named


@dataclass
class Tags:
    """What a file's header says."""

    duration: float
    kbps: int
    artists: list[str]
    title: str
    isrc: str = ""
    album: str = ""
    album_artist: str = ""
    released: str = ""
    track: int | None = None
    disc: int | None = None


def _number(text: str) -> int | None:
    """From "3" or "03/12"."""
    m = re.match(r"\s*(\d{1,4})", text)
    return int(m[1]) if m else None


def read(path: Path, rel: str) -> Tags:
    from mutagen import File

    try:
        m = File(path, easy=True)
    except Exception:
        m = None
    info = m.info if m is not None else None
    duration = float(getattr(info, "length", 0) or 0)
    kbps = int((getattr(info, "bitrate", 0) or 0) / 1000)
    if duration <= 0:
        duration, kbps = _measured(path)
    tags = m.tags if m is not None and m.tags is not None else {}

    def get(k: str) -> list[str]:
        try:
            return [text for v in (tags.get(k) or []) if (text := _text(v))]
        except Exception:  # a tag type without that key
            return []

    first = lambda k: (get(k) or [""])[0]  # noqa: E731
    artists, title = names_of(rel, get("artist") or get("albumartist"), first("title"))
    isrc = re.sub(r"[^0-9A-Z]", "", first("isrc").upper())
    released = m[0] if (m := re.match(r"\d{4}(-\d{2}(-\d{2})?)?", first("date") or first("originaldate"))) else ""
    album = {"album": first("album"), "album_artist": first("albumartist"), "released": released}
    places = {"track": _number(first("tracknumber")), "disc": _number(first("discnumber"))}
    return Tags(duration, kbps, artists, title, isrc, **album, **places)


def _text(value: Any) -> str:
    """No NUL or half characters, the database takes neither."""
    return str(value).replace("\0", " ").encode("utf-8", "ignore").decode().strip()


def _measured(path: Path) -> tuple[float, int]:
    if shutil.which("ffprobe") is None:
        return 0.0, 0
    try:
        out = audio._run([*audio.FIRST_STREAM, "format=duration,bit_rate", "-of", "json", str(path)], timeout=30).stdout
        found = json.loads(out or "{}").get("format") or {}
        return float(found.get("duration") or 0), int(float(found.get("bit_rate") or 0) / 1000)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return 0.0, 0


SHRINK, SHRINK_FROM = catalog.SHRINK, catalog.SHRINK_FROM  # a walk seeing far fewer files changes nothing
_FILE = (
    "INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, ?, ?, ?, ?) ON CONFLICT (path) DO UPDATE SET "
    "size = excluded.size, mtime = excluded.mtime, duration = excluded.duration, kbps = excluded.kbps"
)
_COLUMNS = ("artists", "title", "isrc", "album", "album_artist", "released", "track", "disc")
_NAMES = (  # picked is dropped for another song under the same path
    f"INSERT INTO existing (path, added, {', '.join(_COLUMNS)}) VALUES (?, ?{', ?' * len(_COLUMNS)}) "
    f"ON CONFLICT (path) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in _COLUMNS)}, "
    "picked = CASE WHEN existing.artists = excluded.artists AND existing.title = excluded.title THEN existing.picked END"
)


@dataclass
class Seen:
    files: dict[str, tuple[Path, str, int, int]] = field(
        default_factory=dict
    )  # files.path -> (file, in it, size, mtime)
    unread: list[str] = field(default_factory=list)  # not readable, as files.path
    other: Counter[str] = field(default_factory=Counter)  # unplayable music formats, by ending
    names: int = 0  # files whose name is not text


def _skipped(name: str) -> bool:
    return name.startswith(".") or name.lower() in SKIPPED


def _walk(music: Path, folder: str) -> Seen:
    root, seen, been = music / folder, Seen(), set()
    prefix = PREFIX if folder == "." else f"{PREFIX}{folder}/"
    ours = {(music / o).resolve() for o in options.OWN_FOLDERS}

    def refused(e: OSError) -> None:
        if Path(e.filename or root) == root:
            raise e
        seen.unread.append(prefix + Path(e.filename).relative_to(root).as_posix())

    for here, dirs, names in os.walk(root, onerror=refused, followlinks=True):
        place = Path(here).resolve()
        if place in been or place in ours:
            dirs[:] = []
            continue
        been.add(place)
        dirs[:] = sorted(d for d in dirs if not _skipped(d))
        for name in sorted(names):
            ext = name.rpartition(".")[2].lower()
            if name.startswith(".") or (ext not in audio.AUDIO and ext not in OTHERS):
                continue
            if ext not in audio.AUDIO:
                seen.other[ext] += 1
                continue
            p = Path(here, name)
            rel = p.relative_to(root).as_posix()
            try:
                rel.encode()
            except UnicodeEncodeError:  # neither the database nor a page can hold such a name
                seen.names += 1
                continue
            try:
                st = p.stat()
            except OSError:
                seen.unread.append(prefix + rel)
                continue
            seen.files[prefix + rel] = (p, rel, st.st_size, int(st.st_mtime))
    return seen


def scan(
    con: sqlite3.Connection,
    music: Path,
    folder: str,
    say: Callable[..., None] | None = None,
    accept: bool = False,
    stop: Callable[[], bool] = lambda: False,
) -> str:
    """Updates the index, reading only new or changed files, stored as it goes. A missing folder or far fewer files
    (not or half mounted) changes nothing. No folder set forgets all. `accept`: the files really were deleted."""
    rows = con.execute(
        f"SELECT f.path, f.size, f.mtime, e.album FROM files f LEFT JOIN existing e USING (path) WHERE NOT {OWN}"
    )
    old = {r[0]: (r[1], r[2]) if r[3] is not None else None for r in rows}  # None: read before albums were
    if not folder:
        forget(con, list(old))
        with con:
            con.execute("DELETE FROM meta WHERE key IN (?, ?)", (STATE, FIRST))
        return f"no folder set, {len(old)} files forgotten" if old else "off until a folder is set in Server settings"
    root = music / folder
    if not root.is_dir():
        raise FileNotFoundError(f"your music folder not found: {root} (not mounted?), keeping the last scan")
    seen = _walk(music, folder)
    prefix = PREFIX if folder == "." else f"{PREFIX}{folder}/"
    kept = {p for p in old if any(p == u or p.startswith(f"{u}/") for u in seen.unread)} if seen.unread else set()
    mine, there = [p for p in old if p.startswith(prefix)], len(seen.files) + len(kept)
    if mine and not there:
        raise RuntimeError(f"no audio files under {root} (not mounted?), keeping the last scan")
    if not accept and len(mine) >= SHRINK_FROM and there < SHRINK * len(mine):
        found = f"only {there} of the last scan's {len(mine)} files under {root}"
        raise RuntimeError(f"{found}, keeping the last scan. Gone for good: echolot library rescan --accept-missing")
    changed = [(path, *f) for path, f in seen.files.items() if old.get(path) != f[2:]]
    now = db.now() if db.get_meta(con, FIRST) == folder else ""
    for start in range(0, len(changed), BATCH):
        if stop():
            return f"{start} of {len(changed)} new or changed files read, the rest next time"
        if say:
            say(f"Reading your music folder: {start:,} of {len(changed):,}", start, len(changed))
        _keep(con, changed[start : start + BATCH], now)
    gone = [p for p in old if p not in seen.files and p not in kept]
    forget(con, gone)
    with con:
        state = {"other": dict(seen.other), "unread": seen.unread[:20], "unreadable": len(seen.unread)}
        db.set_meta(con, STATE, json.dumps(state | {"names": seen.names}))
        db.set_meta(con, FIRST, folder)
    out = f"{len(seen.files)} files, {len(changed)} new or changed, {len(gone)} gone"
    return out + (f", {len(seen.unread)} not readable" if seen.unread else "")


def _keep(con: sqlite3.Connection, files: list[tuple[str, Path, str, int, int]], now: str) -> None:
    read_now = [(path, size, mtime, read(p, rel)) for path, p, rel, size, mtime in files]
    names = [
        (path, now, json.dumps(t.artists, ensure_ascii=False), *(getattr(t, c) for c in _COLUMNS[1:]))
        for path, _, _, t in read_now
    ]
    with con:
        con.executemany(_FILE, [(path, size, mtime, t.duration, t.kbps) for path, size, mtime, t in read_now])
        con.executemany(_NAMES, names)


def forget(con: sqlite3.Connection, paths: list[str]) -> None:
    """Only from the index, the files stay."""
    rows = [(p,) for p in paths if theirs(p)]
    with con:
        for table, column in (("files", "path"), ("existing", "path"), ("lossy_checks", "path")):
            con.executemany(f"DELETE FROM {table} WHERE {column} = ?", rows)
        con.executemany("DELETE FROM lossy_sourced WHERE stem = ?", [(p.rpartition(".")[0],) for (p,) in rows])


def entries(con: sqlite3.Connection) -> list[catalog.Entry]:
    """Matched by names, not path. In Copy mode a copied file is left out until it changes: its copy, even if
    converted or found fake, must not send the song back to your file."""
    fakes = dict(con.execute(f"SELECT stem, source FROM lossy_sourced WHERE stem LIKE '{PREFIX}%'").fetchall())
    copy = options.get(con, options.Existing).mode == "copy"
    copied = json.loads(db.get_meta(con, COPIED) or "{}") if copy else {}
    names = "e.artists, e.title, e.isrc, e.picked"
    sql = f"SELECT f.path, f.size, f.duration, f.kbps, {names} FROM files f JOIN existing e USING (path)"
    out = []
    for path, size, duration, kbps, artists, title, isrc, picked in con.execute(sql):
        if copied.get(path) == size:
            continue
        stem = path.rpartition(".")[0]
        e = catalog.Entry(path, duration, kbps, stem in fakes, fakes.get(stem) or "")
        if e.ext in audio.AUDIO:  # by tags and file name, tags of another release are common
            artist, named = file_name(path)
            e.name([*json.loads(artists or "[]"), *([artist] if artist else [])], [title, named], isrc)
            e.picked = picked or ""
            e.apart = picked is not None or duration <= 0  # unreadable files have no length to match
            out.append(e)
    return out


COVERS = ("cover", "folder", "front", "album", "albumart")  # folder picture names, first one wins
PICTURE_MAX = 20_000_000  # bytes


def picture(path: Path) -> bytes | None:
    """cover.jpg and the like, for a file without its own picture."""
    try:
        with os.scandir(path.parent) as there:
            found = {f.name.lower(): f for f in there if f.name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))}
        named = (found.get(f"{name}{ext}") for name in COVERS for ext in (".jpg", ".jpeg", ".png", ".webp"))
        best = next((f for f in named if f), None)
        return Path(best.path).read_bytes() if best and best.stat().st_size <= PICTURE_MAX else None
    except OSError:
        return None


CLOSE_S, EDIT_S = 2, 45  # s: as long as the song, another edit of it


def pair(con: sqlite3.Connection, cat: catalog.Catalog, found: Mapping[str, list[str]]) -> None:
    """Stores per file the song it is (one on a list first) or may be. `found`: file -> matching songs."""
    theirs_ = [e for e in cat.entries if not e.own]
    if not theirs_:
        return
    wanted = {k for (k,) in con.execute("SELECT DISTINCT song_key FROM list_songs")}
    near = _near(con, [e for e in theirs_ if e.path not in found and not e.apart], wanted)
    old = {r[0]: (r[1], r[2]) for r in con.execute("SELECT path, song, near FROM existing")}
    changed = []
    for e in theirs_:
        songs = found.get(e.path) or []
        now = (next((k for k in songs if k in wanted), songs[0] if songs else None), near.get(e.path))
        if old.get(e.path) != now:
            changed.append((*now, e.path))
    with con:
        con.executemany("UPDATE existing SET song = ?, near = ? WHERE path = ?", changed)


def _near(con: sqlite3.Connection, files: list[catalog.Entry], wanted: set[str]) -> dict[str, str]:
    """File -> a missing song it may be, for the user to decide."""
    if not files:
        return {}
    named, titled = defaultdict(list), defaultdict(list)
    sql = "SELECT key, artist, artists, title, length FROM songs WHERE file IS NULL AND service != 'local'"
    for s in con.execute(sql):
        if s["key"] not in wanted or not s["length"] or not (tk := rules.title_key(s["title"])):
            continue
        titled[tk].append(s)
        for ak in {k for a in [s["artist"], *json.loads(s["artists"] or "[]")] for k in rules.artist_keys(a)}:
            named[(ak, tk)].append(s)
    out = {}
    for e in files:
        best: list[tuple[float, str]] = []
        for s in (s for tk in e.tkeys for ak in e.akeys for s in named.get((ak, tk), ())):
            off, same = abs(e.duration - s["length"]), e.vwords == rules.version_words(s["title"])
            if off <= (EDIT_S if same else CLOSE_S):
                best.append((off, s["key"]))
        for s in (s for tk in e.tkeys if not best and len(tk) >= 6 for s in titled.get(tk, ())):
            off = abs(e.duration - s["length"])
            if off <= CLOSE_S and (not e.akeys or any(rules.alike_names(a, s["artist"]) for a in e.artists)):
                best.append((off, s["key"]))
        if best:
            out[e.path] = min(best)[1]
    return out


def pick(con: sqlite3.Connection, path: str, song: str | None) -> bool:
    """`song`: a key, '' none of them, None ask again. False: no such file or song."""
    if song and con.execute("SELECT 1 FROM songs WHERE key = ? AND service != 'local'", (song,)).fetchone() is None:
        return False
    with con:
        sql = "UPDATE existing SET picked = ?, near = NULL WHERE path = ?"
        done = con.execute(sql, (song, path)).rowcount
    if done:
        catalog.match_songs(con)
    return bool(done)


def as_song(con: sqlite3.Connection, path: str) -> str | None:
    """The song of a file that has none, so it can go on a playlist: by the tags of your music folder's, by the path
    of the library's (catalog.refresh finds it there again)."""
    if not theirs(path):
        filed = con.execute("SELECT duration FROM files WHERE path = ?", (path,)).fetchone()
        if filed is None or catalog.unreleased(path):
            return None
        artist, title = catalog.named(path)
        with con:
            return _song_for(con, path, (artist, title, "", filed["duration"], json.dumps([artist])), "")
    row = con.execute(
        "SELECT e.*, f.duration FROM existing e JOIN files f USING (path) WHERE path = ?", (path,)
    ).fetchone()
    if row is None:
        return None
    if row["song"]:
        return row["song"]
    artist = ", ".join(json.loads(row["artists"])) or catalog.NO_ARTIST
    about = (artist, row["title"], row["album"] or "", row["duration"], row["artists"])
    with con:
        key = _song_for(con, path, about, row["isrc"])
        con.execute("UPDATE existing SET picked = ?, song = ?, near = NULL WHERE path = ?", (key, key, path))
    return key


def _song_for(con: sqlite3.Connection, path: str, about: tuple, isrc: str) -> str:
    key = f"discover:{hashlib.sha256(path.encode()).hexdigest()[:16]}"
    con.execute(
        "INSERT OR IGNORE INTO songs (key, service, artist, title, album, length, artists, isrc, file) "
        "VALUES (?, 'discover', ?, ?, ?, ?, ?, nullif(?, ''), ?)",
        (key, *about, isrc, path),
    )
    return key


def state(con: sqlite3.Connection) -> dict[str, Any]:
    kept = {"other": {}, "unread": [], "unreadable": 0, "names": 0} | json.loads(db.get_meta(con, STATE) or "{}")
    broken = con.execute("SELECT count(*) FROM existing JOIN files USING (path) WHERE duration <= 0").fetchone()[0]
    return kept | {"broken": broken}


LOOK_S = 1.0  # s for a look for folders with music


def suggest(music: Path) -> list[tuple[str, int]]:
    until, out, loose = time.monotonic() + LOOK_S, [], 0
    try:
        tops = sorted(os.scandir(music), key=lambda d: d.name)
    except OSError:
        return []
    for top in tops:
        if _skipped(top.name) or top.name in options.OWN_FOLDERS:
            continue
        if not top.is_dir():
            loose += top.name.rpartition(".")[2].lower() in audio.AUDIO
        elif n := _some(Path(top.path), until):
            out.append((top.name, n))
    if loose or len(out) > 3:
        return [(".", loose + sum(n for _, n in out))]
    return sorted(out, key=lambda f: -f[1])


def _some(folder: Path, until: float) -> int:
    n = 0
    for _, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not _skipped(d)]
        n += sum(not x.startswith(".") and x.rpartition(".")[2].lower() in audio.AUDIO for x in names)
        if time.monotonic() > until:
            break
    return n


def counts(con: sqlite3.Connection) -> dict[str, int]:
    sql = "SELECT count(*), count(song), count(CASE WHEN song IS NULL THEN near END) FROM existing"
    files, found, unsure = con.execute(f"{sql} JOIN files USING (path) WHERE duration > 0").fetchone()
    playing = con.execute(f"SELECT count(*) FROM songs WHERE file LIKE '{PREFIX}%'").fetchone()[0]
    return {"files": files, "playing": playing, "found": found, "unsure": unsure, "only": files - found - unsure}
