"""The Deezer playlists job: the followed playlists that changed, through Deezer's public API."""

import datetime
import json
import sqlite3
from typing import TYPE_CHECKING

from echolot.jobs.lists import read_lists, store, store_song, unchanged
from echolot.services import deezer as deezer_api
from echolot.settings import sources
from echolot.settings.sources import Source

if TYPE_CHECKING:
    from echolot.jobs.worker import Run


def run(run: "Run") -> str:
    """Read the followed Deezer playlists (public, no account): one whose checksum changed is read again
    (_fetch_deezer_list). Its songs come with their ISRC: searched like Spotify's, and recorded through the
    release that plays on Spotify."""
    return read_lists(run, "deezer", deezer_api.DeezerError, lambda con, sp, s: _fetch_deezer_list(con, s))


def _fetch_deezer_list(con: sqlite3.Connection, s: Source) -> bool:
    """Read one list if it changed (its checksum): its songs in order, with when each came into it. True if
    it was read."""
    pid = deezer_api.playlist_id(s.url) or ""
    meta = deezer_api.playlist(pid)
    profile = sources.deezer_profile(con, s.user_id) if s.user_id is not None else None
    title = deezer_api.title(meta, profile["id"] if profile else None)
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    if row and row["fetched"] and meta["checksum"] and row["snapshot"] == meta["checksum"]:  # unchanged
        with con:
            unchanged(con, s.key, s.title or title, meta["image"])
        return False
    songs = deezer_api.tracks(pid)
    if not songs and meta["songs"]:
        raise deezer_api.DeezerError("no songs listed although it has some")
    with con:
        for t in songs:
            names = {k: t[k] for k in ("artist", "title", "album", "length", "isrc", "url")}
            store_song(con, f"deezer:{t['id']}", "deezer", **names, artists=json.dumps([t["artist"]]))
    added = {f"deezer:{t['id']}": _epoch(t["added"]) for t in songs}
    keys = list(dict.fromkeys(f"deezer:{t['id']}" for t in songs))
    store(con, s, keys, title, meta["image"], meta["checksum"], meta["owner"] or None, added)
    return True


def _epoch(when: int | None) -> str | None:
    """A Unix time as the ISO 8601 _utc reads."""
    return datetime.datetime.fromtimestamp(when, datetime.UTC).isoformat() if when else None
