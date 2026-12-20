"""Songs from elsewhere (YouTube; SoundCloud later) on Spotify: the track that plays each one here, so
Mitschnitt can record it (library/recording). A link is found by the song's names and length as its list is read
(jobs/lists._on_spotify: names), or by its ISRC (isrc), and checked against the market (refresh)."""

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Any

from echolot.library import artists as followed
from echolot.services import spotify

AGAIN = timedelta(days=30)  # a song no release of which plays here is looked for again after this
BATCH = 50  # tracks per request
SEARCHES = 200  # ISRC searches per refresh
COLUMNS = "song_key, track_id, plays, how, found, checked"
ISRC = "coalesce(nullif(s.isrc, ''), json_extract(k.plays, '$.isrc'), '')"  # the song's, else its last track's
# a song only followed artists have is looked for once Soulseek did not find it (they bring hundreds at once)
_TRIED = "s.key IN (SELECT song_key FROM attempts WHERE tries > 0)"
SEARCHED_FIRST = f"(NOT {followed.only_artists()} OR (s.file IS NULL AND {_TRIED}))"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def names(track: dict[str, Any]) -> dict[str, Any]:
    """A Spotify track's names as its player shows them (artist, artists, title, album, length s, isrc)."""
    artists = [a["name"] for a in track.get("artists") or [] if a.get("name")]
    album = (track.get("album") or {}).get("name") or ""
    isrc = ((track.get("external_ids") or {}).get("isrc") or "").upper()
    out = {"artist": artists[0] if artists else "", "artists": artists, "title": track.get("name") or ""}
    return out | {"album": album, "length": (track.get("duration_ms") or 0) / 1000, "isrc": isrc}


def keep(con: sqlite3.Connection, key: str, track: dict[str, Any] | None, how: str, checked: bool = False) -> None:
    """Note the track that plays a song (None: none does; the names known stay). `checked`: asked in the
    market (else refresh asks)."""
    old = con.execute("SELECT plays FROM spotify_links WHERE song_key = ?", (key,)).fetchone()
    plays = json.dumps(names(track)) if track else (old["plays"] if old else None)
    row = (key, track["id"] if track else None, plays, how, _now(), _now() if checked else None)
    with con:
        con.execute(f"INSERT OR REPLACE INTO spotify_links ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)", row)


def linked(con: sqlite3.Connection) -> set[str]:
    """The keys of the songs from elsewhere a track plays here."""
    return {r[0] for r in con.execute("SELECT song_key FROM spotify_links WHERE track_id IS NOT NULL")}


def get(con: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    """A song's link where a track plays it here: track_id, how and the names (names())."""
    row = con.execute("SELECT * FROM spotify_links WHERE song_key = ? AND track_id IS NOT NULL", (key,)).fetchone()
    if row is None:
        return None
    return {"track_id": row["track_id"], "how": row["how"], **json.loads(row["plays"] or "{}")}


def refresh(
    con: sqlite3.Connection, sp: spotify.Spotify, market: str, stop: threading.Event | None = None, every: bool = False
) -> int:
    """Ask Spotify about the links not asked yet (`every`: all of them, the daily check): one Spotify relinks
    takes the relink's track and names, one that no longer plays here a release of its ISRC that does (or none).
    Then the songs from elsewhere in the lists that have an ISRC and no link (or none for AGAIN): a release of it
    that plays here. How many songs have a track that plays here now that had none (or one not asked yet)."""
    where = "" if every else "WHERE checked IS NULL AND track_id IS NOT NULL"
    rows = con.execute(f"SELECT song_key, track_id, plays, how, checked FROM spotify_links {where}").fetchall()
    rows = [r for r in rows if r["track_id"]]
    gained = 0
    for n in range(0, len(rows), BATCH):
        if stop is not None and stop.is_set():
            return gained
        part = rows[n : n + BATCH]
        ids = ",".join(r["track_id"] for r in part)
        tracks = sp.get(f"/tracks?ids={ids}&market={market}").get("tracks") or []
        for r, t in zip(part, tracks, strict=False):
            if not t or t.get("is_playable") is False:  # another release of its ISRC, or none
                isrc = json.loads(r["plays"] or "{}").get("isrc")
                t = sp.by_isrc(isrc, market) if isrc else None
            keep(con, r["song_key"], t, r["how"], checked=t is not None)  # (a relink: its own id and names)
            gained += t is not None and r["checked"] is None
    due = (datetime.now() - AGAIN).isoformat(timespec="seconds")
    sql = (
        f"SELECT s.key, {ISRC} AS isrc, k.how FROM wanted s LEFT JOIN spotify_links k ON k.song_key = s.key "
        f"WHERE s.key NOT LIKE 'spotify:%' AND {ISRC} != '' AND {SEARCHED_FIRST} "
        "AND (k.song_key IS NULL OR (k.track_id IS NULL AND k.found < ?)) LIMIT ?"
    )
    for r in con.execute(sql, (due, SEARCHES)).fetchall():
        if stop is not None and stop.is_set():
            break
        found = sp.by_isrc(r["isrc"], market)
        keep(con, r["key"], found, r["how"] or "isrc", checked=found is not None)
        gained += found is not None
    return gained
