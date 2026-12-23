"""The jobs' bus: how the web server and the worker talk, each in its own process (jobs/supervisor.py), through
the database.

The web asks (worker_requests: start, follow, stop). The worker takes the asks within a second and publishes
its runs (worker_runs: per job the run in progress or its last one; worker_log: their lines) and a heartbeat
(meta 'worker': its process, the jobs asked for that wait for their resource). WorkerClient answers the pages
as Worker answers in its own process: a run is a RunView of what was published, with the asks not yet taken
laid over it."""

import contextlib
import datetime
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from echolot import COMMIT, db
from echolot.config import Settings
from echolot.jobs import schedule
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run, Worker

log = logging.getLogger(__name__)
BEAT = "worker"  # meta key: the worker's heartbeat (Bus)
SUPERVISOR = "worker_supervisor"  # meta key: the web server's account of the worker's process (Supervisor)
BEAT_SECONDS = 5  # between heartbeats
ALIVE_SECONDS = 30  # a heartbeat older than this: the worker does not run
LOOK_SECONDS = 1.0  # between the worker's looks at the asks; quicker after one, and at once when a run starts or ends
STALE_SECONDS = 3600  # asks older than this are dropped when the worker comes back (it was off)
LOG_LINES = 200  # a run's newest lines kept (Run.log)
Asked = dict[str, set[int] | None]  # job -> for these users' songs (None: everyone's)


def ask(requested: Asked, followups: set[str], action: str, name: str, only: int | None = None) -> None:
    """One ask in `requested`: start (by hand: for the user `only`, or everyone's when None or already asked so),
    follow (as another job asks: everyone's, as scheduled, unless asked for by hand)."""
    if action == "follow":
        if name not in requested:
            followups.add(name)
        requested[name] = None
        return
    followups.discard(name)
    if only is None or requested.get(name, set()) is None:
        requested[name] = None
    else:
        requested[name] = (requested.get(name) or set()) | {only}


class Flag:
    """threading.Event's is_set, for a published flag."""

    def __init__(self, value: bool) -> None:
        self.value = value

    def is_set(self) -> bool:
        return self.value

    def set(self) -> None:
        self.value = True


class RunView:
    """A run as the worker published it: the attributes of Run that the pages read."""

    def __init__(self, data: dict[str, Any], lines: Callable[[], list[tuple[str, str]]]) -> None:
        self.job = schedule.BY_NAME[data["job"]]
        self.trigger, self.started, self.progress = data["trigger"], data["started"], data["progress"]
        self.done, self.total, self.left = data["done"], data["total"], data["left"]
        self.stop, self.give_way = Flag(data["stopping"]), Flag(data["giving_way"])
        self.while_paused = data["while_paused"]
        self.only = set(data["only"]) if data["only"] is not None else None
        self.fetching: dict[str, Any] = data["fetching"]
        self.queue: list[str] = data["queue"]
        self.handled = set(data["handled"])
        self._lines = lines
        self._log: list[tuple[str, str]] | None = None

    @property
    def log(self) -> list[tuple[str, str]]:
        """(time, line), newest last; read when first asked for."""
        if self._log is None:
            self._log = self._lines()
        return self._log


def state(run: "Run") -> dict[str, Any]:
    """What RunView needs of a run, as JSON."""
    while True:
        try:  # (the run's threads change these)
            fetching, queue, only = dict(run.fetching), list(run.queue), run.only and sorted(run.only)
            handled = sorted(run.handled.intersection(queue)) if queue else []  # (a queue's done songs: Buy)
            break
        except RuntimeError:
            continue
    return {
        "job": run.job.name,
        "trigger": run.trigger,
        "started": run.started,
        "progress": run.progress,
        "done": run.done,
        "total": run.total,
        "left": run.left,
        "stopping": run.stop.is_set(),
        "giving_way": run.give_way.is_set(),
        "while_paused": run.while_paused,
        "only": only if run.only is not None else None,
        "fetching": fetching,
        "queue": queue,
        "handled": handled,
    }


@dataclass(frozen=True)
class Health:
    """Whether the worker runs, for the jobs page and /healthz: running, starting, down (stopped by itself, the
    web server starts it again) or off (ECHOLOT_WORKER=off and no worker of its own)."""

    word: str
    since: str | None = None  # running: since when
    exit: int | None = None  # down: its exit code
    exited: str | None = None  # down: when
    again: str | None = None  # down: when it starts again


def _beat(con: sqlite3.Connection) -> dict[str, Any] | None:
    """The worker's heartbeat while it is alive."""
    beat = _loads(db.get_meta(con, BEAT))
    return beat if time.time() - beat.get("beat", 0) < ALIVE_SECONDS else None


@dataclass(frozen=True)
class Snapshot:
    runs: dict[str, RunView]  # in progress
    last: dict[str, RunView]  # each job's last run since the worker started
    requested: Asked
    health: Health


class _Lines:
    """The published lines of every run, read once when the first is asked for."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._by_job: dict[str, list[tuple[str, str]]] | None = None

    def of(self, job: str) -> list[tuple[str, str]]:
        if self._by_job is None:
            self._by_job = {}
            with contextlib.closing(db.connect(self.settings.db_path)) as con:
                for r in con.execute("SELECT job, at, line FROM worker_log ORDER BY job, seq"):
                    self._by_job.setdefault(r["job"], []).append((r["at"], r["line"]))
        return self._by_job.get(job, [])


class WorkerClient:
    """The worker as the web server sees it: Worker's questions, answered from the bus."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _connect(self) -> contextlib.closing[sqlite3.Connection]:
        return contextlib.closing(db.connect(self.settings.db_path))

    def _ask(self, action: str, name: str, only: int | None = None) -> None:
        now = time.time()
        with self._connect() as con, con:
            con.execute("DELETE FROM worker_requests WHERE at < ?", (now - STALE_SECONDS,))  # (no worker took them)
            values = (action, name, only, now)
            con.execute("INSERT INTO worker_requests (action, job, user_id, at) VALUES (?, ?, ?, ?)", values)

    def trigger(self, name: str, only: int | None = None) -> bool:
        """Start a job as soon as its resource is free, also while paused; `only`: for that user's songs (a
        request for everyone's covers it)."""
        if name not in schedule.BY_NAME:
            return False
        self._ask("start", name, only)
        return True

    def follow(self, name: str) -> None:
        """Start a job as if another one asked for it: for what waits, not while paused."""
        if name in schedule.BY_NAME:
            self._ask("follow", name)

    def cancel(self, name: str) -> bool:
        """Stop a running job; False when it does not run."""
        if name not in self.state()[0]:
            return False
        self._ask("stop", name)
        return True

    def snapshot(self) -> Snapshot:
        """Runs, asks and health at one moment; the runs' lines are read when first shown, all in one go."""
        with self._connect() as con:
            beat = _beat(con)
            told = _loads(db.get_meta(con, SUPERVISOR)) if not beat else {}
            rows = con.execute("SELECT job, running, state FROM worker_runs").fetchall() if beat else []
            recent = (time.time() - STALE_SECONDS,)
            asks = con.execute("SELECT action, job, user_id FROM worker_requests WHERE at >= ? ORDER BY id", recent)
            asks = asks.fetchall()
        lines = _Lines(self.settings)
        runs: dict[str, RunView] = {}
        last: dict[str, RunView] = {}
        for r in rows:
            if r["job"] in schedule.BY_NAME:
                view = RunView(json.loads(r["state"]), lambda job=r["job"]: lines.of(job))
                (runs if r["running"] else last)[r["job"]] = view
        requested: Asked = {k: set(v) if v is not None else None for k, v in (beat or {}).get("requested", {}).items()}
        followups = set((beat or {}).get("followups", []))
        for a in asks:
            if a["action"] != "stop":
                ask(requested, followups, a["action"], a["job"], a["user_id"])
            elif a["job"] in runs:
                runs[a["job"]].stop.set()
        return Snapshot(runs, last, requested, self._health(beat, told))

    def _health(self, beat: dict[str, Any] | None, told: dict[str, Any]) -> Health:
        if beat:
            return Health("running", since=beat.get("started"))
        if not self.settings.worker:
            return Health("off")
        if "exit" not in told and time.time() - told.get("started", 0) < ALIVE_SECONDS:
            return Health("starting")
        return Health("down", exit=told.get("exit"), exited=told.get("exited"), again=told.get("again"))

    def state(self) -> tuple[dict[str, RunView], set[str]]:
        """The runs in progress and the jobs asked for, at one moment."""
        s = self.snapshot()
        return s.runs, set(s.requested)

    def finished(self) -> dict[str, RunView]:
        """Each job's last finished run since the worker started."""
        return self.snapshot().last

    @property
    def requested(self) -> Asked:
        """The jobs asked for and not started yet, with their users."""
        return self.snapshot().requested

    def health(self) -> Health:
        return self.snapshot().health


def _loads(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


class Bus:
    """The worker's side, a thread of its process: takes the web's asks and publishes the runs."""

    def __init__(self, worker: "Worker", settings: Settings) -> None:
        self.worker, self.settings = worker, settings
        self.started = _now()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sent: dict[str, tuple[Run, str, int]] = {}  # job -> (the run, its state, its lines sent)
        self._beat_at = 0.0
        self._asked = ""  # the asks in the last heartbeat
        self._paused: bool | None = None
        self._taken = 0  # the last ask handed over, until a publish took it off the table

    def start(self) -> None:
        con = db.connect(self.settings.db_path)
        try:
            with con:
                con.execute("DELETE FROM worker_runs")  # (a run's log: since the worker started)
                con.execute("DELETE FROM worker_log")
            self._publish(con)
        finally:
            con.close()
        self._thread = threading.Thread(target=self._loop, name="bus", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 5) -> None:
        """The last runs published, the heartbeat taken back: the web knows at once that no worker runs. The jobs
        asked for and not started are asked again, of the next worker (a deploy)."""
        self._stop.set()
        self.worker.changed.set()
        if self._thread:
            self._thread.join(timeout=wait)
        con = db.connect(self.settings.db_path)
        try:
            self._publish(con)
            _, requested, followups = self.worker.published()
            asks = [(n, user) for n, users in requested.items() for user in (sorted(users) if users else [None])]
            again = [("follow" if name in followups else "start", name, user, time.time()) for name, user in asks]
            with con:
                con.execute("DELETE FROM meta WHERE key = ?", (BEAT,))
                con.executemany("INSERT INTO worker_requests (action, job, user_id, at) VALUES (?, ?, ?, ?)", again)
        finally:
            con.close()

    def _loop(self) -> None:
        con = db.connect(self.settings.db_path)
        try:
            while not self._stop.is_set():
                taken = 0
                try:
                    taken = self._take(con)
                    self._publish(con, taken)
                except sqlite3.Error as e:  # (a long write of a job: the next look)
                    log.warning("bus: %s", e)
                self.worker.changed.wait(0.2 if taken else LOOK_SECONDS)
                self.worker.changed.clear()
        finally:
            con.close()

    def _take(self, con: sqlite3.Connection) -> int:
        """The web's asks, handed to the worker (the id of the last; 0: none); a pause noticed at once."""
        paused = options.get(con, options.Jobs).paused
        if paused != self._paused:
            if self._paused is not None:
                self.worker.wake()  # (the runs give way now, not at the next tick)
            self._paused = paused
        rows = con.execute("SELECT id, action, job, user_id, at FROM worker_requests ORDER BY id").fetchall()
        for r in (r for r in rows if r["id"] > self._taken):
            if time.time() - r["at"] > STALE_SECONDS:
                log.info("bus: an old ask dropped: %s %s", r["action"], r["job"])
            elif r["action"] == "start":
                self.worker.trigger(r["job"], only=r["user_id"])
            elif r["action"] == "follow":
                self.worker.follow(r["job"])
            elif r["action"] == "stop":
                self.worker.cancel(r["job"])
        self._taken = rows[-1]["id"] if rows else 0
        return self._taken

    def _publish(self, con: sqlite3.Connection, taken: int = 0) -> None:
        """The runs that changed, their new lines, the heartbeat when due or when the asks changed, and the
        asks taken (up to the id `taken`) gone: one transaction, so the web never misses an ask on its way."""
        runs, requested, followups = self.worker.published()
        jobs = {name: (run, True) for name, run in runs.items()}
        for name, run in self.worker.finished().items():
            jobs.setdefault(name, (run, False))
        asks = {"requested": {k: sorted(v) if v is not None else None for k, v in requested.items()}}
        asked = json.dumps(asks | {"followups": sorted(followups)}, sort_keys=True)
        changes = [c for name, (run, running) in jobs.items() if (c := self._change(name, run, running))]
        now = time.time()
        if not changes and not taken and asked == self._asked and now - self._beat_at < BEAT_SECONDS:
            return
        beat = {"pid": os.getpid(), "started": self.started, "beat": now, "commit": COMMIT}
        with con:
            for c in changes:
                c.write(con)
            db.set_meta(con, BEAT, json.dumps(beat | json.loads(asked)))
            con.execute("DELETE FROM worker_requests WHERE id <= ?", (taken,))
        self._taken = 0  # (ids start again in an empty table)
        for c in changes:
            self._sent[c.job] = (c.run, c.state, c.lines)
        self._beat_at, self._asked = now, asked

    def _change(self, name: str, run: "Run", running: bool) -> "_Change | None":
        """What changed of a run since it was last published; None: nothing."""
        sent_run, sent_state, sent_lines = self._sent.get(name, (None, "", 0))
        fresh = run is not sent_run  # (a new run: the last one's lines go)
        if fresh:
            sent_state, sent_lines = "", 0
        text = json.dumps(state(run) | {"running": running}, sort_keys=True, default=str)
        count, kept = run.noted()
        new = min(count - sent_lines, len(kept))
        if text == sent_state and not new:
            return None
        rows = [(name, count - new + 1 + n, at, line) for n, (at, line) in enumerate(kept[len(kept) - new :])]
        return _Change(name, run, running, text, text != sent_state, rows, count, fresh)


@dataclass(frozen=True)
class _Change:
    """One run's writes to the bus."""

    job: str
    run: "Run"
    running: bool
    state: str
    changed: bool  # the state is new
    rows: list[tuple[str, int, str, str]]  # new lines (job, seq, at, line)
    lines: int  # the run's lines so far
    fresh: bool  # a new run of the job

    def write(self, con: sqlite3.Connection) -> None:
        if self.fresh:
            con.execute("DELETE FROM worker_log WHERE job = ?", (self.job,))
        if self.changed:
            row = (self.job, int(self.running), self.state)
            con.execute("INSERT OR REPLACE INTO worker_runs VALUES (?, ?, ?)", row)
        if self.rows:
            con.executemany("INSERT OR REPLACE INTO worker_log VALUES (?, ?, ?, ?)", self.rows)
            con.execute("DELETE FROM worker_log WHERE job = ? AND seq <= ?", (self.job, self.lines - LOG_LINES))
