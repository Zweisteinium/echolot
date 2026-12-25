"""Soulseek through the Sockseek daemon's job API (3.0 and 3.1, in the VPN's network), polled. A job gone after a
daemon restart raises Lost, to retry without counting a try."""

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

# No artist filter: Sockseek's wants the whole name as in the path ("Riko & Para" is not "Para_x_Riko"),
# rules.prejudge checks it.
SEARCH: dict[str, Any] = {  # a list replaces Sockseek's own
    "necessaryCond": {"strictArtist": False, "lengthTolerance": 3},
    "preferredCond": {"formats": ["flac"], "minBitrate": 200, "maxBitrate": 2500,
                      "maxSampleRate": 48000, "strictTitle": True, "strictArtist": True},
    "maxStaleTime": 90000,  # ms without progress before Sockseek drops a transfer
}  # fmt: skip
PEER_MEMORY = 6 * 3600  # s a peer's failures count against it
_peers: dict[str, tuple[int, float]] = {}  # user -> (downloads done minus failed, last change)
_peers_lock = threading.Lock()


def peer(user: str) -> int:
    """Below 0 tried last, -2 not at all. Sockseek's fails-to-ignore never applies, as it counts successes."""
    with _peers_lock:
        n, at = _peers.get(user, (0, 0.0))
    return 0 if n < 0 and time.monotonic() - at > PEER_MEMORY else n


def record(user: str, ok: bool) -> None:
    n = peer(user)
    with _peers_lock:
        _peers[user] = (n + (1 if ok else -1), time.monotonic())


def search_settings(*, desperate: bool = False, flac_only: bool = False) -> dict:
    """desperate: repeated with title alone, then artist alone. fallbackLevel stays 0 (3 when desperate, for 3.0):
    Echolot loosens by the song's tries (acquire.LOOSEN)."""
    search = json.loads(json.dumps(SEARCH))
    search["desperateSearch"], search["fallbackLevel"] = desperate, 3 if desperate else 0
    if flac_only:
        search["necessaryCond"]["formats"] = ["flac"]
    return {"search": search, "preprocess": {"removeFt": True}}


def wire(settings: dict) -> dict:
    """Both versions in one object, each ignoring the other's keys: 3.1 takes operations on setting paths
    ("Search.NecessaryCond.LengthTolerance") and requires them, 3.0 nested patches with {"replace": [...]}
    lists."""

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
    """The daemon restarted."""


class Cancelled(Exception):
    """Our side stopped waiting (the job run was cancelled or ran out of time)."""


@dataclass
class Candidate:
    """rank 0 is best, in Sockseek's order."""

    user: str
    path: str  # the peer's, with \\ separators
    size: int
    bitrate: int
    samplerate: int
    length: int  # s, 0 unknown
    ext: str
    free_slot: bool
    speed: int
    rank: int
    queue: int = 0  # peer's upload queue (slskd only)

    @property
    def parts(self) -> list[str]:
        return [p for p in self.path.replace("\\", "/").split("/") if p]

    @property
    def name(self) -> str:
        name = self.parts[-1] if self.parts else ""
        return name.rsplit(".", 1)[0]

    @property
    def folders(self) -> tuple[str, ...]:
        """the artist is often a few folders up"""
        return tuple(self.parts[:-1])

    @property
    def key(self) -> str:
        return f"slsk:{self.user}:{self.path}"


@dataclass
class Transfer:
    state: str
    path: str | None
    done_bytes: int
    total_bytes: int
    reason: str


class Daemon:
    def __init__(self, url: str, timeout: float = 30) -> None:
        self.url, self.timeout = url.rstrip("/"), timeout
        self._submitted: dict[str, float] = {}
        self._users: dict[str, str] = {}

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
        except ValueError as e:  # a web page: another service at this address
            raise DaemonError(f"No Sockseek daemon answers at {self.url}. Check its address.") from e
        except (OSError, http.client.HTTPException) as e:
            raise DaemonError(f"Sockseek daemon at {self.url} not reachable: {getattr(e, 'reason', e)}") from e

    def status(self) -> dict[str, Any]:
        """{ready, state, version, started}, ready: logged in."""
        info = self._call("GET", "/api/server/info") or {}
        s = (self._call("GET", "/api/server/status") or {}).get("soulseekClient") or {}
        return {"ready": bool(s.get("isReady")), "state": s.get("state") or "", "flags": s.get("flags") or [],
                "version": info.get("version") or "", "started": info.get("startedAtUtc") or ""}  # fmt: skip

    def search(self, artist: str, title: str, length: int, settings: dict) -> str:
        """length 0: any (Sockseek would read it as 0 s and pass only files without a length)."""
        query = {"artist": artist, "title": title} | ({"length": int(length)} if length else {})
        body = {"songQuery": query, "includeFullResults": False, "options": {"downloadSettings": wire(settings)}}
        job = self._call("POST", "/api/jobs/search/tracks", body)
        self._submitted[job["jobId"]] = time.monotonic()
        return job["jobId"]

    def job(self, job_id: str) -> dict[str, Any]:
        try:
            return self._call("GET", f"/api/jobs/{job_id}")
        except Lost:
            # a job is queryable only a moment after it was accepted
            if time.monotonic() - self._submitted.get(job_id, float("-inf")) < 30:
                return {"summary": {"lifecycleState": "Pending"}, "payload": {}}
            raise

    def wait(self, job_id: str, stop: threading.Event, deadline: float, every: float = 1.0) -> dict:
        """The job's detail once its lifecycleState is Terminal."""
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
            # length and bitrate come as attributes if at all, extension is often empty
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
        """parent_dir is the daemon's path."""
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
    """Mode 600. deploy/sockseek/run.sh restarts the daemon when it changes."""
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
    """Random Soulseek account (registered at first login) while the daemon has none. '' when nothing to do."""
    from echolot.settings import options

    current = options.get(con, options.Soulseek)
    if folder is None or current.backend != "sockseek" or current.user or (folder / CONF).exists():
        return ""
    name = "".join(secrets.choice(string.ascii_lowercase) for _ in range(8)) + str(secrets.randbelow(90) + 10)
    password = secrets.token_urlsafe(16)
    write_conf(folder, name, password)  # first: a folder that can't be written leaves the settings unchanged
    with con:
        options.update(con, options.Soulseek, user=name)
        vault.set(con, "soulseek.password", password)
    return name
