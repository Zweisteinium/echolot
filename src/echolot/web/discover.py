"""Search page (Discover): Deezer, Apple Music and SoundCloud at once, merged by library/discover, and the
artists the search names on Deezer, to follow (library/artists).

Sources are asked in parallel for at most WAIT s; answers are cached CACHE_SECONDS (Apple Music allows about
20 searches a minute). A failed source rests REST s (Apple answers 403 when asked too often, and players
search on every keystroke). Whether the library has a hit: catalog.Catalog.song, as for the lists."""

import json
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as done
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from echolot.library import artists as followed
from echolot.library import catalog, discover, rules, tagging
from echolot.library.discover import Hit
from echolot.services import catalogs, deezer, spotify, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.settings import options, sources
from echolot.settings.sources import ConfigError
from echolot.web import sources as sources_page
from echolot.web import stats, wishes
from echolot.web.common import DB, page

router = APIRouter(include_in_schema=False)
WAIT = 8.0  # s for all sources together; a slower one is left out
CACHE_SECONDS = 600
MIN_LENGTH = 2  # characters a query needs
REST = 60.0  # s a source that failed is left out
_resting: dict[str, tuple[float, str]] = {}  # source -> (until, why)
_cache: dict[tuple[str, bool], tuple[float, list[Hit], dict[str, str]]] = {}
_artist_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
ARTISTS = 3  # artist cards above the songs at most
_lock = threading.Lock()
_pool = ThreadPoolExecutor(6, thread_name_prefix="discover")


def _soundcloud(request: Request, con: DB, user_id: int | None) -> Callable[[str], list[Hit]]:
    """SoundCloud's API with the user's login, else anyone's; without any, yt-dlp's search (fewer hits)."""
    vault = request.app.state.vault
    token = (user_id and sc_api.token_of(con, vault, user_id)) or sc_api.any_token(con, vault)
    if token:
        return lambda q: sc_api.search(token, q)
    ydl = ytdlp.YtDlp(request.app.state.settings.data_dir / "ytdlp")

    def search(q: str) -> list[Hit]:
        hits = []
        for n, r in enumerate(ydl.search(q, "soundcloud", threading.Event())):
            artist, title = ytdlp.artist_title(r["uploader"], "", r["title"])
            hits.append(Hit("soundcloud", n, artist, title, float(r["duration"] or 0), url=r["url"]))
        return hits

    return search


def search(
    request: Request, con: DB, query: str, user_id: int | None = None, wait: float = WAIT
) -> tuple[list[Hit], dict[str, str]]:
    """(hits, {source: why it gave none}); user_id: whose SoundCloud login (default: the request's user)."""
    if user_id is None and (user := getattr(request.state, "user", None)):
        user_id = user.id
    key = (" ".join(query.casefold().split()), bool(sc_api.any_token(con, request.app.state.vault)))
    with _lock:
        if (cached := _cache.get(key)) and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1], cached[2]
    country = options.get(con, options.Spotify).market
    asks: dict[str, Callable[[str], list[Hit]]] = {
        "deezer": catalogs.deezer,
        "apple": lambda q: catalogs.apple(q, country),
        "soundcloud": _soundcloud(request, con, user_id),
    }
    now = time.monotonic()
    failed = {name: why for name, (until, why) in _resting.items() if now < until}
    futures = {name: _pool.submit(ask, query) for name, ask in asks.items() if name not in failed}
    done(futures.values(), timeout=wait)
    hits: list[Hit] = []
    for name, f in futures.items():
        if not f.done():
            failed[name] = "no answer in time"
        elif e := f.exception():
            failed[name] = str(e)[:120]
            _resting[name] = (time.monotonic() + REST, failed[name])
        else:
            hits += f.result()
    if not failed:  # a failed source is asked again next time
        with _lock:
            if len(_cache) > 256:
                _cache.pop(next(iter(_cache)))
            _cache[key] = (time.monotonic(), hits, failed)
    return hits, failed


@router.get("/discover")
def discover_redirect(request: Request) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse("/" + (f"?{query}" if query else ""), status_code=301)


@router.get("/", response_class=HTMLResponse)
def discover_page(request: Request, con: DB, q: Annotated[str, Query()] = "") -> HTMLResponse:
    wished, own = _wished(request, con), _own(request, con, q)
    return page(request, "discover.html", nav="search", q=q, own=own, **{**wished, **_answer(request, con, q)})


@router.get("/discover/results", response_class=HTMLResponse)
def discover_results(request: Request, con: DB, q: Annotated[str, Query()] = "") -> HTMLResponse:
    """The catalogues' results. The address bar shows the search page with the query (reload, share)."""
    response = page(request, "_discover_results.html", q=q, **_answer(request, con, q))
    response.headers["HX-Replace-Url"] = "/?" + urllib.parse.urlencode({"q": q.strip()}) if q.strip() else "/"
    return response


@router.get("/discover/own", response_class=HTMLResponse)
def discover_own(request: Request, con: DB, q: Annotated[str, Query()] = "") -> HTMLResponse:
    """The songs of the user's lists the search names, at once (the catalogues take seconds)."""
    return page(request, "_discover_own.html", q=q, own=_own(request, con, q))


def _own(request: Request, con: DB, q: str) -> list[dict]:
    q = q.strip()
    return [] if len(q) < MIN_LENGTH or LINK.match(q) else stats.find(con, q, stats.scope(request.state.user))


NAMES = {"deezer": "Deezer", "apple": "Apple Music", "soundcloud": "SoundCloud"}


def _answer(request: Request, con: DB, q: str) -> dict:
    """The results, by index: what ▶ plays (plays), the library's entry (have) or the id to Get it by (ids)
    and the user's state of it (states)."""
    q = q.strip()
    out: dict = {"results": [], "failed": {}, "have": {}, "ids": {}, "states": {}, "plays": {}, "names": NAMES}
    if len(q) < MIN_LENGTH:
        return {**out, "seconds": 0}
    t0 = time.monotonic()
    if LINK.match(q):  # a list or an artist to follow, or a song searched by its names
        out["link"] = link = _link(request, con, q)
        if "song" not in link:
            return {**out, "seconds": time.monotonic() - t0}
        q = " ".join(link["song"])
    named = _pool.submit(_find_artists, q) if "link" not in out else None
    hits, failed = search(request, con, q)
    if named:  # (none if Deezer does not answer within WAIT)
        try:
            found = named.result(timeout=max(0.0, WAIT - (time.monotonic() - t0)))
        except (TimeoutError, deezer.DeezerError):
            found = []
        state = sources_page._state(con, request.state.user.id)
        out["artists"] = [sources_page._card(_artist_card(a), state) for a in found]
    results = discover.merge(hits)[:40]
    cat, now, user = catalog.Catalog.from_db(con), datetime.now().isoformat(timespec="seconds"), request.state.user
    for n, r in enumerate(results):
        out["plays"][n] = play(r.sources)
        if entries := cat.song(r.artist, r.title, r.seconds):
            out["have"][n] = entries[0]
        else:
            out["ids"][n] = sid = wishes.keep(con, r, now)[0]
            out["states"][n] = wishes.state(con, user, sid)
    wishes.forget_old(con)
    con.commit()
    return {**out, "results": results, "failed": failed, "seconds": time.monotonic() - t0}


LINK = re.compile(
    r"(?:https?://|spotify:|(?:www\.|m\.)?(?:open\.spotify|soundcloud|youtube|deezer)\.com/|youtu\.be/|link\.deezer\.com/)",
    re.I,
)
SPOTIFY_TRACK = re.compile(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?track/|spotify:track:)(\w+)")


def _find_artists(query: str) -> list[dict[str, Any]]:
    """Deezer's artists the search names (every word of their name in it, or every word of it in their name), the
    best first: at most ARTISTS, cached as the songs are. None when Deezer did not answer."""
    key, asked = " ".join(query.casefold().split()), rules.words(query)
    with _lock:
        if (cached := _artist_cache.get(key)) and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
    found = []
    for a in deezer.search_artists(query, limit=10):
        name = rules.words(a["name"])
        if name.strip() and (name in asked or asked in name):
            found.append(a)
    exact = rules.artist_key(query)
    if any(rules.artist_key(a["name"]) == exact for a in found):  # (then not their duets, which Deezer lists apart)
        found = [a for a in found if not _duet_of(a["name"], exact)]
    with _lock:
        if len(_artist_cache) > 256:
            _artist_cache.pop(next(iter(_artist_cache)))
        _artist_cache[key] = (time.monotonic(), found[:ARTISTS])
    return found[:ARTISTS]


def _duet_of(name: str, key: str) -> bool:
    """Whether an artist's name credits the artist of `key` first and someone with them ("Martin Garrix & Justin
    Mylo"): Deezer has an artist for many such pairs, with few fans."""
    return rules.artist_key(name) != key and rules.artist_key(rules.first_artist(name)) == key


def _artist_card(a: dict[str, Any]) -> dict[str, Any]:
    """An artist as Search shows them (sources._card adds whether the user follows them)."""
    card = {"key": followed.key_of(a["id"]), "service": followed.SERVICE, "url": a["url"], "name": a["name"]}
    return card | {"image": a["picture"], "owner": "", "songs": None, "fans": a["fans"], "releases": a["releases"]}


SPOTIFY_ARTIST = re.compile(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?artist/|spotify:artist:)(\w+)")


def _link(request: Request, con: sqlite3.Connection, url: str) -> dict[str, Any]:
    """A pasted link: {follow: a list's card (web/sources)}, {artist: an artist's card}, {song: (artist, title)}
    or {error}. A Spotify artist is found on Deezer by their name."""
    state = sources_page._state(con, request.state.user.id)
    try:
        if m := SPOTIFY_ARTIST.search(url):
            return {"artist": sources_page._card(_artist_card(_from_spotify(request, con, m.group(1))), state)}
        service, canonical = sources.parse_url(deezer.full_link(url))
        if service == followed.SERVICE:
            facts = deezer.artist(deezer.artist_id(canonical) or "")
            return {"artist": sources_page._card(_artist_card(facts), state)}
        name, image = sources_page._preview(con, request, service, canonical)
        card = {"key": sources.list_key(service, canonical), "service": service, "url": canonical, "name": name}
        return {"follow": sources_page._card(card | {"image": image}, state)}  # (Sync, or Synced if it is)
    except (ConfigError, deezer.DeezerError, spotify.SpotifyError) as e:
        why = str(e)
    if song := _track(request, con, url):
        return {"song": song}
    return {"error": why}


def _from_spotify(request: Request, con: sqlite3.Connection, spotify_id: str) -> dict[str, Any]:
    """The Deezer artist of a Spotify artist (artists.match on their name); ConfigError if Deezer lacks them."""
    name = spotify.Spotify(con, request.app.state.vault).get(f"/artists/{spotify_id}").get("name") or ""
    found = followed.match(name, deezer.search_artists(name)) if name else None
    if not found:
        raise ConfigError(f"Deezer does not know {name or 'that artist'}, so Echolot can't follow them.")
    return found


def _track(request: Request, con: sqlite3.Connection, url: str) -> tuple[str, str] | None:
    """A track link's artist and title: Spotify's API (the app's access), else oEmbed (SoundCloud, YouTube)."""
    if m := SPOTIFY_TRACK.search(url):
        try:
            t = spotify.Spotify(con, request.app.state.vault).track(m.group(1))
            return ", ".join(a["name"] for a in t.get("artists") or []), t.get("name") or ""
        except spotify.SpotifyError:
            return None
    host = urllib.parse.urlparse(url if "://" in url else "https://" + url).hostname or ""
    service = "soundcloud" if host.endswith("soundcloud.com") else "youtube" if "youtu" in host else ""
    if not service:
        return None
    from echolot.web.sources import OEMBED

    try:
        req = urllib.request.Request(OEMBED[service] + urllib.parse.quote(url, safe=""), headers=catalogs.UA)
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
    except (OSError, ValueError):
        return None
    title, author = d.get("title") or "", d.get("author_name") or ""
    title = title.removesuffix(f" by {author}") if service == "soundcloud" else title
    author = author.removesuffix(" - Topic")  # YouTube's auto-generated artist channels
    artist, title = ytdlp.artist_title(author, "", title)
    return (artist, tagging.clean_title(title, artist)) if title else None


def play(hits: Sequence[Hit | dict[str, Any]]) -> dict[str, str] | None:
    """What ▶ plays: a 30 s preview (Deezer, Apple Music), else SoundCloud's widget; None without either."""

    def get(h: Hit | dict[str, Any], name: str) -> str:
        return str(h.get(name) or "") if isinstance(h, dict) else str(getattr(h, name) or "")

    if pre := next((h for h in hits if get(h, "preview")), None):
        return {"kind": "preview", "src": get(pre, "preview"), "source": get(pre, "source"), "page": get(pre, "url")}
    if sc := next((h for h in hits if get(h, "source") == "soundcloud" and get(h, "url")), None):
        return {"kind": "soundcloud", "src": get(sc, "url"), "source": "soundcloud", "page": get(sc, "url")}
    return None


@router.post("/discover/{sid}/get", response_class=HTMLResponse)
def get_song(request: Request, con: DB, sid: str) -> HTMLResponse:
    """Get: the user wishes the song; it is searched at once and goes into their "Echolot · Wished"."""
    if (song := wishes.song(con, sid)) is None:
        raise HTTPException(404, "Echolot no longer knows this song. Search for it again.")
    wishes.like(con, request.state.user, sid, song, True, "on the Discover page")
    wishes.wish(request, con, request.state.user)
    response = page(request, "_discover_get.html", sid=sid, state="wished")
    response.headers["HX-Trigger"] = "wished"  # the Wished list reloads
    return response


@router.post("/discover/{sid}/forget", response_class=HTMLResponse)
def forget_song(request: Request, con: DB, sid: str) -> HTMLResponse:
    """Unwish (a file already fetched stays)."""
    if (song := wishes.song(con, sid)) is not None:
        wishes.like(con, request.state.user, sid, song, False, "on the Discover page")
        wishes.wish(request, con, request.state.user)
    return page(request, "_discover_wished.html", **_wished(request, con))


@router.get("/discover/wished", response_class=HTMLResponse)
def wished_list(request: Request, con: DB) -> HTMLResponse:
    return page(request, "_discover_wished.html", **_wished(request, con))


STAGES = {  # acquire.track's stage -> the Wished list's words
    "searching": "Searching Soulseek",
    "downloading": "Downloading",
    "checking": "Checking the audio",
    "other sources": "Searching YouTube and SoundCloud",
}


def _wished(request: Request, con: sqlite3.Connection) -> dict[str, Any]:
    """The user's wished songs, newest first, with their status. active: one is still on its way (the list
    then polls)."""
    runs, _ = request.app.state.worker.state()
    fetching = {key: f for run in runs.values() for key, f in dict(run.fetching).items()}
    rows = con.execute(
        "SELECT s.id, s.data, l.liked, so.file, coalesce(a.tries, 0) FROM discover_likes l "
        "JOIN discover_songs s ON s.id = l.song_id LEFT JOIN songs so ON so.key = 'discover:' || substr(s.id, 4) "
        "LEFT JOIN attempts a ON a.song_key = so.key WHERE l.user_id = ? ORDER BY l.liked DESC",
        (request.state.user.id,),
    )
    wished = []
    for sid, data, when, file, tries in rows:
        d = json.loads(data)
        f = fetching.get(wishes.song_key(sid))
        percent = None
        if file:
            status = "In your library"
        elif f:
            status = STAGES.get(f["stage"], f["stage"])
            if f["stage"] == "downloading" and f["total"]:
                percent = min(100, round(100 * f["done"] / f["total"]))
                status += f" {percent} %"
        elif tries:
            status = f"Not found yet · searched {tries}× · again later"
        else:
            status = "Not searched yet"
        wished.append(
            {
                **d,
                "id": sid,
                "liked": when,
                "file": file,
                "status": status,
                "fetching": bool(f),
                "percent": percent,
                "play": play(d["hits"]),
            }
        )
    return {"wished": wished, "active": any(not w["file"] for w in wished), "names": NAMES}
