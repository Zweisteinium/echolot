"""Even volume: measures how loud each file is (library/loudness). Upkeep starts it while files wait."""

import contextlib
from typing import TYPE_CHECKING

from echolot.library import loudness

if TYPE_CHECKING:
    from echolot.jobs.worker import Run


def run(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        todo, done = run.todo(loudness.waiting(con), lambda r: r["path"]), 0
        for row in run.each(todo, lambda r: r["path"]):
            path = run.paths.tracks / row["path"]
            if path.is_file():  # (one gone meanwhile: the next upkeep forgets it)
                lufs = loudness.measure(path)
                with con:
                    loudness.store(con, row, lufs)
                done += 1
            run.handled.add(row["path"])
        with con:
            con.execute("DELETE FROM loudness WHERE path NOT IN (SELECT path FROM files)")
    return f"{done} file{'s' if done != 1 else ''} measured{run.gave_way()}" if done else "nothing to do"
