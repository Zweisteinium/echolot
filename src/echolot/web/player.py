"""The player's queues and each song's file, picture, waveform, feel and lyrics (static/player.js)."""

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

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from echolot.library import audio, existing, loudness, lyrics, sense, transcode
from echolot.services import autoeq
from echolot.web import cache, listening, pictures, stats, stream, wishes
from echolot.web.common import DB
from echolot.web.format import credit

router = APIRouter(include_in_schema=False)
MEDIA = {".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".opus": "audio/ogg", ".ogg": "audio/ogg"}
PICTURES = ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"))
FLAC = {"lossless": "FLAC", "fake": "Fake FLAC"}
Size = Literal["row", "tile", "large"]  # pictures.SIZES
KEPT = {"Cache-Control": "private, max-age=86400"}  # a picture by its file's address
LENT = {"Cache-Control": "private, max-age=3600"}  # the pages' picture until the file has its own
SAVED = {"Cache-Control": "private, max-age=31536000, immutable"}  # a file by its address with its version (`v`)
BRIEF = {"Cache-Control": "private, max-age=600"}
NO_PHONES = "The headphone list is not available right now. Try again later."


def _entry(s: sqlite3.Row) -> dict[str, Any]:
    """`v` changes with the file, its cover included, so it is a new address."""
    lossy = f"{s['kbps']} kbps" if s["kbps"] else "Lossy"
    names = {"key": s["key"], "artist": s["artist"], "title": s["title"], "length": s["length"] or 0}
    credited = credit(s["artist"], dict(s).get("artists"))  # Search's songs have no artists
    names["credit"] = [[text, int(name)] for text, name in credited]
    return names | {"quality": FLAC.get(s["quality"], lossy), "v": pictures.version(s)}


def _entries(request: Request, con: sqlite3.Connection, rows: list) -> list[dict[str, Any]]:
    """With the Navidrome heart where known. lufs: the file's loudness, once measured."""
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
    """A song no longer in the list plays alone, never another in its place."""
    start = next((n for n, s in enumerate(rows) if s["key"] == song), None)
    if song and start is None:
        return _alone(request, con, song)
    return JSONResponse({"title": title, "start": start or 0, "songs": _entries(request, con, rows)})


@router.get("/player/queue")
def queue(request: Request, con: DB, key: Annotated[str, Query(alias="list")] = "", song: str = "") -> JSONResponse:
    """The whole queue of a list with `start` at `song`, or the one song."""
    uid = stats.scope(request.state.user)
    if not key:
        return _alone(request, con, song)
    if key.startswith(stats.LIBRARY):
        heard = listening.tab_of(key)  # Liked and Recently played
        rows = listening.queue(request, con, *heard) if heard else stats.library_queue(con, uid, key)
        if not rows:
            raise HTTPException(404, "No song is in the library yet.")
        return _from(request, con, listening.TABS[heard[0]] if heard else "Library", rows, song)
    if key.startswith(stats.BY):
        name = key.removeprefix(stats.BY)
        if not (rows := stats.artist_songs(con, uid, name)):
            raise HTTPException(404, "No song of theirs is in the library yet.")
        return _from(request, con, name, rows, song)
    if key.startswith(("popular:", "played:")):
        from echolot.web import popular  # as below

        name, rows = popular.queue(request, con, key)
        if not rows:
            raise HTTPException(404, "No song of theirs is in the library yet.")
        return _from(request, con, name, rows, song)
    if key.startswith(stats.ALBUM):
        album = stats.album_of(con, uid, key.removeprefix(stats.ALBUM))
        if album is None:
            raise HTTPException(404, "That album is no longer in the library.")
        return _from(request, con, album["title"], album["songs"], song)
    if key.startswith(stats.RELEASE):
        from echolot.web import discography  # imported here: it needs Search's page, which needs the player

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
    """A song of the user's lists (any for an admin), or a file by its own key (stats.FILE)."""
    row = stats.playable(con, song, stats.reach(request.state.user))
    tracks = request.app.state.settings.library_dir
    if row is None or tracks is None or not (tracks / row["file"]).is_file():
        raise HTTPException(404, "No file of this song to play.")
    return tracks / row["file"]


@router.api_route("/player/audio", methods=["GET", "HEAD"])
async def play(request: Request, con: DB, song: str, v: str = "", q: str = "") -> Response:
    """Whole or by Range, embedded pictures hidden (web/stream), or the copy `q` asks for. Async: waiting for a copy
    holds no thread."""
    path = await run_in_threadpool(_file, request, con, song)
    copy = await run_in_threadpool(_offer, request, con, path, q) if q else None
    if copy is not None and (answer := await streamed(request, copy)) is not None:
        return answer
    return await run_in_threadpool(stream.answer, request, path, MEDIA.get(path.suffix.lower()), SAVED if v else {})


# ---- Streaming quality: smaller copies for a slow line (library/transcode)
OPUS, GROWING = "audio/webm", "audio/ogg"  # a whole copy, one still being made
FIRST_S = 5.0  # s; a copy not begun by then streams anyway
STEP_S = 0.05
NOT_KEPT = {"Cache-Control": "no-store"}
_covers = CapacityLimiter(4)  # ffmpeg takes some 40 ms each
_warming: dict[int, object] = {}  # user id -> newest warm request: an older one stops waiting


def _offer(request: Request, con: sqlite3.Connection, path: Path, q: str) -> Path | transcode.Job | None:
    """None: the file itself."""
    rel = path.relative_to(request.app.state.settings.library_dir).as_posix()
    row = con.execute("SELECT kbps FROM files WHERE path = ?", (rel,)).fetchone()
    rate = transcode.target(path, q, row[0] if row else None)
    return transcode.offer(request.app.state.settings.data_dir, path, rate) if rate else None


async def _wait(request: Request, job: transcode.Job, seconds: float, enough: Callable[[], bool]) -> bool:
    """Whether the copy became whole within `seconds`, while the browser asks and until `enough`."""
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
    """request.is_disconnected() never sees it through the app's middlewares: they answer a receive only after a
    checkpoint, which its cancelled scope does not pass."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


def _first_bytes(job: transcode.Job, last: int) -> Response | None:
    """Bytes 0 to `last` of a growing copy, as bytes 0-1/*: Safari asks for these first. None while empty."""
    if (part := transcode.opened(job)) is None:
        return None
    with part:
        data = part.read(last + 1)
    if not data:
        return None
    headers = NOT_KEPT | {"Content-Range": f"bytes 0-{len(data) - 1}/*", "Accept-Ranges": "bytes"}
    return Response(data, status_code=206, media_type=GROWING, headers=headers)


async def streamed(request: Request, copy: Path | transcode.Job) -> Response | None:
    """The copy, None for the file. A whole one answers as a file; a growing one streams from its start, uncached.
    A Range past the start waits until whole: answering from byte 0 would break the browser's seek."""
    if isinstance(copy, Path):
        return stream.whole(request, copy, OPUS, SAVED)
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
        if not whole and not await _wait(request, copy, 1, lambda: False):  # whole just now: its part file is gone
            raise HTTPException(503, "The song’s smaller copy is not ready yet. Try again in a moment.")
    return None if copy.failed else stream.whole(request, copy.final, OPUS, SAVED)


@router.get("/player/warm")
async def warm(request: Request, con: DB, song: str, v: str = "", q: str = "", now: str = "") -> Response:
    """Makes the copy ahead: 204 once whole, 202 if it stopped waiting. A newer request of the user's stops an older
    one (transcode.GRACE_S), except `now`, the playing song."""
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
CDNS = ("cf-ray", "cf-connecting-ip", "cf-worker", "x-amz-cf-id", "via")  # a CDN may relay any claimed address
NAME_S = 300  # s the addresses of a name are kept


def at_home(request: Request) -> bool:
    """Whether the listener is in the server's home network. Directly: a private address that is no proxy or gateway,
    by a local name. Through a proxy: the public address the server's name resolves to, never a private one."""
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
    """IPv6: within its /64."""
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
    """Kept NAME_S, refreshed in the background. Only the first lookup waits, at most 1 s."""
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
    """Trusted reverse proxies (FORWARDED_ALLOW_IPS). "*": every address."""
    nets = []
    for item in os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1").split(","):
        if item.strip() == "*":
            return (ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0"))
        with contextlib.suppress(ValueError):
            nets.append(ipaddress.ip_network(item.strip(), strict=False))
    return tuple(nets)


@functools.cache
def _gateways() -> frozenset[ipaddress.IPv4Address]:
    """Docker gateways and VPN connections come from the networks' gateways (/proc/net/route) or first address."""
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
    """Its release's cover, else Search's."""
    song = stats.file_song(con, song)  # a file's own key: a song that has it
    row = con.execute(f"SELECT {stats.cover_sql(con)} FROM song_releases r WHERE song_key = ?", (song,)).fetchone()
    if row:
        return row[0]
    if song.startswith("discover:") and (found := wishes.song(con, wishes.PREFIX + song.removeprefix("discover:"))):
        return found.get("cover") or None
    return None


@router.get("/player/cover")
async def cover(request: Request, con: DB, song: str, v: str = "", size: Size = "large") -> Response:
    """A page asks for many at once: only a few run at a time, the other requests keep their threads."""
    return await to_thread.run_sync(_cover, request, con, song, v, size, limiter=_covers)


def _cover(request: Request, con: sqlite3.Connection, song: str, v: str, size: Size) -> Response:
    """A file without a cover shows the pages' picture."""
    path = _file(request, con, song)
    data = own = audio.picture(path)
    if not data and any(path.resolve().is_relative_to(root) for root in audio.READ_ONLY):
        data = existing.picture(path)
    if not data and (url := shown(con, song)):
        return RedirectResponse(pictures.thumb(url, size), headers=LENT)
    if not data:  # kept too: asked for by the line, stage and prefetch
        raise HTTPException(404, "No picture in the file.", headers=KEPT)
    data = pictures.shrink(data, size)
    kind = next((mime for magic, mime in PICTURES if data.startswith(magic)), "application/octet-stream")
    return Response(data, media_type=kind, headers=SAVED if v and own else KEPT)  # a folder's picture changes unseen


@router.get("/player/wave")
def wave(request: Request, con: DB, song: str) -> Response:
    """[] where ffmpeg cannot read the file."""
    levels = audio.envelope(_file(request, con, song))
    data = json.dumps(levels, separators=(",", ":"))
    return Response(data, media_type="application/json", headers=SAVED if levels else BRIEF)


@router.get("/player/feel")
def feel(request: Request, con: DB, song: str) -> Response:
    """What the analysis container heard (library/sense), {} without it: the visualizer then works it out."""
    _file(request, con, song)
    try:
        data = sense.feel(con, request.app.state.settings.data_dir, stats.file_song(con, song))
    except (sqlite3.Error, ValueError, KeyError):  # a broken store must not stop the music
        data = None
    return Response(json.dumps(data or {}, separators=(",", ":")), media_type="application/json", headers=BRIEF)


@router.get("/player/lyrics")
def song_lyrics(request: Request, con: DB, song: str) -> JSONResponse:
    """Kept briefly: the Lyrics job may write some."""
    synced, lines = lyrics.lines(audio.read_lyrics(_file(request, con, song)) or "")
    return JSONResponse({"synced": synced, "lines": lines}, headers=BRIEF)


@router.get("/player/headphones")
def headphones(q: Annotated[str, Query(max_length=80)] = "") -> JSONResponse:
    """Headphones AutoEq has a correction for (static/eq.js)."""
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
