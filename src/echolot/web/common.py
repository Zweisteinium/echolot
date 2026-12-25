"""Shared web helpers: a DB connection per request, page rendering, static assets, redirects."""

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

ROWS = 100  # a long table's rows at first and per scroll (static/page.js loads the next before the end shows)


def get_db(request: Request) -> Iterator[Connection]:
    """The request's connection; a request that changed the database drops the shared figures (cache). Not a page that
    only noted what it showed (a search keeps the songs it offers): Home would be slow after every search."""
    con = db.connect(request.app.state.settings.db_path)
    try:
        yield con
    finally:
        changed = con.total_changes and request.method not in ("GET", "HEAD")
        con.close()
        if changed:
            cache.clear()


DB = Annotated[Connection, Depends(get_db, scope="function")]  # (closed before the response: the next page is fresh)


def page(request: Request, template: str, status_code: int = 200, **context: Any) -> HTMLResponse:
    """Render with the flash messages (?ok=, ?error=), the user and the CSRF token."""
    context.setdefault("ok", request.query_params.get("ok", ""))
    context.setdefault("error", request.query_params.get("error", ""))
    csrf = getattr(request.state, "csrf", "")
    context.setdefault("user", getattr(request.state, "user", None))
    if not template.startswith("_"):  # a whole page (fragments start with _): the sidebar's counts and lines
        for name, value in sidebar(request, context["user"]).items():
            context.setdefault(name, value)
        offer = request.app.state.service_offers.get(getattr(context["user"], "id", None))
        context.setdefault("service_offer", offer[0] if offer else "")
    context["csrf_token"] = csrf
    context["csrf_input"] = Markup(f'<input type="hidden" name="csrf_token" value="{escape(csrf)}">')
    templates = request.app.state.templates
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def sidebar(request: Request, user: Any) -> dict[str, Any]:
    """The sidebar's parts, rendered with the page so they stay put from page to page: the counts, shared by all
    pages (web/cache), Missing, Buy, Discogs (None while it is off), the songs waiting in Review and the songs of the
    user's lists waiting for their choice (Playlists, Artists); the jobs line;
    the services' last line (accounts.connection_line renews it once the page has loaded)."""
    if user is None:
        return {}
    from echolot.library import review, takes
    from echolot.web import jobs, pages, stats

    library = request.app.state.settings.library_dir
    with contextlib.closing(db.connect(request.app.state.settings.db_path)) as con:
        uid = stats.scope(user)
        counts: dict[str, int | None] = dict(cache.get(con, pages.library_tabs, uid))
        counts["asks"] = cache.get(con, takes.asks, user.id)  # (their lists' songs waiting for their choice)
        counts["artist_asks"] = cache.get(con, takes.asks, user.id, True)
        if library is not None and user.can("review"):
            waiting = cache.get(con, review.waiting_count, library.parent, uid)
            counts["review"] = waiting
        now = jobs.status(request, con)
    jobs_now = {"tasks": now["tasks"], "paused": now["paused"], "health": now["health"]}
    services = request.app.state.service_lines.get(user.id)
    return {"nav_counts": counts, "jobs_now": jobs_now, "services_line": services}


def asset_urls(folder: Path) -> Callable[[str], str]:
    """/static/<name>?v=<content hash>, so no cache serves an old file after an update."""
    versions = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:10] for p in folder.iterdir() if p.is_file()}
    return lambda name: f"/static/{name}?v={versions[name]}"


@functools.cache
def packed(path: str, coding: str) -> bytes:
    """A script or style sheet compressed as far as it goes, once: 0.3 s for the largest."""
    data = Path(path).read_bytes()
    return brotli.compress(data) if coding == "br" else gzip.compress(data)


class Assets(StaticFiles):
    """Static files; a hashed address (asset_urls) never changes, so it is cached for a year. Scripts and style sheets
    go out compressed (packed), as Brotli where the browser takes it (over https), 15 % smaller than gzip."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if b"v=" not in scope.get("query_string", b"") or response.status_code != 200:
            return response
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        taken = Headers(scope=scope).get("accept-encoding", "")
        coding = next((c for c in ("br", "gzip") if c in taken), None)
        if coding is None or scope["method"] != "GET" or not path.endswith((".js", ".css")):
            return response
        data = await run_in_threadpool(packed, str(response.path), coding)
        kept = {name: response.headers[name] for name in ("cache-control", "etag", "last-modified")}
        headers = kept | {"content-encoding": coding, "vary": "Accept-Encoding"}
        return Response(data, media_type=response.media_type, headers=headers)


class Back(NamedTuple):
    """A page's back link: the name and address of the page it was opened from, and that page's menu item."""

    name: str
    href: str
    nav: str


PLACES = {  # the pages a back link leads to (came_from): name, menu item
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
    """The back link of a page opened from another (a list, a song): the page it came from (the Referer, on this
    site), with its query, when that is one of PLACES or a playlist's, artist's or song's page; else `home` (one of
    PLACES, or any page as a Back). The menu goes on showing that page. The page itself (its tabs, a form sent back
    to it) does not count."""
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
    """The back link to a playlist's page (its title), an artist's (their name, once followed), one of their releases
    or a song's; None for another page."""
    user = getattr(request.state, "user", None)
    if path == "/song":
        return Back("Song", href, "library")
    if path == "/artists/named":
        name = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("name", [""])[0].strip()
        return Back(name or "Artist", href, "artists")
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
    return Back(lst["title"] or "Playlist", href, "artists" if artists.artist_of(key) else "library") if lst else None


def safe_next(target: str) -> str:
    """A path on this site to go on to, or / (never another site's address)."""
    return target if target.startswith("/") and not target.startswith("//") else "/"


def back(path: str, **message: str) -> RedirectResponse:
    """Redirect to `path` (may end in #section) with ok=… or error=…."""
    path, _, section = path.partition("#")
    query = urllib.parse.urlencode(message)
    joined = f"{path}{'&' if '?' in path else '?'}{query}" if query else path
    return RedirectResponse(joined + (f"#{section}" if section else ""), status_code=303)
