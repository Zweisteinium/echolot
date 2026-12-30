"""Hearts and plays in Navidrome, as the user. A file's song is found by path, answers are kept so a page never
waits long, and plays go out from a thread of their own with retries."""

import logging
import posixpath
import sqlite3
import threading
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from echolot import db
from echolot.library import stars
from echolot.services import navidrome

log = logging.getLogger(__name__)
TIMEOUT = 4  # s for one call to Navidrome
LIKED = 10000
PLAYED = 200
COUNTED = 2000  # songs, the most played first
FRESH, STALE, AWAY = 60, 3600, 30  # s: answers; answers while asked again; no retry after a failed ask
OLD, GLANCE = 12 * 3600, 0.3  # s: answers when Navidrome takes longer than GLANCE
UNREAD = 60  # s a file Navidrome lacked is not looked up again
RETRY, KEEP = 300, 4500  # s: a play is retried this often for this long (Navidrome's hourly scan reads missed files)
QUEUED = 500
Heard = list[tuple[str, str, str]]  # (library file, when, Navidrome's id), newest first
Key = tuple[str, str]  # (Navidrome's address, the user)
_ids: dict[tuple[str, str, str], tuple[str | None, float]] = {}  # (address, file, version) -> (id, when)
_prefix: dict[str, str] = {}  # address -> the library folder's place in Navidrome's library
_said: dict[str, float] = {}  # log line -> when


class Unread(navidrome.NavidromeError):
    """Navidrome has not read the file yet."""


def _note(text: str) -> None:
    """Once in 10 min, a Navidrome away fails every play."""
    if time.monotonic() - _said.get(text, -600) >= 600:
        _said[text] = time.monotonic()
        log.info(text)


# ---------------------------------------------------------------- a file's song


def song(me: navidrome.Listener, file: str, tracks: str) -> dict[str, Any] | None:
    """None while Navidrome has not read the file. Its paths start with the library folder's name when it reads the
    folder above, else not."""
    known = _prefix.get(me.url)
    for prefix in [known] if known is not None else [f"{tracks}/", ""]:
        path = posixpath.normpath(prefix + file)
        if path.startswith("../"):
            continue
        for s in me.songs(path=path, _start=0, _end=10):  # `path` matches a start, so compare exactly
            if s.get("path") == path and not s.get("missing"):
                _prefix[me.url] = prefix
                return s
    return None


def song_id(me: navidrome.Listener, file: str, version: str, tracks: str) -> str:
    """Kept by the file's version: the id changes with its tags."""
    key, now = (me.url, file, version), time.monotonic()
    nid, when = _ids.get(key, (None, -UNREAD))
    if nid is None and now - when >= UNREAD:
        found = song(me, file, tracks)
        nid = found["id"] if found else None
        if len(_ids) > 50000:
            _ids.clear()
        _ids[key] = (nid, now)
    if nid is None:
        raise Unread("Navidrome has not read this file yet")
    return nid


# ---------------------------------------------------------------- hearts and plays, kept


class Kept:
    """Answers per user. Waits at most `wait` s for an ask, then None. A change made while a thread asks is applied
    to its answer too, which may predate it."""

    def __init__(self, ask: Callable[[navidrome.Listener, str, str], Heard]) -> None:
        self.ask = ask
        self.values: dict[Key, tuple[float, Heard]] = {}
        self.failed: dict[Key, float] = {}
        self.asking: dict[Key, threading.Event] = {}
        self.changes: dict[Key, list[Callable[[Heard], Heard]]] = {}
        self.lock = threading.Lock()

    def get(self, me: navidrome.Listener, tracks: str, yours: str, wait: float) -> Heard | None:
        key, now = (me.url, me.user), time.monotonic()
        with self.lock:
            when, value = self.values.get(key, (-STALE, None))
            if now - when < FRESH:
                return value
            asked = self.asking.get(key)
            if asked is None and now - self.failed.get(key, -AWAY) >= AWAY:
                asked = self.asking[key] = threading.Event()
                threading.Thread(target=self._ask, args=(me, tracks, yours, key, asked), daemon=True).start()
        if now - when < STALE:
            return value
        if asked is not None and wait > 0:
            asked.wait(wait if value is None or now - when >= OLD else min(wait, GLANCE))
        when, value = self.values.get(key, (-OLD, None))
        return value if time.monotonic() - when < OLD else None

    def _ask(self, me: navidrome.Listener, tracks: str, yours: str, key: Key, asked: threading.Event) -> None:
        value: Heard | None = None
        try:
            value = self.ask(me, tracks, yours)
        except navidrome.NavidromeError as e:
            _note(f"Navidrome as {me.user}: {e}")
        finally:
            with self.lock:
                changes = self.changes.pop(key, [])
                if value is None:
                    self.failed[key] = time.monotonic()
                else:
                    for change in changes:
                        value = change(value)
                    self.values[key] = (time.monotonic(), value)
                    self.failed.pop(key, None)
                self.asking.pop(key, None)
            asked.set()

    def change(self, me: navidrome.Listener, change: Callable[[Heard], Heard]) -> None:
        key = (me.url, me.user)
        with self.lock:
            if key in self.values:
                when, value = self.values[key]
                self.values[key] = (when, change(value))
            if key in self.asking:
                self.changes.setdefault(key, []).append(change)

    def stale(self, me: navidrome.Listener) -> None:
        with self.lock:
            if (key := (me.url, me.user)) in self.values:
                when, value = self.values[key]
                self.values[key] = (min(when, time.monotonic() - FRESH), value)

    def clear(self) -> None:
        with self.lock:
            self.values.clear()
            self.failed.clear()
            self.changes.clear()


def _heard(songs: list[dict[str, Any]], field: str, tracks: str, yours: str) -> Heard:
    out = []
    for s in songs:
        file = stars.file_of(s.get("path") or "", tracks, yours)
        if file and s.get(field) and not s.get("missing"):
            out.append((file, str(s[field]), str(s["id"])))
    return out


def _ask_liked(me: navidrome.Listener, tracks: str, yours: str) -> Heard:
    songs = me.songs(starred="true", _sort="starred_at", _order="DESC", _start=0, _end=LIKED)
    return _heard(songs, "starredAt", tracks, yours)


def _ask_played(me: navidrome.Listener, tracks: str, yours: str) -> Heard:
    """Navidrome keeps only the latest play date per song, never played ones come last without one."""
    songs = me.songs(_sort="play_date", _order="DESC", _start=0, _end=PLAYED)
    return _heard(songs, "playDate", tracks, yours)


def _ask_counted(me: navidrome.Listener, tracks: str, yours: str) -> Heard:
    """(file, how often played, id), the most played first."""
    songs = me.songs(_sort="play_count", _order="DESC", _start=0, _end=COUNTED)
    return _heard(songs, "playCount", tracks, yours)


liked = Kept(_ask_liked)
played = Kept(_ask_played)
counted = Kept(_ask_counted)


def heart(con: sqlite3.Connection, uid: int, me: navidrome.Listener, file: str, version: str, tracks: str, on: bool):
    """One taken back stays off: library/stars does not give it again for that like."""
    nid = song_id(me, file, version, tracks)
    me.star(nid, on)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    liked.change(me, lambda hearts: ([(file, stamp, nid)] if on else []) + [h for h in hearts if h[0] != file])
    mine = "user_id = ? AND (file = ? OR song_key IN (SELECT key FROM songs WHERE file = ?))"  # an upgraded song's stars.file is the old
    # file until the next sync
    with con:
        con.execute(f"UPDATE stars SET taken_back = ? WHERE {mine}", (int(not on), uid, file, file))


# ---------------------------------------------------------------- plays


@dataclass
class Play:
    """at None: playing now, else played at `at` (epoch seconds)."""

    me: navidrome.Listener
    file: str
    version: str
    tracks: str
    at: float | None = None
    due: float = 0.0
    until: float = 0.0


_plays: list[Play] = []
_wake = threading.Condition()
_sender: threading.Thread | None = None


def tell(play: Play) -> None:
    """Returns at once, the player never waits."""
    now = time.monotonic()
    with _wake:
        if len(_plays) >= QUEUED:
            return _note(f"plays not told to Navidrome: {QUEUED} wait already")
        play.due, play.until = now, now + KEEP
        _plays.append(play)
        _wake.notify()
    _start()


def _start() -> None:
    global _sender
    with _wake:
        if _sender is None or not _sender.is_alive():
            _sender = threading.Thread(target=_send_forever, daemon=True, name="plays")
            _sender.start()


def _send_forever() -> None:
    while True:
        with _wake:
            while (due := min((p.due for p in _plays), default=None)) is None or due > time.monotonic():
                _wake.wait(None if due is None else due - time.monotonic())
        try:
            send_due()
        except Exception:  # the thread must live on
            log.exception("plays to Navidrome")


def _unsent(e: navidrome.NavidromeError) -> bool:
    """Whether a play surely did not arrive: no connection, or 502/503. Not after a timeout once sent, it may have
    counted."""
    cause = e.__cause__
    if isinstance(cause, urllib.error.HTTPError):
        return cause.code in (502, 503)
    return isinstance(cause, urllib.error.URLError)  # urlopen errors before sending


def send_due() -> int:
    """Returns how many Navidrome took."""
    now, sent = time.monotonic(), 0
    with _wake:
        due = [p for p in _plays if p.due <= now]
        _plays[:] = [p for p in _plays if p.due > now]
    for p in due:
        again = False
        try:
            nid = song_id(p.me, p.file, p.version, p.tracks)
        except navidrome.NavidromeError as e:
            again, said = str(e) != navidrome.UNTRUSTED, str(e)
        else:
            try:
                p.me.scrobble(nid, p.at)
            except navidrome.NavidromeError as e:
                again, said = _unsent(e), str(e)
            except (ValueError, OverflowError) as e:  # dropped, the others go on
                said = str(e)
            else:
                sent += 1
                if p.at is not None:
                    played.stale(p.me)
                    counted.stale(p.me)
                continue
        if p.at is None:
            continue
        if again and now + RETRY < p.until:
            p.due = now + RETRY
            with _wake:
                _plays.append(p)
        else:
            _note(f"a play not told to Navidrome ({p.me.user}, {p.file}): {said}")
    return sent


def list_played(con: sqlite3.Connection, uid: int, key: str) -> None:
    now = db.now()
    upsert = "ON CONFLICT (user_id, list_key) DO UPDATE SET played = excluded.played"
    with con:
        con.execute(f"INSERT INTO list_plays VALUES (?, ?, ?) {upsert}", (uid, key, now))


def forget() -> None:
    """Drop what is kept and waits (tests)."""
    _ids.clear()
    _prefix.clear()
    _said.clear()
    liked.clear()
    played.clear()
    counted.clear()
    with _wake:
        _plays.clear()
