"""The worker in its own process: the bus between web server and worker (jobs/bus.py), the locks and pacing they
share (locks.py) and the supervisor that keeps the worker running (jobs/supervisor.py)."""

import itertools
import json
import multiprocessing
import os
import signal
import threading
import time
from pathlib import Path

import pytest

from echolot import db, locks
from echolot.config import Settings
from echolot.jobs import bus, supervisor, worker
from echolot.settings import options
from echolot.settings.vault import Vault


def wait_for(cond, seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


@pytest.fixture
def pair(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    """A worker with its bus (as in the worker's process) and a client (as in the web server's)."""
    release = threading.Event()

    def job(name: str):
        def run(r: worker.Run) -> str:
            for n in range(3):
                r.note(f"{name} line {n + 1}")
            r.say(f"1 of 2 songs: {name}", 1, 2)
            release.wait(5)
            return f"{name} done"

        return run

    monkeypatch.setattr(worker, "FUNCTIONS", {n: job(n) for n in worker.FUNCTIONS})
    monkeypatch.setattr(bus, "LOOK_SECONDS", 0.05)
    wk = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
    hub = bus.Bus(wk, settings)
    wk.start()
    hub.start()
    yield wk, bus.WorkerClient(settings), release
    release.set()
    wk.stop(wait=5)
    hub.stop()


def test_a_job_asked_for_runs_and_shows_live(pair) -> None:
    """Start goes through the database: asked at once, then running with its progress and log, then done."""
    _, client, release = pair
    assert client.health().word == "running"
    assert client.trigger("library") and not client.trigger("nope")
    assert "library" in client.requested or "library" in client.state()[0]  # (asked, maybe taken already)
    wait_for(lambda: "library" in client.state()[0])
    wait_for(lambda: client.state()[0]["library"].done == 1)
    run = client.state()[0]["library"]
    assert (run.job.name, run.trigger, run.total, run.progress) == ("library", "manual", 2, "1 of 2 songs: library")
    assert [line for _, line in run.log] == ["library line 1", "library line 2", "library line 3"]
    assert "library" not in client.requested and not run.stop.is_set()
    release.set()
    wait_for(lambda: "library" in client.finished())
    assert "library" not in client.state()[0] and client.finished()["library"].log[-1][1] == "library line 3"


def test_what_waits_for_its_turn_outlives_a_restart(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deploy stops the worker while jobs wait for their resource or for the pause to end: the next worker has them
    as they were asked, by hand for a user or by another job."""
    monkeypatch.setattr(worker, "FUNCTIONS", {n: lambda r: "done" for n in worker.FUNCTIONS})
    vault = Vault.from_env(settings.data_dir, {})
    wk = worker.Worker(settings, vault)
    hub = bus.Bus(wk, settings)
    hub.start()
    wk.trigger("sweep", only=2)
    wk.trigger("upgrade")
    wk.follow("fallback")
    hub.stop()
    again = worker.Worker(settings, vault)
    con = db.connect(settings.db_path)
    bus.Bus(again, settings)._take(con)
    con.close()
    assert again.requested == {"sweep": {2}, "upgrade": None, "fallback": None} and again.followups == {"fallback"}


def test_a_stop_shows_at_once_and_reaches_the_run(pair) -> None:
    wk, client, _ = pair
    client.trigger("library")
    wait_for(lambda: "library" in client.state()[0])
    assert not client.cancel("sync")  # (not running)
    assert client.cancel("library") and client.state()[0]["library"].stop.is_set()
    wait_for(lambda: wk.runs.get("library") is None or wk.runs["library"].stop.is_set())


def test_asks_for_one_users_songs_merge(settings: Settings) -> None:
    """As Worker.trigger does it: one user's ask, another's, then everyone's covers them."""
    client = bus.WorkerClient(settings)
    client.trigger("sweep", only=1)
    client.trigger("sweep", only=2)
    assert client.requested == {"sweep": {1, 2}}
    client.trigger("sweep")
    client.trigger("sweep", only=3)
    assert client.requested == {"sweep": None}
    client.follow("bandcamp")
    assert client.requested["bandcamp"] is None


def test_old_asks_are_dropped(settings: Settings) -> None:
    """An ask from before the worker came back (it was off for hours) does not start a job; the asks taken go
    with the next publish."""
    started: list[str] = []

    class Fake:
        def trigger(self, name: str, only: int | None = None) -> None:
            started.append(name)

        def wake(self) -> None:
            pass

        def published(self) -> tuple:
            return {}, {}, set()

        def finished(self) -> dict:
            return {}

    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO worker_requests (action, job, at) VALUES ('start', 'sync', ?)", (time.time() - 7200,))
        con.execute("INSERT INTO worker_requests (action, job, at) VALUES ('start', 'library', ?)", (time.time(),))
    assert "sync" not in bus.WorkerClient(settings).requested  # (too old for the web as well)
    hub = bus.Bus(Fake(), settings)  # type: ignore[arg-type]
    taken = hub._take(con)
    assert started == ["library"] and con.execute("SELECT count(*) FROM worker_requests").fetchone()[0] == 2
    hub._publish(con, taken)
    assert not con.execute("SELECT 1 FROM worker_requests").fetchone()
    con.close()


def test_an_ask_is_handed_over_once_though_the_database_is_busy(settings: Settings) -> None:
    """The publish that takes the asks off fails (a long write of a job): the next look does not start the job again,
    but takes a new ask."""
    started: list[str] = []

    class Fake:
        def trigger(self, name: str, only: int | None = None) -> None:
            started.append(name)

        def wake(self) -> None:
            pass

    hub = bus.Bus(Fake(), settings)  # type: ignore[arg-type]
    client = bus.WorkerClient(settings)
    con = db.connect(settings.db_path)
    client.trigger("sync")
    assert hub._take(con) and hub._take(con)
    client.trigger("library")
    hub._take(con)
    assert started == ["sync", "library"]
    con.close()


def test_the_log_is_sent_in_pieces_and_kept_short(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only new lines are written; a job keeps its newest LOG_LINES; a new run starts a new log."""
    monkeypatch.setattr(bus, "LOG_LINES", 5)
    vault = Vault.from_env(settings.data_dir, {})
    run = worker.Run(worker.schedule.BY_NAME["library"], settings, vault, "schedule")
    runs: dict = {"library": run}
    stub = type("W", (), {"published": lambda self: (runs, {}, set()), "finished": lambda self: {}})()
    hub = bus.Bus(stub, settings)  # type: ignore[arg-type]
    con = db.connect(settings.db_path)
    for n in range(3):
        run.note(f"line {n + 1}")
    hub._publish(con)
    for n in range(3, 8):
        run.note(f"line {n + 1}")
    hub._publish(con)
    client = bus.WorkerClient(settings)
    assert [line for _, line in client.state()[0]["library"].log] == [f"line {n}" for n in range(4, 9)]
    again = worker.Run(worker.schedule.BY_NAME["library"], settings, vault, "manual")
    again.note("fresh")
    runs["library"] = again
    hub._publish(con)
    assert [line for _, line in client.state()[0]["library"].log] == ["fresh"]
    con.close()


def test_health(settings: Settings) -> None:
    """Running while the heartbeat is fresh; starting just after the web server started it; down when it
    stopped by itself; off when this web server starts none."""
    client = bus.WorkerClient(settings)
    con = db.connect(settings.db_path)
    with con:
        db.set_meta(con, bus.SUPERVISOR, json.dumps({"started": time.time()}))
    assert client.health().word == "starting"
    told = {"started": time.time() - 5, "exit": 1, "exited": "2026-12-18T03:12:00", "again": "2026-12-18T03:13:00"}
    with con:
        db.set_meta(con, bus.SUPERVISOR, json.dumps(told))
    assert client.health() == bus.Health("down", exit=1, exited="2026-12-18T03:12:00", again="2026-12-18T03:13:00")
    with con:
        db.set_meta(con, bus.BEAT, json.dumps({"beat": time.time() - bus.ALIVE_SECONDS - 1}))
    assert client.health().word == "down" and client.state() == ({}, set())  # (an old beat: no runs)
    with con:
        db.set_meta(con, bus.BEAT, json.dumps({"beat": time.time(), "started": "2026-12-18T03:13:01"}))
    assert client.health() == bus.Health("running", since="2026-12-18T03:13:01")
    with con:
        con.execute("DELETE FROM meta WHERE key = ?", (bus.BEAT,))
    con.close()
    off = Settings(settings.data_dir, settings.library_dir, "127.0.0.1", 0, worker=False)
    assert bus.WorkerClient(off).health().word == "off"


def _hold_lock(folder: str, name: str, holding, release) -> None:
    locks.setup(Path(folder))
    with locks.Lock(name):
        holding.set()
        release.wait(10)


def _paced(folder: str, times) -> None:
    locks.setup(Path(folder))
    for _ in range(2):
        locks.Pace("test").wait(0.3)
        times.append(time.time())


def test_locks_and_pacing_hold_across_processes(tmp_path: Path) -> None:
    """A lock held in one process waits in another; one Pace spaces the requests of both."""
    ctx = multiprocessing.get_context("spawn")
    locks.setup(tmp_path)
    holding, release = ctx.Event(), ctx.Event()
    other = ctx.Process(target=_hold_lock, args=(str(tmp_path), "library", holding, release))
    other.start()
    try:
        assert holding.wait(20)
        got = threading.Event()
        threading.Thread(target=lambda: (locks.Lock("library").__enter__(), got.set()), daemon=True).start()
        assert not got.wait(0.5)  # (the other process holds it)
        release.set()
        assert got.wait(10)
    finally:
        release.set()
        other.join(10)
    times = ctx.Manager().list()
    procs = [ctx.Process(target=_paced, args=(str(tmp_path), times)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    spaced = sorted(times)
    assert len(spaced) == 4 and all(b - a >= 0.29 for a, b in itertools.pairwise(spaced))


def test_only_one_worker_holds_the_data_folder(tmp_path: Path) -> None:
    locks.setup(tmp_path)
    assert locks.hold("worker-test") is not None
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(1) as pool:
        assert pool.apply(_try_hold, (str(tmp_path),)) is False


def _try_hold(folder: str) -> bool:
    locks.setup(Path(folder))
    return locks.hold("worker-test") is not None


def test_the_supervisor_starts_the_worker_again(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker runs as a process of its own; killed, it starts again; the web server's stop ends it."""
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=True)  # (nothing runs on its schedule meanwhile)
    monkeypatch.setattr(supervisor, "FIRST_DELAY", 0.2)
    monkeypatch.setenv("ECHOLOT_SECRET_KEY", "")
    client = bus.WorkerClient(settings)
    keeper = supervisor.Supervisor(settings)
    keeper.start()
    try:
        wait_for(lambda: client.health().word == "running", 60)
        first = json.loads(db.get_meta(con, bus.BEAT) or "{}")["pid"]
        assert first == keeper.proc.pid  # type: ignore[union-attr]
        os.kill(first, signal.SIGKILL)
        wait_for(lambda: json.loads(db.get_meta(con, bus.BEAT) or "{}").get("pid") not in (None, first), 60)
        assert keeper.restarts == 1 and json.loads(db.get_meta(con, bus.SUPERVISOR) or "{}")["restarts"] == 1
    finally:
        keeper.stop()
    assert keeper.proc is not None and keeper.proc.poll() is not None
    assert client.health().word == "down"  # (its heartbeat taken back on the way out)
    con.close()
