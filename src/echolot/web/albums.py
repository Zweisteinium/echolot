"""An album's page: its songs in the library, then all of them as Deezer lists the release (library/albums.whole), the
ones that lack to download one by one or at once. The Library's Albums tab is web/home's, the albums themselves are
stats.albums."""

import json
import sqlite3
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot.library import albums as shelves
from echolot.services import deezer
from echolot.web import cache, discography, discover, kept, stats
from echolot.web.common import DB, Back, back, page
from echolot.web.pictures import of_album

router = APIRouter(include_in_schema=False)
GONE = "That album is no longer in the library."


def _album(request: Request, con: sqlite3.Connection, key: str) -> dict[str, Any]:
    if (album := stats.album_of(con, stats.scope(request.state.user), key)) is None:
        raise HTTPException(404, GONE)
    return album


def _own_rows(album: dict[str, Any]) -> list[dict[str, Any]]:
    """The album's songs in the library, as _release_songs.html shows a release's."""
    none = dict.fromkeys(("play", "offer", "state", "place", "at"))
    names = ("title", "artist", "length", "track", "disc")
    return [none | {k: s[k] for k in names} | {"own": s, "image": ""} for s in album["songs"]]


def _whole(request: Request, con: sqlite3.Connection, album: dict[str, Any]) -> dict[str, Any]:
    """What the page's songs are, all of the release's where Deezer surely has it: rows, missing (those to download),
    pace (they are on their way: ask again), release, why (nothing found: said), the album's own songs that release
    lacks at the end."""
    out = {"album": album, "queue": stats.ALBUM + album["id"], "may": False, "left": [], "aid": "", "rid": ""}
    out |= {
        "credits": len({s["artist"] for s in album["songs"]}) > 1,
        "missing": 0,
        "pace": "",
        "why": "",
        "asked": True,
    }
    try:
        songs = sorted(s["file"] for s in album["songs"])
        release = kept.get("album", json.dumps([album["id"], songs]), lambda: shelves.whole(con, album))
    except deezer.DeezerError:
        return out | {"rows": _own_rows(album), "release": None, "why": "Deezer did not answer. Try it again later."}
    if release is None:
        return out | {
            "rows": _own_rows(album),
            "release": None,
            "why": "Deezer has no release that is surely this album.",
        }
    rows = discography._rows(request, con, "", release["songs"])
    wanted = _on_lists(con, [r["key"] for r in rows if r["own"] is None])
    places = discover.places(request, con, wanted)
    for r in rows:
        r["state"] = places.get(r["key"])
    open_ = [r for r in rows if r["state"] is None]
    discography._offer(request, con, release, open_)
    shown = {r["file"] for r in rows if r["own"]}
    rows += [r for r in _own_rows(album) if r["own"]["file"] not in shown]
    offers = [r["offer"] for r in rows if r["offer"]]
    missing, pace = sum(o["phase"] == "new" for o in offers), next((o["pace"] for o in offers if o["pace"]), "")
    credits = len({r["artist"] for r in rows}) > 1
    return out | {"rows": rows, "release": release, "missing": missing, "pace": pace, "credits": credits}


def _on_lists(con: sqlite3.Connection, keys: list[str]) -> list[str]:
    """The songs that a list has already: searched as that, not downloaded beside it."""
    sql = "SELECT DISTINCT ls.song_key FROM list_songs ls JOIN lists l ON l.key = ls.list_key "
    return [
        k for (k,) in con.execute(f"{sql} WHERE ls.song_key IN (SELECT value FROM json_each(?))", (json.dumps(keys),))
    ]


@router.get("/albums/of")
def of_song(request: Request, con: DB, song: str) -> RedirectResponse:
    """The page of a song's album: its file's, or the search for its name."""
    row = stats.playable(con, song, stats.reach(request.state.user))
    if row is None:
        raise HTTPException(404, "That song is not in the library.")
    if key := stats.album_id(con, stats.scope(request.state.user), row["file"]):
        return RedirectResponse(f"/albums/{key}", status_code=303)
    return RedirectResponse("/search?" + urlencode({"q": f"{row['artist']} {row['title']}"}), status_code=303)


@router.get("/albums/{key}", response_class=HTMLResponse)
def album_page(request: Request, con: DB, key: str) -> HTMLResponse:
    """The album with its songs in the library; the page asks for the whole of it (songs) unless it is."""
    album = _album(request, con, key)
    out = {"rows": _own_rows(album), "queue": stats.ALBUM + key, "may": False, "left": [], "aid": "", "rid": ""}
    out |= {
        "credits": len({s["artist"] for s in album["songs"]}) > 1,
        "missing": 0,
        "pace": "",
        "why": "",
        "asked": False,
    }
    artist = "" if album["various"] else stats.artist_page(con, album["artist"])
    out |= {"album": album, "cover": of_album(album, "large"), "artist": artist, "release": None}
    out["seconds"] = sum(s["length"] or 0 for s in album["songs"])
    return page(request, "album.html", crumb=Back("Albums", "/library?tab=albums", "library"), nav="library", **out)


@router.get("/albums/{key}/songs", response_class=HTMLResponse)
def songs(request: Request, con: DB, key: str) -> HTMLResponse:
    """All of the album's songs, with what it lacks."""
    return page(request, "_album_songs.html", **_whole(request, con, _album(request, con, key)))


@router.post("/albums/{key}/get", response_model=None)
def get_missing(request: Request, con: DB, key: str) -> Response:
    """Download every song the album lacks; they are tagged as this album's (wishes.of_release)."""
    album = _album(request, con, key)
    found = _whole(request, con, album)
    if found["release"] is None:
        raise HTTPException(409, found["why"])
    discography.get_all(request, con, found["release"], found["rows"])
    if not request.headers.get("hx-request"):
        return back(f"/albums/{key}", ok="The songs are on their way.")
    cache.clear()
    response = page(request, "_album_songs.html", **_whole(request, con, album))
    response.headers["HX-Trigger"] = "wished"
    return response
