"""Shared web helpers."""

import contextlib
import functools
import gzip
import hashlib
import urllib.parse
from collections.abc import Callable, Iterator
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, Any, NamedTuple

import brotli
from fastapi import Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from markupsafe import Markup, escape
from starlette.datastructures import Headers
from starlette.types import Scope

from echolot import db
from echolot.web import cache

ROWS = 100  # rows at first and per scroll of a long table (static/page.js)


def get_db(request: Request) -> Iterator[Connection]:
    """A request that changed the database drops the shared figures. Not one that only noted what it showed (search):
    Home would be slow after every search."""
    con = db.connect(request.app.state.settings.db_path)
    try:
        yield con
    finally:
        changed = con.total_changes and request.method not in ("GET", "HEAD")
        con.close()
        if changed:
            cache.clear()


DB = Annotated[
    Connection, Depends(get_db, scope="function")
]  # closed before the response, so the next page sees the change


def page(request: Request, template: str, status_code: int = 200, **context: Any) -> HTMLResponse:
    """Render with flash messages (?ok=, ?error=), user and CSRF token."""
    context.setdefault("ok", request.query_params.get("ok", ""))
    context.setdefault("error", request.query_params.get("error", ""))
    csrf = getattr(request.state, "csrf", "")
    context.setdefault("user", getattr(request.state, "user", None))
    if not template.startswith("_"):  # fragments start with _
        for name, value in sidebar(request, context["user"]).items():
            context.setdefault(name, value)
        offer = request.app.state.service_offers.get(getattr(context["user"], "id", None))
        context.setdefault("service_offer", offer[0] if offer else "")
    context["csrf_token"] = csrf
    context["csrf_input"] = Markup(f'<input type="hidden" name="csrf_token" value="{escape(csrf)}">')
    templates = request.app.state.templates
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def sidebar(request: Request, user: Any) -> dict[str, Any]:
    """The sidebar, rendered with the page so it stays put between pages."""
    if user is None:
        return {}
    from echolot.library import review, takes
    from echolot.web import jobs, pages, stats

    library = request.app.state.settings.library_dir
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        uid = stats.scope(user)
        counts: dict[str, int | None] = dict(cache.get(con, pages.library_tabs, uid))
        counts["asks"] = cache.get(con, takes.asks, user.id)  # songs waiting for the user's choice
        counts["artist_asks"] = cache.get(con, takes.asks, user.id, True)
        if library is not None and user.can("review"):
            waiting = cache.get(con, review.waiting_count, library.parent, uid)
            counts["review"] = waiting
        now = jobs.status(request, con)
    jobs_now = {"tasks": now["tasks"], "paused": now["paused"], "health": now["health"]}
    services = request.app.state.service_lines.get(user.id)
    return {"nav_counts": counts, "jobs_now": jobs_now, "services_line": services}


def asset_urls(folder: Path) -> Callable[[str], str]:
    """/static/<name>?v=<content hash>, so no cache serves an old file."""
    versions = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:10] for p in folder.iterdir() if p.is_file()}
    return lambda name: f"/static/{name}?v={versions[name]}"


def build_of(*folders: Path) -> str:
    """What a browser holds of Echolot, scripts and pages, as one hash. An open app compares it (static/player.js)."""
    files = sorted(p for folder in folders for p in folder.iterdir() if p.is_file())
    return hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()[:10]


@functools.cache
def packed(path: str, coding: str) -> bytes:
    """0.3 s for the largest, so once."""
    data = Path(path).read_bytes()
    return brotli.compress(data) if coding == "br" else gzip.compress(data)


class Assets(StaticFiles):
    """A hashed address never changes: cached a year. Scripts, styles and data go out compressed, Brotli (15 % smaller
    than gzip) where the browser takes it, which is only over https."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if b"v=" not in scope.get("query_string", b"") or response.status_code != 200:
            return response
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        taken = Headers(scope=scope).get("accept-encoding", "")
        coding = next((c for c in ("br", "gzip") if c in taken), None)
        if coding is None or scope["method"] != "GET" or not path.endswith((".js", ".css", ".bin")):
            return response
        data = await run_in_threadpool(packed, str(response.path), coding)
        kept = {name: response.headers[name] for name in ("cache-control", "etag", "last-modified")}
        headers = kept | {"content-encoding": coding, "vary": "Accept-Encoding"}
        return Response(data, media_type=response.media_type, headers=headers)


class Back(NamedTuple):
    """A page's back link and the menu item it keeps."""

    name: str
    href: str
    nav: str


PLACES = {  # pages a back link leads to: name, menu item
    "/": ("Home", "home"),
    "/search": ("Search", "search"),
    "/sync": ("Sync", "sync"),
    "/artists": ("Artists", "artists"),
    "/library": ("Library", "library"),
    "/quality": ("Quality", "quality"),
    "/lyrics": ("Lyrics", "quality"),
    "/review": ("Review", "review"),
    "/missing": ("Missing", "missing"),
    "/buy": ("Buy", "buy"),
    "/discogs": ("Discogs", "discogs"),
    "/jobs": ("Jobs", "jobs"),
    "/activity": ("History", "activity"),
    "/changes": ("Changes", "changes"),
    "/availability": ("Availability", "availability"),
    "/account": ("Your account", "account"),
    "/users": ("Users", "users"),
    "/settings": ("Server settings", "settings"),
    "/setup": ("Setup", "settings"),
}


def came_from(request: Request, home: str | Back = "/library") -> Back:
    """The back link to the page this one was opened from (Referer, same site), else `home`. The page itself does not
    count."""
    ref = urllib.parse.urlsplit(request.headers.get("referer", ""))
    href = ref.path + (f"?{ref.query}" if ref.query else "")
    if ref.netloc == request.url.netloc and ref.path != request.url.path:
        if ref.path in PLACES:
            name, nav = PLACES[ref.path]
            return Back(name, href, nav)
        if opened := _page_of(request, ref.path, href):
            return opened
    if isinstance(home, Back):
        return home
    home_name, home_nav = PLACES[urllib.parse.urlsplit(home).path]
    return Back(home_name, home, home_nav)


def _page_of(request: Request, path: str, href: str) -> Back | None:
    user = getattr(request.state, "user", None)
    if path == "/song":
        return Back("Song", href, "library")
    if path == "/artists/named":
        name = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("name", [""])[0].strip()
        return Back(name or "Artist", href, "artists")
    if path.startswith("/artists/") and path.endswith("/songs"):
        return Back("All songs", href, "artists")
    if path.startswith("/artists/") and "/releases/" in path:
        return Back("Release", href, "artists")
    aid = path.removeprefix("/artists/") if path.removeprefix("/artists/").isdigit() else None
    if user is None or not (aid or path.startswith("/lists/")):
        return None
    from echolot.library import artists
    from echolot.web import stats

    key = artists.key_of(aid) if aid else urllib.parse.unquote(path.removeprefix("/lists/"))
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        lst = stats.get_list(con, key, None if aid else stats.scope(user))
    if aid:
        return Back(lst["title"] if lst and lst["title"] else "Artist", href, "artists")
    return Back(lst["title"] or "Playlist", href, "library") if lst else None


def safe_next(target: str) -> str:
    """A path on this site, else /."""
    return target if target.startswith("/") and not target.startswith("//") else "/"


def back(path: str, **message: str) -> RedirectResponse:
    path, _, section = path.partition("#")
    query = urllib.parse.urlencode(message)
    joined = f"{path}{'&' if '?' in path else '?'}{query}" if query else path
    return RedirectResponse(joined + (f"#{section}" if section else ""), status_code=303)
