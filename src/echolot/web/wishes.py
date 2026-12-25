"""Wished songs: Download on Search, or a heart in a player.

A shown result is kept (discover_songs, id "ex-<hash>"); a wish is a row in discover_likes. A user's wishes are the
list "Downloads": in the library, on no playlist. Artists are those Deezer credits, never a name split."""

import hashlib
import json
import logging
import sqlite3
from datetime import timedelta
from typing import Any

from fastapi import Request

from echolot import db
from echolot.jobs import lists
from echolot.library import credits, discover
from echolot.services import catalogs, deezer
from echolot.settings import auth

log = logging.getLogger(__name__)
PREFIX = "ex-"
KEEP_DAYS = 30  # days a result not wished is kept


def record(r: discover.Result) -> dict[str, Any]:
    hits = [{"source": h.source, "url": h.url, "preview": h.preview, "seconds": h.seconds} for h in r.sources]
    return {
        "artist": r.artist,
        "title": r.title,
        "seconds": r.seconds,
        "album": r.album,
        "year": r.year,
        "cover": r.cover,
        "hits": hits,
    }


def sid_of(r: discover.Result) -> str:
    """From the first source's page and the best hit's names: a kept song keeps its id."""
    first = r.sources[0] if r.sources else None
    seed = f"{first and first.source}|{first and first.url}|{r.best.artist}|{r.title}"
    return PREFIX + hashlib.sha256(seed.encode()).hexdigest()[:20]


def state(con: sqlite3.Connection, user: auth.User | None, sid: str) -> str:
    if (
        not user
        or not con.execute("SELECT 1 FROM discover_likes WHERE user_id = ? AND song_id = ?", (user.id, sid)).fetchone()
    ):
        return "new"
    row = con.execute("SELECT file FROM songs WHERE key = ?", (song_key(sid),)).fetchone()
    return "here" if row and row[0] else "wished"


def song_key(sid: str) -> str:
    return "discover:" + sid.removeprefix(PREFIX)


def song(con: sqlite3.Connection, sid: str) -> dict[str, Any] | None:
    row = con.execute("SELECT data FROM discover_songs WHERE id = ?", (sid,)).fetchone()
    return json.loads(row[0]) if row else None


def likes(con: sqlite3.Connection, user: auth.User | None) -> dict[str, str]:
    """id -> when"""
    if not user:
        return {}
    rows = con.execute("SELECT song_id, liked FROM discover_likes WHERE user_id = ? AND hearted", (user.id,))
    return dict(rows.fetchall())


def like(
    con: sqlite3.Connection,
    user: auth.User,
    sid: str,
    song: dict[str, Any],
    liked: bool,
    where: str = "in a player",
    heart: bool = False,
) -> None:
    """A first wish asks Deezer for ISRC and artists. Removing a heart leaves a song wished without it."""
    track = credits.deezer_track(song)
    if liked and ("isrc" not in song or song.get("deezer_asked") != track):
        song["isrc"] = song.get("isrc") or ""
        try:
            found = catalogs.track(track) if track else {}
            song["isrc"] = song["isrc"] or found.get("isrc") or ""
            song |= {"deezer_asked": track} | ({"credits": names} if (names := deezer.credited(found)) else {})
        except catalogs.CatalogError as e:  # library/credits asks again
            log.info("Deezer's ISRC and artists of %s – %s: %s", song["artist"], song["title"], e)
        con.execute("UPDATE discover_songs SET data = ? WHERE id = ?", (json.dumps(song), sid))
    mine = "user_id = ? AND song_id = ?"
    if liked:
        both = "ON CONFLICT DO UPDATE SET hearted = 2 WHERE (hearted = 1) != excluded.hearted"
        row = (user.id, sid, db.now(), int(heart))
        con.execute(f"INSERT INTO discover_likes (user_id, song_id, liked, hearted) VALUES (?, ?, ?, ?) {both}", row)
    else:
        kept = "AND hearted = 1" if heart else ""
        con.execute(f"DELETE FROM discover_likes WHERE {mine} {kept}", (user.id, sid))
        con.execute(f"UPDATE discover_likes SET hearted = 0 WHERE {mine}", (user.id, sid))
    con.commit()
    log.info(
        "%s %s %s – %s (Discover, %s)",
        user.name,
        "wished" if liked else "unwished",
        song["artist"],
        song["title"],
        where,
    )


def wish(request: Request, con: sqlite3.Connection, user: auth.User) -> None:
    store(con, user)
    for job in ("search_new", "library"):
        request.app.state.worker.trigger(job)


def store(con: sqlite3.Connection, user: auth.User) -> None:
    rows = con.execute(
        "SELECT s.id, s.data, l.liked, so.artist, so.file IS NOT NULL AND so.artists IS NULL AS held "
        "FROM discover_likes l JOIN discover_songs s ON s.id = l.song_id "
        "LEFT JOIN songs so ON so.key = 'discover:' || substr(s.id, 4) WHERE l.user_id = ? ORDER BY l.liked DESC, s.id",
        (user.id,),
    )
    songs = []
    for sid, data, liked, artist, held in rows:
        d = json.loads(data)
        pages = [h["url"] for h in sorted(d["hits"], key=lambda h: h["source"] != "soundcloud") if h["url"]]
        # a song with a file keeps its name until credits.name made sure it is found by its artists
        names, credited = {"artist": artist} if held else {}, None if held else d.get("credits")
        if credited:
            names = {"artist": credited[0], "artists": json.dumps(credited)}
        songs.append((song_key(sid), {**d, "url": pages[0] if pages else "", "liked": liked, **names}))
    lists.store_wished(con, user.id, songs)


def keep(con: sqlite3.Connection, r: discover.Result, now: str, isrc: str | None = None) -> tuple[str, dict[str, Any]]:
    """No commit. (id, record) with ISRC when known and what was asked before."""
    song, sid = record(r) | ({"isrc": isrc} if isrc is not None else {}), sid_of(r)
    kept = con.execute(
        "INSERT INTO discover_songs (id, data, seen) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
        "data = json_patch(discover_songs.data, excluded.data), seen = excluded.seen RETURNING data",
        (sid, json.dumps(song), now),
    ).fetchone()
    return sid, json.loads(kept[0])  # with what was asked before


def of_release(con: sqlite3.Connection, sid: str, release: dict[str, Any], song: dict[str, Any], tracks: int) -> None:
    """No commit. Downloaded, its file gets that release's tags and cover, so an album stays together."""
    about = {k: release.get(k) for k in ("id", "title", "released", "cover")}
    about |= {"track": song.get("position"), "disc": song.get("disc"), "tracks": release.get("tracks") or tracks}
    patch = json.dumps({"release": about})
    con.execute("UPDATE discover_songs SET data = json_patch(data, ?) WHERE id = ?", (patch, sid))


def forget_old(con: sqlite3.Connection) -> None:
    """No commit."""
    old = db.now(-timedelta(days=KEEP_DAYS))
    con.execute("DELETE FROM discover_songs WHERE seen < ? AND id NOT IN (SELECT song_id FROM discover_likes)", (old,))
