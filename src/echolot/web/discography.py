"""An artist's discography (library/discography) on their page: every release as a cover, the newest first, by group,
and a release's own page with its songs. The songs in the library play, the others say where they are: missing,
searched now, held back or not taken, with the choice to take them. An artist nobody follows: the releases Deezer
lists, a release's songs asked when it is opened. Deezer is only the catalogue behind it."""

import sqlite3
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from echolot import db
from echolot.library import artists, discography, rules, takes
from echolot.library import named as named_artists
from echolot.library.discover import Hit, Result
from echolot.services import deezer
from echolot.web import cache, discover, held, home, kept, stats, wishes
from echolot.web.common import DB, Back, back, page

router = APIRouter(include_in_schema=False)
GROUPS = {"albums": "Albums", "singles": "Singles and EPs", "appears": "Appears on"}
KINDS = {"album": "Album", "ep": "EP", "single": "Single", "compile": "Compilation"}
UPLOADS = "soundcloud"  # the release id of a followed artist's songs only on SoundCloud
UPLOADS_SHOWN = 6  # of them on the artist's page
TILE, LARGE = 300, 500  # px: a release's cover as a tile, on its own page
DOUBT = "Spotify could not confirm that this song is theirs."


def _cover(rid: str, listed: str | None, px: int = TILE) -> str:
    return deezer.sized(listed, px) if listed else deezer.album_image(rid)


def key_of(aid: str, rid: str) -> str:
    return f"{stats.RELEASE}{aid}:{rid}"


def _followed(con: sqlite3.Connection, aid: str) -> bool:
    return con.execute("SELECT 1 FROM sources WHERE key = ?", (artists.key_of(aid),)).fetchone() is not None


def _read(con: sqlite3.Connection, aid: str) -> dict[str, Any]:
    """discography.followed; nothing of an artist nobody follows (any more)."""
    return cache.get(con, discography.followed, aid) if _followed(con, aid) else {"releases": [], "uploads": []}


def of_artist(con: sqlite3.Connection, uid: int | None, aid: str, name: str, albums: list[dict]) -> dict[str, Any]:
    """The releases as tiles by group: of a followed artist as the job read them, with how many of each one's songs
    are in the library; else as Deezer lists them (`albums`: deezer.albums, for the covers too), with the library
    songs whose album is named as the release."""
    listed = {a["id"]: a for a in albums}
    found = _read(con, aid)
    releases, exact = found["releases"], bool(found["releases"])
    if not exact:
        have: dict[str, int] = {}
        for s in library(con, uid, aid, name):
            album = rules.title_key(s["album"] or "")
            have[album] = have.get(album, 0) + 1
        group = lambda a: discography.GROUP.get(a["kind"], "albums")  # noqa: E731
        releases = [a | {"group": group(a), "have": have.get(rules.title_key(a["title"]), 0)} for a in albums]
    tiles = [
        {k: r.get(k) for k in ("id", "title", "kind", "released", "have", "by", "group")}
        | {"cover": _cover(r["id"], listed.get(r["id"], {}).get("cover")), "queue": key_of(aid, r["id"])}
        | {"songs": len(r["songs"]) if exact else None}
        for r in releases
    ]
    groups = [(k, label, [t for t in tiles if t["group"] == k]) for k, label in GROUPS.items()]
    return {"groups": [g for g in groups if g[2]], "uploads": found["uploads"], "releases": len(tiles)}


def library(con: sqlite3.Connection, uid: int | None, aid: str, name: str) -> list[dict[str, Any]]:
    """The (user's) library songs credited to an artist's name (stats.artist_songs), unless the name is known to be
    another artist's: one followed, or proven by the songs (library/named)."""
    key = rules.artist_key(name)
    known = cache.get(con, stats.artist_ids).get(key) or named_artists.faces(con).get(key, {}).get("id")
    return stats.artist_songs(con, uid, name) if known in (None, aid) else []


def context(request: Request, con: sqlite3.Connection, aid: str, name: str, albums: list[dict]) -> dict[str, Any]:
    """What _discography.html shows of an artist (of_artist), with the rows of their newest uploads."""
    uid = stats.scope(request.state.user)
    out = of_artist(con, uid, aid, name, albums)
    uploads = out["uploads"]
    rows = _rows(request, con, aid, uploads[:UPLOADS_SHOWN])
    out |= {"rows": rows, "uploads": len(uploads), "queue": key_of(aid, UPLOADS), "may": may_choose(request, con, aid)}
    return out | {"aid": aid, "rid": UPLOADS, "follows": _followed(con, aid)}


def may_choose(request: Request, con: sqlite3.Connection, aid: str) -> bool:
    """Whether the user chooses for a followed artist's list: one who follows them, or an admin."""
    return stats.get_list(con, artists.key_of(aid), stats.reach(request.state.user)) is not None


@router.get("/artists/{aid}/discography", response_class=HTMLResponse)
def shown(request: Request, con: DB, aid: str) -> HTMLResponse:
    """The releases again, after a change of which songs come in, or for the page of an artist by name."""
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    try:
        about, albums = kept.artist(con, aid)
    except deezer.DeezerError:
        return page(request, "_discography.html", aid=aid, disco=None)
    return page(request, "_discography.html", aid=aid, disco=context(request, con, aid, about["name"], albums))


def artist(con: sqlite3.Connection, aid: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """kept.artist, or the page saying that there is none."""
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    try:
        return kept.artist(con, aid)
    except deezer.NoData as e:  # (Deezer down: web.deezer_away says so)
        raise HTTPException(404, "Deezer has no such artist.") from e


def _release(con: sqlite3.Connection, aid: str, rid: str) -> dict[str, Any] | None:
    """A release with its songs (discography.followed), or the uploads as one; one of an artist nobody follows (or
    not read yet) from Deezer. None: no such release of theirs."""
    found = _read(con, aid)
    if rid == UPLOADS:
        about = {"id": UPLOADS, "title": "Only on SoundCloud", "kind": "upload", "released": None, "by": ""}
        return about | {"songs": found["uploads"]} if found["uploads"] else None
    if release := next((r for r in found["releases"] if r["id"] == rid), None):
        return release
    if not rid.isdigit():
        return None
    _, albums = artist(con, aid)
    listed = next((a for a in albums if a["id"] == rid), None)
    if listed is None:  # (Deezer lists an artist's latest: an older one, or one Search found)
        listed = kept.get("album facts", rid, lambda: _facts(rid))
        if listed is None or listed["artist_id"] != aid:
            return None
    try:
        songs = kept.get("release", rid, lambda: deezer.release_songs(rid))
    except deezer.NoData as e:
        raise HTTPException(404, "Deezer does not list this release's songs.") from e
    return listed | {"by": "", "songs": discography.matched(con, songs)}


def _facts(rid: str) -> dict[str, Any] | None:
    try:
        return deezer.album(rid)
    except deezer.DeezerError:
        return None


def queue(con: sqlite3.Connection, uid: int | None, key: str) -> tuple[str, list[dict[str, Any]]]:
    """A stats.RELEASE key's title and its songs that are in the library, in its order."""
    aid, _, rid = key.removeprefix(stats.RELEASE).partition(":")
    if not aid.isdigit() or (release := _release(con, aid, rid)) is None:
        return "", []
    return release["title"], stats.library_files(con, uid, [s["file"] for s in release["songs"] if s["file"]])


def _rows(request: Request, con: sqlite3.Connection, aid: str, songs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The songs as _release_rows.html shows them: `own`, the library's song that plays (with its quality), else
    where the song is (`state`: tone, text, hint) and what plays instead of it (`play`: discover.play)."""
    uid = stats.scope(request.state.user)
    files = {s["file"]: s for s in stats.library_files(con, uid, [s["file"] for s in songs if s["file"]])}
    missing = [s["at"] for s in songs if s["place"] == discography.IN and s["file"] not in files]
    searched, may, out = discover.places(request, con, missing), may_choose(request, con, aid), []
    for s in songs:
        own = files.get(s["file"])
        row = s | {
            "own": own,
            "state": None,
            "play": None,
            "offer": None,
            "image": home.cover(own, small=True) if own else "",
        }
        if own is None:
            row["state"] = searched.get(s["at"]) if s["place"] == discography.IN else _held(s["place"], may)
            source = "soundcloud" if s["key"].startswith("soundcloud:") else "deezer"
            url = s.get("url") or f"https://www.deezer.com/track/{s['id']}"
            preview = f"/discover/preview?track={s['id']}" if source == "deezer" else ""
            row["play"] = discover.play([{"source": source, "url": url, "preview": preview}])
        out.append(row)
    return out


def _held(place: str | None, may: bool) -> dict[str, str] | None:
    """Why a song of a followed artist is not on their list, as its badge (may: the user chooses for the list); None:
    nobody follows them."""
    states = {
        "doubt": ("warn", "Waits for you" if may else "Not confirmed", DOUBT),
        "wait": ("", "Being checked", "Echolot asks Spotify whether this song is theirs."),
        "skip": ("", "Not taken", "The choice of songs leaves it out."),
        "namesake": ("", "Another artist", "Spotify credits it to another artist of this name."),
        "out": ("", "Left out", "Someone who follows them left it out."),
        discography.NEW: ("", "Comes next", "It is sorted with the next run."),
    }
    tone, text, hint = states.get(place or "", ("", "", ""))
    return {"tone": tone, "text": text, "hint": hint} if text else None


def _shown(request: Request, con: sqlite3.Connection, aid: str, rid: str, release: dict[str, Any]) -> dict[str, Any]:
    """What a release's page and its rows show."""
    rows, may = _rows(request, con, aid, release["songs"]), may_choose(request, con, aid)
    follows = any(r["place"] for r in rows)
    if not follows:
        _offer(request, con, release, rows)
    left = [r["at"] for r in rows if r["place"] in takes.LEFT_OUT and not r["own"]]
    have, seconds = sum(r["own"] is not None for r in rows), sum(r["length"] or 0 for r in rows)
    out = {"aid": aid, "rid": rid, "rows": rows, "queue": key_of(aid, rid), "may": may, "follows": follows}
    out |= {"have": have, "total": len(rows), "seconds": seconds, "left": list(dict.fromkeys(left)) if may else []}
    out["missing"] = sum(bool(r["offer"]) and r["offer"]["phase"] == "new" for r in rows)
    return out | {"credits": rid != UPLOADS and len({r["artist"] for r in rows}) > 1}


def _offer(request: Request, con: sqlite3.Connection, release: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """The songs of an artist nobody follows that the library lacks, each to download as Search's results are."""
    states, now = discover._states(request, con), db.now()
    for r in (r for r in rows if r["own"] is None):
        hit = Hit("deezer", 0, r["artist"], r["title"], r["length"] or 0, release["title"])
        hit.url, hit.preview = f"https://www.deezer.com/track/{r['id']}", f"/discover/preview?track={r['id']}"
        hit.cover, hit.year = release.get("cover") or "", (release["released"] or "")[:4]
        sid = wishes.keep(con, Result([hit]), now, r["isrc"])[0]
        wishes.of_release(con, sid, release, r, len(rows))
        r["offer"] = states.get(sid) or discover._new(sid)
    con.commit()


def get_all(request: Request, con: sqlite3.Connection, release: dict[str, Any], rows: list[dict[str, Any]]) -> int:
    """Download each song of a release offered in its rows (_offer) that is not on its way yet; how many."""
    new, user = [r["offer"]["id"] for r in rows if r["offer"] and r["offer"]["phase"] == "new"], request.state.user
    for sid in new:
        if (song := wishes.song(con, sid)) is not None:
            wishes.like(con, user, sid, song, True, f"the album {release['title']}")
    if new:
        wishes.wish(request, con, user)
    return len(new)


@router.post("/artists/{aid}/releases/{rid}/get", response_model=None)
def get_release(request: Request, con: DB, aid: str, rid: str) -> Response:
    """Download every song of a release (of an artist nobody follows) that the library lacks."""
    if not aid.isdigit() or (release := _release(con, aid, rid)) is None:
        raise HTTPException(404, "No such release of theirs.")
    get_all(request, con, release, _shown(request, con, aid, rid, release)["rows"])
    return back(f"/artists/{aid}/releases/{quote(rid)}", ok="The songs are on their way.")


@router.get("/artists/{aid}/releases/{rid}", response_class=HTMLResponse)
def release_page(request: Request, con: DB, aid: str, rid: str) -> HTMLResponse:
    """A release: its cover, its songs, Play for those in the library."""
    if not aid.isdigit() or (release := _release(con, aid, rid)) is None:
        raise HTTPException(404, "No such release of theirs.")
    about, albums = artist(con, aid)
    listed = next((a["cover"] for a in albums if a["id"] == rid), None) or release.get("cover")
    cover = _cover(rid, listed, LARGE) if rid != UPLOADS else ""
    out = _shown(request, con, aid, rid, release)
    out |= {"release": release, "cover": cover, "kind": KINDS.get(release["kind"], "Release"), "about": about}
    crumb = Back(about["name"], f"/artists/{aid}", "artists")
    return page(request, "release.html", crumb=crumb, nav="artists", **out)


@router.post("/artists/{aid}/releases/{rid}/choose")
def choose(
    request: Request, con: DB, aid: str, rid: str, choice: Annotated[str, Form()], songs: held.Songs
) -> Response:
    """Take songs of a release their list left out, or leave them out (as held.choose does on the list's page)."""
    key = artists.key_of(aid)
    held._list(request, con, key)
    if choice not in held.CHOICES or (release := _release(con, aid, rid)) is None:
        raise HTTPException(400, "Unknown choice.")
    takes.choose(con, key, held._of_list(con, key, songs), held.CHOICES[choice], request.state.user.id)
    taken, kept_out = takes.apply(con, key)
    held._after(request, con, key, taken, kept_out)
    cache.clear()  # (the answer shows it)
    if not request.headers.get("hx-request"):
        return back(f"/artists/{aid}/releases/{quote(rid)}", ok="Saved.")
    release = _release(con, aid, rid) or release
    return page(request, "_release_songs.html", **_shown(request, con, aid, rid, release))
