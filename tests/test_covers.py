"""Covers from your lists (library/covers, jobs/covers, audio.picture and embed_cover): the song's cover replaces the
uploader's, the old one is backed up, and a run goes on where the last one stopped."""

import datetime
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import covers as job
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import audio, catalog, covers, tagging
from echolot.library.arrivals import finish, pictures
from echolot.settings.vault import Vault

AUDIO = Path(__file__).parent / "fixtures" / "audio"
UPLOADER, SONG = b"\xff\xd8\xff\xe0uploader's compilation", b"\xff\xd8\xff\xe0the album on Spotify"


@pytest.fixture(autouse=True)
def deezer_knows(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    """What Deezer has of each ISRC (deezer.by_isrc): nothing, unless a test puts it here."""
    known: dict[str, dict] = {}
    monkeypatch.setattr(covers.deezer, "by_isrc", known.get)
    return known


@pytest.mark.parametrize("ext", ["flac", "mp3", "m4a", "opus"])
def test_a_cover_is_replaced_only_when_asked(tmp_path: Path, ext: str) -> None:
    p = tmp_path / f"song.{ext}"
    shutil.copy(AUDIO / f"silence.{ext}", p)
    assert audio.picture(p) is None and audio.embed_cover(p, UPLOADER)
    assert not audio.embed_cover(p, SONG) and audio.picture(p) == UPLOADER  # one there: kept
    assert audio.embed_cover(p, SONG, replace=True) and audio.picture(p) == SONG  # replaced, not added


def test_the_covers_run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    lib = settings.library_dir
    for fake in [p for p in lib.rglob("*.*") if p.suffix != ".flac"]:  # the conftest's files that are no audio
        fake.unlink()
    for name, cover in (("First Song", UPLOADER), ("Second Song", None)):
        artist = "Artist A" if name == "First Song" else "Artist B"
        p = lib / artist / f"{artist} - {name}.flac"
        p.parent.mkdir(exist_ok=True)
        shutil.copy(AUDIO / "silence.flac", p)
        if cover:
            audio.embed_cover(p, cover)
        os.utime(p, (time.time() - 3600, time.time() - 3600))  # filed an hour ago
    con = db.connect(settings.db_path)
    catalog.scan(con, lib)
    with con:  # the songs' lengths (the silent files are a second long)
        con.execute("UPDATE files SET duration = 200 WHERE path LIKE 'Artist A/%'")
        con.execute("UPDATE files SET duration = 300 WHERE path LIKE 'Artist B/%'")
    catalog.match_songs(con)
    con.close()
    asked = []

    def of(self, song) -> bytes:  # s1's own release is a single
        asked.append(song["key"])
        if song["key"] == "spotify:s1":
            covers.store(self.con, "spotify:s1", _release("single", "2015-01-20", "First Single"), "isrc")
        return SONG

    monkeypatch.setattr(covers.Covers, "of", of)
    message = job.run(run)
    first = lib / "Artist A" / "Artist A - First Song.flac"
    assert audio.picture(first) == SONG and audio.picture(lib / "Artist B" / "Artist B - Second Song.flac") == SONG
    assert (
        settings.data_dir / "cover-backups" / "Artist A" / "Artist A - First Song.flac.jpg"
    ).read_bytes() == UPLOADER
    assert message.startswith("2 replaced") and sorted(asked) == ["spotify:s1", "spotify:s2"]
    assert "retagged" in message and tagging.read(first)["album"] == "First Single"  # its tags: the single's
    assert "First Song" in (settings.data_dir / "cover-backups" / "tags.jsonl").read_text()  # the old ones kept
    asked.clear()
    assert job.run(run) == "nothing to do" and asked == []  # done files are not asked again
    for f in lib.rglob("*.flac"):  # covered an hour ago
        os.utime(f, (time.time() - 3600, time.time() - 3600))
    run_all = Run(BY_NAME["covers_all"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run_all.stop = threading.Event()
    assert job.run_all(run_all) == "2 right already" and len(asked) == 2  # Replace all: every file again
    asked.clear()
    assert job.run(run) == "nothing to do" and asked == []  # and noted done again
    run_all.budget = 0  # (goes on after a crash, which left no list of the songs handled)
    assert job.run_all(run_all) == "nothing to do" and asked == []


def test_a_spotify_wait_ends_the_run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spotify asked to wait (429): the run ends at the first file and says until when. No file counts as failed, and
    all of them come again in the next run."""
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    lib = settings.library_dir
    for fake in [p for p in lib.rglob("*.*") if p.suffix != ".flac"]:
        fake.unlink()
    for artist, name in (("Artist A", "First Song"), ("Artist B", "Second Song")):
        p = lib / artist / f"{artist} - {name}.flac"
        p.parent.mkdir(exist_ok=True)
        shutil.copy(AUDIO / "silence.flac", p)
        os.utime(p, (time.time() - 3600, time.time() - 3600))
    con = db.connect(settings.db_path)
    catalog.scan(con, lib)
    with con:
        con.execute("UPDATE files SET duration = 200 WHERE path LIKE 'Artist A/%'")
        con.execute("UPDATE files SET duration = 300 WHERE path LIKE 'Artist B/%'")
    catalog.match_songs(con)
    con.close()
    asked = []

    def resting(self, song) -> bytes:
        asked.append(song["key"])
        raise spotify.SpotifyResting(time.time() + 3600)

    monkeypatch.setattr(covers.Covers, "of", resting)
    message = job.run(run)
    assert message.startswith("Spotify asked to wait until") and "failed" not in message and len(asked) == 1
    monkeypatch.setattr(covers.Covers, "of", lambda self, song: SONG)
    assert job.run(run).startswith("2 replaced")  # (none was noted done)
    for f in lib.rglob("*.flac"):
        os.utime(f, (time.time() - 3600, time.time() - 3600))
    monkeypatch.setattr(covers.Covers, "of", resting)
    run_all = Run(BY_NAME["covers_all"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run_all.stop = threading.Event()
    assert "Spotify asked to wait until" in job.run_all(run_all)


def test_a_file_filed_with_its_cover_is_noted_done(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A song filed gets its cover (arrivals.pictures) and is noted done: Add missing does not ask for it again."""
    from echolot.library.filing import Want
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    p = settings.library_dir / "Artist N" / "Artist N - New Song.flac"
    p.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    monkeypatch.setattr(covers.Covers, "__init__", lambda self, con, run, resting=False: None)
    monkeypatch.setattr(covers.Covers, "of", lambda self, song: SONG)
    monkeypatch.setattr(tagging, "lead", lambda con, rel, key=None: {"key": "spotify:n1"})
    monkeypatch.setattr(spotify, "Spotify", lambda con, vault: (_ for _ in ()).throw(spotify.SpotifyError("off")))
    con = db.connect(settings.db_path)
    want = Want("Artist N", "New Song", 200, "spotify:n1")
    pictures(run, con, p, want, None)
    con.close()
    assert audio.picture(p) == SONG
    assert covers.journal(settings.data_dir).read_text().splitlines() == ["Artist N/Artist N - New Song.flac"]


def test_a_track_the_songs_search_found_is_not_asked_again(settings: Settings, monkeypatch) -> None:
    """The cover's searches find the song's own track (here on a compilation only: the list's release is the
    song's): its album and artists come from there, not asked again; a track they did not find is asked."""
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    album = {"id": "a1", "album_type": "compilation", "images": [{"url": "https://i.scdn.co/a1"}]}
    album |= {"artists": [{"name": "Various Artists"}], "release_date": "2015-01-20"}
    hit = {"id": "t1", "name": "First Song", "external_ids": {"isrc": "X1"}, "duration_ms": 200000, "album": album}
    hit["artists"] = [{"id": "ar1", "name": "Artist A"}]
    asked: list[str] = []

    class Sp:
        def search(self, q: str, limit: int) -> list[dict]:
            asked.append(q)
            return [hit]

        def track(self, tid: str) -> dict:
            asked.append(tid)
            return {"id": tid, "album": {"id": "a2", "images": [{"url": "https://i.scdn.co/a2"}]}, "artists": []}

    fetched: list[str] = []
    monkeypatch.setattr(covers, "download", lambda url: fetched.append(url) or SONG)
    monkeypatch.setattr(covers.time, "sleep", lambda s: None)
    con = db.connect(settings.db_path)
    c = covers.Covers(con, run)
    c.sp = Sp()
    song = {"key": "spotify:t1", "isrc": "X1", "artist": "Artist A", "artists": '["Artist A"]', "title": "First Song"}
    song |= {"length": 200, "album": "Hits 2015", "released": "2015"}
    assert c.of(song) == SONG and fetched == ["https://i.scdn.co/a1"]
    assert asked == ["isrc:X1", "track:First Song artist:Artist A"]  # its track not asked
    assert c.track("t1")["artists"][0]["id"] == "ar1" and len(asked) == 2  # (filing's artist picture)
    assert c.track("t9")["album"]["id"] == "a2" and asked[-1] == "t9"
    con.close()


def test_a_youtube_songs_artist_picture_is_its_folders_artists(settings: Settings, monkeypatch) -> None:
    """A song not from Spotify gets the picture of the found track's artist that is its own: Ddark's upload of
    "Shootin Stars" (Aero Chord's, with Ddark) gets Ddark's, not Aero Chord's; a track without its artist none."""
    from echolot.library.filing import Want
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    p = settings.library_dir / "Ddark" / "Ddark - Shootin Stars.flac"
    p.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    found = {"id": "t1", "artists": [{"id": "aero", "name": "Aero Chord"}, {"id": "dd", "name": "DDARK"}]}

    class Sp:
        def __init__(self, con: object = None, vault: object = None) -> None:
            pass

        def find_track(self, artist: str, title: str) -> dict:
            return found

        def artist_image(self, aid: str) -> str:
            return f"https://i.scdn.co/{aid}"

    monkeypatch.setattr(tagging, "lead", lambda con, rel, key=None: None)
    monkeypatch.setattr(spotify, "Spotify", Sp)
    monkeypatch.setattr(covers, "download", lambda url: url.encode())
    con = db.connect(settings.db_path)
    pictures(run, con, p, Want("Ddark", "Shootin Stars", 200, "youtube:v1"), None)
    assert (p.parent / "artist.jpg").read_bytes() == b"https://i.scdn.co/dd"
    (p.parent / "artist.jpg").unlink()
    found["artists"] = found["artists"][:1]
    pictures(run, con, p, Want("Ddark", "Shootin Stars", 200, "youtube:v1"), None)
    con.close()
    assert not (p.parent / "artist.jpg").exists()


def test_filing_asks_for_the_artist_picture_only_when_missing(settings: Settings, monkeypatch) -> None:
    """A song filed asks for its artist's picture only when the folder has none, with the artist of the track
    the cover's search found (that track not asked again)."""
    from echolot.library.filing import Want
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    p = settings.library_dir / "Artist N" / "Artist N - New Song.flac"
    p.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    hit = {"id": "n1", "artists": [{"id": "ar1"}], "album": {"id": "a1"}}
    asked: list[str] = []

    class Sp:
        def __init__(self, con: object = None, vault: object = None) -> None:
            pass

        def track(self, tid: str) -> dict:
            asked.append(f"track {tid}")
            return hit

        def artist_image(self, aid: str) -> str:
            asked.append(f"artist {aid}")
            return "https://i.scdn.co/ar1"

    def of(self, song) -> bytes:
        self.found = {"n1": hit}  # as its search found it
        return SONG

    monkeypatch.setattr(covers.Covers, "__init__", lambda self, con, run, resting=False: setattr(self, "sp", Sp()))
    monkeypatch.setattr(covers.Covers, "of", of)
    monkeypatch.setattr(tagging, "lead", lambda con, rel, key=None: {"key": "spotify:n1"})
    monkeypatch.setattr(spotify, "Spotify", Sp)
    monkeypatch.setattr(covers, "download", lambda url: b"the artist")
    con = db.connect(settings.db_path)
    want = Want("Artist N", "New Song", 200, "spotify:n1")
    pictures(run, con, p, want, None)
    assert asked == ["artist ar1"] and (p.parent / "artist.jpg").read_bytes() == b"the artist"
    pictures(run, con, p, want, None)  # the folder has its picture now: nothing asked
    con.close()
    assert asked == ["artist ar1"] and audio.picture(p) == SONG


@pytest.mark.parametrize(("song", "picture"), [("spotify:n1", UPLOADER), ("discover:abc", SONG)])
def test_a_song_filed_while_spotify_rests_asks_it_nothing(settings: Settings, monkeypatch, song, picture) -> None:
    """While Spotify asks to wait, a song filed asks it for neither cover nor artist picture (nor a log line for
    each). A cover found without it replaces the uploader's: a song got in Search gets the picture Search showed,
    not the compilation's its file came with. The covers job and the artist's next song ask later, also for a
    file in place of one done (a fake FLAC's upgrade at its path)."""
    from echolot.library.filing import Want
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    p = settings.library_dir / "Artist N" / "Artist N - New Song.flac"
    p.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    audio.embed_cover(p, UPLOADER)
    fetched: list[str] = []
    monkeypatch.setattr(tagging, "lead", lambda con, rel, key=None: {"key": song})
    monkeypatch.setattr(covers, "download", lambda url: fetched.append(url) or SONG)
    monkeypatch.setattr(spotify, "Spotify", lambda con, vault: pytest.fail("asked Spotify"))
    monkeypatch.setattr(spotify, "resting_until", lambda con: time.time() + 3600)
    for rel in ("Artist A/Artist A - First Song.mp3", "Artist N/Artist N - New Song.flac"):
        covers.note_done(settings.data_dir, rel)
    con = db.connect(settings.db_path)
    shown = '{"cover": "https://is1-ssl.mzstatic.com/image/thumb/x/cover.jpg/250x250bb.jpg"}'
    with con:
        con.execute("INSERT INTO discover_songs (id, data, seen) VALUES ('ex-abc', ?, 'now')", (shown,))
    pictures(run, con, p, Want("Artist N", "New Song", 200, song), None)
    con.close()
    large = "https://is1-ssl.mzstatic.com/image/thumb/x/cover.jpg/1000x1000bb.jpg"  # (Search's, large)
    assert audio.picture(p) == picture and not (p.parent / "artist.jpg").exists()
    assert fetched == ([] if picture == UPLOADER else [large])
    assert covers.journal(settings.data_dir).read_text().splitlines() == ["Artist A/Artist A - First Song.mp3"]


def test_a_discover_songs_cover(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A song hearted in a player, with no own release on Spotify or Deezer: the picture Discover showed, large,
    before a release of its ISRC Spotify has (one of many, a compilation as likely); that one without it."""
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    con = db.connect(settings.db_path)
    shown = "INSERT INTO discover_songs (id, data, seen) VALUES ('ex-abc', ?, 'now')"
    with con:
        con.execute(shown, ('{"cover": "https://cdn-images.dzcdn.net/images/cover/x/250x250-000000-80-0-0.jpg"}',))
    fetched: list[str] = []
    monkeypatch.setattr(covers, "download", lambda url: fetched.append(url) or SONG)
    c = covers.Covers(con, run)
    c.sp = None  # no Spotify: Discover's picture
    song = {"key": "discover:abc", "isrc": "GB2LD0901580"}
    large = "https://cdn-images.dzcdn.net/images/cover/x/1000x1000-000000-80-0-0.jpg"
    assert c.of(song) == SONG and fetched == [large]

    class Sp:
        def search(self, q: str, limit: int) -> list[dict]:
            return [{"id": "t1"}] if q == "isrc:GB2LD0901580" else []

        def track(self, tid: str) -> dict:
            return {"album": {"id": "a1", "images": [{"url": "https://i.scdn.co/a1"}]}}

    monkeypatch.setattr(covers.time, "sleep", lambda s: None)
    c.sp, c.cache = Sp(), {}
    assert c.of(song) == SONG and fetched[-1] == large
    with con:
        con.execute("UPDATE discover_songs SET data = '{}'")
    c.cache = {}
    assert c.of(song) == SONG and fetched[-1] == "https://i.scdn.co/a1"
    con.close()


PARADISE = {"key": "discover:p1", "artist": "VIZE, Joker Bra & Leony", "title": "Paradise", "artists": None}
PARADISE |= {"album": "Paradise - Single", "isrc": "DEN062004339", "length": 156, "released": None}


def _deezer(kind: str, date: str, name: str, artist: str = "Vize", isrc: str = "DEN062004339") -> dict:
    """A song as deezer.by_isrc gives it, on a release of `kind` (single, ep, album, compile)."""
    album = {"id": 165779722, "title": name, "record_type": kind, "release_date": date, "nb_tracks": 1}
    album |= {"artist": {"name": artist}, "cover_xl": f"https://cdn-images.dzcdn.net/images/cover/{name}/1000x1000.jpg"}
    track = {"id": 1045549862, "title": "Paradise", "isrc": isrc, "duration": 156, "track_position": 1}
    return track | {"disk_number": 1, "contributors": [{"name": "Vize"}, {"name": "Joker Bra"}], "album": album}


def test_a_song_got_in_search_gets_its_singles_cover(settings: Settings, lookups: list[str]) -> None:
    """A song got in Search names its artists as one ("VIZE, Joker Bra & Leony"): each counts, so its single by
    them is its own release, not the compilation Spotify lists first."""
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    bravo = _release("compilation", "2020-10-16", "BRAVO Hits 111", "Various Artists", "DEN062004339", "Paradise")
    single = _release("single", "2020-08-21", "Paradise", "VIZE", "DEN062004339", "Paradise", 156000)
    single["album"]["artists"] = [{"name": "VIZE"}, {"name": "Joker Bra"}, {"name": "Leony"}]
    Sp.isrc = [bravo, single]
    con = db.connect(settings.db_path)
    assert covers.Covers(con, run).of(PARADISE) == SONG and lookups == ["u/Paradise"]
    assert con.execute("SELECT album, how, listed FROM song_releases").fetchone()[:] == ("Paradise", "isrc", None)
    con.close()


def test_the_own_release_on_deezer(settings: Settings, lookups: list[str], deezer_knows, monkeypatch) -> None:
    """Without Spotify (it rests), or when it has only compilations of the song: Deezer's release of its ISRC,
    when that is its artist's single or EP (or album, where Spotify knows none of the ISRC's releases: Deezer
    calls a best-of an album), stored as its own (its file is tagged so). Not a compilation, nor a re-release
    years after the list's, nor the list's own release (Spotify's picture of it then)."""
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO discover_songs (id, data, seen) VALUES ('ex-p1', '{\"cover\": \"s/search\"}', 'now')")
    c = covers.Covers(con, run, resting=True)
    deezer_knows["DEN062004339"] = _deezer("single", "2020-08-21", "Paradise")
    assert c.of(PARADISE) == SONG and lookups == ["https://cdn-images.dzcdn.net/images/cover/Paradise/1000x1000.jpg"]
    row = con.execute("SELECT album_id, album, released, track, tracks, how, listed FROM song_releases").fetchone()
    assert tuple(row) == ("deezer:165779722", "Paradise", "2020-08-21", 1, 1, "deezer", None)
    deezer_knows.clear()  # resting again: the own release found before, Deezer not asked
    assert covers.Covers(con, run, resting=True).of(PARADISE) == SONG and lookups[-1] == lookups[0]
    with con:
        con.execute("DELETE FROM song_releases")
    deezer_knows["DEN062004339"] = _deezer("compile", "2020-10-16", "BRAVO Hits 111", "Various Artists")
    assert covers.Covers(con, run, resting=True).of(PARADISE) == SONG and lookups[-1] == "s/search"
    deezer_knows["DEN062004339"] = _deezer("album", "2020-11-20", "Playlist")  # (Spotify not asked: an album too)
    resting = covers.Covers(con, run, resting=True)
    assert resting.of(PARADISE) == SONG and lookups[-1].endswith("/Playlist/1000x1000.jpg")
    with con:
        con.execute("DELETE FROM song_releases")

    song = SONG_ROW | {"key": "spotify:t1", "isrc": "ISRC1", "album": "Hits", "released": "2016", "length": 200}
    Sp.isrc = [_release("compilation", "2016-01-01", "Hits", "Various Artists")]  # compilations only on Spotify
    listed = {"album": Sp.isrc[0]["album"] | {"id": "listed"}}
    monkeypatch.setattr(Sp, "track", lambda self, sid: listed)
    deezer_knows["ISRC1"] = _deezer("ep", "2015-03-01", "The EP", "Artist A", "ISRC1")
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1].endswith("/The EP/1000x1000.jpg")
    assert con.execute("SELECT album, how, listed FROM song_releases").fetchone()[:] == ("The EP", "deezer", "other")
    deezer_knows["ISRC1"] = _deezer("album", "2015-03-01", "Best Of", "Artist A", "ISRC1")  # a best-of, likely
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/Hits"
    deezer_knows["ISRC1"] = _deezer("single", "2015-03-01", "Hits", "Artist A", "ISRC1")  # the list's, by its name
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/Hits"
    deezer_knows["ISRC1"] = _deezer("single", "2021-10-29", "Anniversary", "Artist A", "ISRC1")  # years later
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/Hits"
    assert con.execute("SELECT count(*) FROM song_releases").fetchone()[0] == 0
    listed["album"] = _release("album", "2023-05-05", "Hits", "Artist A")["album"]  # its artist's own: no Deezer
    deezer_knows["ISRC1"] = _deezer("single", "2015-03-01", "The Single", "Artist A", "ISRC1")
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/Hits"
    con.close()


def test_one_files_trouble_ends_no_covers_run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error the cover step doesn't expect (a cut-off download) fails that file only; the run goes on."""
    import http.client

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    lib = settings.library_dir
    for fake in [p for p in lib.rglob("*.*") if p.suffix != ".flac"]:
        fake.unlink()
    for artist, name in (("Artist A", "First Song"), ("Artist B", "Second Song")):
        p = lib / artist / f"{artist} - {name}.flac"
        p.parent.mkdir(exist_ok=True)
        shutil.copy(AUDIO / "silence.flac", p)
        os.utime(p, (time.time() - 3600, time.time() - 3600))
    con = db.connect(settings.db_path)
    catalog.scan(con, lib)
    with con:
        con.execute("UPDATE files SET duration = 200 WHERE path LIKE 'Artist A/%'")
        con.execute("UPDATE files SET duration = 300 WHERE path LIKE 'Artist B/%'")
    catalog.match_songs(con)
    con.close()

    def of(self, song):
        if song["key"] == "spotify:s1":
            raise http.client.IncompleteRead(b"")
        return SONG

    monkeypatch.setattr(covers.Covers, "of", of)
    message = job.run(run)
    assert "1 replaced" in message and "1 failed" in message
    # a file that is no music at all is done with: nothing is written into it, and it does not come up again
    broken = lib / "Artist A" / "Artist A - First Song.flac"
    broken.write_bytes(bytes(50_000))
    os.utime(broken, (time.time() - 3600, time.time() - 3600))
    monkeypatch.setattr(covers.Covers, "of", lambda self, song: SONG)
    assert "1 unreadable" in job.run(run) and broken.read_bytes() == bytes(50_000)
    assert job.run(run) == job.NOTHING


def _release(
    kind: str,
    date: str,
    name: str,
    artist: str = "Artist A",
    isrc: str = "ISRC1",
    title: str = "Song",
    ms: int = 200000,
) -> dict:
    album = {"id": name, "album_type": kind, "release_date": date, "name": name, "images": [{"url": f"u/{name}"}]}
    album |= {"artists": [{"name": artist}], "total_tracks": 1 if kind == "single" else 12}
    track = {"name": title, "artists": [{"name": artist}], "duration_ms": ms, "track_number": 1, "disc_number": 1}
    return track | {"external_ids": {"isrc": isrc}, "album": album}


SONG_ROW = {"isrc": "isrc1", "artist": "Artist A", "artists": '["Guest"]', "album": "The Album", "title": "Song"}


def name(track: dict | None) -> str | None:
    return track["album"]["name"] if track else None


def test_the_songs_own_release() -> None:
    """A song's cover is its own release's: its single, else its album, by its artists and out with the
    recording; the list's own release when it is one of the kind; none (the list's) for compilations only."""
    song = SONG_ROW | {"length": 200}
    album, single = _release("album", "2015-03-01", "The Album"), _release("single", "2015-01-20", "The Single")
    various = _release("compilation", "2014-12-01", "Hits 2015", "Various Artists")
    assert name(covers.own_release([various, album, single], song)) == "The Single"
    assert name(covers.own_release([various, album], song)) == "The Album"
    late = _release("single", "2021-10-29", "Anniversary Single")  # a re-release years later
    assert name(covers.own_release([album, late], song)) == "The Album"
    deluxe = _release("album", "2014-11-01", "The Album (Deluxe)")
    assert name(covers.own_release([deluxe, album], song)) == "The Album"  # the list's own of the kind
    assert name(covers.own_release([deluxe, album], song | {"album": "Hits 2015"})) == "The Album (Deluxe)"
    soundtrack = _release("album", "2015-02-01", "A Film", "Various Artists")
    assert covers.own_release([various, soundtrack], song) is None  # not by its artists: the list's release
    guest = _release("single", "2015-02-01", "Guest Single", "guest")  # a featured artist's single counts
    assert name(covers.own_release([album, guest], song)) == "Guest Single"
    other = _release("single", "2015-01-01", "Another Recording", isrc="ISRC2")
    assert name(covers.own_release([other, album], song)) == "The Album"  # only its ISRC's
    assert covers.own_release([], song) is None
    big = _release("single", "2015-01-10", "Called A Single") | {}
    big["album"] = big["album"] | {"total_tracks": 10}  # an album Spotify calls a single
    assert name(covers.own_release([big, album], song)) == "The Album"  # the list's of the kind
    later = _release("album", "2016-07-27", "The Album 3+ (Deluxe)")  # the search shows only a later one
    assert covers.own_release([later], song | {"album": "The Album (Savage)", "released": "2015-11-06"}) is None
    assert name(covers.own_release([later], song | {"released": "2017"})) == "The Album 3+ (Deluxe)"


def test_a_song_on_compilations_only_by_its_names() -> None:
    """No own release under its ISRC (a remaster, a compilation's licence): the original by its names, the
    same title without what a release adds and as long (NAMES_LENGTH); not another version or length."""
    song = SONG_ROW | {"title": 'Night Fever - From "Saturday Night Fever" Soundtrack', "length": 213.0}
    assert covers.by_names(song) == "track:Night Fever artist:Artist A"
    assert covers.by_names(song | {"length": 0}) == ""  # nothing to compare
    original = _release("single", "1977-12-01", "Night Fever", isrc="X1", title="Night Fever", ms=211500)
    album = _release("album", "1977-11-15", "Spirits", isrc="X2", title="Night Fever - Remastered 2007", ms=213000)
    remix = _release("single", "1977-12-01", "Remix", isrc="X3", title="Night Fever - Club Remix", ms=213000)
    longer = _release("single", "1977-12-01", "Long", isrc="X4", title="Night Fever", ms=330000)
    other = _release("single", "1977-12-01", "Other", "Someone Else", isrc="X5", title="Night Fever", ms=213000)
    assert name(covers.own_release([album, remix, longer, other, original], song, names=True)) == "Night Fever"
    assert name(covers.own_release([album, remix, longer, other], song, names=True)) == "Spirits"
    assert covers.own_release([remix, longer, other], song, names=True) is None
    duet = _release("single", "1977-12-01", "Duet", isrc="X6", title="Night Fever (with Guest Star)", ms=213000)
    duet["artists"] = [{"name": "Artist A"}, {"name": "Guest Star"}]  # another version, crediting another artist
    assert covers.own_release([duet], song, names=True) is None
    duet["artists"] = [{"name": "Artist A"}]
    assert covers.own_release([duet], song, names=True) is None  # (named in its title only)
    assert covers.own_release([original], song) is None  # by its ISRC: not one of these


class Sp:
    """Spotify for the cover lookups: `isrc` and `names` are what the two searches find."""

    isrc: ClassVar[list[dict]] = []
    names: ClassVar[list[dict]] = []
    asked: ClassVar[list[str]] = []

    def __init__(self, con, vault) -> None:
        pass

    def search(self, q: str, limit: int = 5, market: str = "") -> list[dict]:
        assert limit == covers.RELEASES
        self.asked.append(q)
        return self.isrc if q.startswith("isrc:") else self.names

    def track(self, sid: str) -> dict:
        self.asked.append(f"track {sid}")
        return {"album": {"id": "listed", "images": [{"url": "u/listed"}]}}


@pytest.fixture
def lookups(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The pictures fetched (their addresses); Spotify is Sp."""
    fetched: list[str] = []
    monkeypatch.setattr(covers.spotify, "Spotify", Sp)
    monkeypatch.setattr(Sp, "isrc", [])
    monkeypatch.setattr(Sp, "names", [])
    monkeypatch.setattr(Sp, "asked", [])
    monkeypatch.setattr(covers.sc_api, "any_token", lambda con, vault: None)
    monkeypatch.setattr(covers, "download", lambda url: fetched.append(url) or SONG)
    monkeypatch.setattr(covers.time, "sleep", lambda s: None)
    return fetched


def test_a_spotify_song_gets_its_singles_cover(settings: Settings, lookups: list[str]) -> None:
    """One search of the song's ISRC, its own release stored (song_releases) and its cover fetched once; by its
    names when its ISRC has none; the list's release (its track) when that finds none either."""
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    Sp.isrc = [_release("compilation", "2016-01-01", "Hits", "Various Artists"), _release("single", "2015", "S")]
    con = db.connect(settings.db_path)
    c = covers.Covers(con, run)
    song = SONG_ROW | {"key": "spotify:t1", "isrc": "ISRC1", "album": "Hits", "length": 200}
    assert c.of(song) == SONG and lookups == ["u/S"] and Sp.asked == ["isrc:ISRC1", "track t1"]  # (what "Hits" is)
    row = con.execute("SELECT album, released, track, tracks, disc, how, listed FROM song_releases").fetchone()
    assert tuple(row) == ("S", "2015", 1, 1, 1, "isrc", "other")  # the list's: not its artist's own
    Sp.isrc, Sp.asked = Sp.isrc[:1], []  # compilations only: by its names
    Sp.names = [_release("album", "2015-03-01", "The Album", isrc="ISRC9", ms=201000)]
    assert (
        c.of(song) == SONG
        and lookups == ["u/S", "u/The Album"]
        and Sp.asked == ["isrc:ISRC1", "track:Song artist:Artist A", "track t1"]
    )
    assert con.execute("SELECT album, how FROM song_releases").fetchone()[:] == ("The Album", "names")
    Sp.isrc, Sp.asked = [_release("album", "2016-07-27", "Hits")], []  # the list's own (an album): not by names
    assert c.of(song) == SONG and Sp.asked == ["isrc:ISRC1"] and lookups[-1] == "u/Hits"
    Sp.isrc, Sp.names, Sp.asked = Sp.isrc[:0], [], []  # nothing of its own: the list's release, nothing stored
    assert c.of(song) == SONG and lookups[-1] == "u/listed" and Sp.asked[-1] == "track t1"
    assert con.execute("SELECT count(*) FROM song_releases").fetchone()[0] == 0
    con.close()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_youtube_videos_picture_as_a_square(settings: Settings, lookups: list[str], monkeypatch) -> None:
    """A YouTube song Spotify has nothing of: its video's picture, the middle square of the largest thumbnail."""
    import subprocess

    wide = settings.data_dir / "wide.jpg"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=1280x720", "-frames:v", "1", str(wide)], check=True
    )

    def download(url: str) -> bytes:
        lookups.append(url)
        if "maxresdefault" in url:
            return wide.read_bytes()
        raise OSError("404")

    monkeypatch.setattr(covers, "download", download)
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    con = db.connect(settings.db_path)
    c = covers.Covers(con, run)
    jpg = c.of(
        {
            "key": "youtube:abcdefghijk",
            "isrc": None,
            "artist": "A",
            "artists": None,
            "title": "T",
            "album": "",
            "length": 0,
        }
    )
    probe = ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", "-"]
    assert lookups == ["https://i.ytimg.com/vi/abcdefghijk/maxresdefault.jpg"]
    assert subprocess.run(probe, input=jpg, capture_output=True, text=False).stdout.strip() == b"720,720"
    assert c.of({"key": "youtube:../x", "isrc": None}) is None  # not a video id
    con.close()


def test_the_tags_follow_the_songs_own_release(settings: Settings) -> None:
    """A song with its own release stored is tagged with that release's album, date and track; the list's
    release's otherwise."""
    from echolot.library import tagging

    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO songs (key, service, artist, title, album, length, isrc, released, track, tracks, disc, file) "
            "VALUES ('spotify:t1', 'spotify', 'Artist A', 'Song', 'Hits 2015', 200, 'ISRC1', '2016-01-01', 7, 40, 1, "
            "'Artist A/Artist A - Song.flac')"
        )
    path = settings.library_dir / "Artist A" / "Artist A - Song.flac"
    path.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", path)
    tags = tagging.for_file(con, "Artist A/Artist A - Song.flac", path)
    assert (tags.album, tags.facts["date"], tags.facts["track"]) == ("Hits 2015", "2016-01-01", "7/40")
    covers.store(con, "spotify:t1", _release("single", "2015-01-20", "Song (Single)"), "isrc")
    tags = tagging.for_file(con, "Artist A/Artist A - Song.flac", path)
    assert (tags.album, tags.facts["date"], tags.facts["track"], tags.facts["isrc"]) == (
        "Song (Single)",
        "2015-01-20",
        "1/1",
        "ISRC1",
    )
    con.close()


def test_a_song_filed_is_tagged_as_its_own_release(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, arrivals: list[str]
) -> None:
    """Filing (arrivals.finish) finds the song's own release first, then tags the file as it."""
    from echolot.library.filing import Want
    from echolot.services import spotify

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    rel = "Artist N/Artist N - New Song.flac"
    p = settings.library_dir / rel
    p.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO songs (key, service, artist, title, album, length, isrc, released, file) "
            "VALUES ('spotify:n1', 'spotify', 'Artist N', 'New Song', 'Best Of', 200, 'ISRC1', '2020', ?)",
            (rel,),
        )

    def of(self, song) -> bytes:
        covers.store(self.con, song["key"], _release("single", "2018-05-04", "New Song (Single)"), "isrc")
        return SONG

    monkeypatch.setattr(covers.Covers, "__init__", lambda self, con, run, resting=False: setattr(self, "con", con))
    monkeypatch.setattr(covers.Covers, "of", of)
    monkeypatch.setattr(spotify, "Spotify", lambda con, vault: (_ for _ in ()).throw(spotify.SpotifyError("off")))
    finish(run, con, p, Want("Artist N", "New Song", 200, "spotify:n1"))
    con.close()
    now = tagging.read(p)
    assert audio.picture(p) == SONG and now["album"] == "New Song (Single)" and now["facts"]["date"] == "2018-05-04"
    assert arrivals == [rel]  # then its lyrics, beside (lyrics.arrived)


def test_a_picture_comes_as_uploaded(monkeypatch: pytest.MonkeyPatch) -> None:
    got: dict[str, bytes] = {"https://i.scdn.co/image/ab67616d000082c1abc": SONG + b" 2000 px"}
    got["https://i1.sndcdn.com/artworks-x-original.png"] = b"\x89PNG not embedded as a JPEG"

    def download(url: str) -> bytes:
        if url not in got and "0000b273" not in url and "t500x500" not in url:
            raise OSError("404")
        return got.get(url, b"\xff\xd8\xff the usual size")

    monkeypatch.setattr(covers, "download", download)
    assert covers.largest("https://i.scdn.co/image/ab67616d0000b273abc") == SONG + b" 2000 px"
    assert covers.largest("https://i.scdn.co/image/ab67616d0000b273gone") == b"\xff\xd8\xff the usual size"
    assert covers.largest("https://i1.sndcdn.com/artworks-x-t500x500.png") == b"\xff\xd8\xff the usual size"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_larger_copy_of_the_same_picture_stays(tmp_path: Path) -> None:
    def jpeg(source: str, size: int) -> bytes:
        out = tmp_path / f"{size}-{len(list(tmp_path.iterdir()))}.jpg"
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"{source}=size={size}x{size}", "-frames:v", "1"]
        subprocess.run([*cmd, str(out)], check=True)
        return out.read_bytes()

    big, small = jpeg("testsrc2", 1200), jpeg("testsrc2", 640)
    other = jpeg("mandelbrot", 640)
    assert (covers.width(big), covers.width(small)) == (1200, 640)
    assert covers.keeps(big, small)  # the same picture, smaller: the file keeps its own
    assert not covers.keeps(small, big) and not covers.keeps(big, other) and not covers.keeps(None, small)


def test_the_list_release_is_told_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a song's release as its list has it is beside its own: the same, its artist's own single or album
    (any year: covers as listed take it), or another (a compilation, another artist's)."""
    song, single = SONG_ROW, {"id": "s", "name": "S", "image": "u/S"}
    album = _release("album", "2013-08-23", "THIS IS")["album"]
    assert covers.listed_kind(album | {"id": "s"}, song, single) == "same"
    assert covers.listed_kind(album, song, single) == "own"
    assert covers.listed_kind(_release("single", "2012", "G", "guest")["album"], song, single) == "own"  # (featured)
    assert covers.listed_kind(_release("compilation", "2019", "Mood Booster")["album"], song, single) == "other"
    assert covers.listed_kind(_release("album", "2019", "Hits", "Various Artists")["album"], song, single) == "other"
    assert covers.listed_kind({}, song, single) == "other"  # nothing known of it: not taken
    copy = {"id": "c", "name": "THIS IS", "image": "u/other copy"}  # another copy Spotify keeps (another market)
    monkeypatch.setattr(covers, "same_picture", lambda a, b: (a, b) == ("u/THIS IS", "u/other copy"))
    assert covers.listed_kind(album, song, copy) == "same"  # the same name and picture
    monkeypatch.setattr(covers, "same_picture", lambda a, b: False)
    assert covers.listed_kind(album, song, copy) == "own"  # another edition's cover (a clean one)


def test_covers_as_listed_take_the_lists_release(settings: Settings, lookups: list[str], monkeypatch) -> None:
    """Covers as listed (the default): the list's release when it is its artist's own; the original release
    (its first single) when switched off; a compilation on the list gets the original either way."""
    from echolot.settings import options

    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    Sp.isrc = [_release("single", "2012-01-01", "The Single")]
    listed = {"album": _release("album", "2013-08-23", "The Album")["album"] | {"id": "listed"}}
    monkeypatch.setattr(Sp, "track", lambda self, sid: self.asked.append(f"track {sid}") or listed)
    con = db.connect(settings.db_path)
    song = SONG_ROW | {"key": "spotify:t1", "isrc": "ISRC1", "album": "The Album", "length": 200}
    assert covers.Covers(con, run).of(song) == SONG and lookups == ["u/The Album"]
    assert con.execute("SELECT album, listed FROM song_releases").fetchone()[:] == ("The Single", "own")
    with con:
        options.put(con, options.Files(covers_as_listed=False))
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/The Single"
    with con:
        options.put(con, options.Files(covers_as_listed=True))
    listed["album"] = _release("compilation", "2019", "Mood Booster")["album"]
    assert covers.Covers(con, run).of(song) == SONG and lookups[-1] == "u/The Single"
    con.close()


SHARED = "Artist A/Artist A - Song.flac"


def _shared(settings: Settings) -> tuple:
    """One file two songs share: the list's (an album, 2013) and an older single's no list has any more."""
    con = db.connect(settings.db_path)
    columns = "key, service, artist, title, album, length, isrc, released, track, tracks, disc, file"
    songs = [("spotify:t1", "The Album", "2013-08-23", 13), ("spotify:t0", "Song", "2012-01-01", 1)]
    rows = [
        (k, "spotify", "Artist A", "Song", album, 200, "ISRC1", date, 1, n, 1, SHARED) for k, album, date, n in songs
    ]
    with con:
        con.executemany(f"INSERT INTO songs ({columns}) VALUES ({', '.join('?' * 12)})", rows)
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', 9, 'spotify:t1')")
    covers.store(con, "spotify:t1", _release("single", "2012-01-01", "Song"), "isrc", "own")
    path = settings.library_dir / SHARED
    path.parent.mkdir(exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", path)
    os.utime(path, (time.time() - 3600, time.time() - 3600))
    catalog.scan(con, settings.library_dir)
    return con, path


def test_a_shared_file_by_the_switch(settings: Settings) -> None:
    """As listed, a file two songs share carries the one on a list (never one no list has any more) and its
    list's release; by the original release, the earliest song and its own release. A compilation on the list
    leaves the original release."""
    from echolot.settings import options

    con, path = _shared(settings)
    assert tagging.lead(con, SHARED, listed=True)["key"] == "spotify:t1"
    assert tagging.lead(con, SHARED, listed=False)["key"] == "spotify:t0"  # the earliest release
    tags = tagging.for_file(con, SHARED, path)  # (as listed: the default)
    assert (tags.album, tags.facts["date"], tags.facts["track"]) == ("The Album", "2013-08-23", "1/13")
    with con:
        options.put(con, options.Files(covers_as_listed=False))
    tags = tagging.for_file(con, SHARED, path)
    assert (tags.album, tags.facts["date"], tags.facts["track"]) == ("Song", "2012-01-01", "1/1")
    assert job.switched(con) == [SHARED]  # the only file the switch changes
    with con:
        con.execute("UPDATE song_releases SET listed = 'other'")  # the list's release: a compilation
    assert tagging.release_of(con, tagging.lead(con, SHARED, listed=True), True)["album"] == "Song"
    con.close()


def test_the_switch_covers_only_the_files_it_changes(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A switch (or a library from before it: by the original release) gives only the files it changes their
    cover and tags, once; switched back, the same files the other way. One not done is tried again an hour
    after its last try."""
    from echolot.settings import options

    con, path = _shared(settings)
    asked: list[str] = []
    monkeypatch.setattr(covers.Covers, "of", lambda self, song: asked.append(song["key"]) or SONG)

    def waits() -> bool:
        return job.waits(con, Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "after"))

    def resync() -> str:
        run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
        run.stop = threading.Event()
        return job.resync(run)

    assert waits() and db.get_meta(con, job.MODE) == ""  # (a library from before the switch)
    stopped = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    stopped.stop = threading.Event()
    stopped.stop.set()  # Stop on the Jobs page: nothing done, and the switch is not either
    assert job.resync(stopped) == "nothing to do" and asked == [] and db.get_meta(con, job.MODE) == ""
    message = resync()
    assert asked == ["spotify:t1"] and message.startswith("1 replaced") and "retagged" in message
    assert audio.picture(path) == SONG and tagging.read(path)["album"] == "The Album"
    assert db.get_meta(con, job.MODE) == "listed" and not waits()
    assert resync() == "nothing to do" and asked == ["spotify:t1"]
    with con:
        options.put(con, options.Files(covers_as_listed=False))
    os.utime(path, (time.time() - 3600, time.time() - 3600))
    assert resync().startswith("1 right already") and asked[-1] == "spotify:t0"
    assert tagging.read(path)["album"] == "Song" and db.get_meta(con, job.MODE) == "original"
    con.close()


def test_a_cover_that_did_not_come_is_got_without_asking(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file filed lately whose cover failed then waits for the Covers job, which upkeep starts. One from before is
    left to a run by hand, and a file just changed to the next run."""
    con, path = _shared(settings)
    run = Run(BY_NAME["covers"], settings, Vault.from_env(settings.data_dir, {}), "after")
    run.stop = threading.Event()
    asked: list[str] = []
    monkeypatch.setattr(covers.Covers, "of", lambda self, song: asked.append(song["key"]) or SONG)
    with con:
        db.set_meta(con, job.MODE, "listed")
        con.execute("DELETE FROM events")
    assert not job.waits(con, run) and job.run(run) == "nothing to do" and asked == []
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with con:
        con.execute("INSERT INTO events (ts, action, path) VALUES (?, 'new', ?)", (now, SHARED))
        con.execute("UPDATE files SET mtime = ?", (int(time.time()),))
    assert not job.waits(con, run)  # (its tags may still be written)
    with con:
        con.execute("UPDATE files SET mtime = mtime - 3600")
    assert job.waits(con, run)
    assert job.run(run).startswith("1 replaced") and audio.picture(path) == SONG and len(asked) == 1
    assert not job.waits(con, run)  # noted done
    con.close()


def test_the_list_releases_not_known_yet_are_looked_up(settings: Settings) -> None:
    """Songs whose list release is not known yet (before the switch) are looked up, 50 tracks to a request."""
    from types import SimpleNamespace

    con, _ = _shared(settings)
    with con:
        con.execute("UPDATE song_releases SET listed = NULL")
    asked: list[str] = []
    album = _release("album", "2013-08-23", "The Album")["album"]
    sp = SimpleNamespace(get=lambda url: asked.append(url) or {"tracks": [None, {"id": "t1", "album": album}]})
    assert covers.fill_listed(con, SimpleNamespace(sp=sp)) == 1 and asked == ["/tracks?ids=t1"]
    assert tuple(con.execute("SELECT listed, listed_image FROM song_releases").fetchone()) == ("own", "u/The Album")
    assert covers.fill_listed(con, SimpleNamespace(sp=sp)) == 0  # known now
    con.close()


def test_the_pages_show_the_cover_the_file_has(settings: Settings) -> None:
    """Covers as listed: the list's release's cover, where it is the artist's own (as the file gets it); else, and
    before that cover is known, the own release's."""
    from echolot.settings import options
    from echolot.web import player, stats

    con, _ = _shared(settings)

    def shown() -> tuple:
        rows = {s["key"]: s["image"] for s in stats.list_songs(con, "spotify:likes:1")}
        return rows["spotify:t1"], player.shown(con, "spotify:t1")

    assert shown() == ("u/Song", "u/Song")  # (not known yet)
    with con:
        con.execute("UPDATE song_releases SET listed_image = 'u/The Album'")
    assert shown() == ("u/The Album", "u/The Album")
    with con:
        options.put(con, options.Files(covers_as_listed=False))
    assert shown() == ("u/Song", "u/Song")
    con.close()
