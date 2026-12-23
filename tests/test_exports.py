"""A list as a zip to download (library/exports, web/exports): presets, encoding with tags and covers, the job
with its parts and reuse, the list page's routes and links that work without login."""

import shutil
import sqlite3
import subprocess
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import audio, catalog, exports, tagging
from echolot.settings import options
from echolot.settings.vault import Vault
from echolot.web import create_app


def _encoders() -> str:
    if shutil.which("ffmpeg") is None:
        return ""
    return subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout


ENCODERS = _encoders()
needs_ffmpeg = pytest.mark.skipif(
    not all(e in ENCODERS for e in ("libopus", "libvorbis", "libmp3lame")), reason="needs ffmpeg with Opus, Vorbis, MP3"
)
LIKES = "spotify:likes:1"
COVER = b"\xff\xd8\xff\xe0" + bytes(200)  # (any bytes: no one decodes it here)
TAGS = {"title": "First Song", "artist": "Artist A", "album": "An Album", "isrc": "GBAAA2600001", "date": "2026"}


def tone(path: Path, codec: str = "flac", rate: int = 44100, bits: int = 16, seconds: float = 2, **tags: str) -> Path:
    """A short tone with tags (TAGS, `tags` instead), lyrics and a cover."""
    path.parent.mkdir(parents=True, exist_ok=True)
    depth = ["-sample_fmt", "s16"] if bits == 16 else ["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
    extra = depth if codec == "flac" else ["-b:a", "320k"] if codec == "libmp3lame" else ["-b:a", "128k"]
    meta = [a for k, v in (TAGS | tags).items() for a in ("-metadata", f"{k}={v}")]
    source = f"sine=frequency=440:duration={seconds}:sample_rate={rate}"
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-ac", "2", *meta, "-c:a", codec, *extra]
    subprocess.run([*args, str(path)], check=True)
    audio.embed_cover(path, COVER)
    audio.write_lyrics(path, "la la la")
    return path


def test_presets_and_what_each_song_gets() -> None:
    assert exports.parse(exports.DEFAULT) == ("opus", "256") and exports.label("opus:256") == "Opus 256k"
    assert exports.label("mp3:v0") == "MP3 VBR V0" and exports.label("flac:cd") == "FLAC CD quality"
    assert exports.label("flac:same") == "FLAC" and exports.label("original") == "Original files"
    for bad in ("opus:999", "flac", "original:x", "ogg:256", ""):
        with pytest.raises(ValueError):
            exports.parse(bad)
    how = exports._how
    assert how("opus", "256", "flac", False, 900) == ("encode", 0)
    assert how("opus", "256", "opus", True, 130) == ("copy", 0)  # the same codec, smaller: as it is
    assert how("opus", "128", "opus", True, 160) == ("encode", 128)
    assert how("opus", "256", "mp3", True, 128) == ("encode", 128)  # never above the file's own rate
    assert how("mp3", "320", "mp3", True, 320) == ("copy", 0) and how("mp3", "v0", "mp3", True, 245) == ("copy", 0)
    assert how("flac", "same", "mp3", True, 320) == ("copy", 0)  # lossless of a lossy file: only bigger
    assert (
        how("flac", "same", "flac", False, 900) == ("copy", 0) and how("flac", "cd", "flac", False, 900)[0] == "encode"
    )
    assert (
        how("alac", "same", "flac", False, 900) == ("encode", 0) and how("original", "", "flac", False, 0)[0] == "copy"
    )


def test_the_pace_leaves_room_for_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(exports.os, "cpu_count", lambda: 8)
    samples = iter([(0, 0, 0.0, 0.0), (400, 800, 2.0, 1.0), (400, 1600, 2.0, 2.0)])  # busy, total jiffies, own s, time
    monkeypatch.setattr(exports.Pace, "_sample", staticmethod(lambda: next(samples)))
    pace = exports.Pace(80)
    assert pace.most == pace.limit == 6  # 80 % of 8 threads
    assert pace.update() == 4  # 4 threads busy, 2 of them Echolot's: 6.4 less 2 others
    assert pace.update() == 6  # the rest went idle
    assert exports.workers(10) == 1 and 3.4 < exports.speedup(6) < 3.6


@needs_ffmpeg
@pytest.mark.parametrize(
    "preset", ["opus:256", "mp3:320", "mp3:v0", "aac:256", "vorbis:192", "flac:cd", "alac:same", "wav:same", "aiff:cd"]
)
def test_each_format_keeps_tags_lyrics_and_cover(tmp_path: Path, preset: str) -> None:
    src = tone(tmp_path / "in.flac")
    name, _ = exports.parse(preset)
    dest = tmp_path / f"out.{exports.FORMATS[name].ext}"
    exports.encode(src, dest, preset)
    have = tagging.read(dest)
    assert have["title"] == "First Song" and have["artists"] == ["Artist A"] and have["album"] == "An Album"
    assert have["facts"]["isrc"] == "GBAAA2600001"
    assert audio.picture(dest) == COVER or (name in ("wav", "aiff") and audio.has_picture(dest))
    if name not in ("wav", "aiff"):
        assert audio.read_lyrics(dest) == "la la la"
    if name == "mp3":
        from mutagen.id3 import ID3

        assert ID3(dest).version[:2] == (2, 3)  # what old players and cars read
    assert not list(tmp_path.glob(".*"))  # no temporary file left


@needs_ffmpeg
def test_cd_quality_and_lossy_rates_come_down(tmp_path: Path) -> None:
    src = tone(tmp_path / "hires.flac", rate=96000, bits=24)
    for preset, ext, rate, bits in [("flac:cd", "flac", 44100, 16), ("alac:cd", "m4a", 44100, 16)]:
        exports.encode(src, out := tmp_path / f"cd.{ext}", preset)
        assert exports._info(out) == (rate, bits)
        out.unlink()
    exports.encode(src, out := tmp_path / "lossy.m4a", "aac:256")
    assert exports._info(out)[0] == 48000
    exports.encode(src, out := tmp_path / "same.wav", "wav:same")
    assert exports._info(out) == (96000, 24)


def _library(settings: Settings) -> sqlite3.Connection:
    """Real audio for the small collection's files (an MP3, a FLAC, an M4A), rescanned; the likes' cover."""
    tracks = settings.library_dir
    tone(tracks / "Artist A/Artist A - First Song.mp3", "libmp3lame")
    tone(tracks / "Artist B/Artist B - Second Song.flac", artist="Artist B", title="Second Song", isrc="")
    tone(tracks / "Uploader/Uploader - Trance Tune.m4a", "aac", artist="Uploader", title="Trance Tune", isrc="")
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET length = 2")  # (as long as the tones, or they match no file)
        con.execute("UPDATE lists SET cover_url = '/static/apple-touch-icon.png' WHERE key = ?", (LIKES,))
    catalog.refresh(con, tracks)
    return con


ASK = (
    "INSERT INTO exports (user_id, list_key, title, preset, split, state, created) VALUES (1, ?, ?, ?, ?, 'waiting', ?)"
)


def _ask(con: sqlite3.Connection, preset: str, split: bool = False, key: str = LIKES) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    with con:
        return con.execute(ASK, (key, "Liked Songs", preset, int(split), now)).lastrowid


def _job(settings: Settings) -> Run:
    return Run(BY_NAME["export"], settings, Vault.from_env(settings.data_dir, {}), "manual")


def _zips(settings: Settings, export_id: int) -> list[Path]:
    return sorted((settings.library_dir.parent / "exports" / str(export_id)).glob("part*.zip"))


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(exports, "TICK", 0.05)


@needs_ffmpeg
def test_a_list_becomes_a_zip_in_its_order(settings: Settings, fast: None) -> None:
    con = _library(settings)
    first = _ask(con, "mp3:320")
    assert exports.run(_job(settings)) == "Liked Songs: 2 songs, 1 MB"
    row = con.execute("SELECT * FROM exports WHERE id = ?", (first,)).fetchone()
    assert (row["state"], row["songs"], row["done"], row["parts"], row["message"]) == ("ready", 2, 2, 1, "")
    assert row["expires"][:10] == (datetime.now() + timedelta(days=7)).date().isoformat()
    [path] = _zips(settings, first)
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        mp3 = zf.read("Liked Songs/01 - Artist A - First Song.mp3")
        m3u = zf.read("Liked Songs/Liked Songs.m3u8").decode()
    assert names == [
        "Liked Songs/Liked Songs.m3u8",
        "Liked Songs/cover.png",
        "Liked Songs/01 - Artist A - First Song.mp3",
        "Liked Songs/02 - Artist B - Second Song (Original Mix).mp3",
    ]  # the greyed-out third song has no file
    assert mp3 == (settings.library_dir / "Artist A/Artist A - First Song.mp3").read_bytes()  # an MP3 320: as it is
    assert m3u.splitlines()[2:4] == ["#EXTINF:2,Artist A - First Song", "01 - Artist A - First Song.mp3"]
    assert not (path.parent / "work").exists()
    assert exports.run(_job(settings)) == "nothing waits"


@needs_ffmpeg
def test_parts_and_the_zip_before_are_used(settings: Settings, fast: None, monkeypatch: pytest.MonkeyPatch) -> None:
    con = _library(settings)
    monkeypatch.setattr(exports, "PART", 1000)  # every song a part of its own
    first = _ask(con, "opus:128", split=True)
    exports.run(_job(settings))
    parts = _zips(settings, first)
    assert len(parts) == 2 and con.execute("SELECT parts FROM exports WHERE id = ?", (first,)).fetchone()[0] == 2
    for part in parts:
        with zipfile.ZipFile(part) as zf:
            assert "Liked Songs/Liked Songs.m3u8" in zf.namelist() and len(zf.namelist()) == 3
    encoded: list[str] = []
    monkeypatch.setattr(exports, "encode", lambda src, dest, *a: encoded.append(dest.name))
    second = _ask(con, "opus:128")
    assert exports.run(_job(settings)) == "Liked Songs: 2 songs, 1 MB"
    assert encoded == []  # both from the zips before
    [whole] = _zips(settings, second)
    with zipfile.ZipFile(parts[1]) as before, zipfile.ZipFile(whole) as now:
        name = "Liked Songs/02 - Artist B - Second Song (Original Mix).opus"
        assert before.read(name) == now.read(name)


@needs_ffmpeg
def test_a_song_that_fails_is_left_out_and_said(settings: Settings, fast: None) -> None:
    con = _library(settings)
    (settings.library_dir / "Artist B/Artist B - Second Song.flac").write_bytes(b"not audio at all")
    export_id = _ask(con, "opus:256")
    exports.run(_job(settings))
    row = con.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    assert row["state"] == "ready" and row["songs"] == 1
    assert row["message"] == "1 could not be added: Artist B - Second Song (Original Mix)"


@needs_ffmpeg
def test_a_file_gone_since_the_plan_is_left_out_not_the_whole_download(
    settings: Settings, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The MP3 is taken as it is; an upgrade retires it while the other song encodes. The list's name is long."""
    con = _library(settings)
    encode = exports.encode

    def meanwhile(*args: object) -> object:
        (settings.library_dir / "Artist A/Artist A - First Song.mp3").unlink(missing_ok=True)
        return encode(*args)

    monkeypatch.setattr(exports, "encode", meanwhile)
    export_id = _ask(con, "mp3:320")
    with con:
        con.execute("UPDATE exports SET title = ?", ("\u6f22" * 100,))
    exports.run(_job(settings))
    row = con.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    assert (row["state"], row["songs"]) == ("ready", 1), row["message"]
    assert row["message"] == "1 could not be added: Artist A - First Song"
    with zipfile.ZipFile(_zips(settings, export_id)[0]) as zf:
        assert all(len(part.encode()) <= 255 for name in zf.namelist() for part in name.split("/"))


def test_it_goes_on_after_a_pause_and_stops_when_deleted(
    settings: Settings, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    con = db.connect(settings.db_path)
    export_id = _ask(con, "opus:256")
    job = _job(settings)
    job.give_way.set()
    assert exports.run(job) == "gave way" and job.left == 1  # (paused before it began)
    monkeypatch.setattr(exports.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 0, 10**12))
    job = _job(settings)

    def deleted(src: Path, dest: Path, *a: object) -> None:  # deleted while it encodes (as by a click)
        mine = db.connect(settings.db_path)
        try:
            exports.delete(mine, job.vault, settings.library_dir.parent, export_id)
        finally:
            mine.close()

    monkeypatch.setattr(exports, "encode", deleted)
    assert exports.run(job) == "Liked Songs: deleted while it ran"
    assert not (settings.library_dir.parent / "exports" / str(export_id)).exists()


def test_too_little_room_fails_with_why(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    con = db.connect(settings.db_path)
    export_id = _ask(con, "wav:same")
    monkeypatch.setattr(exports.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**9, 10**9, 0))
    why = exports.run(_job(settings))
    assert why.startswith("Not enough room on the music disk")
    row = con.execute("SELECT state, message, expires FROM exports WHERE id = ?", (export_id,)).fetchone()
    assert row["state"] == "failed" and row["message"] == why and row["expires"]


READY = "UPDATE exports SET state = 'ready', parts = 1, songs = 1, size = 100, user_id = ?, expires = ? WHERE id = ?"


def _ready(settings: Settings, con: sqlite3.Connection, user: int = 1) -> int:
    """An export that is ready, with a small zip."""
    export_id = _ask(con, "opus:256")
    folder = exports.folder(settings.library_dir.parent, export_id)
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / "part1.zip", "w") as zf:
        zf.writestr("Liked Songs/01 - A - B.opus", b"opus")
    expires = (datetime.now() + timedelta(days=7)).isoformat(timespec="seconds")
    with con:
        con.execute(READY, (user, expires, export_id))
    return export_id


def test_the_list_page_asks_and_shows_the_downloads(settings: Settings, login: Callable[..., TestClient]) -> None:
    client = login(create_app(settings))
    page = client.get(f"/lists/{LIKES}")
    assert "data-export-open" in page.text and 'id="exports" hidden' in page.text
    assert 'hx-target="this"' in page.text.split('id="export-estimate"')[1].split(">")[0]  # (not the form's)
    estimate = client.get("/exports/estimate", params={"key": LIKES, "format": "mp3", "quality": "320"})
    assert "2 songs" in estimate.text  # (the test files are no audio: their length unknown)
    flac = client.get("/exports/estimate", params={"key": LIKES, "format": "flac", "quality": "256"})
    assert flac.status_code == 200 and "Lossless" in flac.text  # a stale quality: the format's default
    asked = {"key": LIKES, "format": "flac", "quality": "cd", "split": "true"}
    r = client.post("/exports", data=asked, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "FLAC CD quality" in r.text and "every 3s" in r.text
    assert client.app.state.worker.requested == {"export": None}
    con = db.connect(settings.db_path)
    row = con.execute("SELECT * FROM exports").fetchone()
    assert (row["preset"], row["split"], row["state"], row["user_id"]) == ("flac:cd", 1, "waiting", 1)
    assert client.get(f"/exports/{row['id']}/download").status_code == 404  # not ready
    assert client.post(f"/exports/{row['id']}/delete").status_code == 200
    assert con.execute("SELECT count(*) FROM exports").fetchone()[0] == 0


def test_a_ready_zip_downloads_and_a_link_shares_it(settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(settings)
    client = login(app)
    con = db.connect(settings.db_path)
    export_id = _ready(settings, con)
    r = client.get(f"/exports/{export_id}/download")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"].endswith("''Liked%20Songs%20%28Opus%20256k%29.zip")
    partial = client.get(f"/exports/{export_id}/download", headers={"Range": "bytes=0-9"})
    assert partial.status_code == 206 and len(partial.content) == 10  # a broken download goes on
    panel = client.post(f"/exports/{export_id}/link", data={"days": "3"}, headers={"HX-Request": "true"})
    token = panel.text.split("/share/")[1].split('"')[0]
    assert "stops working in 3 d" in panel.text
    stranger = TestClient(app)  # no login
    page = stranger.get(f"/share/{token}")
    assert page.status_code == 200 and "Liked Songs" in page.text and page.headers["x-robots-tag"].startswith("noindex")
    zipped = (exports.folder(settings.library_dir.parent, export_id) / "part1.zip").read_bytes()
    assert stranger.get(f"/share/{token}/1").content == zipped
    assert stranger.get(f"/share/{token}/2").status_code == 404
    assert stranger.get("/share/guessed").status_code == 404
    assert stranger.get(f"/exports/{export_id}/download", follow_redirects=False).status_code in (303, 401)
    client.post(f"/exports/{export_id}/unlink")
    assert stranger.get(f"/share/{token}").status_code == 404
    client.post(f"/exports/{export_id}/link", data={"days": "1"})
    token = exports.link_token(con, app.state.vault, export_id)
    with con:
        con.execute("UPDATE exports SET link_until = '2000-01-01T00:00:00' WHERE id = ?", (export_id,))
    assert stranger.get(f"/share/{token}").status_code == 404  # past its time
    assert client.post(f"/exports/{export_id}/link", data={"days": "400"}).status_code == 400
    with con:
        options.update(con, options.Exports, links=False)
    assert client.post(f"/exports/{export_id}/link", data={"days": "3"}).status_code == 403


def test_others_downloads_stay_theirs(settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(settings)
    con = db.connect(settings.db_path)
    export_id = _ready(settings, con)
    other = login(app, "guest", admin=False)
    assert other.get(f"/exports/{export_id}/download").status_code == 404
    assert other.post(f"/exports/{export_id}/delete").status_code == 404
    assert other.get("/exports/estimate", params={"key": LIKES}).status_code == 404  # not their list


def test_old_downloads_and_strays_are_deleted(settings: Settings) -> None:
    con = db.connect(settings.db_path)
    vault = Vault.from_env(settings.data_dir, {})
    music = settings.library_dir.parent
    old, kept = _ready(settings, con), _ready(settings, con)
    exports.make_link(con, vault, old, 1)
    with con:
        con.execute("UPDATE exports SET expires = '2000-01-01T00:00:00' WHERE id = ?", (old,))
    stray = exports.folder(music, 999)
    stray.mkdir()
    assert exports.purge(con, vault, music) == ["Liked Songs"]
    assert not exports.folder(music, old).exists() and not stray.exists() and exports.folder(music, kept).exists()
    assert exports.link_token(con, vault, old) is None and (music / "exports" / ".ndignore").exists()


def test_the_settings_card(settings: Settings, login: Callable[..., TestClient]) -> None:
    client = login(create_app(settings))
    assert 'name="export_cpu" value="80"' in client.get("/settings").text
    r = client.post("/settings", data={"export_cpu": "50", "export_keep_days": "3"}, follow_redirects=False)
    assert r.status_code == 303
    con = db.connect(settings.db_path)
    assert options.get(con, options.Exports) == options.Exports(cpu=50, keep_days=3, links=False)
