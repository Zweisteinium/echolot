"""Deezer's public API (api.deezer.com), without an account or app: a profile's public playlists (its Loved
Tracks among them) and a playlist's songs with their ISRC; artists, their releases and a release's songs (the
followed artists, library/artists). Deezer takes no new apps (since 2025), so a list to sync must be public; a
private one answers like a deleted one. Deezer allows about 50 requests per 5 s per address: requests keep GAP
apart, and an answer of too many requests waits and asks again."""

import http.client
import json
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

from echolot import locks

API = "https://api.deezer.com"
PAGE = 1000  # items per request
HEADERS = {"User-Agent": "Echolot (self-hosted music library)"}
QUOTA, NO_DATA = 4, 800  # Deezer's error codes: too many requests; no such item (also a private one)
WAIT = 5  # s before asking again after too many requests
SHORT_HOSTS = ("link.deezer.com", "deezer.page.link")  # the app's share links, which lead to the full one
LINK = re.compile(r"(?:www\.)?deezer\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?(playlist|profile|artist|track)/(\d+)")
GAP = 0.11  # s between two requests: a followed artist's first read asks hundreds (one per release)
_PACE = locks.Pace("deezer")


class DeezerError(Exception):
    """A list or profile Deezer does not hand out (private, deleted, a wrong link) or a failed request."""


class NoData(DeezerError):
    """Deezer has nothing under that id (also a private list)."""


def _link(url: str, kind: str) -> str | None:
    m = LINK.search(url)
    return m.group(2) if m and m.group(1) == kind else None


def playlist_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]playlist/<id> link."""
    return _link(url, "playlist")


def artist_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]artist/<id> link."""
    return _link(url, "artist")


def track_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]track/<id> link."""
    return _link(url, "track")


def profile_id(url: str) -> str | None:
    """The id of a deezer.com/[en/]profile/<id> link, or of a bare number."""
    return url.strip() if url.strip().isdigit() else _link(url, "profile")


def full_link(url: str) -> str:
    """A share link of the app (link.deezer.com/s/…) as the deezer.com link it leads to; others as they are."""
    try:
        parsed = urllib.parse.urlparse(url.strip() if "://" in url else "https://" + url.strip())
    except ValueError:  # ("[Artist] Title", no link at all)
        return url
    if parsed.hostname not in SHORT_HOSTS:
        return url
    try:
        with urllib.request.urlopen(urllib.request.Request(parsed.geturl(), headers=HEADERS), timeout=15) as r:
            return r.geturl()
    except (OSError, http.client.HTTPException) as e:
        raise DeezerError(f"The share link did not open ({e}).") from e


def _get(url: str) -> dict[str, Any]:
    for attempt in range(3):
        _PACE.wait(GAP)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=30) as r:
                data = json.load(r)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise DeezerError(f"Deezer did not answer ({e}).") from e
        error = data.get("error") if isinstance(data, dict) else None
        if not error:
            return data
        if error.get("code") == QUOTA and attempt < 2:
            time.sleep(WAIT)
            continue
        if error.get("code") == NO_DATA:
            raise NoData("Deezer has nothing there. It is private, deleted or the link is wrong.")
        raise DeezerError(f"Deezer said: {error.get('message') or error}.")
    raise DeezerError("Deezer is busy. Try again in a minute.")


def _pages(path: str) -> Iterator[dict[str, Any]]:
    url: str | None = f"{API}{path}{'&' if '?' in path else '?'}limit={PAGE}"
    while url:
        page = _get(url)
        yield from page.get("data") or []
        url = page.get("next")


def named(tid: str) -> tuple[str, str]:
    """A track's artist and title."""
    d = _get(f"{API}/track/{tid}")
    return (d.get("artist") or {}).get("name") or "", d.get("title") or ""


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


def _artist(a: dict[str, Any]) -> dict[str, Any]:
    aid = str(a["id"])
    out = {"id": aid, "name": a.get("name") or aid, "picture": a.get("picture_medium") or a.get("picture") or None}
    return out | {"fans": a.get("nb_fan") or 0, "releases": a.get("nb_album") or 0, "url": artist_url(aid)}


def sized(picture: str, px: int) -> str:
    """A Deezer picture at most px wide (it comes smaller if its original is; above 1800 px it is refused)."""
    return re.sub(r"/\d+x\d+-", f"/{px}x{px}-", picture)


def artist_url(aid: str) -> str:
    return f"https://www.deezer.com/artist/{aid}"


def artist(aid: str) -> dict[str, Any]:
    """An artist: id, name, picture, fans, releases (how many Deezer lists), url."""
    return _artist(_get(f"{API}/artist/{aid}"))


def search_artists(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """The artists a search finds, the best first (as artist gives them)."""
    return [_artist(a) for a in _get(f"{API}/search/artist?limit={limit}&q={urllib.parse.quote(query)}")["data"]]


def _release(a: dict[str, Any]) -> dict[str, Any]:
    kind, upc = a.get("record_type") or "album", None if "upc" not in a else str(a["upc"] or "")
    out = {"id": str(a["id"]), "title": a.get("title") or "", "kind": kind, "released": a.get("release_date") or None}
    return out | {"upc": upc}


def releases(aid: str, name: str) -> list[dict[str, Any]]:
    """An artist's releases as a main artist, the newest first: id, title, kind (album, ep, single, compile),
    released (YYYY-MM-DD; None for one only the search found). Deezer lists a few hundred at most (Armin van
    Buuren: 424, back to 2015, 2026-12): the album search by the artist's name finds older ones."""
    found = {r["id"]: r for r in map(_release, _pages(f"/artist/{aid}/albums"))}
    query = urllib.parse.quote(f'artist:"{name}"')
    for a in _pages(f"/search/album?q={query}"):
        if str((a.get("artist") or {}).get("id")) == aid and str(a["id"]) not in found:
            found[str(a["id"])] = _release(a) | {"released": None}
    return list(found.values())


def release(rid: str) -> dict[str, Any]:
    """A release's facts, as releases gives them, with its upc ('': none; releases: None, not listed)."""
    return _release(_get(f"{API}/album/{rid}"))


SEARCHED = 300  # songs a search lists at most (Deezer's own limit)


def search_tracks(query: str, most: int = SEARCHED) -> list[dict[str, Any]]:
    """The songs a search finds (by title, artist or credit), the best first, `most` at most: id, title,
    artist_id, release (its album's id)."""
    out, url = [], f"{API}/search/track?limit={min(most, 100)}&q={urllib.parse.quote(query)}"
    while url and len(out) < most:
        page = _get(url)
        out += [_hit(t) for t in page.get("data") or []]
        url = page.get("next")
    return out[:most]


def top(aid: str) -> list[dict[str, Any]]:
    """An artist's most played songs (100 at most, one request), as search_tracks gives them: also songs on
    releases their list of releases leaves out (Armin van Buuren's "Freedom", 2026-12)."""
    return [_hit(t) for t in _get(f"{API}/artist/{aid}/top?limit=100").get("data") or []]


def _hit(t: dict[str, Any]) -> dict[str, Any]:
    by, album = t.get("artist") or {}, t.get("album") or {}
    song = {"id": str(t["id"]), "title": t.get("title") or "", "artist_id": str(by.get("id", ""))}
    return song | {"release": str(album.get("id", ""))}


def track(tid: str) -> dict[str, Any]:
    """A song with whom Deezer credits on it: id, title (with its version), artist and artist_id (its main
    artist's), credits and names (the ids and names of all its artists, featured ones too: credited), length,
    isrc, position, disc, and its release: release (id), album, released (YYYY-MM-DD)."""
    t = _get(f"{API}/track/{tid}")
    title, version = t.get("title") or "", " ".join((t.get("title_version") or "").split())
    if version and version.casefold() not in title.casefold():
        title = f"{title} {version}"
    album, by = t.get("album") or {}, t.get("artist") or {}
    song = {"id": str(t["id"]), "title": title, "artist": by.get("name") or "", "artist_id": str(by.get("id", ""))}
    song["credits"], song["names"] = [str(c.get("id")) for c in t.get("contributors") or []], credited(t)
    song |= {"length": t.get("duration") or 0, "isrc": t.get("isrc") or None, "position": t.get("track_position")}
    song |= {"disc": t.get("disk_number"), "release": str(album.get("id", "")), "album": album.get("title") or ""}
    return song | {"released": t.get("release_date") or album.get("release_date") or None}


def credited(t: dict[str, Any]) -> list[str]:
    """The names of the artists a song's page on Deezer (its track) credits, the main one first, each as Deezer
    lists them: a duo it lists as one artist ("Above & Beyond") stays one."""
    names = [(c.get("name") or "").strip() for c in t.get("contributors") or []]
    main = ((t.get("artist") or {}).get("name") or "").strip()
    names = list(dict.fromkeys(n for n in names if n)) or [main] * bool(main)
    return sorted(names, key=lambda n: n != main)


def credits(isrc: str) -> list[dict[str, str]]:
    """The artists Deezer credits with the recording of an ISRC (id, name). Empty if it does not know the ISRC."""
    try:
        t = _get(f"{API}/track/isrc:{urllib.parse.quote(isrc)}")
    except NoData:
        return []
    return [{"id": str(a["id"]), "name": a.get("name") or ""} for a in t.get("contributors") or []]


def by_isrc(isrc: str) -> dict[str, Any] | None:
    """The song of an ISRC on one of its releases (Deezer's pick), with that whole release as its album:
    record_type, artist (its main artist), nb_tracks, cover_xl. None if Deezer does not know the ISRC."""
    try:
        t = _get(f"{API}/track/isrc:{urllib.parse.quote(isrc)}")
        return t | {"album": _get(f"{API}/album/{t['album']['id']}")}
    except NoData:
        return None


def albums(aid: str) -> list[dict[str, Any]]:
    """An artist's releases as a main artist, the newest first, PAGE at most (one request; the artist page): as
    releases gives them, with cover and url."""
    found = _get(f"{API}/artist/{aid}/albums?limit={PAGE}").get("data") or []
    newest = sorted(found, key=lambda a: a.get("release_date") or "", reverse=True)
    return [_release(a) | {"cover": a.get("cover_medium") or None, "url": f"{ALBUM}{a['id']}"} for a in newest]


def _found_album(a: dict[str, Any]) -> dict[str, Any]:
    by = a.get("artist") or {}
    out = _release(a) | {"artist": by.get("name") or "", "artist_id": str(by.get("id", ""))}
    return out | {"tracks": a.get("nb_tracks") or 0, "cover": a.get("cover_medium") or None}


def search_albums(query: str, limit: int = 25) -> list[dict[str, Any]]:
    """The releases a search finds, the best first: as releases gives them, with artist, artist_id, tracks (how
    many) and cover."""
    found = _get(f"{API}/search/album?limit={limit}&q={urllib.parse.quote(query)}").get("data") or []
    return [_found_album(a) for a in found]


def album(rid: str) -> dict[str, Any]:
    """A release's facts, as search_albums gives them."""
    return _found_album(_get(f"{API}/album/{rid}"))


ALBUM = "https://www.deezer.com/album/"


def album_image(rid: str) -> str:
    """The address of a release's cover (500 px) by its id alone: Deezer leads on to the picture."""
    return f"{API}/album/{rid}/image?size=big"


def release_songs(rid: str) -> list[dict[str, Any]]:
    """A release's songs in order: id, title (with its version: "Levels (Radio Edit)"), artist (its main
    artist's name) and artist_id, length (s), isrc, position, disc, readable (it plays on Deezer)."""
    out = []
    for t in _pages(f"/album/{rid}/tracks"):
        title, version = t.get("title") or "", " ".join((t.get("title_version") or "").split())
        if version and version.casefold() not in title.casefold():
            title = f"{title} {version}"
        by = t.get("artist") or {}
        song = {"id": str(t["id"]), "title": title, "artist": by.get("name") or "", "artist_id": str(by.get("id", ""))}
        song |= {"length": t.get("duration") or 0, "isrc": t.get("isrc") or None, "position": t.get("track_position")}
        out.append(song | {"disc": t.get("disk_number"), "readable": t.get("readable", True) is not False})
    return out
