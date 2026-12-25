"""YouTube Music playlists through ytmusicapi, private ones with a browser cookie (no app keys). Kinds: atv
(release
audio), omv (official video, often longer), ugc (upload). Dead videos are left out, yt-dlp lists them."""

import json
import re
import sqlite3
import urllib.parse
from typing import TYPE_CHECKING, Any

import requests

if TYPE_CHECKING:
    from ytmusicapi import YTMusic

    from echolot.settings.vault import Vault

ACCOUNT_LISTS = {"LL": "your liked videos", "LM": "your liked music", "WL": "Watch later"}
KINDS = {"MUSIC_VIDEO_TYPE_ATV": "atv", "MUSIC_VIDEO_TYPE_OMV": "omv", "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC": "omv"}
LIKED_MUSIC = "LM"
LIKES_IMAGE = "/static/youtube-likes.png"
NOT_MUSIC = {"SE"}  # Episodes for later
LOGIN = "youtube.login"  # LOGIN:<user id>: JSON cookie, authuser
SIGNED = "__Secure-3PAPISID"  # requests are signed with this cookie
# device-bound cookies (Chrome, Edge) last 10 min and only that browser renews them: a copy dies within hours
BOUND = ("__Secure-1PSIDRTS=", "__Secure-3PSIDRTS=")
FIREFOX = "Copy the cookie from a private window in Firefox."  # its logins are not bound
COOKIE = re.compile(r"[\w.-]+=[^;\s'\"]*(?:;\s*[\w.-]+=[^;\s'\"]*)+")  # name=value; name=value
FAILURES = (requests.RequestException, KeyError, TypeError, ValueError)  # Key/TypeError: unexpected answer


class YouTubeError(Exception):
    """Private or deleted list, refused login or failed request."""


def playlist_id(url: str) -> str | None:
    return (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("list") or [None])[0]


def login_name(user_id: int) -> str:
    return f"{LOGIN}:{user_id}"


def parse_login(pasted: str) -> dict[str, str]:
    """From a copied cookie header, request headers or cURL. authuser 0 unless named."""
    cookies = [m.group(0) for m in COOKIE.finditer(pasted) if f"{SIGNED}=" in m.group(0)]
    if not cookies:
        raise YouTubeError("That has no YouTube login. Copy the cookie of a request while you are logged in.")
    account = re.search(r"x-goog-authuser['\"]?\s*:\s*['\"]?(\d+)", pasted, re.I)
    login = {"cookie": max(cookies, key=len), "authuser": account.group(1) if account else "0"}
    if bound(login):
        raise YouTubeError(f"This login works only in the browser it came from. {FIREFOX}")
    return login


def bound(login: dict[str, str]) -> bool:
    return any(name in login["cookie"] for name in BOUND)


def login_of(con: sqlite3.Connection, vault: "Vault", user_id: int) -> dict[str, str] | None:
    value = vault.get(con, login_name(user_id))
    return json.loads(value) if value else None


def _client(login: dict[str, str] | None = None) -> "YTMusic":
    """Signed anew per request from the cookie."""
    from ytmusicapi import YTMusic
    from ytmusicapi.exceptions import YTMusicError
    from ytmusicapi.helpers import initialize_headers

    if login is None:
        return YTMusic()
    headers = dict(initialize_headers()) | {"cookie": login["cookie"], "x-goog-authuser": login["authuser"]}
    try:
        return YTMusic(auth=headers | {"authorization": "SAPISIDHASH"})  # marks a browser login
    except (YTMusicError, *FAILURES) as e:
        raise YouTubeError(f"YouTube did not take the login ({str(e)[:80]}).") from e


def me(login: dict[str, str]) -> dict[str, Any]:
    from ytmusicapi.exceptions import YTMusicError

    try:
        info = _client(login).get_account_info()
    except (YTMusicError, *FAILURES) as e:
        ended = f"YouTube ended this login, as it works only in the browser it came from. {FIREFOX}"
        raise YouTubeError(ended if bound(login) else "YouTube did not accept the login. Copy the cookie again.") from e
    return {"name": info.get("accountName") or info.get("channelHandle") or "", "handle": info.get("channelHandle")}


def library(login: dict[str, str]) -> list[dict[str, Any]]:
    """Liked Music first, also when the library omits it."""
    from ytmusicapi.exceptions import YTMusicError

    try:
        found = _client(login).get_library_playlists(limit=None)
    except (YTMusicError, *FAILURES) as e:
        raise YouTubeError(f"YouTube did not hand out your library ({str(e)[:80]}).") from e
    out = []
    for p in found:
        pid = p.get("playlistId") or ""
        if not pid or pid in NOT_MUSIC:
            continue
        thumbs, count = p.get("thumbnails") or [], re.sub(r"\D", "", p.get("count") or "")
        owner = (p.get("description") or "").split(" • ")[0] if not p.get("owned") else ""
        about = {"image": thumbs[-1]["url"] if thumbs else None, "songs": int(count) if count else None}
        names = {"id": pid, "title": p.get("title") or pid, "liked": pid == LIKED_MUSIC, "own": bool(p.get("owned"))}
        out.append(names | about | {"owner": owner})
    if not any(p["liked"] for p in out):
        liked = {"id": LIKED_MUSIC, "title": "Liked Music", "liked": True, "own": True, "owner": ""}
        out.append(liked | {"image": None, "songs": None})
    return sorted(out, key=lambda p: not p["liked"])


def playlist_url(pid: str) -> str:
    return f"https://www.youtube.com/playlist?list={pid}"


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def playlist(pid: str, login: dict[str, str] | None = None) -> dict[str, Any]:
    """`songs` are the playable ones, the video list includes greyed-out ones."""
    from ytmusicapi.exceptions import YTMusicError

    try:
        data = _client(login).get_playlist(pid, limit=None)
    except (YTMusicError, *FAILURES) as e:
        raise YouTubeError(f"not readable: private, deleted or no answer ({str(e)[:80]})") from e
    songs, listed = [], []
    for t in data.get("tracks") or []:
        if not t.get("videoId"):
            continue
        listed.append(t["videoId"])
        if t.get("isAvailable") is False:
            continue
        artists = [a["name"] for a in t.get("artists") or [] if a.get("name")]
        album = (t.get("album") or {}).get("name") or ""
        kind = KINDS.get(t.get("videoType") or "", "ugc")
        song = {"id": t["videoId"], "title": t.get("title") or "", "artists": artists, "album": album}
        songs.append(song | {"length": t.get("duration_seconds") or 0, "kind": kind})
    thumbs = data.get("thumbnails") or []
    author = (data.get("author") or {}).get("name") if isinstance(data.get("author"), dict) else data.get("author")
    about = {
        "title": data.get("title") or pid,
        "image": thumbs[-1]["url"] if thumbs else None,
        "author": author or None,
    }
    return about | {"songs": songs, "listed": listed}


def state(video_id: str) -> tuple[str, str | None] | None:
    """available, blocked (this country) or gone (reason as detail). None when YouTube didn't say (failure, bot
    check)."""
    from ytmusicapi.exceptions import YTMusicError

    try:
        status = _client().get_song(video_id).get("playabilityStatus") or {}
    except (YTMusicError, *FAILURES):
        return None
    reason = status.get("reason") or ""
    if status.get("status") == "OK" or "confirm your age" in reason:
        return "available", None
    if "bot" in reason or not status.get("status"):
        return None
    return ("blocked", None) if "country" in reason else ("gone", reason[:200] or None)
