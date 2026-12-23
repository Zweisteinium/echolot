"""MusicBrainz: which of its artists a page on Spotify or Deezer is (musicbrainz.org/ws/2, read only, no key).
Its editors keep artists of one name apart and link each to their pages elsewhere, so it tells whether a Deezer
artist and a Spotify artist are one (artists.musicbrainz). It allows a request a second from a client that names
itself (USER_AGENT), so requests are PAUSE apart; when busy it answers 503, and the request is made again after its
Retry-After, TRIES times at most."""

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
PAUSE = 1.1  # seconds between two requests
TRIES = 4  # a request made at most this often while MusicBrainz is busy
LONGEST = 10  # seconds: the longest wait a Retry-After gets
TIMEOUT = 20
_PACE = locks.Pace("musicbrainz")


class MusicBrainzError(RuntimeError):
    """MusicBrainz did not answer as expected (message for the log)."""


def _get(path: str, query: list[tuple[str, str]]) -> dict[str, Any] | None:
    """MusicBrainz's answer; None: it knows nothing of that (404)."""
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
    """Seconds to wait after a 503: its Retry-After (1 to LONGEST), else 1."""
    return min(max(int(value), 1), LONGEST) if value and value.isdigit() else 1


def artists_of(pages: list[str]) -> dict[str, set[str]]:
    """The MusicBrainz artists (ids) linked to each page (an artist's address on Spotify or Deezer), in one request
    (up to 100 pages); a page it doesn't know, or whose links ended, is left out."""
    found = _get("url", [*(("resource", p) for p in pages), ("inc", "artist-rels")]) or {}
    out = {}
    for page in found.get("urls", [found] if "resource" in found else []):
        ids = {r["artist"]["id"] for r in page.get("relations") or [] if r.get("artist") and not r.get("ended")}
        if ids:
            out[page["resource"]] = ids
    return out


def pages_of(artist_id: str) -> list[str]:
    """The pages elsewhere (addresses) MusicBrainz links one of its artists to, those that ended left out."""
    found = _get(f"artist/{artist_id}", [("inc", "url-rels")]) or {}
    return [r["url"]["resource"] for r in found.get("relations") or [] if r.get("url") and not r.get("ended")]


def credits_of(isrc: str) -> list[str]:
    """The artists MusicBrainz credits on the recordings of an ISRC, each as it lists them (a duo stays one), in
    one request; [] when it knows none, or its recordings of the ISRC credit different artists."""
    found = _get(f"isrc/{urllib.parse.quote(isrc)}", [("inc", "artist-credits")]) or {}
    lists = {_credit(r) for r in found.get("recordings") or []}
    return list(lists.pop()) if len(lists) == 1 else []


def _credit(recording: dict[str, Any]) -> tuple[str, ...]:
    return tuple(a["name"] for c in recording.get("artist-credit") or [] if (a := c.get("artist") or {}).get("name"))


def artist_url(artist_id: str) -> str:
    return f"https://musicbrainz.org/artist/{artist_id}"
