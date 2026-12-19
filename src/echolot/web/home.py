"""Home and Library: the pages you land on and browse your music with. Home: your playlists, what came in lately,
new releases of your artists and what waits for you. Library: every playlist you follow, and every song you have."""

from datetime import date, datetime, timedelta
from itertools import takewhile
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from echolot.web import cache, player, stats
from echolot.web.common import DB, page

router = APIRouter(include_in_schema=False)
PLAYLISTS = 8  # Home's playlists
SHELF = 12  # songs on a shelf of Home's
TABS = {"playlists": "Playlists", "songs": "Songs"}  # the Library's tabs (?tab=), the first the default
ROWS = 200  # the Library's songs at first and per scroll
From = Annotated[int, Query(alias="from", ge=0)]


def cover(s: dict[str, Any], small: bool = False) -> str:
    """A song's cover for a tile or a row (small): its own release's, else the picture in its file (player.cover)."""
    return stats.thumb(s["image"], small) or f"/player/cover?song={quote(s['key'])}&v={player._entry(s)['v']}"


def _day(released: str) -> str:
    """A release's day: "18 Dec"."""
    d = date.fromisoformat(released)
    return f"{d.day} {d:%b}"


@router.get("/", response_class=HTMLResponse)
def home(request: Request, con: DB) -> HTMLResponse:
    uid = stats.scope(request.state.user)
    playlists = cache.get(con, stats.library_lists, uid)
    songs = cache.get(con, stats.library_songs, uid)
    week = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    o = cache.get(con, stats.overview, uid)
    flac, total = o["song_tiers"][0][2], sum(n for _, _, n in o["song_tiers"])
    return page(
        request,
        "home.html",
        nav="home",
        playlists=playlists[:PLAYLISTS],
        added=[s | {"cover": cover(s)} for s in songs[:SHELF]],
        added_week=sum(1 for _ in takewhile(lambda s: s["added"] >= week, songs)),
        newest=stats.library_key("newest"),
        news=[r | {"day": _day(r["released"])} for r in cache.get(con, stats.artist_news, uid)],
        flac=flac,
        songs_total=total,
    )


@router.get("/library", response_class=HTMLResponse)
def library(request: Request, con: DB, tab: str = "", sort: str = "", q: str = "", start: From = 0) -> HTMLResponse:
    """The Library: its playlists, or its songs (?sort=, ?q= words of artist, title or album) with their first ROWS
    rows; ?from=: the next ROWS rows (htmx, as the page scrolls), the rows alone for the filter's htmx request."""
    uid = stats.scope(request.state.user)
    tab = tab if tab in TABS else next(iter(TABS))
    sort = sort if sort in stats.SORTS else next(iter(stats.SORTS))
    playlists = cache.get(con, stats.library_lists, uid)
    songs = stats.library_find(con, uid, sort, q)
    rows = [s | {"cover": cover(s, small=True)} for s in songs[start : start + ROWS]] if tab == "songs" else []
    more = start + ROWS if start + ROWS < len(songs) else None
    found = {"rows": rows, "more": more, "sort": sort, "q": q, "queue": stats.library_key(sort, q), "found": len(songs)}
    if start or request.headers.get("hx-target") == "library-rows":
        return page(request, "_library_rows.html", **found)
    counts = {"playlists": len(playlists), "songs": len(cache.get(con, stats.library_songs, uid))}
    groups = {g: label for g, label in stats.GROUPS.items() if any(p["grp"] == g for p in playlists)}
    extra = {"tabs": TABS, "tab": tab, "counts": counts, "playlists": playlists, "groups": groups, "sorts": stats.SORTS}
    return page(request, "library.html", nav="library", **found, **extra)
