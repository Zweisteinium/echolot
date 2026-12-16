"""Song search in catalogues that need no account: Deezer (api.deezer.com, about 50 requests per 5 s) and
Apple Music (the iTunes Search API, about 20 per minute: callers cache). Each returns discover.Hit, best first;
CatalogError when it can't answer. An artist's releases on Apple Music too (artist pages)."""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from echolot.library import rules
from echolot.library.discover import Hit

TIMEOUT = 6  # s: a search waits no longer for one catalogue
UA = {"User-Agent": "Echolot (self-hosted music library)"}


class CatalogError(RuntimeError):
    """A catalogue did not answer (unreachable, too many requests, an error)."""


def _get(url: str) -> Any:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise CatalogError(f"HTTP {e.code}") from e
    except (OSError, TimeoutError, ValueError) as e:
        raise CatalogError(f"not reachable: {e}") from e


def deezer(query: str, limit: int = 20) -> list[Hit]:
    d = _get(f"https://api.deezer.com/search/track?limit={limit}&q={urllib.parse.quote(query)}")
    if "error" in d:  # (a quota or a bad query: answered with HTTP 200)
        raise CatalogError(str((d["error"] or {}).get("message") or d["error"]))
    out = []
    for n, t in enumerate(d.get("data") or []):
        album, artist = t.get("album") or {}, (t.get("artist") or {}).get("name") or ""
        hit = Hit("deezer", n, artist, t.get("title") or "", float(t.get("duration") or 0), album.get("title") or "")
        hit.url, hit.preview, hit.cover = t.get("link") or "", t.get("preview") or "", album.get("cover_medium") or ""
        out.append(hit)
    return out


def track(track_id: str) -> dict[str, Any]:
    """A Deezer track as of now: its preview address (the ones in a search answer expire), isrc, ..."""
    d = _get(f"https://api.deezer.com/track/{urllib.parse.quote(track_id)}")
    if "error" in d:
        raise CatalogError(str((d["error"] or {}).get("message") or d["error"]))
    return d


def apple(query: str, country: str = "US", limit: int = 20) -> list[Hit]:
    q = urllib.parse.urlencode({"term": query, "media": "music", "entity": "song", "limit": limit, "country": country})
    out = []
    for n, t in enumerate(_get(f"https://itunes.apple.com/search?{q}").get("results") or []):
        seconds, album = (t.get("trackTimeMillis") or 0) / 1000, t.get("collectionName") or ""
        hit = Hit("apple", n, t.get("artistName") or "", t.get("trackName") or "", seconds, album)
        hit.url, hit.preview = (t.get("trackViewUrl") or "").split("?uo=")[0], t.get("previewUrl") or ""
        hit.cover = (t.get("artworkUrl100") or "").replace("100x100bb", "250x250bb")
        hit.year = (t.get("releaseDate") or "")[:4]
        out.append(hit)
    return out


def apple_artist_name(artist_id: str) -> str:
    """The name of an Apple Music artist ('' if Apple Music does not know the id)."""
    found = _get(f"https://itunes.apple.com/lookup?id={urllib.parse.quote(artist_id)}").get("results") or [{}]
    return found[0].get("artistName") or ""


def apple_artist(name: str, country: str = "US") -> dict[str, Any] | None:
    """The artist of exactly this name on Apple Music, with their releases by kind (single, ep, album, compile) and
    how many releases of others credit them (appears); None if Apple Music has none of that name."""
    q = urllib.parse.urlencode({"term": name, "entity": "musicArtist", "limit": 10, "country": country})
    key = rules.artist_key(name)
    found = [a for a in _get(f"https://itunes.apple.com/search?{q}").get("results") or [] if a.get("artistId")]
    found = [a for a in found if rules.artist_key(a.get("artistName") or "") == key]
    if not found:
        return None
    aid = found[0]["artistId"]
    q = urllib.parse.urlencode({"id": aid, "entity": "album", "limit": 200, "country": country})
    releases = [r for r in _get(f"https://itunes.apple.com/lookup?{q}").get("results") or [] if r.get("collectionId")]
    own = [r for r in releases if r.get("artistId") == aid]
    url = (found[0].get("artistLinkUrl") or "").split("?uo=")[0]
    return {"url": url, "kinds": [_kind(r) for r in own], "appears": len(releases) - len(own)}


def _kind(release: dict[str, Any]) -> str:
    """An Apple Music release's kind, which its name ends in (" - Single", " - EP")."""
    name = release.get("collectionName") or ""
    if name.endswith(" - Single"):
        return "single"
    if name.endswith(" - EP"):
        return "ep"
    return "compile" if release.get("collectionType") == "Compilation" else "album"
