"""The web UI and HTTP API."""

import contextlib
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from echolot import COMMIT, __version__, db, locks
from echolot.config import Settings
from echolot.jobs.bus import WorkerClient
from echolot.jobs.supervisor import Supervisor
from echolot.library import existing, facts, filing
from echolot.services import deezer, soulseek
from echolot.settings import auth, vault
from echolot.settings.sources import adopt
from echolot.web import (
    access,
    account,
    accounts,
    admin,
    albums,
    api,
    artist_songs,
    artists,
    cache,
    changes,
    combined,
    discography,
    discogs,
    discover,
    exports,
    folder,
    held,
    home,
    jobs,
    listening,
    pages,
    player,
    playlist,
    recorders,
    review,
    setup,
    songmenu,
    sources,
    stats,
    subsonic,
    unreleased,
    upload,
    users,
)
from echolot.web.common import Assets, asset_urls, build_of, came_from, page
from echolot.web.format import FILTERS, credit, pct, share
from echolot.web.pictures import in_file, thumb
from echolot.web.timing import Timing

HERE = Path(__file__).parent
log = logging.getLogger(__name__)
NO_PAGE = "There is no page at this address."
ODD_INPUT = "Something in that request is missing or not valid. Reload the page and try again."
BROKEN = "Echolot ran into an error. Try it again. If it stays, Echolot's log says why."
ROUTERS = (
    access,
    account,
    users,
    home,
    pages,
    player,
    listening,
    playlist,
    held,
    exports,
    folder,
    discogs,
    discography,
    discover,
    artists,
    artist_songs,
    subsonic,
    changes,
    jobs,
    review,
    upload,
    unreleased,
    songmenu,
    combined,
    recorders,
    sources,
    accounts,
    admin,
    setup,
    albums,
    api,
)


def _prepare(settings: Settings) -> None:
    """The slow figures of who was here lately, so their first page after a start is quick."""
    with contextlib.closing(db.connect(settings.db_path)) as con:
        for uid in {stats.scope(user) for user in auth.here_lately(con)}:
            for figures in (stats.library_lists, stats.overview, stats.albums_to_find, stats.quick_index):
                cache.get(con, figures, uid)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    locks.setup(settings.data_dir)
    db.init(settings.db_path)
    secrets = vault.Vault.from_env(settings.data_dir)  # a wrong key stops Echolot here
    con = db.connect(settings.db_path)
    if settings.library_dir is not None:
        try:
            filing.Paths(settings.library_dir.parent).create()
        except OSError as e:  # a read-only test copy
            log.warning("folders not created: %s", e)
    try:
        facts.check(con)
        if settings.library_dir is not None:
            existing.setup(con, settings.library_dir.parent)  # your music folder is never written
        with con:
            secrets.claim(con)
        if not secrets.owns(con):
            log.warning("vault: this database belongs to another Echolot (a copy): that one renews SoundCloud logins")
        if adopted := adopt(con):  # lists from before users had lists go to the oldest admin
            log.info("adopted: %s", adopted)
        if account := soulseek.first_account(con, secrets, settings.daemon_dir):
            log.info("Soulseek: a new account for the daemon, %s", account)
    except OSError as e:  # daemon folder not writable: the account is set by hand
        log.warning("no Soulseek account made: %s", e)
    finally:
        con.close()
    worker = WorkerClient(settings)  # jobs run in their own process (jobs/supervisor.py)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        supervisor = Supervisor(settings) if settings.worker else None
        if supervisor:
            supervisor.start()
        if cache.WARM:
            threading.Thread(target=_prepare, args=(settings,), daemon=True, name="prepare").start()
        yield
        if supervisor:
            await run_in_threadpool(supervisor.stop)

    csrf = [Depends(access.csrf_protect), Depends(access.allowed)]
    docs = {"docs_url": "/api/docs", "redoc_url": None}
    app = FastAPI(title="Echolot", version=__version__, lifespan=lifespan, dependencies=csrf, **docs)
    app.state.settings, app.state.worker = settings, worker
    app.state.vault, app.state.throttle = secrets, auth.Throttle()
    app.state.service_offers = {}  # user id -> (Navidrome name, password) offered as service account
    app.state.service_lines = {}  # user id -> last services line
    app.middleware("http")(access.authenticate)
    app.middleware("http")(access.secure_headers)
    # around the app's middlewares; Starlette skips audio, images, streams and ranges
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
    app.add_middleware(Timing)  # around everything
    app.mount("/static", Assets(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(FILTERS, thumb=thumb, in_file=in_file)
    templates.env.globals.update(pct=pct, percent=share, tier_counts=stats.tier_counts, tiers=stats.TIERS)
    templates.env.globals.update(why=stats.why, plainly=stats.plainly, outcome=stats.outcome)
    templates.env.globals.update(unavailable=stats.unavailable, to_bandcamp=stats.to_bandcamp)
    templates.env.globals.update(version=__version__, commit=COMMIT)
    templates.env.globals["credit"] = credit
    templates.env.globals["asset"] = asset_urls(HERE / "static")
    build = templates.env.globals["build"] = build_of(HERE / "static", HERE / "templates")
    templates.env.globals["at_home"] = player.at_home  # Automatic streaming quality: original files at home
    app.state.templates = templates
    for module in ROUTERS:
        app.include_router(module.router)
    app.include_router(recorders.api)

    def error_page(request: Request, status: int, message: str) -> Response:
        crumb = came_from(request, "/")
        return page(request, "error.html", status, message=message, status=status, crumb=crumb, nav=crumb.nav)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        """Error page for browsers, JSON for scripts."""
        if exc.status_code >= 400 and "text/html" in request.headers.get("accept", ""):
            message = NO_PAGE if exc.detail in ("Not Found", "Method Not Allowed") else exc.detail
            # counts for the navigation: off the loop
            return await run_in_threadpool(error_page, request, exc.status_code, message)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def odd_input(request: Request, exc: RequestValidationError) -> Response:
        """Scripts learn which field, a page's request gets a sentence."""
        if "text/html" in request.headers.get("accept", "") or request.headers.get("hx-request"):
            return await http_error(request, HTTPException(422, ODD_INPUT))
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(deezer.DeezerError)
    async def deezer_away(request: Request, exc: deezer.DeezerError) -> Response:
        log.info("%s: %s", request.url.path, exc)
        return await http_error(request, HTTPException(502, "Deezer did not answer. Try it again in a minute."))

    @app.exception_handler(Exception)
    async def broken(request: Request, exc: Exception) -> Response:
        """A bug (logged): as http_error, plain JSON if even the error page fails."""
        try:
            response = await http_error(request, HTTPException(500, BROKEN))
        except Exception:
            response = JSONResponse({"detail": BROKEN}, status_code=500)
        response.headers.update(access.SECURE_HEADERS)  # this answer passes no middleware
        return response

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(HERE / "static" / "favicon.ico", headers={"Cache-Control": "max-age=86400"})

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """The web server's health, the worker's state beside it."""
        state = {"status": "ok", "version": __version__, "commit": COMMIT, "build": build}
        return state | {"worker": worker.health().word}

    return app
