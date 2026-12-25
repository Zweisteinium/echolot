"""LRCLIB, a free lyrics database. Anyone can add entries, so library/lyrics checks each."""

import contextlib
import http.client
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

from echolot import __version__, locks

API = "https://lrclib.net/api"
UA = {"User-Agent": f"Echolot/{__version__} (self-hosted music library)"}
TIMEOUT = 20  # s: an entry not cached there may be looked up elsewhere first
SPACING = 1.0  # s between requests (run by volunteers)
_PACE = locks.Pace("lrclib")
_local = threading.local()  # .timeout: this thread's, while quick()


@contextlib.contextmanager
def quick(timeout: float) -> Iterator[None]:
    """Shorter timeout for this thread (a file just filed)."""
    _local.timeout = timeout
    try:
        yield
    finally:
        _local.timeout = None


class LrclibError(RuntimeError):
    """Unreachable or failing, not: no entry."""


def _get(path: str, params: dict[str, Any]) -> Any:
    _PACE.wait(SPACING)
    url = f"{API}/{path}?{urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, '')})}"
    try:
        request = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(request, timeout=getattr(_local, "timeout", None) or TIMEOUT) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):  # no such entry or a question it rejects: not a failure
            return None
        raise LrclibError(f"LRCLIB: HTTP {e.code}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:  # includes IncompleteRead
        raise LrclibError(f"LRCLIB not reachable: {e!r}") from e


def get(artist: str, title: str, album: str | None, length: float) -> dict[str, Any] | None:
    """Matches length within 2 s."""
    params = {"artist_name": artist, "track_name": title, "album_name": album, "duration": round(length)}
    return _entry(_get("get", params))


def search(artist: str, title: str) -> list[dict[str, Any]]:
    """Any length or album, best first."""
    found = _get("search", {"artist_name": artist, "track_name": title})
    return [entry for e in found if (entry := _entry(e))] if isinstance(found, list) else []


TEXTS = ("trackName", "artistName", "albumName", "plainLyrics", "syncedLyrics")


def _entry(found: Any) -> dict[str, Any] | None:
    """None for an answer of another shape."""
    if not isinstance(found, dict) or not found.get("id"):
        return None
    length = found.get("duration")
    if not isinstance(length, (int, float)) or isinstance(length, bool):
        return None
    return found if all(isinstance(found.get(k), (str, type(None))) for k in TEXTS) else None
