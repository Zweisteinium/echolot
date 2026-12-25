"""Spotify Web API with the user's own developer app (development mode: 5 users, owner needs Premium). Playlists
the API withholds are read from their embed."""

import base64
import http.client
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from echolot import locks
from echolot.settings import options
from echolot.settings.vault import Vault

log = logging.getLogger(__name__)

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPES = "user-library-read playlist-read-private playlist-read-collaborative user-follow-read"
LIKED_SONGS_IMAGE = "https://misc.scdn.co/liked-songs/liked-songs-640.png"
SECRET, REFRESH = "spotify.client_secret", "spotify.refresh_token"  # REFRESH:<user id>


def refresh_name(user_id: int) -> str:
    return f"{REFRESH}:{user_id}"


_tokens: dict[str, tuple[str, float]] = {}  # refresh token hash -> (access token, expires)
_lock = threading.Lock()
REST_KEY = "spotify_resting_until"  # meta: unix time until which Spotify asked to be left alone (429)
SHORT_WAIT = 60  # s: shorter Retry-After is waited out, longer stops all requests
SPACING = 0.3  # s between requests (Spotify counts per 30 s)
ME_SECONDS = 3600  # s /me is cached
_rest = {"until": 0.0}
_PACE = locks.Pace("spotify")
_me: dict[str, tuple[float, dict[str, Any]]] = {}  # refresh token hash -> (when, /me)
CAPPED = 10  # max limit for development-mode apps since 2026 (400 above)
_LIMIT = re.compile(r"([?&]limit=)(\d+)")
_capped = {"app": False}  # learned from the first refusal


def resting_until(con: sqlite3.Connection) -> float:
    """Stored, so a restart keeps waiting: asking early lengthens the wait."""
    from echolot import db

    try:
        stored = float(db.get_meta(con, REST_KEY, "0") or 0)
    except (sqlite3.Error, ValueError):
        stored = 0.0
    return max(_rest["until"], stored)


def rest(con: sqlite3.Connection, seconds: float) -> float:
    from echolot import db

    until = time.time() + seconds
    _rest["until"] = max(_rest["until"], until)
    try:
        with con:
            db.set_meta(con, REST_KEY, str(until))
    except sqlite3.Error as e:  # kept in memory meanwhile
        log.warning("spotify: the wait until %s not stored: %s", until, e)
    log.warning("spotify: too many requests, asked to wait %d s: no requests until then", seconds)
    return until


def _space() -> None:
    _PACE.wait(SPACING)


def release_facts(t: dict[str, Any]) -> dict[str, Any]:
    """released as precise as Spotify knows, None where unknown."""
    album = t.get("album") or {}
    facts = {"released": album.get("release_date"), "track": t.get("track_number")}
    facts |= {"tracks": album.get("total_tracks"), "disc": t.get("disc_number")}
    return {k: v or None for k, v in facts.items()}


RELEASE_KINDS = ("album", "single", "compilation", "appears_on")
GROUPS = ",".join(RELEASE_KINDS)
ARTIST_ID = re.compile(r"[0-9A-Za-z]{22}")
ALBUMS = 20  # albums per barcode request (limit)


def _release(a: dict[str, Any], codes: dict, songs: dict, others: dict) -> dict[str, Any]:
    out = {"title": a.get("name") or "", "released": a.get("release_date") or None}
    facts = {"upc": codes.get(a["id"], ""), "songs": songs.get(a["id"], []), "with": others.get(a["id"], [])}
    return out | {"kind": a.get("album_group") or ""} | facts


def _ids(track: dict[str, Any]) -> set[str]:
    return {a["id"] for a in track.get("artists") or [] if a.get("id")}


def _artist(a: dict[str, Any]) -> dict[str, Any]:
    out = {"id": a["id"], "name": a.get("name") or "", "followers": (a.get("followers") or {}).get("total")}
    out |= {
        "genres": list(a.get("genres") or []),
        "popularity": a.get("popularity"),
        "picture": picture(a.get("images")),
        "largest": largest(a.get("images")),
    }
    return out | {"url": (a.get("external_urls") or {}).get("spotify") or f"https://open.spotify.com/artist/{a['id']}"}


PICTURE = 300  # px wanted of an artist picture (Spotify has 640, 320, 160)


def picture(images: list[dict[str, Any]] | None) -> str | None:
    """Smallest at least PICTURE wide, else largest."""
    sized = sorted((i for i in images or [] if i.get("url")), key=lambda i: i.get("width") or 0)
    wide = [i["url"] for i in sized if (i.get("width") or 0) >= PICTURE]
    return wide[0] if wide else sized[-1]["url"] if sized else None


def largest(images: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    sized = [i for i in images or [] if i.get("url")]
    return max(sized, key=lambda i: i.get("width") or 0) if sized else None


class SpotifyError(RuntimeError):
    """Not connected or refused (message for the user)."""


class SpotifyNotFound(SpotifyError):
    """404: gone, or Spotify's own playlist (see embedded)."""


class SpotifyScope(SpotifyError):
    """403: a newer permission is missing, connecting again gives it."""


GONE = "Spotify no longer shows it. It was deleted or made private."


class SpotifyResting(SpotifyError):
    """429, no requests until `until`."""

    def __init__(self, until: float) -> None:
        self.until = until
        form = "%H:%M" if until - time.time() < 20 * 3600 else "%d.%m. %H:%M"
        self.when = time.strftime(form, time.localtime(until))  # as the pages show it
        super().__init__(f"Spotify asked Echolot to wait until {self.when} after too many requests.")


EMBED = "https://open.spotify.com/embed/playlist/"
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)


def embedded(pid: str) -> dict[str, Any]:
    """A public playlist as the embed shows it, long ones may be cut short. SpotifyNotFound when gone or private
    (the
    embed's "Page not found" is HTTP 200)."""
    req = urllib.request.Request(EMBED + pid, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            found = _NEXT_DATA.search(r.read().decode(errors="replace"))
        page = json.loads(found.group(1) if found else "")["props"]["pageProps"]
        if page.get("status") == 404:
            raise SpotifyNotFound(GONE)
        entity = page["state"]["data"]["entity"]
    except urllib.error.HTTPError as e:
        raise (SpotifyNotFound(GONE) if e.code == 404 else SpotifyError(f"Spotify: HTTP {e.code}")) from e
    except (OSError, ValueError, AttributeError, KeyError, TypeError, http.client.HTTPException) as e:
        raise SpotifyError(f"Spotify's embed not readable: {e}") from e
    uris = [str(t.get("uri") or "") for t in entity.get("trackList") or []]
    image = (((entity.get("coverArt") or {}).get("sources") or [{}])[0] or {}).get("url")
    ids = [u.removeprefix("spotify:track:") for u in uris if u.startswith("spotify:track:")]
    return {"name": entity.get("name") or "", "image": image, "owner": entity.get("subtitle") or "", "tracks": ids}


def playlist_id(url: str) -> str | None:
    m = re.search(r"playlist[/:]([A-Za-z0-9]+)", url)
    return m.group(1) if m else None


@dataclass
class Credentials:
    client_id: str
    client_secret: str | None
    refresh_token: str | None
    user_id: int | None = None  # None: the app's own access, catalogue only

    @classmethod
    def load(cls, con: sqlite3.Connection, vault: Vault, user_id: int | None = None) -> "Credentials":
        refresh = vault.get(con, refresh_name(user_id)) if user_id is not None else None
        return cls(options.get(con, options.Spotify).client_id, vault.get(con, SECRET), refresh, user_id)

    @property
    def app(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def connected(self) -> bool:
        return self.app and bool(self.refresh_token)


def _post_token(creds: Credentials, form: dict[str, str]) -> dict[str, Any]:
    auth = base64.b64encode(f"{creds.client_id}:{creds.client_secret}".encode()).decode()
    req = urllib.request.Request(
        f"{ACCOUNTS}/api/token",
        data=urllib.parse.urlencode(form).encode(),
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            detail = json.loads(body).get("error_description") or json.loads(body).get("error")
        except ValueError:
            detail = body[:200]
        raise SpotifyError(f"Spotify refused: {detail or e.code}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise SpotifyError(f"Spotify not reachable: {e}") from e


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = {"client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri,
             "scope": SCOPES, "state": state, "show_dialog": "true"}  # fmt: skip
    return f"{ACCOUNTS}/authorize?{urllib.parse.urlencode(query)}"


def exchange(con: sqlite3.Connection, vault: Vault, code: str, redirect_uri: str, user_id: int) -> None:
    creds = Credentials.load(con, vault)
    d = _post_token(creds, {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})
    if not d.get("refresh_token"):
        raise SpotifyError("Spotify answered without a refresh token.")
    with con:
        vault.set(con, refresh_name(user_id), d["refresh_token"])
    with _lock:
        _tokens.clear()


def _song_of(it: dict[str, Any]) -> dict[str, Any] | None:
    """None for a local file or episode."""
    song = song_of_track(it.get("item") or it.get("track"))
    return song and {**song, "added": it.get("added_at")}


def song_of_track(t: dict[str, Any] | None) -> dict[str, Any] | None:
    """None for a local file or episode."""
    if not t or t.get("type") not in (None, "track") or t.get("is_local") or not t.get("id"):
        return None
    artists = [a.get("name", "") for a in t.get("artists") or []]
    return {
        "id": t["id"],
        "artist": artists[0] if artists else "",
        "artists": artists,
        "title": t.get("name") or "",
        "album": (t.get("album") or {}).get("name") or "",
        "length": round((t.get("duration_ms") or 0) / 1000),
        "isrc": (t.get("external_ids") or {}).get("isrc"),
        **release_facts(t),
    }


class Spotify:
    """As a user, or as the app (client credentials, catalogue only)."""

    def __init__(self, con: sqlite3.Connection, vault: Vault, user_id: int | None = None) -> None:
        self.con, self.vault = con, vault
        self.creds = Credentials.load(con, vault, user_id)
        if not (self.creds.connected if user_id is not None else self.creds.app):
            raise SpotifyError("Spotify is not connected." if user_id is not None else "No Spotify app set up.")

    def token(self) -> str:
        if self.creds.user_id is None:
            return self._app_token()
        key = str(hash(self.creds.refresh_token))
        with _lock:
            cached = _tokens.get(key)
            if cached and cached[1] > time.time() + 60:
                return cached[0]
        d = _post_token(self.creds, {"grant_type": "refresh_token", "refresh_token": self.creds.refresh_token or ""})
        if (new := d.get("refresh_token")) and new != self.creds.refresh_token:  # Spotify may rotate it
            with self.con:
                self.vault.set(self.con, refresh_name(self.creds.user_id), new)
            self.creds.refresh_token = new
            key = str(hash(new))
        with _lock:
            _tokens[key] = (d["access_token"], time.time() + int(d.get("expires_in") or 3600))
        return d["access_token"]

    def _app_token(self) -> str:
        key = f"app:{self.creds.client_id}"
        with _lock:
            cached = _tokens.get(key)
            if cached and cached[1] > time.time() + 60:
                return cached[0]
        d = _post_token(self.creds, {"grant_type": "client_credentials"})
        with _lock:
            _tokens[key] = (d["access_token"], time.time() + int(d.get("expires_in") or 3600))
        return d["access_token"]

    def get(self, url: str, lang: str = "") -> dict[str, Any]:
        """`lang` is Accept-Language (without: names in the artist's own script)."""
        url = url if url.startswith("http") else API + url
        for attempt in range(6):
            if (until := resting_until(self.con)) > time.time():
                raise SpotifyResting(until)
            if _capped["app"]:  # a next-page URL keeps its original limit
                url = _LIMIT.sub(lambda m: m[1] + str(min(int(m[2]), CAPPED)), url)
            headers = {"Authorization": f"Bearer {self.token()}"} | ({"Accept-Language": lang} if lang else {})
            req = urllib.request.Request(url, headers=headers)
            _space()
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    wait = int(e.headers.get("Retry-After") or 10 * (attempt + 1))
                    if e.code == 429 and wait > SHORT_WAIT:  # asking before then lengthens it
                        raise SpotifyResting(rest(self.con, wait)) from e
                    log.info("spotify: HTTP %s, waiting %s s", e.code, wait)
                    time.sleep(min(wait, 120))
                    continue
                if e.code == 404:
                    raise SpotifyNotFound("not found") from e
                if e.code == 400 and not _capped["app"] and (m := _LIMIT.search(url)) and int(m[2]) > CAPPED:
                    _capped["app"] = True
                    log.info("spotify: this app gets %s results a request at most", CAPPED)
                    continue
                raise SpotifyError(f"Spotify: HTTP {e.code} for {url.split('?')[0]}") from e
            except (OSError, ValueError, http.client.HTTPException) as e:  # also cut off or not JSON
                if attempt == 5:
                    raise SpotifyError(f"Spotify not reachable: {e}") from e
                time.sleep(5 * (attempt + 1))
        raise SpotifyError(f"Spotify: giving up on {url.split('?')[0]}")

    def pages(self, url: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        next_url: str | None = url
        while next_url:
            d = self.get(next_url)
            items += d.get("items") or []
            next_url = d.get("next")
        return items

    # ------------------------------------------------------------ account and lists

    def me(self) -> dict[str, Any]:
        key = str(hash(self.creds.refresh_token))
        if (cached := _me.get(key)) and time.monotonic() - cached[0] < ME_SECONDS:
            return cached[1]
        d = self.get("/me")
        _me[key] = (time.monotonic(), d)
        return d

    def playlists(self) -> list[dict[str, Any]]:
        """Development-mode apps may read only own and collaborative playlists (readable False where the count is
        missing)."""
        me = self.me().get("id")
        out = []
        for p in self.pages("/me/playlists?limit=50"):
            if not p or not p.get("id"):
                continue
            listing = p.get("items") or p.get("tracks")
            out.append({
                "id": p["id"], "name": p.get("name") or "", "url": f"https://open.spotify.com/playlist/{p['id']}",
                "owner": (p.get("owner") or {}).get("display_name") or "", "own": (p.get("owner") or {}).get("id") == me,
                "collaborative": bool(p.get("collaborative")), "readable": listing is not None,
                "songs": (listing or {}).get("total") or 0,
                "image": ((p.get("images") or [{}])[0] or {}).get("url"),
            })  # fmt: skip
        return out

    def playlist(self, pid: str) -> dict[str, Any]:
        d = self.get(f"/playlists/{pid}?fields=name,images,snapshot_id,owner(display_name)")
        return {"name": d.get("name") or "", "image": ((d.get("images") or [{}])[0] or {}).get("url"),
                "snapshot": d.get("snapshot_id") or "", "owner": (d.get("owner") or {}).get("display_name")}  # fmt: skip

    def snapshots(self) -> dict[str, dict[str, str]]:
        pages = self.pages("/me/playlists?limit=50")
        return {
            p["id"]: {"snapshot": p.get("snapshot_id") or "", "name": p.get("name") or ""}
            for p in pages
            if p and p.get("id")
        }

    def likes_state(self) -> str:
        """Changes with every like or unlike (one request)."""
        d = self.get("/me/tracks?limit=1")
        it = (d.get("items") or [{}])[0] or {}
        return f"{d.get('total') or 0}:{it.get('added_at') or ''}:{(it.get('track') or {}).get('id') or ''}"

    def liked_count(self) -> int:
        return int(self.get("/me/tracks?limit=1").get("total") or 0)

    def items(self, pid: str | None) -> list[dict[str, Any]]:
        url = "/me/tracks?limit=50" if pid is None else f"/playlists/{pid}/items?limit=50"
        return [song for it in self.pages(url) if (song := _song_of(it))]

    def liked_since(self, known: set[str], count: int) -> list[dict[str, Any]] | None:
        """Likes added since a reading of `count` songs, read up to the first known. None if more than additions
        changed."""
        new: list[dict[str, Any]] = []
        url: str | None = "/me/tracks?limit=50"
        while url:
            d = self.get(url)
            for it in d.get("items") or []:
                song = _song_of(it)
                if song is None:
                    return None
                if song["id"] in known:  # the rest is the last reading if only additions
                    return new if d.get("total") == count + len(new) else None
                new.append(song)
            url = d.get("next")
        return None

    def tracks(self, ids: list[str]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for n in range(0, len(ids), 50):
            found += self.get(f"/tracks?ids={','.join(ids[n : n + 50])}").get("tracks") or []
        return [song for t in found if (song := song_of_track(t))]

    def track(self, track_id: str, lang: str = "") -> dict[str, Any]:
        return self.get(f"/tracks/{track_id}", lang)

    def find_track(self, artist: str, title: str) -> dict[str, Any] | None:
        q = urllib.parse.quote(f"track:{title} artist:{artist}")
        items = (self.get(f"/search?q={q}&type=track&limit=1").get("tracks") or {}).get("items") or []
        return items[0] if items else None

    def search(self, q: str, limit: int = 5, market: str = "") -> list[dict[str, Any]]:
        """`market` adds whether each plays there. Paged for CAPPED apps."""
        where = f"&market={market}" if market else ""
        url: str | None = f"/search?q={urllib.parse.quote(q)}&type=track&limit={limit}{where}"
        found: list[dict[str, Any]] = []
        while url and len(found) < limit:
            page = self.get(url).get("tracks") or {}
            found += page.get("items") or []
            url = page.get("next")
        return found[:limit]

    def by_isrc(self, isrc: str, market: str) -> dict[str, Any] | None:
        url = f"/search?q={urllib.parse.quote(f'isrc:{isrc}')}&type=track&limit=10&market={market}"
        items = (self.get(url).get("tracks") or {}).get("items") or []
        same = (t for t in items if ((t.get("external_ids") or {}).get("isrc") or "").upper() == isrc.upper())
        return next((t for t in same if t.get("is_playable") is not False), None)

    def followed_artists(self) -> list[dict[str, Any]]:
        """SpotifyScope for a login without user-follow-read."""
        out: list[dict[str, Any]] = []
        url: str | None = "/me/following?type=artist&limit=50"
        while url:
            try:
                d = self.get(url).get("artists") or {}
            except SpotifyError as e:
                if "HTTP 403" in str(e):
                    raise SpotifyScope("Connect Spotify again to see the artists you follow there.") from e
                raise
            for a in d.get("items") or []:
                images = sorted(a.get("images") or [], key=lambda i: abs((i.get("width") or 0) - 250))
                out.append({"id": a["id"], "name": a.get("name") or "", "picture": (images or [{}])[0].get("url")})
            url = d.get("next")
        return out

    def search_artists(self, name: str, limit: int = 5) -> list[dict[str, Any]]:
        found = self.get(f"/search?q={urllib.parse.quote(name)}&type=artist&limit={limit}").get("artists") or {}
        return [_artist(a) for a in found.get("items") or [] if a.get("id")]

    def artist(self, artist_id: str) -> dict[str, Any]:
        return _artist(self.get(f"/artists/{artist_id}"))

    def artist_releases(self, artist_id: str, upcs: bool = True) -> list[dict[str, Any]]:
        """Includes releases they appear on. Without `upcs` upc is '' and songs/with empty (saves requests)."""
        found = [a for a in self.pages(f"/artists/{artist_id}/albums?include_groups={GROUPS}&limit=50") if a.get("id")]
        codes: dict[str, str] = {}
        songs: dict[str, list[str]] = {}
        others: dict[str, list[str]] = {}
        for n in range(0, len(found) if upcs else 0, ALBUMS):
            for a in self.get(f"/albums?ids={','.join(a['id'] for a in found[n : n + ALBUMS])}").get("albums") or []:
                if not a:
                    continue
                tracks = a.get("tracks") or {}
                items = (tracks.get("items") or []) + (self.pages(tracks["next"]) if tracks.get("next") else [])
                codes[a["id"]] = (a.get("external_ids") or {}).get("upc") or ""
                theirs = [t for t in items if artist_id in _ids(t)]
                songs[a["id"]] = [t.get("name") or "" for t in theirs]
                others[a["id"]] = sorted({i for t in theirs for i in _ids(t)} - {artist_id})
        return [_release(a, codes, songs, others) for a in found]

    def release_total(self, artist_id: str) -> int:
        return int(self.get(f"/artists/{artist_id}/albums?include_groups={GROUPS}&limit=1").get("total") or 0)

    def own_total(self, artist_id: str) -> int:
        """without releases they only appear on"""
        return int(self.get(f"/artists/{artist_id}/albums?include_groups=album,single&limit=1").get("total") or 0)

    def credited(self, isrc: str) -> dict[str, str]:
        """id -> name on any release of the ISRC."""
        url = f"/search?q={urllib.parse.quote(f'isrc:{isrc}')}&type=track&limit=10"
        items = (self.get(url).get("tracks") or {}).get("items") or []
        same = [t for t in items if ((t.get("external_ids") or {}).get("isrc") or "").upper() == isrc.upper()]
        return {a["id"]: a.get("name") or "" for t in same for a in t.get("artists") or [] if a.get("id")}

    def artist_image(self, artist_id: str) -> str | None:
        return ((self.get(f"/artists/{artist_id}").get("images") or [{}])[0] or {}).get("url")
