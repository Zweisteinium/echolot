"""Soulseek through the Sockseek daemon's HTTP job API (3.0 and 3.1; the daemon runs in the VPN's network
namespace), polled. A job gone after a daemon restart raises Lost: the caller retries without counting a try.
Echolot sends its search settings (SEARCH) with every job, in the shape of either version (wire).
"""

import contextlib
import http.client
import json
import os
import secrets
import sqlite3
import string
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from echolot.settings.vault import Vault

# Sockseek's filters (necessary) and preferences. The artist is no filter: Sockseek's wants the whole name as
# in the path ("Riko & Para" is not "Para_x_Riko"); rules.prejudge checks it (aliases, any order)
SEARCH: dict[str, Any] = {  # a list replaces Sockseek's own
    "necessaryCond": {"strictArtist": False, "lengthTolerance": 3},
    "preferredCond": {"formats": ["flac"], "minBitrate": 200, "maxBitrate": 2500,
                      "maxSampleRate": 48000, "strictTitle": True, "strictArtist": True},
    "maxStaleTime": 90000,  # ms without progress before Sockseek gives a transfer up
}  # fmt: skip
PEER_MEMORY = 6 * 3600  # s a peer's failed downloads count against it
_peers: dict[str, tuple[int, float]] = {}  # user -> (downloads done minus failed, when that last changed)
_peers_lock = threading.Lock()


def peer(user: str) -> int:
    """Downloads from the peer done minus failed (a negative count is forgotten after PEER_MEMORY): below 0
    it is tried last, at -2 not at all. Sockseek's own fails-to-ignore never applies (it counts successes)."""
    with _peers_lock:
        n, at = _peers.get(user, (0, 0.0))
    return 0 if n < 0 and time.monotonic() - at > PEER_MEMORY else n


def record(user: str, ok: bool) -> None:
    n = peer(user)
    with _peers_lock:
        _peers[user] = (n + (1 if ok else -1), time.monotonic())


def search_settings(*, desperate: bool = False, flac_only: bool = False) -> dict:
    """downloadSettings for a job. desperate: a search without results is repeated with the title
    alone and the artist alone. flac_only: only FLAC files count (upgrades). Sockseek 3.1 would also loosen
    a search on its own (fallbackLevel 2); Echolot loosens by the song's tries (acquire.LOOSEN), so the level
    is 0, or 3 when desperate (3.0's desperate search)."""
    search = json.loads(json.dumps(SEARCH))
    search["desperateSearch"], search["fallbackLevel"] = desperate, 3 if desperate else 0
    if flac_only:
        search["necessaryCond"]["formats"] = ["flac"]
    return {"search": search, "preprocess": {"removeFt": True}}


def wire(settings: dict) -> dict:
    """downloadSettings as both daemon versions read them, in one object: Sockseek 3.1 takes operations on
    its settings' paths ("Search.NecessaryCond.LengthTolerance") and refuses a request without them, 3.0
    takes nested patches with lists as {"replace": [...]}. Each ignores the other's keys."""

    def nested(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: nested(x) for k, x in v.items()}
        return {"replace": v} if isinstance(v, list) else v

    def operations(v: dict, prefix: str = "") -> list[dict]:
        out = []
        for k, x in v.items():
            path = prefix + k[:1].upper() + k[1:]
            out += operations(x, path + ".") if isinstance(x, dict) else [{"path": path, "value": x}]
        return out

    return {**nested(settings), "operations": operations(settings)}


class DaemonError(RuntimeError):
    """The daemon can't be reached or refused a request."""


class Lost(DaemonError):
    """The job is unknown to the daemon (it restarted)."""


class Cancelled(Exception):
    """Our side stopped waiting (the job run was cancelled or ran out of time)."""


@dataclass
class Candidate:
    """A file a search found, in Sockseek's ranking order (rank 0 = best)."""

    user: str
    path: str  # the peer's path, folders separated by \\
    size: int
    bitrate: int
    samplerate: int
    length: int  # seconds, 0 = unknown
    ext: str
    free_slot: bool
    speed: int
    rank: int
    queue: int = 0  # the peer's upload queue (slskd reports it)

    @property
    def parts(self) -> list[str]:
        return [p for p in self.path.replace("\\", "/").split("/") if p]

    @property
    def name(self) -> str:
        """The file name without its extension."""
        name = self.parts[-1] if self.parts else ""
        return name.rsplit(".", 1)[0]

    @property
    def folders(self) -> tuple[str, ...]:
        """All folders of the path (the artist is often a few levels up)."""
        return tuple(self.parts[:-1])

    @property
    def key(self) -> str:
        return f"slsk:{self.user}:{self.path}"


@dataclass
class Transfer:
    state: str  # running, done, failed, cancelled
    path: str | None  # the daemon's path of the downloaded file (done)
    done_bytes: int
    total_bytes: int
    reason: str


class Daemon:
    def __init__(self, url: str, timeout: float = 30) -> None:
        self.url, self.timeout = url.rstrip("/"), timeout
        self._submitted: dict[str, float] = {}  # job id -> when it was started here
        self._users: dict[str, str] = {}  # download job id -> its peer

    def _call(self, method: str, path: str, body: object = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})  # fmt: skip
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 404 and path.startswith("/api/jobs/"):
                raise Lost(f"{method} {path}: unknown job") from e
            detail = e.read().decode(errors="replace")[:300]
            raise DaemonError(f"{method} {path}: HTTP {e.code} {detail}") from e
        except ValueError as e:  # (a web page: another service at this address)
            raise DaemonError(f"No Sockseek daemon answers at {self.url}. Check its address.") from e
        except (OSError, http.client.HTTPException) as e:
            raise DaemonError(f"Sockseek daemon at {self.url} not reachable: {getattr(e, 'reason', e)}") from e

    def status(self) -> dict[str, Any]:
        """{ready, state, version, started}; ready: logged in to Soulseek."""
        info = self._call("GET", "/api/server/info") or {}
        s = (self._call("GET", "/api/server/status") or {}).get("soulseekClient") or {}
        return {"ready": bool(s.get("isReady")), "state": s.get("state") or "", "flags": s.get("flags") or [],
                "version": info.get("version") or "", "started": info.get("startedAtUtc") or ""}  # fmt: skip

    def search(self, artist: str, title: str, length: int, settings: dict) -> str:
        """length 0: any length (Sockseek reads 0 as 0 s, so its length tolerance would let only files without
        a length through)."""
        query = {"artist": artist, "title": title} | ({"length": int(length)} if length else {})
        body = {"songQuery": query, "includeFullResults": False, "options": {"downloadSettings": wire(settings)}}
        job = self._call("POST", "/api/jobs/search/tracks", body)
        self._submitted[job["jobId"]] = time.monotonic()
        return job["jobId"]

    def job(self, job_id: str) -> dict[str, Any]:
        try:
            return self._call("GET", f"/api/jobs/{job_id}")
        except Lost:
            # a job is queryable only a moment after it was accepted; unknown later: the daemon restarted
            if time.monotonic() - self._submitted.get(job_id, float("-inf")) < 30:
                return {"summary": {"lifecycleState": "Pending"}, "payload": {}}
            raise

    def wait(self, job_id: str, stop: threading.Event, deadline: float, every: float = 1.0) -> dict:
        """The job's detail once it has ended (lifecycleState Terminal)."""
        while True:
            detail = self.job(job_id)
            if (detail.get("summary") or {}).get("lifecycleState") == "Terminal":
                return detail
            if stop.is_set() or time.monotonic() > deadline:
                self.cancel(job_id)
                raise Cancelled(job_id)
            stop.wait(every)

    def results(self, job_id: str) -> list[Candidate]:
        items = (self._call("GET", f"/api/jobs/{job_id}/results/files") or {}).get("items") or []
        out = []
        for rank, it in enumerate(items):
            ref, sender = it.get("ref") or {}, it.get("peer") or {}
            path = ref.get("filename") or it.get("filename") or ""
            # peers send length and bitrate as attributes, if at all; the extension is often empty
            attrs = {a.get("type"): a.get("value") for a in it.get("attributes") or [] if isinstance(a, dict)}
            ext = (it.get("extension") or "").lower().lstrip(".") or path.rsplit(".", 1)[-1].lower()
            out.append(Candidate(
                user=ref.get("username") or it.get("username") or "", path=path, size=int(it.get("size") or 0),
                bitrate=int(it.get("bitRate") or attrs.get("BitRate") or 0),
                samplerate=int(it.get("sampleRate") or attrs.get("SampleRate") or 0),
                length=int(it.get("length") or attrs.get("Length") or 0), ext=ext,
                free_slot=bool(sender.get("hasFreeUploadSlot")), speed=int(sender.get("uploadSpeed") or 0),
                rank=rank,
            ))  # fmt: skip
        out = sorted((c for c in out if peer(c.user) > -2), key=lambda c: peer(c.user) < 0)
        for rank, c in enumerate(out):
            c.rank = rank
        return out

    def download(self, search_job: str, c: Candidate, parent_dir: str, settings: dict) -> str:
        """Start downloading one found file into parent_dir (the daemon's path); the song job id."""
        options = {"outputParentDir": parent_dir, "downloadSettings": wire(settings)}
        body = {"files": [{"username": c.user, "filename": c.path}], "options": options}
        started = self._call("POST", f"/api/jobs/{search_job}/downloads/files", body)
        jobs = started if isinstance(started, list) else [started]
        self._submitted[jobs[0]["jobId"]] = time.monotonic()
        self._users[jobs[0]["jobId"]] = c.user
        return jobs[0]["jobId"]

    def transfer(self, job_id: str) -> Transfer:
        detail = self.job(job_id)
        s, p = detail.get("summary") or {}, detail.get("payload") or {}
        done, total = (int(p.get("bytesTransferred") or 0), int(p.get("totalBytes") or p.get("resolvedSize") or 0))
        if s.get("lifecycleState") != "Terminal":
            return Transfer("running", None, done, total, "")
        outcome = s.get("terminalOutcome") or ""
        state = {"Succeeded": "done", "Cancelled": "cancelled"}.get(outcome, "failed")
        if (user := self._users.pop(job_id, None)) and state != "cancelled":
            record(user, state == "done")
        reason = s.get("failureMessage") or s.get("failureReason") or outcome
        return Transfer(state, p.get("downloadPath") if state == "done" else None, done, total, str(reason))

    def cancel(self, job_id: str) -> None:
        with contextlib.suppress(DaemonError):
            self._call("POST", f"/api/jobs/{job_id}/cancel")


CONF = "daemon.conf"


def write_conf(folder: Path, user: str, password: str) -> None:
    """The daemon's login, in its config file (mode 600): the daemon container restarts the daemon when
    the file changes (deploy/sockseek/run.sh)."""
    folder.mkdir(parents=True, exist_ok=True)
    text = (
        "# Written by Echolot (Server settings): the Soulseek account the Sockseek daemon logs in with.\n"
        f"user = {user}\npass = {password}\n"
    )
    tmp = folder / f".{CONF}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    tmp.replace(folder / CONF)


def first_account(con: sqlite3.Connection, vault: "Vault", folder: Path | None) -> str:
    """A Soulseek account for the daemon while it has none: a random name and password (Soulseek registers a new
    name at its first login). Returns the name, or '' when there is an account already, slskd is used, or Echolot
    has no daemon folder to write the login to."""
    from echolot.settings import options

    current = options.get(con, options.Soulseek)
    if folder is None or current.backend != "sockseek" or current.user or (folder / CONF).exists():
        return ""
    name = "".join(secrets.choice(string.ascii_lowercase) for _ in range(8)) + str(secrets.randbelow(90) + 10)
    password = secrets.token_urlsafe(16)
    write_conf(folder, name, password)  # (first: a folder Echolot can't write leaves the settings as they were)
    with con:
        options.update(con, options.Soulseek, user=name)
        vault.set(con, "soulseek.password", password)
    return name
