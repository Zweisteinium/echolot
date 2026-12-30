"""Search page: the library, Deezer, Apple Music and SoundCloud at once (library/discover).

Answers are cached CACHE_SECONDS, as Apple Music allows about 20 searches a minute. A failed source rests REST s
(Apple answers 403 when asked too often, and players search on every keystroke)."""

import bisect
import difflib
import json
import re
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as done
from datetime import datetime, timedelta
from typing import Annotated, Any, NamedTuple

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from echolot import db
from echolot.jobs import acquire
from echolot.library import artists as followed
from echolot.library import catalog, discover, existing, filing, review, rules, tagging
from echolot.library import named as named_artists
from echolot.library.discover import Hit
from echolot.services import catalogs, deezer, spotify, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.settings import options, sources
from echolot.settings.sources import ConfigError
from echolot.web import cache, kept, stats, wishes
from echolot.web import sources as sources_page
from echolot.web.common import DB, page
from echolot.web.format import pct, sentence, size, until
from echolot.web.pictures import in_file, of_album, thumb

router = APIRouter(include_in_schema=False)
WAIT = 8.0  # s for all sources, a slower one is left out
FIRST = 2.0  # s Search's second answer waits for the quick sources at most
SHOWN = 40
CACHE_SECONDS = 600
MIN_LENGTH = 2
REST = 60.0  # s a failed source is left out
_resting: dict[str, tuple[float, str]] = {}  # source -> (until, why)
_cache: dict[tuple[str, bool], tuple[float, list[Hit], dict[str, str]]] = {}
_asked: dict[tuple[str, bool], tuple[float, dict[str, Future], dict[str, str]]] = {}  # (when, sources asked, resting)
_artist_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_artists_asked: dict[str, tuple[float, Future]] = {}
ARTISTS = 3
_lock = threading.Lock()
_pool = ThreadPoolExecutor(6, thread_name_prefix="discover")
SC_FOUND = 10  # yt-dlp: each 5 more take some 1 s


def _soundcloud(request: Request, con: DB, user_id: int | None) -> Callable[[str], list[Hit]]:
    """Without a login yt-dlp's search: fewer hits, some 2 s."""
    vault = request.app.state.vault
    token = (user_id and sc_api.token_of(con, vault, user_id)) or sc_api.any_token(con, vault)
    if token:
        return lambda q: sc_api.search(token, q)
    ydl = ytdlp.YtDlp(request.app.state.settings.data_dir / "ytdlp")

    def search(q: str) -> list[Hit]:
        hits = []
        for n, r in enumerate(ydl.search(q, "soundcloud", threading.Event(), SC_FOUND, quick=True)):
            artist, title = ytdlp.artist_title(r["uploader"], r["artist"], r["title"])
            hit = Hit("soundcloud", n, artist, tagging.clean_title(title, artist), float(r["duration"] or 0))
            hit.url, hit.cover, hit.year, hit.known = r["page"], r["cover"], r["year"], sc_api.known(r["plays"])
            hits.append(hit)
        return hits

    return search


class Found(NamedTuple):
    hits: list[Hit]
    failed: dict[str, str]  # source -> why it gave none
    coming: list[str]  # still answering
    seconds: float  # since the query was asked
    slow: set[str]  # a quick answer does not wait for these


def search(
    request: Request, con: DB, query: str, user_id: int | None = None, wait: float = WAIT, quick: bool = False
) -> Found:
    """Each source is asked once per query: one not done within `wait` goes on, up to WAIT, and the next call takes
    what it found. quick: not waiting for the slow ones."""
    if user_id is None and (user := getattr(request.state, "user", None)):
        user_id = user.id
    key = (" ".join(query.casefold().split()), bool(sc_api.any_token(con, request.app.state.vault)))
    now, slow = time.monotonic(), set() if key[1] else {"soundcloud"}
    with _lock:
        if (cached := _cache.get(key)) and now - cached[0] < CACHE_SECONDS:
            return Found(cached[1], cached[2], [], 0.0, slow)
        asked = _asked.get(key)
    if asked is None or now - asked[0] > WAIT:
        country = options.get(con, options.Spotify).market
        asks: dict[str, Callable[[str], list[Hit]]] = {
            "deezer": catalogs.deezer,
            "apple": lambda q: catalogs.apple(q, country),
            "soundcloud": _soundcloud(request, con, user_id),
        }
        resting = {name: why for name, (until, why) in _resting.items() if now < until}
        asked = (now, {name: _pool.submit(ask, query) for name, ask in asks.items() if name not in resting}, resting)
        with _lock:
            for old in [k for k, (since, _, _) in _asked.items() if now - since > WAIT]:
                del _asked[old]
            _asked[key] = asked
    since, futures, resting = asked
    waited = [f for name, f in futures.items() if not (quick and name in slow)]
    done(waited, timeout=max(0.0, min(wait, since + WAIT - time.monotonic())))
    hits: list[Hit] = []
    failed, coming, late = dict(resting), [], time.monotonic() - since >= WAIT
    for name, f in futures.items():
        if not f.done() and late:
            failed[name] = "no answer in time"
        elif not f.done():
            coming.append(name)
        elif e := f.exception():
            failed[name] = str(e)[:120]
            _resting[name] = (since + REST, failed[name])
        else:
            hits += f.result()
    if not coming:
        with _lock:
            _asked.pop(key, None)
            if not failed:  # a failed source is asked again next time
                if len(_cache) > 256:
                    _cache.pop(next(iter(_cache)))
                _cache[key] = (time.monotonic(), hits, failed)
    return Found(hits, failed, coming, time.monotonic() - since, slow)


@router.get("/discover")
def discover_redirect(request: Request) -> RedirectResponse:
    query = request.url.query
    return RedirectResponse("/search" + (f"?{query}" if query else ""), status_code=301)


@router.get("/search", response_class=HTMLResponse)
def discover_page(request: Request, con: DB, q: Annotated[str, Query()] = "", only: str = "all") -> HTMLResponse:
    states, only = _states(request, con), only if only in ONLY else "all"
    answer = _answer(request, con, q, states, only=only)
    return page(request, "discover.html", nav="search", q=q, filters=ONLY, **{**_wished(states), **answer})


RANKED = 500  # songs ranked by how well they match, the shortest names first: "love" may be in thousands
QUICK = {"artists": 3, "playlists": 3, "songs": 9, "albums": 2}  # rows of each in the search field
SONGS = 5  # of them at least, as artists and playlists take from their rows: "All songs" stays in view
JOINED = 5  # bytes from which a search counts as written together ("nightdrive", two Chinese characters)


@router.get("/search/quick", response_class=HTMLResponse)
def quick_search(request: Request, con: DB, q: str = "") -> HTMLResponse:
    """The search field's list: the user's library, then Search."""
    q, uid = " ".join(q.split()), stats.scope(request.state.user)
    if len(q) < MIN_LENGTH:  # asked on focus: makes the index ready
        cache.get(con, stats.quick_index, uid)
        return page(request, "_quick.html", q=q, found={})
    return page(request, "_quick.html", q=q, found=quick(con, q, uid))


def quick(con: sqlite3.Connection, query: str, uid: int | None) -> dict[str, Any]:
    """groups: (what, its rows), the kind with the best match first. songs: how many match, whole: Search shows all."""
    found = in_library(con, query, uid)
    if not found:
        return {}
    found |= {what: found[what][:most] for what, most in QUICK.items()}
    most = max(QUICK["songs"] - len(found["artists"]) - len(found["playlists"]), SONGS)
    songs = [s | {"cover": in_file(s, "row")} for s in found["songs"][:most]]
    found["songs"] = songs + found["missing"][: most - len(songs)]
    found["albums"] = [a | {"cover": of_album(a, "row")} for a in found["albums"]]
    groups = [(what, found[what]) for what in QUICK if found[what]]
    groups.sort(key=lambda g: -round(_fit(query, g[1][0]), 1))
    count = found["count"]
    return {"groups": groups, "songs": count, "shown": len(found["songs"]), "whole": count <= FOUND["songs"]}


def _fit(query: str, x: dict[str, Any]) -> float:
    """How well the search names a song or album (with an artist), or an artist or playlist."""
    if "artist" not in x:
        return discover.match(query, x["name"] if "name" in x else x["title"])
    return discover.song_match(query, x["by"] if "by" in x else [x["artist"]], x["title"])


def in_library(con: sqlite3.Connection, query: str, uid: int | None) -> dict[str, Any]:
    """Library artists, songs, albums and playlists whose names have a word starting with each query word, best first.
    Without any, those with the query written together or apart, else with the words most like it (a typo).
    missing: the user's songs without a file."""
    index, words, joined = cache.get(con, stats.quick_index, uid), rules.words(query).split(), rules.artist_key(query)
    if not words:
        return {}
    kinds = {k: index[k] for k in ("artists", "songs", "missing", "playlists")}
    kinds["albums"] = cache.get(con, stats.albums_to_find, uid)

    found = {kind: _holding(rows, [[f" {w}"] for w in words]) for kind, rows in kinds.items()}
    keys = {a["key"] for a in found["artists"]}  # an artist's name also written together: "memphisl"
    found["artists"] += [a for a in index["artists"] if a["key"].startswith(joined) and a["key"] not in keys]
    if not any(found.values()) and len(joined.encode()) >= JOINED:
        found = {kind: [x for x in rows if joined in x["words"].replace(" ", "")] for kind, rows in kinds.items()}
    if not any(found.values()):
        alike = [_alike(w, index["vocabulary"]) for w in words]
        found = {kind: _holding(rows, alike) for kind, rows in kinds.items()}
    return _ranked(query, found)


def _holding(rows: list[dict[str, Any]], asked: list[list[str]]) -> list[dict[str, Any]]:
    """Those whose words hold one of each."""
    for near in asked:  # (word by word: the first leaves few)
        if len(near) == 1:
            rows = [x for x in rows if near[0] in x["words"]]
        else:
            rows = [x for x in rows if any(w in x["words"] for w in near)]
    return rows


def _alike(typed: str, vocabulary: list[str]) -> list[str]:
    """What finds the words it starts, else those most like it."""
    at = bisect.bisect_left(vocabulary, typed)
    if len(typed) < 4 or any(w.startswith(typed) for w in vocabulary[at : at + 1]):
        return [f" {typed}"]
    return [f" {w} " for w in difflib.get_close_matches(typed, vocabulary, cutoff=discover.TYPO)]


def _ranked(query: str, found: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    def order(s: dict[str, Any]) -> tuple:  # the user's own first where names match alike
        others = s["key"].startswith(stats.FILE)
        return -_fit(query, s) - s["known"], others, s["title"], s["names"]

    songs = sorted(found["songs"], key=lambda s: len(s["words"]))
    songs = sorted(songs[:RANKED], key=order) + songs[RANKED:]
    artists = [a | {"fans": a["here"]} for a in found["artists"]]
    keys = {a["key"] for a in artists}  # not "X, Y" (an upload's names) where X is found too
    artists = [a for a in artists if _lead(a["name"]) == a["key"] or _lead(a["name"]) not in keys]
    library, following = {a["key"] for a in artists if a["songs"]}, {a["id"] for a in artists if a["following"]}
    artists = discover.rank_artists(artists, query, library, following)  # their songs here count as fans do
    playlists = sorted(found["playlists"], key=lambda p: -_fit(query, p))
    albums = sorted(found["albums"], key=lambda a: (-_fit(query, a), -a["have"]))
    missing = sorted(found["missing"], key=order)
    out = {"artists": artists, "albums": albums, "songs": songs, "playlists": playlists, "missing": missing}
    return out | {"count": len(songs) + len(missing)}


def _lead(name: str) -> str:
    return rules.artist_key(rules.first_artist(name))


@router.get("/discover/results", response_class=HTMLResponse)
def discover_results(
    request: Request, con: DB, q: Annotated[str, Query()] = "", more: int = 0, only: str = "all"
) -> HTMLResponse:
    """The library's results at once. With `more` (the page asks while sources still answer) the catalogues'."""
    only = only if only in ONLY else "all"
    answer = _answer(request, con, q, _states(request, con), min(max(more, 0), len(STEPS) - 1), only)
    response = page(request, "_discover_results.html", q=q, **answer)
    query = urllib.parse.urlencode({"q": q.strip()} | ({"only": only} if only != "all" else {}))
    response.headers["HX-Replace-Url"] = f"/search?{query}" if q.strip() else "/search"
    if any(r["state"] and r["state"]["pace"] for r in answer["songs"]):
        response.headers["HX-Trigger"] = "wished"
    return response


NAMES = {"deezer": "Deezer", "apple": "Apple Music", "soundcloud": "SoundCloud"}
ONLY = {"all": "All", "songs": "Songs", "artists": "Artists", "albums": "Albums", "playlists": "Playlists"}
STEPS = (0.0, FIRST, WAIT)  # s each answer waits (STEPS): library, quick sources, all
STRONG = 0.75  # discover.match of a clear match ("Toby Fox" for "tobu" is not)
FOUND = {"artists": 24, "albums": 24, "songs": 200, "playlists": 48}
ALL = {"artists": 5, "albums": 5, "songs": 10, "playlists": 6}  # shown of each with All (songs: the library's)


def _answer(
    request: Request, con: DB, q: str, states: dict[str, dict[str, Any]], step: int = 0, only: str = "all"
) -> dict:
    """Artists, songs and playlists, best first, or `only` one. coming: sources still answering."""
    q = q.strip()
    out: dict = {"artists": [], "albums": [], "songs": [], "playlists": [], "failed": {}, "coming": [], "seconds": 0}
    out |= {"names": NAMES, "only": only, "step": step, "limits": ALL, "groups": stats.GROUPS}
    if len(q) < MIN_LENGTH:
        return out
    if LINK.match(q):  # a list or artist to follow, or a song searched by its names
        out["link"] = link = _link(request, con, q)
        if "song" not in link:
            return out
        q = " ".join(link["song"])
    uid = stats.scope(request.state.user)
    mine = in_library(con, q, uid) or {"artists": [], "albums": [], "songs": [], "playlists": [], "missing": []}
    if only in ("all", "artists") and "link" not in out:
        out["artists"], artists_coming = _artists(con, q, mine["artists"], step)
        out["coming"] += ["Deezer"] if artists_coming else []
    if only in ("all", "albums") and "link" not in out:
        out["albums"], albums_coming = _albums(q, mine["albums"], step)
        out["coming"] += ["Deezer"] if albums_coming else []
    if only in ("all", "playlists"):
        tiles = {p["key"]: p for p in cache.get(con, stats.library_lists, uid)}
        found = mine["playlists"][: FOUND["playlists"]]
        out["playlists"] = [tiles.get(p["key"]) or p | {"cover": thumb(p["cover_url"], "tile")} for p in found]
    if only in ("all", "songs"):
        songs = _songs(request, con, q, mine["songs"][: FOUND["songs"]], mine["missing"], states, step)
        out |= songs | {"coming": list(dict.fromkeys(songs["coming"] + out["coming"]))}
    return out


def _catalog(con: sqlite3.Connection) -> catalog.Catalog:
    return catalog.Catalog.from_db(con, theirs=True)


def _songs(
    request: Request, con: DB, q: str, own: list[dict[str, Any]], missing: list[dict[str, Any]], states: dict, step: int
) -> dict[str, Any]:
    """The library's songs first, then the user's without a file, then the catalogues', clear matches before loose
    ones. A catalogue song the library has is the library's row."""
    got = search(request, con, q, wait=STEPS[step], quick=step < len(STEPS) - 1)
    user, library = request.state.user, library_artists(con)
    keys = followed_artists(con, user.id)[1]
    results = discover.rank(discover.merge(got.hits), q, library, keys)
    if step == len(STEPS) - 1:  # shown songs keep their order, slow sources' join among them
        first = discover.merge(h for h in got.hits if h.source not in got.slow)
        results = discover.steady(results, discover.rank(first, q, library, keys)[:SHOWN])
    mine = {s["file"]: _own_row(s, q) for s in own}
    theirs, filed = [], []
    cat, now = cache.get(con, _catalog), db.now()
    for r in results[:SHOWN]:
        wished = states.get(wishes.sid_of(r))  # its state until its file plays
        names = [h.artist for h in r.sources]
        if (wished is None or wished["song"]) and (entries := cat.song(r.artist, r.title, r.seconds, names)):
            e = entries[0]
            if e.path not in mine:
                filed.append(e.path)
                have = {"path": e.path, "quality": e.quality, "kbps": e.kbps}
                mine[e.path] = _row(r, q) | {"have": have, "seconds": r.seconds or e.duration}
            row = mine[e.path]
            row |= {k: row[k] or v for k, v in _row(r, q).items() if k in ("sources", "album", "year")}
            continue
        sid = wishes.keep(con, r, now)[0]
        s = states.get(sid) or _new(sid)
        row = _row(r, q) | {"id": sid, "state": s, "play": play(r.sources)}
        if credits := s.get("credits"):  # artists as its songs row has them (wishes.store)
            row |= {"artist": credits[0], "credits": credits}
        if s["phase"] == "here":  # its file plays, or nothing until it does
            row |= {"song": s["song"], "play": s["play"]}
        theirs.append(row)
    files = stats.playing_files(con, filed, stats.scope(user))
    for path in filed:
        mine[path]["song"] = files.get(path)
    wishes.forget_old(con)
    con.commit()
    offered = {(rules.artist_key(r["artist"]), rules.title_key(r["title"])) for r in theirs}
    lost = [s for s in missing if (rules.artist_key(s["artist"]), rules.title_key(s["title"])) not in offered]
    rows = [*mine.values(), *(_lost_row(s, q) for s in lost), *theirs]
    rows = [r for r in rows if r["strong"]] + [r for r in rows if not r["strong"]]
    coming = [NAMES[n] for n in got.coming]
    return {"songs": rows, "failed": got.failed, "coming": coming, "seconds": got.seconds}


def _row(r: discover.Result, q: str) -> dict[str, Any]:
    strong = max(discover.match(q, h.artist, h.title) for h in r.hits) >= STRONG
    row = {"title": r.title, "artist": r.artist, "album": r.album if r.album != r.title else "", "year": r.year}
    row |= {"cover": thumb(r.cover, "row"), "large": thumb(r.cover, "large")}  # large: the player's
    row |= {"seconds": r.seconds, "sources": r.sources, "strong": strong}
    return row | {"play": None, "song": None, "have": None, "id": None, "state": None, "credits": None}


def _own_row(s: dict[str, Any], q: str) -> dict[str, Any]:
    row = {"title": s["title"], "artist": s["names"], "album": "", "year": "", "seconds": s["length"]}
    row |= {"cover": in_file(s, "row"), "sources": [], "strong": _fit(q, s) >= STRONG}
    have = {"path": s["file"], "quality": s["quality"], "kbps": s["kbps"]}
    return row | {"play": None, "song": s["key"], "have": have, "id": None, "state": None, "credits": None}


def _lost_row(s: dict[str, Any], q: str) -> dict[str, Any]:
    state = {
        "id": s["key"],
        "phase": "missing",
        "badge": "Missing",
        "text": "On your playlists, without a file",
        "pace": "",
    }
    return _own_row(s, q) | {"cover": "", "song": None, "have": None, "state": state}


def _artists(con: DB, q: str, own: list[dict[str, Any]], step: int) -> tuple[list[dict[str, Any]], bool]:
    """Library and followed artists merged with Deezer's of the same name. Also whether Deezer still answers."""
    since, named = _named(q)
    try:
        found = named.result(timeout=max(0.0, min(STEPS[step], since + WAIT - time.monotonic())))
    except (TimeoutError, deezer.DeezerError):
        found = []
    tiles, faces = {a["key"]: dict(a) for a in own}, named_artists.faces(con)
    pictures = followed.pictures(con, [a["id"] for a in found])
    for a in found:
        key = rules.artist_key(a["name"])
        if key in faces and not tiles.get(key, {}).get("id") and a["id"] != faces[key]["id"]:
            continue  # a namesake of the artist the songs prove
        tile = tiles.setdefault(key, {"key": key, "name": a["name"], "songs": 0, "id": "", "picture": ""})
        tile |= {"id": tile["id"] or a["id"], "picture": tile["picture"] or pictures.get(a["id"]) or a["picture"]}
        tile |= {"fans": a["fans"] or 0, "following": tile.get("following", False)}
    library = {k for k, a in tiles.items() if a["songs"]}
    following = {a["id"] for a in tiles.values() if a["following"]}
    ranked = rank_artists(list(tiles.values()), q, library, following, FOUND["artists"])
    return ranked, not named.done() and time.monotonic() - since < WAIT


def _albums(q: str, own: list[dict[str, Any]], step: int) -> tuple[list[dict[str, Any]], bool]:
    """Library albums, then Deezer's it lacks, no singles. Also whether Deezer still answers."""
    since, named = _named(q, ALBUMS)
    try:
        found = named.result(timeout=max(0.0, min(STEPS[step], since + WAIT - time.monotonic())))
    except (TimeoutError, deezer.DeezerError):
        found = []
    name = lambda a: (rules.artist_key(a["artist"]), rules.words(a["title"]))  # noqa: E731
    tiles = [a | {"cover": of_album(a, "tile"), "href": f"/albums/{a['id']}"} for a in own]
    seen = {name(a) for a in tiles}
    for a in found:
        if a["kind"] == "single" or name(a) in seen or discover.match(q, a["artist"], a["title"]) < STRONG:
            continue
        seen.add(name(a))
        href = f"/artists/{a['artist_id']}/releases/{a['id']}"
        tiles.append(a | {"href": href, "have": 0, "total": a["tracks"], "released": ""})
    return tiles[: FOUND["albums"]], not named.done() and time.monotonic() - since < WAIT


ALBUMS = "albums: "  # cache key prefix, apart from the artists'


def _named(query: str, what: str = "") -> tuple[float, Future]:
    """(when asked, Future) per query, asked once while the answers come."""
    key, now = what + " ".join(query.casefold().split()), time.monotonic()
    with _lock:
        if (cached := _artist_cache.get(key)) and now - cached[0] < CACHE_SECONDS:
            ready: Future = Future()
            ready.set_result(cached[1])
            return now, ready
        for old in [k for k, (since, _) in _artists_asked.items() if now - since > WAIT]:
            del _artists_asked[old]
        if key not in _artists_asked:
            _artists_asked[key] = (now, _pool.submit(_deezer_artists, query, what))
        return _artists_asked[key]


LINK = re.compile(
    r"(?:https?://|spotify:|(?:www\.|m\.)?(?:open\.spotify|soundcloud|youtube|deezer)\.com/|youtu\.be/|link\.deezer\.com/"
    r"|music\.apple\.com/)",
    re.I,
)
SPOTIFY_TRACK = re.compile(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?track/|spotify:track:)(\w+)")


def _deezer_artists(query: str, what: str = "") -> list[dict[str, Any]]:
    """Deezer's search allows typos and half-typed names."""
    key = what + " ".join(query.casefold().split())
    with _lock:
        if (cached := _artist_cache.get(key)) and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
    found = deezer.search_albums(query) if what else deezer.search_artists(query, limit=10)
    with _lock:
        if len(_artist_cache) > 256:
            _artist_cache.pop(next(iter(_artist_cache)))
        _artist_cache[key] = (time.monotonic(), found)
    return found


def rank_artists(
    found: list[dict[str, Any]], query: str, library: set[str], ids: set[str], most: int = ARTISTS
) -> list[dict[str, Any]]:
    """Without the duets of one named exactly (Deezer lists many pairs apart)."""
    ranked, exact = discover.rank_artists(found, query, library, ids), rules.artist_key(query)
    if any(rules.artist_key(a["name"]) == exact for a in ranked):
        ranked = [a for a in ranked if not _duet_of(a["name"], exact)]
    return ranked[:most]


def find_artists(con: sqlite3.Connection, user_id: int, query: str) -> list[dict[str, Any]]:
    return rank_artists(_deezer_artists(query), query, library_artists(con), followed_artists(con, user_id)[0])


def library_artists(con: sqlite3.Connection) -> set[str]:
    sql = f"SELECT DISTINCT substr(path, 1, instr(path, '/') - 1) FROM files WHERE path LIKE '%/%' AND {existing.OWN}"
    folders = con.execute(sql)
    return {k for (folder,) in folders for k in rules.artist_keys(folder)}


def followed_artists(con: sqlite3.Connection, user_id: int) -> tuple[set[str], set[str]]:
    sql = "SELECT s.key, a.name FROM sources s LEFT JOIN artist_settings a ON s.key = ? || a.artist "
    rows = con.execute(sql + "WHERE s.user_id = ? AND s.service = ?", (followed.KEY, user_id, followed.SERVICE))
    ids, keys = set(), set()
    for key, name in rows:
        ids.add(followed.artist_of(key) or "")
        keys |= rules.artist_keys(name or "")
    return ids - {""}, keys


def _duet_of(name: str, key: str) -> bool:
    """ "Martin Garrix & Justin Mylo" for `key`: Deezer has an artist for many such pairs, with few fans."""
    return rules.artist_key(name) != key and rules.artist_key(rules.first_artist(name)) == key


def _artist_card(a: dict[str, Any], pictures: Mapping[str, str]) -> dict[str, Any]:
    card = {"key": followed.key_of(a["id"]), "service": followed.SERVICE, "url": a["url"], "name": a["name"]}
    image = pictures.get(a["id"]) or a["picture"]
    card |= {"image": image, "owner": "", "songs": None, "fans": a["fans"], "releases": a["releases"]}
    return card | {"spotify": a.get("spotify")}  # a Spotify link's artist: releases are checked against it


APPLE_ARTIST = re.compile(r"(?:music|itunes)\.apple\.com/(?:[a-z]{2}/)?artist/(?:[^/?#]+/)?(?:id)?(\d+)")
SPOTIFY_ARTIST = re.compile(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?artist/|spotify:artist:)(\w+)")


def _link(request: Request, con: sqlite3.Connection, url: str) -> dict[str, Any]:
    """{follow: list card}, {artist: card}, {song: (artist, title)} or {error}."""
    state = sources_page._state(con, request.state.user.id)
    try:
        url = deezer.full_link(url)
        if artist := artist_of_link(request, con, url):
            pictures = followed.pictures(con, [artist["id"]])
            return {"artist": sources_page._card(_artist_card(artist, pictures), state)}
        service, canonical = sources.parse_url(url)
        name, image = sources_page._preview(con, request, service, canonical)
        card = {"key": sources.list_key(service, canonical), "service": service, "url": canonical, "name": name}
        return {"follow": sources_page._card(card | {"image": image}, state)}
    except (ConfigError, deezer.DeezerError, spotify.SpotifyError, catalogs.CatalogError) as e:
        why = str(e)
    if song := _track(request, con, url):
        return {"song": song}
    return {"error": why}


def artist_of_link(request: Request, con: sqlite3.Connection, url: str) -> dict[str, Any] | None:
    """The Deezer artist of an artist link (full: deezer.full_link). A Spotify or Apple Music one is matched by name
    and shared releases. None for another link; ConfigError if Deezer lacks them."""
    if m := SPOTIFY_ARTIST.search(url):
        sp, spotify_id = spotify.Spotify(con, request.app.state.vault), m.group(1)
        name, theirs = sp.artist(spotify_id)["name"], sp.artist_releases(spotify_id, upcs=False)
    elif m := APPLE_ARTIST.search(url):
        (name, theirs), spotify_id = catalogs.apple_releases(m.group(1)), None
    elif aid := deezer.artist_id(url):
        return deezer.artist(aid)
    else:
        return None
    candidates = followed.namesakes(name, deezer.search_artists(name)) if name else []
    found = followed.best(candidates, [followed.shared(deezer.albums(c["id"]), theirs) for c in candidates])
    if not found:
        raise ConfigError(f"Echolot finds no releases of {name or 'that artist'}, so it can't follow them.")
    return found | ({"spotify": spotify_id} if spotify_id else {})


def _track(request: Request, con: sqlite3.Connection, url: str) -> tuple[str, str] | None:
    """Artist and title: Spotify's or Deezer's API, else oEmbed."""
    if tid := deezer.track_id(url):
        try:
            return deezer.named(tid)
        except deezer.DeezerError:
            return None
    if m := SPOTIFY_TRACK.search(url):
        try:
            t = spotify.Spotify(con, request.app.state.vault).track(m.group(1))
            return ", ".join(a["name"] for a in t.get("artists") or []), t.get("name") or ""
        except spotify.SpotifyError:
            return None
    host = sources.split_link(url).hostname or ""
    service = "soundcloud" if host.endswith("soundcloud.com") else "youtube" if "youtu" in host else ""
    if not service:
        return None
    from echolot.web.sources import oembed

    d = oembed(service, url)
    title, author = d.get("title") or "", d.get("author_name") or ""
    title = title.removesuffix(f" by {author}") if service == "soundcloud" else title
    author = author.removesuffix(" - Topic")  # YouTube's auto-generated artist channels
    artist, title = ytdlp.artist_title(author, "", title)
    return (artist, tagging.clean_title(title, artist)) if title else None


def play(hits: Sequence[Hit | dict[str, Any]]) -> dict[str, str] | None:
    """A 30 s preview, else SoundCloud's widget, else None."""

    def get(h: Hit | dict[str, Any], name: str) -> str:
        return str(h.get(name) or "") if isinstance(h, dict) else str(getattr(h, name) or "")

    if pre := next((h for h in hits if get(h, "preview")), None):
        return {"kind": "preview", "src": get(pre, "preview"), "source": get(pre, "source"), "page": get(pre, "url")}
    if sc := next((h for h in hits if get(h, "source") == "soundcloud" and get(h, "url")), None):
        return {"kind": "soundcloud", "src": get(sc, "url"), "source": "soundcloud", "page": get(sc, "url")}
    return None


Track = Annotated[str, Query(pattern=r"^\d+$")]  # a Deezer track id


def _listen(con: sqlite3.Connection, track: str) -> dict[str, str]:
    """{src, source} of a preview (Deezer's, else Apple Music's), or {say, find}. Deezer gives none for a song not
    offered in the server's country."""
    try:
        song = catalogs.track(track)
    except (OSError, ValueError, catalogs.CatalogError):
        return {"src": "", "say": "Deezer did not answer. Try it again later.", "find": ""}
    if song.get("preview"):
        return {"src": song["preview"], "source": "Deezer"}
    artist, title = (song.get("artist") or {}).get("name") or "", song.get("title") or ""
    wanted, country = (
        Hit("deezer", 0, artist, title, song.get("duration") or 0),
        options.get(con, options.Spotify).market,
    )
    query = f"{artist} {title}"
    try:
        found = kept.get("apple song", f"{country} {query}", lambda: catalogs.apple(query, country))
    except (OSError, ValueError, catalogs.CatalogError):
        found = []
    if apple := next((h for h in found if h.preview and discover.same(wanted, h)), None):
        return {"src": apple.preview, "source": "Apple Music"}
    readable = song.get("readable", True) is not False
    say = "Deezer has no preview of this song." if readable else "Deezer does not offer this song in your country."
    return {
        "src": "",
        "say": say,
        "find": "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query}),
    }


@router.get("/discover/preview")
def fresh_preview(con: DB, track: Track) -> RedirectResponse:
    """A fresh preview address: a kept one expires."""
    if not (url := _listen(con, track)["src"]):
        raise HTTPException(404, "This song has no preview.")
    return RedirectResponse(url, 307)


@router.get("/discover/listen")
def listen(con: DB, track: Track) -> dict[str, str]:
    return _listen(con, track)


@router.post("/discover/{sid}/get", response_class=HTMLResponse)
def get_song(request: Request, con: DB, sid: str) -> HTMLResponse:
    """The wish is searched at once. Answers where it is now."""
    if (song := wishes.song(con, sid)) is None:
        raise HTTPException(404, "Echolot no longer knows this song. Search for it again.")
    wishes.like(con, request.state.user, sid, song, True, "on the Discover page")
    wishes.wish(request, con, request.state.user)
    response = page(request, "_discover_get.html", s=_states(request, con).get(sid) or _new(sid))
    response.headers["HX-Trigger"] = "wished"  # the Downloads list reloads and polls
    return response


Shown = list[str] | None  # ids of results on their way shown on the page


@router.post("/discover/{sid}/forget", response_class=HTMLResponse)
def forget_song(request: Request, con: DB, sid: str, shown: Annotated[Shown, Form()] = None) -> HTMLResponse:
    """A file already fetched stays."""
    if (song := wishes.song(con, sid)) is not None:
        wishes.like(con, request.state.user, sid, song, False, "on the Discover page")
        wishes.wish(request, con, request.state.user)
    return page(request, "_discover_wished.html", **_wished(_states(request, con), shown or ()))


@router.get("/discover/wished", response_class=HTMLResponse)
def wished_list(request: Request, con: DB, shown: Annotated[Shown, Query()] = None) -> HTMLResponse:
    """The page's one poll, with the states of the shown results out of band."""
    return page(request, "_discover_wished.html", **_wished(_states(request, con), shown or ()))


STAGES = {  # acquire.track's stage -> (badge, Downloads words)
    "searching": ("Searching", "Searching Soulseek"),
    "downloading": ("Downloading", "Downloading"),
    "checking": ("Checking", "Checking the audio"),
    "filing": ("Adding", "Adding it to your library"),
    "youtube": ("Searching", "Searching YouTube"),
    "soundcloud": ("Searching", "Searching SoundCloud"),
}
FILED = ("new", "upgrade", "duplicate", "linked")  # events after which a song has a library file
FALLBACK_AGAIN = 7 * 86400  # s until acquire.fallback retries a song
SID = re.compile(r"ex-[0-9a-f]{20}")
RECENT = 7  # days an arrived song stays in Downloads
ASKED = 100  # results' states a poll answers at most
REVIEW = {"phase": "review", "badge": "Review", "text": "A download of another length waits in Review."}


def _new(sid: str) -> dict[str, Any]:
    return {"id": sid, "phase": "new", "pace": ""}


def _wished(states: dict[str, dict[str, Any]], shown: Sequence[str] = ()) -> dict[str, Any]:
    """Newest first, the pace of the next poll, and the state of each shown result."""
    paces = {s["pace"] for s in states.values()}
    pace = "fast" if "fast" in paces else "slow" if "slow" in paces else ""
    asked = [sid for sid in dict.fromkeys(shown) if SID.fullmatch(sid)][:ASKED]
    shown_states = [states.get(sid) or _new(sid) for sid in asked]
    since = (datetime.now() - timedelta(days=RECENT)).isoformat()
    mine = [s for s in states.values() if s["phase"] != "here" or s["liked"] >= since]
    return {"wished": mine, "pace": pace, "shown": shown_states, "names": NAMES}


def _states(request: Request, con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """The user's wishes, newest first, with badge, text and pace.

    All but the stage comes from the database. A song filed but not matched yet has no ▶ (never the preview as if it
    were the song) and is asked again until it plays."""
    runs, requested = request.app.state.worker.state()
    jobs, fetching = set(runs) | requested, {k: f for run in runs.values() for k, f in dict(run.fetching).items()}
    upkeep = con.execute("SELECT started FROM jobs WHERE name = 'library' AND finished IS NOT NULL").fetchone()
    filed = f"SELECT 1 FROM events e JOIN files f ON f.path = e.path WHERE e.song = so.key AND e.action IN {FILED}"
    filed += " AND e.ts >= ?"  # an upkeep since would have matched it
    rows = con.execute(
        f"SELECT s.id, s.data, l.liked, so.file, fi.quality, fi.kbps, a.tries, a.last_try, a.last_fallback, a.result, "
        f"EXISTS ({filed}) AS filed FROM discover_likes l JOIN discover_songs s ON s.id = l.song_id LEFT JOIN songs so "
        "ON so.key = 'discover:' || substr(s.id, 4) LEFT JOIN files fi ON fi.path = so.file LEFT JOIN attempts a ON "
        "a.song_key = so.key WHERE l.user_id = ? "
        "ORDER BY l.liked DESC",
        (upkeep[0] if upkeep else "", request.state.user.id),
    ).fetchall()
    files = stats.playing_files(con, [r["file"] for r in rows if r["file"]], stats.scope(request.state.user))
    failed = con.execute("SELECT finished FROM jobs WHERE name = 'search_new' AND NOT ok").fetchone()
    out = {}
    for r in rows:
        d, key = json.loads(r["data"]), wishes.song_key(r["id"])
        s = {
            **d,
            "id": r["id"],
            "key": key,
            "liked": r["liked"],
            "play": play(d["hits"]),
            "file": r["file"],
            "song": files.get(r["file"]),
        }
        s["artist"] = (d.get("credits") or [d["artist"]])[0]  # as its songs row (wishes.store)
        s["percent"], f = None, fetching.get(key)
        if r["file"] or (r["filed"] and not f):  # filed, but its run still tags and matches it
            s |= {"phase": "here", "badge": "Added", "text": "", "pace": "" if s["song"] else "slow"}
            s |= {"quality": r["quality"], "kbps": r["kbps"]}
            s["play"] = s["play"] if s["song"] else None
        elif f:
            s |= _stage(f)
        else:
            s |= _after(r, jobs, failed[0] if failed else None)
        out[r["id"]] = s
    missing = [s for s in out.values() if s["phase"] == "missing"]
    waits = _review(request, con) if missing else set()  # reads the inbox: only when needed
    for s in missing:
        if s["key"] in waits:
            s |= REVIEW
    return out


def _stage(f: dict[str, Any]) -> dict[str, Any]:
    """acquire.track's stage, a download with its share."""
    badge, text = STAGES.get(f["stage"], (sentence(f["stage"]),) * 2)
    done = 100 if f["stage"] in ("checking", "filing") else None
    if f["stage"] == "downloading" and f["total"] and f["done"]:
        done = pct(f["done"], f["total"])
        badge, text = f"{done} %", f"Downloading · {size(f['done'])} of {size(f['total'])}"
    return {"phase": "fetching", "badge": badge, "text": text, "percent": done, "pace": "fast"}


def _after(r: sqlite3.Row, jobs: set[str], failed: str | None) -> dict[str, Any]:
    """Not here and not fetched: queued, waiting for the next search, or not found yet."""
    tries = r["tries"] or 0
    if not tries and not r["last_fallback"]:
        if jobs & {"search_new", "sweep"}:
            return {"phase": "queued", "badge": "On its way", "text": "Waiting for its search", "pace": "slow"}
        failing = failed and failed >= r["liked"]
        text = "The search failed · Echolot tries again later" if failing else "Waits for the next search"
        return {"phase": "waiting", "badge": "Waiting", "text": text, "pace": ""}
    if "fallback" in jobs and (r["last_fallback"] or 0) < time.time() - FALLBACK_AGAIN:
        text = "Not on Soulseek · YouTube and SoundCloud next"
        return {"phase": "queued", "badge": "On its way", "text": text, "pace": "slow"}
    when = until(int(acquire.next_search(tries, r["last_try"] or 0)))
    why, again = _why(r["result"], tries), f"again {'soon' if when == 'due now' else when}"
    missing = {"phase": "missing", "badge": "Not found", "text": f"{why} · {again}", "pace": ""}
    return missing | {"why": why, "again": again}


def _why(result: str | None, tries: int) -> str:
    """What the last Soulseek search saw."""
    r = json.loads(result) if result else {}
    found, fits = r.get("results") or 0, r.get("fits") or 0
    if not r:
        return f"Searched {tries} time{'s' if tries != 1 else ''}"
    if not found:
        return "No results on Soulseek"
    if not fits:
        return f"{found} result{'s' if found != 1 else ''} on Soulseek, none fit"
    tried = len(r.get("tried") or []) or fits
    return f"{tried} file{'s' if tried != 1 else ''} tried, none was right"


TONES = {"fetching": "accent", "queued": "accent", "review": "warn", "missing": "bad"}


def places(request: Request, con: sqlite3.Connection, keys: Sequence[str]) -> dict[str, dict[str, str]]:
    """Where listed songs without a file are, as badges."""
    if not keys:
        return {}
    runs, requested = request.app.state.worker.state()
    jobs, fetching = set(runs) | requested, {k: f for run in runs.values() for k, f in dict(run.fetching).items()}
    sql = "SELECT s.key, a.tries, a.last_try, a.last_fallback, a.result FROM songs s LEFT JOIN attempts a ON a.song_key"
    rows = con.execute(f"{sql} = s.key WHERE s.key IN (SELECT value FROM json_each(?))", (json.dumps(list(keys)),))
    found = {r["key"]: _stage(f) if (f := fetching.get(r["key"])) else _after(r, jobs, None) for r in rows}
    waits = _review(request, con) if any(s["phase"] == "missing" for s in found.values()) else set()
    out = {}
    for key, s in found.items():
        s = REVIEW if s["phase"] == "missing" and key in waits else s
        text = "Missing" if s["phase"] == "missing" else s["badge"]
        out[key] = {"tone": TONES.get(s["phase"], ""), "text": text, "hint": s["text"]}
    return out


def _review(request: Request, con: sqlite3.Connection) -> set[str]:
    library = request.app.state.settings.library_dir
    return cache.get(con, review.waiting, filing.Paths(library.parent).music) if library else set()
