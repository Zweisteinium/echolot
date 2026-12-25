"""The player: the library's songs in the browser. A list's songs in its order, or one song, as a queue for
static/player.js (it builds the addresses), with each song's file (Range requests seek in it), its embedded picture
(else the one the pages show of it), how loud it is along its length (the waveform) and, where an audio model has
heard the song, what it heard (the feel file)."""

import asyncio
import contextlib
import functools
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from echolot.library import audio, existing, loudness, lyrics, sense, transcode
from echolot.services import autoeq
from echolot.web import cache, listening, pictures, stats, stream, wishes
from echolot.web.common import DB
from echolot.web.format import credit

router = APIRouter(include_in_schema=False)
MEDIA = {".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".opus": "audio/ogg", ".ogg": "audio/ogg"}
PICTURES = ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"))
FLAC = {"lossless": "FLAC", "fake": "Fake FLAC"}  # a file's quality as the stage names it (a lossy one: its bitrate)
Size = Literal["row", "tile", "large"]  # pictures.SIZES
KEPT = {"Cache-Control": "private, max-age=86400"}  # a picture, by its file's address
LENT = {"Cache-Control": "private, max-age=3600"}  # the pages' picture, until the file has its own (covers)
SAVED = {"Cache-Control": "private, max-age=31536000, immutable"}  # a file by its address with its version (`v`)
BRIEF = {"Cache-Control": "private, max-age=600"}
NO_PHONES = "The headphone list is not available right now. Try again later."


def _entry(s: sqlite3.Row) -> dict[str, Any]:
    """A song as the player takes it. `v` changes with the file, so another copy is another address, and so is
    the same file once changed (its cover replaced, as the library's scan sees it). credit: its artists as the
    player bar shows them (format.credit: text, and 1 for a name that leads to their page)."""
    lossy = f"{s['kbps']} kbps" if s["kbps"] else "Lossy"
    names = {"key": s["key"], "artist": s["artist"], "title": s["title"], "length": s["length"] or 0}
    credited = credit(s["artist"], dict(s).get("artists"))  # (Search's songs come without)
    names["credit"] = [[text, int(name)] for text, name in credited]
    return names | {"quality": FLAC.get(s["quality"], lossy), "v": pictures.version(s)}


def _entries(request: Request, con: sqlite3.Connection, rows: list) -> list[dict[str, Any]]:
    """The songs as the player takes them, each with whether the user gave it a heart in Navidrome (liked), where
    Navidrome has answered (web/listening; without, the player asks for the song that plays). One song (a song's
    menu asks) is looked up alone then. lufs: how loud its file is, once measured (library/loudness)."""
    liked = listening.liked_files(request, con)
    if liked is None and len(rows) == 1:
        liked = listening.hearts_of(request, con, rows[0]["file"])
    lufs = cache.get(con, loudness.levels)
    entries = []
    for s in rows:
        more = {"liked": s["file"] in liked} if liked is not None else {}
        entries.append(_entry(s) | more | ({"lufs": lufs[s["file"]]} if s["file"] in lufs else {}))
    return entries


def _alone(request: Request, con: sqlite3.Connection, song: str) -> JSONResponse:
    row = stats.playable(con, song, stats.scope(request.state.user))
    if row is None:
        raise HTTPException(404, "No file of this song to play.")
    return JSONResponse({"title": "", "start": 0, "songs": _entries(request, con, [row])})


def _from(request: Request, con: sqlite3.Connection, title: str, rows: list, song: str) -> JSONResponse:
    """The queue from `song` on, or from its start without one. A song the list has no more (the page was open for a
    while) plays alone: never another one in its place."""
    start = next((n for n, s in enumerate(rows) if s["key"] == song), None)
    if song and start is None:
        return _alone(request, con, song)
    return JSONResponse({"title": title, "start": start or 0, "songs": _entries(request, con, rows)})


@router.get("/player/queue")
def queue(request: Request, con: DB, key: Annotated[str, Query(alias="list")] = "", song: str = "") -> JSONResponse:
    """What to play: a list's songs that have a file, each recording once (the whole queue comes, and `start`
    says where `song` is in it), or the one song."""
    uid = stats.scope(request.state.user)
    if not key:
        return _alone(request, con, song)
    if key.startswith(stats.LIBRARY):  # the Library's songs, as its tabs show them
        heard = listening.tab_of(key)  # (Liked and Recently played: the user's hearts and plays in Navidrome)
        rows = listening.queue(request, con, *heard) if heard else stats.library_queue(con, uid, key)
        if not rows:
            raise HTTPException(404, "No song is in the library yet.")
        return _from(request, con, listening.TABS[heard[0]] if heard else "Library", rows, song)
    if key.startswith(stats.BY):  # an artist's songs, as their page shows them (web/artists.named)
        name = key.removeprefix(stats.BY)
        if not (rows := stats.artist_songs(con, uid, name)):
            raise HTTPException(404, "No song of theirs is in the library yet.")
        return _from(request, con, name, rows, song)
    if key.startswith(stats.ALBUM):
        album = stats.album_of(con, uid, key.removeprefix(stats.ALBUM))
        if album is None:
            raise HTTPException(404, "That album is no longer in the library.")
        return _from(request, con, album["title"], album["songs"], song)
    if key.startswith(stats.RELEASE):  # a release's songs, as its page shows them
        from echolot.web import discography  # (it needs Search's page, which needs the player)

        name, rows = discography.queue(con, uid, key)
        if not rows:
            raise HTTPException(404, "No song of this release is in the library yet.")
        return _from(request, con, name, rows, song)
    lst = stats.get_list(con, key, uid)
    if lst is None:
        raise HTTPException(404, "No such playlist.")
    songs = cache.get(con, stats.list_songs, key)
    same = stats.twins_in(con, key)
    rows = [s for s in songs if s["file"] and s["position"] not in same]
    if not rows:
        raise HTTPException(404, "No song of this playlist is in the library yet.")
    return _from(request, con, lst["title"] or "", rows, song)


def _file(request: Request, con: sqlite3.Connection, song: str) -> Path:
    """The song's library file: of a song on the user's lists (any song for an admin), or a file by its own key
    (stats.FILE, for everyone)."""
    row = stats.playable(con, song, stats.reach(request.state.user))
    tracks = request.app.state.settings.library_dir
    if row is None or tracks is None or not (tracks / row["file"]).is_file():
        raise HTTPException(404, "No file of this song to play.")
    return tracks / row["file"]


@router.api_route("/player/audio", methods=["GET", "HEAD"])
async def play(request: Request, con: DB, song: str, v: str = "", q: str = "") -> Response:
    """The song's file, whole or by Range (seeking), its embedded pictures hidden (web/stream), or the smaller
    copy `q` asks for (streamed). Kept a year by an address with its version: another file, or the file changed,
    has another address. Async: a request that waits for a copy holds no thread."""
    path = await run_in_threadpool(_file, request, con, song)
    copy = await run_in_threadpool(_offer, request, con, path, q) if q else None
    if copy is not None and (answer := await streamed(request, copy)) is not None:
        return answer
    return await run_in_threadpool(stream.answer, request, path, MEDIA.get(path.suffix.lower()), SAVED if v else {})


# ---- Streaming quality (the stage's Player panel): a smaller copy of the song for a slow line (library/transcode)
OPUS, GROWING = "audio/webm", "audio/ogg"  # a whole copy, one still being made (library/transcode)
FIRST_S = 5.0  # a copy that has not begun by then (ffmpeg busy with others) streams anyway: its bytes follow
STEP_S = 0.05  # how often a request that waits for a copy looks again
NOT_KEPT = {"Cache-Control": "no-store"}
_warming: dict[int, object] = {}  # user id -> their newest request for a copy ahead: an older one stops waiting


def _offer(request: Request, con: sqlite3.Connection, path: Path, q: str) -> Path | transcode.Job | None:
    """The file's copy at the bitrate `q` asks for (transcode.offer), None for the file itself."""
    rel = path.relative_to(request.app.state.settings.library_dir).as_posix()
    row = con.execute("SELECT kbps FROM files WHERE path = ?", (rel,)).fetchone()
    rate = transcode.target(path, q, row[0] if row else None)
    return transcode.offer(request.app.state.settings.data_dir, path, rate) if rate else None


async def _wait(request: Request, job: transcode.Job, seconds: float, enough: Callable[[], bool]) -> bool:
    """Waits up to `seconds` for the copy to be whole, while the browser still asks and until `enough`: whether it
    is whole."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    left = asyncio.ensure_future(_left(request))
    try:
        while not job.finished.is_set() and loop.time() < end and not enough() and not left.done():
            await asyncio.sleep(STEP_S)
    finally:
        left.cancel()
    return job.finished.is_set()


async def _left(request: Request) -> None:
    """Returns once the browser has gone. (request.is_disconnected() never sees it through the app's middlewares:
    they answer a receive only after a checkpoint, which its cancelled scope does not pass.)"""
    while (await request.receive())["type"] != "http.disconnect":
        pass


def _first_bytes(job: transcode.Job, last: int) -> Response | None:
    """Bytes 0 to `last` of a copy being made, as far as written, without its length (bytes 0-1/*): Safari asks for
    these first. None while nothing is written."""
    if (part := transcode.opened(job)) is None:
        return None
    with part:
        data = part.read(last + 1)
    if not data:
        return None
    headers = NOT_KEPT | {"Content-Range": f"bytes 0-{len(data) - 1}/*", "Accept-Ranges": "bytes"}
    return Response(data, status_code=206, media_type=GROWING, headers=headers)


async def streamed(request: Request, copy: Path | transcode.Job) -> Response | None:
    """The song's copy, None for its file (ffmpeg failed on it). A whole copy answers as a file (Range, its
    length). One still being made streams from its start as ffmpeg writes it, as Ogg without a length (the player
    shows the song's), kept by no one: the next request gets it whole. A small Range from its start (Safari's first
    request) gets what is written, once it waited FIRST_S for the whole. A Range past its start waits until it is
    whole: a growing file has no length to answer with, and an answer from byte 0 would break the browser's seek."""
    if isinstance(copy, Path):
        return FileResponse(copy, media_type=OPUS, headers=SAVED)
    asked = request.headers.get("range", "bytes=0-").replace(" ", "")
    growing = request.method == "GET" and asked == "bytes=0-"
    first = re.fullmatch(r"bytes=0-(\d+)", asked)
    with transcode.waiting(copy):
        if growing:
            whole = await _wait(request, copy, FIRST_S, lambda: copy.written() > 0)
        else:
            whole = await _wait(request, copy, FIRST_S if first else transcode.WAIT_S, lambda: False)
        if not whole and growing and (part := transcode.opened(copy)) is not None:
            return StreamingResponse(transcode.grow(copy, part), media_type=GROWING, headers=NOT_KEPT)
        if not whole and first and (answer := _first_bytes(copy, int(first[1]))) is not None:
            return answer
        if not whole and not await _wait(request, copy, 1, lambda: False):  # (whole just now: its part is gone)
            raise HTTPException(503, "The song’s smaller copy is not ready yet. Try again in a moment.")
    return None if copy.failed else FileResponse(copy.final, media_type=OPUS, headers=SAVED)


@router.get("/player/warm")
async def warm(request: Request, con: DB, song: str, v: str = "", q: str = "", now: str = "") -> Response:
    """Makes the song's copy at `q` ahead: 204 once it is whole (or plays as the file), 202 if this stopped
    waiting first. The player asks for the next song's while one plays, so its deck then loads a whole file,
    with its length. A newer request of the user's stops an older one, so a copy for a song skipped meanwhile is
    dropped (transcode.GRACE_S). `now`: the song that plays (a jump in a copy being made), which none stops."""
    path = await run_in_threadpool(_file, request, con, song)
    copy = await run_in_threadpool(_offer, request, con, path, q)
    if not isinstance(copy, transcode.Job):
        return Response(status_code=204, headers=NOT_KEPT)
    uid, mine = request.state.user.id, object()
    if not now:
        _warming[uid] = mine
    try:
        with transcode.waiting(copy):
            whole = await _wait(request, copy, transcode.WAIT_S, lambda: not now and _warming.get(uid) is not mine)
    finally:
        if _warming.get(uid) is mine:
            del _warming[uid]
    return Response(status_code=204 if whole else 202, headers=NOT_KEPT)


LOCAL_NAMES = (".local", ".lan", ".home.arpa", ".internal", ".fritz.box")
FORWARDS = ("x-forwarded-for", "x-real-ip", "forwarded")
CDNS = ("cf-ray", "cf-connecting-ip", "cf-worker", "x-amz-cf-id", "via")  # (a CDN may relay any claimed address)
NAME_S = 300  # how long the addresses a name resolves to are kept


def at_home(request: Request) -> bool:
    """Whether the listener is in the server's home network (Automatic plays the files as they are there).
    Directly: from a private address that is no proxy's and no gateway's, by a local name. Through a reverse
    proxy: from the public address the server's name resolves to (the home router's, a listener at home comes
    round through it), never a private one (there one address may stand for anyone: Docker's gateways, a VPN)."""
    if request.client is None:
        return False
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    host = request.headers.get("host", "").strip().lower()
    host = host[1:].partition("]")[0] if host.startswith("[") else host.rpartition(":")[0] or host
    if any(name in request.headers for name in FORWARDS):
        return not any(name in request.headers for name in CDNS) and ip.is_global and _ours(ip, host)
    if not ip.is_private or any(ip in net for net in _proxies()) or ip in _gateways():
        return False
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return host == "localhost" or (bool(host) and "." not in host) or host.endswith(LOCAL_NAMES)


def _ours(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, host: str) -> bool:
    """Whether ip is where the name host points (an IPv6 address: in its /64)."""
    if "." not in host or host.endswith(LOCAL_NAMES):
        return False
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(host)
        return False
    for addr in _resolved(host):
        if ip == addr or (ip.version == addr.version == 6 and ip in ipaddress.ip_network((addr, 64), strict=False)):
            return True
    return False


_names: dict[str, tuple[float, frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]]] = {}


def _resolved(host: str) -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """The addresses host resolves to, kept NAME_S and refreshed in the background (only a name's first lookup
    waits, at most a second)."""
    seen = _names.get(host)
    if seen is None or time.monotonic() - seen[0] > NAME_S:
        if len(_names) > 16:
            _names.clear()
        _names[host] = (time.monotonic(), seen[1] if seen else frozenset())
        lookup = threading.Thread(target=_resolve, args=(host,), daemon=True)
        lookup.start()
        if seen is None:
            lookup.join(1.0)
    return _names[host][1]


def _resolve(host: str) -> None:
    with contextlib.suppress(OSError, UnicodeError):
        found = {ipaddress.ip_address(info[4][0].partition("%")[0]) for info in socket.getaddrinfo(host, None)}
        _names[host] = (time.monotonic(), frozenset(found))


@functools.cache
def _proxies() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """The reverse proxies uvicorn trusts (FORWARDED_ALLOW_IPS): through them comes anyone. "*": every address."""
    nets = []
    for item in os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1").split(","):
        if item.strip() == "*":
            return (ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0"))
        with contextlib.suppress(ValueError):
            nets.append(ipaddress.ip_network(item.strip(), strict=False))
    return tuple(nets)


@functools.cache
def _gateways() -> frozenset[ipaddress.IPv4Address]:
    """The gateways of this host's (or container's) networks, as /proc/net/route has them, and each network's
    first address (Docker's gateway): connections from another network, Docker's proxy or a VPN come from there."""
    found = set()
    try:
        lines = Path("/proc/net/route").read_text().splitlines()[1:]
    except OSError:
        return frozenset()
    for line in lines:
        parts = line.split()
        if len(parts) < 8:
            continue
        dest, gate, mask = (ipaddress.IPv4Address(bytes.fromhex(x)[::-1]) for x in (parts[1], parts[2], parts[7]))
        if int(gate):
            found.add(gate)
        elif int(dest) and int(mask):
            found.add(dest + 1)
    return frozenset(found)


def shown(con: sqlite3.Connection, song: str) -> str | None:
    """The picture the pages show of a song, as its file gets it (library/covers): its own release's, else Search's of a
    song got there."""
    song = stats.file_song(con, song)  # (a file's own key: a song that has it)
    row = con.execute(f"SELECT {stats.cover_sql(con)} FROM song_releases r WHERE song_key = ?", (song,)).fetchone()
    if row:
        return row[0]
    if song.startswith("discover:") and (found := wishes.song(con, wishes.PREFIX + song.removeprefix("discover:"))):
        return found.get("cover") or None
    return None


@router.get("/player/cover")
def cover(request: Request, con: DB, song: str, v: str = "", size: Size = "large") -> Response:
    """The file's picture as a small copy (web/pictures), kept while the file stays the same (`v`). A file without one
    (its cover failed when it was filed) shows the pages' picture, by its address."""
    path = _file(request, con, song)
    data = audio.picture(path)
    if not data and any(path.resolve().is_relative_to(root) for root in audio.READ_ONLY):
        data = existing.picture(path)
    if not data and (url := shown(con, song)):
        return RedirectResponse(pictures.thumb(url, size), headers=LENT)
    if not data:  # (kept too: the line, the stage and the next song's prefetch ask for it)
        raise HTTPException(404, "No picture in the file.", headers=KEPT)
    data = pictures.shrink(data, size)
    kind = next((mime for magic, mime in PICTURES if data.startswith(magic)), "application/octet-stream")
    return Response(data, media_type=kind, headers=SAVED if v else KEPT)


@router.get("/player/wave")
def wave(request: Request, con: DB, song: str) -> Response:
    """How loud the song is along its length, for the stage's waveform (static/player.js): [] where ffmpeg cannot
    read the file. Kept a year, as the address changes with the file (`v`)."""
    levels = audio.envelope(_file(request, con, song))
    data = json.dumps(levels, separators=(",", ":"))
    return Response(data, media_type="application/json", headers=SAVED if levels else BRIEF)


@router.get("/player/feel")
def feel(request: Request, con: DB, song: str) -> Response:
    """What the analysis container heard in the song, for the visualizer (static/feel.js reads it): its genre,
    tempo and beats, its moods second by second and where it changes (library/sense). Without the analysis, or
    before the song's file is heard, the answer is {} and the visualizer works the feel out from the sound."""
    _file(request, con, song)
    try:
        data = sense.feel(con, request.app.state.settings.data_dir, stats.file_song(con, song))
    except (sqlite3.Error, ValueError, KeyError):  # (a broken store must not stop the music)
        data = None
    return Response(json.dumps(data or {}, separators=(",", ":")), media_type="application/json", headers=BRIEF)


@router.get("/player/lyrics")
def song_lyrics(request: Request, con: DB, song: str) -> JSONResponse:
    """The lyrics in the song's file, for the stage: whether they have times, and each line with its second (null
    without), no lines where it has none (library/lyrics.lines). Kept briefly: the Lyrics job may write some."""
    synced, lines = lyrics.lines(audio.read_lyrics(_file(request, con, song)) or "")
    return JSONResponse({"synced": synced, "lines": lines}, headers=BRIEF)


@router.get("/player/headphones")
def headphones(q: Annotated[str, Query(max_length=80)] = "") -> JSONResponse:
    """The headphones AutoEq has a correction for, by name, for the equalizer (static/eq.js)."""
    try:
        return JSONResponse(autoeq.search(q), headers=BRIEF)
    except autoeq.AutoEqError as e:
        raise HTTPException(503, NO_PHONES) from e


@router.get("/player/headphones/filters")
def headphone_filters(id: Annotated[str, Query(max_length=300)]) -> JSONResponse:
    try:
        found = autoeq.filters(id)
    except autoeq.AutoEqError as e:
        raise HTTPException(503, NO_PHONES) from e
    if found is None:
        raise HTTPException(404, "These headphones are not in the list any more. Search again.")
    return JSONResponse({"filters": found}, headers=BRIEF)
