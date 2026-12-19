"""Shared web helpers: a DB connection per request, page rendering, static assets, redirects."""

import hashlib
import urllib.parse
from collections.abc import Callable, Iterator
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, Any, NamedTuple

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from markupsafe import Markup, escape
from starlette.types import Scope

from echolot import db
from echolot.web import cache


def get_db(request: Request) -> Iterator[Connection]:
    """The request's connection; a request that changed the database drops the shared figures (cache)."""
    con = db.connect(request.app.state.settings.db_path)
    try:
        yield con
    finally:
        changed = con.total_changes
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
    con = db.connect(request.app.state.settings.db_path)
    try:
        uid = stats.scope(user)
        counts: dict[str, int | None] = dict(cache.get(con, pages.library_tabs, uid))
        counts["asks"] = cache.get(con, takes.asks, user.id)  # (their lists' songs waiting for their choice)
        counts["artist_asks"] = cache.get(con, takes.asks, user.id, True)
        if library is not None and user.can("review"):
            waiting = cache.get(con, review.waiting_count, library.parent, uid)
            counts["review"] = waiting
        now = jobs.status(request, con)
    finally:
        con.close()
    jobs_now = {"tasks": now["tasks"], "paused": now["paused"], "health": now["health"]}
    services = request.app.state.service_lines.get(user.id)
    return {"nav_counts": counts, "jobs_now": jobs_now, "services_line": services}


def asset_urls(folder: Path) -> Callable[[str], str]:
    """/static/<name>?v=<content hash>, so no cache serves an old file after an update."""
    versions = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:10] for p in folder.iterdir() if p.is_file()}
    return lambda name: f"/static/{name}?v={versions[name]}"


class Assets(StaticFiles):
    """Static files; a hashed address (asset_urls) never changes, so it is cached for a year."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if b"v=" in scope.get("query_string", b"") and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class Back(NamedTuple):
    """A page's back link: the name and address of the page it was opened from, and that page's menu item."""

    name: str
    href: str
    nav: str


PLACES = {  # the pages a back link leads to (came_from): name, menu item
    "/": ("Home", "home"),
    "/search": ("Search", "search"),
    "/playlists": ("Playlists", "playlists"),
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
}


def came_from(request: Request, home: str | Back = "/library") -> Back:
    """The back link of a page opened from another (a list, a song): the page it came from (the Referer, on this
    site), with its query, when that is one of PLACES; else `home` (one of PLACES, or any page as a Back). The menu
    goes on showing that page."""
    ref = urllib.parse.urlsplit(request.headers.get("referer", ""))
    if ref.netloc != request.url.netloc or ref.path not in PLACES:
        if isinstance(home, Back):
            return home
        ref = urllib.parse.urlsplit(home)
    name, nav = PLACES[ref.path]
    return Back(name, ref.path + (f"?{ref.query}" if ref.query else ""), nav)


def safe_next(target: str) -> str:
    """A path on this site to go on to, or / (never another site's address)."""
    return target if target.startswith("/") and not target.startswith("//") else "/"


def back(path: str, **message: str) -> RedirectResponse:
    """Redirect to `path` (may end in #section) with ok=… or error=…."""
    path, _, section = path.partition("#")
    query = urllib.parse.urlencode(message)
    joined = f"{path}{'&' if '?' in path else '?'}{query}" if query else path
    return RedirectResponse(joined + (f"#{section}" if section else ""), status_code=303)
