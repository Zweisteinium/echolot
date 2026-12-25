"""Discogs release search (read only, personal token, 60 requests a minute). The API cannot add releases."""

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from echolot import __version__, locks

API = "https://api.discogs.com"
TOKEN = "discogs.token"
USER_AGENT = f"Echolot/{__version__} +https://github.com/Zweisteinium/echolot"
PAUSE = 1.1  # s between requests
TIMEOUT = 20
_PACE = locks.Pace("discogs")


class DiscogsError(RuntimeError):
    """Message for the log."""


class Refused(DiscogsError):
    """Token refused (401, 403) or asked to wait over a minute (429)."""


@dataclass(frozen=True)
class Release:
    id: int
    artists: str  # as Discogs writes them: "Funk Tribu, ANDATA", "Various"
    title: str
    formats: tuple[str, ...]
    label: str
    catno: str
    year: str

    @property
    def url(self) -> str:
        return f"https://www.discogs.com/release/{self.id}"

    @property
    def digital(self) -> bool:
        return "File" in self.formats


def _get(token: str, path: str, **query: Any) -> dict[str, Any]:
    url = f"{API}{path}?{urllib.parse.urlencode(query)}" if query else API + path
    headers = {"Authorization": f"Discogs token={token}", "User-Agent": USER_AGENT}
    for attempt in range(2):
        _PACE.wait(PAUSE)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Refused("Discogs refused the token") from e
            if e.code == 429 and not attempt:
                time.sleep(60)  # its limit counts the last minute
                continue
            if e.code == 429:
                raise Refused("Discogs: too many requests") from e
            raise DiscogsError(f"Discogs: HTTP {e.code}") from e
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise DiscogsError(f"Discogs not reachable: {e}") from e
    raise DiscogsError("Discogs: no answer")


def identity(token: str) -> str:
    return str(_get(token, "/oauth/identity").get("username") or "")


def search(token: str, artist: str, title: str) -> list[Release]:
    """Full-text search over names, titles and tracks."""
    found = _get(token, "/database/search", q=f"{artist} {title}", type="release", per_page=50)
    return [r for x in found.get("results") or [] if (r := _release(x))]


def _release(x: dict[str, Any]) -> Release | None:
    if not isinstance(x, dict) or not x.get("id"):
        return None
    artists, _, title = str(x.get("title") or "").partition(" - ")
    return Release(
        id=int(x["id"]),
        artists=artists if title else "",
        title=title or artists,
        formats=tuple(str(f) for f in x.get("format") or []),
        label=str((x.get("label") or [""])[0]),
        catno=str(x.get("catno") or ""),
        year=str(x.get("year") or ""),
    )


def names(text: str) -> list[str]:
    """Artists without Discogs' same-name numbers "(2)" and as-written marks "*"."""
    parts = re.split(r",\s+|\s+(?:&|feat\.?|ft\.?|vs\.?|x)\s+", text, flags=re.I)
    return [n for p in parts if (n := re.sub(r"\s*\(\d+\)$", "", p.strip().rstrip("*")).strip())]
