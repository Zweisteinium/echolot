"""Your own library beside Echolot's (library/existing.py, jobs/existing.py): read by its tags, matched like
Echolot's own files, never written; its songs play from it, or are copied in."""

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mutagen.easyid3 import EasyID3
from mutagen.flac import FLAC

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire, covers, schedule
from echolot.jobs import existing as job
from echolot.jobs.worker import Run
from echolot.library import audio, catalog, existing, filing, originals, playlists, stars
from echolot.settings import options, vault
from echolot.web import create_app

FRAME = b"\xff\xfb\x90\x00" + bytes(413)  # an MPEG-1 Layer III frame, 128 kbps: mutagen reads the rest as more


def mp3(path: Path, seconds: float, **tags: str) -> Path:
    """A 128 kbps MP3 of that length as its header tells it (sparse zeros), with these ID3 tags."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(FRAME * 3)
        f.truncate(int(seconds * 16000))
    if tags:
        t = EasyID3()
        t.update({k: [v] for k, v in tags.items()})
        t.save(path)
    return path


def flac(path: Path, seconds: int, **tags: str) -> Path:
    """A 44.1 kHz FLAC of that length as its STREAMINFO tells it (then zeros, about 1,000 kbps), with these tags."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rate, samples = 44100, 44100 * seconds
    info = (4096).to_bytes(2) * 2 + bytes(6) + ((rate << 44) | (1 << 41) | (15 << 36) | samples).to_bytes(8) + bytes(16)
    with path.open("wb") as f:
        f.write(b"fLaC" + bytes([0x80]) + len(info).to_bytes(3) + info)
        f.truncate(seconds * 125_000)
    if tags:
        f = FLAC(path)
        f.update({k: [v] for k, v in tags.items()})
        f.save()
    return path


@pytest.fixture
def yours(settings: Settings) -> Path:
    """Your library at <music>/library: a tagged song in an album folder, a song named only by its file name,
    one whose tags name it in another script (found by its ISRC), and a file no song is."""
    root = settings.library_dir.parent / "library"
    mp3(root / "Artist D" / "An Album" / "01 Whatever.mp3", 30, artist="Artist D", title="Fourth Song")
    mp3(root / "Singles" / "Artist E - Fifth Song.mp3", 40)
    mp3(root / "Artist F" / "02.mp3", 50, artist="アーティスト", title="歌", isrc="JP-ABC-26-00001")
    mp3(root / "Nobody" / "Nothing.mp3", 60, artist="Nobody", title="Nothing")
    con = db.connect(settings.db_path)
    with con:
        songs = [("spotify:s4", "Artist D", "Fourth Song", 30, None)]
        songs += [("spotify:s5", "Artist E", "Fifth Song", 40, None)]
        songs += [("spotify:s6", "Artist F", "Song", 50, "JPABC2600001")]
        add = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, 'spotify', ?, ?, ?, ?)"
        con.executemany(add, songs)
        listed = [("spotify:likes:1", 10 + n, s[0]) for n, s in enumerate(songs)]
        con.executemany("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, ?, ?)", listed)
        options.update(con, options.Existing, folder="library")
    con.close()
    return root


def worker_run(settings: Settings) -> Run:
    r = Run(schedule.BY_NAME["existing"], settings, vault.Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return r


def files_of(con) -> dict[str, str | None]:
    return dict(con.execute("SELECT key, file FROM songs WHERE key IN ('spotify:s4', 'spotify:s5', 'spotify:s6')"))


def test_names_by_tags_else_by_path() -> None:
    assert existing.names_of("A/B/01 x.flac", ["Tag Artist", "Various Artists"], "Tag Title") == (
        ["Tag Artist"],
        "Tag Title",
    )
    assert existing.names_of("Singles/03 - Someone - A Song.mp3", [], "") == (["Someone"], "A Song")
    assert existing.names_of("Someone/An Album/1-07. A Song.flac", [], "") == (["Someone"], "A Song")
    assert existing.names_of("Various Artists/Mix/04 A Song.flac", [], "") == ([], "A Song")  # (no artist: no match)


def test_your_library_is_read_and_its_songs_found(settings: Settings, yours: Path) -> None:
    assert "4 files, 4 new or changed, 0 gone" in job.run(worker_run(settings))
    con = db.connect(settings.db_path)
    assert files_of(con) == {
        "spotify:s4": "../library/Artist D/An Album/01 Whatever.mp3",
        "spotify:s5": "../library/Singles/Artist E - Fifth Song.mp3",
        "spotify:s6": "../library/Artist F/02.mp3",  # (by its ISRC)
    }
    assert con.execute("SELECT quality FROM files WHERE path LIKE '../library/Artist D/%'").fetchone()[0] == "lossy-low"
    assert existing.counts(con) == (4, 3)
    assert existing.scan(con, settings.library_dir.parent, "library") == "4 files, 0 new or changed, 0 gone"
    con.close()


def test_echolots_own_copy_and_the_better_file_win(settings: Settings, yours: Path) -> None:
    """Of the same song, a genuine FLAC first (yours over Echolot's lossy one), Echolot's own of two FLACs or
    two lossy copies of one bitrate."""
    con = db.connect(settings.db_path)
    existing.scan(con, settings.library_dir.parent, "library")
    own = existing.entries(con)[0]
    e = catalog.Entry("Artist D/Artist D - Fourth Song.mp3", 30, 128, False)
    flac = catalog.Entry("../library/x.flac", 30, 900, False)
    assert e.rank() > own.rank() and flac.rank() > e.rank()
    assert catalog.Entry("Artist D/Artist D - Fourth Song.flac", 30, 700, False).rank() > flac.rank()
    assert catalog.Entry("Artist D/Artist D - Fourth Song.mp3", 30, 96, False).rank() < own.rank()  # (128 kbps)
    con.close()


def test_nothing_is_written_moved_or_deleted_in_your_library(settings: Settings, yours: Path) -> None:
    job.run(worker_run(settings))
    con = db.connect(settings.db_path)
    music, rel = settings.library_dir.parent, "../library/Artist D/An Album/01 Whatever.mp3"
    path = settings.library_dir / rel
    before = path.read_bytes()
    assert (music / "library").resolve() in audio.READ_ONLY
    with pytest.raises(audio.ReadOnly):
        audio.write_tags(path, title="Changed")
    with pytest.raises(audio.ReadOnly):
        audio.embed_cover(path, b"\xff\xd8\xff\xe0")
    entry = next(e for e in existing.entries(con) if e.path == rel)
    with pytest.raises(audio.ReadOnly):
        filing.retire(con, filing.Paths(music), entry, "a test")
    assert path.read_bytes() == before
    assert not any(existing.theirs(p) for p in originals.missing(con))  # (the File tags job)
    assert not any(existing.theirs(p) for p in covers.switched(con))  # (the covers jobs)
    assert all(e.own for e in catalog.Catalog.from_db(con).entries)  # (filing, merges and review see only Echolot's)
    catalog.scan(con, settings.library_dir)  # (Echolot's own scan keeps yours)
    assert existing.counts(con)[0] == 4
    con.close()


def test_a_library_not_or_half_mounted_changes_nothing(settings: Settings, yours: Path) -> None:
    con = db.connect(settings.db_path)
    music = settings.library_dir.parent
    for n in range(120):
        mp3(yours / "Many" / f"Many - Song {n}.mp3", 1)
    assert existing.scan(con, music, "library").startswith("124 files")
    for n in range(100):
        (yours / "Many" / f"Many - Song {n}.mp3").unlink()
    with pytest.raises(RuntimeError, match="only 24 of the last scan's 124 files"):
        existing.scan(con, music, "library")
    with pytest.raises(FileNotFoundError):
        existing.scan(con, music, "elsewhere")
    assert existing.counts(con)[0] == 124
    assert existing.scan(con, music, "library", accept=True).endswith("100 gone")
    assert existing.scan(con, music, "") == "no folder set, 24 files forgotten"
    assert con.execute("SELECT count(*) FROM existing").fetchone()[0] == 0
    assert existing.scan(con, music, "") == "off until a folder is set in Server settings"
    con.close()


def test_playlists_and_hearts_find_your_files(settings: Settings, yours: Path) -> None:
    job.run(worker_run(settings))
    con = db.connect(settings.db_path)
    playlists.write(con, settings.library_dir.parent / "playlists")
    con.close()
    m3u = (settings.library_dir.parent / "playlists" / "owner" / "Spotify Liked Songs.m3u").read_text()
    assert "\n../../library/Artist D/An Album/01 Whatever.mp3\n" in m3u and "../../tracks/Artist A/" in m3u

    class Navidrome:
        def songs(self) -> list[dict]:
            theirs = {"id": "1", "path": "library/Artist D/An Album/01 Whatever.mp3"}
            return [theirs, {"id": "2", "path": "tracks/A/b.mp3"}]

    index = stars._index(Navidrome(), "tracks", "library")
    assert index == {"../library/Artist D/An Album/01 Whatever.mp3": "1", "A/b.mp3": "2"}


def test_the_search_takes_your_file_and_downloads_nothing(settings: Settings, yours: Path) -> None:
    con = db.connect(settings.db_path)
    existing.scan(con, settings.library_dir.parent, "library")
    con.close()
    run = worker_run(settings)
    want = filing.Want("Artist D", "Fourth Song", 30, "spotify:s4")
    outcome = acquire._in_yours(run, want, acquire._your_library(run))
    assert outcome is not None and outcome.action == "linked"
    con = db.connect(settings.db_path)
    assert files_of(con)["spotify:s4"] == "../library/Artist D/An Album/01 Whatever.mp3"
    con.close()
    other = filing.Want("Artist D", "Another Song", 30, "spotify:s9")
    assert acquire._in_yours(run, other, acquire._your_library(run)) is None


def test_copy_takes_your_files_in_and_leaves_them(settings: Settings, yours: Path, monkeypatch) -> None:
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))  # (no ffmpeg)
    monkeypatch.setattr(acquire, "pictures", lambda *a, **k: None)
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Existing, mode="copy")
        twin = "INSERT INTO songs (key, service, artist, title, length) VALUES ('youtube:t4', 'youtube', ?, ?, 30)"
        con.execute(twin, ("Artist D", "Fourth Song (Official Video)"))  # (sorted first by key, copied once as s4)
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', 20, 'youtube:t4')"
        )
    con.close()
    before = {p: p.read_bytes() for p in yours.rglob("*.mp3")}
    said = job.run(worker_run(settings))
    assert said.endswith("; copied in: 3 new"), said
    con = db.connect(settings.db_path)
    assert files_of(con) == {
        "spotify:s4": "Artist D/Artist D - Fourth Song.mp3",
        "spotify:s5": "Artist E/Artist E - Fifth Song.mp3",
        "spotify:s6": "Artist F/Artist F - Song.mp3",
    }
    assert con.execute("SELECT file FROM songs WHERE key = 'youtube:t4'").fetchone()[0] == files_of(con)["spotify:s4"]
    sources = {r[0] for r in con.execute("SELECT source FROM events WHERE action = 'new' AND song LIKE 'spotify:s_'")}
    assert "library" in sources
    con.close()
    assert {p: p.read_bytes() for p in yours.rglob("*.mp3")} == before  # (yours as they were)
    assert job.run(worker_run(settings)).endswith("nothing to copy")


def test_a_copy_found_fake_stands_in_for_your_file(settings: Settings, yours: Path, monkeypatch) -> None:
    """A copy whose check hears a lossy source ranks below your unchecked file, but its song keeps it: copied
    once, not every hour (existing.COPIED). A changed file of yours is a candidate again."""
    fake = audio.Prepared
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: fake(p, True, {"source": "MP3 ~320 kbps"}))
    monkeypatch.setattr(acquire, "pictures", lambda *a, **k: None)
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Existing, mode="copy")
        con.execute("UPDATE songs SET file = NULL")
    con.close()
    (yours / "Artist D" / "An Album" / "01 Whatever.mp3").unlink()
    lossless = flac(yours / "Artist D" / "An Album" / "01 Whatever.flac", 30, artist="Artist D", title="Fourth Song")
    assert job.run(worker_run(settings)).endswith("copied in: 3 new")
    con = db.connect(settings.db_path)
    assert all(not f.startswith("../") for f in files_of(con).values())
    con.close()
    assert job.run(worker_run(settings)).endswith("nothing to copy")
    with lossless.open("ab") as f:
        f.write(b"\0" * 4096)
    assert job.run(worker_run(settings)).endswith("copied in: 1 upgrade")


def test_the_folder_setting() -> None:
    assert options.validate(options.Existing, {"folder": "/music/library/"}).folder == "library"
    assert options.validate(options.Existing, {"folder": "nas/music"}).folder == "nas/music"
    for bad in ("tracks", "inbox/x", "../elsewhere", "a/../b", ".hidden"):
        with pytest.raises(options.OptionsError):
            options.validate(options.Existing, {"folder": bad})


def test_the_settings_card(settings: Settings, login) -> None:
    client: TestClient = login(create_app(settings))
    page = client.get("/settings").text
    assert 'name="existing_folder" value=""' in page and 'value="beside" checked' in page
    form = {j.name: schedule.when_text(j.default) for j in schedule.JOBS} | {"existing_folder": "tracks"}
    bad = client.post("/settings", data=form)
    focused = 'value="tracks" placeholder="library" class="half" autocomplete="off" aria-invalid="true" autofocus'
    assert bad.status_code == 422 and focused in bad.text and "Not saved: your library has to be a folder" in bad.text
    ok = client.post("/settings", data=form | {"existing_folder": "library", "existing_mode": "copy"})
    assert "Your library is read next" in ok.text and "existing" in client.app.state.worker.state()[1]
    con = db.connect(settings.db_path)
    assert options.get(con, options.Existing) == options.Existing(folder="library", mode="copy")
    con.close()
    assert "Nothing read yet. The Your library job reads it next." in client.get("/settings").text
    mp3(settings.library_dir.parent / "library" / "A" / "A - B.mp3", 20, artist="A", title="B")
    con = db.connect(settings.db_path)
    existing.scan(con, settings.library_dir.parent, "library")
    con.close()
    assert "1 file read · 0 songs to copy" in client.get("/settings").text


def test_the_rescan_command_takes_a_shrunken_library(settings: Settings, yours: Path, monkeypatch, capsys) -> None:
    from echolot.cli import main

    for name, value in {"ECHOLOT_DATA_DIR": settings.data_dir, "ECHOLOT_LIBRARY_DIR": settings.library_dir}.items():
        monkeypatch.setenv(name, str(value))
    assert main(["library", "rescan"]) == 0
    assert "your library: 4 files, 4 new or changed, 0 gone" in capsys.readouterr().out
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Existing, folder="gone")
    con.close()
    assert main(["library", "rescan"]) == 1 and "your library not found" in capsys.readouterr().out


def test_a_version_tagged_as_the_original_is_not_the_original(settings: Settings, yours: Path) -> None:
    """A remix whose title tag lost the version (as in many libraries) is the remix by its file name, never
    the original, also by the original's ISRC in its tags."""
    mp3(
        yours / "Luis Fonsi" / "Luis Fonsi - Despacito - Remix.mp3",
        20,
        artist="Luis Fonsi",
        title="Despacito",
        isrc="USUM71607007",
    )
    con = db.connect(settings.db_path)
    with con:
        add = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, 'spotify', 'Luis Fonsi', ?, 20, ?)"
        con.executemany(
            add, [("spotify:orig", "Despacito", "USUM71607007"), ("spotify:remix", "Despacito - Remix", "")]
        )
        con.executemany(
            "INSERT INTO list_songs VALUES ('spotify:likes:1', ?, ?, NULL)",
            [(20, "spotify:orig"), (21, "spotify:remix")],
        )
    existing.scan(con, settings.library_dir.parent, "library")
    catalog.match_songs(con)
    files = dict(con.execute("SELECT key, file FROM songs WHERE key IN ('spotify:orig', 'spotify:remix')"))
    con.close()
    assert files == {"spotify:orig": None, "spotify:remix": "../library/Luis Fonsi/Luis Fonsi - Despacito - Remix.mp3"}
