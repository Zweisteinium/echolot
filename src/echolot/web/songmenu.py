"""A song's menu (static/songmenu.js, the menu in _player.html): what the ⋯ beside a song offers besides the
player's queue (static/player.js plays it next or adds it to the queue, by /player/queue's entry). Here: its
artists' pages, and the user's own playlists (library/unreleased) with New playlist, which add it. The Library's
New playlist makes one too. A user puts any song with a library file on their playlists (the library is
everyone's), and the songs of their lists that have none yet."""

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from echolot.library import existing, facts, unreleased
from echolot.web import stats
from echolot.web.common import DB, back
from echolot.web.format import credit_names

router = APIRouter(include_in_schema=False)
NOT_YOURS = "That is not one of your playlists."


def _song(request: Request, con: sqlite3.Connection, key: str, make: bool = False) -> str:
    """The song a key of the pages or the player names (a file's own key: a song that has it), if the user may
    put it on a playlist of theirs: one with a library file, a song of their playlists, any song for an admin.
    `make`: a file of your music folder that is no song yet becomes one (existing.as_song).
    Never someone else's unreleased song: its owner's playlists decide what happens to it (library/unreleased)."""
    song = stats.file_song(con, key)
    if make and song.startswith(stats.FILE):
        song = existing.as_song(con, song.removeprefix(stats.FILE)) or song
    row = con.execute("SELECT file FROM songs WHERE key = ?", (song,)).fetchone()
    user = request.state.user
    if song.startswith(f"{unreleased.LOCAL}:") and not unreleased.in_lists(con, user.id, song):
        raise HTTPException(403, "That unreleased song belongs to someone else.")
    if row is not None and (user.admin or row["file"]):
        return song
    mine, args = facts.mine(con, user.id)
    if row is not None and con.execute(f"SELECT 1 FROM songs s WHERE s.key = ? AND {mine}", (song, *args)).fetchone():
        return song
    raise HTTPException(404, "That song is not in the library.")


def _title(con: sqlite3.Connection, user_id: int, key: str) -> str:
    row = con.execute("SELECT title FROM sources WHERE user_id = ? AND key = ?", (user_id, key)).fetchone()
    return row["title"] if row else ""


@router.get("/songs/menu")
def menu(request: Request, con: DB, song: str) -> JSONResponse:
    """What the menu shows of a song: its artists (format.credit), each with their page (stats.artist_page), and
    the user's own playlists, whether each has it (null: a file no song has, which goes on none)."""
    uid = request.state.user.id
    try:
        key = _song(request, con, song)
    except HTTPException:
        if (found := stats.playable(con, song)) is None or not song.startswith(stats.FILE):
            raise
        mine = existing.theirs(song.removeprefix(stats.FILE))  # (it becomes a song once it goes on a playlist)
        playlists = [{"key": r["key"], "title": r["title"], "has": False} for r in unreleased.lists(con, uid)]
        out = {"artists": _artists(con, found), "playlists": playlists if mine else None}
        return JSONResponse(out | _on_album(request, con, song))
    row = con.execute("SELECT artist, artists FROM songs WHERE key = ?", (key,)).fetchone()
    has = set(unreleased.in_lists(con, uid, key))
    playlists = [{"key": r["key"], "title": r["title"], "has": r["key"] in has} for r in unreleased.lists(con, uid)]
    return JSONResponse({"artists": _artists(con, row), "playlists": playlists} | _on_album(request, con, song))


def _on_album(request: Request, con: sqlite3.Connection, song: str) -> dict[str, str]:
    """The page of the album its file is on, as album ('': on none)."""
    row = stats.playable(con, song)
    key = stats.album_id(con, stats.scope(request.state.user), row["file"]) if row else ""
    return {"album": f"/albums/{key}" if key else ""}


def _artists(con: sqlite3.Connection, song: Any) -> list[dict[str, Any]]:
    names = credit_names(song["artist"], song["artists"])
    return [{"name": name, "href": stats.artist_page(con, name)} for name in names]


@router.post("/playlists/new", response_model=None)
def new_playlist(
    request: Request, con: DB, name: Annotated[str, Form()], song: Annotated[str, Form()] = ""
) -> JSONResponse | RedirectResponse:
    """A new playlist of the user's own, with the song in it (the menu's, answered in JSON), or empty (the
    Library's, which goes to its page)."""
    uid, script = request.state.user.id, "application/json" in request.headers.get("accept", "")
    key = _song(request, con, song, make=True) if song else ""
    try:
        made = unreleased.create(con, uid, name)
        if key:
            unreleased.add_to(con, uid, made, key)
    except unreleased.Refused as e:
        if script:
            raise HTTPException(400, str(e)) from e
        return back("/library", error=str(e))
    request.app.state.worker.trigger("library")  # (its Navidrome playlist)
    title = _title(con, uid, made)
    if script:
        return JSONResponse({"key": made, "title": title, "said": f"Added to “{title}”." if key else "Playlist made."})
    return back(f"/lists/{made}", ok="Playlist made. Add songs with the ⋯ beside any song.")


@router.post("/playlists/add")
def add(
    request: Request, con: DB, key: Annotated[str, Form(alias="list")], song: Annotated[str, Form()]
) -> JSONResponse:
    """The song at the end of the user's own playlist `list`; one on it already stays where it is."""
    uid = request.state.user.id
    if not unreleased.owns(con, uid, key):
        raise HTTPException(403, NOT_YOURS)
    found, title = _song(request, con, song, make=True), _title(con, uid, key)
    if key in unreleased.in_lists(con, uid, found):
        return JSONResponse({"added": False, "said": f"It is in “{title}” already."})
    try:
        unreleased.add_to(con, uid, key, found)
    except unreleased.Refused as e:
        raise HTTPException(409, str(e)) from e
    request.app.state.worker.trigger("library")  # (its Navidrome playlist)
    return JSONResponse({"added": True, "said": f"Added to “{title}”."})
