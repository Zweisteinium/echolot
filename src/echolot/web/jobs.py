"""Jobs: the page (polled by htmx), the sidebar's jobs line, start/stop/pause, JSON."""

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from echolot.jobs import schedule
from echolot.settings import options
from echolot.web.common import DB, back, page

router = APIRouter()
LAST = {"last_start": "started", "last_end": "finished", "last_message": "message"}  # API name -> column


def status(request: Request, con: sqlite3.Connection) -> dict:
    now = datetime.now()
    rules, idle = schedule.rules(con), schedule.idle(con)
    last = {r["name"]: r for r in con.execute("SELECT * FROM jobs")}
    snapshot = request.app.state.worker.snapshot()
    runs, requested = snapshot.runs, snapshot.requested
    holding = sorted(runs.values(), key=lambda r: not r.give_way.is_set())  # a run giving way loses its resource
    busy = {r.job.resource: r.job.label for r in holding}
    rows = []
    for j in schedule.JOBS:
        r, run = last.get(j.name), runs.get(j.name)
        started = datetime.fromisoformat(r["started"]) if r and r["started"] else None
        nxt = schedule.next_run(None if j.name in idle else rules[j.name], started, now)
        starting, stopping = j.name in requested and not run, bool(run and run.stop.is_set())
        waiting = busy.get(j.resource) if not run and (starting or (nxt and nxt <= now)) else None
        next_start = nxt.isoformat(timespec="seconds") if nxt else None
        state = {"next": next_start, "waiting": waiting, "starting": starting, "stopping": stopping}
        state["idle"] = j.name in idle and not run
        songs = _songs(con, run) if run and j.resource == "soulseek" else []
        rows.append({"job": j, "rule": rules[j.name], "last": r, "run": run, "songs": songs} | state)
    changing = any(r["starting"] or r["stopping"] for r in rows)  # the page then polls every second
    paused = options.get(con, options.Jobs).paused
    tasks = _tasks(rows, snapshot.last)
    health = snapshot.health
    changing = changing or health.word == "starting"
    state = {"jobs": rows, "tasks": tasks, "steps": schedule.STEPS, "groups": schedule.GROUPS, "paused": paused}
    return state | {"running": bool(runs), "changing": changing, "health": health}


def _songs(con: sqlite3.Connection, run) -> list[dict]:
    """The songs a Soulseek run works on now: name and stage."""
    fetching = dict(run.fetching)  # a copy: the run's threads change it
    if not fetching:
        return []
    marks = ",".join("?" * len(fetching))
    names = {
        r["key"]: f"{r['artist']} – {r['title']}"
        for r in con.execute(f"SELECT key, artist, title FROM songs WHERE key IN ({marks})", list(fetching))
    }
    return [{"name": names[k], "stage": f.get("stage") or ""} for k, f in sorted(fetching.items()) if k in names]


def _tasks(rows: list[dict], finished: dict) -> list[dict]:
    """Per task: its steps (job rows), running steps, latest run, next start and the log to show (of the
    running step, else of the last one)."""
    by_job = {r["job"].name: r for r in rows}
    out = []
    for t in schedule.TASKS:
        if t.name == "existing" and by_job["existing"]["idle"]:
            continue  # (no folder set: nothing to show)
        steps = [by_job[j] for j in t.jobs]
        running = [s for s in steps if s["run"]]
        done = [s for s in steps if s["last"] and s["last"]["started"]]
        last = max(done, key=lambda s: s["last"]["started"]) if done else None
        upcoming = [s["next"] for s in steps if s["next"] and not s["run"] and s["rule"] is not None]
        shown = running[0]["run"] if running else finished.get(last["job"].name) if last else None
        waiting = next((s for s in steps if s["starting"] or s["waiting"]), None)
        out.append(
            {
                "task": t,
                "steps": steps,
                "running": running,
                "last": last,
                "waiting": waiting,
                "next": min(upcoming) if upcoming else None,
                "log": Newest(shown) if shown else [],
            }
        )
    return out


class Newest:
    """A run's log, newest first, read when a page shows it (the sidebar never does)."""

    def __init__(self, run: Any) -> None:
        self.run = run

    def __len__(self) -> int:
        return len(self.run.log)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return reversed(list(self.run.log))


def answer(request: Request, con: sqlite3.Connection, ok: str) -> Response:
    if request.headers.get("hx-request"):
        return page(request, "_jobs.html", **status(request, con))
    return back("/jobs", ok=ok)


@router.get("/jobs", response_class=HTMLResponse, include_in_schema=False)
def jobs_page(request: Request, con: DB) -> HTMLResponse:
    """The page; htmx polls get only the card."""
    if request.headers.get("hx-request"):
        return page(request, "_jobs.html", **status(request, con))
    return page(request, "jobs.html", nav="jobs", **status(request, con))


@router.get("/jobs/now", response_class=HTMLResponse, include_in_schema=False)
def jobs_now(request: Request, con: DB) -> HTMLResponse:
    """The sidebar's jobs line."""
    return page(request, "_jobs_now.html", **status(request, con))


@router.get("/api/jobs", tags=["jobs"])
def api_jobs(request: Request, con: DB) -> dict:
    """Every job: its schedule, last run, whether it runs now (with progress) and when it runs next."""
    s = status(request, con)
    jobs = []
    for r in s["jobs"]:
        last, run = r["last"], r["run"]
        entry = {"name": r["job"].name, "label": r["job"].label, "schedule": r["rule"], "next": r["next"]}
        entry |= {"running": bool(run), "progress": run.progress if run else None}
        entry |= {key: last[column] if last else None for key, column in LAST.items()}
        entry["last_ok"] = bool(last["ok"]) if last and last["ok"] is not None else None
        jobs.append(entry)
    return {"paused": s["paused"], "jobs": jobs}


@router.post("/jobs/{name}/run", tags=["jobs"])
def run_job(request: Request, con: DB, name: str) -> Response:
    """Start a job now (also while jobs are paused)."""
    if not request.app.state.worker.trigger(name):
        raise HTTPException(404, "No such job.")
    return answer(request, con, f"{schedule.BY_NAME[name].label} starts in a moment.")


@router.post("/jobs/start", include_in_schema=False)
def start_jobs(request: Request, con: DB, names: Annotated[str, Form()]) -> Response:
    """A task's button: start its jobs (comma-separated) once their resources are free."""
    jobs = [n for n in names.split(",") if n in schedule.TASK_OF]
    if not jobs or not all(request.app.state.worker.trigger(n) for n in jobs):
        raise HTTPException(404, "No such job.")
    return answer(request, con, f"{schedule.TASK_OF[jobs[0]].label} starts in a moment.")


OWN = {  # the Run permission's buttons -> (job, only the user's songs)
    "check": (("sync", False), ("youtube", False), ("soundcloud", False), ("deezer", False), ("artists", False)),
    "search": (("sweep", True), ("fallback", True)),
}


@router.post("/jobs/mine", include_in_schema=False)
def own_jobs(request: Request, con: DB, what: Annotated[str, Form()]) -> Response:
    """Check the lists now, or search the user's missing songs now (ignoring their wait)."""
    if what not in OWN:
        raise HTTPException(404, "No such run.")
    uid = request.state.user.id
    for name, theirs in OWN[what]:
        request.app.state.worker.trigger(name, only=uid if theirs else None)
    done = "Your playlists are checked" if what == "check" else "Your missing songs are searched"
    return answer(request, con, f"{done} in a moment.")


@router.post("/jobs/stop", include_in_schema=False)
def stop_jobs(request: Request, con: DB, names: Annotated[str, Form()]) -> Response:
    """A task's Stop: running jobs end after their songs in progress."""
    stopped = [n for n in names.split(",") if request.app.state.worker.cancel(n)]
    if not stopped:
        raise HTTPException(404, "This job isn't running.")
    return answer(request, con, "Stopping.")


@router.post("/jobs/{name}/cancel", tags=["jobs"])
def cancel_job(request: Request, con: DB, name: str) -> Response:
    """Stop a running job (songs in progress end as they are)."""
    if not request.app.state.worker.cancel(name):
        raise HTTPException(404, "This job isn't running.")
    return answer(request, con, "Stopping.")


@router.post("/jobs/pause", tags=["jobs"])
def pause_jobs(request: Request, con: DB, paused: Annotated[bool, Form()] = False) -> Response:
    """Pause (no job starts by itself, those running give way) or resume."""
    with con:
        options.update(con, options.Jobs, paused=paused)
    return answer(request, con, "Jobs paused." if paused else "Jobs resumed.")
