"""Genres and BPM (Server settings, Genres and BPM: off unless switched on). The analysis container
(services/sense) hears each library file once, Echolot stores the answers (library/sense) and judges each song's
genre and tempo from them. In the full mode a Spotify song's artists' genres are looked up first.

- NewFiles, a thread beside the worker's jobs, hears each file filed while Echolot runs seconds after it arrives:
  a download, an upload, an upgrade. It is no job. The Lossy check is part of each download, and this comes right
  after it, so a download never waits for the container.
- The job hears the rest, a few files at a time: the library from before, and what the thread could not do (the
  container down, the jobs paused, a restart in between). Upkeep starts it while such files wait (due).

Both claim a file before they ask about it (_take), so no file is heard twice."""

import concurrent.futures
import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.config import Settings
from echolot.library import existing, genres, originals, sense
from echolot.services import sense as container
from echolot.services import spotify
from echolot.settings import options
from echolot.settings.vault import Vault

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
BATCH = 40  # files heard before their songs are judged, so the pages fill while a long run goes on
RETRY = 1800  # s before upkeep starts the job again after the container did not answer
ALL_FAIL = 8  # files failing from a run's start, none heard: the container's folder or models, not the files
TICK = 10  # s between NewFiles' looks for files just filed
AT_ONCE = 4  # new files a look hears itself: more (a folder uploaded) are the job's, a few at a time
REF = "INSERT INTO genre_refs (key, spotify, at) VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET spotify = excluded.spotify"
SPOTIFY = "SELECT s.key FROM songs s JOIN files f ON f.path = s.file LEFT JOIN genre_refs r ON r.key = s.key WHERE s.key LIKE 'spotify:%' AND r.spotify IS NULL"
_down = {"until": 0.0}
_busy: set[str] = set()  # the files being heard now, by the job or by NewFiles
_lock = threading.Lock()
_new: dict[str, int | None] = {"mark": None}  # the files' rowid up to which NewFiles looked (None: not running)


def _take(con: sqlite3.Connection, side: sqlite3.Connection, opts: options.Genres, w: sense.Waiting) -> bool:
    """Whether to ask about `w` now: nobody else is, and it still waits (the other may have heard it since)."""
    with _lock:
        if w.path in _busy:
            return False
        _busy.add(w.path)
    if sense.waiting(con, side, opts, paths=[w.path]):
        return True
    _done(w.path)
    return False


def _done(path: str) -> None:
    with _lock:
        _busy.discard(path)


def _arriving(con: sqlite3.Connection) -> set[str]:
    """The files NewFiles hears now or will in a moment: being heard, or filed since its last look."""
    with _lock:
        busy = set(_busy)
    if _new["mark"] is None:
        return busy
    return busy | {r[0] for r in con.execute("SELECT path FROM files WHERE rowid > ?", (_new["mark"],))}


def _well(url: str) -> bool:
    """The container answers and can analyse: a failure was the file's."""
    try:
        return bool(container.health(url).get("ready"))
    except container.SenseError:
        return False


def due(con: sqlite3.Connection, run: "Run") -> bool:
    """Switched on, and files wait to be heard (other than those NewFiles has in hand) or songs to be judged. Not
    right after the container failed, and not while the full mode lacks its model (saving the settings says so
    once). Upkeep asks: it never raises."""
    try:
        opts = options.get(con, options.Genres)
        if not opts.on or time.time() < _down["until"]:
            return False
        mdl = sense.model(run.data) if opts.mode == "full" else None
        if opts.mode == "full" and mdl is None:
            return False
        side = sense.connect(run.data)
        try:
            theirs = _arriving(con)
            if any(w.path not in theirs for w in sense.waiting(con, side, opts, len(theirs) + 1)):
                return True
            stale = "SELECT 1 FROM song_genres WHERE model != ? LIMIT 1"
            return con.execute(stale, (sense.signature(opts, mdl),)).fetchone() is not None
        finally:
            side.close()
    except Exception:  # (a broken store or model file must not stop upkeep: the job itself says what is wrong)
        log.exception("genres: due")
        return False


def run(run: "Run") -> str:
    con = run.connect()
    opts = options.get(con, options.Genres)
    if not opts.on:
        con.close()
        return "off (Server settings, Genres and BPM)"
    side = sense.connect(run.data)
    try:
        try:
            mdl = sense.model(run.data) if opts.mode == "full" else None
        except ValueError as e:
            return str(e)
        if opts.mode == "full" and mdl is None:
            return f"The full mode needs its model: the file {sense.MODEL} in Echolot's data folder."
        counts: Counter[str] = Counter(moved=sense.carry(con, side))
        asked = _spotify_genres(run, con) if mdl is not None else []
        todo = run.todo(sense.waiting(con, side, opts), lambda w: w.path)
        try:
            if todo or not sense.labels(side):
                _ready(opts.url, side)
            run.say("Judging the songs heard already")  # (first: a long run would keep them waiting)
            counts["judged"] += sense.judge(con, side, opts, mdl, asked) if asked else 0
            counts["judged"] += sense.judge(con, side, opts, mdl)
            if todo:
                _hear(run, con, side, opts, mdl, todo, counts)
        except container.SenseError as e:
            _down["until"] = time.time() + RETRY
            return f"{e} {_summary(counts, run)}".strip()
        return _summary(counts, run) or "nothing to do"
    finally:
        side.close()
        con.close()


def _summary(counts: Counter[str], run: "Run") -> str:
    names = {"heard": "{} heard", "failed": "{} can't be read", "moved": "{} taken over", "judged": "{} judged"}
    parts = [text.format(counts[k]) for k, text in names.items() if counts[k]]
    return ", ".join(parts + ([f"{run.left} left"] if run.left else []))


def _ready(url: str, side: sqlite3.Connection) -> dict[str, Any]:
    """The container's state once it can analyse (else SenseError), with the styles' names stored."""
    state = container.health(url)
    if not state.get("ready"):
        raise container.SenseError("The analysis container has no models yet. Accept their licence in Server settings.")
    if not sense.labels(side):
        sense.set_labels(side, container.labels(url))
    return state


def _hear(
    run: "Run",
    con: sqlite3.Connection,
    side: sqlite3.Connection,
    opts: options.Genres,
    mdl: genres.Model | None,
    todo: list[sense.Waiting],
    counts: Counter[str],
) -> None:
    """Ask the container about `todo`, `opts.parallel` files at a time, and judge their songs batch by batch. A
    file it can't analyse is noted and left. When nothing works from the start, the fault is not the files': the
    run ends and says so."""
    state = container.health(opts.url)
    folder, fresh, total, failed = run.paths.tracks.name, [], len(todo), 0

    def ask(w: sense.Waiting) -> dict[str, Any]:
        return container.analyse(opts.url, f"{folder}/{w.path}", w.maest, w.tempo)

    def judge() -> None:
        counts["judged"] += sense.judge(con, side, opts, mdl, sense.songs_of(con, fresh))
        fresh.clear()

    width = max(1, min(opts.parallel, int(state.get("workers") or 1)))
    with concurrent.futures.ThreadPoolExecutor(width) as pool:
        queue, flying, n = iter(enumerate(todo, 1)), {}, 0
        try:
            while True:
                while len(flying) < width and (nxt := next(queue, None)):
                    if run.ending(nxt[0], total):
                        queue = iter(())
                        break
                    if _take(con, side, opts, nxt[1]):
                        flying[pool.submit(ask, nxt[1])] = nxt[1]
                    else:
                        n += 1  # (NewFiles has it, or heard it since the list was made)
                if not flying:
                    break
                done, _ = concurrent.futures.wait(flying, return_when=concurrent.futures.FIRST_COMPLETED)
                gone = None
                for future in done:
                    w, n = flying.pop(future), n + 1
                    try:
                        sense.store(side, w, future.result(), sense.tag_tempo(originals.load(con, w.path)))
                        counts["heard"] += 1
                        fresh.append(w.path)
                    except container.SenseError as e:
                        if not isinstance(e, container.Unreadable) and not _well(opts.url):
                            gone = gone or e  # (the answers that did come are still kept)
                            continue
                        sense.fail(side, w.path, str(e), w.length)  # (the container is well: it is the file)
                        counts["failed"], failed = counts["failed"] + 1, failed + 1
                        run.note(f"{w.path}: {e}")
                        if failed >= ALL_FAIL and not counts["heard"]:
                            gone = container.SenseError(f"The first {failed} files all failed. The last: {e}")
                    finally:
                        _done(w.path)
                    run.say(f"{run.of(n, total)}: {w.path}", n, total)
                if gone:
                    raise gone
                if len(fresh) >= BATCH:
                    judge()
        finally:
            for waiting, w in flying.items():
                waiting.cancel()
                _done(w.path)
            judge()


def _spotify_genres(run: "Run", con: sqlite3.Connection) -> list[str]:
    """Asks Spotify for the genres of the artists of the Spotify songs not asked about yet. The songs asked about."""
    keys = [r[0] for r in con.execute(SPOTIFY + " ORDER BY s.key")]
    asked, error = artist_genres(con, run.vault, keys, lambda: run.stop.is_set() or run.give_way.is_set(), run.say)
    if error:
        run.note(f"Spotify's artist genres: {error}")
    return asked


def artist_genres(
    con: sqlite3.Connection,
    vault: Vault,
    keys: list[str],
    halt: Callable[[], bool] = lambda: False,
    say: Callable[[str], Any] = lambda text: None,
) -> tuple[list[str], str]:
    """Stores the genres of the artists of the Spotify songs `keys` (Spotify has none per song), 50 songs a
    request: the songs asked about, and Spotify's error if it failed."""
    found = 0
    try:
        sp = spotify.Spotify(con, vault) if keys else None
        for i in range(0, len(keys), 50):
            if halt():
                break
            part = keys[i : i + 50]
            tracks = sp.get("/tracks?ids=" + ",".join(k.partition(":")[2] for k in part)).get("tracks") or []
            artists = {t["id"]: [a["id"] for a in t.get("artists") or []] for t in tracks if t}
            ids = sorted({a for v in artists.values() for a in v})
            said: dict[str, list[str]] = {}
            for j in range(0, len(ids), 50):
                for a in sp.get("/artists?ids=" + ",".join(ids[j : j + 50])).get("artists") or []:
                    if a:
                        said[a["id"]] = list(a.get("genres") or [])
            with con:
                for key in part:
                    theirs = [said.get(a, []) for a in artists.get(key.partition(":")[2], [])]
                    con.execute(REF, (key, json.dumps(theirs), sense.now()))
            found += len(part)
            say(f"Asking Spotify for the artists' genres: {found} of {len(keys)}")
    except spotify.SpotifyError as e:
        log.info("genres: Spotify's artist genres: %s", e)
        return keys[:found], str(e)
    return keys[:found], ""


class NewFiles:
    """Hears each file filed while Echolot runs, seconds after it arrives, one at a time and beside any job, and
    judges its songs at once. A filing writes the file's row anew, so a row above the last look is a new file. What
    was there at the first look is the job's, as is what this can't do now."""

    def __init__(self, settings: Settings, vault: Vault) -> None:
        self.settings, self.vault = settings, vault
        self.mark: int | None = None  # the files' highest rowid looked at
        self.stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="genres-new", daemon=True)
        self._thread.start()

    def close(self, wait: float = 5) -> None:
        self.stop.set()
        _new["mark"] = None
        if self._thread:
            self._thread.join(timeout=wait)

    def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # (a broken store or model file: the job says what is wrong)
                log.exception("genres: new files")
            if self.stop.wait(TICK):
                return

    def tick(self) -> int:
        """One look: hears the files filed since the last. How many were heard."""
        con = db.connect(self.settings.db_path)
        try:
            top = con.execute("SELECT coalesce(max(rowid), 0) FROM files").fetchone()[0]
            if self.mark is None or top < self.mark:  # (the first look, or the table was made anew)
                self._looked(top)
                return 0
            if top == self.mark:
                return 0
            opts = options.get(con, options.Genres)
            if opts.on and options.get(con, options.Jobs).paused:
                return 0  # (heard after the resume)
            heard = self._hear(con, opts, top) if opts.on and time.time() >= _down["until"] else 0
            self._looked(top)
            return heard
        finally:
            con.close()

    def _looked(self, top: int) -> None:
        self.mark = _new["mark"] = top

    def _hear(self, con: sqlite3.Connection, opts: options.Genres, top: int) -> int:
        data, library = self.settings.data_dir, self.settings.library_dir
        mdl = sense.model(data) if opts.mode == "full" else None
        if library is None or (opts.mode == "full" and mdl is None):
            return 0
        sql = f"SELECT path FROM files WHERE rowid > ? AND rowid <= ? AND {existing.OWN}"
        new = [r[0] for r in con.execute(sql, (self.mark, top))]
        side, heard = sense.connect(data), []
        try:
            sense.carry(con, side)
            try:
                todo = sense.waiting(con, side, opts, paths=new)
                if todo and not sense.labels(side):
                    _ready(opts.url, side)
                for w in todo[:AT_ONCE]:
                    if not self.stop.is_set() and _take(con, side, opts, w):
                        heard += self._ask(con, side, opts, w, library.name)
            except container.SenseError as e:
                log.info("genres: new files left for the job: %s", e)
            keys = sense.songs_of(con, heard)
            if mdl is not None:
                ask = [r[0] for r in con.execute(SPOTIFY) if r[0] in keys]
                artist_genres(con, self.vault, ask, self.stop.is_set)
            sense.judge(con, side, opts, mdl, keys)
        finally:
            side.close()
        return len(heard)

    def _ask(
        self, con: sqlite3.Connection, side: sqlite3.Connection, opts: options.Genres, w: sense.Waiting, folder: str
    ) -> list[str]:
        """Hears `w` (claimed): [its path] when heard. A file the container can't analyse is noted. SenseError
        when the container itself fails."""
        try:
            answer = container.analyse(opts.url, f"{folder}/{w.path}", w.maest, w.tempo)
            sense.store(side, w, answer, sense.tag_tempo(originals.load(con, w.path)))
            log.info("genres: heard %s", w.path)
            return [w.path]
        except container.SenseError as e:
            if not isinstance(e, container.Unreadable) and not _well(opts.url):
                raise
            sense.fail(side, w.path, str(e), w.length)
            log.info("genres: %s can't be read: %s", w.path, e)
            return []
        finally:
            _done(w.path)
