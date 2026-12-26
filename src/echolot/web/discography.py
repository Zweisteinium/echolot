"""An artist's releases on their page and a release's own page. Deezer is only the catalogue behind it."""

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
from echolot.web import cache, discover, held, kept, stats, wishes
from echolot.web.common import DB, Back, back, page
from echolot.web.pictures import of_song, thumb

router = APIRouter(include_in_schema=False)
GROUPS = {"albums": "Albums", "singles": "Singles and EPs", "appears": "Appears on"}
KINDS = {"album": "Album", "ep": "EP", "single": "Single", "compile": "Compilation"}
UPLOADS = "soundcloud"  # release id of the SoundCloud-only songs
UPLOADS_SHOWN = 6
ROW, TILE, LARGE = 120, 300, 500  # px
DOUBT = "Spotify could not confirm that this song is theirs."


def _cover(rid: str, listed: str | None, px: int = TILE) -> str:
    return deezer.sized(listed, px) if listed else deezer.album_image(rid)


def key_of(aid: str, rid: str) -> str:
    return f"{stats.RELEASE}{aid}:{rid}"


def _followed(con: sqlite3.Connection, aid: str) -> bool:
    return con.execute("SELECT 1 FROM sources WHERE key = ?", (artists.key_of(aid),)).fetchone() is not None


def _read(con: sqlite3.Connection, aid: str) -> dict[str, Any]:
    """Nothing of an artist nobody follows."""
    return cache.get(con, discography.followed, aid) if _followed(con, aid) else {"releases": [], "uploads": []}


def of_artist(con: sqlite3.Connection, uid: int | None, aid: str, name: str, albums: list[dict]) -> dict[str, Any]:
    """Release tiles by group, a followed artist's with how many songs the library has."""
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


def goes_by(con: sqlite3.Connection, aid: str, name: str) -> bool:
    """The name is not known to be another artist's."""
    key = rules.artist_key(name)
    return (cache.get(con, stats.artist_ids).get(key) or named_artists.faces(con).get(key, {}).get("id")) in (None, aid)


def library(con: sqlite3.Connection, uid: int | None, aid: str, name: str) -> list[dict[str, Any]]:
    """Library songs credited to the name."""
    return stats.artist_songs(con, uid, name) if goes_by(con, aid, name) else []


def missing(con: sqlite3.Connection, uid: int | None, aid: str, name: str) -> list[dict[str, Any]]:
    """Their songs on the user's lists without a file."""
    return stats.artist_missing(con, uid, name) if goes_by(con, aid, name) else []


def context(request: Request, con: sqlite3.Connection, aid: str, name: str, albums: list[dict]) -> dict[str, Any]:
    uid = stats.scope(request.state.user)
    out = of_artist(con, uid, aid, name, albums)
    uploads = out["uploads"]
    rows = _rows(request, con, aid, uploads[:UPLOADS_SHOWN])
    out |= {"rows": rows, "uploads": len(uploads), "queue": key_of(aid, UPLOADS), "may": may_choose(request, con, aid)}
    return out | {"aid": aid, "rid": UPLOADS, "follows": _followed(con, aid)}


def may_choose(request: Request, con: sqlite3.Connection, aid: str) -> bool:
    return stats.get_list(con, artists.key_of(aid), stats.reach(request.state.user)) is not None


@router.get("/artists/{aid}/discography", response_class=HTMLResponse)
def shown(request: Request, con: DB, aid: str) -> HTMLResponse:
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    try:
        about, albums = kept.artist(con, aid)
    except deezer.DeezerError:
        return page(request, "_discography.html", aid=aid, disco=None)
    return page(request, "_discography.html", aid=aid, disco=context(request, con, aid, about["name"], albums))


def artist(con: sqlite3.Connection, aid: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not aid.isdigit():
        raise HTTPException(404, "No such artist.")
    try:
        return kept.artist(con, aid)
    except deezer.NoData as e:  # Deezer down: web.deezer_away says so
        raise HTTPException(404, "Deezer has no such artist.") from e


def _release(con: sqlite3.Connection, aid: str, rid: str) -> dict[str, Any] | None:
    """A release with its songs, from Deezer for one not read. None: no such release of theirs."""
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
    if listed is None:  # Deezer lists only the latest releases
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
    """A stats.RELEASE key's title and library songs."""
    aid, _, rid = key.removeprefix(stats.RELEASE).partition(":")
    if not aid.isdigit() or (release := _release(con, aid, rid)) is None:
        return "", []
    return release["title"], stats.library_files(con, uid, [s["file"] for s in release["songs"] if s["file"]])


def _rows(
    request: Request, con: sqlite3.Connection, aid: str, songs: list[dict[str, Any]], cover: str = ""
) -> list[dict[str, Any]]:
    """`own`: the library's song, else where it is (`state`) and what plays instead (`play`). `cover`: the release's,
    without one (SoundCloud's songs) each has its own."""
    uid = stats.scope(request.state.user)
    files = {s["file"]: s for s in stats.library_files(con, uid, [s["file"] for s in songs if s["file"]])}
    missing = [s["at"] for s in songs if s["place"] == discography.IN and s["file"] not in files]
    searched, may, out = discover.places(request, con, missing), may_choose(request, con, aid), []
    pictures = {} if cover else stats.pictures(con, [s["key"] for s in songs])
    for s in songs:
        own = files.get(s["file"])
        image = cover or (of_song(own, "row") if own else thumb(pictures.get(s["key"]), "row"))
        row = s | {"own": own, "state": None, "play": None, "offer": None, "image": image}
        if own is None:
            row["state"] = searched.get(s["at"]) if s["place"] == discography.IN else _held(s["place"], may)
            source = "soundcloud" if s["key"].startswith("soundcloud:") else "deezer"
            url = s.get("url") or f"https://www.deezer.com/track/{s['id']}"
            preview = f"/discover/preview?track={s['id']}" if source == "deezer" else ""
            row["play"] = discover.play([{"source": source, "url": url, "preview": preview}])
        out.append(row)
    return out


def _held(place: str | None, may: bool) -> dict[str, str] | None:
    """Why a followed artist's song is not on their list (may: the user chooses), None if nobody follows."""
    states = {
        "doubt": ("warn", "Waits for you" if may else "Not confirmed", DOUBT),
        "unsure": ("", "Not sure", DOUBT),
        "wait": ("", "Being checked", "Echolot asks Spotify whether this song is theirs."),
        "skip": ("", "Not taken", "The choice of songs leaves it out."),
        "namesake": ("", "Another artist", "Spotify credits it to another artist of this name."),
        "out": ("", "Left out", "Someone who follows them left it out."),
        discography.NEW: ("", "Comes next", "It is sorted with the next run."),
    }
    tone, text, hint = states.get(place or "", ("", "", ""))
    return {"tone": tone, "text": text, "hint": hint} if text else None


def _shown(request: Request, con: sqlite3.Connection, aid: str, rid: str, release: dict[str, Any]) -> dict[str, Any]:
    cover = _cover(rid, release.get("cover"), ROW) if rid != UPLOADS else ""
    rows, may = _rows(request, con, aid, release["songs"], cover), may_choose(request, con, aid)
    follows = any(r["place"] for r in rows)
    if not follows:
        _offer(request, con, release, rows)
    left = [r["at"] for r in rows if r["place"] in takes.LEFT_OUT and not r["own"]]
    have, seconds = sum(r["own"] is not None for r in rows), sum(r["length"] or 0 for r in rows)
    out = {
        "aid": aid,
        "rid": rid,
        "rows": rows,
        "queue": key_of(aid, rid),
        "may": may,
        "follows": follows or _followed(con, aid),
    }
    out |= {"have": have, "total": len(rows), "seconds": seconds, "left": list(dict.fromkeys(left)) if may else []}
    out["missing"] = sum(bool(r["offer"]) and r["offer"]["phase"] == "new" for r in rows)
    return out | {"credits": rid != UPLOADS and len({r["artist"] for r in rows}) > 1}


def _offer(request: Request, con: sqlite3.Connection, release: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """The lacking songs of an artist nobody follows, each to download."""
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
    new, user = [r["offer"]["id"] for r in rows if r["offer"] and r["offer"]["phase"] == "new"], request.state.user
    for sid in new:
        if (song := wishes.song(con, sid)) is not None:
            wishes.like(con, user, sid, song, True, f"the album {release['title']}")
    if new:
        wishes.wish(request, con, user)
    return len(new)


@router.post("/artists/{aid}/releases/{rid}/get", response_model=None)
def get_release(request: Request, con: DB, aid: str, rid: str) -> Response:
    if not aid.isdigit() or (release := _release(con, aid, rid)) is None:
        raise HTTPException(404, "No such release of theirs.")
    get_all(request, con, release, _shown(request, con, aid, rid, release)["rows"])
    return back(f"/artists/{aid}/releases/{quote(rid)}", ok="The songs are on their way.")


@router.get("/artists/{aid}/releases/{rid}", response_class=HTMLResponse)
def release_page(request: Request, con: DB, aid: str, rid: str) -> HTMLResponse:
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
    """As held.choose on the list's page."""
    key = artists.key_of(aid)
    held._list(request, con, key)
    if choice not in held.CHOICES or (release := _release(con, aid, rid)) is None:
        raise HTTPException(400, "Unknown choice.")
    takes.choose(con, key, held._of_list(con, key, songs), held.CHOICES[choice], request.state.user.id)
    taken, kept_out = takes.apply(con, key)
    held._after(request, con, key, taken, kept_out)
    cache.clear()
    if not request.headers.get("hx-request"):
        return back(f"/artists/{aid}/releases/{quote(rid)}", ok="Saved.")
    release = _release(con, aid, rid) or release
    return page(request, "_release_songs.html", **_shown(request, con, aid, rid, release))
