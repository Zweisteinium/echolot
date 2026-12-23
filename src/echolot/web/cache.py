"""Figures the pages share (the library's counts and rings, the lists' tiers, the tab counts), computed for every
client at once: a value younger than FRESH seconds answers; one younger than STALE answers too while a thread
computes it anew; an older one, or none, is computed before the page. A request that changed the database
drops them all (common.get_db), so the page after a change shows it; WARM seconds after the last change a
thread computes those a page asked for in the last RECENT seconds again, so that page need not wait. The jobs write
in a process of their own: a value that took less than QUICK is computed anew once the database's files changed, so
a new song shows at once. A slower one answers once more while a thread computes it anew."""

import logging
import os
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from sqlite3 import Connection
from typing import Any, NamedTuple

from echolot import db

FRESH, STALE, WARM = 30, 120, 3  # seconds; WARM 0: not computed again after a change
RECENT = 900  # seconds
log = logging.getLogger(__name__)
QUICK = 0.05  # seconds
Compute = Callable[..., Any]
Stamp = tuple[int, ...]


class Kept(NamedTuple):
    at: float
    value: Any
    compute: Compute
    took: float
    stamp: Stamp  # the database's files when its computing began

    def age(self, path: str) -> float:
        """Its seconds. From before a change a quick one counts as STALE, a slow one as no longer FRESH once it has
        served 20 times what it took."""
        age = time.monotonic() - self.at
        if self.stamp == _stamp(path):
            return age
        if self.took < QUICK:
            return max(age, STALE)
        return max(age, FRESH) if age > 20 * self.took else age


_values: dict[tuple, Kept] = {}
_asked: dict[tuple, float] = {}  # when a page last asked for each
_computing: defaultdict[tuple, threading.Lock] = defaultdict(threading.Lock)
_generation = 0
_dropped: dict[tuple, Compute] = {}  # to compute again after a change
_lock = threading.Lock()
_timer: threading.Timer | None = None


def _stamp(path: str) -> Stamp:
    """Changes with every commit: the size and time of the database and its log."""
    out: list[int] = []
    for file in (path, f"{path}-wal"):
        try:
            found = os.stat(file)
        except OSError:
            continue
        out += (found.st_size, found.st_mtime_ns)
    return tuple(out)


def get(con: Connection, compute: Compute, *args: Any) -> Any:
    """compute(con, *args), shared by the pages asking with the same `args` (the user's scope, a range)."""
    path = con.execute("PRAGMA database_list").fetchone()["file"]
    key = (path, f"{compute.__module__}.{compute.__qualname__}", *args)
    _asked[key] = time.monotonic()
    hit = _values.get(key)
    age = hit.age(path) if hit else STALE
    if hit and age < FRESH:
        return hit.value
    lock = _computing[key]
    if hit and age < STALE:
        if lock.acquire(blocking=False):
            threading.Thread(target=_renew, args=(key, compute, lock), daemon=True).start()
        return hit.value
    with lock:  # concurrent pages wait for the one computation
        hit = _values.get(key)
        return hit.value if hit and hit.age(path) < FRESH else _compute(con, key, compute)


def _compute(con: Connection, key: tuple, compute: Compute) -> Any:
    generation, stamp, began = _generation, _stamp(key[0]), time.monotonic()
    value, now = compute(con, *key[2:]), time.monotonic()
    if generation == _generation:  # not dropped meanwhile
        _values[key] = Kept(now, value, compute, now - began, stamp)
    return value


def _renew(key: tuple, compute: Compute, lock: threading.Lock) -> None:
    try:
        con = db.connect(key[0])
        try:
            _compute(con, key, compute)
        finally:
            con.close()
    except Exception:  # the page keeps the value it has, or computes it
        log.exception("computing %s", key[1])
    finally:
        lock.release()


def clear() -> None:
    """Drop every value: the database changed."""
    global _generation, _timer
    with _lock:
        _generation += 1
        if WARM:
            since, kept = time.monotonic() - RECENT, list(_values.items())  # (a renew may add one meanwhile)
            for key in [k for k, at in list(_asked.items()) if at < since]:  # (each list ever opened, else)
                _asked.pop(key, None)
                _dropped.pop(key, None)
            _dropped.update({key: v.compute for key, v in kept if key in _asked})
        _values.clear()
        if _timer is not None:
            _timer.cancel()
        if WARM and _dropped:
            _timer = threading.Timer(WARM, _warm)
            _timer.daemon = True
            _timer.start()


def _warm() -> None:
    """Compute the dropped values again (each unless a page computes it already)."""
    with _lock:
        todo = dict(_dropped)
        _dropped.clear()
    for key, compute in todo.items():
        if key not in _values and (lock := _computing[key]).acquire(blocking=False):
            _renew(key, compute, lock)
