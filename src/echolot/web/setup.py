"""The setup guide: what a new install needs, each step checked as it is now, with what to do where it does not work.
An admin of a new install lands here, until they finish it (meta setup). It stays reachable from Server settings."""

import os
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from echolot import db
from echolot.library import existing
from echolot.services import slskd, soulseek
from echolot.settings import auth, options, sources
from echolot.web import accounts, admin, folder
from echolot.web.common import DB, back, page

router = APIRouter(include_in_schema=False)
DONE = "setup"  # meta: 'done' once finished, and for every install from before the guide (db.MIGRATIONS)
ZONES = Path("/usr/share/zoneinfo/zone.tab")  # the country of each time zone


def open_for(con: sqlite3.Connection, user: auth.User | None) -> bool:
    """Whether this user has the guide still ahead."""
    return bool(user and user.admin and db.get_meta(con, DONE) != "done")


def country(request: Request) -> str:
    """The country a new install most likely stands in: its time zone's, else the browser's language's; '' unknown."""
    zone = os.environ.get("TZ", "")
    try:
        for line in ZONES.read_text().splitlines() if "/" in zone else ():
            if not line.startswith("#") and line.split("\t")[2] == zone:
                return line[:2]
    except (OSError, IndexError):
        pass
    found = re.match(r"[a-z]{2,3}-([A-Z]{2})\b", request.headers.get("accept-language", ""))
    return found.group(1) if found else ""


def begin(request: Request, con: sqlite3.Connection) -> None:
    """At an admin's login while no country is set: the likely one, so nobody starts in a wrong catalogue."""
    if options.raw(con, options.Spotify.SECTION) is None and (likely := country(request)):
        with con:
            options.update(con, options.Spotify, market=likely)


def _music(library: Path | None) -> dict[str, Any]:
    if library is None or not library.is_dir():
        return {"ok": False, "problem": "Echolot has no music folder. Set MUSIC in .env and start it again."}
    if not os.access(library, os.W_OK):
        return {"ok": False, "problem": "Echolot can't write there. Set PUID and PGID in .env to the folder's owner."}
    free = shutil.disk_usage(library).free
    return {"ok": True, "free": free, "low": free < accounts.LOW_DISK, "songs": int(free / 30e6)}


def _soulseek(request: Request, con: sqlite3.Connection) -> dict[str, Any]:
    opts, vault = options.get(con, options.Soulseek), request.app.state.vault
    client = slskd.connect(con, vault, opts, timeout=5) if opts.backend == "slskd" else None
    try:
        state = (client or soulseek.Daemon(opts.url, timeout=5)).status()
    except soulseek.DaemonError as e:
        return {"ok": False, "problem": str(e)}
    idle = bool(opts.user) and (state.get("state") or "None") == "None"  # (it logs in with the first search)
    return {"ok": bool(state.get("ready")) or idle, "user": opts.user}


def _steps(request: Request, con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    user, library = request.state.user, request.app.state.settings.library_dir
    problem = admin.service_state(request, con)
    offer = request.app.state.service_offers.get(user.id)
    yours = options.get(con, options.Existing).folder
    found = existing.suggest(library.parent) if library and library.is_dir() and not yours else []
    return {
        "music": _music(library),
        "navidrome": {"ok": not problem, "problem": problem, "mine": offer[0] if offer else ""},
        "soulseek": _soulseek(request, con),
        "country": {"ok": True, "market": options.get(con, options.Spotify).market},
        "yours": {"ok": bool(yours), "folder": yours, "found": found, "skipped": db.get_meta(con, folder.SKIPPED)},
        "songs": {"ok": bool(sources.user_lists(con, user.id)) or con.execute("SELECT 1 FROM songs").fetchone()},
    }


@router.get("/setup", response_class=HTMLResponse)
def guide(request: Request, con: DB) -> HTMLResponse:
    steps = _steps(request, con)
    needed = [steps[name]["ok"] for name in ("music", "navidrome", "soulseek")]
    return page(request, "setup.html", nav="settings", steps=steps, ready=all(needed), service_offer="")


@router.post("/setup/country")
def set_country(con: DB, market: Annotated[str, Form()]) -> RedirectResponse:
    try:
        with con:
            options.update(con, options.Spotify, market=market.strip().upper())
    except options.OptionsError:
        return back("/setup", error="Enter the country as two letters, like DE or US.")
    return back("/setup", ok="Country saved.")


@router.post("/setup/done")
def done(con: DB) -> RedirectResponse:
    with con:
        db.set_meta(con, DONE, "done")
    return back("/", ok="All set. Have fun!")
