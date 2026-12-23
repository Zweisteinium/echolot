"""Upload dialog: files for missing songs or better copies, checked one by one, imported on confirm
(library/upload). A file that is none of the user's songs is looked for as a release (upload.release):
found, it can be imported as that song into their library. Upload permission, for the songs the
user sees."""

import contextlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from echolot.library import filing, origin, recording, recordings, review, rules, upload
from echolot.services import catalogs
from echolot.settings import options
from echolot.settings.sources import ConfigError
from echolot.web import pages, stats, wishes
from echolot.web.common import DB, page

router = APIRouter(include_in_schema=False)
WISH = "wish:"  # a file's song in the dialog that is a release on none of the user's lists: wish:<its id>


def _paths(request: Request) -> filing.Paths:
    library = request.app.state.settings.library_dir
    if library is None:
        raise HTTPException(409, "No library is set up (ECHOLOT_LIBRARY_DIR).")
    return filing.Paths(library.parent)


def _songs(request: Request, con: DB) -> dict[str, object]:
    return {s["key"]: s for s in stats.upload_songs(con, stats.scope(request.state.user))}


def _song(request: Request, con: DB, key: str) -> object | None:
    if not key:
        return None
    found = stats.upload_songs(con, stats.scope(request.state.user), key)
    return found[0] if found else None


def _batch(request: Request, batch: str) -> list[upload.File]:
    try:
        found = upload.files(_paths(request), batch)
    except ValueError:
        found = []
    if not found:
        raise HTTPException(404, "That upload is gone: imported, cancelled or older than a day.")
    return found


RESULTS = 10  # Deezer results the release check looks through


@dataclass
class Found:
    """The release check of a file (upload.release) for the dialog: what it found (None: nothing), the id its
    release is kept by to be wished (wishes.keep), why it could not look (failed) and the library file with
    the same audio (have)."""

    release: upload.Release | None = None
    sid: str = ""
    failed: str = ""
    have: str = ""
    mine: Any = None  # the user's song the release is (yours), when it is one
    isrc: str | None = None  # the release's, when it is the file's recording


def yours(found: Found, songs: dict[str, Any]) -> Any:
    """The user's song (of `songs`) the release found is: by its ISRC (another release of the recording, other
    names: "Kissing Disease – Rausch" is your "para//e/ – Rausch"), else by its names and length
    (upload.guess); None when it is none of them (or the audio was not compared)."""
    if found.release is None or found.release.verdict != "released":
        return None
    same = [s for s in songs.values() if found.isrc and recordings.isrc_key(s["isrc"]) == found.isrc]
    if same:
        return max(same, key=upload.needs)
    r = found.release.result
    probe = upload.File(0, f"{r.artist} - {r.title}", artist=r.artist, title=r.title, seconds=r.seconds)
    key = upload.guess(probe, list(songs.values()))
    return songs.get(key or "")


def find_release(
    con: sqlite3.Connection, paths: filing.Paths, f: upload.File, artist: str, title: str, loose: bool = False
) -> Found:
    """Look for the file as a release by these names (a Deezer search or two: `loose`, upload.release; a preview
    or three); `loose` (the unreleased dialog: its own check of the library, unreleased.twins) without have."""
    out = Found(have="" if loose else upload.have_as(con, paths, f, title))
    try:
        out.release = upload.release(f, artist, title, lambda q: catalogs.deezer(q, RESULTS), loose)
    except catalogs.CatalogError as e:
        out.failed = f"The release check could not ask Deezer ({e}). Check again later."
        return out
    if out.release is not None:
        out.isrc = _isrc(out.release) if out.release.verdict == "released" else None
        now = datetime.now().isoformat(timespec="seconds")
        out.sid = wishes.keep(con, out.release.result, now, out.isrc)[0]
        con.commit()
    return out


def _isrc(found: upload.Release) -> str | None:
    """The release's ISRC, from Deezer (its track's page); '' when it has none, None when Deezer did not say."""
    url = next((h.url for h in found.result.sources if h.source == "deezer" and h.url), "")
    track = url.rstrip("/").rsplit("/", 1)[-1]
    if not track.isdigit():
        return None
    try:
        return (catalogs.track(track).get("isrc") or "").upper()
    except catalogs.CatalogError:
        return None


def wish_files(request: Request, con: sqlite3.Connection, wished: dict[int, str]) -> tuple[dict[int, str], list]:
    """The files to import as released songs (n -> the id their release is kept by): each release wished by the
    user (into their downloads, not searched: its file is here), then (n -> song key) for import_files;
    a release two files are gets the first one (a line for each other)."""
    user, chosen, lines, seen = request.state.user, {}, [], {}
    for n, sid in sorted(wished.items()):
        if (song := wishes.song(con, sid)) is None:
            raise HTTPException(404, "Echolot no longer knows that release. Check the file again.")
        if sid in seen:
            lines.append((f"{song['artist']} – {song['title']}: not imported twice (file {seen[sid]} is it)", None))
            continue
        seen[sid] = n
        wishes.like(con, user, sid, song, True, "by an upload")
        chosen[n] = wishes.song_key(sid)
    if chosen:
        wishes.store(con, user)
    return chosen, lines


def plays_as(con: sqlite3.Connection, key: str) -> dict | None:
    """The release Spotify plays a song as, when it relinks it (recording.plays_as); None otherwise."""
    row = con.execute("SELECT state, detail, plays FROM availability WHERE song_key = ?", (key,)).fetchone()
    return recording.plays_as(row) if row else None


def close_name(con: sqlite3.Connection, f: upload.File, song: Any) -> str:
    """The name a file filed as a close match gets unless edited, 'Artist - Title': the release Spotify plays the
    song as, when it relinks it to another artist's or title; else the file's tags or name when they name
    another song than this one; '' when nothing does (you name it)."""
    plays = plays_as(con, song["key"])
    own = (rules.fold(song["artist"]), rules.fold(song["title"]))
    if plays and (rules.fold(plays["artist"]), rules.fold(plays["title"])) != own:
        return f"{plays['artist']} - {plays['title']}"
    if f.artist and f.title and (rules.fold(f.artist), rules.fold(f.title)) != own:
        return f"{f.artist} - {f.title}"
    guess = review.close_guess(f.name.rsplit(".", 1)[0], [song["artist"]])
    return guess if rules.fold(guess) != rules.fold(f"{song['artist']} - {song['title']}") else ""


@router.get("/missing/upload", response_class=HTMLResponse)
def upload_form(request: Request, con: DB, song: str = "") -> HTMLResponse:
    """The dialog with a new batch, for one song (`song`) or any of the user's."""
    batch = upload.start(_paths(request))
    return page(request, "_upload.html", step="pick", batch=batch, song=_song(request, con, song))


@router.post("/missing/upload/{batch}/file", response_class=HTMLResponse)
def upload_file(
    request: Request, con: DB, batch: str, file: Annotated[UploadFile, File()], song: Annotated[str, Form()] = ""
) -> HTMLResponse:
    """Save and check one file; its song: by Spotify/ISRC tag, else the one asked for, else guessed from tags
    or name, else the release its names and audio are (one of the user's songs after all, or one to wish).
    Answers its dialog row."""
    keep_hires = options.get(con, options.Files).keep_hires
    try:
        f = upload.add(_paths(request), batch, file.filename or "", file.file, keep_hires)
    except ValueError as e:
        raise HTTPException(404, "That upload is gone: imported, cancelled or older than a day.") from e
    songs = _songs(request, con)
    key = upload.tagged(con, f, songs) or (song if song in songs else upload.guess(f, list(songs.values())))
    match = songs.get(key or "") if not f.error else None
    paths = _paths(request)
    found = find_release(con, paths, f, *upload.names(f)) if match is None and not f.error else None
    if found and (mine := yours(found, songs)) is not None:  # one of your songs, named otherwise
        match, found = mine, None
    copy = upload.compare(paths, f, match) if match else None  # better than the library's copy?
    fit = upload.fit(con, f, match, paths.tracks)
    go = upload.importable(f, match, copy, fit)
    different = upload.sounds_different(fit)
    labels = upload.found_labels(f, found.release, found.have, found.failed) if found else []
    likely, froms = origin.choices(con, match["key"] if match else "") if match or found else ("", [])
    return page(
        request,
        "_upload_row.html",
        f=f,
        song=match,
        labels=labels or upload.labels(f, match, fit, copy),
        checks=upload.release_checks(found.release) if found and found.release else upload.checks(fit, match),
        go=go,
        different=different,
        found=found,
        likely=likely,
        froms=froms,
        close=close_name(con, f, match) if match and upload.needs(match) and not f.error else None,
        plays=plays_as(con, match["key"]) if match else None,
    )


@router.post("/missing/upload/{batch}/import", response_class=HTMLResponse)
async def upload_import(request: Request, con: DB, batch: str) -> HTMLResponse:
    """File every file with a song (song_<n>); remove_<n>: drop its close match; from_<n>: its origin."""
    form = await request.form()
    songs = _songs(request, con)
    _batch(request, batch)
    chosen, remove = {}, {int(n[7:]) for n in form if n.startswith("remove_") and n[7:].isdecimal()}
    froms = {
        int(n[5:]): str(v) for n, v in form.items() if n.startswith("from_") and n[5:].isdecimal() and v in origin.KINDS
    }
    wished: dict[int, str] = {}  # released songs on none of the user's lists (n -> the release's id)
    for name, value in form.multi_items():
        if name.startswith("song_") and name[5:].isdecimal() and isinstance(value, str) and value:
            if value.startswith(WISH):
                wished[int(name[5:])] = value.removeprefix(WISH)
            elif value not in songs:
                raise HTTPException(403, "That song is not one of your missing songs.")
            else:
                chosen[int(name[5:])] = value
    if not chosen and not wished:
        upload.cancel(_paths(request), batch)
        return page(request, "_upload.html", step="done", results=[], imported=[], none=True)
    close = _close_names(request, con, form, chosen, songs, batch)  # (before anything is filed)
    as_wished, results = await run_in_threadpool(wish_files, request, con, wished)
    chosen |= as_wished
    vault = request.app.state.vault  # filing asks Spotify for the cover
    results += await run_in_threadpool(
        upload.import_files,
        con,
        _paths(request),
        vault,
        batch,
        chosen,
        remove,
        origins=froms,
        data=request.app.state.settings.data_dir,
        close=close,
    )
    imported = [key for _, key in results if key]  # the page takes these off Missing
    if as_wished:
        request.app.state.worker.trigger("library")  # (its playlists)
    # the sidebar's counts as they are now (not cache.get: it holds the ones from before until this request ends)
    counts = await run_in_threadpool(pages.library_tabs, con, stats.scope(request.state.user))
    lines = [line for line, _ in results]
    return page(request, "_upload.html", step="done", results=lines, imported=imported, counts=counts)


def _close_names(
    request: Request, con: sqlite3.Connection, form: Any, chosen: dict[int, str], songs: dict[str, Any], batch: str
) -> dict[int, tuple[str, str]]:
    """The files to file as close matches (close_<n>: the name), checked as Review checks a Close match's name
    (review.close_target) before anything is filed: a 409 keeps the dialog open to change it."""
    by_n = {f.n: f for f in _batch(request, batch)}
    out = {}
    for name, value in form.multi_items():
        n = int(name[6:]) if name.startswith("close_") and name[6:].isdecimal() else None
        if n is None or n not in chosen or not isinstance(value, str) or n not in by_n:
            continue
        song = songs[chosen[n]]
        if not upload.needs(song):
            raise HTTPException(409, f"{song['artist']} – {song['title']} has its own copy: no close match for it.")
        try:
            own = by_n[n].path or _paths(request).music
            out[n] = review.close_target(con, _paths(request).music, value, song["artist"], own)
        except ConfigError as e:
            raise HTTPException(409, f"{song['artist']} – {song['title']}: {e}") from e
    return out


@router.post("/songs/{key:path}/origin-again", response_class=HTMLResponse)
def song_origin_again(request: Request, con: DB, key: str) -> HTMLResponse:
    """Drop the "artist's own release" mark, so a better copy is searched again."""
    if not request.state.user.admin and key not in review.songs_of(con, request.state.user.id):
        raise HTTPException(403, "That song is on another user's playlists.")
    origin.forget(con, key)
    if request.query_params.get("panel"):  # (asked in the song panel: it shows the song anew)
        return pages.song_panel(request, con, key, "spotify")
    return HTMLResponse("")


@router.post("/missing/upload/{batch}/cancel")
def upload_cancel(request: Request, batch: str) -> Response:
    with contextlib.suppress(ValueError):  # no such batch
        upload.cancel(_paths(request), batch)
    return HTMLResponse("")
