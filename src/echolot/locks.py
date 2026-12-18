"""Locks and request pacing shared by Echolot's processes: the web server and the worker (jobs/supervisor.py).

Each holds a thread lock for the threads of one process and an flock on a file in <data>/locks/ for the other
process. Before setup() (tests, tools run alone) only the thread lock counts."""

import fcntl
import os
import threading
import time
from pathlib import Path

_folder: list[Path] = []  # set by setup()


def setup(data_dir: Path) -> None:
    """Share the locks with the other processes of this data folder."""
    folder = data_dir / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    _folder[:] = [folder]


def _open(name: str) -> int | None:
    return os.open(_folder[0] / name, os.O_RDWR | os.O_CREAT, 0o600) if _folder else None


class Lock:
    """Reentrant within a thread, exclusive across threads and processes (`with LOCK:`)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._thread = threading.RLock()
        self._depth = 0
        self._fd: int | None = None

    def __enter__(self) -> "Lock":
        self._thread.acquire()
        try:
            if self._depth == 0 and (fd := _open(f"{self.name}.lock")) is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                except BaseException:
                    os.close(fd)
                    raise
                self._fd = fd
            self._depth += 1
        except BaseException:
            self._thread.release()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self._depth -= 1
        if self._depth == 0 and self._fd is not None:
            os.close(self._fd)  # (closing releases the flock)
            self._fd = None
        self._thread.release()


def hold(name: str) -> int | None:
    """An flock held for as long as the process runs (or until the descriptor is closed); None: another process
    holds it. Without setup() it always succeeds (-1)."""
    if (fd := _open(f"{name}.lock")) is None:
        return -1
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


class Pace:
    """Spaces the requests to one service: each starts at least `seconds` after the last one of any thread or
    process began (a service's rate limit counts them all)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._lock = threading.Lock()
        self._last = 0.0  # (monotonic) before setup()

    def wait(self, seconds: float) -> None:
        if seconds <= 0:
            return
        with self._lock:
            if (fd := _open(f"pace-{self.name}")) is None:
                time.sleep(max(0.0, self._last + seconds - time.monotonic()))
                self._last = time.monotonic()
                return
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    last = float(os.pread(fd, 32, 0) or 0)
                except ValueError:
                    last = 0.0
                wait = last + seconds - time.time()
                time.sleep(min(wait, seconds) if wait > 0 else 0)  # (a clock set back waits no longer than this)
                os.pwrite(fd, f"{time.time():<32.6f}".encode(), 0)
            finally:
                os.close(fd)
