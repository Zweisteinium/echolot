"""Home and Library: the pages you land on and browse your music with. Home: your playlists, what you played and
what came in lately, new releases of your artists and what waits for you. Library: every playlist you follow, every
song you have, the songs you liked and played (web/listening)."""

from datetime import date, datetime, timedelta
from itertools import islice, takewhile
from sqlite3 import Connection
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from echolot.library import existing
from echolot.web import cache, folder, listening, player, setup, stats
from echolot.web.common import DB, page

router = APIRouter(include_in_schema=False)
PLAYLISTS = 8  # Home's playlists
SHELF = 12  # songs on a shelf of Home's
# the Library's tabs (?tab=), the first the default
TABS = {"playlists": "Playlists", "albums": "Albums", "songs": "Songs", **listening.TABS}
COVERS = 120  # and its albums
ROWS = 200  # the Library's songs at first and per scroll
From = Annotated[int, Query(alias="from", ge=0)]


def cover(s: dict[str, Any], small: bool = False) -> str:
    """A song's cover for a tile or a row (small): its own release's, else the picture in its file (player.cover)."""
    return stats.thumb(s["image"], small) or f"/player/cover?song={quote(s['key'])}&v={player._entry(s)['v']}"


def album_cover(a: dict[str, Any], small: bool = False) -> str:
    """An album's cover: its release's, else the picture in or beside its first file."""
    return stats.thumb(a["image"], small) or cover(a["songs"][0] | {"image": None})


def _playlists(request: Request, con: Connection) -> list[dict[str, Any]]:
    """The (user's) playlists, the latest played from first (stats.recent_first)."""
    played = stats.played_lists(con, request.state.user.id)
    return stats.recent_first(cache.get(con, stats.library_lists, stats.scope(request.state.user)), played)


def _day(released: str) -> str:
    """A release's day: "18 Dec"."""
    d = date.fromisoformat(released)
    return f"{d.day} {d:%b}"


@router.get("/", response_class=HTMLResponse)
def home(request: Request, con: DB) -> HTMLResponse:
    uid = stats.scope(request.state.user)
    playlists = _playlists(request, con)
    songs = cache.get(con, stats.library_songs, uid)
    fresh = (s for s in songs if s["added"] or not s["key"].startswith(stats.FILE))  # (a music folder just set: none)
    added = list(islice(fresh, SHELF))
    played = listening.rows(request, con, "played", wait=listening.GLANCE) or []
    week = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    o = cache.get(con, stats.overview, uid)
    flac, total = o["song_tiers"][0][2], sum(n for _, _, n in o["song_tiers"])
    return page(
        request,
        "home.html",
        nav="home",
        folder_offer=folder.offer(request, con),
        setup_open=setup.open_for(con, request.state.user),
        playlists=playlists[:PLAYLISTS],
        played=[s | {"cover": cover(s)} for s in played[:SHELF]],
        played_key=stats.library_key("played"),
        added=[s | {"cover": cover(s)} for s in added],
        added_week=sum(1 for _ in takewhile(lambda s: s["added"] >= week, songs)),
        newest=stats.library_key("newest"),
        news=[r | {"day": _day(r["released"])} for r in cache.get(con, stats.artist_news, uid)],
        flac=flac,
        songs_total=total,
    )


def _albums(
    request: Request, con: Connection, uid: int | None, sort: str, q: str, show: str, start: int
) -> HTMLResponse:
    """The Library's albums, ?show=all with the singles; the next COVERS as the page scrolls."""
    sort, show = sort if sort in stats.ALBUM_SORTS else "newest", "all" if show == "all" else ""
    found = stats.albums_find(con, uid, sort, q, singles=show == "all")
    tiles = [a | {"cover": album_cover(a)} for a in found[start : start + COVERS]]
    more = start + COVERS if start + COVERS < len(found) else None
    shown = {"tiles": tiles, "more": more, "sort": sort, "q": q, "show": show}
    if start or request.headers.get("hx-target") == "album-tiles":
        return page(request, "_album_tiles.html", **shown)
    every = cache.get(con, stats.albums, uid)
    counts = {"playlists": len(_playlists(request, con)), "songs": len(cache.get(con, stats.library_songs, uid))}
    shown |= {"album_counts": {"all": len(every), "albums": sum(a["album"] for a in every)}, "counts": counts}
    shown |= {"tab": "albums", "tabs": TABS, "album_sorts": stats.ALBUM_SORTS}
    return page(request, "library.html", nav="library", **shown)


@router.get("/library", response_class=HTMLResponse)
def library(
    request: Request, con: DB, tab: str = "", sort: str = "", q: str = "", show: str = "", start: From = 0
) -> HTMLResponse:
    """The Library: its playlists, or its songs (?sort=, ?q= words of artist, title or album) with their first ROWS
    rows, or those you liked or played (as Navidrome has them: away while it does not answer); ?from=: the next
    ROWS rows (htmx, as the page scrolls), the rows alone for the filter's htmx request."""
    uid = stats.scope(request.state.user)
    tab = tab if tab in TABS else next(iter(TABS))
    if tab == "albums":
        return _albums(request, con, uid, sort, q, show, start)
    sort = sort if sort in stats.SORTS else next(iter(stats.SORTS))
    playlists = _playlists(request, con)
    heard = listening.rows(request, con, tab, q) if tab in listening.TABS else None
    songs = heard or ([] if tab in listening.TABS else stats.library_find(con, uid, sort, q))
    shown = songs[start : start + ROWS] if tab != "playlists" else []
    more = start + ROWS if start + ROWS < len(songs) else None
    queue = stats.library_key(tab if tab in listening.TABS else sort, q)
    found = {"rows": [s | {"cover": cover(s, small=True)} for s in shown], "more": more, "sort": sort, "q": q}
    found |= {"tab": tab, "queue": queue, "found": len(songs), "away": tab in listening.TABS and heard is None}
    if start or request.headers.get("hx-target") == "library-rows":
        return page(request, "_library_rows.html", **found)
    counts = {"playlists": len(playlists), "songs": len(cache.get(con, stats.library_songs, uid))}
    groups = {g: label for g, label in stats.GROUPS.items() if any(p["grp"] == g for p in playlists)}
    extra = {"tabs": TABS, "counts": counts, "playlists": playlists, "groups": groups, "sorts": stats.SORTS}
    extra |= {"folder_offer": folder.offer(request, con), "folder_unsure": folder.unsure(request, con)}
    extra["folder"] = cache.get(con, existing.counts)["files"]
    return page(request, "library.html", nav="library", **found, **extra)
