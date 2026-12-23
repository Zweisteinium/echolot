"""Song search in catalogues that need no account: Deezer (api.deezer.com, about 50 requests per 5 s) and
Apple Music (the iTunes Search API, about 20 per minute: callers cache). Each returns discover.Hit, best first;
CatalogError when it can't answer. An artist's releases on Apple Music too (artist pages)."""

import http.client
import json
import re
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
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise CatalogError(f"not reachable: {e}") from e


RANKS = 1_000_000  # Deezer's rank of the best known songs (a song's popularity, 0 up to this)


def deezer(query: str, limit: int = 20) -> list[Hit]:
    d = _get(f"https://api.deezer.com/search/track?limit={limit}&q={urllib.parse.quote(query)}")
    if "error" in d:  # (a quota or a bad query: answered with HTTP 200)
        raise CatalogError(str((d["error"] or {}).get("message") or d["error"]))
    out = []
    for n, t in enumerate(d.get("data") or []):
        album, artist = t.get("album") or {}, (t.get("artist") or {}).get("name") or ""
        hit = Hit("deezer", n, artist, t.get("title") or "", float(t.get("duration") or 0), album.get("title") or "")
        hit.url, hit.preview, hit.cover = t.get("link") or "", t.get("preview") or "", album.get("cover_medium") or ""
        hit.known = min(1.0, (t.get("rank") or 0) / RANKS)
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


def apple_namesakes(name: str, country: str = "US") -> list[dict[str, Any]]:
    """The artists of exactly this name on Apple Music, the best found first: id, name, url."""
    q = urllib.parse.urlencode({"term": name, "entity": "musicArtist", "limit": 10, "country": country})
    found = [a for a in _get(f"https://itunes.apple.com/search?{q}").get("results") or [] if a.get("artistId")]
    same = [a for a in found if rules.artist_key(a.get("artistName") or "") == rules.artist_key(name)]
    return [{"id": str(a["artistId"]), "name": a["artistName"], "url": _url(a.get("artistLinkUrl"))} for a in same]


def apple_releases(artist_id: str, country: str = "US") -> tuple[str, list[dict[str, Any]]]:
    """An Apple Music artist's name and releases, others' with them on too: title (without " - Single"),
    released, kind (single, ep, album, compile), own (theirs as its main artist); ('', []) for an unknown id."""
    q = urllib.parse.urlencode({"id": artist_id, "entity": "album", "limit": 200, "country": country})
    found = _get(f"https://itunes.apple.com/lookup?{q}").get("results") or []
    name = next((r.get("artistName") or "" for r in found if r.get("wrapperType") == "artist"), "")
    out = []
    for r in (r for r in found if r.get("collectionId")):
        title = re.sub(r" - (Single|EP)$", "", r.get("collectionName") or "")
        facts = {"title": title, "released": (r.get("releaseDate") or "")[:10] or None, "kind": _kind(r)}
        out.append(facts | {"own": str(r.get("artistId")) == str(artist_id)})
    return name, out


def apple_picture(page: str) -> str | None:
    """An Apple Music artist's picture, from their page (the iTunes API has none): an address any size can be asked
    of (apple_sized); None without one."""
    try:
        with urllib.request.urlopen(urllib.request.Request(page, headers=UA), timeout=TIMEOUT) as r:
            html = r.read(400_000).decode("utf-8", "replace")
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise CatalogError(f"not reachable: {e}") from e
    found = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    return found.group(1) if found and "mzstatic.com" in found.group(1) else None


def apple_sized(url: str, px: int) -> str:
    """An Apple Music picture at most px wide (it comes smaller if its original is)."""
    return re.sub(r"/[^/]+$", f"/{px}x{px}bb.jpg", url)


def _url(link: str | None) -> str:
    return (link or "").split("?uo=")[0]


def _kind(release: dict[str, Any]) -> str:
    """An Apple Music release's kind, which its name ends in (" - Single", " - EP")."""
    name = release.get("collectionName") or ""
    if name.endswith(" - Single"):
        return "single"
    if name.endswith(" - EP"):
        return "ep"
    return "compile" if release.get("collectionType") == "Compilation" else "album"
