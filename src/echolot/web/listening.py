"""Hearts and plays from the player (static/player.js), in Navidrome as the user (library/listening): a song's heart
looked up, given or taken back, and a play told. The Library's Liked and Recently played and Home's shelf: the
user's hearts and plays in Navidrome (from any app that plays from it), as the library's songs."""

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
TABS = {"liked": "Liked", "played": "Recently played"}  # the Library's tabs of the user's hearts and plays
WAIT = 3  # s a Library tab or its queue waits for Navidrome's first answer
GLANCE = 1.5  # s Home waits for it
AWAY = "Navidrome does not answer. Try it again in a moment."
UNREAD = "Navidrome has not read this song's file yet. Try it again in a minute."
LONGEST = 86400  # s: a play began at most this long ago


def tab_of(key: str) -> tuple[str, str] | None:
    """(tab, filter words) of a queue key of these tabs (library:liked[:words], library:played[:words])."""
    tab, _, query = key.removeprefix(stats.LIBRARY).partition(":")
    return (tab, query) if key.startswith(stats.LIBRARY) and tab in TABS else None


def _me(request: Request, con: sqlite3.Connection) -> navidrome.Listener | None:
    """Navidrome as the user, None without Navidrome or a library."""
    url = navidrome.address(con)
    if not url or request.app.state.settings.library_dir is None:
        return None
    return navidrome.Listener(url, request.state.user.name, listening.TIMEOUT)


def _folders(request: Request, con: sqlite3.Connection) -> tuple[str, str]:
    """The library folder's name and your music folder's (stars.file_of)."""
    return request.app.state.settings.library_dir.name, options.get(con, options.Existing).folder


def rows(request: Request, con: sqlite3.Connection, tab: str, query: str = "", wait: float = WAIT) -> list | None:
    """A tab's songs (TABS) as the Library's songs show them, the newest first, those whose words hold `query`;
    None while Navidrome does not answer."""
    if (me := _me(request, con)) is None:
        return None
    found = (listening.liked if tab == "liked" else listening.played).get(me, *_folders(request, con), wait)
    if found is None:
        return None
    return stats.library_files(con, stats.scope(request.state.user), [file for file, _, _ in found], query)


def queue(request: Request, con: sqlite3.Connection, tab: str, query: str) -> list[dict[str, Any]]:
    """A tab's songs to play (rows): 503 while Navidrome does not answer."""
    if (songs := rows(request, con, tab, query)) is None:
        raise HTTPException(503, AWAY)
    return songs


def liked_files(request: Request, con: sqlite3.Connection) -> set[str] | None:
    """The library files the user gave a heart, as kept: None until Navidrome has answered (asked meanwhile)."""
    if (me := _me(request, con)) is None:
        return None
    found = listening.liked.get(me, *_folders(request, con), 0)
    return None if found is None else {file for file, _, _ in found}


def hearts_of(request: Request, con: sqlite3.Connection, file: str) -> set[str] | None:
    """A file's heart, asked for it alone (one song's menu while the hearts are not kept yet): {file} if it has the
    user's, None while Navidrome does not answer at once."""
    if (me := _me(request, con)) is None:
        return None
    try:
        found = listening.song(navidrome.Listener(me.url, me.user, GLANCE), file, _folders(request, con)[0])
    except navidrome.NavidromeError:
        return None
    return {file} if found and found.get("starred") else set()


def _song(request: Request, con: sqlite3.Connection, song: str) -> Any:
    """The player's song (a song of the user's lists, any for an admin, or a file by its own key) with its file."""
    if (row := stats.playable(con, song, stats.reach(request.state.user))) is None:
        raise HTTPException(404, "No file of this song is in the library.")
    return row


@router.get("/player/like")
def is_liked(request: Request, con: DB, song: str) -> JSONResponse:
    """Whether the song's file has the user's heart in Navidrome: {"liked": true|false}."""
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
    """Give the song's file the user's heart in Navidrome (on 1), or take it back (0): {"liked": true|false,
    "still": the services that still list it as liked}. A like there is theirs to change: Echolot only reads it."""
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
    """A library song plays now (state now, from the queue `list`), or was heard long enough to count as played
    (done: it began `since` s ago). Navidrome hears of it as the user (library/listening): it counts the play and
    passes it on to Last.fm or ListenBrainz. A playlist played from moves up on Home."""
    user = request.state.user
    con = db.connect(request.app.state.settings.db_path)  # (not the page's: a play drops no figures, web/cache)
    try:
        row = stats.playable(con, song, stats.reach(user))
        if row is None or state not in ("now", "done"):
            return Response(status_code=204)
        if state == "now" and key and stats.get_list(con, key, stats.reach(user)):
            listening.list_played(con, user.id, key)
        if me := _me(request, con):
            since = min(max(since, 0), LONGEST) if math.isfinite(since) else 0  # (nan passes the form's float)
            at = time.time() - since if state == "done" else None
            version, tracks = f"{row['size']}:{row['mtime']}", _folders(request, con)[0]
            listening.tell(listening.Play(me, row["file"], version, tracks, at))
    finally:
        con.close()
    return Response(status_code=204)
