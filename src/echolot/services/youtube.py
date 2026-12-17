"""YouTube (Music) playlists through YouTube Music's web API (ytmusicapi): public ones without an account, a
user's library (Liked Music, private playlists) with their browser login, a cookie (YouTube gives such apps no
keys). Per song the video, title and artists as YouTube Music names the song (not the video's title), album,
length and kind: atv (the release's audio), omv (an official video, often longer) or ugc (an upload, names as
uploaded). YouTube Music leaves out videos that no longer play; yt-dlp's listing has them (lists.youtube), state
says why."""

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
LIKED_MUSIC = "LM"  # an account's Liked Music, as a playlist
LIKES_IMAGE = "/static/youtube-likes.png"  # the likes' cover (tools/icons.py draws it)
NOT_MUSIC = {"SE"}  # the library's Episodes for later
LOGIN = "youtube.login"  # LOGIN:<user id>: a user's browser login (JSON: cookie, authuser)
SIGNED = "__Secure-3PAPISID"  # the cookie a login needs: requests are signed with it
# The cookies of a login bound to its device (Chrome, Edge): they last 10 min and only that browser renews them, so
# Google ends a copy of the login within hours
BOUND = ("__Secure-1PSIDRTS=", "__Secure-3PSIDRTS=")
FIREFOX = "Copy the cookie from a private window in Firefox."  # (it makes logins that are not bound)
COOKIE = re.compile(r"[\w.-]+=[^;\s'\"]*(?:;\s*[\w.-]+=[^;\s'\"]*)+")  # name=value; name=value...
FAILURES = (requests.RequestException, KeyError, TypeError, ValueError)  # Key/TypeError: not what was asked for


class YouTubeError(Exception):
    """A list YouTube does not hand out (private, deleted), a login it refuses or a failed request."""


def playlist_id(url: str) -> str | None:
    """The list= of a YouTube or YouTube Music link."""
    return (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("list") or [None])[0]


def login_name(user_id: int) -> str:
    return f"{LOGIN}:{user_id}"


def parse_login(pasted: str) -> dict[str, str]:
    """The login in what was copied of a request to music.youtube.com in the browser's developer tools: its
    cookie header's value, its headers or the request as cURL. Its account (x-goog-authuser): the first unless
    named."""
    cookies = [m.group(0) for m in COOKIE.finditer(pasted) if f"{SIGNED}=" in m.group(0)]
    if not cookies:
        raise YouTubeError("That has no YouTube login. Copy the cookie of a request while you are logged in.")
    account = re.search(r"x-goog-authuser['\"]?\s*:\s*['\"]?(\d+)", pasted, re.I)
    login = {"cookie": max(cookies, key=len), "authuser": account.group(1) if account else "0"}
    if bound(login):
        raise YouTubeError(f"This login works only in the browser it came from. {FIREFOX}")
    return login


def bound(login: dict[str, str]) -> bool:
    """Whether the login is bound to the device it came from (BOUND): a copy of it stops working within hours."""
    return any(name in login["cookie"] for name in BOUND)


def login_of(con: sqlite3.Connection, vault: "Vault", user_id: int) -> dict[str, str] | None:
    """A user's stored login."""
    value = vault.get(con, login_name(user_id))
    return json.loads(value) if value else None


def _client(login: dict[str, str] | None = None) -> "YTMusic":
    """YouTube Music as nobody, or as the login's account (each request signed anew from its cookie)."""
    from ytmusicapi import YTMusic
    from ytmusicapi.exceptions import YTMusicError
    from ytmusicapi.helpers import initialize_headers

    if login is None:
        return YTMusic()
    headers = dict(initialize_headers()) | {"cookie": login["cookie"], "x-goog-authuser": login["authuser"]}
    try:
        return YTMusic(auth=headers | {"authorization": "SAPISIDHASH"})  # (its kind: a browser login)
    except (YTMusicError, *FAILURES) as e:
        raise YouTubeError(f"YouTube did not take the login ({str(e)[:80]}).") from e


def me(login: dict[str, str]) -> dict[str, Any]:
    """The login's account: name, handle."""
    from ytmusicapi.exceptions import YTMusicError

    try:
        info = _client(login).get_account_info()
    except (YTMusicError, *FAILURES) as e:
        ended = f"YouTube ended this login, as it works only in the browser it came from. {FIREFOX}"
        raise YouTubeError(ended if bound(login) else "YouTube did not accept the login. Copy the cookie again.") from e
    return {"name": info.get("accountName") or info.get("channelHandle") or "", "handle": info.get("channelHandle")}


def library(login: dict[str, str]) -> list[dict[str, Any]]:
    """The playlists in the login's library, Liked Music first (liked; also when the library leaves it out): id,
    title, image, songs, own, owner."""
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
    """A playlist as nobody sees it, or as the login's account (its Liked Music, a private list): title, image
    (its largest thumbnail), author, the songs that play in list order (id, title, artists, album, length (s),
    kind) and every video listed (those greyed out too)."""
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
    """Whether a video plays (availability's states): available, blocked (not in this country) or gone
    (deleted, private, taken down for copyright: YouTube's reason as the detail); None when YouTube did not
    say (a failed request, a bot check)."""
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
