"""Combined playlists (library/combined): the form that makes or changes one, in the New playlist dialog of the
Library, on a playlist's page (Combine) and on its own page (Edit), and its Navidrome playlist and Delete."""

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from echolot.library import artists, combined
from echolot.web.common import DB, back, page
from echolot.web.pictures import thumb

router = APIRouter(include_in_schema=False)
FIND_FROM = 9  # playlists to pick from: more than the dialog shows at once have a field to find one


def _form(request: Request, con: sqlite3.Connection, key: str, first: str) -> HTMLResponse:
    uid = request.state.user.id
    row = combined.get(con, key, uid) if key else None
    if key and row is None:
        raise HTTPException(404, combined.NOT_YOURS)
    lists = [r | {"picked": r["picked"] or r["key"] == first} for r in combined.choices(con, uid, key)]
    for r in lists:
        r["cover"] = thumb(r["cover_url"], "row")
    lists.sort(key=lambda r: (not r["picked"], r["service"] == artists.SERVICE))  # (the many artists last)
    find = len(lists) >= FIND_FROM
    return page(request, "_combine.html", lst=row, lists=lists, arrange=combined.ARRANGE, find=find)


@router.get("/playlists/combine", response_class=HTMLResponse)
def form(request: Request, con: DB, key: str = "", first: str = "") -> HTMLResponse:
    """The form for a new one (`first`: a playlist picked already), or for the user's `key` as it is."""
    return _form(request, con, key, first)


@router.post("/playlists/combine", response_model=None)
def save(
    request: Request,
    con: DB,
    name: Annotated[str, Form()] = "",
    lists: Annotated[list[str], Form(alias="list")] = [],  # noqa: B006 (FastAPI copies it)
    arrange: Annotated[str, Form()] = "oldest",
    mode: Annotated[str, Form()] = "sync",
    key: Annotated[str, Form()] = "",
) -> JSONResponse | RedirectResponse:
    """Makes one, or changes `key`. The dialog asks for JSON: where to go, or why not (it stays open and says it)."""
    script = "application/json" in request.headers.get("accept", "")
    try:
        made = combined.save(con, request.state.user.id, name, lists, arrange, mode == "copy", key)
    except combined.Refused as e:
        if script:
            raise HTTPException(400, str(e)) from e
        return back(f"/lists/{key}" if key else "/library", error=str(e))
    request.app.state.worker.trigger("library")  # (its Navidrome playlist)
    href = f"/lists/{made}"
    return JSONResponse({"href": href}) if script else back(href, ok="Saved." if key else "Playlist made.")


@router.post("/playlists/combined/{key}/playlist")
def playlist(request: Request, con: DB, key: str, show: Annotated[str, Form()] = "") -> RedirectResponse:
    """It as a playlist in the music server (show: on) or not."""
    try:
        combined.show_playlist(con, request.state.user.id, key, show == "on")
    except combined.Refused as e:
        return back("/library", error=str(e))
    request.app.state.worker.trigger("library")
    done = "It is a Navidrome playlist now." if show == "on" else "Its Navidrome playlist goes."
    return back(f"/lists/{key}", ok=done)


@router.post("/playlists/combined/{key}/delete")
def delete(request: Request, con: DB, key: str) -> RedirectResponse:
    try:
        title = combined.delete(con, request.state.user.id, key)
    except combined.Refused as e:
        return back("/library", error=str(e))
    request.app.state.worker.trigger("library")  # (its Navidrome playlist goes)
    return back("/library", ok=f"{title} deleted. Its playlists and songs stay.")
