"""The covers jobs: every library file gets its song's cover (library/covers: the rule). `run` gives it to the files not
done yet (new ones get it when filed: library/arrivals), keeping the old picture in <data>/cover-backups/<file>.jpg
and noting the files done in done.txt, so a stopped run goes on where it was; `run_all` to every file again; `resync`
to the files a switch of the setting changes. A file changed in the last 10 minutes waits.
"""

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
KINDS = ("flac", "mp3", "m4a", "opus", "ogg")  # the files a cover is embedded in (a WAV keeps none)
NOTHING = "nothing to do"
LATELY = datetime.timedelta(days=14)  # a file filed since without its cover gets it without asking (waits)


def _done(data: Path) -> set[str]:
    path = journal(data)
    return set(path.read_text(encoding="utf-8").splitlines()) if path.exists() else set()


def _missed(con: sqlite3.Connection, data: Path) -> list[str]:
    """The files filed LATELY whose cover did not come then (Spotify resting, the network down)."""
    lately = "SELECT path FROM events WHERE action IN ('new', 'upgrade') AND ts >= ?"
    sql = f"SELECT path FROM files WHERE {existing.OWN} AND path IN ({lately}) AND path NOT LIKE ? AND mtime < ? ORDER BY path"
    since = db.now(-LATELY)
    rows = con.execute(sql, (since, f"{catalog.UNRELEASED}/%", time.time() - SETTLED)).fetchall()
    done = _done(data) if rows else set()
    return [r[0] for r in rows if r[0] not in done]


def waits(con: sqlite3.Connection, run: "Run") -> bool:
    """Whether files wait for a cover: of the release the Covers switch gives them, or one that did not come."""
    return db.get_meta(con, MODE) != _mode(con) or bool(_missed(con, run.data))


def run(run: "Run") -> str:
    """Covers: first what the Covers switch changed (resync), then the files that missed theirs (_missed). By hand
    every library file never done."""
    with contextlib.closing(run.connect()) as con:
        switch = db.get_meta(con, MODE) != _mode(con)
        only = None if run.trigger == "manual" else _missed(con, run.data)
    parts = [resync(run)] if switch else []
    if not (run.left or run.stop.is_set() or (parts and only == [])):
        parts.append(_cover(run, only))
    return "; ".join(p for p in parts if p != NOTHING) or NOTHING


def _cover(run: "Run", only: list[str] | None = None) -> str:
    """Give the library files not done yet their song's cover (see the module); `only`: these."""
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
                except spotify.SpotifyResting as e:  # (every file after it would wait too)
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
    """Replace all covers: every library file its song's cover again, done before or not (the list of the files done
    starts anew, so Covers by hand goes on from a stopped run; one that goes on, also after a crash, keeps it)."""
    if job.budget is None:
        journal(job.data).unlink(missing_ok=True)
    return _cover(job)


# ---------------------------------------------------------------- the Covers switch

SETTLED = 600  # s since a file changed until a cover goes in: just filed or retagged, it waits for the next run
MODE = "covers_mode"  # meta: listed or original, as the library's covers and album tags are ('' or none: not
# known, while a switch is under way or for a library from before the switch)
FAILURES = 3  # files in a row failing end a switch's run (Spotify resting, the network down)


def _mode(con: sqlite3.Connection) -> str:
    return "listed" if tagging.as_listed(con) else "original"


def switched(con: sqlite3.Connection) -> list[str]:
    """The files whose cover and album tags the Covers switch changes: of another song or another release
    either way (tagging.lead, tagging.release_of)."""

    def way(rel: str, listed: bool) -> tuple[str, str] | None:
        song = tagging.lead(con, rel, listed=listed)
        own = tagging.release_of(con, song, listed) if song is not None else None
        return (song["key"], own["album_id"] if own else "") if song is not None else None

    files = con.execute(f"SELECT path FROM files WHERE {existing.OWN} ORDER BY path")
    return [rel for (rel,) in files if way(rel, True) != way(rel, False)]


def fill_shown(con: sqlite3.Connection, run: "Run") -> int:
    """Once a day (upkeep): the covers of the list releases the pages show, where not known yet (fill_listed:
    from before they were noted), while Spotify answers. How many songs were asked about."""
    waiting = "SELECT 1 FROM song_releases WHERE listed = 'own' AND listed_image IS NULL LIMIT 1"
    if spotify.resting_until(con) > time.time() or not con.execute(waiting).fetchone():
        return 0
    try:
        return fill_listed(con, Covers(con, run))
    except spotify.SpotifyError as e:
        log.info("the covers of the list releases: %s", e)
        return 0


def switch_journal(data: Path) -> Path:
    """The files done for a switch: its mode on the first line, then one file per line."""
    return data / "cover-backups" / "switched.txt"


def resync(run: "Run") -> str:
    """After the Covers switch (options.Files.covers_as_listed): the files whose cover and album tags it
    changes (switched) get them, the rest stay; first what the songs' list releases are, where not known yet
    (fill_listed). Done files are noted (switch_journal), so a stopped run goes on where it was (upkeep starts
    it again: JobInfo.waits); MODE is set once all are done. Spotify failing FAILURES times in a row ends the run."""
    backups = run.data / "cover-backups"
    backups.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(run.connect()) as con:
        mode = _mode(con)
        if db.get_meta(con, MODE) == mode:
            return NOTHING
        with con:
            db.set_meta(con, MODE, "")  # under way: a stop, or a switch back meanwhile, finds it so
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
                through = True  # (not stopped, given way or ended by failures)
        if through and not counts["failed"] and not counts["just changed"]:
            with con:
                db.set_meta(con, MODE, mode)
    looked = [f"{asked} songs' playlist releases looked up"] if asked else []
    after = looked + ([resting] if resting else []) + ([f"{run.left} left"] if run.left else [])
    parts = [f"{v} {k}" for k, v in counts.items() if v] + after
    return ", ".join(parts) or NOTHING


def _dress(run: "Run", con: sqlite3.Connection, covers: Covers, rel: str, backups: Path) -> tuple[str, bool]:
    """A file's cover (_one), then the tags of its release (_retag): what came of the cover, whether it was
    retagged. One file's trouble (a cut-off download, a tag mutagen can't read) ends no run; SpotifyResting does."""
    try:
        outcome = _one(run, con, covers, rel, backups)
        return outcome, outcome not in ("failed", "just changed", "unreadable") and _retag(run, con, rel, backups)
    except spotify.SpotifyResting:
        raise
    except Exception:
        log.exception("cover of %s", rel)
        return "failed", False


def _retag(run: "Run", con: sqlite3.Connection, rel: str, backups: Path) -> bool:
    """The file's tags of the release its cover is of (tagging.for_file), the old ones kept in
    cover-backups/tags.jsonl first; not a file whose tags name another song (tagging.conflict)."""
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
        return "just changed"  # just filed or retagged: the next run
    try:
        jpg = covers.of(song)
    except spotify.SpotifyResting:  # Spotify asked to wait: the run ends (run, run_all)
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
    return "failed" if audio.probe(path)[0] else "unreadable"  # (a broken file: trying again changes nothing)
