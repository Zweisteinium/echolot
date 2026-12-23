"""Recorder apps (Mitschnitt, library/recording): connecting a device, the Record dialog and session panel,
and the device API under /api/recorder (device token; /export takes the user's login instead).

A device long-polls for work, records each song it is handed and uploads it into exactly that song (the
upload dialog's checks, filed if better), or reports why it could not (result).
"""

import asyncio
import json
import sqlite3
import urllib.parse
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from echolot import __version__, db
from echolot.library import filing, recording, review, spotify_links, upload
from echolot.settings import auth, options, sources
from echolot.web import pages, stats
from echolot.web.common import DB, back, page

router = APIRouter(include_in_schema=False)
api = APIRouter(prefix="/api/recorder", tags=["recorder"])
REDIRECT = "mitschnitt://"  # the app's link scheme; the approval page sends the code there
POLL_STEP = 1.0  # s between looks for work during a long poll
MAX_WAIT = 30


# ---------------------------------------------------------------- connecting a device (browser)


@router.get("/recorders/connect", response_class=HTMLResponse)
def connect_page(
    request: Request, name: str = "", app: str = "", challenge: str = "", state: str = "", redirect: str = ""
) -> HTMLResponse:
    """The approval page for a device's connection request."""
    if not redirect.startswith(REDIRECT) or not challenge:
        raise HTTPException(400, "This link does not come from Mitschnitt. Start connecting in the app.")
    ask = {"name": recording._name(name), "app": app[:80], "challenge": challenge, "state": state, "redirect": redirect}
    return page(request, "recorders_connect.html", nav="account", ask=ask, step="ask")


@router.post("/recorders/connect", response_class=HTMLResponse)
def connect_answer(
    request: Request,
    con: DB,
    name: Annotated[str, Form()],
    challenge: Annotated[str, Form()],
    redirect: Annotated[str, Form()],
    state: Annotated[str, Form()] = "",
    app: Annotated[str, Form()] = "",
    decision: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Approved: a code for the app, sent by its link and shown (in case the link does not open it)."""
    if not redirect.startswith(REDIRECT):
        raise HTTPException(400, "This link does not come from Mitschnitt.")
    if decision != "connect":
        target = _with(redirect, error="cancelled", state=state)
        return page(request, "recorders_connect.html", nav="account", step="cancelled", target=target)
    try:
        code = recording.approve(con, request.state.user.id, name, app, challenge)
    except recording.RecordingError as e:
        raise HTTPException(400, str(e)) from e
    target = _with(redirect, code=code, state=state)
    return page(request, "recorders_connect.html", nav="account", step="done", target=target, code=code, name=name)


def _with(url: str, **query: str) -> str:
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(query)


@router.post("/recorders/{recorder_id}/rename")
def device_rename(request: Request, con: DB, recorder_id: int, name: Annotated[str, Form()]) -> RedirectResponse:
    try:
        recording.rename(con, request.state.user.id, recorder_id, name)
    except recording.RecordingError as e:
        return back("/account#recorders", error=str(e))
    return back("/account#recorders", ok="Device renamed.")


@router.post("/recorders/{recorder_id}/disconnect")
def device_disconnect(request: Request, con: DB, recorder_id: int) -> RedirectResponse:
    try:
        recording.device(con, request.state.user.id, recorder_id)
    except recording.RecordingError as e:
        return back("/account#recorders", error=str(e))
    recording.disconnect(con, recorder_id)
    return back("/account#recorders", ok="Device disconnected. It can no longer record for you.")


# ---------------------------------------------------------------- recording (browser)


@router.get("/recordings/new", response_class=HTMLResponse)
def record_dialog(request: Request, con: DB) -> HTMLResponse:
    """The Record dialog for one Spotify list (?list=) or all of the user's (everyone's in the Everyone view)."""
    key = request.query_params.get("list") or None
    return _dialog(request, con, key, not key and request.state.user.everyone)


@router.post("/recordings/again", response_class=HTMLResponse)
def record_again(
    request: Request, con: DB, list_key: Annotated[str, Form(alias="list")] = "", lists: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """Offer the songs of the Record dialog's choice that played as another song lately for recording again
    (Spotify's app at times plays the wrong one); the dialog anew."""
    _list(request, con, list_key or None)
    everyone = _everyone(request, list_key, lists)
    songs = recording.played_other(con, request.state.user.id, list_key or None, everyone)
    recording.offer_again(con, request.state.user.id, [s["key"] for s in songs])
    n = len(songs)
    note = f"{n} song{'s' if n != 1 else ''} offered for recording again."
    return _dialog(request, con, list_key or None, everyone, note)


NOT_RECORDABLE = "Not one of your playlists with songs on Spotify."
EVERYONE = "everyone"  # the Record dialog's lists=: all lists are everyone's (an admin's, in the Everyone view)


def _everyone(request: Request, key: str | None, lists: str) -> bool:
    """A choice of all lists (no list `key`) covers everyone's: what an admin's dialog said (lists=everyone)."""
    return not key and lists == EVERYONE and request.state.user.admin


def _list(request: Request, con: sqlite3.Connection, key: str | None) -> sqlite3.Row | None:
    """The list of a Record dialog (None: all the user's lists); 404 if it is not one of theirs with songs
    Spotify plays (recording.recordable)."""
    lst = stats.get_list(con, key, stats.scope(request.state.user)) if key else None
    if key and (lst is None or not recording.recordable(con, [key])):
        raise HTTPException(404, NOT_RECORDABLE)
    return lst


def _dialog(request: Request, con: sqlite3.Connection, key: str | None, everyone: bool, note: str = "") -> HTMLResponse:
    user = request.state.user
    lst = _list(request, con, key)
    (tracks, left_out), played_other = recording.dialog(con, user.id, key, everyone)
    return page(
        request,
        "_record_dialog.html",
        lst=lst,
        everyone=everyone,
        choices=recording.choices(tracks),
        left_out=left_out,
        played_other=played_other,
        skip_days=recording.SKIP_DAYS,
        note=note,
        devices=recording.devices(con, user.id),
        base=_base(request),
    )


@router.post("/recordings")
def record_start(
    request: Request,
    con: DB,
    recorder: Annotated[int, Form()],
    below: Annotated[str, Form()],
    list_key: Annotated[str, Form(alias="list")] = "",
    lists: Annotated[str, Form()] = "",
) -> Response:
    """A new session, shown on the Quality page (or the list's). From the dialog (htmx) without a page load: its
    panel takes the place of the page's, the dialog closes (recording-started), and a failure is a toast while
    the dialog stays; the Sync page, which has no panel, goes on to the Quality page."""
    user, htmx = request.state.user, request.headers.get("HX-Request") == "true"
    where = f"/lists/{list_key}" if list_key else "/quality"
    lst = stats.get_list(con, list_key, stats.scope(user)) if list_key else None
    if list_key and (lst is None or not recording.recordable(con, [list_key])):
        if htmx:
            raise HTTPException(404, NOT_RECORDABLE)
        return back("/quality", error=NOT_RECORDABLE)
    try:
        old = recording.active(con, recording.device(con, user.id, recorder)["id"])
        recording.start(con, user.id, recorder, list_key or None, below, _everyone(request, list_key, lists))
    except recording.RecordingError as e:
        if htmx:
            raise HTTPException(409, str(e)) from e
        return back(where, error=str(e))
    note = f"The device's previous session ({old['title']}) was stopped." if old else ""
    done = back(where, ok=note) if note else back(where)
    shown = urllib.parse.unquote(urllib.parse.urlsplit(request.headers.get("HX-Current-URL", "")).path)
    if not htmx or shown != where:
        return Response(headers={"HX-Redirect": done.headers["location"]}) if htmx else done
    response = _panel(request, con, list_key or None)
    response.headers.update({"HX-Retarget": "#recording", "HX-Reswap": "outerHTML"})
    response.headers["HX-Trigger"] = json.dumps({"recording-started": note})
    return response


@router.post("/songs/{key:path}/spotify-again", response_class=HTMLResponse)
def song_spotify_again(request: Request, con: DB, key: str) -> HTMLResponse:
    """Offer a song Spotify had nothing better of for recording again."""
    if not request.state.user.admin and key not in review.songs_of(con, request.state.user.id):
        raise HTTPException(403, "That song is on another user's playlists.")
    recording.unblock(con, key)
    if request.query_params.get("panel"):  # (asked in the song panel: it shows the song anew)
        return pages.song_panel(request, con, key, "spotify")
    return HTMLResponse("")


@router.get("/recordings/panel", response_class=HTMLResponse)
def record_panel(request: Request, con: DB) -> HTMLResponse:
    """The latest session's panel, for a list page (?list=) or the Quality page."""
    return _panel(request, con, request.query_params.get("list"))


@router.post("/recordings/{session_id}/{action}", response_class=HTMLResponse)
def record_control(request: Request, con: DB, session_id: int, action: str) -> HTMLResponse:
    if action not in ("pause", "resume", "stop", "dismiss"):
        raise HTTPException(404, "No such action.")
    try:
        s = recording.session_of(con, request.state.user.id, session_id)
        recording.control(con, session_id, action)
    except recording.RecordingError as e:
        raise HTTPException(404, str(e)) from e
    return _panel(request, con, request.query_params.get("list", s["list_key"] or ""))


def _panel(request: Request, con: sqlite3.Connection, list_key: str | None) -> HTMLResponse:
    """`list_key`: a list page's; empty: any of the user's sessions."""
    s = recording.latest(con, request.state.user.id, list_key or None)
    session = recording.summary(con, s["id"]) if s else None
    device = None
    if s:
        device = next((d for d in recording.devices(con, request.state.user.id) if d["id"] == s["recorder_id"]), None)
    clock = recording.clock(device) if device else None
    return page(request, "_recording.html", session=session, device=device, clock=clock, list_key=list_key or "")


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


# ---------------------------------------------------------------- the device's API


def _token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


def device_of(request: Request, con: DB) -> sqlite3.Row:
    """The request's device (401 without a valid token; 403 when its user may no longer upload)."""
    row = recording.by_token(con, _token(request))
    if row is None:
        raise HTTPException(401, "Unknown or revoked token. Connect the device again.")
    user = auth.get_user(con, row["user_name"])
    if user is None or not user.can("upload"):
        raise HTTPException(403, "This device's user may no longer upload files.")
    return row


Device = Annotated[sqlite3.Row, Depends(device_of)]


class Connect(BaseModel):
    code: str
    verifier: str
    name: str = ""
    app: str = ""
    platform: str = ""


@api.post("/connect")
def api_connect(con: DB, body: Connect) -> dict[str, Any]:
    """Trade an approved connection's code (and the verifier its challenge was made of) for the device's token."""
    try:
        token, row = recording.exchange(con, body.code, body.verifier, body.name, body.app)
    except recording.RecordingError as e:
        raise HTTPException(400, str(e)) from e
    user = con.execute("SELECT name FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    return {
        "token": token,
        "recorder": {"id": row["id"], "name": row["name"]},
        "user": user["name"],
        "echolot": __version__,
    }


class Poll(BaseModel):
    state: str = "idle"
    detail: str = ""  # while recording: "Feel It 1:12 / 3:45"
    spotify: str = ""
    app: str = ""
    item: int | None = None
    fresh: bool = False  # first poll after a (re)start: what it was recording is released


@api.post("/poll")
async def api_poll(request: Request, device: Device, body: Poll, wait: float = 25) -> dict[str, Any]:
    """The device's heartbeat and its request for work: a song when it is idle and its session has one (at
    once, or within `wait` seconds), else none."""
    path, rid = request.app.state.settings.db_path, device["id"]
    wait = min(max(wait, 0), MAX_WAIT)
    if body.fresh:
        con = db.connect(path)
        try:
            recording.fresh(con, rid)
        finally:
            con.close()

    def look() -> tuple[dict | None, dict | None]:
        con = db.connect(path)
        try:
            recording.seen(con, rid, body.state, body.detail, body.spotify, body.app)
            item = recording.hand_out(con, rid) if body.state == "idle" else None
            s = recording.active(con, rid) or recording.latest(con, device["user_id"])
            return item, (recording.summary(con, s["id"]) if s and s["recorder_id"] == rid else None)
        finally:
            con.close()

    loop = asyncio.get_running_loop()
    end = loop.time() + wait
    while True:
        item, session = await run_in_threadpool(look)
        if item is not None or loop.time() >= end or await request.is_disconnected():
            return {"item": item, "session": session}
        await asyncio.sleep(POLL_STEP)


@api.post("/items/{item_id}/file")
def api_file(
    request: Request,
    con: DB,
    device: Device,
    item_id: int,
    file: Annotated[UploadFile, File()],
    note: Annotated[str, Form()] = "",
    stream: Annotated[str, Form()] = "",
) -> dict[str, Any]:
    """A recording of a song handed out: checked as the upload dialog checks a file, filed into exactly that
    song when it is the song and better than the library's copy. A song answered for already answers the same;
    one whose lease ran out still comes in unless it was handed out again (recording.open_for). `note`: the
    device's word on the recording (kept with the result); `stream`: lossless or lossy, as the device heard
    Spotify's stream (a lossy one is uploaded too: better than no song). A recording that is not genuine
    lossless, or no better than the library's copy, means Spotify has nothing better of the song
    (recording.answer). One of the lossless stream made from a lossy file is judged as any fake FLAC is: by its
    source (a re-release can be worse than the copy). The answer's `recording`: its tier and lossy source as
    Echolot's lossy checks judge it (the spectrum check and lossprint: "MP3 ~288 kbps"), for the device to show."""
    try:
        item = recording.item_of(con, device["id"], item_id)
    except recording.RecordingError as e:
        raise HTTPException(404, str(e)) from e
    if item["state"] == "done":
        if item["result"] in recording.UPLOADED:
            return _answer(con, item, item["result"], item["detail"] or "")
        raise HTTPException(409, f"This song was answered for already ({item['result']}).")
    if not recording.open_for(item):
        raise HTTPException(409, "This song is not the device's any more (handed out again, or the session ended).")
    library = request.app.state.settings.library_dir
    if library is None:
        raise HTTPException(409, "No library is set up (ECHOLOT_LIBRARY_DIR).")
    paths = filing.Paths(library.parent)
    result, detail, tier, source = _check_and_file(request, con, item, file, paths)
    detail = f"{detail} · {note.strip()}" if note.strip() else detail
    recording.answer(con, item, result, detail, tier, stream.strip().lower())
    return _answer(con, item, result, detail) | {"recording": {"tier": tier, "source": source}}


def _check_and_file(
    request: Request, con: sqlite3.Connection, item: sqlite3.Row, file: UploadFile, paths: filing.Paths
) -> tuple[str, str, str, str]:
    """(result, detail, tier, lossy source): rejected (not audio, or another recording than the release's or,
    when Spotify plays another release, than the library's copy: upload.recorded_different; one of a missing
    song kept for Review when that release has its title and length: recording.alike), not_better, or filed
    (on a probable match, for Review, when Spotify plays another release and nothing tells)."""
    lists = None if item["list_key"] or item["everyone"] else item["user_id"]  # (a list's: whoever follows it)
    song = next(iter(stats.upload_songs(con, lists, item["song_key"])), None)
    if song is None:
        return "rejected", "the song is no longer in the lists you record", "", ""
    batch = upload.start(paths)
    try:
        keep_hires = options.get(con, options.Files).keep_hires
        f = upload.add(paths, batch, file.filename or "recording.flac", file.file, keep_hires)
        if f.error:
            return "rejected", f"not audio: {f.error}", "", ""
        tier = f.tier
        # a song from elsewhere: the track Spotify plays it as, found by names or ISRC (its preview, when the
        # song has no ISRC of its own); like a relink that may be another recording, your copy counts too
        link = spotify_links.get(con, item["song_key"])
        ref = {**dict(song), "isrc": link["isrc"]} if link and not song["isrc"] else song
        fit = upload.fit(con, f, ref, paths.tracks)
        plays = recording.unsure(con, item["song_key"], item["uri"] or "")
        listed = recording.as_listed(con, item["song_key"], item["uri"] or "")
        why, note = upload.recorded_different(fit, listed, bool(plays) or link is not None)
        plays = plays or (f"{link['artist']} – {link['title']}" if link else "")
        if why:  # blocked until Try again
            detail = f"{recording.DIFFERENT}: {why}" + (f" (Spotify plays it as {plays})" if plays else "")
            recording.block(con, item["song_key"], item["uri"], "other", detail)
            # a missing song Spotify plays as a release with its title and length: you decide (Worth a look)
            alike = recording.alike(con, item["song_key"], item["uri"] or "") if upload.needs(song) else ""
            if alike and upload.keep_for_review(con, paths, f, song, alike, detail, "mitschnitt"):
                detail += ", waits in Review"
            return "rejected", detail, tier, f.source
        copy = upload.compare(paths, f, song)
        if copy is not None and not copy.better:
            return "not_better", copy.why, tier, f.source
        # Spotify plays another release that may be another recording (or a song from elsewhere as the track found
        # for it), and no copy or preview tells: you do
        doubt = bool(plays) and upload.needs(song) and not upload.heard_same(fit)
        unsure = recording.found(link["how"]) if link else recording.DOUBT
        lines = upload.import_files(
            con,
            paths,
            request.app.state.vault,
            batch,
            {f.n: song["key"]},
            source="mitschnitt",
            data=request.app.state.settings.data_dir,
            review={f.n: (plays.replace(" – ", " - ", 1), unsure)} if doubt else None,  # 'Artist - Title'
        )
        line, key = lines[0] if lines else ("not imported", None)
        if key is None:
            return "rejected", line, tier, f.source
        # filing may still find the library's copy better (import_files' line says so)
        line = f"{line} ({note})" if note else line
        line = f"{line}, waits in Review (Spotify plays it as {plays})" if doubt else line
        return ("not_better" if "has a better copy" in line else "filed"), line, tier, f.source
    finally:
        upload.cancel(paths, batch)


def _answer(con: sqlite3.Connection, item: sqlite3.Row, result: str, detail: str) -> dict[str, Any]:
    quality = con.execute(
        "SELECT f.quality FROM songs s LEFT JOIN files f ON f.path = s.file WHERE s.key = ?", (item["song_key"],)
    ).fetchone()
    session = recording.summary(con, item["recording_id"])
    return {"result": result, "detail": detail, "quality": quality[0] if quality else None, "session": session}


class Result(BaseModel):
    result: str = Field(pattern="^(lossy_only|wrong_song|skipped|took_over|stalled|failed)$")
    detail: str = ""


@api.post("/items/{item_id}/result")
def api_result(con: DB, device: Device, item_id: int, body: Result) -> dict[str, Any]:
    """A song the device could not record, and why (see library/recording.answer)."""
    try:
        item = recording.item_of(con, device["id"], item_id)
    except recording.RecordingError as e:
        raise HTTPException(404, str(e)) from e
    if not recording.open_for(item):
        raise HTTPException(409, "This song is not the device's any more (handed out again, or answered for).")
    recording.answer(con, item, body.result, body.detail)
    return {"session": recording.summary(con, item["recording_id"])}


class Control(BaseModel):
    action: str = Field(pattern="^(pause|resume|stop)$")


@api.post("/session")
def api_session(con: DB, device: Device, body: Control) -> dict[str, Any]:
    """Pause, resume or stop the device's session (its card's buttons)."""
    s = recording.active(con, device["id"])
    if s is None:
        raise HTTPException(404, "No session on this device.")
    recording.control(con, s["id"], body.action)
    return {"session": recording.summary(con, s["id"])}


@api.get("/me")
def api_me(con: DB, device: Device) -> dict[str, Any]:
    s = recording.active(con, device["id"])
    session = recording.summary(con, s["id"]) if s else None
    out = {"recorder": {"id": device["id"], "name": device["name"]}, "user": device["user_name"]}
    return out | {"echolot": __version__, "session": session}


@api.delete("/me")
def api_disconnect(con: DB, device: Device) -> Response:
    recording.disconnect(con, device["id"])
    return Response(status_code=204)


@api.get("/export")
def api_export(request: Request, con: DB, below: str = "lossless") -> Response:
    """The songs of a choice as a file, for a recorder without a connection (the user's login or API token)."""
    user = request.state.user
    key = request.query_params.get("list") or None
    lst = stats.get_list(con, key, stats.scope(user)) if key else None
    if key and (lst is None or not recording.recordable(con, [key])):
        raise HTTPException(404, NOT_RECORDABLE)
    try:
        everyone = _everyone(request, key, request.query_params.get("lists", ""))
        data = recording.export(con, user.id, user.name, _base(request), key, below, everyone)
    except recording.RecordingError as e:
        raise HTTPException(400, str(e)) from e
    title = sources.slug(data["title"])[:60] or "songs"  # (a header holds no "ü" or "ソ")
    name = f"echolot-{title}.json"
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return JSONResponse(data, headers=headers)
