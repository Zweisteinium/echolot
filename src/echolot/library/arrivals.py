"""What a song just filed gets: its cover and the artist picture, its tags, its file at once, and its lyrics beside
(finish). For every way a file comes in: the searches, the lists' downloads, uploads and Review's decisions."""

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
    """A song just filed gets its cover and the artist picture, then its tags (tagging.for_file, of the release
    its cover is of; an empty album: the title, as a single), then the song has its file at once (the pages show it
    in the library, the player plays it) and its lyrics are looked up beside (lyrics.arrived). Failures only
    cost the tags, the pictures or the lyrics (the lyrics job asks again)."""
    rel = dest.relative_to(run.paths.tracks).as_posix()
    pictures(run, con, dest, want, cover)
    with filing.LOCK:  # (File tags, lyrics and covers write the library's files too)
        try:
            if tags := tagging.for_file(con, rel, dest, want.key):
                tagging.write(dest, tags)
        except Exception as e:
            log.warning("tags of %s not written: %s", dest.name, e)
        audio.write_tags(dest, album_if_empty=want.title)
    try:
        catalog.match_song(con, want.key)  # (first: the lyrics' look-up finds the song by its file)
        lyrics.arrived(con, run.paths, rel)
    except sqlite3.Error as e:
        log.warning("lyrics of %s not looked up: %s", dest.name, e)


def pictures(run: "Run", con: sqlite3.Connection, dest: Path, want: Want, cover: Path | None) -> None:
    """The song's cover in place of the uploader's (`cover`: a SoundCloud download's artwork, else
    covers.Covers), noted done for the covers job, and the artist picture from Spotify (its artist from the
    track the cover's search found, else asked). Never for an unreleased song (library/unreleased). While
    Spotify asks to wait, a cover found without it (its own release found before or on Deezer, the picture
    Search showed, the SoundCloud artwork, the video's), not noted done, and no artist picture: the covers job
    and the artist's next song do the rest."""
    if want.key.startswith(f"{catalog.LOCAL}:"):
        return
    finder: covers.Covers | None = None
    resting, rel, done = spotify.resting_until(con) > time.time(), dest.relative_to(run.paths.tracks).as_posix(), False
    try:
        song = tagging.lead(con, rel, want.key)
        given = cover.read_bytes() if cover and cover.is_file() else None
        finder = covers.Covers(con, run, resting) if song and given is None else None
        jpg = given or (finder.of(song) if finder else None)
        kept = jpg and covers.keeps(audio.picture(dest), jpg)  # the uploader's is the song's, larger
        with filing.LOCK:
            done = bool(jpg and (kept or audio.embed_cover(dest, jpg, replace=True))) and not (resting and finder)
    except (spotify.SpotifyError, sc_api.SoundCloudError, deezer.DeezerError, OSError) as e:
        log.info("cover of %s: %s", dest.name, e)
    if data := getattr(run, "data", None):  # (the covers job does it, also in place of a file done at its path)
        (covers.note_done if done else covers.forget_done)(data, rel)
    if cover and not want.key.startswith("spotify:"):
        return  # a SoundCloud download: its uploader's name is no Spotify artist to look up
    picture = dest.parent / "artist.jpg"
    if picture.exists() or resting:
        return  # the artist's folder has its picture, or Spotify asks to wait
    try:
        sp = spotify.Spotify(con, run.vault)
        if want.key.startswith("spotify:"):
            sid = want.key.removeprefix("spotify:")
            track = finder.track(sid) if finder and finder.sp else sp.track(sid)
            artists = (track or {}).get("artists") or []  # the song's own track: its first artist is the folder's
        else:  # a track found by the names: the folder's artist may be a collaboration's second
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
