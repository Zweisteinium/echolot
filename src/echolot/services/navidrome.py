"""Navidrome. Its accounts are Echolot's users: Navidrome's own login (POST /auth/login) checks the password;
Echolot keeps neither it nor Navidrome's token. The service account (a Navidrome admin, password in the vault)
uses the native API (/api): users, songs, playlist owners. Hearts are given and plays told as the user named
in USER_HEADER, which Navidrome trusts from Echolot's address alone (ND_EXTAUTH_TRUSTEDSOURCES; Echolot never
forwards a request's headers)."""

import http.client
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from echolot.settings.vault import Vault

SERVICE_PASSWORD = "navidrome.service_password"  # vault
TOKEN_SECONDS = 3600  # a service login is used this long (Navidrome's own lasts much longer)
_TOKENS: dict[tuple[str, str], tuple[str, float]] = {}  # (address, user) -> (token, when)
_LOCK = threading.Lock()
USER_HEADER = "X-Echolot-User"  # Navidrome's ND_EXTAUTH_USERHEADER
STAR_BATCH = 100  # songs per star call
UNTRUSTED = (
    f"Navidrome does not take Echolot's {USER_HEADER}: set ND_EXTAUTH_TRUSTEDSOURCES to Echolot's address and "
    f"ND_EXTAUTH_USERHEADER={USER_HEADER}"
)


class NavidromeError(Exception):
    """Navidrome not reachable, or an answer that is no login (not a wrong password)."""


def _post_login(url: str, name: str, password: str) -> dict[str, Any] | None:
    body = json.dumps({"username": name, "password": password}).encode()
    request = urllib.request.Request(
        url.rstrip("/") + "/auth/login", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return None
        raise NavidromeError(f"Navidrome answered HTTP {e.code}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise NavidromeError(f"Navidrome not reachable: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("username"), str) or not data["username"]:
        raise NavidromeError("Navidrome's answer has no user name")
    return data


def login(url: str, name: str, password: str) -> tuple[str, bool, str] | None:
    """(user name as Navidrome spells it, admin, Navidrome's user id) if Navidrome takes the password,
    None if it does not."""
    data = _post_login(url, name, password)
    if data is None:
        return None
    return data["username"], data.get("isAdmin") is True, str(data.get("id") or data["username"])


def reachable(url: str) -> bool:
    """Navidrome answers at this address (its /ping)."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/ping", timeout=5) as r:
            return r.status == 200
    except (OSError, ValueError, http.client.HTTPException):
        return False


class Service:
    """Navidrome's native API as its admin (the service account); one login per hour, again after a 401."""

    def __init__(self, url: str, user: str, password: str) -> None:
        self.url, self.user, self.password = url.rstrip("/"), user, password

    def _token(self, fresh: bool = False) -> str:
        key = (self.url, self.user)
        with _LOCK:
            cached = _TOKENS.get(key)
            if cached and not fresh and time.monotonic() - cached[1] < TOKEN_SECONDS:
                return cached[0]
            data = _post_login(self.url, self.user, self.password)
            if data is None:
                raise NavidromeError(f"Navidrome does not take the service account {self.user}'s password")
            if data.get("isAdmin") is not True:
                raise NavidromeError(f"The service account {self.user} is no Navidrome admin")
            _TOKENS[key] = (data["token"], time.monotonic())
            return data["token"]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        payload = json.dumps(body).encode() if body is not None else None
        for fresh in (False, True):
            headers = {"X-ND-Authorization": f"Bearer {self._token(fresh)}", "Content-Type": "application/json"}
            request = urllib.request.Request(self.url + path, data=payload, method=method, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=20) as r:
                    text = r.read()
                return json.loads(text) if text else None
            except urllib.error.HTTPError as e:
                if e.code == 401 and not fresh:
                    continue  # the login ran out: once more with a new one
                raise NavidromeError(f"Navidrome: {method} {path}: HTTP {e.code}") from e
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise NavidromeError(f"Navidrome not reachable: {e}") from e
        raise NavidromeError("unreachable")

    def users(self) -> list[dict[str, Any]]:
        """Navidrome's accounts: id, userName, isAdmin, ..."""
        return list(self.call("GET", "/api/user") or [])

    def playlists(self) -> list[dict[str, Any]]:
        """Every user's playlists (an admin sees all): id, name, path (of an imported file), ownerId, ..."""
        return list(self.call("GET", "/api/playlist?_start=0&_end=100000") or [])

    def update_playlist(self, playlist_id: str, fields: dict[str, Any]) -> None:
        """Change a playlist's fields (ownerId, comment); Navidrome keeps them when its file is imported again."""
        self.call("PUT", f"/api/playlist/{playlist_id}", fields)

    def delete_playlist(self, playlist_id: str) -> None:
        self.call("DELETE", f"/api/playlist/{playlist_id}")

    def songs(self) -> list[dict[str, Any]]:
        """Every song: id, path (in its library), missing (its file is gone), ..."""
        return list(self.call("GET", "/api/song?_start=0&_end=10000000") or [])

    def as_user(self, user: str, method: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        """A Subsonic call as one of Navidrome's users: its answer (subsonic-response)."""
        return as_user(self.url, user, method, params, 60)

    def scan(self) -> None:
        """A quick scan: Navidrome imports a playlist file its watcher missed."""
        self.as_user(self.user, "startScan")

    def starred(self, user: str) -> set[str]:
        """The songs the user gave a heart (their ids)."""
        songs = (self.as_user(user, "getStarred2").get("starred2") or {}).get("song") or []
        return {s["id"] for s in songs}

    def star(self, user: str, ids: list[str], on: bool = True) -> None:
        """Give the songs the user's heart (on), or take it back."""
        for i in range(0, len(ids), STAR_BATCH):
            self.as_user(user, "star" if on else "unstar", [("id", x) for x in ids[i : i + STAR_BATCH]])


def as_user(url: str, user: str, method: str, params: list[tuple[str, str]] | None, timeout: float) -> dict[str, Any]:
    """A Subsonic call as one of Navidrome's users (USER_HEADER): its answer (subsonic-response)."""
    query = urllib.parse.urlencode([("v", "1.16.1"), ("c", "echolot"), ("f", "json"), *(params or [])])
    request = urllib.request.Request(f"{url}/rest/{method}?{query}", headers={USER_HEADER: user})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            answer = json.load(r)["subsonic-response"]
    except urllib.error.HTTPError as e:
        raise NavidromeError(f"Navidrome: {method}: HTTP {e.code}") from e
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
        raise NavidromeError(f"Navidrome not reachable: {e}") from e
    if answer.get("status") != "ok":
        error = answer.get("error") or {}
        if error.get("code") == 10 and "'u'" in str(error.get("message")):  # asks for a login
            raise NavidromeError(UNTRUSTED)
        raise NavidromeError(f"Navidrome: {method} as {user}: {error.get('message')}")
    return answer


class Listener:
    """Navidrome as one of its users, by USER_HEADER alone (no login, no service account): their hearts and
    plays. Short timeouts: a page or the player waits."""

    def __init__(self, url: str, user: str, timeout: float = 4) -> None:
        self.url, self.user, self.timeout = url.rstrip("/"), user, timeout

    def songs(self, **query: str | int) -> list[dict[str, Any]]:
        """The native API's songs as the user sees them (with their heart: starred, starredAt; their plays:
        playCount, playDate), by its filters and order (path= is a start of the path, _sort, _order, _end)."""
        url = f"{self.url}/api/song?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(url, headers={USER_HEADER: self.user})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:  # (401: the header not trusted, or no such user)
            raise NavidromeError(UNTRUSTED if e.code == 401 else f"Navidrome: songs: HTTP {e.code}") from e
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise NavidromeError(f"Navidrome not reachable: {e}") from e
        return data if isinstance(data, list) else []

    def star(self, song_id: str, on: bool = True) -> None:
        """Give the song the user's heart (on), or take it back."""
        as_user(self.url, self.user, "star" if on else "unstar", [("id", song_id)], self.timeout)

    def scrobble(self, song_id: str, at: float | None = None) -> None:
        """The song plays now (at None), or was played from `at` (seconds since 1970): Navidrome counts it and
        passes it on to Last.fm or ListenBrainz where the user linked them."""
        played = [("time", str(int(at * 1000))), ("submission", "true")] if at else [("submission", "false")]
        as_user(self.url, self.user, "scrobble", [("id", song_id), *played], self.timeout)


def address(con: sqlite3.Connection) -> str:
    """Navidrome's address: the setting, else ECHOLOT_NAVIDROME_URL (how a new installation gets one)."""
    from echolot.settings import options

    return (options.get(con, options.Navidrome).url or os.environ.get("ECHOLOT_NAVIDROME_URL", "")).rstrip("/")


def service(con: sqlite3.Connection, vault: "Vault") -> Service | None:
    """The service account's client, None while its password is not set."""
    from echolot.settings import options

    url, password = address(con), vault.get(con, SERVICE_PASSWORD)
    return Service(url, options.get(con, options.Navidrome).service_user, password) if url and password else None
