"""The artists of a song got through Search (service discover). Search keeps the names one catalogue shows, and
Apple Music joins all of a song's artists in one ("A & B"). The artists come from a platform that lists them one by
one, never from splitting a name (a duo like "Above & Beyond" is one artist): Deezer's page of the song (asked as
it is wished: web/wishes.like), else Spotify's track that plays it (spotify_links), else MusicBrainz's recordings
of its ISRC. The song is then named as a Spotify song is (artist: the first, artists: all of them), and its file is
tagged anew (tagging.for_file, under the File tags setting). A file keeps its name and folder.

fill runs in each Library upkeep. Each source is asked once per song (noted in its discover_songs record), at most
DEEZER and MUSICBRAINZ requests a run; Spotify's names are in the database."""

import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from echolot.library import catalog, filing, tagging
from echolot.services import deezer, musicbrainz

log = logging.getLogger(__name__)
DEEZER = 20  # Deezer requests a run (deezer.GAP apart: some 3 s)
MUSICBRAINZ = 3  # MusicBrainz requests a run (musicbrainz.PAUSE apart: some 4 s)
# a Search song without its artists, its kept record (wishes.song_key: "discover:<hash>" is "ex-<hash>") and its
# Spotify track's names
_TODO = (
    "SELECT s.key, s.isrc, d.data, l.plays FROM songs s LEFT JOIN discover_songs d ON d.id = 'ex-' || substr(s.key, 10) "
    "LEFT JOIN spotify_links l ON l.song_key = s.key WHERE s.service = 'discover' AND s.artists IS NULL ORDER BY s.key"
)


class _Spent(Exception):
    """A source can't be asked again in this run (its requests used up, or it did not answer)."""


def deezer_track(song: dict[str, Any]) -> str:
    """The id of a kept song's page on Deezer; "" when Deezer did not find it."""
    url = next((h["url"] for h in song["hits"] if h["source"] == "deezer"), "")
    track = (url or "").rstrip("/").rsplit("/", 1)[-1]
    return track if track.isdigit() else ""


def fill(con: sqlite3.Connection, tracks: Path, backups: Path) -> str:
    """Give the Search songs without their artists those a source credits; what it did, for the upkeep's line."""
    asks, filled, retagged, cat = {"deezer": DEEZER, "musicbrainz": MUSICBRAINZ}, 0, 0, None
    for key, isrc, data, plays in con.execute(_TODO).fetchall():
        song = json.loads(data) if data else None
        before = json.dumps(song)
        names = _credits(song, plays, isrc or (song or {}).get("isrc") or "", asks)
        if song is not None and json.dumps(song) != before:
            with con:
                con.execute("UPDATE discover_songs SET data = ? WHERE id = ?", (json.dumps(song), "ex-" + key[9:]))
        if not names:
            continue
        cat = cat or catalog.Catalog.from_db(con, theirs=True)
        if (rel := name(con, cat, key, names)) is None:
            continue
        filled += 1
        retagged += bool(rel) and retag(con, tracks, backups, rel)
    done = [f"{filled} Search song{'s' * (filled != 1)} named as credited"] if filled else []
    return ", ".join(done + ([f"{retagged} file{'s' * (retagged != 1)} retagged"] if retagged else []))


def _credits(song: dict[str, Any] | None, plays: str | None, isrc: str, asks: dict[str, int]) -> list[str]:
    """The artists the first source that knows them credits (noted in `song`, the kept record); [] while a source
    before them waits for the next run, and when none knows them."""
    try:
        if song is not None and not song.get("credits"):
            _ask_deezer(song, asks)
        if song is not None and song.get("credits"):
            return song["credits"]
        spotify = json.loads(plays or "{}").get("artists") or []
        if spotify and all(re.search(r"\w", n) for n in spotify):  # (not Spotify's "." for a name it withholds)
            if song is not None:
                song["credits"] = spotify
            return spotify
        if isrc and song is not None and not song.get("mb_asked"):
            _ask_musicbrainz(song, isrc, asks)
        return (song or {}).get("credits") or []
    except _Spent:
        return []


def _ask_deezer(song: dict[str, Any], asks: dict[str, int]) -> None:
    track = deezer_track(song)
    if not track or song.get("deezer_asked") == track:
        return
    if not asks["deezer"]:
        raise _Spent
    asks["deezer"] -= 1
    try:
        names = deezer.track(track)["names"]
    except deezer.NoData:  # (the page is gone)
        names = []
    except deezer.DeezerError as e:
        log.info("Deezer's artists of %s – %s: %s", song["artist"], song["title"], e)
        asks["deezer"] = 0
        raise _Spent from e
    song |= {"deezer_asked": track} | ({"credits": names} if names else {})


def _ask_musicbrainz(song: dict[str, Any], isrc: str, asks: dict[str, int]) -> None:
    if not asks["musicbrainz"]:
        raise _Spent
    asks["musicbrainz"] -= 1
    try:
        names = musicbrainz.credits_of(isrc)
    except musicbrainz.MusicBrainzError as e:
        log.info("MusicBrainz's artists of %s: %s", isrc, e)
        asks["musicbrainz"] = 0
        raise _Spent from e
    song |= {"mb_asked": True} | ({"credits": names} if names else {})


def name(con: sqlite3.Connection, cat: catalog.Catalog, key: str, names: list[str]) -> str | None:
    """Name a song by the artists credited (no commit needed): its file ("" without one), or None when it is left as
    it is because its file would no longer be found by those names (catalog.best: it would be searched again)."""
    song = con.execute(f"SELECT {catalog.MATCHED} FROM songs WHERE key = ?", (key,)).fetchone()
    named = dict(song) | {"artist": names[0], "artists": json.dumps(names)}
    if song["file"] and catalog.best(cat, named) != song["file"]:
        log.info("%s kept its names: %s would not find its file %s", key, ", ".join(names), song["file"])
        return None
    with con:
        sql = "UPDATE songs SET artist = ?, artists = ?, artist_alias = CASE WHEN artist = ? THEN artist_alias END"
        con.execute(f"{sql} WHERE key = ?", (names[0], named["artists"], names[0], key))
    return song["file"] or ""


def retag(con: sqlite3.Connection, tracks: Path, backups: Path, rel: str) -> bool:
    """A file's tags of its songs as they are now (tagging.for_file, under the File tags setting), the old ones kept
    in backups/credits.jsonl first; not a file whose tags name another song (as covers._retag)."""
    path = tracks / rel
    if not path.is_file() or not tagging.supported(path):
        return False
    with filing.LOCK:
        if (tags := tagging.for_file(con, rel, path)) is None:
            return False
        now = tagging.read(path)
        if (not now["download"] and tagging.names_another(now["title"], tags)) or not tagging.differs(path, tags):
            return False
        backups.mkdir(parents=True, exist_ok=True)
        with (backups / "credits.jsonl").open("a", encoding="utf-8") as f:
            f.write(tagging.backup_line(rel, path) + "\n")
        tagging.write(path, tags)
    return True
