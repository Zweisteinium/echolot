"""Playlists page: the lists of the user's accounts as cards (off, songs, or songs and a playlist), lists by link,
and the artists they follow (library/artists) with those they follow on Spotify offered one by one. A list two
users follow is fetched once; unfollowing deletes nothing."""

import collections
import contextlib
import datetime
import json
import logging
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot import db
from echolot.jobs import lists
from echolot.library import artists, recording, takes
from echolot.services import deezer, soundcloud, spotify, youtube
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
JOB = {"spotify": "sync", "soundcloud": "soundcloud", "youtube": "youtube", "deezer": "deezer"}  # reads its lists
JOB[artists.SERVICE] = "artists"
ACCOUNTS = ("spotify", "soundcloud", "youtube", "deezer")  # the services whose account lists show as cards
FAILED = (spotify.SpotifyError, soundcloud.SoundCloudError, youtube.YouTubeError, deezer.DeezerError)


def _state(con: sqlite3.Connection, uid: int) -> dict[str, dict[str, Any]]:
    """A user's followed lists by key: mode, songs, have, fetched, title, asks (songs waiting for their choice)
    and drop (a big drop within DROP_SHOWN: songs before, after, when)."""
    counts = {r["key"]: r for r in cache.get(con, stats.lists, None)}
    asks = dict(con.execute(f"SELECT list_key, count(*) FROM list_held WHERE why IN {takes.ASKED} GROUP BY list_key"))
    since = (datetime.datetime.now() - DROP_SHOWN).isoformat(timespec="seconds")
    drops = {k.removeprefix(lists.DROP): json.loads(v) for k, v in con.execute(DROPS, (lists.DROP + "%",))}
    out = {}
    for s in sources.user_lists(con, uid):
        c, drop = counts.get(s.key), drops.get(s.key)
        out[s.key] = {"mode": "playlist" if s.playlist else "songs", "songs": c["songs"] if c else 0,
                      "have": c["have"] if c else 0, "fetched": bool(c and c["fetched"]),
                      "title": c["title"] if c else s.title}  # fmt: skip
        out[s.key] |= {"asks": asks.get(s.key, 0), "drop": drop if drop and drop[2] >= since else None}
    out[RULES] = dict(con.execute("SELECT list_key, takes FROM list_rules WHERE list_key LIKE ?", (artists.KEY + "%",)))
    return out


RULES = "rules:"  # _state's entry of the followed artists' rules (no list key looks like it)


DROPS = "SELECT key, value FROM meta WHERE key LIKE ?"
DROP_SHOWN = datetime.timedelta(days=14)  # how long a list's card tells of its big drop (lists._gone_twice)


def _card(card: dict[str, Any], state: dict[str, dict[str, Any]]) -> dict[str, Any]:
    s = state.get(card["key"])
    if card["service"] == artists.SERVICE:  # (their rule: own songs or all; None before anyone followed them)
        card = card | {"takes": state.get(RULES, {}).get(card["key"])}
    out = {**card, "mode": s["mode"] if s else "off", "have": s["have"] if s else None,
           "in_library": s["songs"] if s else None, "fetched": bool(s and s["fetched"])}  # fmt: skip
    return out | {"asks": s["asks"] if s else 0, "drop": s["drop"] if s else None}


def _cards_of(app: FastAPI, service: str, uid: int) -> list[dict[str, Any]]:
    """A user's account lists as cards: a fresh cache answers; a stale one answers and is renewed in the
    background; only the first call waits for the service (concurrent callers share it)."""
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
    con = db.connect(app.state.settings.db_path)
    try:
        cards = CARDS[service](app, con, uid)
    finally:
        con.close()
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
    """The playlists in the user's YouTube Music library, Liked Music first (as YouTube Likes)."""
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
    """The connected profile's public playlists, Loved Tracks (as Deezer Likes) first."""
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
def sources_redirect() -> RedirectResponse:
    return RedirectResponse("/playlists", status_code=301)


@router.get("/playlists", response_class=HTMLResponse)
def sources_page(request: Request, con: DB) -> HTMLResponse:
    from echolot.web.accounts import connections

    followed = collections.Counter(x.service for x in sources.user_lists(con, request.state.user.id))
    lists = cache.get(con, stats.lists, request.state.user.id)  # the count, and Add music's Record: your own
    record = bool(recording.recordable(con, [r["key"] for r in lists]))
    count = sum(not r["key"].startswith(artists.KEY) for r in lists)  # (the artists followed have their count)
    extra = {"followed": followed, "count": count, "record": record}
    return page(request, "sources.html", nav="playlists", **extra, **connections(request, con))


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
    """The user's followed lists that are not in their accounts (added by link)."""
    uid, shown = request.state.user.id, set()
    for service in ACCOUNTS:
        with contextlib.suppress(*FAILED):
            shown |= {c["key"] for c in _cards_of(request.app, service, uid)}
    state, cards = _state(con, uid), []
    for s in sources.user_lists(con, uid):
        if s.key in shown or s.name in sources.LIKES or s.service in (*sources.OWN, artists.SERVICE):
            continue
        row = con.execute("SELECT title, cover_url FROM lists WHERE key = ?", (s.key,)).fetchone()
        cards.append(_card({"key": s.key, "service": s.service, "url": s.url,
                            "name": (row["title"] if row else None) or s.title or s.url, "owner": "",
                            "songs": None, "image": row["cover_url"] if row else None}, state))  # fmt: skip
    return page(request, "_cards.html", cards=cards, error=None, service="other")


def _account_card(key: str, uid: int) -> dict[str, Any] | None:
    """A list's card from the user's cached account lists."""
    mine = (cards for (_, owner), (_, cards) in _found.items() if owner == uid)
    return next((c for cards in mine for c in cards if c["key"] == key), None)


def _db_card(con: sqlite3.Connection, key: str, service: str, url: str) -> dict[str, Any]:
    row = con.execute("SELECT title, cover_url FROM lists WHERE key = ?", (key,)).fetchone()
    name, image = (row["title"], row["cover_url"]) if row else (url, None)
    return {"key": key, "service": service, "url": url, "name": name, "owner": "", "songs": None, "image": image}


def _card_answer(request: Request, con: sqlite3.Connection, card: dict, error: str = "", at: str = "") -> Response:
    """The list's card again (at=link: Search's link card, at=artist: its artist), or without script the Playlists
    page; at=page: the artist's page again."""
    if at == "page" and (aid := artists.artist_of(card["key"])):
        target = f"/artists/{aid}" + (f"?{urllib.parse.urlencode({'error': error})}" if error else "")
        return Response(headers={"HX-Redirect": target}) if request.headers.get("hx-request") else back(target)
    if request.headers.get("hx-request"):
        c = _card(card, _state(con, request.state.user.id))
        template = {"link": "_discover_link.html", "artist": "_discover_artist.html"}.get(at, "_card.html")
        return page(request, template, c=c, error=error, fresh=True)
    return back("/playlists", **({"error": error} if error else {"ok": "Saved."}))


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
) -> Response:
    """Sync a list (songs or playlist) or stop (off: nothing is deleted). at=link: Search's link card; at=artist:
    Search's artist. An artist followed takes `takes` (own, all) unless another follower chose already."""
    uid = request.state.user.id
    account_card = _account_card(key, uid)
    card = account_card or _db_card(con, key, service, url)
    if mode not in MODES or service not in JOB:
        return _card_answer(request, con, card, "Unknown choice.", at)
    mine, added = "SELECT 1 FROM sources WHERE user_id = ? AND key = ?", False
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
            sources.set_playlist(con, uid, key, mode == "playlist")
        else:
            sources.add_list(con, uid, url, "", mode == "playlist")
            added = True
    except ConfigError as e:
        return _card_answer(request, con, card, str(e), at)
    lists.sync_table(con)
    if added and service == artists.SERVICE:
        _followed(con, uid, key, which)
    if added and not account_card:  # a list by its link: named by its preview
        name, image = _preview(con, request, service, url)
        card |= {"name": name, "image": image}
    if account_card or added:  # until its first read, the list shows the account's name and cover
        title_sql = "title = CASE WHEN fetched THEN title ELSE ? END, cover_url = coalesce(cover_url, ?)"
        with con:
            con.execute(f"UPDATE lists SET {title_sql} WHERE key = ?", (card["name"], card["image"], key))
    if mode != "off":
        request.app.state.worker.trigger(JOB[service])
    return _card_answer(request, con, card, at=at)


def _followed(con: sqlite3.Connection, uid: int, key: str, which: str) -> None:
    """An artist just followed: their rule, if they are new here (`which`, else the default), and the user's
    suggestion of them decided."""
    if not con.execute("SELECT 1 FROM list_rules WHERE list_key = ?", (key,)).fetchone():
        takes.set_rule(con, key, which if which in artists.TAKES else artists.DEFAULT, None)
    sql = "UPDATE artist_suggestions SET choice = 'follow' WHERE user_id = ? AND deezer_id = ?"
    with con:
        con.execute(sql, (uid, artists.artist_of(key)))


def _preview(con: sqlite3.Connection, request: Request, service: str, url: str) -> tuple[str, str | None]:
    """Name and cover of a list before its first read: Spotify's or Deezer's API, else oEmbed."""
    if service == artists.SERVICE:
        try:
            facts = deezer.artist(deezer.artist_id(url) or "")
            return facts["name"], facts["picture"]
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
        try:  # the app's own access, for another user's public playlist
            meta = spotify.Spotify(con, request.app.state.vault).playlist(spotify.playlist_id(url) or "")
            return meta["name"], meta["image"]
        except spotify.SpotifyError:
            pass
    endpoint = OEMBED[service]
    try:
        req = urllib.request.Request(endpoint + urllib.parse.quote(url, safe=""), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.load(r)
        return d.get("title") or url, d.get("thumbnail_url")
    except (OSError, ValueError):
        return url, None


OEMBED = {
    "spotify": "https://open.spotify.com/oembed?url=",
    "soundcloud": "https://soundcloud.com/oembed?format=json&url=",
    "youtube": "https://www.youtube.com/oembed?format=json&url=",
}


@router.post("/sources/add")
def add(
    request: Request, con: DB, url: Annotated[str, Form()], mode: Annotated[str, Form()] = "playlist"
) -> RedirectResponse:
    try:
        service, canonical = sources.parse_url(deezer.full_link(url))
        name, image = _preview(con, request, service, canonical)
        playlist = mode != "songs" and service != artists.SERVICE  # (an artist: no playlist unless asked)
        key = sources.add_list(con, request.state.user.id, canonical, "", playlist)
    except (ConfigError, deezer.DeezerError) as e:  # the link stays in its field, the field in view
        return back("/playlists#follow", error=str(e), url=url)
    lists.sync_table(con)
    with con:
        con.execute("UPDATE lists SET title = ?, cover_url = ? WHERE key = ? AND NOT fetched", (name, image, key))
    request.app.state.worker.trigger(JOB[service])
    if service == artists.SERVICE:
        _followed(con, request.state.user.id, key, artists.DEFAULT)
        return back("/playlists#artists", ok=f"Following {name}. Their songs are fetched now.")
    return back("/playlists", ok=f"Syncing {name}. Its songs are fetched now.")


@router.get("/sources/artists", response_class=HTMLResponse)
def artist_cards(request: Request, con: DB) -> HTMLResponse:
    """The artists the user follows as cards, and those they follow on Spotify, offered one by one."""
    uid, state = request.state.user.id, _state(con, request.state.user.id)
    cards = []
    for s in sources.user_lists(con, uid):
        if s.service == artists.SERVICE:
            cards.append(_card(_db_card(con, s.key, s.service, s.url), state))
    offered = [_card(_offer(r), state) for r in artists.suggestions(con, uid)]
    spotify_note = db.get_meta(con, f"{lists.FOLLOWS}{uid}") == lists.NO_PERMISSION
    extra = {"offered": offered, "unmatched": artists.unmatched(con, uid), "spotify_note": spotify_note}
    turned_down = "SELECT count(*) FROM artist_suggestions WHERE user_id = ? AND choice = 'skip'"
    extra["turned_down"] = con.execute(turned_down, (uid,)).fetchone()[0]
    return page(request, "_artists.html", cards=cards, **extra)


def _offer(row: sqlite3.Row) -> dict[str, Any]:
    """An artist the user follows on Spotify as a card: Follow, or No thanks (offer: their Spotify id)."""
    aid = row["deezer_id"]
    card = {"key": artists.key_of(aid), "service": artists.SERVICE, "url": deezer.artist_url(aid), "owner": ""}
    return card | {"name": row["name"], "image": row["picture"], "songs": None, "offer": row["spotify_id"]}


@router.post("/sources/artists/offer")
def offer(
    request: Request, con: DB, choice: Annotated[str, Form()], spotify_id: Annotated[str, Form()] = ""
) -> Response:
    """An artist the user follows on Spotify: not wanted here (skip), or every one turned down offered again."""
    uid = request.state.user.id
    with con:
        if choice == "skip" and spotify_id:
            artists.decide(con, uid, spotify_id, "skip")
        elif choice == "again":
            con.execute("UPDATE artist_suggestions SET choice = NULL WHERE user_id = ? AND choice = 'skip'", (uid,))
        else:
            raise HTTPException(400, "Unknown choice.")
    if request.headers.get("hx-request"):
        return artist_cards(request, con)
    return back("/playlists#artists", ok="Saved.")
