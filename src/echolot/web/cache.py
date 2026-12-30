"""Figures the pages share, computed once for all clients.

Younger than FRESH they answer. Older ones that took long answer too, while a thread renews them a moment later. A
request that changed the database drops them all. The jobs write from another process, seen by the database files'
stamp. Slow figures asked within RECENT are kept young, so the first page after a pause is quick too."""

import contextlib
import logging
import os
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from sqlite3 import Connection
from typing import Any, NamedTuple

from echolot import db

FRESH, STALE, WARM = 30, 120, 3  # seconds; WARM: this long after a change, dropped values are computed again (0: never)
RECENT = 900  # seconds since a page asked, to still be warmed
OLD, KEEP = 1800, 12 * 3600  # seconds; OLD: a slow value answers at most this long. KEEP: since a page asked, to stay
ROUND = 600  # seconds between renewals of the slow values
PAUSE = 0.7  # seconds before a renewal, so the page that asked is sent first
log = logging.getLogger(__name__)
QUICK = 0.05  # seconds; a value computed quicker is renewed on any change of the database
Compute = Callable[..., Any]
Stamp = tuple[int, ...]


class Kept(NamedTuple):
    at: float
    value: Any
    compute: Compute
    took: float
    stamp: Stamp  # the database's files when computing began

    def age(self, path: str) -> float:
        """Seconds. After a change a quick value counts as STALE, a slow one as not FRESH once it has served 20 times
        its computing time."""
        age = time.monotonic() - self.at
        if self.stamp == _stamp(path):
            return age
        if self.took < QUICK:
            return max(age, STALE)
        return max(age, FRESH) if age > 20 * self.took else age


_values: dict[tuple, Kept] = {}
_asked: dict[tuple, float] = {}
_computing: defaultdict[tuple, threading.Lock] = defaultdict(threading.Lock)
_generation = 0
_dropped: dict[tuple, Compute] = {}  # to compute again after a change
_lock = threading.Lock()
_timer: threading.Timer | None = None
_keeper: threading.Thread | None = None
_soon: set[tuple] = set()  # keys about to be renewed
_waiting = threading.Event()  # never set: a pause that tests' clocks leave alone
_here = threading.local()  # .computing: this thread computes a value, its parts must be young


def _stamp(path: str) -> Stamp:
    """Size and time of the database and its WAL: change with every commit."""
    out: list[int] = []
    for file in (path, f"{path}-wal"):
        try:
            found = os.stat(file)
        except OSError:
            continue
        out += (found.st_size, found.st_mtime_ns)
    return tuple(out)


def get(con: Connection, compute: Compute, *args: Any) -> Any:
    """compute(con, *args), shared by pages asking with the same args."""
    path = con.execute("PRAGMA database_list").fetchone()["file"]
    key, within = (path, f"{compute.__module__}.{compute.__qualname__}", *args), getattr(_here, "computing", False)
    if not within:
        _asked[key] = time.monotonic()
    hit = _values.get(key)
    age = hit.age(path) if hit else OLD
    if hit and age < FRESH:
        return hit.value
    lock = _computing[key]
    if hit and not within and age < (STALE if hit.took < QUICK else OLD):
        if key not in _soon:
            _soon.add(key)
            threading.Thread(target=_renew_soon, args=(key, compute), daemon=True).start()
        return hit.value
    with lock:  # concurrent pages wait for one computation
        hit = _values.get(key)
        return hit.value if hit and hit.age(path) < FRESH else _compute(con, key, compute)


def _compute(con: Connection, key: tuple, compute: Compute) -> Any:
    generation, stamp, began = _generation, _stamp(key[0]), time.monotonic()
    outer, _here.computing = getattr(_here, "computing", False), True
    try:
        value, now = compute(con, *key[2:]), time.monotonic()
    finally:
        _here.computing = outer
    if generation == _generation:  # not dropped meanwhile
        _values[key] = Kept(now, value, compute, now - began, stamp)
        _keep()
    return value


def _renew_soon(key: tuple, compute: Compute) -> None:
    _waiting.wait(PAUSE)
    _soon.discard(key)
    if (lock := _computing[key]).acquire(blocking=False):
        _renew(key, compute, lock)


def _renew(key: tuple, compute: Compute, lock: threading.Lock) -> None:
    try:
        with contextlib.closing(db.connect(key[0])) as con:
            _compute(con, key, compute)
    except Exception:  # the page keeps the old value, or computes it
        log.exception("computing %s", key[1])
    finally:
        lock.release()


def clear() -> None:
    global _generation, _timer
    with _lock:
        _generation += 1
        if WARM:
            since, kept = time.monotonic() - RECENT, list(_values.items())  # a renewal may add one meanwhile
            for key in [k for k, at in list(_asked.items()) if at < since]:  # else every list ever opened stays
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
    with _lock:
        todo = dict(_dropped)
        _dropped.clear()
    for key, compute in todo.items():
        if key not in _values and (lock := _computing[key]).acquire(blocking=False):
            _renew(key, compute, lock)


def _keep() -> None:
    global _keeper
    if WARM and _keeper is None:
        _keeper = threading.Thread(target=_rounds, daemon=True, name="figures")
        _keeper.start()


def _rounds() -> None:
    while not _waiting.wait(ROUND):
        renew_slow()


def renew_slow() -> None:
    """Renews the slow values asked for lately and drops those nobody asks for any more."""
    now = time.monotonic()
    for key, hit in list(_values.items()):
        if now - _asked.get(key, hit.at) > KEEP:
            _values.pop(key, None)
            _asked.pop(key, None)
            continue
        due = key in _asked and hit.took >= QUICK and hit.age(key[0]) >= FRESH
        if due and (lock := _computing[key]).acquire(blocking=False):
            _renew(key, hit.compute, lock)
