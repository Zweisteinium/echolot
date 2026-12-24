"""A list's songs it does not take (library/takes): keep, leave out, "the same song as one you have", the list's
rule, and hearing them first. The list's followers choose for it (an admin for any list)."""

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from echolot import db
from echolot.jobs import lists
from echolot.jobs.soundcloud import READ_AGAIN
from echolot.library import artists, combined, recordings, takes
from echolot.web import cache, stats
from echolot.web.common import DB, back, page

router = APIRouter(include_in_schema=False)
CHOICES = {"keep": "keep", "out": "out", "undo": None}  # a form's choice -> list_choices.choice
JOB = {"youtube": "youtube", "soundcloud": "soundcloud"}  # reads (and judges) a list of uploads
LEFT_SHOWN = 100  # left-out songs on the page until asked for all: a row is about 1.3 KB, and a followed artist's
# list holds hundreds of versions (Armin van Buuren's: 894)
Songs = Annotated[list[str], Form(alias="song")]
LONGEST = 600  # minutes: the longest a rule's "longest song" may be


def _list(request: Request, con: sqlite3.Connection, key: str) -> sqlite3.Row:
    lst = stats.get_list(con, key, stats.reach(request.state.user))
    if lst is None or lst["service"] == combined.SERVICE:  # (its songs are its playlists' to choose)
        raise HTTPException(404, "No such playlist, or not yours.")
    return lst


def context(request: Request, con: sqlite3.Connection, lst: sqlite3.Row) -> dict[str, Any]:
    """The list page's held songs: those waiting for a choice by why, maybe the same as a library song, left
    out, and how many wait for their check; whether the user may choose, the list's rule."""
    rows = takes.held(con, lst["key"])
    asked = [r for r in rows if r["why"] in takes.ASKED]
    long = "Long videos" if lst["service"] == "youtube" else "Long uploads"
    labels = {"long": long, "unreleased": "No release found"}
    groups = [(why, label, [r for r in asked if r["why"] == why]) for why, label in labels.items()]
    doubted = [r for r in asked if r["why"] == "doubt"]  # an artist's songs Spotify does not vouch for:
    # by the profile of their name it credits instead (one question), else by release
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
    left = [r for r in rows if r["why"] in takes.LEFT_OUT]
    shown = len(left) if request.query_params.get("left") == "all" else LEFT_SHOWN
    out["left_out"], out["left_total"] = left[:shown], len(left)
    out["checking"] = sum(1 for r in rows if r["why"] == takes.WAIT)
    asked_for = request.query_params.get("left") == "all" or request.method == "POST"  # (Show all, or a choice in it)
    out["left_open"] = not asked and (lst["service"] != artists.SERVICE or asked_for)  # theirs first
    out["has_rule"], out["default_rule"] = takes.sorted_by_rule(lst["key"]), takes.default(lst["key"])
    return out


def _answer(request: Request, con: sqlite3.Connection, lst: sqlite3.Row, ok: str) -> Response:
    """The held songs again (htmx), else the list's page."""
    if request.headers.get("hx-request"):
        return page(request, "_held.html", lst=lst, **context(request, con, lst))
    return back(f"/lists/{lst['key']}#held", ok=ok)


def _after(request: Request, con: sqlite3.Connection, key: str, taken: set[str], held: set[str]) -> None:
    """What the songs a list now takes or holds start: their search or download, the playlists and hearts."""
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
    """The given songs that are on the list (taken or held)."""
    on = {r[0] for r in lists.last_read(con, key)}
    return [k for k in dict.fromkeys(songs) if k in on]


@router.post("/held/choose")
def choose(
    request: Request, con: DB, key: Annotated[str, Form()], choice: Annotated[str, Form()], songs: Songs
) -> Response:
    """Keep songs of a list, leave them out, or undo that (the list's rule decides again)."""
    lst = _list(request, con, key)
    if choice not in CHOICES:
        raise HTTPException(400, "Unknown choice.")
    chosen = _of_list(con, key, songs)
    takes.choose(con, key, chosen, CHOICES[choice], request.state.user.id)
    taken, held = takes.apply(con, key)
    _after(request, con, key, taken, held)
    if choice == "undo":
        ok = "Back to the playlist's rule."
    elif len(chosen) == 1:
        ok = "It comes in." if choice == "keep" else "It stays out."
    else:
        ok = f"{len(chosen)} songs {'come in' if choice == 'keep' else 'stay out'}."
    return _answer(request, con, lst, ok)


@router.post("/held/same")
def same(
    request: Request, con: DB, key: Annotated[str, Form()], song: Annotated[str, Form()], to: Annotated[str, Form()]
) -> Response:
    """The upload is a song the library has under other names: it plays that file, nothing is downloaded."""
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
    """Which songs a list takes; the songs it holds or takes now follow."""
    _list(request, con, key)
    if not takes.sorted_by_rule(key) or which not in takes.rules_of(key):
        raise HTTPException(400, "Unknown choice.")
    try:
        minutes = int(longest) if longest.strip() else None
    except ValueError:
        return back(f"/lists/{key}", error="The longest song is a number of minutes.")
    if minutes is not None and not 1 <= minutes <= LONGEST:
        return back(f"/lists/{key}", error=f"The longest song is 1 to {LONGEST} minutes. Leave it empty for no limit.")
    takes.set_rule(con, key, which, minutes)
    taken, held = takes.apply(con, key)
    _after(request, con, key, taken, held)
    if job := JOB.get(key.split(":", 1)[0]):  # (songs to judge for the new rule; an artist's are judged here)
        request.app.state.worker.trigger(job)
    return back(f"/lists/{key}", ok="Saved. The playlist follows it now.")


@router.get("/held/match", response_class=HTMLResponse)
def match(request: Request, con: DB, key: str, song: str, q: str = "") -> HTMLResponse:
    """Library songs a held upload may be, by the words typed (stats.find)."""
    lst = _list(request, con, key)
    found = stats.find(con, q, stats.scope(request.state.user), 8) if q.strip() else []
    found = [r for r in found if r["file"] and r["key"] != song]
    return page(request, "_held_match.html", lst=lst, song=song, found=found[:5], q=q)


@router.get("/held/play")
def play(request: Request, con: DB, key: Annotated[str, Query()], song: Annotated[str, Query()]) -> FileResponse:
    """A held song's library copy (one downloaded before the list held it), to hear before choosing."""
    _list(request, con, key)
    row = con.execute(
        "SELECT s.file FROM list_held h JOIN songs s ON s.key = h.song_key WHERE h.list_key = ? AND h.song_key = ?",
        (key, song),
    ).fetchone()
    tracks = request.app.state.settings.library_dir
    if row is None or not row["file"] or tracks is None or not (tracks / row["file"]).is_file():
        raise HTTPException(404, "That copy is gone. Reload the page.")
    return FileResponse(tracks / row["file"])
