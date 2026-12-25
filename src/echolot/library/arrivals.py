"""What a song just filed gets: cover, artist picture, tags, its file and its lyrics."""

import logging
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING

from echolot.library import audio, catalog, covers, filing, lyrics, rules, tagging
from echolot.library.filing import Want
from echolot.services import deezer, spotify
from echolot.services import soundcloud as sc_api

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)


def finish(run: "Run", con: sqlite3.Connection, dest: Path, want: Want, cover: Path | None = None) -> None:
    """Failures only cost the tags, pictures or lyrics (the lyrics job asks again)."""
    rel = dest.relative_to(run.paths.tracks).as_posix()
    pictures(run, con, dest, want, cover)
    with filing.LOCK:
        try:
            if tags := tagging.for_file(con, rel, dest, want.key):
                tagging.write(dest, tags)
        except Exception as e:
            log.warning("tags of %s not written: %s", dest.name, e)
        audio.write_tags(dest, album_if_empty=want.title)
    try:
        catalog.match_song(con, want.key)  # first: the lyrics look-up finds the song by its file
        lyrics.arrived(con, run.paths, rel)
    except sqlite3.Error as e:
        log.warning("lyrics of %s not looked up: %s", dest.name, e)


def pictures(run: "Run", con: sqlite3.Connection, dest: Path, want: Want, cover: Path | None) -> None:
    """Embeds the song's cover (`cover`: a SoundCloud download's artwork) and saves the artist picture. Never for
    an unreleased song. While Spotify asks to wait, only covers found without it, left for the covers job to redo."""
    if want.key.startswith(f"{catalog.LOCAL}:"):
        return
    finder: covers.Covers | None = None
    resting, rel, done = spotify.resting_until(con) > time.time(), dest.relative_to(run.paths.tracks).as_posix(), False
    try:
        song = tagging.lead(con, rel, want.key)
        given = cover.read_bytes() if cover and cover.is_file() else None
        finder = covers.Covers(con, run, resting) if song and given is None else None
        jpg = given or (finder.of(song) if finder else None)
        kept = jpg and covers.keeps(audio.picture(dest), jpg)  # keeps: the uploader's is the same picture, larger
        with filing.LOCK:
            done = bool(jpg and (kept or audio.embed_cover(dest, jpg, replace=True))) and not (resting and finder)
    except (spotify.SpotifyError, sc_api.SoundCloudError, deezer.DeezerError, OSError) as e:
        log.info("cover of %s: %s", dest.name, e)
    if data := getattr(run, "data", None):
        (covers.note_done if done else covers.forget_done)(data, rel)
    if cover and not want.key.startswith("spotify:"):
        return
    picture = dest.parent / "artist.jpg"
    if picture.exists() or resting:
        return
    try:
        sp = spotify.Spotify(con, run.vault)
        if want.key.startswith("spotify:"):
            sid = want.key.removeprefix("spotify:")
            track = finder.track(sid) if finder and finder.sp else sp.track(sid)
            artists = (track or {}).get("artists") or []  # the folder is the track's first artist
        else:  # found by names: the folder's artist may be a collaboration's second
            track = sp.find_track(want.artist, want.title)
            own = rules.artist_key(want.artist)
            artists = [a for a in (track or {}).get("artists") or [] if rules.artist_key(a.get("name") or "") == own]
        if not track or not artists:
            return
        artist_id = (artists[0] or {}).get("id")
        if artist_id and (url := sp.artist_image(artist_id)):
            picture.write_bytes(covers.download(url))
    except (spotify.SpotifyError, OSError) as e:
        log.info("pictures for %s: %s", dest.name, e)
