"""Hearts and plays in Navidrome, as the user (navidrome.Listener: Echolot's trusted header). A library file's song
there is found by its path (ids kept). The user's hearts and plays are read back and kept a while, so a page never
waits long for Navidrome. Plays go out from a thread of their own: a play of a file Navidrome has not read yet, or
while Navidrome is away, is tried again for a while. Echolot itself keeps only when each user last played from a
playlist (list_plays): Navidrome does not know Echolot's playlists."""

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

from echolot.library import stars
from echolot.services import navidrome

log = logging.getLogger(__name__)
TIMEOUT = 4  # s for one call to Navidrome
LIKED = 10000  # hearts read at most
PLAYED = 200  # the latest songs played read
FRESH, STALE, AWAY = 60, 3600, 30  # s: an answer kept this long answers, one this old while it is asked again; a
# failed ask is not repeated this soon
UNREAD = 60  # s a file Navidrome lacked is not looked up again
RETRY, KEEP = 300, 4500  # s: a play Navidrome could not take is tried again this often, for this long (its hourly
# scan reads a file its watcher missed)
QUEUED = 500  # plays waiting at most
Heard = list[tuple[str, str, str]]  # (library file, when, Navidrome's id), the newest first
Key = tuple[str, str]  # (Navidrome's address, the user)
_ids: dict[tuple[str, str, str], tuple[str | None, float]] = {}  # (address, file, version) -> (its id, when)
_prefix: dict[str, str] = {}  # address -> where the library folder's files are in Navidrome's library ("tracks/")
_said: dict[str, float] = {}  # a log line -> when


class Unread(navidrome.NavidromeError):
    """Navidrome has not read the file yet (its watcher takes seconds, its hourly scan is the fallback)."""


def _note(text: str) -> None:
    """A log line, once in 10 min (a Navidrome away fails every play)."""
    if time.monotonic() - _said.get(text, -600) >= 600:
        _said[text] = time.monotonic()
        log.info(text)


# ---------------------------------------------------------------- a file's song in Navidrome


def song(me: navidrome.Listener, file: str, tracks: str) -> dict[str, Any] | None:
    """Navidrome's song of a library file (relative to the library folder `tracks`), as the user sees it (their
    heart: starred), None while Navidrome has not read the file. Its path in Navidrome's library starts with the
    folder's name (Navidrome reads the folder above), or not (it reads the folder itself)."""
    known = _prefix.get(me.url)
    for prefix in [known] if known is not None else [f"{tracks}/", ""]:
        path = posixpath.normpath(prefix + file)  # (a file of your music folder: ../<folder>/...)
        if path.startswith("../"):
            continue
        for s in me.songs(path=path, _start=0, _end=10):  # (path is a start: the same path, exactly)
            if s.get("path") == path and not s.get("missing"):
                _prefix[me.url] = prefix
                return s
    return None


def song_id(me: navidrome.Listener, file: str, version: str, tracks: str) -> str:
    """Navidrome's id of a library file (as song), kept by the file's version (its id changes with its tags)."""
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


# ---------------------------------------------------------------- the user's hearts and plays, kept


class Kept:
    """Navidrome's answers per user: a FRESH one answers, a STALE one answers while a thread asks again, none waits
    for the thread at most `wait` seconds (then None: the page goes on without). A failed ask waits AWAY. A change
    made here while a thread asks goes into its answer too (Navidrome's may be from before it)."""

    def __init__(self, ask: Callable[[navidrome.Listener, str, str], Heard]) -> None:
        self.ask = ask
        self.values: dict[Key, tuple[float, Heard]] = {}
        self.failed: dict[Key, float] = {}
        self.asking: dict[Key, threading.Event] = {}
        self.changes: dict[Key, list[Callable[[Heard], Heard]]] = {}  # made while a thread asks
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
            asked.wait(wait)
        when, value = self.values.get(key, (-STALE, None))
        return value if time.monotonic() - when < STALE else None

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
        """Change the kept answer as Navidrome now has it (a heart given here), and the one on its way."""
        key = (me.url, me.user)
        with self.lock:
            if key in self.values:
                when, value = self.values[key]
                self.values[key] = (when, change(value))
            if key in self.asking:
                self.changes.setdefault(key, []).append(change)

    def stale(self, me: navidrome.Listener) -> None:
        """Ask again at the next look; the answer kept answers meanwhile (a play told)."""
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
    """The songs by their last play, the latest first (Navidrome keeps one play date per song: the latest; songs
    never played come after them, without one)."""
    songs = me.songs(_sort="play_date", _order="DESC", _start=0, _end=PLAYED)
    return _heard(songs, "playDate", tracks, yours)


liked = Kept(_ask_liked)  # the user's hearts, the newest first
played = Kept(_ask_played)  # the songs the user played, the latest first


def heart(con: sqlite3.Connection, uid: int, me: navidrome.Listener, file: str, version: str, tracks: str, on: bool):
    """Give a library file the user's heart (on), or take it back. One taken back stays off: the likes lists'
    hearts (library/stars) do not give it again for that like, one given here may go with the like."""
    nid = song_id(me, file, version, tracks)
    me.star(nid, on)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    liked.change(me, lambda hearts: ([(file, stamp, nid)] if on else []) + [h for h in hearts if h[0] != file])
    mine = "user_id = ? AND (file = ? OR song_key IN (SELECT key FROM songs WHERE file = ?))"  # (an upgraded song's
    # heart: stars.file is its file before until the next sync)
    with con:
        con.execute(f"UPDATE stars SET taken_back = ? WHERE {mine}", (int(not on), uid, file, file))


# ---------------------------------------------------------------- plays


@dataclass
class Play:
    """A play to tell Navidrome: the file plays now (at None), or was played from `at` (seconds since 1970)."""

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
    """Tell Navidrome of a play, soon (the sender's thread: the player never waits)."""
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
        except Exception:  # (the thread sends every user's plays: it must live on)
            log.exception("plays to Navidrome")


def _unsent(e: navidrome.NavidromeError) -> bool:
    """Whether a play surely did not reach Navidrome, so it may go again: no connection was made (refused, a name
    not found) or a proxy said Navidrome is away (502, 503). Not after a timeout once it was sent: Navidrome may
    have counted it, and passed it on."""
    cause = e.__cause__
    if isinstance(cause, urllib.error.HTTPError):
        return cause.code in (502, 503)
    return isinstance(cause, urllib.error.URLError)  # (urlopen's errors before its request was sent)


def send_due() -> int:
    """Tell Navidrome the plays that are due: how many it took. A play it could not take yet waits again, for
    KEEP: one of a file it has not read, or one that never reached it (away). Playing now goes either way."""
    now, sent = time.monotonic(), 0
    with _wake:
        due = [p for p in _plays if p.due <= now]
        _plays[:] = [p for p in _plays if p.due > now]
    for p in due:
        again = False
        try:
            nid = song_id(p.me, p.file, p.version, p.tracks)
        except navidrome.NavidromeError as e:  # (nothing sent yet)
            again, said = str(e) != navidrome.UNTRUSTED, str(e)
        else:
            try:
                p.me.scrobble(nid, p.at)
            except navidrome.NavidromeError as e:
                again, said = _unsent(e), str(e)
            except (ValueError, OverflowError) as e:  # (a time that is no number: dropped, the others go on)
                said = str(e)
            else:
                sent += 1
                if p.at is not None:
                    played.stale(p.me)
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
    """The user played a song from this playlist now (Home's order)."""
    now = datetime.now().isoformat(timespec="seconds")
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
    with _wake:
        _plays.clear()
