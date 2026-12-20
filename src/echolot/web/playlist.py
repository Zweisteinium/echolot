"""A playlist's page: its cover, kind and sync state, Play, Shuffle, Download and the More menu over its songs,
which load in pages as it scrolls."""

import sqlite3
import urllib.parse
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from echolot import db
from echolot.library import artists as followed
from echolot.library import origin, recording, unreleased
from echolot.web import cache, exports, held, stats
from echolot.web.common import DB, Back, came_from, page
from echolot.web.format import ago, source
from echolot.web.sources import JOB

router = APIRouter(include_in_schema=False)
ROWS = 300  # a list's songs on its page at first and per scroll (an own playlist up to this long: all, dragged)
From = Annotated[int, Query(alias="from", ge=0)]
SHOW = {"missing": "Missing", "lossy": "Lossy"}  # a list page's filters besides the words: ?show=
FILTER_FROM = 20  # songs: a longer list's page has the filter
KINDS = {  # the line over a list's title: its kind and icon
    "spotify": ("Spotify playlist", "spotify"),
    "soundcloud": ("SoundCloud playlist", "soundcloud"),
    "youtube": ("YouTube playlist", "youtube"),
    "deezer": ("Deezer playlist", "deezer"),
    followed.SERVICE: ("Artist", "artist"),
    unreleased.LOCAL: ("Your playlist", "echolot"),
    "discover": ("Your playlist", "echolot"),  # (the songs got from Search: Wished)
}
MOSAIC = 4  # covers of its songs a list without a picture of its own shows (one when it has fewer)


def _index(con: sqlite3.Connection, key: str) -> tuple[list[sqlite3.Row], dict[int, int], list[str]]:
    """A list's songs with what each page and scroll needs of all of them, computed once (web/cache): the same
    recording listed twice (stats.same_as) and each song's words for the filter."""
    songs = cache.get(con, stats.list_songs, key)
    return songs, stats.same_as(songs), [stats.song_words(s) for s in songs]


@router.get("/lists/{key:path}", response_class=HTMLResponse)
def list_page(request: Request, con: DB, key: str, start: From = 0, q: str = "", show: str = "") -> HTMLResponse:
    """A list's page with its first ROWS songs; ?from=: the next ROWS rows (htmx, as the page scrolls); ?q= and
    ?show= filter them (words of the artist or title, SHOW), the rows alone for the filter's htmx request."""
    lst = stats.get_list(con, key, stats.scope(request.state.user))
    if lst is None:  # or not theirs
        raise HTTPException(404, "No such playlist.")
    songs, same, names = cache.get(con, _index, key)  # (same: counted once in the quality bar)
    show = show if show in SHOW else ""
    chosen = stats.filter_songs(songs, q, show, names) if q or show else songs
    drag = lst["service"] == unreleased.LOCAL and len(songs) <= ROWS  # (its order by dragging: all its rows shown)
    stop = len(chosen) if drag else start + ROWS
    shown = chosen[start:stop]
    marks = recording.marks(con, request.state.user.id, shown)
    marks |= {k: recording.Mark("original", why) for k, why in origin.marks(con, [s["key"] for s in shown]).items()}
    offers = stats.offers(con) if lst["service"] == "soundcloud" else {}
    links = stats.links(con) if lst["service"] == "soundcloud" else {}
    mine = unreleased.owns(con, request.state.user.id, key)  # an Unreleased list of theirs: they manage it
    alone = set(unreleased.only_here(con, request.state.user.id, key)) if mine else set()
    rows = {"lst": lst, "songs": shown, "same": same, "marks": marks, "offers": offers, "links": links, "mine": mine}
    filters = {"q": q, "show": show, "shows": SHOW, "filter": len(songs) > FILTER_FROM}
    rows |= {"alone": alone, "more": stop if stop < len(chosen) else None, "drag": drag, **filters}
    if start or request.headers.get("hx-target") == "list-rows":
        return page(request, "_list_rows.html", **rows)
    rows["recordable"] = bool(recording.recordable(con, [key]))  # Record: songs Spotify plays
    tiers = stats.tiers_of([s for s in songs if s["position"] not in same])
    others = [r for r in unreleased.lists(con, request.state.user.id) if r["key"] != key] if mine else []
    have = sum(1 for s in songs if s["file"])
    seconds = sum(s["length"] or 0 for s in songs)
    extra = {"total": len(songs), "have": have, "seconds": seconds, "tiers": tiers, "others": others}
    extra |= {"drop": unreleased.DROP, "kind": KINDS.get(lst["service"], (source(lst["service"]), "playlist"))}
    extra |= {"synced": _synced(request, con, lst), "cover": _cover(lst, songs)}
    artist = followed.artist_of(key) if lst["service"] == followed.SERVICE else None
    home = Back(lst["title"], f"/artists/{artist}", "artists") if artist else "/library"
    crumb = came_from(request, home)  # (Library lists every list, Unreleased ones too; an artist's: their page)
    held_songs = held.context(request, con, lst) if lst["service"] != unreleased.LOCAL else {}
    downloads = exports.context(request, con, lst)
    return page(request, "list.html", nav=crumb.nav, crumb=crumb, **rows, **extra, **held_songs, **downloads)


def _synced(request: Request, con: sqlite3.Connection, lst: sqlite3.Row) -> dict[str, str] | None:
    """How the list was last read at its source, for the line over its title (text, tone); None for a list
    Echolot keeps itself. Checking now while its job reads it (its line names the list)."""
    job = JOB.get(lst["service"])
    if job is None:
        return None
    runs, _ = request.app.state.worker.state()
    said, title = getattr(runs.get(job), "progress", "") or "", lst["title"] or ""
    if title and (said.startswith(f"synchronizing: {title}") or said.startswith(f"{title}:")):
        return {"text": "Checking now", "tone": "now"}
    if db.get_meta(con, f"gone:{lst['key']}"):  # (jobs/lists: Spotify shows it no more)
        return {"text": f"Gone from {source(lst['service'])}", "tone": "warn"}
    if not lst["fetched"]:
        return {"text": "Waiting for its first check", "tone": ""}
    return {"text": f"Synced {ago(lst['fetched_at'])}", "tone": ""} if lst["fetched_at"] else None


def _cover(lst: sqlite3.Row, songs: list[sqlite3.Row]) -> dict[str, Any]:
    """The list's picture: its own (url), else the covers of its first songs (MOSAIC of them, else one), else for
    an Unreleased list the picture in its first file; none: its kind's icon."""
    if lst["cover_url"]:
        return {"url": lst["cover_url"], "mosaic": []}
    found: list[str] = []
    for s in songs:
        if s["image"] and s["image"] not in found:
            found.append(s["image"])
            if len(found) == MOSAIC:
                break
    if not found and lst["service"] == unreleased.LOCAL:
        found = [f"/player/cover?song={urllib.parse.quote(s['key'], safe='')}" for s in songs if s["file"]][:1]
    return {"url": "", "mosaic": found if len(found) == MOSAIC else found[:1]}
