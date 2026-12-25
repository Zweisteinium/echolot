"""The web server and the worker process talk through the database: asks (worker_requests), published runs
(worker_runs, worker_log) and a heartbeat (meta 'worker'). WorkerClient answers the pages as Worker would."""

import contextlib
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
BEAT = "worker"  # meta key: the worker's heartbeat
SUPERVISOR = "worker_supervisor"  # meta key: the web server's account of the worker process
BEAT_SECONDS = 5
ALIVE_SECONDS = 30  # an older heartbeat: the worker does not run
LOOK_SECONDS = 1.0  # s between looks at the asks
STALE_SECONDS = 3600  # older asks are dropped when the worker comes back
LOG_LINES = 200
Asked = dict[str, set[int] | None]  # job -> for these users' songs (None: everyone's)


def ask(requested: Asked, followups: set[str], action: str, name: str, only: int | None = None) -> None:
    """One ask: start (by hand, for user `only`, None: everyone) or follow (as another job asks)."""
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
    """threading.Event's is_set for a published flag."""

    def __init__(self, value: bool) -> None:
        self.value = value

    def is_set(self) -> bool:
        return self.value

    def set(self) -> None:
        self.value = True


class RunView:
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
        """(time, line), newest last, read on first use."""
        if self._log is None:
            self._log = self._lines()
        return self._log


def state(run: "Run") -> dict[str, Any]:
    while True:
        try:
            fetching, queue, only = dict(run.fetching), list(run.queue), run.only and sorted(run.only)
            handled = sorted(run.handled.intersection(queue)) if queue else []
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
    """Whether the worker runs: running, starting, down (stopped, restarting) or off."""

    word: str
    since: str | None = None
    exit: int | None = None
    exited: str | None = None
    again: str | None = None


def _beat(con: sqlite3.Connection) -> dict[str, Any] | None:
    beat = _loads(db.get_meta(con, BEAT))
    return beat if time.time() - beat.get("beat", 0) < ALIVE_SECONDS else None


@dataclass(frozen=True)
class Snapshot:
    runs: dict[str, RunView]
    last: dict[str, RunView]  # each job's last run since the worker started
    requested: Asked
    health: Health


class _Lines:
    """All runs' published lines, read on first use."""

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
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _connect(self) -> contextlib.closing[sqlite3.Connection]:
        return contextlib.closing(db.connect(self.settings.db_path))

    def _ask(self, action: str, name: str, only: int | None = None) -> None:
        now = time.time()
        with self._connect() as con, con:
            con.execute("DELETE FROM worker_requests WHERE at < ?", (now - STALE_SECONDS,))
            values = (action, name, only, now)
            con.execute("INSERT INTO worker_requests (action, job, user_id, at) VALUES (?, ?, ?, ?)", values)

    def trigger(self, name: str, only: int | None = None) -> bool:
        """Start once its resource is free, also while paused. A request for everyone's covers `only`."""
        if name not in schedule.BY_NAME:
            return False
        self._ask("start", name, only)
        return True

    def follow(self, name: str) -> None:
        """Start as if another job asked: not while paused."""
        if name in schedule.BY_NAME:
            self._ask("follow", name)

    def cancel(self, name: str) -> bool:
        """False when it does not run."""
        if name not in self.state()[0]:
            return False
        self._ask("stop", name)
        return True

    def snapshot(self) -> Snapshot:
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
        s = self.snapshot()
        return s.runs, set(s.requested)

    def finished(self) -> dict[str, RunView]:
        return self.snapshot().last

    @property
    def requested(self) -> Asked:
        return self.snapshot().requested

    def health(self) -> Health:
        return self.snapshot().health


def _loads(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class Bus:
    """The worker's side: takes the web's asks and publishes the runs."""

    def __init__(self, worker: "Worker", settings: Settings) -> None:
        self.worker, self.settings = worker, settings
        self.started = db.now()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sent: dict[str, tuple[Run, str, int]] = {}  # job -> (run, state, lines sent)
        self._beat_at = 0.0
        self._asked = ""  # asks in the last heartbeat
        self._paused: bool | None = None
        self._taken = 0  # last ask handed over, until a publish removes it

    def start(self) -> None:
        with contextlib.closing(db.connect(self.settings.db_path)) as con:
            with con:
                con.execute("DELETE FROM worker_runs")  # logs are since the worker started
                con.execute("DELETE FROM worker_log")
            self._publish(con)
        self._thread = threading.Thread(target=self._loop, name="bus", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 5) -> None:
        """Publish the last runs and drop the heartbeat. Unstarted asks are asked again of the next worker
        (deploys)."""
        self._stop.set()
        self.worker.changed.set()
        if self._thread:
            self._thread.join(timeout=wait)
        with contextlib.closing(db.connect(self.settings.db_path)) as con:
            self._publish(con)
            _, requested, followups = self.worker.published()
            asks = [(n, user) for n, users in requested.items() for user in (sorted(users) if users else [None])]
            again = [("follow" if name in followups else "start", name, user, time.time()) for name, user in asks]
            with con:
                con.execute("DELETE FROM meta WHERE key = ?", (BEAT,))
                con.executemany("INSERT INTO worker_requests (action, job, user_id, at) VALUES (?, ?, ?, ?)", again)

    def _loop(self) -> None:
        with contextlib.closing(db.connect(self.settings.db_path)) as con:
            while not self._stop.is_set():
                taken = 0
                try:
                    taken = self._take(con)
                    self._publish(con, taken)
                except sqlite3.Error as e:  # a job's long write
                    log.warning("bus: %s", e)
                self.worker.changed.wait(0.2 if taken else LOOK_SECONDS)
                self.worker.changed.clear()

    def _take(self, con: sqlite3.Connection) -> int:
        """Hand the web's asks to the worker, returns the last id (0: none)."""
        paused = options.get(con, options.Jobs).paused
        if paused != self._paused:
            if self._paused is not None:
                self.worker.wake()  # runs give way now, not at the next tick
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
        """One transaction, so the web never misses an ask on its way."""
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
        self._taken = 0  # ids restart in an empty table
        for c in changes:
            self._sent[c.job] = (c.run, c.state, c.lines)
        self._beat_at, self._asked = now, asked

    def _change(self, name: str, run: "Run", running: bool) -> "_Change | None":
        sent_run, sent_state, sent_lines = self._sent.get(name, (None, "", 0))
        fresh = run is not sent_run  # a new run: the old lines go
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
    job: str
    run: "Run"
    running: bool
    state: str
    changed: bool
    rows: list[tuple[str, int, str, str]]
    lines: int
    fresh: bool

    def write(self, con: sqlite3.Connection) -> None:
        if self.fresh:
            con.execute("DELETE FROM worker_log WHERE job = ?", (self.job,))
        if self.changed:
            row = (self.job, int(self.running), self.state)
            con.execute("INSERT OR REPLACE INTO worker_runs VALUES (?, ?, ?)", row)
        if self.rows:
            con.executemany("INSERT OR REPLACE INTO worker_log VALUES (?, ?, ?, ?)", self.rows)
            con.execute("DELETE FROM worker_log WHERE job = ? AND seq <= ?", (self.job, self.lines - LOG_LINES))
