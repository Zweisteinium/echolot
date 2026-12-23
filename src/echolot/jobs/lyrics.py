"""Lyrics for the library (library/lyrics): each song's file gets the song's lyrics from LRCLIB when they
surely are its own, embedded where Navidrome and other players read them (synced ones as LRC lines). A file
with lyrics of its own keeps them. One LRCLIB has none for is asked again after AGAIN (LRCLIB grows); a file
changed in the last QUIET seconds waits (it may be being filed or tagged); one that changes later is looked
at again. The newest files first, at most PER_RUN a run; LRCLIB failing FAILURES times in a row ends it. A
file LRCLIB failed on is asked again the next day, so it can't hold up the others run after run.

A file just filed is looked up right away (arrived, from acquire.finish), by a thread of its own so filing doesn't
wait: one at a time, each question to LRCLIB given QUICK seconds. One LRCLIB fails on then, and one that waits in
Review (it may be another song), is left to the job."""

import datetime
import logging
import queue
import sqlite3
import threading
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import audio, catalog, filing, lyrics, review
from echolot.services import lrclib
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

KINDS = ("flac", "mp3", "m4a", "opus", "ogg")  # the files lyrics are embedded in (audio.write_lyrics)
PER_RUN = 500
AGAIN = datetime.timedelta(days=30)
QUIET = 600  # s
FAILURES = 3
WRITTEN = ("synced", "plain")  # states of lyrics Echolot wrote
ANSWERS = (*WRITTEN, "instrumental", "none")  # what LRCLIB answered
QUICK = 8  # s: LRCLIB's time for each question about a file just filed (arrived)

log = logging.getLogger(__name__)


def waits(con: sqlite3.Connection, run: "Run") -> bool:
    """Switched on (Server settings, Files), and files wait to be looked at."""
    return options.get(con, options.Files).lyrics and bool(_todo(con, run))


def _todo(con: sqlite3.Connection, run: "Run") -> list[sqlite3.Row]:
    """The files due, but for those in Review: they may be another song."""
    rows = due(con)
    confirm = {i.event["path"] for i in review.items(con, run.paths.music)["filed"]} if rows else set()
    return [r for r in rows if r["path"] not in confirm]


def run(run: "Run") -> str:
    con = run.connect()
    try:
        if not options.get(con, options.Files).lyrics:
            return "off (Server settings, Files)"
        with con:
            con.execute("DELETE FROM lyrics WHERE path NOT IN (SELECT path FROM files)")
        todo = run.todo(_todo(con, run), lambda r: r["path"])[:PER_RUN]
        counts: Counter[str] = Counter()
        failed, stopped = 0, ""
        for n, row in enumerate(todo, 1):
            if run.ending(n, len(todo)):
                break
            run.say(f"{run.of(n, len(todo))}: {row['path']}", n - 1, len(todo))
            try:
                outcome = _one(run.paths.tracks, con, row)
            except OSError as e:  # (audio.write_lyrics: a full or read-only disk)
                stopped = f"The library can't be written ({e.strerror})"
                run.note(f"{stopped}: the rest waits for the next run")
                break
            counts[outcome] += 1
            if outcome == "failed":
                failed += 1
            elif outcome in ANSWERS:
                failed = 0
            if outcome in WRITTEN:
                run.note(f"{row['path']}: {outcome} lyrics")
            if failed >= FAILURES:
                run.note("LRCLIB is failing: the rest waits for the next run")
                break
            if outcome != "failed":
                run.handled.add(row["path"])
    finally:
        con.close()
    message = _message(counts, run.left)
    return f"{message}. {stopped}" if stopped and counts else stopped or message


def due(con: sqlite3.Connection, path: str = "") -> list[sqlite3.Row]:
    """The files to look at, the newest first: never looked at, changed since, or without lyrics on LRCLIB (or
    unreadable) a while ago. One song per file (a Spotify one first: its names and album are the release's),
    never one that took the file as a close match (another version: its names would find the wrong lyrics).
    `path`: only that file."""
    again = _again()
    kinds = " OR ".join(f"lower(f.path) LIKE '%.{k}'" for k in KINDS)
    one = " AND f.path = ?" if path else ""
    rows = con.execute(
        "SELECT f.path, f.size, f.mtime, f.duration, s.key, s.service, s.artist, s.artists, s.title, s.album, "
        "s.artist_alias, r.album AS own_album, l.state, l.size AS seen_size, l.mtime AS seen_mtime, "
        "l.song_key AS seen_key, l.checked "
        "FROM files f JOIN songs s ON s.file = f.path LEFT JOIN song_releases r ON r.song_key = s.key "
        "LEFT JOIN lyrics l ON l.path = f.path "
        f"WHERE ({kinds}) AND s.service != ? AND f.duration > 0 AND NOT s.close_match AND f.path NOT LIKE '../%' "
        "AND (l.path IS NULL "
        "OR l.size != f.size OR l.mtime != f.mtime OR (l.state IN ('none', 'unreadable') AND l.checked < ?) "
        f"OR (l.state = 'failed' AND l.checked < ?)){one} ORDER BY f.mtime DESC, s.service != 'spotify', s.key",
        (catalog.LOCAL, again, datetime.date.today().isoformat(), *([path] if path else [])),
    ).fetchall()
    seen: set[str] = set()
    return [r for r in rows if not (r["path"] in seen or seen.add(r["path"]))]


def _one(tracks: Path, con: sqlite3.Connection, row: sqlite3.Row, arrived: bool = False) -> str:
    """Look at one file; what came of it (synced, plain, instrumental, none, own, kept, failed, or why it
    waits). `arrived`: just filed and tagged (arrived), so not waiting for it to settle; LRCLIB failing on it
    is not noted (the job asks the same day)."""
    path = tracks / row["path"]
    now = _size_mtime(path)
    if now is None:
        return "gone"
    if not arrived and (time.time() - now[1] < QUIET or now != (row["size"], row["mtime"])):
        return "waits"  # being filed or tagged, or changed since the library's last scan (Echolot's lyrics too)
    have = audio.read_lyrics(path)
    if have is None:
        _note(con, row, "unreadable", "", now)  # (not asked again each run; when it changes, or in a while)
        return "unreadable"
    if have:  # its own, or the ones Echolot wrote (a retag changed the file since)
        state = row["state"] if row["state"] in WRITTEN else "own"
        _note(con, row, state, None, now)
        return "kept" if state in WRITTEN else "own"
    if row["state"] in ("instrumental", "none") and row["seen_key"] == row["key"] and row["checked"] >= _again():
        with con:  # a retag of the same song, still without lyrics: LRCLIB answered lately (asked again in AGAIN)
            con.execute("UPDATE lyrics SET size = ?, mtime = ? WHERE path = ?", (*now, row["path"]))
        return "kept"
    try:
        found = lyrics.find(row, row["duration"], row["own_album"])
    except lrclib.LrclibError:
        if not arrived:
            _note(con, row, "failed", "", now)  # asked again tomorrow (due)
        return "failed"
    if found is None or found.kind == "instrumental":
        _note(con, row, found.kind if found else "none", found.source if found else "", now)
        return found.kind if found else "none"
    with filing.LOCK:  # (filing may have put another file there since: its length was not the one asked for)
        if _size_mtime(path) != now:
            return "waits"
        written = audio.write_lyrics(path, found.text)
        after = _size_mtime(path)
    if not written or after is None:
        _note(con, row, "unreadable", "", now)
        return "unreadable"
    _note(con, row, found.kind, found.source, after)
    return found.kind


_arrivals: queue.Queue[tuple[Path, filing.Paths, str]] = queue.Queue()  # (database, paths, file) for _look_ups
_thread: list[threading.Thread] = []
_starting = threading.Lock()


def arrived(con: sqlite3.Connection, paths: filing.Paths, rel: str) -> None:
    """A file just filed and tagged (`rel`, in the library): its lyrics are looked up beside (_look_ups)."""
    if not options.get(con, options.Files).lyrics:
        return
    database = con.execute("PRAGMA database_list").fetchone()[2]
    if not database:  # (a database in memory: no other connection reaches it)
        return
    _arrivals.put((Path(database), paths, rel))
    with _starting:
        if not (_thread and _thread[0].is_alive()):
            _thread[:] = [threading.Thread(target=_look_ups, name="lyrics-arrived", daemon=True)]
            _thread[0].start()


def _look_ups() -> None:
    """The files that arrived, one at a time; what is left when Echolot stops waits for the job."""
    while True:
        database, paths, rel = _arrivals.get()
        try:
            con = db.connect(database)
            try:
                outcome = look_up(con, paths, rel)
            finally:
                con.close()
            log.info("lyrics of %s: %s", rel, outcome)
        except Exception:
            log.exception("lyrics of %s", rel)


def look_up(con: sqlite3.Connection, paths: filing.Paths, rel: str) -> str:
    """The lyrics of a file just filed (_one), unless it waits in Review; what came of it."""
    row = next(iter(due(con, rel)), None)
    if row is None:
        return "nothing to do"  # no file for lyrics, a close match, or one looked at already
    if rel in {i.event["path"] for i in review.items(con, paths.music)["filed"]}:
        return "waits in Review"
    with lrclib.quick(QUICK):
        return _one(paths.tracks, con, row, arrived=True)


def _again() -> str:
    """The day before which a file without lyrics on LRCLIB is asked about again."""
    return (datetime.date.today() - AGAIN).isoformat()


def _size_mtime(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, int(st.st_mtime)


def _note(con: sqlite3.Connection, row: sqlite3.Row, state: str, source: str | None, seen: tuple[int, int]) -> None:
    """Store what came of a file, with the size and mtime it had (`source` None: the one stored stays)."""
    today = datetime.date.today().isoformat()
    with con:
        con.execute(
            "INSERT INTO lyrics (path, song_key, state, source, size, mtime, checked) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (path) DO UPDATE SET song_key = excluded.song_key, state = excluded.state, "
            "source = coalesce(?, lyrics.source), size = excluded.size, mtime = excluded.mtime, "
            "checked = excluded.checked",
            (row["path"], row["key"], state, source or "", *seen, today, source),
        )


def _message(counts: Counter[str], left: int) -> str:
    named = {"synced": "synced", "plain": "plain", "instrumental": "instrumental", "none": "none on LRCLIB"}
    named |= {"own": "had their own", "kept": "kept", "failed": "LRCLIB failed", "unreadable": "unreadable"}
    parts = [f"{counts[k]} {label}" for k, label in named.items() if counts[k]]
    if left:
        parts.append(f"{left} left")
    return ", ".join(parts) or "nothing to do"
