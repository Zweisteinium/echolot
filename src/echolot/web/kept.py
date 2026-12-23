"""What the services said of an artist, a release or a song, kept FRESH s for the pages that show it (web/artists,
web/discography, web/discover)."""

import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from echolot.library import artists
from echolot.services import deezer

FRESH = 3600  # s
MISSED = 300  # s a "not there" is kept: it may only have been asked too early
MOST = 2000  # answers kept, the oldest go first
_kept: dict[tuple[str, str], tuple[float, Any]] = {}  # (what, of which) -> (when, answer)
_lock = threading.Lock()


def get(what: str, which: str, fetch: Callable[[], Any]) -> Any:
    with _lock:
        hit = _kept.get((what, which))
    if hit and time.time() - hit[0] < (MISSED if _missed(hit[1]) else FRESH):
        return hit[1]
    value = fetch()
    with _lock:
        _kept.pop((what, which), None)
        _kept[(what, which)] = (time.time(), value)
        while len(_kept) > MOST:
            del _kept[next(iter(_kept))]
    return value


def _missed(answer: Any) -> bool:
    return answer is None or (isinstance(answer, dict) and answer.get("state") == "none")


def forget(what: str, which: str) -> None:
    with _lock:
        _kept.pop((what, which), None)


def clear() -> None:
    with _lock:
        _kept.clear()


def artist(con: sqlite3.Connection, aid: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """An artist's facts and releases on Deezer (deezer.artist, albums). A followed one's page opens without Deezer
    too: named as their list is, without releases of Deezer's. DeezerError for another."""
    try:
        return get("deezer", aid, lambda: (deezer.artist(aid), deezer.albums(aid)))
    except deezer.DeezerError:
        row = con.execute("SELECT title, cover_url FROM lists WHERE key = ?", (artists.key_of(aid),)).fetchone()
        if row is None or not row["title"]:
            raise
        facts = {"id": aid, "name": row["title"], "picture": row["cover_url"], "fans": 0, "releases": 0}
        return facts | {"url": deezer.artist_url(aid)}, []
