"""Deezer's public API (api.deezer.com), without an account or app: a profile's public playlists (its Loved
Tracks among them) and a playlist's songs with their ISRC. Deezer takes no new apps (since 2025), so a list
to sync must be public; a private one answers like a deleted one. Deezer allows about 50 requests per 5 s per
address: an answer of too many requests waits and asks again."""

import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

API = "https://api.deezer.com"
PAGE = 1000  # items per request
HEADERS = {"User-Agent": "Echolot (self-hosted music library)"}
QUOTA, NO_DATA = 4, 800  # Deezer's error codes: too many requests; no such item (also a private one)
WAIT = 5  # s before asking again after too many requests
SHORT_HOSTS = ("link.deezer.com", "deezer.page.link")  # the app's share links, which lead to the full one
LINK = re.compile(r"(?:www\.)?deezer\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?(playlist|profile)/(\d+)")


class DeezerError(Exception):
    """A list or profile Deezer does not hand out (private, deleted, a wrong link) or a failed request."""


def _link(url: str, kind: str) -> str | None:
    m = LINK.search(url)
    return m.group(2) if m and m.group(1) == kind else None


def playlist_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]playlist/<id> link."""
    return _link(url, "playlist")


def profile_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]profile/<id> link, or of a bare number."""
    return url.strip() if url.strip().isdigit() else _link(url, "profile")


def full_link(url: str) -> str:
    """A share link of the app (link.deezer.com/s/…) as the deezer.com link it leads to; others as they are."""
    parsed = urllib.parse.urlparse(url.strip() if "://" in url else "https://" + url.strip())
    if parsed.hostname not in SHORT_HOSTS:
        return url
    try:
        with urllib.request.urlopen(urllib.request.Request(parsed.geturl(), headers=HEADERS), timeout=15) as r:
            return r.geturl()
    except OSError as e:
        raise DeezerError(f"The share link did not open ({e}).") from e


def _get(url: str) -> dict[str, Any]:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as r:
                data = json.load(r)
        except (OSError, ValueError) as e:
            raise DeezerError(f"Deezer did not answer ({e}).") from e
        error = data.get("error") if isinstance(data, dict) else None
        if not error:
            return data
        if error.get("code") == QUOTA and attempt < 2:
            time.sleep(WAIT)
            continue
        if error.get("code") == NO_DATA:
            raise DeezerError("Deezer has nothing there. It is private, deleted or the link is wrong.")
        raise DeezerError(f"Deezer said: {error.get('message') or error}.")
    raise DeezerError("Deezer is busy. Try again in a minute.")


def _pages(path: str) -> Iterator[dict[str, Any]]:
    url: str | None = f"{API}{path}?limit={PAGE}"
    while url:
        page = _get(url)
        yield from page.get("data") or []
        url = page.get("next")


def user(uid: str) -> dict[str, Any]:
    """A profile: id, name, image."""
    d = _get(f"{API}/user/{uid}")
    return {"id": str(d["id"]), "name": d.get("name") or str(d["id"]), "image": d.get("picture_medium")}


def _playlist(p: dict[str, Any]) -> dict[str, Any]:
    owner = p.get("creator") or p.get("user") or {}
    return {
        "id": str(p["id"]),
        "title": p.get("title") or str(p["id"]),
        "image": p.get("picture_big") or p.get("picture_medium"),
        "songs": p.get("nb_tracks"),
        "loved": bool(p.get("is_loved_track")),
        "public": p.get("public", True) is not False,
        "owner": owner.get("name") or "",
        "owner_id": str(owner["id"]) if owner.get("id") else "",
        "checksum": p.get("checksum") or "",
        "url": f"https://www.deezer.com/playlist/{p['id']}",
    }


def playlists(uid: str) -> list[dict[str, Any]]:
    """A profile's public playlists, its own and those it added, Loved Tracks first (loved): id, title, image,
    songs, owner, checksum, url."""
    found = [_playlist(p) for p in _pages(f"/user/{uid}/playlists")]
    return sorted((p for p in found if p["public"]), key=lambda p: not p["loved"])


def title(p: dict[str, Any], profile_id: str | None) -> str:
    """A playlist's name: Loved Tracks as Deezer Likes (another profile's: '<owner> – Deezer Likes')."""
    if not p["loved"]:
        return p["title"]
    return "Deezer Likes" if p["owner_id"] == profile_id else f"{p['owner']} – Deezer Likes"


def playlist(pid: str) -> dict[str, Any]:
    """A public playlist's facts (as playlists gives them), without its songs."""
    return _playlist(_get(f"{API}/playlist/{pid}"))


def tracks(pid: str) -> list[dict[str, Any]]:
    """A public playlist's songs in order: id, title, artist, album, length (s), isrc, readable (it plays on
    Deezer), added (when it came into the list), url."""
    out = []
    for t in _pages(f"/playlist/{pid}/tracks"):
        artist = (t.get("artist") or {}).get("name") or ""
        out.append(
            {
                "id": str(t["id"]),
                "title": t.get("title") or "",
                "artist": artist,
                "album": (t.get("album") or {}).get("title") or "",
                "length": t.get("duration") or 0,
                "isrc": t.get("isrc") or None,
                "readable": t.get("readable", True) is not False,
                "added": t.get("time_add"),
                "url": t.get("link") or f"https://www.deezer.com/track/{t['id']}",
            }
        )
    return out
