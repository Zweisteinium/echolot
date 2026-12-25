"""The lyrics job: library files get lyrics from LRCLIB, newest first. New files get them when filed.
A file LRCLIB failed on is asked again the next day, so it can't hold up the others."""

import contextlib
import sqlite3
from collections import Counter
from typing import TYPE_CHECKING

from echolot.library.lyrics import ANSWERS, WRITTEN, due, in_review, look_at
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

PER_RUN = 500
FAILURES = 3


def waits(con: sqlite3.Connection, run: "Run") -> bool:
    """Switched on and files waiting."""
    return options.get(con, options.Files).lyrics and bool(_todo(con, run))


def _todo(con: sqlite3.Connection, run: "Run") -> list[sqlite3.Row]:
    """Not those in Review: they may be another song."""
    rows = due(con)
    confirm = in_review(con, run.paths) if rows else set()
    return [r for r in rows if r["path"] not in confirm]


def run(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        if not options.get(con, options.Files).lyrics:
            return "off (Server settings, Files)"
        with con:
            con.execute("DELETE FROM lyrics WHERE path NOT IN (SELECT path FROM files)")
        todo = run.todo(_todo(con, run), lambda r: r["path"])[:PER_RUN]
        counts: Counter[str] = Counter()
        failed, stopped = 0, ""
        for row in run.each(todo, lambda r: r["path"]):
            try:
                outcome = look_at(run.paths.tracks, con, row)
            except OSError as e:  # a full or read-only disk
                stopped = f"The library can't be written ({e.strerror})"
                run.note(f"{stopped}: the rest waits for the next run")
                break
            counts[outcome] += 1
            if outcome == "failed":
                failed += 1
            elif outcome in ANSWERS:
                failed = 0
            if outcome in WRITTEN:
                run.note(f"{row['path']}: {outcome} lyrics")
            if failed >= FAILURES:
                run.note("LRCLIB is failing: the rest waits for the next run")
                break
            if outcome != "failed":
                run.handled.add(row["path"])
    message = _message(counts, run.left)
    return f"{message}. {stopped}" if stopped and counts else stopped or message


def _message(counts: Counter[str], left: int) -> str:
    named = {"synced": "synced", "plain": "plain", "instrumental": "instrumental", "none": "none on LRCLIB"}
    named |= {"own": "had their own", "kept": "kept", "failed": "LRCLIB failed", "unreadable": "unreadable"}
    parts = [f"{counts[k]} {label}" for k, label in named.items() if counts[k]]
    if left:
        parts.append(f"{left} left")
    return ", ".join(parts) or "nothing to do"
