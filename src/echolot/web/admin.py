"""Server settings page and /api/config (admins only)."""

import hmac
import os
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from echolot import db
from echolot.jobs import schedule
from echolot.library import existing, sense
from echolot.services import discogs, navidrome, notify
from echolot.services import sense as container
from echolot.settings import configfile, options
from echolot.settings.sources import ConfigError
from echolot.web import accounts
from echolot.web.common import DB, back, page, safe_next

router = APIRouter()


YOURS_WHERE = "your music folder has to be in the music directory, beside Echolot's own folders."


def _yours(sent: dict[str, str]) -> options.Existing:
    try:
        return options.validate(options.Existing, sent)
    except options.OptionsError:
        raise options.OptionsError(YOURS_WHERE) from None


def _library(request: Request) -> Path | None:
    return request.app.state.settings.library_dir


def _settings_page(
    request: Request, con: sqlite3.Connection, typed: dict[str, str] | None = None, error: str = "", bad: str = ""
) -> HTMLResponse:
    """The settings; after a refused save (`typed`: the form as sent, `error`, `bad`: the field at fault) with
    what was typed, the error by its card and the field focused, so nothing has to be typed again."""
    rules, typed, last = schedule.rules(con), typed or {}, schedule.took(con)
    when = {n: typed.get(n, schedule.when_text(rules[n])) for n in schedule.BY_NAME}
    best = {n: schedule.BY_NAME[n].default for n in schedule.SCHEDULED}
    jobs = [(t, [(schedule.BY_NAME[n], when[n]) for n in t.jobs if n in schedule.SCHEDULED]) for t in schedule.TASKS]
    soulseek, files = options.get(con, options.Soulseek).model_dump(), options.get(con, options.Files).model_dump()
    soulseek |= {k: typed[k] for k in soulseek if k in typed}
    downloads, review = options.get(con, options.Exports).model_dump(), options.get(con, options.Review).model_dump()
    review["versions"] = typed.get("versions", review["versions"])
    yours = options.get(con, options.Existing).model_dump()
    yours |= {k: typed[f"existing_{k}"] for k in yours if f"existing_{k}" in typed}
    if "tags" in typed:  # (the page's first form: the files. The other one: Advanced)
        files |= {"gate_email": typed.get("gate_email", ""), "keep_hires": typed.get("keep_hires") == "1"}
        files |= {k: typed.get(k) == "1" for k in ("covers_as_listed", "lyrics")}
        files["tags"] = typed["tags"]
    if "export_cpu" in typed:
        downloads |= {k: typed[f"export_{k}"] for k in ("cpu", "keep_days") if f"export_{k}" in typed}
        downloads["links"] = typed.get("export_links") == "1"
    return page(
        request,
        "settings.html",
        nav="settings",
        status_code=422 if error else 200,
        form_error=error,
        advanced=typed.get("advanced") == "1",
        bad=bad,
        tasks=jobs,
        best={n: (schedule.when_text(rule), schedule.describe(rule)) for n, rule in best.items()},
        notes={n: _pace(schedule.BY_NAME[n], when[n], last) for n in schedule.SCHEDULED},
        groups=schedule.GROUPS,
        settings=request.app.state.settings,
        soulseek=soulseek,
        files=files,
        downloads=downloads,
        review=review,
        yours=yours,
        yours_found=existing.counts(con),
        yours_offer=existing.suggest(library.parent) if (library := _library(request)) and not yours["folder"] else [],
        metrics=options.get(con, options.Metrics),
        auth_options=options.get(con, options.Auth),
        navidrome=options.get(con, options.Navidrome),
        discogs=options.get(con, options.Discogs),
        genres=options.get(con, options.Genres),
        genres_state=_genres_state(request, con),
        discogs_token=request.app.state.vault.has(con, discogs.TOKEN),
        notify=options.get(con, options.Notify),
        notify_address=request.app.state.vault.has(con, notify.ADDRESS),
        notify_token=request.app.state.vault.has(con, notify.TOKEN),
        service_saved=request.app.state.vault.has(con, navidrome.SERVICE_PASSWORD),
        navidrome_env=os.environ.get("ECHOLOT_NAVIDROME_URL", ""),
        navidrome_ok=service_state(request, con),
        vault_source=request.app.state.vault.source,
        backup=db.last_backup(con, request.app.state.settings.db_path),
        s=accounts.status(request, con),  # for _soulseek.html
        has_daemon_dir=request.app.state.settings.daemon_dir is not None,
    )


def _pace(job: schedule.JobInfo, text: str, last: dict[str, float]) -> tuple[str, str]:
    """(tone, words) under a job's schedule field: 'bad' what can't be saved, else a warning or nothing."""
    try:
        rule = schedule.parse_when(text, job)
        schedule.check(job, rule, last.get(job.name))
    except ConfigError as err:
        return "bad", str(err)
    return "warn", schedule.advice(job, rule, last.get(job.name))


@router.get("/settings", response_class=HTMLResponse, include_in_schema=False)
def settings_page(request: Request, con: DB) -> HTMLResponse:
    return _settings_page(request, con)


@router.post("/settings/pace/{name}", response_class=HTMLResponse, include_in_schema=False)
async def settings_pace(request: Request, con: DB, name: str) -> HTMLResponse:
    """The words under a job's schedule field, as it is typed (settings.html)."""
    if name not in schedule.SCHEDULED:
        raise HTTPException(404, "No such job.")
    text = str((await request.form()).get(name, ""))
    tone, words = _pace(schedule.BY_NAME[name], text, schedule.took(con))
    return page(request, "_pace.html", name=name, tone=tone, words=words)


@router.post("/settings", include_in_schema=False)
async def settings_save(request: Request, con: DB) -> Response:
    form = await request.form()  # one field per job
    typed, bad = {k: str(v) for k, v in form.items() if k != "csrf_token"}, ""
    try:
        values, rules, last = {}, schedule.rules(con), schedule.took(con)
        for j in schedule.JOBS:
            if j.name in form and j.name in schedule.SCHEDULED:
                bad = j.name
                values[j.name] = schedule.parse_when(typed[j.name], j)
                if values[j.name] != rules[j.name]:  # (a third of its last run: schedule.least)
                    schedule.changed(j, values[j.name], last.get(j.name))
        bad = ""
        typed_soulseek = {k: form[k] for k in ("parallel", "upgrade_batch", "stall_minutes") if k in form}
        soulseek = options.validate(options.Soulseek, options.get(con, options.Soulseek).model_dump() | typed_soulseek)
        was = files = options.get(con, options.Files)
        if "tags" in form:  # (the Files card)
            checked = {k: form.get(k) == "1" for k in ("keep_hires", "covers_as_listed", "lyrics")}
            sent = {"gate_email": str(form.get("gate_email", "")), "tags": str(form["tags"])}
            files = options.validate(options.Files, checked | sent)
        switched = files.covers_as_listed != was.covers_as_listed
        versions = str(form.get("versions", options.get(con, options.Review).versions))
        review = options.validate(options.Review, {"versions": versions})
        was_yours = yours = options.get(con, options.Existing)
        if "existing_folder" in form:  # (the Your music folder card)
            bad = "existing_folder"
            sent = {"folder": str(form["existing_folder"]), "mode": str(form.get("existing_mode", was_yours.mode))}
            yours, bad = _yours(sent), ""
        downloads = options.get(con, options.Exports)
        if "export_cpu" in form:  # (the Downloads card)
            sent = {k: form[f"export_{k}"] for k in ("cpu", "keep_days") if f"export_{k}" in form}
            downloads = options.validate(options.Exports, {**sent, "links": form.get("export_links") == "1"})
        with con:
            schedule.store(con, values)
            options.put(con, soulseek)
            options.put(con, files)
            options.put(con, downloads)
            options.put(con, review)
            options.put(con, yours)
    except (ConfigError, options.OptionsError) as err:  # (the page asks the services: not on the event loop)
        return await run_in_threadpool(_settings_page, request, con, typed, str(err), bad)
    if switched:  # the files whose cover comes from another release now (jobs/covers.resync)
        request.app.state.worker.follow("covers")
    if yours != was_yours:  # (guarded here at once: library/existing.setup)
        if (library := request.app.state.settings.library_dir) is not None:
            existing.setup(con, library.parent)
        request.app.state.worker.trigger("existing")
        return back("/settings", ok="Settings saved. Your music folder is read next, under Jobs.")
    if files.tags != was.tags:  # (jobs/filetags)
        request.app.state.worker.trigger("filetags")
        return back("/settings", ok=f"Settings saved. {TAGS_NEXT[files.tags]}, under Jobs.")
    if switched:
        return back("/settings", ok="Settings saved. The covers that change come next, under Jobs.")
    return back("/settings#advanced" if typed.get("advanced") else "/settings", ok="Settings saved.")


TAGS_NEXT = {  # what the File tags job does next, after a switch
    "keep": "The files get their own tags back next",
    "clean": "The files are cleaned next",
    "reset": "The files are reset to release info next",
}


def service_state(request: Request, con: sqlite3.Connection) -> str:
    """'' when the Navidrome service account works, else what is wrong."""
    svc = navidrome.service(con, request.app.state.vault)
    if svc is None:
        return "Not set up: Echolot can't read Navidrome's users or set playlist owners."
    try:
        svc.users()
    except navidrome.NavidromeError as e:
        return str(e)
    return ""


MOVE_NAVIDROME = (
    "Not saved: to change Navidrome's address or service account, enter the service account's current password "
    "(or log in as a Navidrome admin)."
)


@router.post("/settings/access", include_in_schema=False)
def settings_access(
    request: Request,
    con: DB,
    session_days: Annotated[int, Form()],
    metrics_public: Annotated[bool, Form()] = False,
    navidrome_url: Annotated[str, Form()] = "",
    service_user: Annotated[str, Form()] = "",
    service_password: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Login length, /metrics, Navidrome's address and service account (empty password: keep). An address
    that does not answer is refused: nobody could log in."""
    url = navidrome_url.strip().rstrip("/")
    current, stored = options.get(con, options.Navidrome), request.app.state.vault.get(con, navidrome.SERVICE_PASSWORD)
    moved = url != current.url or (service_user.strip() or "admin") != current.service_user
    if (
        moved
        and stored
        and not request.state.user.navidrome_admin
        and not hmac.compare_digest(service_password, stored)
    ):
        # logins send every password to that address: moving it takes the service password, or a Navidrome admin
        return back("/settings", error=MOVE_NAVIDROME)
    if not url and not os.environ.get("ECHOLOT_NAVIDROME_URL"):
        return back("/settings", error="Not saved: without Navidrome's address nobody could log in.")
    if url and url != options.get(con, options.Navidrome).url and not navidrome.reachable(url):
        return back("/settings", error=f"Not saved: Navidrome does not answer at {url}, so logins would fail.")
    try:
        with con:
            options.update(con, options.Auth, session_days=session_days)
            options.update(con, options.Metrics, public=metrics_public)
            options.update(con, options.Navidrome, url=url, service_user=service_user.strip() or "admin")
    except options.OptionsError as err:
        return back("/settings", error=f"Not saved: {err}")
    if service_password:
        with con:
            request.app.state.vault.set(con, navidrome.SERVICE_PASSWORD, service_password)
        request.app.state.service_offers.clear()  # (no one needs them now: nor their passwords)
    problem = service_state(request, con)
    if problem:
        return back("/settings", error=f"Saved. The service account does not work yet: {problem}")
    return back("/settings", ok="Access settings saved. The service account works.")


@router.post("/settings/service/mine", include_in_schema=False)
def settings_service_mine(
    request: Request, con: DB, answer: Annotated[str, Form()] = "", next: Annotated[str, Form()] = "/"
) -> RedirectResponse:
    """The answer to the offer after a Navidrome admin's login: their own account as the service account. Echolot
    kept the password in memory since that login, so nobody types it twice."""
    offer, target = request.app.state.service_offers.pop(request.state.user.id, None), safe_next(next)
    if answer != "yes":
        return back(target)
    if offer is None:
        return back("/settings", error="That offer has expired. Enter the account here.")
    vault = request.app.state.vault
    if vault.get(con, navidrome.SERVICE_PASSWORD):
        return back(target, ok="Another admin has set the service account already.")
    name, password = offer
    with con:
        options.update(con, options.Navidrome, service_user=name)
        vault.set(con, navidrome.SERVICE_PASSWORD, password)
    if problem := service_state(request, con):
        return back("/settings", error=f"Saved. The service account does not work yet: {problem}")
    return back(target, ok=f"Done. Echolot works in Navidrome as {name}.")


@router.post("/settings/notify", include_in_schema=False)
def settings_notify(
    request: Request,
    con: DB,
    kind: Annotated[str, Form()] = "off",
    address: Annotated[str, Form()] = "",
    token: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Notifications: where they go (empty address or token: the saved one). A message goes there at once, so one
    that does not arrive is noticed now."""
    vault, card = request.app.state.vault, "/settings#notifications"
    try:
        opts = options.validate(options.Notify, {"kind": kind})
    except options.OptionsError as err:
        return back(card, error=f"Not saved: {err}")
    address, token = address.strip(), token.strip()
    if opts.kind != "off":
        if address and not re.fullmatch(r"https?://[^\s/]+(/\S*)?", address):
            return back(card, error="Not saved: enter an address like https://ntfy.sh/my-topic.")
        # (a new address gets no token of the old one)
        to, key = address or vault.get(con, notify.ADDRESS), token or ("" if address else vault.get(con, notify.TOKEN))
        if not to:
            return back(card, error="Not saved: enter the address first.")
        try:
            notify.send(opts.kind, to, key or "", "Notifications work. Echolot writes only when it needs you.")
        except notify.NotifyError as e:
            return back(card, error=f"Not saved. {e}")
    with con:
        options.put(con, opts)
        if address:
            vault.set(con, notify.ADDRESS, address)
            vault.delete(con, notify.TOKEN)
        if token:
            vault.set(con, notify.TOKEN, token)
        if opts.kind == "off":
            vault.delete(con, notify.ADDRESS)
            vault.delete(con, notify.TOKEN)
    return back(card, ok="Notifications are off." if opts.kind == "off" else "Saved. A test message is on its way.")


@router.post("/settings/discogs", include_in_schema=False)
def settings_discogs(
    request: Request, con: DB, enabled: Annotated[bool, Form()] = False, token: Annotated[str, Form()] = ""
) -> RedirectResponse:
    """Discogs on/off and its token (empty: keep). A new token is checked once (whose it is); on needs one."""
    vault, token = request.app.state.vault, token.strip()
    user = options.get(con, options.Discogs).user
    if token:
        try:
            user = discogs.identity(token)
        except discogs.DiscogsError as e:
            return back("/settings#discogs", error=f"Not saved: {e}.")
    elif enabled and not vault.has(con, discogs.TOKEN):
        return back("/settings#discogs", error="Not saved: Discogs needs a token.")
    with con:
        if token:
            vault.set(con, discogs.TOKEN, token)
        options.update(con, options.Discogs, enabled=enabled, user=user)
    return back("/settings#discogs", ok="Discogs is on: see the Discogs page." if enabled else "Discogs is off.")


def _genres_state(request: Request, con: sqlite3.Connection) -> dict[str, Any]:
    """The Genres and BPM card: whether the model file is there, what the container says of itself (asked only
    while switched on, and briefly), and how far the library is. A broken store shows nothing."""
    opts, data = options.get(con, options.Genres), request.app.state.settings.data_dir
    out: dict[str, Any] = {"model": (data / sense.MODEL).is_file(), "pill": "", "ok": False, "licence": False}
    out |= {"counts": "", "failed": 0}
    if not opts.on:
        return out
    try:
        state = container.health(opts.url, timeout=2)
        waits = "Downloading its models" if state.get("fetching") else "Needs its models"
        out |= {"ok": bool(state.get("ready")), "pill": "Ready" if state.get("ready") else waits}
        out["licence"] = not state.get("ready") and not state.get("licence")
    except container.SenseError:
        out["pill"] = "Does not answer"
    try:
        side = sense.connect(data)
        try:
            n = sense.counts(con, side)
        finally:
            side.close()
    except sqlite3.Error:
        return out
    out["counts"] = f"{n['heard']:,} of {n['files']:,} files heard · {n['judged']:,} songs judged"
    out["counts"] += f" · {n['failed']:,} can't be read" if n["failed"] else ""
    return out | {"failed": n["failed"]}


@router.post("/settings/genres", include_in_schema=False)
def settings_genres(
    request: Request,
    con: DB,
    mode: Annotated[str, Form()] = "off",
    bpm: Annotated[bool, Form()] = False,
    url: Annotated[str, Form()] = "",
    parallel: Annotated[int, Form()] = 2,
) -> RedirectResponse:
    """Genres and BPM: the mode, the tempo, the container's address and how many files it hears at a time. The
    job starts right away when something is switched on."""
    address = url.strip() or options.get(con, options.Genres).url
    try:
        with con:
            new = options.update(con, options.Genres, mode=mode, bpm=bpm, url=address, parallel=parallel)
    except options.OptionsError:
        return back("/settings#genres", error="Not saved: the container's address looks like http://sense:8492.")
    if not new.on:
        return back("/settings#genres", ok="Genres and BPM are off. What was heard stays.")
    request.app.state.worker.trigger("genres")
    return back("/settings#genres", ok="Settings saved. The files are heard next, under Jobs.")


@router.post("/settings/genres/models", include_in_schema=False)
def settings_genres_models(con: DB) -> RedirectResponse:
    """Accept the models' licence: the container downloads them."""
    try:
        container.accept(options.get(con, options.Genres).url)
    except container.SenseError as e:
        return back("/settings#genres", error=str(e))
    return back("/settings#genres", ok="Accepted. The container downloads its models now, about 360 MB.")


@router.post("/settings/genres/retry", include_in_schema=False)
def settings_genres_retry(request: Request, con: DB) -> RedirectResponse:
    """Ask again about the files the container could not analyse."""
    side = sense.connect(request.app.state.settings.data_dir)
    try:
        n = sense.retry(side)
    finally:
        side.close()
    request.app.state.worker.trigger("genres")
    return back("/settings#genres", ok=f"{n} files are tried again, under Jobs.")


# ------------------------------------------------------------ echolot.yml


@router.get("/settings/config/export", include_in_schema=False)
def config_export(con: DB) -> PlainTextResponse:
    return PlainTextResponse(
        configfile.export_text(con),
        media_type="application/yaml",
        headers={"Content-Disposition": f'attachment; filename="echolot-{date.today()}.yml"'},
    )


@router.post("/settings/config/import", response_class=HTMLResponse, include_in_schema=False)
async def config_import_preview(
    request: Request, con: DB, file: Annotated[UploadFile | None, File()] = None, text: Annotated[str, Form()] = ""
) -> Response:
    if file is not None and file.filename:
        raw = await file.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return back("/settings", error="That file is not UTF-8 text.")
    text = text.replace("\r\n", "\n")
    if not text.strip():
        return back("/settings", error="Choose an echolot.yml to import.")
    try:
        diff, error = configfile.preview(con, text, request.state.user.navidrome_admin), ""
    except ConfigError as err:
        diff, error = "", f"Not imported: {err}"
    context = {"nav": "settings", "text": text, "diff": diff, "error": error}  # (the page asks the database: a thread)
    return await run_in_threadpool(page, request, "config_import.html", 400 if error else 200, **context)


@router.post("/settings/config/import/apply", include_in_schema=False)
def config_import_apply(request: Request, con: DB, text: Annotated[str, Form()]) -> RedirectResponse:
    try:
        configfile.apply(con, text.replace("\r\n", "\n"), request.state.user.navidrome_admin)
    except ConfigError as err:
        return back("/settings", error=f"Not imported: {err}")
    return back("/settings", ok="Configuration imported.")


@router.get("/api/config", tags=["config"])
def api_config(con: DB) -> dict[str, Any]:
    """The whole configuration as echolot.yml holds it (lists, schedule, settings; no secrets)."""
    return configfile.export_data(con)


@router.put("/api/config", tags=["config"])
def api_config_put(
    request: Request, con: DB, data: Annotated[dict[str, Any], Body()], dry_run: bool = False
) -> dict[str, Any]:
    """Import a configuration (the structure of GET /api/config; parts left out stay as they are).
    Answers what changes as a unified diff; with dry_run nothing is stored."""
    text = configfile.dump(data)
    try:
        diff = configfile.preview(con, text, request.state.user.navidrome_admin)
        if diff and not dry_run:
            configfile.apply(con, text, request.state.user.navidrome_admin)
    except ConfigError as err:
        raise HTTPException(422, str(err)) from err
    return {"changed": bool(diff), "applied": bool(diff) and not dry_run, "diff": diff}
