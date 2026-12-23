"""Your music folder (library/existing) as Echolot sees it: which files are songs of the playlists, which may be one
(the user says), and what only you have. Whoever may review decides, for everyone: the folder is everyone's.
A folder with music that Echolot found by itself is offered to admins, one click sets it (offer, use)."""

import json
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot import db
from echolot.library import existing, rules
from echolot.settings import options
from echolot.web import cache, stats
from echolot.web.common import DB, back, page, safe_next

router = APIRouter(include_in_schema=False)
SHOWN = {"unsure": "Unsure", "found": "On playlists", "only": "Only here"}  # the page's tabs (?show=)
ROWS = 200  # files at first and per scroll
SKIPPED = "existing_skipped"  # meta: 1 once an admin skipped the offer
From = Annotated[int, Query(alias="from", ge=0)]


def _files(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every file with the song it is or may be, its tab and the words the filter looks at."""
    sql = (
        "SELECT e.path, e.artists, e.title, e.album, e.song, e.near, f.duration, f.quality, f.kbps, s.artist AS "
        "song_artist, s.title AS song_title, s.length AS song_length, s.file AS plays FROM existing e JOIN files f "
        "USING (path) LEFT JOIN songs s ON s.key = coalesce(e.song, e.near) WHERE f.duration > 0 ORDER BY e.path"
    )
    out = []
    for r in con.execute(sql):
        artist = ", ".join(json.loads(r["artists"])) or stats.NO_ARTIST
        tab = "found" if r["song"] else "unsure" if r["near"] else "only"
        text = rules.words(f"{artist} {r['title']} {r['album'] or ''} {r['song_artist'] or ''} {r['song_title'] or ''}")
        place = r["path"].removeprefix(existing.PREFIX)
        out.append(
            dict(r) | {"artist": artist, "tab": tab, "words": text, "place": place, "key": stats.FILE + r["path"]}
        )
    return out


def offer(request: Request, con: sqlite3.Connection) -> dict[str, Any] | None:
    """The folder with music an admin can set with one click ({folder, files}): none once one is set or skipped."""
    if not request.state.user.admin or db.get_meta(con, SKIPPED) or options.get(con, options.Existing).folder:
        return None
    found = json.loads(db.get_meta(con, existing.OFFER) or "[]")
    return {"folder": found[0][0], "files": found[0][1]} if found else None


def unsure(request: Request, con: sqlite3.Connection) -> int:
    """How many files wait for the user's word (0 for one who may not give it)."""
    return cache.get(con, existing.counts)["unsure"] if request.state.user.can("review") else 0


def _shown(request: Request, con: sqlite3.Connection, show: str, q: str, start: int = 0) -> dict[str, Any]:
    files, words = cache.get(con, _files), rules.words(q).split()
    counts = {tab: sum(f["tab"] == tab for f in files) for tab in SHOWN}
    if show not in SHOWN:
        show = next((tab for tab in SHOWN if counts[tab]), "found")
    found = [f for f in files if f["tab"] == show and all(f" {w}" in f["words"] for w in words)]
    more = start + ROWS if start + ROWS < len(found) else None
    out = {"rows": found[start : start + ROWS], "more": more, "counts": counts, "show": show, "tabs": SHOWN, "q": q}
    return out | {"decides": request.state.user.can("review")}


@router.get("/folder", response_class=HTMLResponse)
def folder(request: Request, con: DB, show: str = "", q: str = "", start: From = 0) -> HTMLResponse:
    """The files by tab, ?q= of those with these words; ?from=: the next rows (htmx, as the page scrolls)."""
    shown = _shown(request, con, show, q, start)
    if start:
        return page(request, "_folder_rows.html", **shown)
    if request.headers.get("hx-target") == "folder":
        return page(request, "_folder.html", **shown)
    where = options.get(con, options.Existing)
    return page(request, "folder.html", nav="library", where=where, state=existing.state(con), **shown)


@router.get("/folder/match", response_class=HTMLResponse)
def match(request: Request, con: DB, path: str, q: str = "") -> HTMLResponse:
    """Songs of the playlists a file may be, by the words typed."""
    found = stats.find(con, q, None if request.state.user.admin else request.state.user.id, 6) if q.strip() else []
    return page(request, "_folder_match.html", path=path, found=found, q=q)


@router.post("/folder/pick", response_model=None)
def pick(
    request: Request,
    con: DB,
    path: Annotated[str, Form()],
    song: Annotated[str, Form()] = "",
    show: Annotated[str, Form()] = "",
    q: Annotated[str, Form()] = "",
) -> Response:
    """The file is that song, or none of the playlists' songs ('')."""
    if not request.state.user.can("review"):
        raise HTTPException(403, "Ask an admin for the right to review.")
    if not existing.pick(con, path, song):
        raise HTTPException(404, "That file or song is gone. Reload the page.")
    request.app.state.worker.trigger("library")  # (the playlists that play it, its heart)
    cache.clear()
    if not request.headers.get("hx-request"):
        return back("/folder", ok="Saved.")
    return page(request, "_folder.html", **_shown(request, con, show, q))


@router.post("/folder/use")
def use(
    request: Request,
    con: DB,
    folder: Annotated[str, Form()],
    answer: Annotated[str, Form()],
    next: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """An admin's answer to the offer: the folder set, its music played from there, or the offer gone for good."""
    if not request.state.user.admin:
        raise HTTPException(403, "Only an admin sets the music folder.")
    if answer != "yes":
        with con:
            db.set_meta(con, SKIPPED, "1")
        return back(
            safe_next(next or "/library"),
            ok="Skipped. You can still set it in Server settings, under Your music folder.",
        )
    try:
        with con:
            options.update(con, options.Existing, folder=folder)
    except options.OptionsError as e:
        return back("/library", error=str(e))
    if (library := request.app.state.settings.library_dir) is not None:
        existing.setup(con, library.parent)
    request.app.state.worker.trigger("existing")
    where, here = safe_next(next or "/library?tab=songs"), "in the Library" if next else "here"
    return back(where, ok=f"Echolot reads your music folder now. Its songs show {here} as they are read.")
