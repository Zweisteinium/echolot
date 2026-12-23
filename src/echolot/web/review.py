"""Review page: probable matches (Please confirm) and kept rejects (Worth a look); the library job applies a
decision after an undo window (library/review). Also the Missing page's close-match actions.

The review permission covers downloads of the user's own songs; admins decide everyone's and may take back
(override) other users' decisions within 30 days."""

import functools
import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from echolot.library import catalog, filing, identity, review
from echolot.settings.sources import ConfigError
from echolot.web import stats
from echolot.web.common import DB, back, came_from, page

router = APIRouter(include_in_schema=False)
Field = Annotated[str, Form()]


def music_dir(request: Request) -> Path:
    library = request.app.state.settings.library_dir
    if not library:
        raise HTTPException(404, "No library is set up (ECHOLOT_LIBRARY_DIR).")
    return library.parent


def _own(request: Request, con: sqlite3.Connection, event_id: int) -> None:
    """403 unless an admin or the download is for one of the user's songs."""
    user = request.state.user
    if not user.admin and not review.theirs(con, user.id, event_id):
        raise HTTPException(403, "That download is for a song of another user.")


@router.get("/review", response_class=HTMLResponse)
def review_page(request: Request, con: DB) -> HTMLResponse:
    user = request.state.user
    found = review.items(con, music_dir(request), stats.scope(user))
    songs = {kind: review.groups(rows) for kind, rows in found.items()}
    others = review.by_others(con) if user.admin else []
    hidden = _hidden(music_dir(request), found) if user.admin else 0
    extra = {"others": others, "hidden": hidden, "labels": review.LABELS}
    return page(request, "review.html", nav="review", songs=songs, items=found, **extra)


def _hidden(music: Path, found: dict[str, list[review.Item]]) -> int:
    """Files in inbox/review no longer up for review (song found since, or far off in length)."""
    folder = music / "inbox" / "review"
    shown = {i.file for rows in found.values() for i in rows}
    return sum(1 for f in folder.rglob("*") if f.is_file() and f not in shown) if folder.is_dir() else 0


def _answer(
    request: Request, con: sqlite3.Connection, event_id: int, ok: str = "", error: str = "", name: str = ""
) -> Response:
    """htmx: the song's card as it is now ("" when nothing is left), an error by its download (keeping the
    typed close-match name); else a redirect."""
    if not request.headers.get("hx-request"):
        return back("/review", **({"error": error} if error else {"ok": ok}))
    g = review.find_group(con, music_dir(request), event_id)
    if g is None:
        return HTMLResponse("")
    return page(request, "_review_group.html", g=g, card_error=error, error_id=event_id, tried=name)


@router.post("/review/confirm-all")
def review_confirm_all(request: Request, con: DB) -> Response:
    """Perfect match for every download in Please confirm that has no decision yet."""
    user = request.state.user
    n = review.confirm_all(con, music_dir(request), stats.scope(user), user.id)
    songs = f"{n} song{'s' if n != 1 else ''}"
    return back("/review", ok=f"{songs} confirmed. Applied in a few minutes, Revert takes one back until then.")


@router.post("/review/{event_id}")
def review_decide(request: Request, con: DB, event_id: int, decision: Field, name: Field = "") -> Response:
    _own(request, con, event_id)
    try:
        item = review.decide(con, music_dir(request), event_id, decision, name, request.state.user.id)
    except ConfigError as e:
        return _answer(request, con, event_id, error=str(e), name=name)
    song, label = f"{item.event['artist']} – {item.event['title']}", review.LABELS[decision]
    return _answer(
        request, con, event_id, ok=f"{song}: {label}. Applied in a few minutes, Revert takes it back until then."
    )


@router.post("/review/{event_id}/discard-all")
def review_discard_all(request: Request, con: DB, event_id: int) -> Response:
    """No match for every undecided download of the song."""
    _own(request, con, event_id)
    try:
        g = review.discard_all(con, music_dir(request), event_id)
    except ConfigError as e:
        return _answer(request, con, event_id, error=str(e))
    song = f"{g.lead.event['artist']} – {g.lead.event['title']}"
    return _answer(request, con, event_id, ok=f"{song}: No match for all. Applied within a few minutes.")


@router.post("/review/{event_id}/revert")
def review_revert(request: Request, con: DB, event_id: int) -> Response:
    _own(request, con, event_id)
    try:
        item = review.revert(con, music_dir(request), event_id)
    except ConfigError as e:
        return _answer(request, con, event_id, error=str(e))
    song = f"{item.event['artist']} – {item.event['title']}"
    return _answer(request, con, event_id, ok=f"{song}: {item.label} taken back.")


@router.get("/review/{event_id}/audio")
def review_audio(request: Request, con: DB, event_id: int) -> FileResponse:
    _own(request, con, event_id)
    item = review.find(con, music_dir(request), event_id)
    if item is None:
        raise HTTPException(404, "Not up for review.")
    return FileResponse(item.file)


@router.get("/review/{event_id}/copy")
def review_copy(request: Request, con: DB, event_id: int) -> FileResponse:
    """The song's library copy a download would replace, to hear beside it."""
    _own(request, con, event_id)
    item = review.find(con, music_dir(request), event_id)
    copy = review.partner(con, item.event, music_dir(request)) if item is not None and item.kind == "kept" else None
    if copy is None:
        raise HTTPException(404, "That copy is gone. Reload the page.")
    return FileResponse(copy)


@router.get("/review/{event_id}/preview")
def review_preview(request: Request, con: DB, event_id: int) -> Response:
    """The release's 30 s preview a download was held against (review.Item.preview), to hear beside it."""
    _own(request, con, event_id)
    item = review.find(con, music_dir(request), event_id)
    preview = item.preview if item is not None else None
    try:
        clip = _clip(preview["isrc"], preview.get("clip") or "") if preview else None
    except LookupError:
        clip = None
    if not clip or not preview:
        raise HTTPException(404, "This song has no preview.")
    kind = "audio/mp4" if preview.get("clip") else "audio/mpeg"  # (Apple's are AAC)
    return Response(clip, media_type=kind, headers={"Cache-Control": "private, max-age=600"})


@functools.lru_cache(maxsize=16)
def _clip(isrc: str, address: str = "") -> bytes:
    """A preview, fetched once per process: Deezer's by the ISRC (its address expires; the audio does not), or
    Apple's at its `address`. None raises, so it is not kept: the next play asks again."""
    if clip := (identity.clip(address) if address else identity.preview(isrc)):
        return clip
    raise LookupError(isrc)


@router.post("/review/{event_id}/override")
def review_override(request: Request, con: DB, event_id: int) -> Response:
    paths = filing.Paths(music_dir(request))
    try:
        result = review.override(con, paths, event_id, request.state.user.name)
    except ConfigError as e:
        return back("/review", error=str(e))
    return back("/review", ok=f"Taken back: {result}.")


@router.post("/songs/{key:path}/search")
def close_search(request: Request, con: DB, key: str) -> Response:
    """Search a close-matched song again for the perfect match (the close match stays)."""
    user, missing = request.state.user, came_from(request, "/missing").href  # (Missing as it was: list, filter)
    if not user.admin and key not in review.songs_of(con, user.id):
        raise HTTPException(403, "That song is on another user's playlists.")
    song = con.execute("SELECT artist, title FROM songs WHERE key = ? AND close_match", (key,)).fetchone()
    if song is None:
        return back(missing, error="That song is not linked to a close match.")
    review.search_again(con, key)
    catalog.match_songs(con)
    return back(missing, ok=f"{song['artist']} – {song['title']}: searching again for the song itself.")


@router.post("/songs/{key:path}/close-remove")
def close_remove(request: Request, con: DB, key: str) -> Response:
    """Remove a song's close match (kept 30 days in inbox/replaced) and search the song again."""
    user, missing = request.state.user, came_from(request, "/missing").href
    if not user.admin and key not in review.songs_of(con, user.id):
        raise HTTPException(403, "That song is on another user's playlists.")
    try:
        gone = review.remove_close(con, filing.Paths(music_dir(request)), key)
    except ConfigError as e:
        return back(missing, error=str(e))
    catalog.match_songs(con)
    return back(missing, ok=f"{gone} removed, kept 30 days in inbox/replaced. The song is searched again.")
