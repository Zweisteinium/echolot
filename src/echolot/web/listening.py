"""Hearts and plays in Navidrome, as the user (library/listening): the player's, and the Library's Liked and Recently
played."""

import logging
import math
import sqlite3
import time
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from echolot import db
from echolot.library import listening, stars
from echolot.services import navidrome
from echolot.settings import options
from echolot.web import stats
from echolot.web.common import DB
from echolot.web.format import source

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
TABS = {"liked": "Liked", "played": "Recently played"}
WAIT = 3  # s a Library tab or its queue waits for Navidrome's first answer
GLANCE = 1.5  # s Home waits
AWAY = "Navidrome does not answer. Try it again in a moment."
UNREAD = "Navidrome has not read this song's file yet. Try it again in a minute."
LONGEST = 86400  # s ago a play began at most


def tab_of(key: str) -> tuple[str, str] | None:
    """library:liked[:words] or library:played[:words]"""
    tab, _, query = key.removeprefix(stats.LIBRARY).partition(":")
    return (tab, query) if key.startswith(stats.LIBRARY) and tab in TABS else None


def _me(request: Request, con: sqlite3.Connection) -> navidrome.Listener | None:
    url = navidrome.address(con)
    if not url or request.app.state.settings.library_dir is None:
        return None
    return navidrome.Listener(url, request.state.user.name, listening.TIMEOUT)


def _folders(request: Request, con: sqlite3.Connection) -> tuple[str, str]:
    return request.app.state.settings.library_dir.name, options.get(con, options.Existing).folder


def rows(request: Request, con: sqlite3.Connection, tab: str, query: str = "", wait: float = WAIT) -> list | None:
    """Newest first. None while Navidrome does not answer."""
    if (me := _me(request, con)) is None:
        return None
    found = (listening.liked if tab == "liked" else listening.played).get(me, *_folders(request, con), wait)
    if found is None:
        return None
    return stats.library_files(con, stats.scope(request.state.user), [file for file, _, _ in found], query)


def queue(request: Request, con: sqlite3.Connection, tab: str, query: str) -> list[dict[str, Any]]:
    if (songs := rows(request, con, tab, query)) is None:
        raise HTTPException(503, AWAY)
    return songs


def liked_files(request: Request, con: sqlite3.Connection) -> set[str] | None:
    """None until Navidrome has answered (asked meanwhile)."""
    if (me := _me(request, con)) is None:
        return None
    found = listening.liked.get(me, *_folders(request, con), 0)
    return None if found is None else {file for file, _, _ in found}


def counts(request: Request, con: sqlite3.Connection) -> dict[str, int]:
    """File -> how often the user played it, in any app. Empty without a quick answer."""
    if (me := _me(request, con)) is None:
        return {}
    found = listening.counted.get(me, *_folders(request, con), GLANCE)
    return {file: int(times) for file, times, _ in found or ()}


def hearts_of(request: Request, con: sqlite3.Connection, file: str) -> set[str] | None:
    """{file} if hearted, for one song while hearts are not kept yet. None: no quick answer."""
    if (me := _me(request, con)) is None:
        return None
    try:
        found = listening.song(navidrome.Listener(me.url, me.user, GLANCE), file, _folders(request, con)[0])
    except navidrome.NavidromeError:
        return None
    return {file} if found and found.get("starred") else set()


def _song(request: Request, con: sqlite3.Connection, song: str) -> Any:
    if (row := stats.playable(con, song, stats.reach(request.state.user))) is None:
        raise HTTPException(404, "No file of this song is in the library.")
    return row


@router.get("/player/like")
def is_liked(request: Request, con: DB, song: str) -> JSONResponse:
    row = _song(request, con, song)
    if (me := _me(request, con)) is None:
        raise HTTPException(503, AWAY)
    try:
        found = listening.song(me, row["file"], _folders(request, con)[0])
    except navidrome.NavidromeError as e:
        log.info("a heart of %s: %s", me.user, e)
        raise HTTPException(503, AWAY) from e
    if found is None:
        raise HTTPException(409, UNREAD)
    return JSONResponse({"liked": bool(found.get("starred"))}, headers={"Cache-Control": "no-store"})


@router.post("/player/like")
def like(request: Request, con: DB, song: Annotated[str, Form()], on: Annotated[str, Form()]) -> JSONResponse:
    """ "still": services that still list it as liked (a like there is only read)."""
    row, want = _song(request, con, song), on in ("1", "true", "on")
    if (me := _me(request, con)) is None:
        raise HTTPException(503, AWAY)
    version, tracks = f"{row['size']}:{row['mtime']}", _folders(request, con)[0]
    try:
        listening.heart(con, request.state.user.id, me, row["file"], version, tracks, want)
    except listening.Unread as e:
        raise HTTPException(409, UNREAD) from e
    except navidrome.NavidromeError as e:
        log.info("a heart of %s: %s", me.user, e)
        raise HTTPException(503, AWAY) from e
    still = [] if want else stars.still_liked(con, request.state.user.id, row["file"])
    where = {"still": " and ".join(source(s) for s in still)} if still else {}
    return JSONResponse({"liked": want, **where})


@router.post("/player/played", status_code=204)
def played(
    request: Request,
    song: Annotated[str, Form()],
    state: Annotated[str, Form()] = "now",
    key: Annotated[str, Form(alias="list")] = "",
    since: Annotated[float, Form()] = 0,
) -> Response:
    """`now` playing, or `done`: counted as played, begun `since` s ago. Navidrome counts it and passes it on to
    Last.fm or ListenBrainz."""
    user = request.state.user
    con = db.connect(request.app.state.settings.db_path)  # own connection: a play drops no cached figures
    try:
        row = stats.playable(con, song, stats.reach(user))
        if row is None or state not in ("now", "done"):
            return Response(status_code=204)
        if state == "now" and key and stats.get_list(con, key, stats.reach(user)):
            listening.list_played(con, user.id, key)
        if me := _me(request, con):
            since = min(max(since, 0), LONGEST) if math.isfinite(since) else 0  # nan passes the form's float
            at = time.time() - since if state == "done" else None
            version, tracks = f"{row['size']}:{row['mtime']}", _folders(request, con)[0]
            listening.tell(listening.Play(me, row["file"], version, tracks, at))
    finally:
        con.close()
    return Response(status_code=204)
