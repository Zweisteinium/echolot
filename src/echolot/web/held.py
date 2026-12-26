"""Songs a list does not take (library/takes): its followers (an admin: anyone) keep, leave out or link them."""

import sqlite3
import time
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from echolot import db
from echolot.jobs import lists
from echolot.jobs.soundcloud import READ_AGAIN
from echolot.library import artists, combined, recordings, takes
from echolot.services import spotify
from echolot.web import cache, stats, stream
from echolot.web.common import DB, back, page
from echolot.web.format import list_url

router = APIRouter(include_in_schema=False)
CHOICES = {"keep": "keep", "out": "out", "undo": None}  # form choice -> list_choices.choice
JOB = {"youtube": "youtube", "soundcloud": "soundcloud"}  # the job that reads and judges a list of uploads
LEFT_SHOWN = 100  # left-out songs until all are asked for: a row is about 1.3 KB, a followed artist's
# list holds hundreds (Armin van Buuren's: 894)
Songs = Annotated[list[str], Form(alias="song")]
LONGEST = 600  # minutes: the most a rule's "longest song" may be


def _list(request: Request, con: sqlite3.Connection, key: str) -> sqlite3.Row:
    lst = stats.get_list(con, key, stats.reach(request.state.user))
    if lst is None or lst["service"] == combined.SERVICE:  # a combined playlist's songs are its playlists' to choose
        raise HTTPException(404, "No such playlist, or not yours.")
    return lst


def context(request: Request, con: sqlite3.Connection, lst: sqlite3.Row) -> dict[str, Any]:
    """The held songs of a playlist's or artist's page."""
    rows = takes.held(con, lst["key"])
    asked = [r for r in rows if r["why"] in takes.ASKED]
    long = "Long videos" if lst["service"] == "youtube" else "Long uploads"
    labels = {"long": long, "unreleased": "No release found"}
    groups = [(why, label, [r for r in asked if r["why"] == why]) for why, label in labels.items()]
    doubted = [r for r in asked if r["why"] == "doubt"]  # songs Spotify does not vouch for:
    # asked by the profile it credits instead, else by release
    profiles = artists.other_profiles(con, artists.artist_of(lst["key"]) or "") if doubted else {}
    others: dict[tuple[str, str], list[sqlite3.Row]] = {}
    releases: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for r in doubted:
        if other := profiles.get(recordings.isrc_key(r["isrc"])):
            others.setdefault(other, []).append(r)
        else:
            releases.setdefault((r["album"] or "", (r["released"] or "")[:4]), []).append(r)
    groups += [("doubt", " · ".join(filter(None, name)) or "Other", rows) for name, rows in releases.items()]
    asks = [{"id": i, "name": name, "rows": rows} for (i, name), rows in others.items()]
    index = cache.get(con, takes.title_index) if any(r["service"] == "youtube" for r in asked) else {}
    out = {"held_groups": [g for g in groups if g[2]], "asked": len(asked), "rule": takes.rule_of(con, lst["key"])}
    out["profiles"] = asks
    out["maybe"] = {r["key"]: takes.maybe_same(index, r) for r in asked if r["service"] == "youtube"}
    out["unsure"] = [r for r in rows if r["why"] == "unsure"]
    left = [r for r in rows if r["why"] in takes.LEFT_OUT and r["why"] != "unsure"]
    shown = len(left) if request.query_params.get("left") == "all" else LEFT_SHOWN
    out["left_out"], out["left_total"] = left[:shown], len(left)
    out["checking"] = sum(1 for r in rows if r["why"] == takes.WAIT)
    until = spotify.resting_until(con) if lst["service"] == artists.SERVICE else 0
    out["resting"] = spotify.SpotifyResting(until).when if until > time.time() else ""
    asked_for = request.query_params.get("left") == "all" or request.method == "POST"  # Show all, or a choice in it
    out["left_open"] = not asked and (lst["service"] != artists.SERVICE or asked_for)
    out["has_rule"], out["default_rule"] = takes.sorted_by_rule(lst["key"]), takes.default(lst["key"])
    return out


def _answer(request: Request, con: sqlite3.Connection, lst: sqlite3.Row, ok: str) -> Response:
    if request.headers.get("hx-request"):
        return page(request, "_held.html", lst=lst, **context(request, con, lst))
    return back(f"{list_url(lst['key'])}#held", ok=ok)


def _after(request: Request, con: sqlite3.Connection, key: str, taken: set[str], held: set[str]) -> None:
    """Start the search or download of taken songs, playlists and hearts."""
    worker = request.app.state.worker
    if taken or held:
        worker.trigger("library")
    if any(k.startswith("soundcloud:") for k in taken):
        with con:
            db.set_meta(con, READ_AGAIN + key, "1")
        worker.trigger("soundcloud")
    if any(not k.startswith("soundcloud:") for k in taken):
        worker.trigger("search_new")


def _of_list(con: sqlite3.Connection, key: str, songs: list[str]) -> list[str]:
    on = {r[0] for r in lists.last_read(con, key)}
    return [k for k in dict.fromkeys(songs) if k in on]


@router.post("/held/choose")
def choose(
    request: Request, con: DB, key: Annotated[str, Form()], choice: Annotated[str, Form()], songs: Songs
) -> Response:
    """undo: the list's rule decides again."""
    lst = _list(request, con, key)
    if choice not in CHOICES:
        raise HTTPException(400, "Unknown choice.")
    chosen = _of_list(con, key, songs)
    takes.choose(con, key, chosen, CHOICES[choice], request.state.user.id)
    taken, held = takes.apply(con, key)
    _after(request, con, key, taken, held)
    if choice == "undo":
        ok = "Back to your choice of songs." if artists.artist_of(key) else "Back to the playlist's rule."
    elif len(chosen) == 1:
        ok = "It comes in." if choice == "keep" else "It stays out."
    else:
        ok = f"{len(chosen)} songs {'come in' if choice == 'keep' else 'stay out'}."
    return _answer(request, con, lst, ok)


@router.post("/held/same")
def same(
    request: Request, con: DB, key: Annotated[str, Form()], song: Annotated[str, Form()], to: Annotated[str, Form()]
) -> Response:
    """No download: it plays that file."""
    lst = _list(request, con, key)
    if not _of_list(con, key, [song]) or not takes.same_song(con, key, song, to, request.state.user.id):
        raise HTTPException(404, "No such song in the library.")
    taken, held = takes.apply(con, key)
    _after(request, con, key, taken - {song}, held)
    request.app.state.worker.trigger("library")
    return _answer(request, con, lst, "Linked. It plays your copy.")


@router.post("/held/rule")
def rule(
    request: Request,
    con: DB,
    key: Annotated[str, Form()],
    which: Annotated[str, Form(alias="takes")],
    longest: Annotated[str, Form()] = "",
) -> Response:
    _list(request, con, key)
    if not takes.sorted_by_rule(key) or which not in takes.rules_of(key):
        raise HTTPException(400, "Unknown choice.")
    try:
        minutes = int(longest) if longest.strip() else None
    except ValueError:
        return back(list_url(key), error="The longest song is a number of minutes.")
    if minutes is not None and not 1 <= minutes <= LONGEST:
        return back(list_url(key), error=f"The longest song is 1 to {LONGEST} minutes. Leave it empty for no limit.")
    takes.set_rule(con, key, which, minutes)
    taken, held = takes.apply(con, key)
    _after(request, con, key, taken, held)
    if job := JOB.get(key.split(":", 1)[0]):  # songs to judge for the new rule (an artist's are judged here)
        request.app.state.worker.trigger(job)
    return back(list_url(key), ok="Saved. The playlist follows it now.")


@router.get("/held/match", response_class=HTMLResponse)
def match(request: Request, con: DB, key: str, song: str, q: str = "") -> HTMLResponse:
    lst = _list(request, con, key)
    found = stats.find(con, q, stats.scope(request.state.user), 8) if q.strip() else []
    found = [r for r in found if r["file"] and r["key"] != song]
    return page(request, "_held_match.html", lst=lst, song=song, found=found[:5], q=q)


@router.get("/held/play")
def play(request: Request, con: DB, key: Annotated[str, Query()], song: Annotated[str, Query()]) -> FileResponse:
    """To hear before choosing."""
    _list(request, con, key)
    row = con.execute(
        "SELECT s.file FROM list_held h JOIN songs s ON s.key = h.song_key WHERE h.list_key = ? AND h.song_key = ?",
        (key, song),
    ).fetchone()
    tracks = request.app.state.settings.library_dir
    if row is None or not row["file"] or tracks is None or not (tracks / row["file"]).is_file():
        raise HTTPException(404, "That copy is gone. Reload the page.")
    return stream.whole(request, tracks / row["file"], None, {})
