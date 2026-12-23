"""The Artist pictures job: the artists of the library nobody follows, identified on Deezer (library/named) before
anyone opens their page, a few a run, those with the most songs first."""

import contextlib
import time
from collections import Counter
from typing import TYPE_CHECKING

from echolot.library import artists, named
from echolot.services import deezer

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

PER_RUN = 10  # artists a run asks about: each a search and a request per namesake (5 more where that leaves it open)
BREATH = 1.0  # s between two artists, beside Deezer's own pace (deezer.GAP)


def run(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        todo, counts, failed = named.due(con)[:PER_RUN], Counter(), ""
        for n, a in enumerate(run.each(todo, lambda a: a["name"]), 1):
            try:
                candidates = artists.namesakes(a["name"], deezer.search_artists(a["name"]))
                found = named.look_up(con, a["name"], candidates, a["titles"], a["isrcs"])
            except deezer.DeezerError as e:
                run.note(f"{e} The rest waits for the next run.")
                failed = str(e)
                break
            counts["found" if found else "no proof"] += 1
            if found:
                run.note(f"{a['name']}: Deezer's artist {found['id']}")
            if n < len(todo):
                time.sleep(BREATH)
    done = ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))
    if failed:
        return f"{done}. {failed}" if done else failed
    return (done or "nothing to do") + run.gave_way()
