"""The File tags job: saves the own tags of the library's files once (library/originals; a file filed since has
them saved as it comes), then gives the files the File tags setting (options.Files.tags): cleans them, resets
them or, back on Keep, puts back what was taken. Also the files whose album facts changed (a file of their album
came or went: originals.agrees). Upkeep starts it while files wait (due). Files Echolot doesn't tag (unreleased
songs', files no song has) are not cleaned, nor are those whose tags name another song (tagging.conflict): they
get back what cleaning took before."""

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
DISK = (errno.ENOSPC, errno.EROFS, errno.EDQUOT)  # a full or read-only disk: no file's fault


def _waiting(con: sqlite3.Connection, limit: int = 0) -> list[str]:
    """The files not as the setting has them: another mode, or album facts that changed (cleaning only)."""
    setting = options.get(con, options.Files).tags
    mode = "" if setting == "keep" else setting
    sql = (
        f"SELECT path FROM tag_originals WHERE substr(path, 1, 1) != '{originals.RETIRED}' AND (mode != ? "
        f"OR (mode != '' AND facts IS NOT (album IN ({originals.AGREE})))) ORDER BY path"
    )
    return [r[0] for r in con.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), (mode,))]


def due(con: sqlite3.Connection) -> bool:
    """Files wait for their own tags to be saved, or for the setting."""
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
            except Exception as e:  # one file's trouble ends no run (it is noted as done: no retry loop)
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
    """Why no file can be written now (DISK; mutagen wraps the OSError); empty for one file's trouble."""
    cause = e.args[0] if isinstance(e, MutagenError) and e.args else e
    return cause.strerror or str(cause) if isinstance(cause, OSError) and cause.errno in DISK else ""


def _summary(counts: Counter[str], run: "Run") -> str:
    parts = [f"{v} {k}" for k, v in counts.items() if v and k != "unchanged"]
    return ", ".join(parts + ([f"{run.left} left"] if run.left else [])) or "no file changes"


def _done(con: sqlite3.Connection, rel: str, album: str = "") -> None:
    """A file the setting has nothing to do in (or failed in): noted as it, not tried again."""
    setting = options.get(con, options.Files).tags
    originals.note(con, rel, album, "" if setting == "keep" else setting, False)


def _one(run: "Run", con: sqlite3.Connection, rel: str) -> str:
    path = run.paths.tracks / rel
    if not path.is_file() or not tagging.supported(path):
        _done(con, rel)
        return "skipped"
    with filing.LOCK:
        tags = tagging.for_file(con, rel, path)  # (noted as cleaned once it is: differs, write)
        if tags is None:  # not Echolot's to tag (any more): only what cleaning took comes back
            row, snap = originals.state(con, rel), originals.load(con, rel)
            back = bool(row and row["mode"] and snap and tagging.restore(path, snap))
            _done(con, rel)
            return "put back" if back else "unchanged"
        now = tagging.read(path)
        if not now["download"] and tagging.names_another(now["title"], tags):  # (names another song: as normalize)
            back = bool(tags.original and tagging.restore(path, tags.original))  # (cleaned before it did)
            _done(con, rel, originals.state(con, rel)["album"])
            return "put back" if back else "left alone"
        if not tagging.differs(path, tags):
            return "unchanged"
        tagging.write(path, tags)
    return "put back" if tags.mode == "keep" else "cleaned" if tags.mode == "clean" else "reset"
