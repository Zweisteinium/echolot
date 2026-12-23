"""Artists page and an artist's page (library/artists). The Artists page: the artists the user follows, those
they follow on Spotify offered one by one, and the artists a name or a link finds; its view In your library: every
artist of the user's songs, the most songs first (stats.library_artists). An artist's page: who they are
(followed or not, by their id on Deezer or by their name alone), their songs in the library, their discography
(web/discography), the playlists that have them, and who they are on Deezer, Spotify, SoundCloud and Apple Music. Which
of their songs come in (artists.TAKES) and whether those only on SoundCloud count is shared by everyone who follows
them; a follower (or an admin) changes it there, the first also on the artist's card."""

import json
import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot import db
from echolot.jobs import artists as artists_job
from echolot.library import artists, rules, takes
from echolot.library import named as named_artists
from echolot.services import catalogs, deezer, images, spotify
from echolot.services import soundcloud as sc_api
from echolot.settings import options, sources
from echolot.settings.sources import ConfigError
from echolot.web import cache, discography, discover, held, home, kept, stats
from echolot.web import sources as sources_page
from echolot.web.common import DB, back, came_from, page
from echolot.web.format import credit_names

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)
KIND_NAMES = {"album": ("album", "albums"), "ep": ("EP", "EPs"), "single": ("single", "singles")}
KIND_NAMES["compile"] = ("compilation", "compilations")
SPOTIFY_KINDS = {"album": "album", "single": "single", "compilation": "compile"}  # spotify.RELEASE_KINDS -> ours
NO_ARTIST = "That link leads to no artist. Playlists sync on the Sync page."
IN_LIBRARY = 100  # artists of the view In your library on the page at first and per scroll
FIRST_SONGS = 5  # songs on an artist's page at first
MORE_SONGS = 200  # and per scroll once all are asked for (as the Library's)
FAILED = (ConfigError, deezer.DeezerError, spotify.SpotifyError, catalogs.CatalogError)


@router.get("/artists", response_class=HTMLResponse)
def artists_page(
    request: Request, con: DB, q: str = "", view: str = "", start: Annotated[int, Query(alias="from", ge=0)] = 0
) -> HTMLResponse:
    """The artists the user follows, those they follow on Spotify, and those the field finds (without script).
    ?view=library: the artists of their songs, their first IN_LIBRARY (?q= narrows them by name, ?from= the next
    rows, the rows alone for the field's htmx request)."""
    if view != "library":
        return page(request, "artists.html", nav="artists", view="", **_cards(request, con), **_found(request, con, q))
    user = request.state.user
    uid = stats.scope(user)
    found = stats.library_artists_find(con, uid, user.id, q)
    stop = start + IN_LIBRARY
    rows = {"rows": found[start:stop], "more": stop if stop < len(found) else None, "q": q}
    if start or request.headers.get("hx-target") == "artist-rows":
        return page(request, "_artist_rows.html", **rows)
    total = len(cache.get(con, stats.library_artists, uid, user.id))
    return page(request, "artists.html", nav="artists", view="library", total=total, **rows)


@router.get("/artists/find", response_class=HTMLResponse)
def find(request: Request, con: DB, q: str = "") -> HTMLResponse:
    """The artists a name finds or a link points to, not followed yet (the Artists page's field)."""
    return page(request, "_artists_found.html", **_found(request, con, q))


@router.get("/artists/cards", response_class=HTMLResponse)
def cards(request: Request, con: DB) -> HTMLResponse:
    """The followed artists and the offers again, after one was followed from the field."""
    return page(request, "_artists.html", oob=True, **_cards(request, con))


def _cards(request: Request, con: sqlite3.Connection) -> dict[str, Any]:
    """The artists the user follows as cards, those they follow on Spotify offered one by one (offered), how many
    of those Echolot can't find (unmatched) or the user turned down, and whether Spotify needs a new login."""
    uid, state = request.state.user.id, _state(request, con)
    followed = [s for s in sources.user_lists(con, uid) if s.service == artists.SERVICE]
    shown = [sources_page._card(sources_page._db_card(con, s.key, s.service, s.url), state) for s in followed]
    offered = [sources_page._card(_offer(r), state) for r in artists.suggestions(con, uid)]
    spotify_note = db.get_meta(con, f"{artists_job.FOLLOWS}{uid}") == artists_job.NO_PERMISSION
    turned_down = "SELECT count(*) FROM artist_suggestions WHERE user_id = ? AND choice = 'skip'"
    out = {"cards": shown, "offered": offered, "unmatched": artists.unmatched(con, uid), "spotify_note": spotify_note}
    return out | {"turned_down": con.execute(turned_down, (uid,)).fetchone()[0]}


def _offer(row: sqlite3.Row) -> dict[str, Any]:
    """An artist the user follows on Spotify as a card: Follow, or No thanks (offer: their Spotify id)."""
    aid = row["deezer_id"]
    card = {"key": artists.key_of(aid), "service": artists.SERVICE, "url": deezer.artist_url(aid), "owner": ""}
    return card | {"name": row["name"], "image": row["picture"], "songs": None, "offer": row["spotify_id"]}


def _found(request: Request, con: sqlite3.Connection, q: str) -> dict[str, Any]:
    """The artists a name finds (as Search does) or an artist link points to, as Search's cards: those the user
    follows not again (found_all: how many there were), or found_error."""
    q, uid = q.strip(), request.state.user.id
    if len(q) < discover.MIN_LENGTH:
        return {"q": q, "found": None}
    try:
        if discover.LINK.match(q):
            if (linked := discover.artist_of_link(request, con, deezer.full_link(q))) is None:
                return {"q": q, "found": [], "found_error": NO_ARTIST}
            named = [linked]
        else:
            named = discover.find_artists(con, uid, q)
    except FAILED as e:
        return {"q": q, "found": [], "found_error": str(e)}
    state = sources_page._state(con, uid)
    pictures = artists.pictures(con, [a["id"] for a in named])
    found = [sources_page._card(discover._artist_card(a, pictures), state) for a in named]
    return {"q": q, "found": [c for c in found if c["mode"] == "off"], "found_all": len(found)}


@router.post("/artists/offer")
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
        return page(request, "_artists.html", **_cards(request, con))
    return back("/artists", ok="Saved.")


@router.get("/artists/named", response_model=None)
def named(
    request: Request, con: DB, name: str = "", start: Annotated[int, Query(alias="from", ge=0)] = 0
) -> HTMLResponse | RedirectResponse:
    """An artist by their name, as a song credits them (format.credit): the page of the artist Echolot knows by that
    name, else their page without the releases until their songs prove who they are on Deezer (named_follow). ?from=
    the next rows of their songs, for either page."""
    name, key = " ".join(name.split()), rules.artist_key(name)
    if not key:
        raise HTTPException(404, "No such artist.")
    if start:
        songs = stats.artist_songs(con, stats.scope(request.state.user), name)
        return page(request, "_library_rows.html", **_rows(name, songs, start, MORE_SONGS))
    if aid := cache.get(con, stats.artist_ids).get(key):
        return RedirectResponse(f"/artists/{aid}", status_code=303)
    songs = stats.artist_songs(con, stats.scope(request.state.user), name)
    spelled = (n for s in songs for n in credit_names(s["artist"], s["artists"]) if rules.artist_key(n) == key)
    name = next(spelled, name)  # (as their songs spell it)
    out = {"aid": None, "picture": named_artists.faces(con).get(key, {}).get("picture"), "fallback": None}
    out |= {"may_picture": False, "followers": 0, "mine": False, "may": False, "disco": None}
    crumb = came_from(request, "/artists?view=library")
    return page(request, "artist.html", crumb=crumb, nav=crumb.nav, **out, **_theirs(request, con, name, songs))


def _rows(name: str, songs: list[dict[str, Any]], start: int, most: int) -> dict[str, Any]:
    """Rows of an artist's songs (_library_rows.html) and where the next come from."""
    stop = start + most
    rows = [s | {"cover": home.cover(s, small=True)} for s in songs[start:stop]]
    more = {"more": stop if stop < len(songs) else None, "rows_url": "/artists/named?" + urlencode({"name": name})}
    return {"rows": rows, "queue": stats.BY + name} | more


def _theirs(
    request: Request, con: sqlite3.Connection, name: str, songs: list[dict[str, Any]], own: str = ""
) -> dict[str, Any]:
    """An artist's songs in the (user's) library and the playlists that have them, but their list (`own`)."""
    uid = stats.scope(request.state.user)
    playlists = stats.artist_lists(con, uid, [s["file"] for s in songs]) if songs else []
    playlists = [p for p in playlists if p["key"] != own]
    return {"name": name, "songs": len(songs), "playlists": playlists} | _rows(name, songs, 0, FIRST_SONGS)


@router.get("/artists/named/follow", response_class=HTMLResponse)
def named_follow(request: Request, con: DB, name: str = "") -> HTMLResponse:
    """The artists of that name on Deezer, as Search finds them, to follow (the page's answer is the followed
    artist's page): the one their songs prove (library/named, asked now unless known; their picture goes to the page
    too), else those of that name, the best known first and the others folded beside a far better known one
    (_far_ahead), none, or why Deezer did not answer."""
    error, proven = "", None
    try:
        found = artists.namesakes(name, discover.find_artists(con, request.state.user.id, name))
        proven = _proven(con, name, found)
        if proven:
            found = [a for a in found if a["id"] == proven["id"]] or [deezer.artist(proven["id"])]
        found.sort(key=lambda a: -(a["fans"] or 0))
    except FAILED as e:
        found, error = [], str(e)
    state, pictures = _state(request, con), artists.pictures(con, [a["id"] for a in found])
    cards = [sources_page._card(discover._artist_card(a, pictures), state) for a in found]
    picture = proven and proven.get("picture")
    out = {"cards": cards, "shown": 1 if _far_ahead(found) else len(cards), "error": error, "picture": picture}
    out["proven"] = proven and proven["id"]
    return page(request, "_artist_named_follow.html", **out)


def _far_ahead(found: list[dict[str, Any]]) -> bool:
    """Whether the first of the artists of a name is so much better known than the next that it is most likely the
    one meant (18,423 fans and 8)."""
    first, second = ([a["fans"] or 0 for a in found] + [0, 0])[:2]
    return first >= 100 and first >= 20 * second


def _proven(con: sqlite3.Connection, name: str, found: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The artist on Deezer their library songs prove (library/named.look_up): as found lately (named.fresh), else
    asked now. None: no proof."""
    if known := named_artists.fresh(con, rules.artist_key(name)):
        return {"id": known["deezer_id"], "picture": known["picture"]} if known["deezer_id"] else None
    songs = stats.by_artist(con, None, name)
    sql = "SELECT DISTINCT isrc FROM songs WHERE isrc > '' AND file IN (SELECT value FROM json_each(?)) ORDER BY isrc"
    isrcs = [r[0] for r in con.execute(sql, (json.dumps([s["file"] for s in songs]),))]
    return named_artists.look_up(con, name, found, [s["title"] for s in songs], isrcs)


@router.get("/artists/{aid}", response_class=HTMLResponse)
def artist_page(request: Request, con: DB, aid: str) -> HTMLResponse:
    """An artist by their id on Deezer: Follow and which songs come in, their songs in the library, their releases.
    The other platforms come when asked for (platforms)."""
    about, albums = discography.artist(con, aid)
    deezers, name, uid = about["picture"], about["name"], stats.scope(request.state.user)
    about = about | {"picture": artists.pictures(con, [aid]).get(aid) or deezers}  # (the chosen, else Spotify's)
    crumb = came_from(request, "/artists")
    out = {"aid": aid, "about": about, "picture": about["picture"], "crumb": crumb, "nav": crumb.nav}
    out |= {"fallback": deezers, "may_picture": _may_picture(request, con, aid)}
    out |= _followed(request, con, aid, about)
    out |= _theirs(request, con, name, discography.library(con, uid, aid, name), artists.key_of(aid))
    out["disco"] = discography.context(request, con, aid, name, albums)
    return page(request, "artist.html", **out)


def _followed(request: Request, con: sqlite3.Connection, aid: str, about: dict[str, Any]) -> dict[str, Any]:
    """The card to follow them with, and if anyone follows them: the list, its rule and settings, where its songs
    come from, how many follow them, whether the user may change it."""
    key, user = artists.key_of(aid), request.state.user
    card = {"key": key, "service": artists.SERVICE, "url": deezer.artist_url(aid), "name": about["name"]}
    card = sources_page._card(card | {"image": about["picture"], "owner": "", "songs": None}, _state(request, con))
    followers = [r[0] for r in con.execute("SELECT user_id FROM sources WHERE key = ?", (key,))]
    out: dict[str, Any] = {"c": card, "followers": len(followers), "mine": user.id in followers}
    if not followers:
        return out | {"may": False}
    rule, cfg = takes.rule_of(con, key).takes, artists.settings(con, aid)
    counted = artists.counts(con, aid, rule, about["name"], None if cfg["soundcloud"] else [])
    out |= {"may": out["mine"] or user.admin, "takes": rule, "settings": cfg, "counts": counted}
    out["steps"] = takes.steps(con, key) if card["fetched"] or counted["own"] else None
    return out | {"disputed": artists.disputed(cfg)}


def _state(request: Request, con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return sources_page._state(con, request.state.user.id)


def _kinds(kinds: list[str]) -> list[str]:
    """Counts of releases by kind as words ("3 albums", "1 EP"), albums first."""
    out = []
    for kind, (one, more) in KIND_NAMES.items():
        if n := kinds.count(kind):
            out.append(f"{n} {one if n == 1 else more}")
    return out


@router.get("/artists/{aid}/platforms", response_class=HTMLResponse)
def platforms(request: Request, con: DB, aid: str) -> HTMLResponse:
    """The artist on Spotify (the app's access), on SoundCloud (a login's) and on Apple Music: followers, releases
    or uploads; a followed artist's songs only on SoundCloud, counted whether or not they count."""
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    about, albums = kept.artist(con, aid)
    key = artists.key_of(aid)
    followed = con.execute("SELECT 1 FROM sources WHERE key = ?", (key,)).fetchone() is not None
    out = {"aid": aid, "about": about, "kinds": _kinds([a["kind"] for a in albums])}
    try:
        out |= {"spotify": _spotify(request, con, aid, about["name"], albums), "spotify_failed": False}
    except spotify.SpotifyError as e:
        log.info("artist %s on Spotify: %s", aid, e)
        out |= {"spotify": None, "spotify_failed": True}
    out["soundcloud"] = _soundcloud(request, con, aid, about["name"], followed)
    may = _may_picture(request, con, aid)
    out |= {"photo": _photo(con, aid, out), "fallback": about["picture"], "may_picture": may}
    country, mine = options.get(con, options.Spotify).market, _releases(con, aid, albums, followed)
    try:
        apple = kept.get("apple", aid, lambda: _apple(about["name"], country, mine))
        out |= {"apple": apple and apple | {"kinds": _kinds(apple["kinds"])}, "apple_failed": False}
    except catalogs.CatalogError as e:
        log.info("artist %s on Apple Music: %s", aid, e)
        out |= {"apple": None, "apple_failed": True}
    return page(request, "_artist_platforms.html", **out)


def _photo(con: sqlite3.Connection, aid: str, found: dict[str, Any]) -> str | None:
    """The picture the page's head shows once the platforms answered: the chosen platform's as it is there now
    (a new one follows), else Spotify's; None: as it was."""
    sp, sc = found.get("spotify") or {}, found["soundcloud"]
    if (big := sp.get("largest")) and big.get("url"):
        artists.seen_picture(con, aid, "spotify", big["url"], big["url"])
    if sc.get("avatar"):
        artists.seen_picture(con, aid, "soundcloud", *_soundcloud_sized(sc["avatar"]))
    if artists.chosen_picture(con, aid):
        return artists.pictures(con, [aid]).get(aid)
    return sp.get("picture")


PLATFORMS = {"spotify": "Spotify", "deezer": "Deezer", "apple": "Apple Music", "soundcloud": "SoundCloud"}
SHOWN = 600  # px: an artist's picture as the pages show it (twice its largest place, the artist page's 7.5rem)
LARGEST = 3000  # px: the largest asked of a platform that makes any size (it sends its original if smaller)


def _may_picture(request: Request, con: sqlite3.Connection, aid: str) -> bool:
    """Whether the user may choose an artist's picture (shown to all): an admin, or one who follows them."""
    user = request.state.user
    follows = con.execute("SELECT 1 FROM sources WHERE key = ? AND user_id = ?", (artists.key_of(aid), user.id))
    return user.admin or follows.fetchone() is not None


def _soundcloud_sized(avatar: str) -> tuple[str, str]:
    """A SoundCloud avatar as shown (500 px) and its original."""
    return re.sub(r"-\w+\.(jpg|png)$", r"-t500x500.\1", avatar), re.sub(r"-\w+\.(jpg|png)$", r"-original.\1", avatar)


def _pictures(request: Request, con: sqlite3.Connection, aid: str) -> dict[str, dict[str, Any] | None]:
    """Each platform's picture of the artist ({picture, full, size, cover}; None: none there), the artist found as
    the platforms panel finds them (by their releases, not by name only). cover: the platform shows one of their
    release covers for want of a photo (Deezer's is then the same picture, Apple keeps photos apart)."""
    about, albums = kept.artist(con, aid)
    followed = con.execute("SELECT 1 FROM sources WHERE key = ?", (artists.key_of(aid),)).fetchone() is not None

    def fetch() -> dict[str, dict[str, Any] | None]:
        found: dict[str, dict[str, Any] | None] = dict.fromkeys(PLATFORMS)
        if (hashed := re.search(r"/images/artist/([0-9a-f]+)/", about["picture"] or "")) is not None:
            covers = {m.group(1) for a in albums if (m := re.search(r"/images/cover/([0-9a-f]+)/", a["cover"] or ""))}
            sized = deezer.sized(about["picture"], SHOWN)
            found["deezer"] = {"picture": sized, "full": deezer.sized(about["picture"], 1800)}
            found["deezer"] |= {"cover": hashed.group(1) in covers}
        try:
            sp = _spotify(request, con, aid, about["name"], albums) or {}
        except spotify.SpotifyError:
            sp = {}
        if (big := sp.get("largest")) and big.get("url"):
            found["spotify"] = {"picture": big["url"], "full": big["url"], "cover": False}
            found["spotify"]["size"] = (big["width"], big["height"]) if big.get("width") else None
        sc = _soundcloud(request, con, aid, about["name"], followed)
        if sc.get("avatar"):
            shown, original = _soundcloud_sized(sc["avatar"])
            found["soundcloud"] = {"picture": shown, "full": original, "cover": False}
        country, mine = options.get(con, options.Spotify).market, _releases(con, aid, albums, followed)
        try:
            apple = kept.get("apple", aid, lambda: _apple(about["name"], country, mine))
            on_apple = catalogs.apple_picture(apple["url"]) if apple else None
        except catalogs.CatalogError:
            on_apple = None
        if on_apple:
            shown, largest = catalogs.apple_sized(on_apple, SHOWN), catalogs.apple_sized(on_apple, LARGEST)
            found["apple"] = {"picture": shown, "full": largest, "cover": "AMCArtistImages" not in on_apple}
        unknown = [f for f in found.values() if f and "size" not in f]
        with ThreadPoolExecutor(4) as pool:
            for f, size in zip(unknown, pool.map(lambda f: images.size(f["full"]), unknown), strict=True):
                f["size"] = size
        return found

    out = kept.get("pictures", aid, fetch)
    for source, f in out.items():
        if f:
            artists.seen_picture(con, aid, source, f["picture"], f["full"])
    return out


@router.get("/artists/{aid}/pictures", response_class=HTMLResponse)
def pictures(request: Request, con: DB, aid: str) -> HTMLResponse:
    """The artist's picture on each platform, to choose the one shown (the picture dialog)."""
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    return page(request, "_artist_pictures.html", **_picture_choice(request, con, aid))


def _picture_choice(request: Request, con: sqlite3.Connection, aid: str) -> dict[str, Any]:
    found = _pictures(request, con, aid)
    chosen, automatic = artists.chosen_picture(con, aid), artists.automatic(con, aid)
    tiles = [{"source": k, "name": n, "found": found[k] is not None, **(found[k] or {})} for k, n in PLATFORMS.items()]
    return {"aid": aid, "tiles": tiles, "chosen": chosen, "automatic": automatic, "shown": chosen or automatic}


@router.post("/artists/{aid}/picture", response_class=HTMLResponse)
def choose_picture(request: Request, con: DB, aid: str, source: Annotated[str, Form()]) -> HTMLResponse:
    """Shows one platform's picture of the artist everywhere, or Spotify's, else Deezer's again (automatic)."""
    if not aid.isdigit() or (source not in PLATFORMS and source != "automatic"):
        raise HTTPException(404, "No such picture.")
    if not _may_picture(request, con, aid):
        raise HTTPException(403, "Only an admin or one who follows them chooses their picture.")
    found = _pictures(request, con, aid).get(source) if source != "automatic" else None
    if source != "automatic" and found is None:
        raise HTTPException(404, "That platform has no picture of them.")
    artists.choose_picture(con, aid, found and {"source": source, "picture": found["picture"], "full": found["full"]})
    about = kept.artist(con, aid)[0]
    photo = artists.pictures(con, [aid]).get(aid) or about["picture"]
    artists_job.picture_chosen(con, aid, photo)
    return page(request, "_artist_photo.html", aid=aid, picture=photo, fallback=about["picture"], may=True, oob=True)


def _spotify(
    request: Request, con: sqlite3.Connection, aid: str, name: str, albums: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The artist on Spotify: the one their releases are checked against (artist_settings), else the one a user
    follows there, else the one of their name sharing the most releases with Deezer's `albums` (artists.best;
    None: none). checks: theirs is checked against it. SpotifyError if Spotify does not answer."""
    sp = spotify.Spotify(con, request.app.state.vault)
    known = artists.settings(con, aid)["sp_id"]
    offered = con.execute("SELECT spotify_id FROM artist_suggestions WHERE deezer_id = ? LIMIT 1", (aid,)).fetchone()

    def fetch() -> dict[str, Any] | None:
        if known or offered:
            found = sp.artist(known or offered[0])
            listed = sp.artist_releases(found["id"], upcs=False)
        else:
            candidates = artists.namesakes(name, sp.search_artists(name, limit=10))
            found_releases = [sp.artist_releases(c["id"], upcs=False) for c in candidates]
            found = artists.best(candidates, [artists.shared(albums, r) for r in found_releases])
            if found is None:
                return None
            listed = found_releases[[c["id"] for c in candidates].index(found["id"])]
        own = [SPOTIFY_KINDS[r["kind"]] for r in listed if r["kind"] in SPOTIFY_KINDS]
        appears = sum(r["kind"] == "appears_on" for r in listed)
        return found | {"kinds": _kinds(own), "appears": appears, "checks": found["id"] == known}

    return kept.get("spotify", aid, fetch)


def _releases(con: sqlite3.Connection, aid: str, albums: list[dict[str, Any]], followed: bool) -> list[dict[str, Any]]:
    """Their releases to find them elsewhere by: those on Spotify of a followed artist checked there, else Deezer's
    newest (`albums`)."""
    cfg = artists.settings(con, aid) if followed else {"sp_releases": None}
    return json.loads(cfg["sp_releases"]) if cfg["sp_releases"] else albums


def _apple(name: str, country: str, mine: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The artist on Apple Music: of those of their name, the one sharing the most of `mine` (their releases:
    _releases); with their releases by kind and how many of others credit them. None: none of theirs."""
    candidates = catalogs.apple_namesakes(name, country)[: artists.NAMESAKES]
    listed = [catalogs.apple_releases(c["id"], country)[1] for c in candidates]
    found = artists.best(candidates, [artists.shared(mine, r) for r in listed])
    if found is None:
        return None
    releases = listed[[c["id"] for c in candidates].index(found["id"])]
    own = [r["kind"] for r in releases if r["own"]]
    return {"url": found["url"], "kinds": own, "appears": len(releases) - len(own)}


def _soundcloud(request: Request, con: sqlite3.Connection, aid: str, name: str, followed: bool) -> dict[str, Any]:
    """The artist's SoundCloud profile: theirs as found (artists_job.find_profile) or pasted, with followers, uploads
    and, for a followed artist whose songs were read, the songs only there (artists.only_uploads). state: found, none
    (no profile of theirs), login (no SoundCloud login), failed."""
    token = sc_api.any_token(con, request.app.state.vault)
    if not token:
        return {"state": "login"}
    known = artists.settings(con, aid)["sc_id"] if followed else None
    mine = artists.titles(con, aid) if followed else []

    def fetch() -> dict[
        str, Any
    ]:  # (just followed, their songs are not read yet: what Deezer's page shows tells it too)
        titles = mine or [x["title"] for x in deezer.top(aid) + kept.artist(con, aid)[1]]
        if known:
            profile = sc_api.user(token, known)
            listed = sc_api.uploads(token, profile["id"])
        else:
            if (found := artists_job.find_profile(con, token, aid, name, titles)) is None:
                return {"state": "none"}
            profile, listed = found
        named = zip(listed, artists_job.upload_names(con, listed, name, titles), strict=True)
        songs = [s for t, (artist, title) in named if (s := artists.upload(t, artist, title))]
        return profile | {"state": "found", "songs": songs}

    try:
        out = kept.get("soundcloud", aid, fetch)
    except (sc_api.SoundCloudError, deezer.DeezerError) as e:
        log.info("artist %s on SoundCloud: %s", aid, e)
        return {"state": "failed"}
    if out["state"] == "none":
        return out
    rule = takes.rule_of(con, artists.key_of(aid)).takes
    only = artists.counts(con, aid, rule, name, out["songs"])["only_sc"] if mine else None  # (what they would add)
    return out | {"only": only}


@router.post("/artists/{aid}/settings")
def settings(
    request: Request,
    con: DB,
    aid: str,
    change: Annotated[str, Form(alias="set")],
    on: Annotated[str, Form()] = "",
    link: Annotated[str, Form()] = "",
    which: Annotated[str, Form(alias="takes")] = "",
    via: Annotated[str, Form()] = "",
    at: Annotated[str, Form()] = "",
) -> Response:
    """A followed artist's settings, for everyone who follows them: takes (which of their songs come in: `takes`, one
    of artists.TAKES; nothing is deleted, the others are held), soundcloud (their songs only on SoundCloud count), profile (their SoundCloud profile: a link, or
    none to look again), spotify (their artist on Spotify, whose releases vouch for Deezer's: a link, via
    musicbrainz when it is the one MusicBrainz links, or none to look again); and the user's own: playlist (off:
    no Navidrome playlist of them any more, which following no longer makes). at: card (Artists), artist (Search),
    else the artist page."""
    key, user = artists.key_of(aid), request.state.user
    mine = con.execute("SELECT 1 FROM sources WHERE key = ? AND user_id = ?", (key, user.id)).fetchone()
    anyone = con.execute("SELECT 1 FROM sources WHERE key = ?", (key,)).fetchone()
    if not (mine or (user.admin and anyone)):
        raise HTTPException(403, "Only those who follow this artist change it.")
    worker, error = request.app.state.worker, ""
    if change == "takes" and which in artists.TAKES:
        takes.set_rule(con, key, which, None)
        taken, kept_out = takes.apply(con, key)
        held._after(request, con, key, taken, kept_out)
        cache.clear()  # (the answer counts them)
    elif change == "playlist" and mine and not on:
        sources.set_playlist(con, user.id, key, False)
        sources.sync_table(con)
        worker.trigger("artists")
    elif change == "soundcloud":
        with con:
            artists.save_settings(con, aid, soundcloud=1 if on else 0)
        worker.trigger("artists")
    elif change == "profile":
        error = _profile(request, con, aid, link.strip())
        if not error:
            worker.trigger("artists")
    elif change == "spotify":
        error = _spotify_artist(request, con, aid, link.strip(), "musicbrainz" if via == "musicbrainz" else "link")
        if not error:
            taken, kept_out = takes.apply(con, key)  # (all wait for the check, which the job does now)
            held._after(request, con, key, taken, kept_out)
            worker.trigger("artists")
    else:
        raise HTTPException(400, "Unknown choice.")
    kept.forget("soundcloud", aid)
    return _answer(request, con, aid, at, error, "_artist_steps.html" if change == "takes" else "_artist_settings.html")


def _profile(request: Request, con: sqlite3.Connection, aid: str, link: str) -> str:
    """Their SoundCloud profile from a link (its uploads count from now on), or none: looked for again. An error
    message, or ''."""
    profile = None
    if link:
        if not (token := sc_api.any_token(con, request.app.state.vault)):
            return "SoundCloud needs a login first. Connect one under Accounts."
        try:
            profile = sc_api.profile(token, link)
        except sc_api.SoundCloudError as e:
            return str(e)
    found = {"sc_id": None, "sc_how": None, "sc_page": None, "sc_name": None}  # (none: looked for again)
    if profile:
        found = {"sc_id": profile["id"], "sc_how": "link", "sc_page": profile["page"], "sc_name": profile["name"]}
        found["soundcloud"] = 1
    with con:
        con.execute("DELETE FROM artist_songs WHERE artist = ? AND source = 'soundcloud'", (aid,))
        artists.save_settings(con, aid, **found, sc_uploads=None, sc_read=None)
    return ""


def _spotify_artist(request: Request, con: sqlite3.Connection, aid: str, link: str, how: str = "link") -> str:
    """Their artist on Spotify from a link (their releases are checked against it from now on; `how`: pasted,
    link, or offered by MusicBrainz, musicbrainz), or none: looked for again. An error message, or ''."""
    found: dict[str, Any] = dict.fromkeys(artists.SPOTIFY)
    if link:
        if not (m := discover.SPOTIFY_ARTIST.search(link)):
            return "That is no link to an artist on Spotify. It looks like open.spotify.com/artist/…"
        try:
            artist = spotify.Spotify(con, request.app.state.vault).artist(m.group(1))
        except spotify.SpotifyError as e:
            return f"Spotify doesn't know that artist. {e}" if isinstance(e, spotify.SpotifyNotFound) else str(e)
        found |= {"sp_id": artist["id"], "sp_name": artist["name"], "sp_how": how}
    with con:
        con.execute("DELETE FROM artist_isrcs WHERE artist = ?", (aid,))
        artists.save_settings(con, aid, **found)
    return ""


def _answer(request: Request, con: sqlite3.Connection, aid: str, at: str, error: str, part: str) -> Response:
    """After a change: the artist's card again (at card or artist), the `part` of the page it was made in (which asks
    for the discography again after a change of the songs), or without script the page."""
    if not request.headers.get("hx-request"):
        return back(f"/artists/{aid}", **({"error": error} if error else {"ok": "Saved."}))
    key = artists.key_of(aid)
    if at in ("card", "artist"):
        card = sources_page._db_card(con, key, artists.SERVICE, deezer.artist_url(aid))
        return sources_page._card_answer(request, con, card, error, "" if at == "card" else at)
    about, _ = kept.artist(con, aid)
    out = _followed(request, con, aid, about)
    answer = page(request, part, aid=aid, about=about, name=about["name"], error=error, **out)
    if part == "_artist_steps.html":
        answer.headers["HX-Trigger"] = "songs-changed"
    return answer
