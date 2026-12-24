"""Login (session cookie or API token), CSRF and per-route rights.

Navidrome checks the password; Echolot keeps none. Public: PUBLIC, /static, /rest (Subsonic, checked by
web/subsonic), /api/recorder except its export (device tokens, web/recorders), /share (a download's link,
web/exports) and /metrics if allowed.
A session's unsafe requests need its CSRF token (form field csrf_token or header X-CSRF-Token).

Rights (allowed): admins everything; others the routes in USER (pages scoped to their own songs) and in
PERMITTED with that permission. A route listed nowhere is admin-only, so a new page starts closed.
"""

import contextlib
import hmac
import json
import logging
import sqlite3
import urllib.parse
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from echolot import db
from echolot.services import navidrome
from echolot.settings import auth, options, sources
from echolot.web import setup
from echolot.web.common import DB, page, safe_next

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
PUBLIC = {"/healthz", "/login", "/favicon.ico"}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
USER: set[tuple[str, str]] = {  # (method, route path) any logged-in user may use
    ("GET", "/"),
    ("GET", "/search"),
    ("GET", "/stats"),
    ("GET", "/library"),
    ("GET", "/albums/of"),
    ("GET", "/albums/{key}"),
    ("GET", "/albums/{key}/songs"),
    ("POST", "/albums/{key}/get"),
    ("GET", "/folder"),  # (your music folder is everyone's: web/folder)
    ("GET", "/quality"),
    ("GET", "/lyrics"),
    ("GET", "/library/graphs"),
    ("GET", "/quality/graphs"),
    ("GET", "/jobs/now"),
    ("GET", "/account/tokens"),
    ("GET", "/account/recorders"),
    ("GET", "/playlists"),
    ("GET", "/sync"),
    ("GET", "/account"),
    ("POST", "/account/tokens"),
    ("POST", "/account/tokens/{token_id}/revoke"),
    ("POST", "/account/sessions/end-others"),
    ("POST", "/logout"),
    ("GET", "/accounts"),
    ("POST", "/accounts/spotify/login"),
    ("GET", "/accounts/spotify/callback"),
    ("POST", "/accounts/spotify/paste"),
    ("POST", "/accounts/spotify/disconnect"),
    ("POST", "/accounts/soundcloud"),
    ("POST", "/accounts/soundcloud/disconnect"),
    ("POST", "/accounts/youtube"),
    ("POST", "/accounts/youtube/disconnect"),
    ("POST", "/accounts/deezer"),
    ("POST", "/accounts/deezer/disconnect"),
    ("GET", "/sources"),
    ("GET", "/sources/found/{service}"),
    ("GET", "/sources/other"),
    ("POST", "/sources/follow"),
    ("POST", "/sources/add"),
    ("GET", "/artists"),
    ("GET", "/artists/find"),
    ("GET", "/artists/cards"),
    ("POST", "/artists/offer"),
    ("GET", "/artists/named"),  # (where a song's artists lead: the user's songs of them, and Follow)
    ("GET", "/artists/named/follow"),
    ("GET", "/artists/{aid}"),  # (an artist's page; their settings: their followers, an admin: web/artists)
    ("GET", "/artists/{aid}/platforms"),
    ("GET", "/artists/{aid}/discography"),
    ("GET", "/artists/{aid}/releases/{rid}"),
    ("POST", "/artists/{aid}/releases/{rid}/choose"),
    ("POST", "/artists/{aid}/releases/{rid}/get"),
    ("POST", "/artists/{aid}/settings"),
    ("GET", "/artists/{aid}/pictures"),
    ("POST", "/artists/{aid}/picture"),
    ("GET", "/missing"),
    ("GET", "/song"),
    ("GET", "/buy"),
    ("GET", "/discogs"),
    ("GET", "/discogs/release"),
    ("GET", "/discover"),
    ("GET", "/search/quick"),
    ("GET", "/discover/results"),
    ("GET", "/discover/wished"),
    ("GET", "/discover/preview"),
    ("GET", "/discover/listen"),
    ("POST", "/discover/{sid}/get"),
    ("POST", "/discover/{sid}/forget"),
    ("GET", "/lists/{key:path}"),
    ("POST", "/held/choose"),  # (a list's songs: its followers choose, an admin for any list: web/held)
    ("POST", "/held/same"),
    ("POST", "/held/rule"),
    ("GET", "/held/match"),
    ("GET", "/held/play"),
    ("GET", "/player/like"),  # (their hearts and plays in Navidrome, as them: web/listening)
    ("POST", "/player/like"),
    ("POST", "/player/played"),
    ("GET", "/player/queue"),  # (the player: the songs of their own lists: web/player)
    ("GET", "/player/audio"),
    ("GET", "/player/warm"),  # (the next song's smaller copy, made ahead)
    ("GET", "/player/cover"),
    ("GET", "/player/feel"),
    ("GET", "/player/wave"),
    ("GET", "/player/lyrics"),
    ("GET", "/player/headphones"),
    ("GET", "/player/headphones/filters"),
    ("GET", "/songs/menu"),  # (a song's menu, the user's own playlists: web/songmenu, web/unreleased)
    ("POST", "/playlists/new"),
    ("POST", "/playlists/add"),
    ("GET", "/playlists/combine"),  # (their combined playlists, of playlists they sync: web/combined)
    ("POST", "/playlists/combine"),
    ("POST", "/playlists/combined/{key}/playlist"),
    ("POST", "/playlists/combined/{key}/delete"),
    ("POST", "/unreleased/{key}/rename"),
    ("POST", "/unreleased/{key}/delete"),
    ("POST", "/unreleased/{key}/remove"),
    ("POST", "/unreleased/{key}/song"),
    ("POST", "/unreleased/{key}/order"),
    ("POST", "/unreleased/{key}/playlist"),
    ("GET", "/exports/estimate"),  # (a user's own downloads of their lists, an admin's of any: web/exports)
    ("POST", "/exports"),
    ("GET", "/exports/panel"),
    ("GET", "/exports/{export_id}/download"),
    ("POST", "/exports/{export_id}/link"),
    ("POST", "/exports/{export_id}/unlink"),
    ("POST", "/exports/{export_id}/delete"),
    ("GET", "/activity"),
    ("GET", "/accounts/line"),
    ("GET", "/jobs"),
    ("GET", "/changes"),
    ("GET", "/availability"),
}
PERMITTED: dict[tuple[str, str], str] = {  # (method, route path) -> permission (auth.PERMISSIONS)
    ("GET", "/review"): "review",
    ("GET", "/review/{event_id}/audio"): "review",
    ("GET", "/review/{event_id}/preview"): "review",
    ("GET", "/review/{event_id}/copy"): "review",
    ("POST", "/review/confirm-all"): "review",
    ("POST", "/review/{event_id}"): "review",
    ("POST", "/review/{event_id}/discard-all"): "review",
    ("POST", "/review/{event_id}/revert"): "review",
    ("GET", "/folder/match"): "review",
    ("POST", "/folder/pick"): "review",
    ("POST", "/buy/link"): "upload",  # where a short link leads, for a song of the user's (web/pages)
    ("GET", "/missing/upload"): "upload",
    ("POST", "/missing/upload/{batch}/file"): "upload",
    ("POST", "/missing/upload/{batch}/import"): "upload",
    ("POST", "/missing/upload/{batch}/cancel"): "upload",
    ("GET", "/unreleased/upload"): "upload",  # unreleased songs (web/unreleased)
    ("POST", "/unreleased/upload/{batch}/file"): "upload",
    ("POST", "/unreleased/upload/{batch}/{n}/check"): "upload",
    ("POST", "/unreleased/upload/{batch}/import"): "upload",
    ("GET", "/unreleased/{key}/song/edit"): "upload",
    ("POST", "/unreleased/{key}/song/edit"): "upload",
    ("GET", "/unreleased/cover"): "upload",
    ("POST", "/songs/{key:path}/search"): "run",
    ("POST", "/songs/{key:path}/close-remove"): "review",
    ("POST", "/jobs/mine"): "run",
    ("GET", "/recorders/connect"): "upload",  # recording puts files into the library
    ("POST", "/recorders/connect"): "upload",
    ("POST", "/recorders/{recorder_id}/rename"): "upload",
    ("POST", "/songs/{key:path}/spotify-again"): "upload",
    ("POST", "/songs/{key:path}/origin-again"): "upload",
    ("POST", "/recorders/{recorder_id}/disconnect"): "upload",
    ("GET", "/recordings/new"): "upload",
    ("POST", "/recordings"): "upload",
    ("POST", "/recordings/again"): "upload",
    ("GET", "/recordings/panel"): "upload",
    ("POST", "/recordings/{session_id}/{action}"): "upload",
    ("GET", "/api/recorder/export"): "upload",
}
NO_NAVIDROME = "Echolot does not know Navidrome's address yet: set ECHOLOT_NAVIDROME_URL and restart it."


def _identify(request: Request) -> tuple[auth.User | None, str, str, bool]:
    """(user, via: 'session' | 'token' | '', CSRF token, public path)."""
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        path = request.url.path
        public = path in PUBLIC or path.startswith(("/static/", "/rest/", "/share/"))
        public = public or (path.startswith("/api/recorder/") and path != "/api/recorder/export")
        if path == "/metrics":
            public = options.get(con, options.Metrics).public
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            user = auth.token_user(con, header[7:].strip())
            return user, "token" if user else "", "", public
        s = auth.session(con, request.cookies.get(auth.COOKIE, ""))
        if s:
            return s.user, "session", s.csrf, public
        return None, "", "", public


# every answer: no type sniffing, in no other site's frame (the player frames Echolot's own pages), no address to
# other sites
SECURE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "same-origin",
}


async def secure_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    for name, value in SECURE_HEADERS.items():
        response.headers.setdefault(name, value)
    return _out_of_frame(request, response)


def _out_of_frame(request: Request, response: Response) -> Response:
    """A framed page (the player's page frame, static/player.js) sent on to another site, as a login at Spotify
    is: that site refuses a frame, so the whole window goes there (the answer's cookies kept)."""
    where = response.headers.get("location", "")
    there = urllib.parse.urlsplit(where).netloc
    framed = request.headers.get("sec-fetch-dest") == "iframe" and 300 <= response.status_code < 400
    if not framed or not there or there == request.url.netloc:
        return response
    address = json.dumps(where).replace("<", "\\u003c")
    out = HTMLResponse(f"<!doctype html><script>top.location.replace({address})</script>")
    for cookie in response.headers.getlist("set-cookie"):
        out.headers.append("set-cookie", cookie)
    for name, value in SECURE_HEADERS.items():
        out.headers.setdefault(name, value)
    return out


async def authenticate(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    user, via, csrf, public = await run_in_threadpool(_identify, request)
    request.state.user, request.state.via, request.state.csrf, request.state.public = user, via, csrf, public
    if user is None and not public:
        if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
            target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse("/login?" + urllib.parse.urlencode({"next": target}), status_code=303)
        out = "You are logged out. Reload the page and log in again."  # (a page's own request shows it)
        api = "Log in first, or send Authorization: Bearer <API token>."
        return JSONResponse(
            {"detail": out if request.headers.get("hx-request") else api},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await call_next(request)


async def csrf_protect(request: Request) -> None:
    """Changing requests of a browser session must carry the session's CSRF token."""
    if request.method not in UNSAFE or getattr(request.state, "via", "") != "session":
        return
    token = request.headers.get("x-csrf-token")
    if token is None:
        form = await request.form()  # cached for the endpoint
        value = form.get("csrf_token")
        token = value if isinstance(value, str) else None
    if not token or not hmac.compare_digest(token, request.state.csrf):
        raise HTTPException(403, "The page was out of date. Reload it and try again.")


async def allowed(request: Request) -> None:
    """403 unless the user may use this route (see the module docstring)."""
    user: auth.User | None = getattr(request.state, "user", None)
    if user is None or user.admin or getattr(request.state, "public", False):
        return  # no user: authenticate only lets public paths through
    route = request.scope.get("route")
    method = "GET" if request.method == "HEAD" else request.method
    key = (method, getattr(route, "path", request.url.path))
    if key in USER:
        return
    need = PERMITTED.get(key)
    if need and user.can(need):
        return
    raise HTTPException(
        403, f"That needs the {need} permission: an admin can give it under Users." if need else "That is for admins."
    )


def set_session_cookie(request: Request, response: Response, con: sqlite3.Connection, user: auth.User) -> None:
    days = options.get(con, options.Auth).session_days
    token = auth.create_session(con, user, days)
    secure = request.url.scheme == "https"
    response.set_cookie(auth.COOKIE, token, max_age=days * 86400, secure=secure, httponly=True, samesite="lax")


@router.get("/login", response_class=HTMLResponse, response_model=None)
def login_page(request: Request, con: DB, next: str = "/") -> Response:
    if getattr(request.state, "user", None):
        return RedirectResponse(safe_next(next), status_code=303)
    return _login_page(request, con, 200, next=next)


def _login_page(request: Request, con: sqlite3.Connection, status_code: int, **extra: object) -> Response:
    ready = bool(navidrome.address(con))
    notice = "" if ready else NO_NAVIDROME  # (a state, shown on the card; what a login said is a toast)
    first = ready and not con.execute("SELECT 1 FROM users").fetchone()  # nobody logged in yet: a new install
    return page(request, "login.html", status_code, ready=ready, first=first, notice=notice, **extra)


@router.post("/login", response_class=HTMLResponse, response_model=None)
def login(
    request: Request,
    con: DB,
    name: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
) -> Response:
    throttle: auth.Throttle = request.app.state.throttle
    client = request.client.host if request.client else "?"
    if wait := throttle.wait(client, name):
        error = f"Too many failed logins. Try again in {int(wait / 60) + 1} min."
        return _login_page(request, con, 429, next=next, name=name, error=error)
    url = navidrome.address(con)
    if not url:
        return _login_page(request, con, 503, next=next, name=name)
    try:
        found = navidrome.login(url, name.strip(), password) if name.strip() and password else None
    except navidrome.NavidromeError as e:
        log.warning("login of %r: %s", name, e)
        error = "Navidrome is not reachable: try again in a moment."
        return _login_page(request, con, 502, next=next, name=name, error=error)
    if found is None:
        throttle.failed(client, name)
        log.warning("failed login for %r from %s", name, client)
        return _login_page(request, con, 400, next=next, name=name, error="Wrong user name or password.")
    account, navidrome_admin, navidrome_id = found
    try:
        user = auth.logged_in(con, account, navidrome_id, navidrome_admin)
    except sqlite3.IntegrityError:
        error = f"Another Echolot user is called {account}: ask an admin."
        return _login_page(request, con, 409, next=next, name=name, error=error)
    if user.admin and (adopted := sources.adopt(con)):
        log.info("adopted at %s's login: %s", user.name, adopted)
    if user.admin and navidrome_admin and not request.app.state.vault.get(con, navidrome.SERVICE_PASSWORD):
        request.app.state.service_offers[user.id] = (account, password)  # in memory until answered (admin.py)
    throttle.passed(client, name)
    target = safe_next(next)
    if setup.open_for(con, user):  # (a new install)
        setup.begin(request, con)
        target = "/setup" if target == "/" else target
    response = RedirectResponse(target, status_code=303)
    set_session_cookie(request, response, con, user)
    return response


@router.post("/logout")
def logout(request: Request, con: DB) -> RedirectResponse:
    auth.end_session(con, request.cookies.get(auth.COOKIE, ""))
    if user := getattr(request.state, "user", None):
        request.app.state.service_offers.pop(user.id, None)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.COOKIE, path="/")
    return response
