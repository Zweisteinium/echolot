"""The worker's own process: run() is its main (`echolot worker`); Supervisor starts it from the web server
(`echolot serve`), watches it and starts it again when it stops by itself.

The jobs run apart from the pages so that a busy job never slows a page (both would share one interpreter lock),
and a crash or a leak of a job costs the jobs, not the web. Both stay in one container: Navidrome trusts the
container's address alone to act as each user (the hearts)."""

import contextlib
import datetime
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time

from echolot import db, locks
from echolot.config import Settings
from echolot.library import existing, facts

log = logging.getLogger(__name__)
ANOTHER = 3  # run()'s exit code when another worker runs on the same data folder
SUPERVISED = "ECHOLOT_SUPERVISED"  # set for the child: it stops when the web server is gone
STOP_SECONDS = 8  # the worker's runs get this long to end before it is killed (docker stop allows 10 s)
FIRST_DELAY, LONGEST_DELAY = 1, 60  # s before a stopped worker starts again: doubling while it keeps stopping
STEADY_SECONDS = 600  # a worker that ran this long starts again after FIRST_DELAY
FOLD_SECONDS = 2  # between looks for songs to fold into the figures


def run(settings: Settings) -> int:
    """The worker process: the jobs and the bus until SIGTERM or SIGINT, or until the web server that started it
    is gone."""
    from echolot.jobs.bus import Bus
    from echolot.jobs.worker import Worker
    from echolot.settings.vault import Vault

    locks.setup(settings.data_dir)
    if locks.hold("worker") is None:
        log.error("another worker runs on %s: this one stops", settings.data_dir)
        return ANOTHER
    db.init(settings.db_path)
    with contextlib.closing(db.connect(settings.db_path)) as con:
        facts.check(con)
        if settings.library_dir is not None:
            existing.setup(con, settings.library_dir.parent)  # (your music folder: never written)
    worker = Worker(settings, Vault.from_env(settings.data_dir))
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    parent = os.getppid() if os.environ.get(SUPERVISED) else None
    bus = Bus(worker, settings)
    worker.start()
    bus.start()
    threading.Thread(target=_fold, args=(settings, stop), name="facts", daemon=True).start()
    log.info("worker started (process %d)", os.getpid())
    while not stop.wait(1):
        if parent is not None and os.getppid() != parent:
            log.warning("the web server is gone: the worker stops")
            break
    worker.stop(wait=STOP_SECONDS - 2)
    bus.stop()
    log.info("worker stopped")
    return 0


def _fold(settings: Settings, stop: threading.Event) -> None:
    """Fold the songs noted as changed into the figures kept ready (library/facts.py), a batch at a time with a
    breath between for the other writers."""
    con = db.connect(settings.db_path)
    try:
        while not stop.wait(FOLD_SECONDS):
            try:
                while facts.fold(con) and not stop.wait(0.05):
                    pass
            except sqlite3.Error as e:  # (busy with a long write: the next round)
                log.warning("facts: %s", e)
    finally:
        con.close()


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


class Supervisor:
    """Starts the worker process and keeps it running while the web server runs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.proc: subprocess.Popen[bytes] | None = None
        self.restarts = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()  # (a stop never misses a worker just started)
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="supervisor", daemon=True)
        self._thread.start()

    def stop(self, wait: float = STOP_SECONDS) -> None:
        """SIGTERM to the worker; killed with what it started when it has not ended after `wait` s."""
        with self._lock:
            self._stop.set()
            proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(wait)
            except subprocess.TimeoutExpired:
                log.warning("the worker did not stop within %d s: killed", wait)
        if proc is not None:
            _end_group(proc)
            self._account({"exit": proc.returncode, "exited": _now()})
        if self._thread:
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        delay = FIRST_DELAY
        command = [sys.executable, "-m", "echolot", "worker"]
        while True:
            began = time.monotonic()
            with self._lock:
                if self._stop.is_set():
                    return
                try:
                    self.proc = proc = subprocess.Popen(command, env=self._env(), start_new_session=True)
                except OSError as e:
                    log.error("the worker did not start: %s", e)
                    proc = None
            self._account({"started": time.time()})
            code = proc.wait() if proc else -1
            if proc:
                _end_group(proc)  # (what it started and left behind: an ffmpeg, a yt-dlp)
            if self._stop.is_set():
                return
            ran = time.monotonic() - began
            again_soon = ran >= STEADY_SECONDS or not self.restarts  # (else it keeps stopping: wait longer each time)
            delay = LONGEST_DELAY if code == ANOTHER else FIRST_DELAY if again_soon else min(LONGEST_DELAY, delay * 2)
            self.restarts += 1
            again = datetime.datetime.now() + datetime.timedelta(seconds=delay)
            log.warning("the worker stopped (exit %s) after %d s: started again in %d s", code, ran, delay)
            self._account({"exit": code, "exited": _now(), "again": again.isoformat(timespec="seconds")})
            self._stop.wait(delay)

    def _env(self) -> dict[str, str]:
        """This server's environment with its settings, so the worker sees the same folders."""
        return os.environ | self.settings.env() | {SUPERVISED: "1"}

    def _account(self, told: dict[str, object]) -> None:
        """What happened to the worker, for the jobs page (bus.WorkerClient.health)."""
        from echolot.jobs import bus

        try:
            con = db.connect(self.settings.db_path)
            try:
                with con:
                    db.set_meta(con, bus.SUPERVISOR, json.dumps(told | {"restarts": self.restarts}))
            finally:
                con.close()
        except Exception as e:  # (the account is a courtesy: the worker starts again anyway)
            log.warning("the worker's state not stored: %s", e)


def _end_group(proc: subprocess.Popen[bytes]) -> None:
    """Kill what is left of the worker's process group (it is the group's leader: start_new_session)."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(2)
