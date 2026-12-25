"""MusicBrainz: whether a Deezer and a Spotify artist page are one artist (read only, no key). One request a second
from a named client, a 503 is retried after Retry-After."""

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from echolot import __version__, locks

API = "https://musicbrainz.org/ws/2"
USER_AGENT = f"Echolot/{__version__} ( https://github.com/Zweisteinium/echolot )"
PAUSE = 1.1  # s between requests
TRIES = 4  # while busy
LONGEST = 10  # s, longest Retry-After honoured
TIMEOUT = 20
_PACE = locks.Pace("musicbrainz")


class MusicBrainzError(RuntimeError):
    """Message for the log."""


def _get(path: str, query: list[tuple[str, str]]) -> dict[str, Any] | None:
    """None on 404."""
    url = f"{API}/{path}?{urllib.parse.urlencode([*query, ('fmt', 'json')])}"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    for _ in range(TRIES):
        _PACE.wait(PAUSE)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code != 503:
                raise MusicBrainzError(f"MusicBrainz: HTTP {e.code}") from e
            time.sleep(_after(e.headers.get("Retry-After")))
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise MusicBrainzError(f"MusicBrainz not reachable: {e}") from e
    raise MusicBrainzError("MusicBrainz is busy")


def _after(value: str | None) -> int:
    return min(max(int(value), 1), LONGEST) if value and value.isdigit() else 1


def artists_of(pages: list[str]) -> dict[str, set[str]]:
    """MusicBrainz artist ids per page URL (100 at most), pages unknown or with ended links left out."""
    found = _get("url", [*(("resource", p) for p in pages), ("inc", "artist-rels")]) or {}
    out = {}
    for page in found.get("urls", [found] if "resource" in found else []):
        ids = {r["artist"]["id"] for r in page.get("relations") or [] if r.get("artist") and not r.get("ended")}
        if ids:
            out[page["resource"]] = ids
    return out


def pages_of(artist_id: str) -> list[str]:
    found = _get(f"artist/{artist_id}", [("inc", "url-rels")]) or {}
    return [r["url"]["resource"] for r in found.get("relations") or [] if r.get("url") and not r.get("ended")]


def credits_of(isrc: str) -> list[str]:
    """Credited artists of an ISRC, a duo stays one. [] when unknown or the recordings disagree."""
    found = _get(f"isrc/{urllib.parse.quote(isrc)}", [("inc", "artist-credits")]) or {}
    lists = {_credit(r) for r in found.get("recordings") or []}
    return list(lists.pop()) if len(lists) == 1 else []


def _credit(recording: dict[str, Any]) -> tuple[str, ...]:
    return tuple(a["name"] for c in recording.get("artist-credit") or [] if (a := c.get("artist") or {}).get("name"))


def artist_url(artist_id: str) -> str:
    return f"https://musicbrainz.org/artist/{artist_id}"
