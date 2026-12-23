"""The web UI and HTTP API: create_app wires the routers, the login check, the templates and the worker's process."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from echolot import COMMIT, __version__, db, locks
from echolot.config import Settings
from echolot.jobs.bus import WorkerClient
from echolot.jobs.supervisor import Supervisor
from echolot.library import existing, facts, filing
from echolot.services import soulseek
from echolot.settings import auth, vault
from echolot.settings.sources import adopt
from echolot.web import (
    access,
    account,
    accounts,
    admin,
    albums,
    api,
    artists,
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
from echolot.web.common import Assets, asset_urls, came_from, page
from echolot.web.format import FILTERS, credit, pct, share
from echolot.web.timing import Timing

HERE = Path(__file__).parent
log = logging.getLogger(__name__)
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
            existing.setup(con, settings.library_dir.parent)  # (your music folder: never written)
        with con:
            secrets.claim(con)
        if not secrets.owns(con):
            log.warning("vault: this database belongs to another Echolot (a copy): that one renews SoundCloud logins")
        if adopted := adopt(con):  # lists from before users had lists go to the oldest admin
            log.info("adopted: %s", adopted)
        if account := soulseek.first_account(con, secrets, settings.daemon_dir):
            log.info("Soulseek: a new account for the daemon, %s", account)
    except OSError as e:  # (the daemon folder not writable: the account is set by hand then)
        log.warning("no Soulseek account made: %s", e)
    finally:
        con.close()
    worker = WorkerClient(settings)  # the jobs run in a process of their own (jobs/supervisor.py)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        supervisor = Supervisor(settings) if settings.worker else None
        if supervisor:
            supervisor.start()
        yield
        if supervisor:
            await run_in_threadpool(supervisor.stop)

    csrf = [Depends(access.csrf_protect), Depends(access.allowed)]
    docs = {"docs_url": "/api/docs", "redoc_url": None}
    app = FastAPI(title="Echolot", version=__version__, lifespan=lifespan, dependencies=csrf, **docs)
    app.state.settings, app.state.worker = settings, worker
    app.state.vault, app.state.throttle = secrets, auth.Throttle()
    app.state.service_offers = {}  # user id -> (Navidrome name, password): offered as the service account
    app.state.service_lines = {}  # user id -> the sidebar's last services line (accounts.connection_line)
    app.middleware("http")(access.authenticate)
    app.middleware("http")(access.secure_headers)
    # around the app's middlewares; Starlette skips audio, images, streams and ranges
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
    app.add_middleware(Timing)  # around everything
    app.mount("/static", Assets(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(FILTERS)
    templates.env.globals.update(pct=pct, percent=share, tier_counts=stats.tier_counts, tiers=stats.TIERS)
    templates.env.globals.update(why=stats.why, plainly=stats.plainly, outcome=stats.outcome)
    templates.env.globals["unavailable_why"] = stats.UNAVAILABLE  # (a badge's hover text: why a source has no song)
    templates.env.globals.update(version=__version__, commit=COMMIT)
    templates.env.globals["credit"] = credit  # (a song's artists, each a link: _macros.credit_links)
    templates.env.globals["asset"] = asset_urls(HERE / "static")
    templates.env.globals["at_home"] = player.at_home  # (Streaming quality's Automatic: the files as they are)
    app.state.templates = templates
    for module in ROUTERS:
        app.include_router(module.router)
    app.include_router(recorders.api)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        """Browsers get an error page, scripts JSON."""
        if "text/html" in request.headers.get("accept", "") and exc.status_code in (400, 403, 404, 409):
            args = (request, "error.html", exc.status_code)  # (the page counts the navigation's: not on the loop)
            crumb = came_from(request, "/")
            context = {"message": exc.detail, "status": exc.status_code, "crumb": crumb, "nav": crumb.nav}
            return await run_in_threadpool(page, *args, **context)
        return await http_exception_handler(request, exc)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(HERE / "static" / "favicon.ico", headers={"Cache-Control": "max-age=86400"})

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """The web server answers (the container's health); the worker's state beside it."""
        return {"status": "ok", "version": __version__, "commit": COMMIT, "worker": worker.health().word}

    return app
