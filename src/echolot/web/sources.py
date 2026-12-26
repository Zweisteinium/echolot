"""The Sync page: account playlists and lists by link as cards. A list two users follow is fetched once; unfollowing
deletes nothing."""

import collections
import contextlib
import datetime
import json
import logging
import sqlite3
import threading
import time
import urllib.parse
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot import db
from echolot.jobs.youtube import DROP
from echolot.library import artists, recording, takes
from echolot.services import deezer, fetch, soundcloud, spotify, youtube
from echolot.settings import sources
from echolot.settings.sources import ConfigError
from echolot.web import cache, stats
from echolot.web.common import DB, back, page

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
MODES = ("off", "songs", "playlist")
KINDS = (("own", "Yours"), ("collab", "Collaborative"), ("other", "By others"))
NOT_READABLE = "Spotify withholds this playlist from private apps. Copy its songs into a playlist of yours."
FRESH_SECONDS = 300
_found: dict[tuple[str, int], tuple[float, list[dict[str, Any]]]] = {}  # (service, user) -> (when, cards)
_fetching: collections.defaultdict[tuple[str, int], threading.Lock] = collections.defaultdict(threading.Lock)
JOB = {
    "spotify": "sync",
    "soundcloud": "soundcloud",
    "youtube": "youtube",
    "deezer": "deezer",
}  # the job that reads its lists
JOB[artists.SERVICE] = "artists"
ACCOUNTS = ("spotify", "soundcloud", "youtube", "deezer")
FAILED = (spotify.SpotifyError, soundcloud.SoundCloudError, youtube.YouTubeError, deezer.DeezerError)


def _state(con: sqlite3.Connection, uid: int) -> dict[str, dict[str, Any]]:
    counts = {r["key"]: r for r in cache.get(con, stats.lists, None)}
    asks = dict(con.execute(f"SELECT list_key, count(*) FROM list_held WHERE why IN {takes.ASKED} GROUP BY list_key"))
    since = db.now(-DROP_SHOWN)
    drops = {k.removeprefix(DROP): json.loads(v) for k, v in con.execute(DROPS, (DROP + "%",))}
    out = {}
    for s in sources.user_lists(con, uid):
        c, drop = counts.get(s.key), drops.get(s.key)
        figures = {"songs": c["songs"], "have": c["have"], "title": c["title"]} if c else {"title": s.title}
        out[s.key] = {"mode": "playlist" if s.playlist else "songs", "songs": 0, "have": 0} | figures
        out[s.key] |= {"fetched": bool(c and c["fetched"]), "asks": asks.get(s.key, 0)}
        out[s.key]["drop"] = drop if drop and drop[2] >= since else None
    shared = "SELECT list_key, takes FROM list_rules WHERE list_key LIKE ? AND list_key IN (SELECT key FROM sources)"
    out[RULES] = dict(con.execute(shared, (artists.KEY + "%",)))
    return out


RULES = "rules:"  # key of the artists' rules in _state (no list key looks like it)


DROPS = "SELECT key, value FROM meta WHERE key LIKE ?"
DROP_SHOWN = datetime.timedelta(days=14)  # how long a card tells of a big drop (jobs/youtube._gone_twice)


def _card(card: dict[str, Any], state: dict[str, dict[str, Any]]) -> dict[str, Any]:
    s = state.get(card["key"])
    if card["service"] == artists.SERVICE:  # artists.TAKES; None: not followed
        card = card | {"takes": state.get(RULES, {}).get(card["key"])}
    if s is None:
        return card | {"mode": "off", "have": None, "in_library": None, "fetched": False, "asks": 0, "drop": None}
    shown = {"mode": s["mode"], "have": s["have"], "in_library": s["songs"], "fetched": bool(s["fetched"])}
    return card | shown | {"asks": s["asks"], "drop": s["drop"]}


def _cards_of(app: FastAPI, service: str, uid: int) -> list[dict[str, Any]]:
    """A stale cache is renewed in the background; concurrent callers share the first fetch."""
    key = (service, uid)
    cached = _found.get(key)
    if cached and time.time() - cached[0] < FRESH_SECONDS:
        return cached[1]
    lock = _fetching[key]
    if cached:
        if lock.acquire(blocking=False):
            threading.Thread(target=_renew, args=(app, service, uid, lock), daemon=True).start()
        return cached[1]
    with lock:
        return _found[key][1] if key in _found else _fetch(app, service, uid)


def _renew(app: FastAPI, service: str, uid: int, lock: threading.Lock) -> None:
    try:
        _fetch(app, service, uid)
    except (*FAILED, OSError) as e:
        log.info("renewing the %s lists of user %s: %s", service, uid, e)
    finally:
        lock.release()


def _fetch(app: FastAPI, service: str, uid: int) -> list[dict[str, Any]]:
    with contextlib.closing(db.connect(app.state.settings.db_path)) as con:
        cards = CARDS[service](app, con, uid)
    _found[(service, uid)] = (time.time(), cards)
    return cards


def _spotify_cards(app: FastAPI, con: sqlite3.Connection, uid: int) -> list[dict[str, Any]]:
    sp = spotify.Spotify(con, app.state.vault, uid)
    key = sources.spotify_likes_key(uid)
    likes = {"key": key, "service": "spotify", "url": "likes", "name": "Spotify Likes", "owner": "you"}
    cards = [likes | {"songs": sp.liked_count(), "image": spotify.LIKED_SONGS_IMAGE, "kind": "own"}]
    for p in sp.playlists():
        kind = "own" if p["own"] else "collab" if p["collaborative"] else "other"
        card = {"key": f"spotify:playlist:{p['id']}", "service": "spotify", "url": p["url"], "name": p["name"]}
        about = {"owner": "you" if p["own"] else p["owner"], "songs": p["songs"], "image": p["image"], "kind": kind}
        cards.append(card | about | {"note": "" if p["readable"] else NOT_READABLE})
    return cards


def _soundcloud_cards(app: FastAPI, con: sqlite3.Connection, uid: int) -> list[dict[str, Any]]:
    token = soundcloud.token_of(con, app.state.vault, uid)
    if not token:
        raise soundcloud.SoundCloudError("SoundCloud is not connected.")
    me = soundcloud.me(token)
    user = me["user"]
    likes = {"key": f"soundcloud:{user}/likes", "service": "soundcloud", "url": "likes", "name": "SoundCloud Likes"}
    cards = [likes | {"owner": "you", "songs": me["likes"], "image": soundcloud.LIKES_IMAGE, "kind": "own"}]
    for p in soundcloud.sets(token):
        try:
            _, url = sources.parse_url(p["url"])
        except ConfigError:
            continue
        card = {"key": f"soundcloud:{urllib.parse.urlparse(url).path.strip('/')}", "service": "soundcloud", "url": url}
        owner, kind = ("you", "own") if p["own"] else (p["owner"], "other")
        cards.append(card | {"name": p["name"], "owner": owner, "songs": p["songs"], "image": p["image"], "kind": kind})
    return cards


def _youtube_cards(app: FastAPI, con: sqlite3.Connection, uid: int) -> list[dict[str, Any]]:
    """Liked Music first."""
    login = youtube.login_of(con, app.state.vault, uid)
    if not login:
        raise youtube.YouTubeError("YouTube Music is not connected.")
    cards = []
    for p in youtube.library(login):
        if p["liked"]:
            card = {"key": sources.youtube_likes_key(uid), "url": "likes", "name": "YouTube Likes"}
        else:
            card = {"key": f"youtube:playlist:{p['id']}", "url": youtube.playlist_url(p["id"]), "name": p["title"]}
        own = p["own"] or p["liked"]
        image = youtube.LIKES_IMAGE if p["liked"] else p["image"]
        about = {"owner": "you" if own else p["owner"], "songs": p["songs"], "image": image}
        cards.append(card | about | {"service": "youtube", "kind": "own" if own else "other"})
    return cards


def _deezer_cards(app: FastAPI, con: sqlite3.Connection, uid: int) -> list[dict[str, Any]]:
    """Loved Tracks first."""
    profile = sources.deezer_profile(con, uid)
    if not profile:
        raise deezer.DeezerError("Deezer is not connected.")
    cards = []
    for p in deezer.playlists(profile["id"]):
        own = p["owner_id"] == profile["id"]
        name = deezer.title(p, profile["id"])
        card = {"key": f"deezer:playlist:{p['id']}", "service": "deezer", "url": p["url"], "name": name}
        about = {"owner": "you" if own else p["owner"], "songs": p["songs"], "image": p["image"]}
        cards.append(card | about | {"kind": "own" if own else "other"})
    return cards


CARDS = {"spotify": _spotify_cards, "soundcloud": _soundcloud_cards, "youtube": _youtube_cards, "deezer": _deezer_cards}


@router.get("/sources")
@router.get("/playlists")
def sources_redirect(request: Request) -> RedirectResponse:
    """old addresses"""
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(f"/sync{query}", status_code=301)


@router.get("/sync", response_class=HTMLResponse)
def sources_page(request: Request, con: DB) -> HTMLResponse:
    from echolot.web.accounts import connections

    followed = collections.Counter(x.service for x in sources.user_lists(con, request.state.user.id))
    lists = cache.get(con, stats.lists, request.state.user.id)
    record = bool(recording.recordable(con, [r["key"] for r in lists]))
    count = sum(
        r["service"] not in (artists.SERVICE, *sources.OWN) for r in lists
    )  # synced: neither artists nor Echolot's own
    extra = {"followed": followed, "count": count, "record": record}
    return page(request, "sources.html", nav="sync", **extra, **connections(request, con))


@router.get("/sources/found/{service}", response_class=HTMLResponse)
def found(request: Request, con: DB, service: str) -> HTMLResponse:
    if service not in ACCOUNTS:
        raise HTTPException(404, "No such service.")
    uid = request.state.user.id
    state = _state(con, uid)
    try:
        cards, error = _cards_of(request.app, service, uid), None
    except FAILED as e:
        cards, error = [], str(e)
    kinds = collections.Counter(c["kind"] for c in cards)
    shown, cards = [(k, label, kinds[k]) for k, label in KINDS if kinds[k]], [_card(c, state) for c in cards]
    return page(request, "_cards.html", cards=cards, error=error, service=service, kinds=shown)


@router.get("/sources/other", response_class=HTMLResponse)
def other(request: Request, con: DB) -> HTMLResponse:
    """Followed lists added by link, and likes whose account is not connected."""
    uid, shown, answered = request.state.user.id, set(), set()
    for service in ACCOUNTS:
        with contextlib.suppress(*FAILED):
            if found := {c["key"] for c in _cards_of(request.app, service, uid)}:
                shown |= found
                answered.add(service)
    state, cards = _state(con, uid), []
    for s in sources.user_lists(con, uid):
        likes = s.name in sources.LIKES and s.service in answered  # (without their account they are only here)
        if s.key in shown or likes or s.service in (*sources.OWN, artists.SERVICE):
            continue
        row = con.execute("SELECT title, cover_url FROM lists WHERE key = ?", (s.key,)).fetchone()
        name = (row["title"] if row else None) or s.title or s.url
        card = {"key": s.key, "service": s.service, "url": s.url, "name": name, "owner": "", "songs": None}
        cards.append(_card(card | {"image": row["cover_url"] if row else None}, state))
    return page(request, "_cards.html", cards=cards, error=None, service="other")


def _account_card(key: str, uid: int) -> dict[str, Any] | None:
    mine = (cards for (_, owner), (_, cards) in _found.items() if owner == uid)
    return next((c for cards in mine for c in cards if c["key"] == key), None)


def _db_card(con: sqlite3.Connection, key: str, service: str, url: str) -> dict[str, Any]:
    """The caller checks that the user may see it."""
    row = con.execute("SELECT title, cover_url FROM lists WHERE key = ?", (key,)).fetchone()
    name, image = (row["title"], row["cover_url"]) if row else (url, None)
    return {"key": key, "service": service, "url": url, "name": name, "owner": "", "songs": None, "image": image}


def _card_answer(request: Request, con: sqlite3.Connection, card: dict, error: str = "", at: str = "") -> Response:
    """The card again (at=link or artist), at=page the artist's page, or without script the page."""
    if at == "page" and (aid := artists.artist_of(card["key"])):
        target = f"/artists/{aid}" + (f"?{urllib.parse.urlencode({'error': error})}" if error else "")
        return Response(headers={"HX-Redirect": target}) if request.headers.get("hx-request") else back(target)
    if request.headers.get("hx-request"):
        c = _card(card, _state(con, request.state.user.id))
        template = {"link": "_discover_link.html", "artist": "_discover_artist.html"}.get(at, "_card.html")
        answer = page(request, template, c=c, error=error, fresh=True)
        if at == "artist":  # the followed artists are shown again
            answer.headers["HX-Trigger"] = "artists-changed"
        return answer
    home = "/artists" if card["service"] == artists.SERVICE else "/sync"
    return back(home, **({"error": error} if error else {"ok": "Saved."}))


@router.post("/sources/follow")
def follow(
    request: Request,
    con: DB,
    key: Annotated[str, Form()],
    service: Annotated[str, Form()],
    url: Annotated[str, Form()],
    mode: Annotated[str, Form()],
    at: Annotated[str, Form()] = "",
    which: Annotated[str, Form(alias="takes")] = "",
    spotify_id: Annotated[str, Form()] = "",
) -> Response:
    """off deletes nothing. An artist gets no Navidrome playlist and `takes` unless another follower chose."""
    uid = request.state.user.id
    account_card = _account_card(key, uid)
    mine, added = "SELECT 1 FROM sources WHERE user_id = ? AND key = ?", False
    theirs = not artists.artist_of(key) and con.execute(mine, (uid, key)).fetchone() is None  # maybe another user's
    card = account_card or _db_card(con, "" if theirs else key, service, url) | {"key": key}
    if mode not in MODES or service not in JOB:
        return _card_answer(request, con, card, "Unknown choice.", at)
    try:
        if url == "likes":
            user = sources.soundcloud_user(con, uid) if service == "soundcloud" else None
            sources.set_likes(con, uid, service, mode != "off", user)
            if mode != "off":
                sql = "SELECT key FROM sources WHERE user_id = ? AND service = ? AND likes = 1"
                if row := con.execute(sql, (uid, service)).fetchone():
                    sources.set_playlist(con, uid, row["key"], mode == "playlist")
        elif mode == "off":
            if con.execute(mine, (uid, key)).fetchone():
                sources.remove_list(con, uid, key)
        elif con.execute(mine, (uid, key)).fetchone():
            if service != artists.SERVICE:
                sources.set_playlist(con, uid, key, mode == "playlist")
        else:
            # its own key: the posted one may name another's list
            shown = mode == "playlist" and service != artists.SERVICE
            key, added = sources.add_list(con, uid, url, "", shown), True
    except ConfigError as e:
        return _card_answer(request, con, card, str(e), at)
    sources.sync_table(con)
    if added and service == artists.SERVICE:
        _followed(con, uid, key, which, spotify_id)
    if added and not account_card:  # named by its preview
        name, image = _preview(con, request, service, url)
        card |= {"key": key, "name": name, "image": image}
    if account_card or added:  # until first read it shows the account's name and cover
        title_sql = "title = CASE WHEN fetched THEN title ELSE ? END, cover_url = coalesce(cover_url, ?)"
        with con:
            con.execute(f"UPDATE lists SET {title_sql} WHERE key = ?", (card["name"], card["image"], key))
    if mode != "off":
        request.app.state.worker.trigger(JOB[service])
    return _card_answer(request, con, card, at=at)


def _followed(con: sqlite3.Connection, uid: int, key: str, which: str, spotify_id: str) -> None:
    """Their rule unless someone follows them already, their Spotify artist, and the suggestion decided."""
    others = con.execute("SELECT 1 FROM sources WHERE key = ? AND user_id <> ?", (key, uid)).fetchone()
    if not others:
        takes.set_rule(con, key, which if which in artists.TAKES else takes.rule_of(con, key).takes, None)
    aid = artists.artist_of(key) or ""
    sql = "SELECT name FROM artist_suggestions WHERE user_id = ? AND deezer_id = ? AND spotify_id = ?"
    offered = con.execute(sql, (uid, aid, spotify_id)).fetchone()
    with con:
        if spotify.ARTIST_ID.fullmatch(spotify_id) and not artists.settings(con, aid)["sp_id"]:
            how = {"sp_how": "follow", "sp_name": offered["name"]} if offered else {"sp_how": "link"}
            artists.save_settings(con, aid, **dict.fromkeys(artists.SPOTIFY) | {"sp_id": spotify_id} | how)
        con.execute("UPDATE artist_suggestions SET choice = 'follow' WHERE user_id = ? AND deezer_id = ?", (uid, aid))


def _preview(con: sqlite3.Connection, request: Request, service: str, url: str) -> tuple[str, str | None]:
    """Name and cover before the first read."""
    if service == artists.SERVICE:
        try:
            facts = deezer.artist(aid := deezer.artist_id(url) or "")
            return facts["name"], artists.pictures(con, [aid]).get(aid) or facts["picture"]
        except deezer.DeezerError:
            return url, None
    if service == "deezer":
        try:
            meta = deezer.playlist(deezer.playlist_id(url) or "")
            profile = sources.deezer_profile(con, request.state.user.id)
            return deezer.title(meta, profile["id"] if profile else None), meta["image"]
        except deezer.DeezerError:
            return url, None
    if service == "spotify":
        try:  # the app's access, for another user's public playlist
            meta = spotify.Spotify(con, request.app.state.vault).playlist(spotify.playlist_id(url) or "")
            return meta["name"], meta["image"]
        except spotify.SpotifyError:
            pass
    d = oembed(service, url)
    return d.get("title") or url, d.get("thumbnail_url")


OEMBED = {
    "spotify": "https://open.spotify.com/oembed?url=",
    "soundcloud": "https://soundcloud.com/oembed?format=json&url=",
    "youtube": "https://www.youtube.com/oembed?format=json&url=",
}


def oembed(service: str, url: str) -> dict[str, Any]:
    """A page's title, author and picture. Empty if it can't be had."""
    try:
        return json.loads(fetch.get(OEMBED[service] + urllib.parse.quote(url, safe=""), fetch.BROWSER, timeout=8))
    except (OSError, ValueError):
        return {}


@router.post("/sources/add")
def add(
    request: Request, con: DB, url: Annotated[str, Form()], mode: Annotated[str, Form()] = "playlist"
) -> RedirectResponse:
    try:
        service, canonical = sources.parse_url(deezer.full_link(url))
        name, image = _preview(con, request, service, canonical)
        playlist = mode != "songs" and service != artists.SERVICE
        key = sources.add_list(con, request.state.user.id, canonical, "", playlist)
    except (ConfigError, deezer.DeezerError) as e:  # the link stays in its field
        return back("/sync#follow", error=str(e), url=url)
    sources.sync_table(con)
    with con:
        con.execute("UPDATE lists SET title = ?, cover_url = ? WHERE key = ? AND NOT fetched", (name, image, key))
    request.app.state.worker.trigger(JOB[service])
    if service == artists.SERVICE:
        _followed(con, request.state.user.id, key, "", "")
        return back("/artists", ok=f"Following {name}. Their songs are fetched now.")
    return back("/sync", ok=f"Syncing {name}. Its songs are fetched now.")
