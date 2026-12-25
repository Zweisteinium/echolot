"""A playlist's page."""

import sqlite3
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from echolot import db
from echolot.library import artists as followed
from echolot.library import combined, origin, recording, stars, unreleased
from echolot.settings import sources
from echolot.web import cache, exports, held, stats
from echolot.web.common import DB, ROWS, came_from, page
from echolot.web.format import ago, source
from echolot.web.pictures import thumb
from echolot.web.sources import JOB

router = APIRouter(include_in_schema=False)
DRAGGED = 300  # songs: an own playlist up to this long loads all rows, to drag them
From = Annotated[int, Query(alias="from", ge=0)]
SHOW = {"missing": "Missing", "lossy": "Lossy"}  # ?show=
PARTS = 6  # playlists a combined one names under its title
FILTER_FROM = 20  # songs: a longer list has the filter
KINDS = {
    "spotify": ("Spotify playlist", "spotify"),
    "soundcloud": ("SoundCloud playlist", "soundcloud"),
    "youtube": ("YouTube playlist", "youtube"),
    "deezer": ("Deezer playlist", "deezer"),
    unreleased.LOCAL: ("Your playlist", "echolot"),
    "discover": ("From Search", "download"),  # no playlist: web/wishes
    combined.SERVICE: ("Combined playlist", "combine"),
}


def _index(con: sqlite3.Connection, key: str) -> tuple[list[sqlite3.Row], dict[int, int], list[str]]:
    """Duplicates and filter words of the whole list, cached."""
    songs = cache.get(con, stats.list_songs, key)
    return songs, stats.twins_in(con, key), [stats.song_words(s) for s in songs]


@router.get("/lists/{key:path}", response_model=None)
def list_page(
    request: Request, con: DB, key: str, start: From = 0, q: str = "", show: str = ""
) -> HTMLResponse | RedirectResponse:
    """?from=: the rows from this position on (songs left out meanwhile shift none), ?q= and ?show= filter."""
    if aid := followed.artist_of(key):  # an old link: an artist is no playlist. The browser keeps its #held
        left = "?left=all" if request.query_params.get("left") == "all" else ""
        return RedirectResponse(f"/artists/{aid}{left}", status_code=303)
    lst = stats.get_list(con, key, stats.scope(request.state.user))
    if lst is None:
        raise HTTPException(404, "No such playlist.")
    songs, same, names = cache.get(con, _index, key)  # same: counted once in the quality bar
    show = show if show in SHOW else ""
    chosen = stats.filter_songs(songs, q, show, names) if q or show else songs
    drag = lst["service"] == unreleased.LOCAL and len(songs) <= DRAGGED  # dragging needs all rows
    rest = [s for s in chosen if s["position"] >= start]
    shown = rest if drag else rest[:ROWS]
    marks = recording.marks(con, request.state.user.id, shown)
    marks |= {k: recording.Mark("original", why) for k, why in origin.marks(con, [s["key"] for s in shown]).items()}
    offers = stats.offers(con) if lst["service"] == "soundcloud" else {}
    links = stats.links(con) if lst["service"] == "soundcloud" else {}
    joined = lst["service"] == combined.SERVICE
    mine = unreleased.owns(con, request.state.user.id, key)
    alone = set(unreleased.only_here(con, request.state.user.id, key)) if mine else set()
    mine = mine or (joined and lst["user_id"] == request.state.user.id)
    chooses = not joined and lst["service"] != unreleased.LOCAL
    rows = {"lst": lst, "songs": shown, "same": same, "marks": marks, "offers": offers, "links": links, "mine": mine}
    filters = {"q": q, "show": show, "shows": SHOW, "filter": len(songs) > FILTER_FROM}
    rows |= {
        "unhearted": stars.unhearted(con, request.state.user.id, key),
        "joined": joined,
        "chooses": chooses,
        "alone": alone,
        "more": shown[-1]["position"] + 1 if len(shown) < len(rest) else None,
        "drag": drag,
        **filters,
    }
    if start or request.headers.get("hx-target") == "list-rows":
        return page(request, "_list_rows.html", **rows)
    rows["recordable"] = bool(recording.recordable(con, [key]))  # songs Spotify plays
    tiers = stats.tiers_of([s for s in songs if s["position"] not in same])
    others = [r for r in unreleased.lists(con, request.state.user.id) if r["key"] != key] if mine and not joined else []
    have = sum(1 for s in songs if s["file"])
    seconds = sum(s["length"] or 0 for s in songs)
    extra = {"total": len(songs), "have": have, "seconds": seconds, "tiers": tiers, "others": others}
    extra |= {"drop": unreleased.DROP, "kind": KINDS.get(lst["service"], (source(lst["service"]), "playlist"))}
    parts = combined.parts(con, key) if joined else []
    named = sorted(parts, key=lambda p: p["followed"]) if len(parts) > PARTS else parts  # no longer synced first
    extra |= {"parts": named, "parts_shown": PARTS, "follows": request.state.user.id in sources.followers(con, key)}
    extra |= {"synced": _synced(request, con, lst), "cover": _cover(lst, songs, parts)}
    crumb = came_from(request, "/library")
    held_songs = held.context(request, con, lst) if chooses else {}
    downloads = exports.context(request, con, lst)
    return page(request, "list.html", nav=crumb.nav, crumb=crumb, **rows, **extra, **held_songs, **downloads)


def _synced(request: Request, con: sqlite3.Connection, lst: sqlite3.Row) -> dict[str, str] | None:
    """When the source was last read (text, tone). None for Echolot's own lists."""
    if lst["service"] == combined.SERVICE:
        day = datetime.fromisoformat(lst["copied"]) if lst["copied"] else None
        said = f"Copy of {day.day} {day:%b %Y}" if day else "In sync with its playlists"
        return {"text": said, "tone": "", "icon": "copy" if day else "sync"}
    job = JOB.get(lst["service"])
    if job is None:
        return None
    runs, _ = request.app.state.worker.state()
    said, title = getattr(runs.get(job), "progress", "") or "", lst["title"] or ""
    if title and (said.startswith(f"synchronizing: {title}") or said.startswith(f"{title}:")):
        return {"text": "Checking now", "tone": "now"}
    if db.get_meta(con, f"gone:{lst['key']}"):  # Spotify shows it no more (jobs/lists)
        return {"text": f"Gone from {source(lst['service'])}", "tone": "warn"}
    if not lst["fetched"]:
        return {"text": "Waiting for its first check", "tone": ""}
    return {"text": f"Synced {ago(lst['fetched_at'])}", "tone": ""} if lst["fetched_at"] else None


def _cover(lst: sqlite3.Row, songs: list[sqlite3.Row], parts: list[sqlite3.Row]) -> dict[str, Any]:
    shown = (stats.song_picture(lst["service"], s["key"], s["file"], s["image"]) for s in songs)
    picture, mosaic = stats.combined_picture(parts, songs) if parts else stats.list_picture(lst["cover_url"], shown)
    return {"url": thumb(picture, "tile"), "mosaic": [thumb(m, "tile") for m in mosaic]}
