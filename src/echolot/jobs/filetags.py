"""The File tags job: save the files' own tags once, then clean, reset or restore them per the setting.
Files Echolot doesn't tag, or whose tags name another song, only get back what cleaning took."""

import contextlib
import errno
import logging
import sqlite3
from collections import Counter
from typing import TYPE_CHECKING

from mutagen import MutagenError

from echolot.library import filing, originals, tagging
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
DISK = (errno.ENOSPC, errno.EROFS, errno.EDQUOT)  # no file's fault


def _waiting(con: sqlite3.Connection, limit: int = 0) -> list[str]:
    setting = options.get(con, options.Files).tags
    mode = "" if setting == "keep" else setting
    sql = (
        f"SELECT path FROM tag_originals WHERE substr(path, 1, 1) != '{originals.RETIRED}' AND (mode != ? "
        f"OR (mode != '' AND facts IS NOT (album IN ({originals.AGREE})))) ORDER BY path"
    )
    return [r[0] for r in con.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), (mode,))]


def due(con: sqlite3.Connection) -> bool:
    return bool(originals.missing(con, 1) or _waiting(con, 1))


def run(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        counts: Counter[str] = Counter()
        saving = run.todo(originals.missing(con), str)
        for n, rel in enumerate(saving, 1):
            if run.ending(n, len(saving)):
                return _summary(counts, run)
            run.say(f"Saving the tags of {run.of(n, len(saving))}: {rel}", n - 1, len(saving))
            path = run.paths.tracks / rel
            if path.is_file():
                with filing.LOCK:
                    counts["saved"] += originals.save(con, rel, path, again=True)
        todo = _waiting(con)
        for n, rel in enumerate(todo, 1):
            if run.ending(n, len(todo)):
                break
            run.say(f"{n} of {len(todo)}: {rel}", n - 1, len(todo))
            try:
                outcome = _one(run, con, rel)
            except Exception as e:  # noted as done: no retry loop
                if why := _disk(e):
                    done = f"{_summary(counts, run)}. " if counts else ""
                    return f"{done}The library can't be written ({why})"
                log.exception("tags of %s", rel)
                run.note(f"{rel}: {e}")
                outcome = "failed"
                _done(con, rel)
            counts[outcome] += 1
    return _summary(counts, run)


def _disk(e: Exception) -> str:
    """Why no file can be written now (mutagen wraps the OSError), else ''."""
    cause = e.args[0] if isinstance(e, MutagenError) and e.args else e
    return cause.strerror or str(cause) if isinstance(cause, OSError) and cause.errno in DISK else ""


def _summary(counts: Counter[str], run: "Run") -> str:
    parts = [f"{v} {k}" for k, v in counts.items() if v and k != "unchanged"]
    return ", ".join(parts + ([f"{run.left} left"] if run.left else [])) or "no file changes"


def _done(con: sqlite3.Connection, rel: str, album: str = "") -> None:
    """Note a file as done in this mode (or failed), not tried again."""
    setting = options.get(con, options.Files).tags
    originals.note(con, rel, album, "" if setting == "keep" else setting, False)


def _one(run: "Run", con: sqlite3.Connection, rel: str) -> str:
    path = run.paths.tracks / rel
    if not path.is_file() or not tagging.supported(path):
        _done(con, rel)
        return "skipped"
    with filing.LOCK:
        tags = tagging.for_file(con, rel, path)
        if tags is None:  # only what cleaning took comes back
            row, snap = originals.state(con, rel), originals.load(con, rel)
            back = bool(row and row["mode"] and snap and tagging.restore(path, snap))
            _done(con, rel)
            return "put back" if back else "unchanged"
        now = tagging.read(path)
        if not now["download"] and tagging.names_another(now["title"], tags):  # names another song
            back = bool(tags.original and tagging.restore(path, tags.original))  # cleaned before it did
            _done(con, rel, originals.state(con, rel)["album"])
            return "put back" if back else "left alone"
        if not tagging.differs(path, tags):
            return "unchanged"
        tagging.write(path, tags)
    return "put back" if tags.mode == "keep" else "cleaned" if tags.mode == "clean" else "reset"
