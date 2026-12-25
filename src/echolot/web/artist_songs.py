"""All songs of an artist, in the look of a playlist: the library's, then those of the user's lists still missing."""

import sqlite3
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from echolot.library import artists, origin, recording, rules
from echolot.library import named as named_artists
from echolot.web import cache, discography, exports, stats
from echolot.web.common import DB, ROWS, Back, came_from, page
from echolot.web.format import artist_url
from echolot.web.pictures import thumb
from echolot.web.playlist import FILTER_FROM, SHOW, From

router = APIRouter(include_in_schema=False)


@router.get("/artists/named/songs", response_model=None)
def named(
    request: Request, con: DB, name: str = "", start: From = 0, q: str = "", show: str = ""
) -> HTMLResponse | RedirectResponse:
    """By name, until their songs prove who they are on Deezer."""
    name, key = " ".join(name.split()), rules.artist_key(name)
    if aid := cache.get(con, stats.artist_ids).get(key):
        rest = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "name"])
        return RedirectResponse(f"/artists/{aid}/songs" + (f"?{rest}" if rest else ""), status_code=303)
    uid = stats.scope(request.state.user)
    songs = [*stats.artist_songs(con, uid, name), *stats.artist_missing(con, uid, name)] if key else []
    if not songs:
        raise HTTPException(404, "No song of theirs is in the library yet.")
    picture = named_artists.faces(con).get(key, {}).get("picture")
    return _page(request, con, "", name, picture, songs, start, q, show)


@router.get("/artists/{aid}/songs", response_class=HTMLResponse)
def by_id(request: Request, con: DB, aid: str, start: From = 0, q: str = "", show: str = "") -> HTMLResponse:
    about, _ = discography.artist(con, aid)
    name, uid = about["name"], stats.scope(request.state.user)
    songs = [*discography.library(con, uid, aid, name), *discography.missing(con, uid, aid, name)]
    picture = artists.pictures(con, [aid]).get(aid) or about["picture"]
    return _page(request, con, aid, name, picture, songs, start, q, show)


def _page(
    request: Request,
    con: sqlite3.Connection,
    aid: str,
    name: str,
    picture: str | None,
    found: list[dict[str, Any]],
    start: int,
    q: str,
    show: str,
) -> HTMLResponse:
    """?from=, ?q= and ?show= as on a playlist's page."""
    user, songs = request.state.user, stats.artist_rows(con, found)
    show = show if show in SHOW else ""
    rest = [s for s in stats.filter_songs(songs, q, show) if s["position"] >= start]
    shown = rest[:ROWS]
    marks = recording.marks(con, user.id, shown)
    marks |= {k: recording.Mark("original", why) for k, why in origin.marks(con, [s["key"] for s in shown]).items()}
    home = f"/artists/{aid}" if aid else artist_url(name)
    here = f"/artists/{aid}/songs" if aid else f"/artists/named/songs?{urlencode({'name': name})}"
    rows = {"lst": {"key": stats.BY + name, "service": artists.SERVICE, "title": name}, "songs": shown, "marks": marks}
    rows |= {"same": {}, "offers": {}, "links": {}, "mine": False, "joined": False, "chooses": False, "alone": set()}
    rows |= {"unhearted": set(), "drag": False, "rows_url": here, "q": q, "show": show, "shows": SHOW}
    rows["albums"] = any(s["album"] for s in songs)  # else their files
    rows |= {"held_key": artists.key_of(aid) if aid else "", "leaves": _leaves(request, con, aid)}
    rows["more"] = shown[-1]["position"] + 1 if len(shown) < len(rest) else None
    if start or request.headers.get("hx-target") == "list-rows":
        return page(request, "_list_rows.html", **rows)
    crumb = came_from(request, Back(name, home, "artists"))
    out = {"name": name, "home": home, "picture": thumb(picture, "tile"), "crumb": crumb, "nav": "artists"}
    out |= {"total": len(songs), "have": sum(1 for s in songs if s["file"]), "tiers": stats.tiers_of(songs)}
    out |= {"seconds": sum(s["length"] or 0 for s in songs), "filter": len(songs) > FILTER_FROM}
    out["recordable"] = recording.any_recordable(con, [s["key"] for s in songs])
    return page(request, "artist_songs.html", **rows, **out, **exports.context(request, con, rows["lst"]))


def _leaves(request: Request, con: sqlite3.Connection, aid: str) -> set[str]:
    """The songs only following the artist brings in: left out, they go."""
    if not aid or not discography.may_choose(request, con, aid):
        return set()
    sql = (
        "SELECT song_key FROM list_songs WHERE list_key = :key AND song_key NOT IN (SELECT o.song_key FROM list_songs o "
        "JOIN sources src ON src.key = o.list_key WHERE src.enabled AND o.list_key != :key)"
    )
    return {r[0] for r in con.execute(sql, {"key": artists.key_of(aid)})}
