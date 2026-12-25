"""Discover in the players: the Subsonic calls Echolot answers.

A gate (nginx before Navidrome) sends it searches and every call about an "ex-" id; all else goes to Navidrome, so
playback never needs Echolot. A star on an ex- song is a wish, its scrobbles are dropped. Navidrome checks the login."""

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator
from typing import Any
from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from echolot import __version__, db
from echolot.library import catalog, discover
from echolot.services import catalogs, navidrome, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.settings import auth
from echolot.web import discover as discover_page
from echolot.web import wishes

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
PREFIX = wishes.PREFIX
EXTRA = 10  # Discover songs on a search's first page
WAIT = 4.0  # s within a player's search
MIN_QUERY = 3  # characters before Discover is asked
PREVIEW = 30  # s
AUTH = ("u", "p", "t", "s", "apiKey", "v", "c")  # login and client parameters
CHECK_SECONDS = 600  # s an accepted login is trusted
API_VERSION = "1.16.1"
Params = list[tuple[str, str]]
_checked: dict[str, float] = {}
_lock = threading.Lock()


def _trusted(key: str) -> bool:
    with _lock:
        return time.monotonic() - _checked.get(key, -CHECK_SECONDS) < CHECK_SECONDS


def _trust(key: str) -> None:
    with _lock:
        if len(_checked) > 1000:
            _checked.clear()
        _checked[key] = time.monotonic()


def _one(params: Params, name: str, default: str = "") -> str:
    return next((v for k, v in params if k == name), default)


async def _params(request: Request) -> Params:
    """Query and form parameters."""
    items = list(request.query_params.multi_items())
    if request.method == "POST" and "form" in request.headers.get("content-type", ""):
        items += [(k, v) for k, v in (await request.form()).multi_items() if isinstance(v, str)]
    return items


def _answer(params: Params, body: dict[str, Any] | None = None, error: tuple[int, str] | None = None) -> Response:
    out: dict[str, Any] = {
        "status": "failed" if error else "ok",
        "version": API_VERSION,
        "type": "echolot",
        "serverVersion": __version__,
        "openSubsonic": True,
    }
    if error:
        out["error"] = {"code": error[0], "message": error[1]}
    out.update(body or {})
    if _one(params, "f").startswith("json"):
        return JSONResponse({"subsonic-response": out})
    out["xmlns"] = "http://subsonic.org/restapi"
    xml = '<?xml version="1.0" encoding="UTF-8"?>' + _xml("subsonic-response", out)
    return Response(xml, media_type="application/xml")


def _xml(tag: str, value: dict[str, Any]) -> str:
    """Plain values as attributes, objects and lists as children."""
    attrs, children = [], []
    for k, v in value.items():
        if isinstance(v, dict):
            children.append(_xml(k, v))
        elif isinstance(v, list):
            children += [_xml(k, x) for x in v if isinstance(x, dict)]
        elif v is not None:
            attrs.append(f" {k}={quoteattr(str(v).lower() if isinstance(v, bool) else str(v))}")
    inner = "".join(children)
    return f"<{tag}{''.join(attrs)}>{inner}</{tag}>" if inner else f"<{tag}{''.join(attrs)}/>"


WRONG_LOGIN = (40, "Wrong user name or password.")
NOT_FOUND = (70, "Echolot no longer knows this song. Search for it again.")


def _navidrome(con: sqlite3.Connection, method: str, params: Params) -> tuple[int, str, bytes]:
    """(status, content type, body)"""
    url = f"{navidrome.address(con)}/rest/{method}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            return r.status, r.headers.get("content-type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), e.read()
    except OSError as e:
        raise navidrome.NavidromeError(f"Navidrome not reachable: {e}") from e


def _ok(body: bytes) -> bool:
    try:
        return json.loads(body)["subsonic-response"]["status"] == "ok"
    except (ValueError, KeyError, TypeError):
        return False


def _user(con: sqlite3.Connection, params: Params) -> auth.User | bool | None:
    """None: never logged in to Echolot; False: wrong login."""
    login = sorted((k, v) for k, v in params if k in AUTH)
    name = _one(params, "u")
    if not name:
        return False
    key = hashlib.sha256(repr(login).encode()).hexdigest()
    if not _trusted(key):
        status, _, body = _navidrome(con, "ping.view", [*login, ("f", "json")])
        if status != 200 or not _ok(body):
            return False
        _trust(key)
    return auth.get_user(con, name)


def _pass_on(con: sqlite3.Connection, method: str, params: Params) -> Response:
    status, kind, body = _navidrome(con, method, params)
    return Response(body, status, media_type=kind or None)


def _plays(song: dict[str, Any]) -> tuple[str, str, float]:
    """('soundcloud', page, seconds), ('preview', source, 30) or ('', '', 0)."""
    if sc := next((h for h in song["hits"] if h["source"] == "soundcloud" and h["url"]), None):
        return "soundcloud", sc["url"], sc["seconds"] or song["seconds"]
    if pre := next((h for h in song["hits"] if h["preview"]), None):
        return "preview", pre["source"], PREVIEW
    return "", "", 0


STATES = {  # wishes.state -> artist line and album prefix
    "new": "♥ to add",
    "wished": "on its way",
    "here": "in your library",
}


def _base(sid: str) -> str:
    """Without the cover's state suffix ("ex-…~wished": a new state is a new picture to players)."""
    return sid.split("~", 1)[0]


def _entry(sid: str, song: dict[str, Any], state: str, starred: str | None) -> dict[str, Any]:
    """Artist line and album say what it is ("Icona Pop · ♥ to add")."""
    kind, _, seconds = ("library", "", song["seconds"]) if state == "here" else _plays(song)
    names = ", ".join(discover_page.NAMES.get(h["source"], h["source"]) for h in song["hits"])
    line = f"{song['artist']} · {STATES[state]}"
    album = " · ".join([STATES[state].capitalize() if state != "new" else STATES[state], names])
    out: dict[str, Any] = {
        "id": sid,
        "parent": "discover",
        "isDir": False,
        "isVideo": False,
        "type": "music",
        "mediaType": "song",
        "title": song["title"],
        "artist": line,
        "displayArtist": line,
        "album": album + (" · 30 s preview" if kind == "preview" else ""),
        "albumArtists": [],
        "artists": [{"id": f"{PREFIX}artist", "name": line}],
        "duration": round(seconds),
        "contentType": "audio/mpeg",
        "suffix": "mp3",
        "bitRate": 128 if kind == "preview" else 192,
        "size": 0,
        "discNumber": 1,
        "path": f"Discover/{song['artist']} - {song['title']}.mp3",
        "created": db.now(),
    }
    out["coverArt"] = f"{sid}~{state}"
    if song["year"].isdigit():
        out["year"] = int(song["year"])
    if starred:
        out["starred"] = starred
    return out


def _found(request: Request, con: sqlite3.Connection, query: str, user: auth.User | None) -> list[dict[str, Any]]:
    """Kept for the player to come back to."""
    found = discover_page.search(request, con, query, user.id if user else None, wait=WAIT)
    failed = found.failed | dict.fromkeys(found.coming, "no answer in time")
    if failed:
        log.info("player search %r: %s", query, "; ".join(f"{k}: {v}" for k, v in failed.items()))
    cat, liked, now, out = catalog.Catalog.from_db(con), wishes.likes(con, user), db.now(), []
    for r in discover.merge(found.hits):
        if len(out) >= EXTRA:
            break
        if not r.title or cat.song(r.artist, r.title, r.seconds):
            continue
        sid, song = wishes.keep(con, r, now)
        out.append(_entry(sid, song, wishes.state(con, user, sid), liked.get(sid)))
    wishes.forget_old(con)
    con.commit()
    return out


def _search3(request: Request, params: Params) -> Response:
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        status, kind, body = _navidrome(con, "search3.view", params)
        query = _one(params, "query").strip().strip('"*').strip()
        wanted = _one(params, "songOffset", "0") == "0" and _one(params, "songCount", "20") != "0"
        json_ok = status == 200 and _one(params, "f").startswith("json") and _ok(body)
        if not json_ok or not wanted or len(query) < MIN_QUERY:
            return Response(body, status, media_type=kind or None)
        answer = json.loads(body)
        result = answer["subsonic-response"]
        user = auth.get_user(con, _one(params, "u"))
        found = result.setdefault("searchResult3", {})
        found["song"] = list(found.get("song") or []) + _found(request, con, query, user)
        return JSONResponse(answer)


def _calls(request: Request, method: str, params: Params) -> Response | tuple[str, dict[str, Any], str]:
    """An answer, or ('stream', song, library file or '')."""
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        ids = [_base(v) for k, v in params if k in ("id", "mediaId") and v.startswith(PREFIX)]
        if not ids:
            return _pass_on(con, f"{method}.view", params)
        user = _user(con, params)
        if user is False:
            return _answer(params, error=WRONG_LOGIN)
        rest = [(k, v) for k, v in params if not (k in ("id", "mediaId") and v.startswith(PREFIX))]
        others = any(k in ("id", "albumId", "artistId", "mediaId") for k, _ in rest)
        if method in ("star", "unstar"):
            if not isinstance(user, auth.User):
                return _answer(params, error=(50, "Log in to Echolot once first, then like it again."))
            for sid in ids:
                if (song := wishes.song(con, sid)) is None:
                    return _answer(params, error=NOT_FOUND)
                wishes.like(con, user, sid, song, method == "star", heart=True)
            wishes.wish(request, con, user)
            return _pass_on(con, f"{method}.view", rest) if others else _answer(params)
        if method in ("scrobble", "reportPlayback"):
            return _pass_on(con, f"{method}.view", rest) if others and method == "scrobble" else _answer(params)
        song = wishes.song(con, ids[0])
        if song is None:
            return _answer(params, error=NOT_FOUND)
        who = user if isinstance(user, auth.User) else None
        if method == "getSong":
            starred = wishes.likes(con, who).get(ids[0])
            return _answer(params, {"song": _entry(ids[0], song, wishes.state(con, who, ids[0]), starred)})
        if method == "getCoverArt":  # without a state suffix: current state, not cached
            state = next((v for k, v in params if k == "id"), "").partition("~")[2]
            if state in STATES:
                return _cover(song, state, 86400)
            return _cover(song, wishes.state(con, who, ids[0]), 0)
        if method in ("stream", "download"):
            row = con.execute("SELECT file FROM songs WHERE key = ?", (wishes.song_key(ids[0]),)).fetchone()
            return "stream", song, row[0] if row and row[0] else ""
        return _answer(params, error=(0, "Echolot has not got this song yet."))


@router.get("/rest/navidrome/song/{sid}")
def native_song(request: Request, sid: str) -> Response:
    """Feishin in Navidrome mode asks this for the playing song, with Navidrome's JWT."""
    con = db.connect(request.app.state.settings.db_path)
    try:
        name = _token_user(con, request.headers.get("x-nd-authorization", ""))
        if name is None:
            return JSONResponse({"error": "Not authenticated"}, 401)
        song, user = wishes.song(con, _base(sid)), auth.get_user(con, name)
        if song is None:
            return JSONResponse({"error": "data not found"}, 404)
        return JSONResponse(_native(_base(sid), song, wishes.state(con, user, _base(sid)), wishes.likes(con, user)))
    except navidrome.NavidromeError as e:
        log.warning("player call song: %s", e)
        return JSONResponse({"error": "Navidrome is not reachable"}, 502)
    finally:
        con.close()


def _token_user(con: sqlite3.Connection, header: str) -> str | None:
    """The JWT's user (sub), if Navidrome accepts it."""
    token = header.removeprefix("Bearer ").strip()
    try:
        part = token.split(".")[1]
        name = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["sub"]
    except (IndexError, ValueError, KeyError, TypeError):
        return None
    key = hashlib.sha256(token.encode()).hexdigest()
    if not _trusted(key):
        url, headers = f"{navidrome.address(con)}/api/song?_start=0&_end=1", {"X-ND-Authorization": f"Bearer {token}"}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10):
                pass
        except urllib.error.HTTPError:
            return None
        except OSError as e:
            raise navidrome.NavidromeError(f"Navidrome not reachable: {e}") from e
        _trust(key)
    return name if isinstance(name, str) else None


def _native(sid: str, song: dict[str, Any], state: str, liked: dict[str, str]) -> dict[str, Any]:
    """As Navidrome's own API describes a song."""
    entry = _entry(sid, song, state, liked.get(sid))
    artist = {"id": entry["artists"][0]["id"], "name": entry["artist"]}
    return {
        "id": sid,
        "title": entry["title"],
        "album": entry["album"],
        "albumId": "",
        "artist": entry["artist"],
        "artistId": artist["id"],
        "albumArtist": entry["artist"],
        "albumArtistId": artist["id"],
        "participants": {"artist": [artist], "albumartist": [artist]},
        "bitRate": entry["bitRate"],
        "bookmarkPosition": 0,
        "compilation": False,
        "createdAt": entry["created"],
        "updatedAt": entry["created"],
        "discNumber": 1,
        "trackNumber": 1,
        "duration": entry["duration"],
        "genre": "",
        "genres": None,
        "hasCoverArt": True,
        "path": entry["path"],
        "sampleRate": 44100,
        "size": 0,
        "suffix": "mp3",
        "orderTitle": entry["title"],
        "orderAlbumName": entry["album"],
        "orderArtistName": entry["artist"],
        "orderAlbumArtistName": entry["artist"],
        "year": entry.get("year", 0),
        "starred": sid in liked,
        **({"starredAt": liked[sid]} if sid in liked else {}),
    }


@router.api_route("/rest/{method}", methods=["GET", "POST"])
async def rest(request: Request, method: str) -> Response:
    method = method.removesuffix(".view")
    params = await _params(request)
    try:
        if method == "search3":
            return await run_in_threadpool(_search3, request, params)
        got = await run_in_threadpool(_calls, request, method, params)
        if isinstance(got, Response):
            return got
        return await _stream(request, params, got[1], got[2])
    except navidrome.NavidromeError as e:
        log.warning("player call %s: %s", method, e)
        return _answer(params, error=(0, "Navidrome is not reachable."))


async def _stream(request: Request, params: Params, song: dict[str, Any], file: str) -> Response:
    tracks = request.app.state.settings.library_dir
    if file and tracks is not None and (tracks / file).is_file():  # the library's file, never the preview
        return StreamingResponse(_mp3(str(tracks / file)), media_type="audio/mpeg")
    kind, where, _ = _plays(song)
    try:
        if kind == "soundcloud":
            url = await run_in_threadpool(_soundcloud_stream, request, where)
            return StreamingResponse(_mp3(url), media_type="audio/mpeg")
        if kind == "preview":
            hit = next(h for h in song["hits"] if h["source"] == where)
            audio = await run_in_threadpool(_preview, hit)
            return Response(audio, media_type="audio/mpeg", headers={"Accept-Ranges": "none"})
    except (sc_api.SoundCloudError, catalogs.CatalogError, OSError, ValueError) as e:
        log.info("player stream of %s – %s: %s", song["artist"], song["title"], e)
    return _answer(params, error=(70, "This song can't be heard before Echolot has it."))


def _soundcloud_stream(request: Request, page: str) -> str:
    """SoundCloud's API with any login, else yt-dlp."""
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        token = sc_api.any_token(con, request.app.state.vault)
    if token:
        return sc_api.stream(token, page)
    r = ytdlp.YtDlp(request.app.state.settings.data_dir / "ytdlp").run(
        ["-g", "-f", "bestaudio/best", "--no-playlist", page], timeout=60
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise sc_api.SoundCloudError("yt-dlp found no stream")
    return r.stdout.strip().splitlines()[-1]


async def _mp3(url: str) -> AsyncIterator[bytes]:
    """A disconnect stops ffmpeg."""
    args = ["-nostdin", "-loglevel", "error", "-i", url, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", "-f", "mp3"]
    pipe, quiet = asyncio.subprocess.PIPE, asyncio.subprocess.DEVNULL
    p = await asyncio.create_subprocess_exec("ffmpeg", *args, "pipe:1", stdout=pipe, stderr=quiet)
    try:
        assert p.stdout is not None
        while chunk := await p.stdout.read(65536):
            yield chunk
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()


def _preview(hit: dict[str, Any]) -> bytes:
    """Deezer's URLs expire: ask again."""
    url = hit["preview"]
    if hit["source"] == "deezer" and (track := hit["url"].rstrip("/").rsplit("/", 1)[-1]).isdigit():
        url = catalogs.track(track).get("preview") or url
    request = urllib.request.Request(url, headers=catalogs.UA)
    with urllib.request.urlopen(request, timeout=15) as r:
        return r.read()


BADGES = {  # state -> (colour, drawing on a 600 x 600 cover at 486, 486)
    "new": ("#1f6bcf", '<path d="M486 436v100M436 486h100" stroke="#fff" stroke-width="24" stroke-linecap="round"/>'),
    "wished": (
        "#b7791f",
        '<circle cx="486" cy="486" r="48" fill="none" stroke="#fff" stroke-width="16"/>'
        '<path d="M486 456v32l22 16" fill="none" stroke="#fff" stroke-width="16" stroke-linecap="round"/>',
    ),
    "here": (
        "#1a7f37",
        '<path d="M446 488l28 28 58-62" fill="none" stroke="#fff" stroke-width="24" stroke-linecap="round" '
        'stroke-linejoin="round"/>',
    ),
}
NO_COVER = (  # a note on grey
    '<rect width="600" height="600" fill="#2b3240"/><g fill="#5b6578"><circle cx="262" cy="392" r="58"/>'
    '<rect x="296" y="160" width="26" height="236"/><path d="M296 160h130v64H322z"/></g>'
)
_covers: dict[str, tuple[bytes, str]] = {}  # picture URL -> (bytes, type)


def _picture(url: str) -> tuple[bytes, str] | None:
    if (got := _covers.get(url)) is None:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=catalogs.UA), timeout=10) as r:
                got = r.read(2_000_000), (r.headers.get("content-type") or "image/jpeg").split(";")[0]
        except (OSError, ValueError):
            return None
        if len(_covers) > 300:
            _covers.pop(next(iter(_covers)))
        _covers[url] = got
    return got


def _cover(song: dict[str, Any], state: str, keep: int) -> Response:
    """An SVG embedding the picture with a state badge and "30s" for a preview: no image library needed."""
    picture = _picture(song["cover"]) if song["cover"] else None
    if picture:
        data = base64.b64encode(picture[0]).decode()
        art = f'<image href="data:{picture[1]};base64,{data}" width="600" height="600" preserveAspectRatio="xMidYMid slice"/>'
    else:
        art = NO_COVER
    colour, mark = BADGES.get(state, BADGES["new"])
    badge = f'<circle cx="486" cy="486" r="96" fill="{colour}" stroke="#fff" stroke-width="10"/>{mark}'
    if state != "here" and _plays(song)[0] == "preview":
        badge += (
            '<rect x="22" y="22" width="168" height="80" rx="40" fill="#000" fill-opacity=".7"/><text x="106" y="78" '
            'font-family="sans-serif" font-size="48" font-weight="700" fill="#fff" text-anchor="middle">30s</text>'
        )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600" width="600" height="600">{art}{badge}</svg>'
    cache = f"max-age={keep}" if keep else "no-cache"
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": cache})
