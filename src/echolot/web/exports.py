"""A list as a zip download (library/exports): the dialog, its progress, and time-limited links without login."""

import sqlite3
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from echolot import db
from echolot.library import exports
from echolot.settings import options
from echolot.web import stats
from echolot.web.common import DB, back, page
from echolot.web.format import list_url

router = APIRouter(include_in_schema=False)
LINK_DAYS = (1, 365)  # range of days
NOINDEX = {"X-Robots-Tag": "noindex, nofollow"}


def _list(request: Request, con: sqlite3.Connection, key: str) -> sqlite3.Row | dict[str, Any]:
    if key.startswith(stats.BY):
        lst = stats.named_list(con, stats.scope(request.state.user), key)
    else:
        lst = stats.get_list(con, key, stats.reach(request.state.user))
    if lst is None:
        raise HTTPException(404, "No such playlist, or not yours.")
    return lst


def _plan(request: Request, con: sqlite3.Connection, key: str, preset: str) -> list[exports.Entry]:
    if not key.startswith(stats.BY):
        return exports.plan(con, key, preset)
    songs = stats.artist_songs(con, stats.scope(request.state.user), key.removeprefix(stats.BY))
    return exports.plan(con, key, preset, [s["key"] for s in songs])


def _export(request: Request, con: sqlite3.Connection, export_id: int) -> sqlite3.Row:
    """An admin: anyone's."""
    row = con.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    user = request.state.user
    if row is None or (row["user_id"] != user.id and not user.admin):
        raise HTTPException(404, "No such download. It may have expired.")
    return row


def _preset(name: str, quality: str) -> str:
    """A quality the format lacks: its default."""
    fmt = exports.FORMATS.get(name)
    if fmt is None:
        raise HTTPException(400, "No such format.")
    if not fmt.qualities:
        return name
    return f"{name}:{quality if quality in dict(fmt.qualities) else fmt.default}"


def _music(request: Request) -> Path:
    """the zips are in its exports folder"""
    library = request.app.state.settings.library_dir
    if library is None:
        raise HTTPException(503, "No library is set up (ECHOLOT_LIBRARY_DIR).")
    return library.parent


def _link(request: Request, token: str) -> str:
    return f"{str(request.base_url).rstrip('/')}/share/{token}"


def _row(request: Request, con: sqlite3.Connection, r: sqlite3.Row) -> dict[str, Any]:
    out = dict(r) | {"label": exports.label(r["preset"]), "size_text": exports.gb(r["size"]) if r["size"] else ""}
    out["pct"] = round(100 * r["done"] / r["songs"]) if r["songs"] else 0
    out["link"] = ""
    if r["link_hash"] and r["link_until"] and r["link_until"] > db.now():
        token = exports.link_token(con, request.app.state.vault, r["id"])
        out["link"] = _link(request, token) if token else ""
    return out


def context(request: Request, con: sqlite3.Connection, lst: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    rows = con.execute(
        "SELECT * FROM exports WHERE list_key = ? AND user_id = ? ORDER BY id DESC", (lst["key"], request.state.user.id)
    ).fetchall()
    links = options.get(con, options.Exports).links
    return {"exports": [_row(request, con, r) for r in rows], "formats": exports.FORMATS, "links_on": links}


def _panel(request: Request, con: sqlite3.Connection, lst: sqlite3.Row | dict[str, Any]) -> HTMLResponse:
    return page(request, "_exports.html", lst=lst, **context(request, con, lst))


def _answer(request: Request, con: sqlite3.Connection, key: str, ok: str) -> Response:
    lst = _list(request, con, key)
    if request.headers.get("hx-request"):
        return _panel(request, con, lst)
    return back(f"{list_url(key)}#exports", ok=ok)


@router.get("/exports/estimate", response_class=HTMLResponse)
def estimate(request: Request, con: DB, key: str, format: str = "opus", quality: str = "") -> HTMLResponse:
    lst = _list(request, con, key)
    preset = _preset(format, quality)
    entries = _plan(request, con, lst["key"], preset)
    share = options.get(con, options.Exports).cpu
    size, seconds = exports.estimate(entries, preset, share)
    copied = sum(1 for e in entries if e.how == "copy")
    fmt = exports.FORMATS[exports.parse(preset)[0]]
    facts = {"songs": len(entries), "size": exports.gb(size) if entries else "", "minutes": round(seconds / 60)}
    facts |= {"copied": copied, "encoded": len(entries) - copied, "hint": fmt.hint, "big": size > exports.PART}
    return page(request, "_export_estimate.html", **facts)


@router.post("/exports")
def create(
    request: Request,
    con: DB,
    key: Annotated[str, Form()],
    format: Annotated[str, Form()] = "opus",
    quality: Annotated[str, Form()] = "",
    split: Annotated[bool, Form()] = False,
) -> Response:
    lst = _list(request, con, key)
    preset = _preset(format, quality)
    # an artist's songs are chosen now, a playlist's when it is made
    plan = exports.dump(_plan(request, con, key, preset)) if key.startswith(stats.BY) else None
    with con:
        con.execute(
            "INSERT INTO exports (user_id, list_key, title, preset, split, state, created, plan) "
            "VALUES (?, ?, ?, ?, ?, 'waiting', ?, ?)",
            (request.state.user.id, lst["key"], lst["title"], preset, int(split), db.now(), plan),
        )
    request.app.state.worker.trigger("export")
    return _answer(request, con, lst["key"], "The download is being made. It shows here when it's ready.")


@router.get("/exports/panel", response_class=HTMLResponse)
def panel(request: Request, con: DB, key: str) -> HTMLResponse:
    return _panel(request, con, _list(request, con, key))


@router.get("/exports/{export_id}/download")
def download(request: Request, con: DB, export_id: int, part: int = 1) -> FileResponse:
    row = _export(request, con, export_id)
    path = exports.zip_path(_music(request), row, part)
    if path is None:
        raise HTTPException(404, "That download is not ready, or it expired.")
    return FileResponse(path, media_type="application/zip", filename=exports.file_name(row, part))


@router.post("/exports/{export_id}/link")
def link(request: Request, con: DB, export_id: int, days: Annotated[int, Form()] = 7) -> Response:
    row = _export(request, con, export_id)
    if not options.get(con, options.Exports).links:
        raise HTTPException(403, "Links are off in Server settings.")
    if row["state"] != "ready":
        raise HTTPException(409, "The download is not ready yet.")
    if not LINK_DAYS[0] <= days <= LINK_DAYS[1]:
        raise HTTPException(400, f"A link works {LINK_DAYS[0]} to {LINK_DAYS[1]} days.")
    exports.make_link(con, request.app.state.vault, export_id, days)
    return _answer(request, con, row["list_key"], "Link made. Anyone who has it can download the zip.")


@router.post("/exports/{export_id}/unlink")
def unlink(request: Request, con: DB, export_id: int) -> Response:
    row = _export(request, con, export_id)
    exports.drop_link(con, request.app.state.vault, export_id)
    return _answer(request, con, row["list_key"], "The link no longer works.")


@router.post("/exports/{export_id}/delete")
def delete(request: Request, con: DB, export_id: int) -> Response:
    row = _export(request, con, export_id)
    exports.delete(con, request.app.state.vault, _music(request), export_id)
    return _answer(request, con, row["list_key"], "Download deleted.")


def _shared(con: sqlite3.Connection, token: str) -> sqlite3.Row:
    row = exports.by_link(con, token)
    if row is None:
        raise HTTPException(404, "This link has expired or was taken back.")
    return row


@router.get("/share/{token}", response_class=HTMLResponse)
def shared(request: Request, con: DB, token: str) -> HTMLResponse:
    row = _shared(con, token)
    facts = {"row": row, "label": exports.label(row["preset"]), "size": exports.gb(row["size"]), "token": token}
    response = page(request, "share.html", user=None, **facts)
    response.headers.update(NOINDEX)
    return response


@router.get("/share/{token}/{part}")
def shared_zip(request: Request, con: DB, token: str, part: int) -> FileResponse:
    row = _shared(con, token)
    path = exports.zip_path(_music(request), row, part)
    if path is None:
        raise HTTPException(404, "This link has expired or was taken back.")
    name = exports.file_name(row, part)
    return FileResponse(path, media_type="application/zip", filename=name, headers=NOINDEX)
