"""Starts due jobs (schedule.py), each in its own thread, one at a time per resource. A lower priority run gives
way
to a higher one and later goes on without its done songs (meta "resume", survives a restart). Pausing also makes
runs give way. A run cut off by a stop goes on after the restart, one cut off by a crash once."""

import collections
import contextlib
import datetime
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

from echolot import db
from echolot.config import Settings
from echolot.jobs import (
    acquire,
    artists,
    availability,
    bandcamp,
    bus,
    covers,
    deezer,
    discogs,
    existing,
    faces,
    filetags,
    genres,
    lists,
    lossycheck,
    loudness,
    lyrics,
    notices,
    schedule,
    soundcloud,
    youtube,
)
from echolot.library import (
    catalog,
    credits,
    exports,
    filing,
    history,
    named,
    originals,
    playlists,
    recordings,
    review,
    stars,
)
from echolot.library import existing as existing_library
from echolot.library import loudness as levels
from echolot.services import navidrome, slskd, soulseek
from echolot.settings import auth, options, sources
from echolot.settings.vault import Vault

log = logging.getLogger(__name__)
TICK = 20  # s between looks at the schedule
RESUME = "resume"  # meta key of Worker.resume
RESUME_FOR = "resume_for"  # meta key of Worker.resume_for
CRASHED = "crashed"  # meta key: jobs going on after a crash that have not ended a run since
INTERRUPTED = "interrupted (Echolot stopped)"
EXPECTED = (soulseek.DaemonError, availability.NothingChecked)  # one line, no traceback


class Run:
    """What job functions get."""

    def __init__(self, job: schedule.JobInfo, settings: Settings, vault: Vault, trigger: str) -> None:
        self.job, self.settings, self.vault, self.trigger = job, settings, vault, trigger
        self.stop = threading.Event()
        self.progress = ""
        self.done = self.total = 0  # total 0: unknown
        self.log: collections.deque[tuple[str, str]] = collections.deque(maxlen=bus.LOG_LINES)
        self.lines = 0
        self._noted = threading.Lock()
        self.started = db.now()
        self.after: set[str] = set()
        self.give_way = threading.Event()  # end after the songs in progress
        self.budget: int | None = None  # songs left by the run that gave way (None: the job's batch)
        self.left = 0
        self.cut_off = False  # goes on after the restart
        self.skip: frozenset[str] = frozenset()  # done by the runs it goes on from
        self.handled: set[str] = set()  # done by this run, handed on when it gives way
        self.fetching: dict[str, dict[str, Any]] = {}  # song key -> acquire.track's state
        self.queue: list[str] = []  # the order of a small run (Buy shows the gates')
        self.while_paused = False  # started by hand while paused: the pause leaves it
        self.only: set[int] | None = None  # by hand for these users (None: everyone's)
        self.claim_resource: Callable[[Run], None] = lambda run: None
        self.start_job: Callable[[str], None] = self.after.add

    @property
    def paths(self) -> filing.Paths:
        if self.settings.library_dir is None:
            raise RuntimeError("no library configured (ECHOLOT_LIBRARY_DIR)")
        return filing.Paths(self.settings.library_dir.parent)

    @property
    def data(self) -> Path:
        return self.settings.data_dir

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.settings.db_path)

    def say(self, progress: str, done: int | None = None, total: int | None = None) -> None:
        """`done` and `total` count this run's songs, the bar adds the skipped ones."""
        self.progress = catalog.unfoldered(progress)
        if done is not None:
            self.done, self.total = len(self.skip) + done, len(self.skip) + total if total else 0

    def claim(self) -> None:
        """For a `beside` job: less urgent runs give way now."""
        self.claim_resource(self)

    def start(self, name: str) -> None:
        self.start_job(name)

    def todo(self, rows: list, key: Callable[[Any], str] = lambda r: r["key"]) -> list:
        return [r for r in rows if key(r) not in self.skip] if self.skip else rows

    def of(self, n: int, total: int) -> str:
        """Counted on from the skipped songs: 14 of 63, not 1 of 50."""
        return f"{len(self.skip) + n} of {len(self.skip) + total}"

    def ending(self, n: int, total: int) -> bool:
        """Whether a loop ends before item n: stopped, or giving way (the rest is `left`)."""
        if not (self.stop.is_set() or self.give_way.is_set()):
            return False
        self.left = 0 if self.stop.is_set() else total - n + 1
        return True

    def each[T](self, todo: Sequence[T], name: Callable[[T], str]) -> Iterator[T]:
        for n, item in enumerate(todo, 1):
            if self.ending(n, len(todo)):
                return
            self.say(f"{self.of(n, len(todo))}: {name(item)}", n - 1, len(todo))
            yield item

    def gave_way(self) -> str:
        return f"; {self.left} left" if self.left else ""

    def note(self, line: str) -> None:
        with self._noted:
            self.log.append((datetime.datetime.now().strftime("%H:%M:%S"), catalog.unfoldered(line)))
            self.lines += 1

    def noted(self) -> tuple[int, list[tuple[str, str]]]:
        """(count, newest lines) at one moment."""
        with self._noted:
            return self.lines, list(self.log)


def upkeep(run: Run) -> str:
    """Library upkeep: database copy, users, review decisions, rescan, merges, credits, playlists, slskd share,
    hearts,
    hourly snapshot, daily work, expired downloads, then starting WAITING jobs."""
    with contextlib.closing(run.connect()) as con:
        parts = []
        if copied := db.daily_backup(con, run.settings.db_path):  # first: before anything changes today
            parts.append(copied)
        if svc := navidrome.service(con, run.vault):
            try:
                if changed := auth.sync_users(con, svc.users()):
                    parts.append("users: " + "; ".join(changed))
            except navidrome.NavidromeError as e:
                log.info("Navidrome's users: %s", e)
                parts.append(f"Navidrome's users not read: {e}")
        if adopted := sources.adopt(con):
            parts.append(f"adopted: {adopted}")
        scanned = catalog.scan(con, run.paths.tracks)  # first: a half-gone library stops here, before decisions act
        if applied := review.apply_due(run, con):
            parts.append(f"review: {'; '.join(applied)}")
        if compared := review.compare_open(con, run.paths.music):
            parts.append(f"{compared} review items compared with your copy")
        if same := review.file_same_audio(run, con):
            parts.append(f"review: {'; '.join(same)}")
        if merged := recordings.merge_edits(con, run.paths):
            parts.append(f"other edits: {'; '.join(merged)}")
        if unlinked := recordings.unlink_versions(con):
            parts.append(f"linked to another version, searched again: {'; '.join(unlinked)}")
        parts.append(f"{scanned}; {catalog.match_songs(con)}")
        if linked := recordings.link_isrc(con, run.paths):
            catalog.match_songs(con)
            parts.append(f"{linked} linked by ISRC")
        if merged := recordings.merge_same(con, run.paths):
            catalog.match_songs(con)
            parts.append(f"same audio: {'; '.join(merged)}")
        if credited := credits.fill(con, run.paths.tracks, run.data / "tag-backups"):
            parts.append(credited)
        parts.append(playlists.write(con, run.paths.playlists))
        if reshared := _reshare(run, con):
            parts.append(reshared)
        if svc := navidrome.service(con, run.vault):
            try:
                if owners := playlists.sync_owners(con, svc, run.paths.playlists):
                    parts.append(owners)
            except navidrome.NavidromeError as e:
                log.info("Navidrome's playlists: %s", e)
                parts.append(f"Navidrome's playlists not updated: {e}")
            try:
                yours = options.get(con, options.Existing).folder
                if hearts := stars.sync(con, svc, run.paths.tracks.name, yours):
                    parts.append(hearts)
            except navidrome.NavidromeError as e:
                log.info("Navidrome's hearts: %s", e)
                parts.append(f"hearts not synced: {e}")
        if history.snapshot(con):
            parts.append("snapshot stored")
        parts += _daily(run, con)
        if gone := exports.purge(con, run.vault, run.paths.music):
            parts.append(f"downloads past their time deleted: {', '.join(gone)}")
        run.after |= {name for name, waits in WAITING.items() if _rested(con, name) and waits(con, run)}
        return "; ".join(parts)


def _daily(run: Run, con: sqlite3.Connection) -> list[str]:
    """Once a day (meta "purged")."""
    today, parts = datetime.date.today().isoformat(), []
    if db.get_meta(con, "purged") == today:
        return parts
    if gone := filing.purge(run.paths):
        parts.append(f"purged {', '.join(gone)}")
        originals.forget(con, gone)
    named.forget(con)  # artists no song credits any more
    if shown := covers.fill_shown(con, run):
        parts.append(f"{shown} covers of list releases noted")
    if not options.get(con, options.Existing).folder:  # offered on the settings page and Home
        found = json.dumps(existing_library.suggest(run.paths.music))
        with con:
            db.set_meta(con, existing_library.OFFER, found)
    con.execute("PRAGMA optimize")  # renews the query planner's statistics
    with con:
        db.set_meta(con, "purged", today)
    return parts


# job -> whether something waits: what was missed, is older or a setting changed
WAITING: dict[str, Callable[[sqlite3.Connection, Run], bool]] = {
    "artists": lambda con, run: artists.waits(con),
    "search_new": lambda con, run: bool(acquire.unsearched(con)),
    "fallback": lambda con, run: bool(acquire.fallback_songs(con)),  # a site was down, or a day or week passed
    "bandcamp": lambda con, run: bandcamp.waits(con),
    "lyrics": lyrics.waits,
    "covers": covers.waits,
    "filetags": lambda con, run: filetags.due(con),
    "genres": genres.due,
    "loudness": lambda con, run: levels.due(con),
    "faces": lambda con, run: bool(named.due(con)),
    "export": lambda con, run: exports.waiting(con) and not exports.BUSY.is_set(),  # one cut off by a restart
}


def _rested(con: sqlite3.Connection, name: str) -> bool:
    """Last start at least JobInfo.waits ago."""
    last = con.execute("SELECT started FROM jobs WHERE name = ?", (name,)).fetchone()
    then = datetime.datetime.fromisoformat(last[0]) if last and last[0] else datetime.datetime.min
    now = datetime.datetime.now()  # the clock went back
    return now < then or now - then >= datetime.timedelta(minutes=schedule.BY_NAME[name].waits or 0)


RESHARE_SECONDS = 3600


def _reshare(run: Run, con: sqlite3.Connection) -> str:
    """slskd scans its share only at start: without a rescan it offers upgraded files' old names and downloads
    fail."""
    if not run.vault.get(con, slskd.SECRET):
        return ""  # no slskd
    state = "{}:{}".format(*con.execute("SELECT count(*), coalesce(max(mtime), 0) FROM files").fetchone())
    last = float(db.get_meta(con, "shares_scanned", "0") or 0)
    if state == db.get_meta(con, "shares_state") or time.time() - last < RESHARE_SECONDS:
        return ""
    try:
        client = slskd.connect(con, run.vault, options.get(con, options.Soulseek), timeout=15)
        if not client.rescan_shares():
            return ""
    except soulseek.DaemonError as e:  # the next upkeep asks again
        log.info("slskd's share: %s", e)
        return f"slskd's share not scanned again: {e}"
    with con:
        db.set_meta(con, "shares_state", state)
        db.set_meta(con, "shares_scanned", str(time.time()))
    return "slskd scans its share again"


FUNCTIONS: dict[str, Callable[[Run], str]] = {
    "sync": lists.sync,
    "search_new": acquire.search_new,
    "sweep": acquire.sweep,
    "upgrade": acquire.upgrade,
    "upgrade_all": acquire.upgrade_all,
    "soundcloud": soundcloud.run,
    "youtube": youtube.run,
    "deezer": deezer.run,
    "artists": artists.run,
    "fallback": acquire.fallback,
    "covers": covers.run,
    "covers_all": covers.run_all,
    "filetags": filetags.run,
    "availability": availability.check,
    "library": upkeep,
    "lossy": lossycheck.run,
    "existing": existing.run,
    "genres": genres.run,
    "loudness": loudness.run,
    "lyrics": lyrics.run,
    "faces": faces.run,
    "bandcamp": bandcamp.run,
    "hypeddit": bandcamp.gates,
    "discogs": discogs.run,
    "export": exports.run,
}


class Worker:
    def __init__(self, settings: Settings, vault: Vault) -> None:
        self.settings, self.vault = settings, vault
        self.runs: dict[str, Run] = {}
        self.requested: dict[str, set[int] | None] = {}  # job -> users (None: all)
        self.followups: set[str] = set()  # requested by another job, not by hand
        self.resume: dict[str, tuple[int, str, frozenset[str]]] = {}  # gave way: songs left, trigger, done
        self.resume_for: dict[str, set[int]] = {}  # those limited to these users
        self.last: dict[str, Run] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.changed = threading.Event()  # a run started or ended: the bus publishes at once
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._looked = time.monotonic()  # last notices check (a start is no trouble)
        self.new_files = genres.NewFiles(settings, vault)  # new files are heard outside the jobs

    def start(self) -> None:
        with contextlib.closing(db.connect(self.settings.db_path)) as con:
            self._load_resume(con)
            self._interrupted(con)
        self._thread = threading.Thread(target=self._loop, name="worker", daemon=True)
        self._thread.start()
        self.new_files.start()

    def _interrupted(self, con: sqlite3.Connection) -> None:
        """Hand on the runs still open, but after a crash no job twice in a row (it may be the killer). Not a
        failure."""
        crashed = set(json.loads(db.get_meta(con, CRASHED) or "[]"))
        rows = con.execute("SELECT name FROM jobs WHERE started IS NOT NULL AND finished IS NULL").fetchall()
        names = [r["name"] for r in rows if r["name"] in FUNCTIONS]
        with con:
            for name in names:
                again = name in self.resume or name not in crashed
                if name not in self.resume and again:
                    crashed.add(name)
                    row = con.execute("SELECT state FROM worker_runs WHERE job = ? AND running", (name,)).fetchone()
                    was = json.loads(row["state"]) if row else {}
                    self.resume[name] = (0, was.get("trigger") or "schedule", frozenset())
                    if was.get("only") is not None:
                        self.resume_for[name] = set(was["only"])
                message = f"{INTERRUPTED}, goes on" if again else "interrupted twice in a row: waits for its next time"
                sql = "UPDATE jobs SET finished = ?, ok = ?, message = ?, fails = fails + ? WHERE name = ?"
                con.execute(sql, (db.now(), None if again else 0, message, int(not again), name))
            db.set_meta(con, CRASHED, json.dumps(sorted(crashed)))
        self._save_resume()

    def stop(self, wait: float = 30) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            cancelled = [(db.now(), name) for name, run in self.runs.items() if run.stop.is_set()]
            for name, run in self.runs.items():
                if not run.stop.is_set():
                    run.cut_off = True
                    self._goes_on(name, run, max(run.total - run.done, 0))
                run.stop.set()
            try:
                self._save_resume(cancelled)
            except sqlite3.Error as e:  # busy: they go on as after a crash
                log.warning("the runs to go on with not stored: %s", e)
        if self._thread:
            self._thread.join(timeout=wait)
        self.new_files.close()

    def trigger(self, name: str, only: int | None = None) -> bool:
        """Start once its resource is free, also while paused. A request for everyone's covers `only`."""
        if name not in FUNCTIONS:
            return False
        with self._lock:
            bus.ask(self.requested, self.followups, "start", name, only)
        self._wake.set()
        return True

    def follow(self, name: str) -> None:
        """As if another job asked: for everyone, not while paused."""
        if name not in FUNCTIONS:
            return
        with self._lock:
            self._request_after(name)
        self._wake.set()

    def state(self) -> tuple[dict[str, Run], set[str]]:
        with self._lock:
            return dict(self.runs), set(self.requested)

    def published(self) -> tuple[dict[str, Run], bus.Asked, set[str]]:
        """What the bus publishes: runs, asked jobs with users, follow-ups."""
        with self._lock:
            asked = {k: set(v) if v is not None else None for k, v in self.requested.items()}
            return dict(self.runs), asked, set(self.followups)

    def wake(self) -> None:
        self._wake.set()

    def finished(self) -> dict[str, Run]:
        with self._lock:
            return dict(self.last)

    def cancel(self, name: str) -> bool:
        with self._lock:
            run = self.runs.get(name)
        if run:
            run.stop.set()
        return run is not None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._start_due()
            except Exception:
                log.exception("worker")
            if time.monotonic() - self._looked >= notices.EVERY:
                self._looked = time.monotonic()
                threading.Thread(target=self._notices, name="notices", daemon=True).start()
            self._wake.wait(TICK)
            self._wake.clear()

    def _notices(self) -> None:
        """Beside the jobs: a service may take its time."""
        con = db.connect(self.settings.db_path)
        try:
            notices.check(con, self.vault, self.settings.library_dir)
        except Exception:
            log.exception("notices")
        finally:
            con.close()

    def _start_due(self) -> None:
        with contextlib.closing(db.connect(self.settings.db_path)) as con:
            paused = options.get(con, options.Jobs).paused
            idle = schedule.idle(con)
            rules = {n: None if n in idle else rule for n, rule in schedule.rules(con).items()}
            last = {r["name"]: r["started"] for r in con.execute("SELECT name, started FROM jobs")}
        now = datetime.datetime.now()
        with self._lock:
            if self._stop.is_set():  # stop has handed its runs on
                return
            for r in self.runs.values():
                if paused and not r.while_paused:
                    r.give_way.set()
            # per resource the most urgent run not giving way
            running: dict[str, Run] = {}
            for r in self.runs.values():
                held = running.get(r.job.resource)
                urgent = held is not None and not r.give_way.is_set() and r.job.priority > held.job.priority
                if held is None or held.give_way.is_set() or urgent:
                    running[r.job.resource] = r
            for job in schedule.JOBS:
                if job.name in self.runs:
                    continue
                requested = job.name in self.requested
                followup = requested and job.name in self.followups
                if followup and paused:
                    continue  # a deploy waits for no new work
                by_hand = requested and not followup
                resume = not paused and job.name in self.resume
                started = datetime.datetime.fromisoformat(last[job.name]) if last.get(job.name) else None
                if not (requested or resume or (not paused and schedule.due(rules[job.name], started, now))):
                    continue
                other = running.get(job.resource)
                if other and other.job.priority >= job.priority:
                    continue
                if other and not job.beside:
                    other.give_way.set()
                only = self.requested.pop(job.name, None) if by_hand else None
                budget, how, skip = self.resume.pop(job.name, (None, "schedule", frozenset()))
                theirs = self.resume_for.pop(job.name, None)
                if budget is not None:
                    self._save_resume()
                if by_hand and how == "manual":  # one run for both
                    only = only | theirs if only is not None and theirs is not None else None
                elif not by_hand:
                    only = theirs
                    due = not paused and schedule.due(rules[job.name], started, now)
                    self.requested.pop(job.name, None)
                    self.followups.discard(job.name)
                    if theirs is not None and (followup or due):
                        self._request_after(job.name)  # everyone's come after this run
                # manual ignores waits, after follows them
                trigger = "after" if followup else "resume" if resume else "schedule"
                run = Run(job, self.settings, self.vault, "manual" if by_hand or how == "manual" else trigger)
                run.budget, run.only, run.skip = budget, only, skip
                run.while_paused = paused
                run.claim_resource, run.start_job = self._claim, self.follow
                self.runs[job.name] = running[job.resource] = run
                threading.Thread(target=self._run, args=(run,), name=job.name, daemon=True).start()
                self.changed.set()

    def _claim(self, run: Run) -> None:
        with self._lock:
            for r in self.runs.values():
                if r is not run and r.job.resource == run.job.resource and r.job.priority < run.job.priority:
                    r.give_way.set()

    def _request_after(self, name: str) -> None:
        """With the lock held."""
        bus.ask(self.requested, self.followups, "follow", name)  # one asked for by hand stays so

    def _run(self, run: Run) -> None:
        name = run.job.name
        con = db.connect(self.settings.db_path)
        try:
            with con:
                con.execute(
                    "INSERT INTO jobs (name, started, finished, ok, message) VALUES (?, ?, NULL, NULL, '') "
                    "ON CONFLICT (name) DO UPDATE SET started = excluded.started, finished = NULL",
                    (name, run.started),
                )
            try:
                message, ok = FUNCTIONS[name](run), True
                if run.stop.is_set() and not self._stop.is_set():
                    message = f"cancelled: {message}"
                log.info("%s: %s", name, message)
            except EXPECTED as e:
                message, ok = str(e), False
                log.warning("%s: %s", name, e)
            except Exception as e:
                message, ok = f"{type(e).__name__}: {e}", False
                log.exception("%s failed", name)
            if run.cut_off:  # neither done nor failed
                message, ok = f"{INTERRUPTED}: {message}", None
            with con:
                con.execute("UPDATE jobs SET finished = ?, ok = ?, message = ?, fails = CASE ? WHEN 1 THEN 0 WHEN 0 "
                            "THEN fails + 1 ELSE fails END WHERE name = ?",
                            (db.now(), ok, message[:2000], ok, name))  # fmt: skip
                crashed = set(json.loads(db.get_meta(con, CRASHED) or "[]"))
                if name in crashed:
                    db.set_meta(con, CRASHED, json.dumps(sorted(crashed - {name})))
        finally:
            con.close()
            with self._lock:
                self.runs.pop(name, None)
                self.last[name] = run
                for after in run.after - {name}:
                    self._request_after(after)
                if run.left or run.cut_off:
                    self._goes_on(name, run, run.left or max(run.total - run.done, 0))
                self._save_resume()
            self._wake.set()
            self.changed.set()

    def _goes_on(self, name: str, run: Run, left: int) -> None:
        """Resume later with `left` songs (0: the job's batch). Lock held."""
        self.resume[name] = (left, run.trigger, run.skip | run.handled)
        if run.only is not None:
            self.resume_for[name] = run.only

    def _load_resume(self, con: sqlite3.Connection) -> None:
        saved = json.loads(db.get_meta(con, RESUME) or "{}")
        self.resume = {n: (left, how, frozenset(skip)) for n, (left, how, skip) in saved.items() if n in FUNCTIONS}
        theirs = json.loads(db.get_meta(con, RESUME_FOR) or "{}")
        self.resume_for = {n: set(users) for n, users in theirs.items() if n in self.resume}

    def _save_resume(self, cancelled: Sequence[tuple[str, str]] = ()) -> None:
        """Persist resume state and close the `cancelled` runs (when, job). Lock held."""
        saved = json.dumps({n: [left, how, sorted(skip)] for n, (left, how, skip) in self.resume.items()})
        theirs = json.dumps({n: sorted(users) for n, users in self.resume_for.items()})
        with contextlib.closing(db.connect(self.settings.db_path)) as con, con:
            db.set_meta(con, RESUME, saved)
            db.set_meta(con, RESUME_FOR, theirs)
            sql = "UPDATE jobs SET finished = ?, ok = 0, message = 'cancelled' WHERE name = ? AND finished IS NULL"
            con.executemany(sql, cancelled)
