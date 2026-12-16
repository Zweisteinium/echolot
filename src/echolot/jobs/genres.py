"""The Genres and BPM job (Server settings, Genres and BPM: off unless switched on): asks the analysis container
(services/sense) about every library file it has not heard yet, a few at a time, stores the answers
(library/sense) and judges each song's genre and tempo from them. Upkeep starts it while files wait (due), so a
new song is heard soon after it arrives. In the full mode a Spotify song's artists' genres are looked up first."""

import concurrent.futures
import json
import logging
import sqlite3
import time
from collections import Counter
from typing import TYPE_CHECKING, Any

from echolot.library import genres, originals, sense
from echolot.services import sense as container
from echolot.services import spotify
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
BATCH = 40  # files heard before their songs are judged, so the pages fill while a long run goes on
RETRY = 1800  # s before upkeep starts the job again after the container did not answer
ALL_FAIL = 8  # files failing from a run's start, none heard: the container's folder or models, not the files
REF = "INSERT INTO genre_refs (key, spotify, at) VALUES (?, ?, ?) ON CONFLICT (key) DO UPDATE SET spotify = excluded.spotify"
_down = {"until": 0.0}


def due(con: sqlite3.Connection, run: "Run") -> bool:
    """Switched on, and files wait to be heard or songs to be judged. Not right after the container failed, and
    not while the full mode lacks its model (saving the settings says so once). Upkeep asks: it never raises."""
    try:
        opts = options.get(con, options.Genres)
        if not opts.on or time.time() < _down["until"]:
            return False
        mdl = sense.model(run.data) if opts.mode == "full" else None
        if opts.mode == "full" and mdl is None:
            return False
        side = sense.connect(run.data)
        try:
            if sense.waiting(con, side, opts, 1):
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

    def well() -> bool:
        try:
            return bool(container.health(opts.url).get("ready"))
        except container.SenseError:
            return False

    width = max(1, min(opts.parallel, int(state.get("workers") or 1)))
    with concurrent.futures.ThreadPoolExecutor(width) as pool:
        queue, flying, n = iter(enumerate(todo, 1)), {}, 0
        try:
            while True:
                while len(flying) < width and (nxt := next(queue, None)):
                    if run.ending(nxt[0], total):
                        queue = iter(())
                        break
                    flying[pool.submit(ask, nxt[1])] = nxt[1]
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
                        if not isinstance(e, container.Unreadable) and not well():
                            gone = gone or e  # (the answers that did come are still kept)
                            continue
                        sense.fail(side, w.path, str(e), w.length)  # (the container is well: it is the file)
                        counts["failed"], failed = counts["failed"] + 1, failed + 1
                        run.note(f"{w.path}: {e}")
                        if failed >= ALL_FAIL and not counts["heard"]:
                            gone = container.SenseError(f"The first {failed} files all failed. The last: {e}")
                    run.say(f"{run.of(n, total)}: {w.path}", n, total)
                if gone:
                    raise gone
                if len(fresh) >= BATCH:
                    judge()
        finally:
            for waiting in flying:
                waiting.cancel()
            judge()


def _spotify_genres(run: "Run", con: sqlite3.Connection) -> list[str]:
    """Asks Spotify for the genres of the artists of the Spotify songs not asked about yet (it has none per song).
    The songs asked about."""
    sql = (
        "SELECT s.key FROM songs s JOIN files f ON f.path = s.file LEFT JOIN genre_refs r ON r.key = s.key "
        "WHERE s.key LIKE 'spotify:%' AND r.spotify IS NULL ORDER BY s.key"
    )
    keys, found = [r[0] for r in con.execute(sql)], 0
    if not keys:
        return []
    try:
        sp = spotify.Spotify(con, run.vault)
        for i in range(0, len(keys), 50):
            if run.stop.is_set() or run.give_way.is_set():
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
            run.say(f"Asking Spotify for the artists' genres: {found} of {len(keys)}")
    except spotify.SpotifyError as e:
        log.info("genres: Spotify's artist genres: %s", e)
        run.note(f"Spotify's artist genres: {e}")
    return keys[:found]
