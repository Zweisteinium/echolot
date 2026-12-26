"""A song's ⋯ menu: artist pages and the user's own playlists. Any library song goes on one."""

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from echolot.library import catalog, existing, facts, unreleased
from echolot.web import stats
from echolot.web.common import DB, back
from echolot.web.format import credit_names

router = APIRouter(include_in_schema=False)
NOT_YOURS = "That is not one of your playlists."


def _song(request: Request, con: sqlite3.Connection, key: str, make: bool = False) -> str:
    """The song of a key, if the user may put it on a playlist. `make`: a file without one becomes a song.
    Never someone else's unreleased song."""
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
    """Also which playlists have it (null: no song yet)."""
    uid = request.state.user.id
    try:
        key = _song(request, con, song)
    except HTTPException:
        if (found := stats.playable(con, song)) is None or not song.startswith(stats.FILE):
            raise
        mine = not catalog.unreleased(song.removeprefix(stats.FILE))  # becomes a song once on a playlist
        playlists = [{"key": r["key"], "title": r["title"], "has": False} for r in unreleased.lists(con, uid)]
        out = {"artists": _artists(con, found), "playlists": playlists if mine else None}
        return JSONResponse(out | _on_album(request, con, song))
    row = con.execute("SELECT artist, artists FROM songs WHERE key = ?", (key,)).fetchone()
    has = set(unreleased.in_lists(con, uid, key))
    playlists = [{"key": r["key"], "title": r["title"], "has": r["key"] in has} for r in unreleased.lists(con, uid)]
    return JSONResponse({"artists": _artists(con, row), "playlists": playlists} | _on_album(request, con, song))


def _on_album(request: Request, con: sqlite3.Connection, song: str) -> dict[str, str]:
    """'' for none."""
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
    """With the song (JSON), or empty from the Library."""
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
    request.app.state.worker.trigger("library")
    title = _title(con, uid, made)
    if script:
        return JSONResponse({"key": made, "title": title, "said": f"Added to “{title}”." if key else "Playlist made."})
    return back(f"/lists/{made}", ok="Playlist made. Add songs with the ⋯ beside any song.")


@router.post("/playlists/add")
def add(
    request: Request, con: DB, key: Annotated[str, Form(alias="list")], song: Annotated[str, Form()]
) -> JSONResponse:
    """One on it already stays where it is."""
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
    request.app.state.worker.trigger("library")
    return JSONResponse({"added": True, "said": f"Added to “{title}”."})
