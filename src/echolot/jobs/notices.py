"""What needs the admin while nobody looks (Server settings, Notifications): a job that keeps failing, a login that
ran out, a Soulseek client out of reach, a full disk. The worker looks every few minutes (check). Each trouble is told
once (services/notify), and again only if it comes back after it was over."""

import contextlib
import json
import logging
import shutil
import sqlite3
import time
from pathlib import Path

from echolot import db
from echolot.jobs import schedule
from echolot.services import notify, slskd, soulseek, soundcloud, spotify, youtube
from echolot.settings import auth, options
from echolot.settings.vault import Vault, VaultError

log = logging.getLogger(__name__)
KNOWN = "notices"  # meta: trouble -> [since (Unix time), told]
EVERY = 300  # s between looks
FAILS = 3  # runs in a row
LOW, FINE = 20 * 2**30, 25 * 2**30  # free bytes: too few, and enough again
LASTS = 3600  # s a login or the Soulseek client is in trouble before it counts: a short outage is none
_logins: dict[str, tuple[float, dict[str, str]]] = {}  # database -> when the services were asked, what they said


def check(con: sqlite3.Connection, vault: Vault, library: Path | None, now: float | None = None) -> list[str]:
    """Look, and tell what is new; the messages sent."""
    opts, now = options.get(con, options.Notify), time.time() if now is None else now
    if opts.kind == "off" or not (address := vault.get(con, notify.ADDRESS)):
        return []
    known = json.loads(db.get_meta(con, KNOWN) or "{}")
    found = _jobs(con) | _space(library, "space" in known) | _services(con, vault, now)
    state = {key: known.get(key, [now, False]) for key in found}
    sent, token = [], vault.get(con, notify.TOKEN) or ""
    for key, (since, told) in state.items():
        if told or (key.startswith("service:") and now - since < LASTS):
            continue
        try:
            notify.send(opts.kind, address, token, found[key])
        except notify.NotifyError as e:  # (tried again at the next look)
            log.warning("notification not sent: %s", e)
            break
        state[key] = [since, True]
        sent.append(found[key])
    if state != known:
        with con:
            db.set_meta(con, KNOWN, json.dumps(state))
    return sent


def _jobs(con: sqlite3.Connection) -> dict[str, str]:
    out = {}
    for r in con.execute("SELECT name, fails, message FROM jobs WHERE fails >= ?", (FAILS,)):
        if job := schedule.BY_NAME.get(r["name"]):
            out[f"job:{r['name']}"] = f"{job.label} failed {r['fails']} times in a row: {(r['message'] or '')[:300]}"
    return out


def _space(library: Path | None, low: bool) -> dict[str, str]:
    if library is None or not library.is_dir():
        return {}
    free = shutil.disk_usage(library).free
    return {"space": f"Only {free / 2**30:.0f} GB free for your music."} if free < (FINE if low else LOW) else {}


def _services(con: sqlite3.Connection, vault: Vault, now: float) -> dict[str, str]:
    """The Soulseek client and each user's logins, asked at most twice within LASTS."""
    path = con.execute("PRAGMA database_list").fetchone()["file"]
    asked, found = _logins.get(path, (0.0, {}))
    if now - asked < LASTS / 2:
        return found
    found = {}
    opts = options.get(con, options.Soulseek)
    try:
        client = slskd.connect(con, vault, opts, timeout=5) if opts.backend == "slskd" else None
        (client or soulseek.Daemon(opts.url, timeout=5)).status()
    except (soulseek.DaemonError, VaultError) as e:
        found["service:soulseek"] = f"The Soulseek client does not answer, so no songs come from there. {e}"
    for user in auth.users(con):
        if user["disabled"]:
            continue
        for service, ask in (("Spotify", _spotify), ("SoundCloud", _soundcloud), ("YouTube Music", _youtube)):
            try:
                ask(con, vault, user["id"])
            except (spotify.SpotifyError, soundcloud.SoundCloudError, youtube.YouTubeError, VaultError) as e:
                found[f"service:{service}:{user['id']}"] = f"{user['name']}'s {service} login does not work. {e}"
    _logins[path] = (now, found)
    return found


def _spotify(con: sqlite3.Connection, vault: Vault, uid: int) -> None:
    creds = spotify.Credentials.load(con, vault, uid)
    if creds.connected and spotify.resting_until(con) <= time.time():
        with contextlib.suppress(spotify.SpotifyResting):  # (Spotify asked to wait: the login is fine)
            spotify.Spotify(con, vault, uid).me()


def _soundcloud(con: sqlite3.Connection, vault: Vault, uid: int) -> None:
    token = soundcloud.token_of(con, vault, uid)
    if token and soundcloud.expired(token):
        raise soundcloud.SoundCloudError("Connect it again on the Sync page.")


def _youtube(con: sqlite3.Connection, vault: Vault, uid: int) -> None:
    if login := youtube.login_of(con, vault, uid):
        youtube.me(login)
