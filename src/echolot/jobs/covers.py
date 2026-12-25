"""The covers jobs (rule: library/covers). `run` covers the files not done yet, keeping old pictures in
<data>/cover-backups and noting done files in done.txt, `run_all` every file, `resync` after the Covers switch."""

import contextlib
import datetime
import logging
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import audio, catalog, existing, filing, tagging
from echolot.library.covers import Covers, fill_listed, journal, keeps
from echolot.services import deezer, spotify
from echolot.services import soundcloud as sc_api

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
KINDS = ("flac", "mp3", "m4a", "opus", "ogg")  # embeddable (not WAV)
NOTHING = "nothing to do"
LATELY = datetime.timedelta(days=14)  # a file filed this recently without its cover gets it unasked


def _done(data: Path) -> set[str]:
    path = journal(data)
    return set(path.read_text(encoding="utf-8").splitlines()) if path.exists() else set()


def _missed(con: sqlite3.Connection, data: Path) -> list[str]:
    """Recently filed files whose cover did not come (Spotify resting, network down)."""
    lately = "SELECT path FROM events WHERE action IN ('new', 'upgrade') AND ts >= ?"
    sql = f"SELECT path FROM files WHERE {existing.OWN} AND path IN ({lately}) AND path NOT LIKE ? AND mtime < ? ORDER BY path"
    since = db.now(-LATELY)
    rows = con.execute(sql, (since, f"{catalog.UNRELEASED}/%", time.time() - SETTLED)).fetchall()
    done = _done(data) if rows else set()
    return [r[0] for r in rows if r[0] not in done]


def waits(con: sqlite3.Connection, run: "Run") -> bool:
    return db.get_meta(con, MODE) != _mode(con) or bool(_missed(con, run.data))


def run(run: "Run") -> str:
    """First the Covers switch (resync), then missed covers. By hand: every file never done."""
    with contextlib.closing(run.connect()) as con:
        switch = db.get_meta(con, MODE) != _mode(con)
        only = None if run.trigger == "manual" else _missed(con, run.data)
    parts = [resync(run)] if switch else []
    if not (run.left or run.stop.is_set() or (parts and only == [])):
        parts.append(_cover(run, only))
    return "; ".join(p for p in parts if p != NOTHING) or NOTHING


def _cover(run: "Run", only: list[str] | None = None) -> str:
    backups = run.data / "cover-backups"
    backups.mkdir(parents=True, exist_ok=True)
    done_list, done = journal(run.data), _done(run.data)
    with contextlib.closing(run.connect()) as con:
        covers = Covers(con, run)
        own = f"SELECT path FROM files WHERE {existing.OWN} ORDER BY path"
        files = [r[0] for r in con.execute(own)] if only is None else only
        todo = run.todo([rel for rel in files if rel not in done], str)
        counts = {"replaced": 0, "right already": 0, "no cover found": 0, "failed": 0, "retagged": 0}
        resting = ""
        with done_list.open("a", encoding="utf-8") as log_done:
            for rel in run.each(todo, str):
                try:
                    outcome, retagged = _dress(run, con, covers, rel, backups)
                except spotify.SpotifyResting as e:
                    resting = f"Spotify asked to wait until {e.when}: the rest waits"
                    break
                counts["retagged"] += retagged
                if outcome in ("replaced", "failed"):
                    run.note(f"{rel}: {outcome}")
                counts[outcome] = counts.get(outcome, 0) + 1
                run.handled.add(rel)
                if outcome not in ("failed", "just changed"):
                    log_done.write(rel + "\n")
                    log_done.flush()
    said = [f"{v} {k}" for k, v in counts.items() if v] + ([resting] if resting else [])
    left = f"; {run.left} left" if run.left else ""
    return ", ".join(said) + left if said else NOTHING


def run_all(job: "Run") -> str:
    """Every file again. A stopped or crashed run resumes its done list, a new one clears it."""
    if job.budget is None:
        journal(job.data).unlink(missing_ok=True)
    return _cover(job)


# ---- the Covers switch

SETTLED = 600  # s a file must be unchanged, else it waits for the next run
MODE = "covers_mode"  # meta: listed or original as the library is now ('': unknown, switch under way or older library)
FAILURES = 3  # files failing in a row end a switch's run


def _mode(con: sqlite3.Connection) -> str:
    return "listed" if tagging.as_listed(con) else "original"


def switched(con: sqlite3.Connection) -> list[str]:

    def way(rel: str, listed: bool) -> tuple[str, str] | None:
        song = tagging.lead(con, rel, listed=listed)
        own = tagging.release_of(con, song, listed) if song is not None else None
        return (song["key"], own["album_id"] if own else "") if song is not None else None

    files = con.execute(f"SELECT path FROM files WHERE {existing.OWN} ORDER BY path")
    return [rel for (rel,) in files if way(rel, True) != way(rel, False)]


def fill_shown(con: sqlite3.Connection, run: "Run") -> int:
    """Daily: fill the unknown covers of list releases the pages show. Returns how many songs were asked."""
    waiting = "SELECT 1 FROM song_releases WHERE listed = 'own' AND listed_image IS NULL LIMIT 1"
    if spotify.resting_until(con) > time.time() or not con.execute(waiting).fetchone():
        return 0
    try:
        return fill_listed(con, Covers(con, run))
    except spotify.SpotifyError as e:
        log.info("the covers of the list releases: %s", e)
        return 0


def switch_journal(data: Path) -> Path:
    """mode on the first line, then one file per line"""
    return data / "cover-backups" / "switched.txt"


def resync(run: "Run") -> str:
    """Apply the Covers switch to the files it changes. Resumable through switch_journal, MODE is set once all are
    done."""
    backups = run.data / "cover-backups"
    backups.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(run.connect()) as con:
        mode = _mode(con)
        if db.get_meta(con, MODE) == mode:
            return NOTHING
        with con:
            db.set_meta(con, MODE, "")  # under way, so a stop or a switch back finds it
        covers = Covers(con, run)
        try:
            asked = fill_listed(con, covers)
        except spotify.SpotifyError as e:
            run.note(f"Spotify: {e}. The switch waits for the next try")
            return "Spotify failed: tried again in an hour"
        journal_path = switch_journal(run.data)
        lines = journal_path.read_text(encoding="utf-8").splitlines() if journal_path.exists() else []
        if not lines or lines[0] != mode:
            lines = [mode]
            journal_path.write_text(mode + "\n", encoding="utf-8")
        todo = run.todo([rel for rel in switched(con) if rel not in set(lines[1:])], str)
        counts: Counter[str] = Counter()
        failed, through, resting = 0, False, ""
        with journal_path.open("a", encoding="utf-8") as noted:
            for n, rel in enumerate(todo, 1):
                if run.ending(n, len(todo)):
                    break
                run.say(f"{run.of(n, len(todo))}: {rel}", n - 1, len(todo))
                try:
                    outcome, retagged = _dress(run, con, covers, rel, backups)
                except spotify.SpotifyResting as e:
                    resting = f"Spotify asked to wait until {e.when}: the rest waits"
                    break
                counts[outcome] += 1
                counts["retagged"] += retagged
                failed = failed + 1 if outcome == "failed" else 0
                if outcome in ("failed", "just changed"):
                    run.note(f"{rel}: {outcome}")
                    if failed >= FAILURES:
                        run.note("Covers keep failing: the rest waits for the next try")
                        break
                    continue
                run.handled.add(rel)
                noted.write(rel + "\n")
                noted.flush()
            else:
                through = True  # not stopped, given way or failed
        if through and not counts["failed"] and not counts["just changed"]:
            with con:
                db.set_meta(con, MODE, mode)
    looked = [f"{asked} songs' playlist releases looked up"] if asked else []
    after = looked + ([resting] if resting else []) + ([f"{run.left} left"] if run.left else [])
    parts = [f"{v} {k}" for k, v in counts.items() if v] + after
    return ", ".join(parts) or NOTHING


def _dress(run: "Run", con: sqlite3.Connection, covers: Covers, rel: str, backups: Path) -> tuple[str, bool]:
    """Cover then release tags. One file's trouble ends no run, SpotifyResting does."""
    try:
        outcome = _one(run, con, covers, rel, backups)
        return outcome, outcome not in ("failed", "just changed", "unreadable") and _retag(run, con, rel, backups)
    except spotify.SpotifyResting:
        raise
    except Exception:
        log.exception("cover of %s", rel)
        return "failed", False


def _retag(run: "Run", con: sqlite3.Connection, rel: str, backups: Path) -> bool:
    """Old tags are kept first. Not a file whose tags name another song (tagging.conflict)."""
    path = run.paths.tracks / rel
    if not tagging.supported(path) or (tags := tagging.for_file(con, rel, path)) is None:
        return False
    now = tagging.read(path)
    if (not now["download"] and tagging.names_another(now["title"], tags)) or not tagging.differs(path, tags):
        return False
    with (backups / "tags.jsonl").open("a", encoding="utf-8") as f:
        f.write(tagging.backup_line(rel, path) + "\n")
    with filing.LOCK:
        tagging.write(path, tags)
    return True


def _one(run: "Run", con: sqlite3.Connection, covers: Covers, rel: str, backups: Path) -> str:
    path = run.paths.tracks / rel
    song = tagging.lead(con, rel)
    if song is None or path.suffix.lower().lstrip(".") not in KINDS or not path.is_file():
        return "no cover found"
    if time.time() - path.stat().st_mtime < SETTLED:
        return "just changed"
    try:
        jpg = covers.of(song)
    except spotify.SpotifyResting:
        raise
    except (spotify.SpotifyError, sc_api.SoundCloudError, deezer.DeezerError, OSError) as e:
        log.info("cover of %s: %s", rel, e)
        return "failed"
    if not jpg:
        return "no cover found"
    old = audio.picture(path)
    if old == jpg or keeps(old, jpg):
        return "right already"
    if old:
        backup = backups / f"{rel}.{'png' if old[:4] == b'\x89PNG' else 'jpg'}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            backup.write_bytes(old)
    with filing.LOCK:
        if audio.embed_cover(path, jpg, replace=True):
            return "replaced"
    return "failed" if audio.probe(path)[0] else "unreadable"  # a broken file: retrying changes nothing
