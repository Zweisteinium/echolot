"""The worker: starts due jobs (schedule.py), each in its own thread.

Jobs sharing a resource run one at a time: a due job waits and keeps its turn. A running job of a lower
priority gives way instead: it ends after its songs in progress, the urgent one starts at once, and the
one that gave way goes on later as it was started, without the songs it did (Run.skip). That survives a
restart (meta "resume"): a deploy pauses the jobs, so they give way and go on when Echolot is back.
Pausing stops new starts and makes runs give way. A Run now while paused runs anyway; the jobs it starts
(Run.after) wait for the resume and run as scheduled (trigger "after": the songs' waits count).
A run still open in the jobs table at start was interrupted.
"""

import collections
import datetime
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from echolot import db
from echolot.config import Settings
from echolot.jobs import (
    acquire,
    availability,
    bandcamp,
    bus,
    covers,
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
TICK = 20  # seconds between looks at the schedule
RESUME = "resume"  # meta key of Worker.resume
EXPECTED = (soulseek.DaemonError,)  # reported in one line, without a traceback


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


class Run:
    """One run of a job: what the job functions get."""

    def __init__(self, job: schedule.JobInfo, settings: Settings, vault: Vault, trigger: str) -> None:
        self.job, self.settings, self.vault, self.trigger = job, settings, vault, trigger
        self.stop = threading.Event()
        self.progress = ""  # one line: what it does now
        self.done = self.total = 0  # for the progress bar; total 0: unknown
        self.log: collections.deque[tuple[str, str]] = collections.deque(maxlen=bus.LOG_LINES)  # (time, line)
        self.lines = 0  # noted so far (the bus publishes the new ones)
        self._noted = threading.Lock()
        self.started = _now()
        self.after: set[str] = set()  # jobs to start when this one ends
        self.give_way = threading.Event()  # end after the songs in progress: a more urgent job is due, or paused
        self.budget: int | None = None  # songs left by the run that gave way (None: the job's own batch)
        self.left = 0  # songs left when it gave way
        self.skip: frozenset[str] = frozenset()  # songs (or files) the runs it goes on from did
        self.handled: set[str] = set()  # songs this run did: handed on when it gives way
        self.fetching: dict[str, dict[str, Any]] = {}  # song key -> acquire.track's state
        self.queue: list[str] = []  # the songs a run of a few means to do, in order (Buy shows the gates')
        self.while_paused = False  # started by hand while paused: the pause leaves it alone
        self.only: set[int] | None = None  # by hand for these users' songs (None: everyone's)
        self.claim_resource: Callable[[Run], None] = lambda run: None  # Worker._claim
        self.start_job: Callable[[str], None] = self.after.add  # Worker._follow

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
        """`done` of `total` count the run's own songs; the bar adds the skipped ones."""
        self.progress = progress
        if done is not None:
            self.done, self.total = len(self.skip) + done, len(self.skip) + total if total else 0

    def claim(self) -> None:
        """For a JobInfo.beside job: its work needs the resource now, the less urgent runs give way."""
        self.claim_resource(self)

    def start(self, name: str) -> None:
        """Start the job `name` now as one of `after` (beside this run if it uses another resource)."""
        self.start_job(name)

    def todo(self, rows: list, key: Callable[[Any], str] = lambda r: r["key"]) -> list:
        """`rows` without those the runs this one goes on from did."""
        return [r for r in rows if key(r) not in self.skip] if self.skip else rows

    def of(self, n: int, total: int) -> str:
        """'n of total' counted on from the skipped songs: 14 of 63, not 1 of 50."""
        return f"{len(self.skip) + n} of {len(self.skip) + total}"

    def ending(self, n: int, total: int) -> bool:
        """Whether a run's loop ends before its n-th of `total` items: stopped, or giving way (the items from the
        n-th on are left for the run that goes on later: left)."""
        if not (self.stop.is_set() or self.give_way.is_set()):
            return False
        self.left = 0 if self.stop.is_set() else total - n + 1
        return True

    def gave_way(self) -> str:
        """The summary's tail of a run that gave way."""
        return f"; gave way, {self.left} left" if self.left else ""

    def note(self, line: str) -> None:
        """A line for the run's live log on the jobs page."""
        with self._noted:
            self.log.append((datetime.datetime.now().strftime("%H:%M:%S"), line))
            self.lines += 1

    def noted(self) -> tuple[int, list[tuple[str, str]]]:
        """How many lines were noted, and the newest of them (log), at one moment."""
        with self._noted:
            return self.lines, list(self.log)


def upkeep(run: Run) -> str:
    """The library upkeep job: the day's copy of the database (db.daily_backup), users, review decisions, rescan,
    merges, the artists of Search songs (credits), playlists, slskd's share, hearts, the hourly snapshot and the daily
    purge (and the database's statistics); downloads past their time; then it starts the jobs something waits for
    (WAITING)."""
    con = run.connect()
    try:
        parts = []
        if copied := db.daily_backup(con, run.settings.db_path):  # first: before anything of today changes it
            parts.append(copied)
        if svc := navidrome.service(con, run.vault):
            try:
                if changed := auth.sync_users(con, svc.users()):
                    parts.append("users: " + "; ".join(changed))
            except navidrome.NavidromeError as e:
                log.info("Navidrome's users: %s", e)
        if adopted := sources.adopt(con):
            parts.append(f"adopted: {adopted}")
        scanned = catalog.scan(con, run.paths.tracks)  # first: a library half gone stops here, before decisions act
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
            try:
                yours = options.get(con, options.Existing).folder
                if hearts := stars.sync(con, svc, run.paths.tracks.name, yours):
                    parts.append(hearts)
            except navidrome.NavidromeError as e:
                log.info("Navidrome's hearts: %s", e)
        if history.snapshot(con):
            parts.append("snapshot stored")
        today = datetime.date.today().isoformat()
        if db.get_meta(con, "purged") != today:
            if gone := filing.purge(run.paths):
                parts.append(f"purged {', '.join(gone)}")
                originals.forget(con, gone)
            named.forget(con)  # (artists no song credits any more)
            if shown := covers.fill_shown(con, run):
                parts.append(f"{shown} covers of list releases noted")
            if not options.get(con, options.Existing).folder:  # (offered on the settings page and Home)
                found = json.dumps(existing_library.suggest(run.paths.music))
                with con:
                    db.set_meta(con, existing_library.OFFER, found)
            con.execute("PRAGMA optimize")  # the query planner's statistics, renewed where the tables grew
            with con:
                db.set_meta(con, "purged", today)
        if gone := exports.purge(con, run.vault, run.paths.music):
            parts.append(f"downloads past their time deleted: {', '.join(gone)}")
        run.after |= {name for name, waits in WAITING.items() if _rested(con, name) and waits(con, run)}
        return "; ".join(parts)
    finally:
        con.close()


# job -> whether something waits for it. New songs are searched, and a new file gets its lyrics, cover, tags and genre
# as it arrives: these are what missed it (a service down, a restart), what is from before, and what a setting changed
WAITING: dict[str, Callable[[sqlite3.Connection, Run], bool]] = {
    "search_new": lambda con, run: bool(acquire.unsearched(con)),
    "bandcamp": lambda con, run: bandcamp.waits(con),
    "lyrics": lyrics.waits,
    "covers": covers.waits,
    "filetags": lambda con, run: filetags.due(con),
    "genres": genres.due,
    "loudness": lambda con, run: levels.due(con),
    "faces": lambda con, run: bool(named.due(con)),
    "export": lambda con, run: exports.waiting(con) and not exports.BUSY.is_set(),  # (one cut off by a restart)
}


def _rested(con: sqlite3.Connection, name: str) -> bool:
    """Whether a job of WAITING last started long enough ago (JobInfo.waits): what it could not do waits on."""
    last = con.execute("SELECT started FROM jobs WHERE name = ?", (name,)).fetchone()
    then = datetime.datetime.fromisoformat(last[0]) if last and last[0] else datetime.datetime.min
    return datetime.datetime.now() - then >= datetime.timedelta(minutes=schedule.BY_NAME[name].waits or 0)


RESHARE_SECONDS = 3600


def _reshare(run: Run, con: sqlite3.Connection) -> str:
    """slskd scans its share only at its start: after a library change it is asked to rescan (at most every
    RESHARE_SECONDS), else it offers the old names of upgraded files and their downloads fail."""
    if not run.vault.get(con, slskd.SECRET):
        return ""  # no slskd set up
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
        return ""
    with con:
        db.set_meta(con, "shares_state", state)
        db.set_meta(con, "shares_scanned", str(time.time()))
    return "slskd scans its share again"


FUNCTIONS: dict[str, Callable[[Run], str]] = {
    "sync": acquire.sync,
    "search_new": acquire.search_new,
    "sweep": acquire.sweep,
    "upgrade": acquire.upgrade,
    "upgrade_all": acquire.upgrade_all,
    "soundcloud": lists.soundcloud,
    "youtube": lists.youtube,
    "deezer": lists.deezer,
    "artists": lists.artists,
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
        self.runs: dict[str, Run] = {}  # running, by job name
        self.requested: dict[str, set[int] | None] = {}  # job -> for these users' songs (None: all)
        self.followups: set[str] = set()  # requested by another job (Run.after), not by hand
        self.resume: dict[str, tuple[int, str, frozenset[str]]] = {}  # gave way: songs left, trigger, done
        self.last: dict[str, Run] = {}  # each job's last finished run (its log stays on the jobs page)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.changed = threading.Event()  # a run started or ended (the bus publishes at once)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._looked = time.monotonic()  # when it last looked for what needs the admin (a start is no trouble)
        self.new_files = genres.NewFiles(settings, vault)  # (Genres and BPM: new files heard outside the jobs)

    def start(self) -> None:
        con = db.connect(self.settings.db_path)
        try:
            saved = json.loads(db.get_meta(con, RESUME) or "{}")
            self.resume = {n: (left, how, frozenset(skip)) for n, (left, how, skip) in saved.items() if n in FUNCTIONS}
            with con:
                con.execute("UPDATE jobs SET finished = ?, ok = 0, message = 'interrupted (Echolot stopped)' "
                            "WHERE finished IS NULL", (_now(),))  # fmt: skip
        finally:
            con.close()
        self._thread = threading.Thread(target=self._loop, name="worker", daemon=True)
        self._thread.start()
        self.new_files.start()

    def stop(self, wait: float = 30) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            for run in self.runs.values():
                run.stop.set()
        if self._thread:
            self._thread.join(timeout=wait)
        self.new_files.close()

    def trigger(self, name: str, only: int | None = None) -> bool:
        """Start a job as soon as its resource is free, also while paused; `only`: for that user's songs
        (a request for everyone's covers it)."""
        if name not in FUNCTIONS:
            return False
        with self._lock:
            bus.ask(self.requested, self.followups, "start", name, only)
        self._wake.set()
        return True

    def follow(self, name: str) -> None:
        """Start a job as if another one asked for it: for what waits, not while paused (a link pasted on Buy)."""
        self._follow(name)

    def state(self) -> tuple[dict[str, Run], set[str]]:
        """The runs in progress and the jobs asked for, at one moment."""
        with self._lock:
            return dict(self.runs), set(self.requested)

    def published(self) -> tuple[dict[str, Run], bus.Asked, set[str]]:
        """What the bus publishes: the runs in progress, the jobs asked for with their users, the follow-ups."""
        with self._lock:
            asked = {k: set(v) if v is not None else None for k, v in self.requested.items()}
            return dict(self.runs), asked, set(self.followups)

    def wake(self) -> None:
        """Look at the schedule now (a pause or resume)."""
        self._wake.set()

    def finished(self) -> dict[str, Run]:
        """Since Echolot started."""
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
        """Tell the admin what needs them (jobs/notices), beside the jobs: a service may take its time."""
        con = db.connect(self.settings.db_path)
        try:
            notices.check(con, self.vault, self.settings.library_dir)
        except Exception:
            log.exception("notices")
        finally:
            con.close()

    def _start_due(self) -> None:
        con = db.connect(self.settings.db_path)
        try:
            paused = options.get(con, options.Jobs).paused
            idle = schedule.idle(con)
            rules = {n: None if n in idle else rule for n, rule in schedule.rules(con).items()}
            last = {r["name"]: r["started"] for r in con.execute("SELECT name, started FROM jobs")}
        finally:
            con.close()
        now = datetime.datetime.now()
        with self._lock:
            for r in self.runs.values():
                if paused and not r.while_paused:
                    r.give_way.set()
            # per resource the run holding it: the most urgent one not giving way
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
                only = self.requested.pop(job.name, None)
                self.followups.discard(job.name)
                budget, how, skip = self.resume.pop(job.name, (None, "schedule", frozenset()))
                if budget is not None:
                    self._save_resume()
                # manual: whatever the songs' waits; after: started by another job, with their waits
                trigger = "after" if followup else "resume" if resume else "schedule"
                run = Run(job, self.settings, self.vault, "manual" if by_hand or how == "manual" else trigger)
                run.budget, run.only, run.skip = budget, only if by_hand else None, skip
                run.while_paused = paused
                run.claim_resource, run.start_job = self._claim, self._follow
                self.runs[job.name] = running[job.resource] = run
                threading.Thread(target=self._run, args=(run,), name=job.name, daemon=True).start()
                self.changed.set()

    def _claim(self, run: Run) -> None:
        """Run.claim."""
        with self._lock:
            for r in self.runs.values():
                if r is not run and r.job.resource == run.job.resource and r.job.priority < run.job.priority:
                    r.give_way.set()

    def _follow(self, name: str) -> None:
        """Run.start."""
        if name not in FUNCTIONS:
            return
        with self._lock:
            self._request_after(name)
        self._wake.set()

    def _request_after(self, name: str) -> None:
        """A job another one asked for, for everyone, as scheduled; with the lock held."""
        bus.ask(self.requested, self.followups, "follow", name)  # (one asked for by hand stays so)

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
            with con:
                con.execute("UPDATE jobs SET finished = ?, ok = ?, message = ?, fails = iif(?, 0, fails + 1) "
                            "WHERE name = ?", (_now(), int(ok), message[:2000], ok, name))  # fmt: skip
        finally:
            con.close()
            with self._lock:
                self.runs.pop(name, None)
                self.last[name] = run
                for after in run.after - {name}:
                    self._request_after(after)
                if run.left:
                    self.resume[name] = (run.left, run.trigger, run.skip | run.handled)
                self._save_resume()
            self._wake.set()
            self.changed.set()

    def _save_resume(self) -> None:
        """Store self.resume for a restart; with the lock held."""
        saved = json.dumps({n: [left, how, sorted(skip)] for n, (left, how, skip) in self.resume.items()})
        con = db.connect(self.settings.db_path)
        try:
            with con:
                db.set_meta(con, RESUME, saved)
        finally:
            con.close()
