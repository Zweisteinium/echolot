"""Upload by hand (library/upload.py, web/upload.py): the dialog's checks, song guesses and the import."""

import io
import json
import re
import shutil
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import audio, filing, identity, upload
from echolot.library.filing import Paths
from echolot.settings import vault
from echolot.web import create_app, stats

AUDIO = Path(__file__).parent / "fixtures" / "audio"


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """audio.prepare without ffmpeg: audio passes as it is, a .txt is rejected."""

    def prepare(path: Path, keep_hires: bool = False) -> audio.Prepared:
        if path.suffix == ".txt":
            path.unlink()
            raise audio.Rejected("codec 'none' in a .txt file")
        return audio.Prepared(path, False, {"verdict": "ok"})

    monkeypatch.setattr(audio, "prepare", prepare)


def batch_of(html: str) -> str:
    return re.search(r'data-batch="([0-9a-f]{16})"', html).group(1)


def post_files(client: TestClient, files: list[tuple], data: dict | None = None) -> str:
    """Open the dialog (a new batch), upload each file on its own; returns the rows wrapped with the batch."""
    song = (data or {}).get("song", "")
    dialog = client.get("/missing/upload", params={"song": song} if song else None)
    assert dialog.status_code == 200 and "data-files" in dialog.text
    batch = batch_of(dialog.text)
    rows = []
    for _, (name, content, mime) in files:
        r = client.post(f"/missing/upload/{batch}/file", files={"file": (name, content, mime)}, data=data or {})
        assert r.status_code == 200
        rows.append(r.text)
    return f'<div data-batch="{batch}">' + "".join(rows)


def test_upload_check_and_import(settings: Settings, login: Callable[..., TestClient]) -> None:
    client = login(create_app(settings))
    page = client.get("/missing").text
    assert "Upload files" in page and 'hx-get="/missing/upload?song=spotify%3As3"' in page
    assert "Choose files" in client.get("/missing/upload").text
    assert (
        client.post("/missing/upload/0123456789abcdef/file", files={"file": ("x.flac", b"x", "audio/flac")}).status_code
        == 404
    )
    files = [
        ("files", ("Artist C - Gone Song.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac")),
        ("files", ("notes.txt", b"not audio", "text/plain")),
    ]
    html = post_files(client, files)
    batch = batch_of(html)
    assert '<input type="hidden" name="song_1" value="spotify:s3">' in html  # detected by its name
    assert "Artist C – Gone Song" in html and '<select name="song' not in html  # (its song: no choice)
    assert '<option value="elsewhere" selected>Elsewhere</option>' in html  # from: no link of the song says more
    assert "Not audio" in html and 'name="song_2"' not in html and html.count('class="upload-row"') == 2
    assert re.search(r"\d:\d\d shorter|\d+ s shorter", html)  # what is off: its length
    assert "q-lossless" in html  # its quality
    done = client.post(f"/missing/upload/{batch}/import", data={"song_1": "spotify:s3"}).text
    assert "Artist C – Gone Song: filed as Artist C/Artist C - Gone Song.flac" in done
    assert 'data-imported="[&#34;spotify:s3&#34;]"' in done  # the page takes the song off
    counts = json.loads(re.search(r'data-counts="([^"]*)"', done).group(1).replace("&#34;", '"'))
    assert (settings.library_dir / "Artist C" / "Artist C - Gone Song.flac").is_file()
    con = db.connect(settings.db_path)
    assert (
        con.execute("SELECT file FROM songs WHERE key = 'spotify:s3'").fetchone()[0]
        == "Artist C/Artist C - Gone Song.flac"
    )
    assert counts["missing"] == len(stats.missing(con))  # the sidebar's count, without the song now
    assert con.execute("SELECT source, matched FROM events ORDER BY id DESC LIMIT 1").fetchone()[:] == (
        "manual",
        "by hand",
    )
    con.close()
    assert not (filing.Paths(settings.library_dir.parent).inbox("upload") / batch).exists()  # the batch went
    assert client.post(f"/missing/upload/{batch}/import", data={"song_1": "spotify:s3"}).status_code == 404


def test_the_dialog_compares_with_your_copy(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    held = []
    monkeypatch.setattr(identity, "against", lambda path, copy: held.append(copy.name) or (0.58, 0.04))
    client = login(create_app(settings))
    one = [("files", ("x.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    html = post_files(client, one, {"song": "spotify:s1"})
    assert held == ["Artist A - First Song.mp3"]
    assert ">Preview</span>" in html and "the song has no ISRC" in html
    assert (
        ">Your copy</span>" in html
        and 'class="score bad-text" title="Fingerprint against your copy: another recording">58 %' in html
    )
    assert "Sounds different" in html and "Another recording than your copy" in html and "Replace anyway" in html


def test_cancel_and_scope(settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(settings)
    client = login(app)
    one = [("files", ("x.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    batch = batch_of(post_files(client, one, {"song": "spotify:s3"}))
    assert (
        client.post(f"/missing/upload/{batch}/import", data={"song_1": "spotify:nobody"}).status_code == 403
    )  # none of the user's songs
    assert client.post(f"/missing/upload/{batch}/cancel").status_code == 200
    assert not (filing.Paths(settings.library_dir.parent).inbox("upload") / batch).exists()
    viewer = login(app, "timon", admin=False)
    assert viewer.get("/missing/upload").status_code == 403  # no review permission
    assert "Upload files" not in viewer.get("/missing").text


def test_the_dialog_script_parses(settings: Settings, login: Callable[..., TestClient]) -> None:
    """The dialog's script builds a row's placeholder from one-line strings: an icon that brought a line break
    broke the whole script, and with it opening the dialog."""
    page = login(create_app(settings)).get("/quality").text
    script = page[page.index('<dialog id="upload"') :]
    assert """'<td><div class="sonar-ph"><svg class="echo ping" """ in script
    assert not re.search(r"'<[^'\n]*\n", script[: script.index("</script>")])  # (no string runs over a line)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_dialog_script_is_valid_javascript(settings: Settings, login, tmp_path: Path) -> None:
    page = login(create_app(settings)).get("/missing").text
    dialog = page[page.index('<dialog id="upload"') :]
    code = dialog[dialog.index("<script>") + len("<script>") : dialog.index("</script>")]
    (tmp_path / "dialog.js").write_text(code)
    checked = subprocess.run(["node", "--check", str(tmp_path / "dialog.js")], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr


def test_guess_by_title_and_length() -> None:
    songs = [
        {"key": "a", "artist": "Hurts", "title": "2 More - Radio Edit", "length": 211, "file": None, "close_match": 0},
        {"key": "b", "artist": "Hurts", "title": "Wonderful Life", "length": 220, "file": None, "close_match": 0},
    ]
    f = upload.File(1, "02 - 2 More.flac", seconds=211.2, artist="Hurts", title="2 More - Radio Edit")
    assert upload.guess(f, songs) == "a"
    assert upload.guess(upload.File(2, "track01.flac", seconds=100), songs) is None
    other = upload.File(3, "Passenger - 2 More.flac", seconds=211, artist="Passenger", title="2 More")
    assert upload.guess(other, songs) is None  # another artist's song of that title
    clashing = upload.File(4, "Clashing Kings - 2 More.flac", seconds=211)  # "Hurts" in no word of it
    assert upload.guess(clashing, [songs[0] | {"artist": "Ash"}]) is None  # "ash" inside "Clashing" is no artist


def test_a_file_naming_no_artist_is_found_by_its_whole_title_and_length() -> None:
    """Untagged, title-only name: the one song with that whole title and length (2 s); ambiguous or another
    artist named: none."""
    songs = [
        {"key": "f", "artist": "Ferrand", "title": "C'est Beau La Bourgeoisie (Edit)", "length": 252.3, "file": "x"},
        {
            "key": "d",
            "artist": "Discobitch",
            "title": "C'est beau la bourgeoisie - Radio Edit",
            "length": 211,
            "file": "y",
        },
    ]
    songs = [s | {"close_match": 0} for s in songs]
    wav = upload.File(
        1, "C'est Beau La Bourgeoisie (Edit).wav", path="/x/01 C'est Beau La Bourgeoisie (Edit).flac", seconds=252.3
    )
    assert upload.guess(wav, songs) == "f"
    assert (
        upload.guess(upload.File(2, "C'est Beau La Bourgeoisie.wav", seconds=252.3), songs) is None
    )  # not the whole title
    assert (
        upload.guess(upload.File(3, "C'est Beau La Bourgeoisie (Edit).wav", seconds=230), songs) is None
    )  # not as long
    twin = [*songs, songs[0] | {"key": "g", "artist": "Someone"}]
    assert upload.guess(wav, twin) is None  # two of that title and length: the length can't tell them apart
    named = upload.File(4, "Other - C'est Beau La Bourgeoisie (Edit).wav", seconds=252.3)
    assert upload.guess(named, songs) is None  # another artist named: not his song


def test_labels() -> None:
    song = {"key": "a", "artist": "Hurts", "title": "2 More", "length": 211, "file": None, "close_match": 0, "isrc": ""}
    f = upload.File(1, "x.flac", seconds=212, tier="lossless")
    assert upload.labels(f, song, upload.Fit(1, 0.95, 0.99))[0][:2] == ("Looks right", "ok")
    assert upload.labels(f, song, upload.Fit(1))[0][:2] == ("Looks right", "ok")  # no preview: the length
    off = upload.labels(upload.File(1, "x.flac", seconds=346, tier="fake"), song, upload.Fit(135, 0.55, 0.02))
    assert [t for t, _, _ in off] == ["2:15 longer", "Sounds different", "Fake FLAC"]
    assert off[1][2] == "Another recording than the release's (fingerprint 0.55, waveform 0.02)"
    master = upload.labels(f, song, upload.Fit(0, 0.96, 0.72))  # SpotiFLAC's other version under the ISRC
    assert [t for t, _, _ in master] == ["Other master or mix"]
    assert upload.labels(f, None, None)[0][0] == "No song found"
    have = song | {"file": "Hurts/Hurts - 2 More.mp3", "quality": "lossy-mid", "kbps": 160, "fake_source": None}
    copy = upload.compare(Paths(Path("/nowhere")), f, have)
    assert upload.labels(f, have, upload.Fit(0, 0.95, 0.99), copy)[0][:2] == ("Better than your 160 kbps", "ok")
    flac = have | {"quality": "lossless"}
    copy = upload.compare(Paths(Path("/nowhere")), f, flac)
    assert upload.labels(f, flac, None, copy)[0][:2] == ("Not better than your FLAC", "bad")
    assert not upload.importable(f, flac, copy)


def test_labels_against_your_copy() -> None:
    """No preview (no ISRC): your copy decides another recording. With a preview, unlike your copy or
    another master is only flagged (yours may be the wrong song)."""
    song = {"key": "soundcloud:1", "artist": "Mischluft", "title": "Bisschen Liebe", "length": 218, "isrc": None}
    have = song | {
        "file": "Mischluft/x.m4a",
        "close_match": 0,
        "quality": "lossy-mid",
        "kbps": 160,
        "fake_source": None,
    }
    f = upload.File(1, "x.flac", seconds=218, tier="lossless")
    copy = upload.compare(Paths(Path("/nowhere")), f, have)
    other = upload.Fit(0, None, None, 0.58, 0.04)
    assert [t for t, _, _ in upload.labels(f, have, other, copy)] == ["Better than your 160 kbps", "Sounds different"]
    assert (
        upload.labels(f, have, other, copy)[1][2]
        == "Another recording than your copy (fingerprint 0.58, waveform 0.04)"
    )
    assert not upload.importable(f, have, copy, other)
    unlike = upload.Fit(0, 0.95, 0.97, 0.6, 0.05)
    assert [t for t, _, _ in upload.labels(f, have, unlike, copy)][1:] == ["Unlike your copy"]
    assert upload.importable(f, have, copy, unlike)
    remaster = upload.Fit(0, None, None, 0.92, 0.75)
    assert upload.labels(f, have, remaster, copy)[1][1:] == (
        "warn",
        "The same recording, but its waveform is not your copy's",
    )
    assert len(upload.labels(f, have, upload.Fit(0, 0.95, 0.97, 0.92, 0.75), copy)) == 1  # yours is another master
    assert upload.labels(f, song | {"file": None, "close_match": 0}, upload.Fit(0))[0][2] == (
        "Length fits, audio not compared (no preview: the song has no ISRC)"
    )


def test_the_audio_check_by_reference() -> None:
    song = {"isrc": "", "file": "a/b.m4a", "close_match": 0}
    preview, mine = upload.checks(upload.Fit(0, None, None, 0.97, 0.75), song)
    assert preview[0] == "Preview" and preview[2:] == ([None, None], "the song has no ISRC", "")
    assert mine[0] == "Your copy" and mine[3] == ""
    assert [(text, grade) for text, grade, _ in mine[2]] == [("97 %", "ok"), ("75 %", "warn")]
    assert mine[2][1][2] == "Waveform against your copy: another master or mix"
    (only,) = upload.checks(upload.Fit(0, 0.62, None), song | {"isrc": "X", "file": None})  # a missing song
    assert only[2][0][:2] == ("62 %", "bad") and only[2][1] is None and only[3] == ""
    assert upload.checks(upload.Fit(0), song | {"isrc": "X"})[1][3] == "not readable"
    held = upload.checks(upload.Fit(0, preview_id=2132712637), song | {"isrc": "X"})[0]  # a preview, no scores
    assert held[3:] == ("file not comparable", "https://www.deezer.com/track/2132712637")
    held = upload.checks(upload.Fit(0, apple="https://music.apple.com/de/song/7"), song | {"isrc": "X"})[0]
    assert "on Apple Music, found by the song's names" in held[1] and held[4] == "https://music.apple.com/de/song/7"
    assert upload.checks(upload.Fit(0), song | {"isrc": "X", "file": None})[0][3] == (
        "neither Deezer nor Apple Music has one"
    )
    assert upload.checks(None, song) == []


def test_an_upload_much_quieter_than_your_copy_is_no_better(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """12 dB under your copy is no better however lossless; for a missing song it is only flagged, importable."""
    paths = Paths(tmp_path)
    (paths.tracks / "Gusted").mkdir(parents=True)
    (paths.tracks / "Gusted/Gusted - You Make Me.opus").write_bytes(b"x")
    monkeypatch.setattr(audio, "levels", lambda p: (-0.1, -9.5))  # the copy in the library
    monkeypatch.setattr(audio, "spectrum", lambda p: {"verdict": "ok"})
    song = {
        "key": "a",
        "artist": "Gusted",
        "title": "You Make Me",
        "length": 200,
        "close_match": 0,
        "file": "Gusted/Gusted - You Make Me.opus",
        "quality": "lossy-low",
        "kbps": 128,
        "fake_source": None,
    }
    quiet = upload.File(1, "x.flac", seconds=200, tier="lossless", peak=-12.1, rms=-21.6)
    copy = upload.compare(paths, quiet, song)
    assert copy is not None and not copy.better and copy.quieter == 12.1
    assert upload.labels(quiet, song, None, copy)[0][:2] == ("12 dB quieter than your copy", "bad")
    assert not upload.importable(quiet, song, copy)
    loud = upload.File(1, "x.flac", seconds=200, tier="lossless", peak=-0.1, rms=-9.8)
    assert upload.compare(paths, loud, song).better
    missing = song | {"file": None}
    assert ("Quiet: peaks at -12.1 dB", "warn") in [label[:2] for label in upload.labels(quiet, missing, upload.Fit(0))]
    assert upload.importable(quiet, missing, None)


def test_a_fake_flac_counts_by_its_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A fake FLAC from ~256 kbps beats a 123 kbps Opus of the same band; from ~128 kbps or a lower cutoff it
    does not; a lossy file needs a quarter more kbps."""
    paths = Paths(tmp_path)
    (paths.tracks / "Enmity").mkdir(parents=True)
    (paths.tracks / "Enmity/Enmity - Sex.opus").write_bytes(b"x")
    monkeypatch.setattr(audio, "spectrum", lambda p: {"verdict": "ok", "cutoff_hz": 20000, "drop_db": 46.0})
    opus = {
        "file": "Enmity/Enmity - Sex.opus",
        "quality": "lossy-low",
        "kbps": 123,
        "fake_source": None,
        "close_match": 0,
    }
    fake = upload.File(1, "x.flac", tier="fake", source="~256 kbps / V0", band=20000)
    assert upload.compare(paths, fake, opus).better
    assert upload.compare(
        paths, upload.File(1, "x.flac", tier="fake", source="~256 kbps / V0", band=19400), opus
    ).better
    assert not upload.compare(paths, upload.File(1, "x.flac", tier="fake", source="~128 kbps", band=16000), opus).better
    assert not upload.compare(
        paths, upload.File(1, "x.flac", tier="fake", source="~256 kbps / V0", band=18500), opus
    ).better
    assert upload.compare(paths, upload.File(1, "x.mp3", tier="lossy-high", kbps=320), opus).better
    assert not upload.compare(paths, upload.File(1, "x.mp3", tier="lossy-mid", kbps=150), opus).better  # barely more
    fake_copy = opus | {"quality": "fake", "kbps": 1100, "fake_source": "~128 kbps"}
    assert upload.compare(paths, upload.File(1, "x.mp3", tier="lossy-high", kbps=320), fake_copy).better


@pytest.mark.parametrize(
    ("name", "kbps", "better"),
    [
        ("honest.mp3", 320, True),  # LAME 320 from the master: up to 20.3 kHz
        ("honest-192.mp3", 192, True),  # up to 19 kHz
        ("from-128.mp3", 320, False),  # LAME 320 from a LAME 128: cut off at 17 kHz like your copy
        ("from-aac.mp3", 320, False),  # from an AAC 128: 17.5 kHz, not above yours
        ("from-96.mp3", 320, False),  # from 96 kbps: 15.5 kHz, below yours
    ],
)
def test_a_lossy_upload_counts_by_its_sound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, kbps: int, better: bool
) -> None:
    """A lossy upload is measured as your copy is: made from a lesser file, its bitrate does not count (real
    measurements of these encodes, against a LAME 128 copy)."""
    paths = Paths(tmp_path)
    (paths.tracks / "A").mkdir(parents=True)
    (paths.tracks / "A/A - Song.mp3").write_bytes(b"x")
    lossy = {"verdict": "lossy", "drop_db": 89.0}
    seen = {
        "A - Song.mp3": lossy | {"cutoff_hz": 17000, "source": "~160-192 kbps"},
        "honest.mp3": {"verdict": "ok", "cutoff_hz": 20300, "drop_db": 89.7},
        "honest-192.mp3": {"verdict": "ok", "cutoff_hz": 19000, "drop_db": 90.2},
        "from-128.mp3": lossy | {"cutoff_hz": 17000, "source": "~160-192 kbps"},
        "from-aac.mp3": lossy | {"cutoff_hz": 17500, "source": "~160-192 kbps"},
        "from-96.mp3": lossy | {"cutoff_hz": 15500, "source": "~128 kbps"},
    }
    monkeypatch.setattr(audio, "spectrum", lambda p: seen[p.name])
    song = {"file": "A/A - Song.mp3", "quality": "lossy-low", "kbps": 128, "fake_source": None, "close_match": 0}
    f = upload.File(1, name, path=tmp_path / name, tier="lossy-high", kbps=kbps)
    copy = upload.compare(paths, f, song)
    assert copy is not None and copy.better == better
    assert ("cut off like" in copy.why) == name.startswith("from-")


def test_a_better_copy_replaces_yours(settings: Settings, login: Callable[..., TestClient]) -> None:
    """A better upload replaces the library copy (an MP3) and takes over its name."""
    client = login(create_app(settings))
    assert 'hx-get="/missing/upload?song=spotify%3As1"' in client.get("/lists/spotify:playlist:AAA111").text
    assert "data-force-all hidden" in client.get("/missing/upload").text  # Replace all (shown once one is no better)
    one = [("files", ("Artist A - First Song.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    html = post_files(client, one)
    assert '<input type="hidden" name="song_1" value="spotify:s1">' in html and "you have it" in html
    assert "Better than your" in html
    done = client.post(f"/missing/upload/{batch_of(html)}/import", data={"song_1": "spotify:s1"}).text
    assert "Artist A – First Song: replaced the copy: Artist A/Artist A - First Song.flac" in done
    assert (settings.library_dir / "Artist A" / "Artist A - First Song.flac").is_file()
    assert not (settings.library_dir / "Artist A" / "Artist A - First Song.mp3").exists()  # retired
    con = db.connect(settings.db_path)
    assert (
        con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
        == "Artist A/Artist A - First Song.flac"
    )
    con.close()


def test_a_close_match_song_gets_its_own_file(settings: Settings, login: Callable[..., TestClient]) -> None:
    """An upload for a song covered by a close match is filed under its own name and clears the close match;
    the version is removed only when ticked."""
    con = db.connect(settings.db_path)
    version = settings.library_dir / "Artist C" / "Artist C - Gone Song (Club Mix).flac"
    version.parent.mkdir(parents=True, exist_ok=True)
    version.write_bytes(b"0123456789")
    with con:
        con.execute(
            "INSERT INTO files (path, size, mtime, duration, kbps, quality) VALUES ('Artist C/Artist C - Gone Song (Club Mix).flac', 10, 0, 300, 900, 'lossless')"
        )
        con.execute("""UPDATE songs SET file = 'Artist C/Artist C - Gone Song (Club Mix).flac', close_match = 1,
                       link = '["Artist C", "Gone Song (Club Mix)", 300]' WHERE key = 'spotify:s3'""")
    con.close()
    client = login(create_app(settings))
    one = [("files", ("Artist C - Gone Song.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    html = post_files(client, one)
    assert "covered by a close match" in html and 'name="remove_1"' in html and "Not better" not in html
    done = client.post(f"/missing/upload/{batch_of(html)}/import", data={"song_1": "spotify:s3", "remove_1": "1"}).text
    assert "Artist C – Gone Song: filed as Artist C/Artist C - Gone Song.flac" in done
    assert "Gone Song (Club Mix).flac: removed" in done and not version.exists()
    con = db.connect(settings.db_path)
    row = con.execute("SELECT file, close_match FROM songs WHERE key = 'spotify:s3'").fetchone()
    assert tuple(row) == ("Artist C/Artist C - Gone Song.flac", 0)  # its playlists play the song itself now
    con.close()


def test_an_upload_filed_as_a_close_match(settings: Settings, login: Callable[..., TestClient]) -> None:
    """A missing song's file can be filed as a close match under the name typed (by default what Spotify plays
    the song as): another version that plays in the song's place while the song itself is searched for. A name
    a library file has keeps the dialog open; a song with its own copy gets no close match."""
    con = db.connect(settings.db_path)
    plays = '{"key": "spotify:s3b", "artist": "moo", "artists": ["moo"], "title": "Gone Song", "length": 181}'
    with con:
        con.execute(
            "INSERT INTO availability VALUES ('spotify:s3', 'replaced', '', 'x', 'spotify:s3b', NULL, ?)", (plays,)
        )
    con.close()
    client = login(create_app(settings))
    one = [("files", ("Artist C - Gone Song.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    html = post_files(client, one)
    assert "data-close-match" in html and 'name="close_1" value="moo - Gone Song"' in html
    assert 'Spotify plays it as <a href="https://open.spotify.com/track/s3b"' in html and ">moo – Gone Song</a>" in html
    batch = batch_of(html)
    taken = settings.library_dir / "Artist A" / "Artist A - First Song.mp3"  # (the fixture's)
    r = client.post(
        f"/missing/upload/{batch}/import", data={"song_1": "spotify:s3", "close_1": "Artist A - First Song"}
    )
    assert r.status_code == 409 and "is already a file in your library" in r.json()["detail"] and taken.exists()
    done = client.post(f"/missing/upload/{batch}/import", data={"song_1": "spotify:s3", "close_1": "moo - Gone Song"})
    assert "Artist C – Gone Song: filed as a close match: moo/moo - Gone Song.flac" in done.text
    assert (settings.library_dir / "moo" / "moo - Gone Song.flac").is_file()
    con = db.connect(settings.db_path)
    row = con.execute("SELECT file, close_match, link FROM songs WHERE key = 'spotify:s3'").fetchone()
    assert tuple(row)[:2] == ("moo/moo - Gone Song.flac", 1) and row[2].startswith('["moo", "Gone Song", ')
    assert con.execute("SELECT matched FROM events ORDER BY id DESC LIMIT 1").fetchone()[0] == "close"
    con.close()
    html = post_files(
        client, [("files", ("Artist A - First Song.flac", b"fLaC", "audio/flac"))], {"song": "spotify:s1"}
    )
    assert "data-close-match" not in html  # s1 has its own copy
    r = client.post(f"/missing/upload/{batch_of(html)}/import", data={"song_1": "spotify:s1", "close_1": "X - Y"})
    assert r.status_code == 409 and "has its own copy" in r.json()["detail"]


def test_remove_a_close_match(settings: Settings, login: Callable[..., TestClient]) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "UPDATE songs SET close_match = 1, link = '[\"Artist A\", \"First Song\", 201]' WHERE key = 'spotify:s1'"
        )
    con.close()
    client = login(create_app(settings))
    page = client.get("/missing").text
    assert 'action="/songs/spotify:s1/close-remove"' in page
    r = client.post("/songs/spotify:s1/close-remove", follow_redirects=False)
    assert "removed" in r.headers["location"]
    assert not (settings.library_dir / "Artist A" / "Artist A - First Song.mp3").exists()
    con = db.connect(settings.db_path)
    assert tuple(con.execute("SELECT file, close_match, link FROM songs WHERE key = 'spotify:s1'").fetchone()) == (
        None,
        0,
        None,
    )
    con.close()


def test_files_added_one_by_one(tmp_path: Path) -> None:
    """Files added one at a time get the next number; a cancelled batch takes none."""
    paths = Paths(tmp_path)
    batch = upload.start(paths)
    import io

    first = upload.add(paths, batch, "a.flac", io.BytesIO((AUDIO / "silence.flac").read_bytes()))
    second = upload.add(paths, batch, "b.txt", io.BytesIO(b"not audio"))
    assert (first.n, second.n) == (1, 2) and not first.error and second.error
    assert [f.n for f in upload.files(paths, batch)] == [1, 2]
    upload.cancel(paths, batch)
    with pytest.raises(ValueError):
        upload.add(paths, batch, "c.flac", io.BytesIO(b"x"))


def test_an_upload_is_assigned_by_its_tags(settings: Settings) -> None:
    """SPOTIFY_TRACK_ID names the song (also a relinked one), else the ISRC."""
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET isrc = 'GBX1' WHERE key = 'spotify:s2'")
        con.execute("INSERT INTO availability VALUES ('spotify:s1', 'replaced', '', 'x', 'spotify:s1b', NULL, NULL)")
    songs = {r["key"]: r for r in con.execute("SELECT * FROM songs")}
    f = upload.File(1, "whatever.flac", Path("/x/whatever.flac"))
    assert upload.tagged(con, f, songs) is None
    assert upload.tagged(con, upload.File(1, "x", spotify_id="s2"), songs) == "spotify:s2"
    assert upload.tagged(con, upload.File(1, "x", spotify_id="s1b"), songs) == "spotify:s1"  # relinked
    assert upload.tagged(con, upload.File(1, "x", isrc="GBX1"), songs) == "spotify:s2"
    assert upload.tagged(con, upload.File(1, "x", spotify_id="zzz", isrc="NONE"), songs) is None
    con.close()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_against_your_copy_by_its_audio(tmp_path: Path) -> None:
    """The same audio in another codec scores as the release's preview would; another song's audio does not."""
    tones = {
        "a": "sin(2*PI*(220+55*mod(floor(t*2),7))*t)*0.4+0.2*sin(2*PI*(440+110*mod(floor(t*3),5))*t)",
        "b": "sin(2*PI*(330+40*mod(floor(t*5),9))*t)*0.4+0.2*sin(2*PI*(150+70*mod(floor(t*1.5),4))*t)",
    }
    for name, expr in tones.items():
        tone = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc='{expr}':d=60:s=44100"]
        subprocess.run([*tone, str(tmp_path / f"{name}.flac")], check=True)
    copy = tmp_path / "a.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "a.flac"), "-b:a", "128k", str(copy)], check=True)
    fp, wave = identity.against(tmp_path / "a.flac", copy)
    assert fp >= identity.SAME and wave >= identity.WAVE_SAME
    fp, wave = identity.against(tmp_path / "b.flac", copy)
    assert fp <= identity.OTHER and wave < upload.WAVE_OTHER
    assert identity.against(tmp_path / "a.flac", tmp_path / "gone.m4a") == (None, None)


def test_the_artists_own_release_is_the_best_there_is(settings: Settings, login: Callable[..., TestClient]) -> None:
    """The artist's free download, even lossy, is the best there is (off the Buy list, out of the FLAC
    upgrade) unless Bandcamp sells it; Try again lifts it."""
    from echolot import db
    from echolot.jobs import acquire
    from echolot.library import origin
    from echolot.web import stats

    gate = "https://hypeddit.com/up/trancetune"
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO free_links (song_key, url, site, checked) VALUES ('soundcloud:1001', ?, 'Hypeddit', '')",
            (gate,),
        )
        con.execute("UPDATE files SET quality = 'lossy-high', tier = 'lossy-high' WHERE path LIKE 'Uploader/%'")
    con.close()
    client = login(create_app(settings))
    files = [("files", ("Uploader - Trance Tune.mp3", (AUDIO / "silence.flac").read_bytes(), "audio/mpeg"))]
    html = post_files(client, files, {"song": "soundcloud:1001"})
    assert '<option value="free" selected>Hypeddit: the artist&#39;s free download</option>' in html
    con = db.connect(settings.db_path)
    try:
        assert "soundcloud:1001" in {r["key"] for r in stats.buy(con)}  # before the note
        assert "soundcloud:1001" in {r["key"] for r in acquire._upgradable(con)}
        file = con.execute("SELECT file FROM songs WHERE key = 'soundcloud:1001'").fetchone()[0]
        origin.note(con, "soundcloud:1001", file, "free")
        assert "soundcloud:1001" not in {r["key"] for r in stats.buy(con)}
        best = dict((k, n) for k, _, n in stats.best_tiers(con))
        assert best["best"] >= 1 and "soundcloud:1001" in {r[0] for r in con.execute(origin.BEST)}
        assert "soundcloud:1001" not in {r["key"] for r in acquire._upgradable(con)}  # not searched for more
        assert "The artist&#39;s own release (Hypeddit" in client.get("/lists/soundcloud:someone/likes").text
        assert client.post("/songs/soundcloud%3A1001/origin-again").status_code == 200
        assert not con.execute("SELECT 1 FROM origins").fetchone()
        assert "soundcloud:1001" in {r["key"] for r in stats.buy(con)}  # back on the Buy list, searched again
        assert "soundcloud:1001" in {r["key"] for r in acquire._upgradable(con)}
        origin.note(con, "soundcloud:1001", "Uploader/other.flac", "free")  # another file than the song's
        assert not con.execute(origin.BEST).fetchall()
        with con:
            con.execute(
                "INSERT INTO bandcamp (song_key, url, artist, title, price, currency, checked) VALUES "
                "('soundcloud:1001', 'https://up.bandcamp.com/track/tune', 'Up', 'Tune', 1.5, 'EUR', '')"
            )
        origin.note(con, "soundcloud:1001", file, "free")
        assert not con.execute(origin.BEST).fetchall()  # Bandcamp sells it (lossless): better than the free MP3
        origin.note(con, "soundcloud:1001", file, "bought")
        assert con.execute(origin.BEST).fetchall()  # bought there: that offer's own file
    finally:
        con.close()


def test_an_import_notes_where_the_file_came_from(settings: Settings, login: Callable[..., TestClient]) -> None:
    """The From field notes the origin for the song's new file and puts the link in History."""
    from echolot import db

    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO free_links (song_key, url, site, checked) VALUES ('spotify:s3', 'https://hypeddit.com/c/gone', 'Hypeddit', '')"
        )
    con.close()
    client = login(create_app(settings))
    files = [("files", ("Artist C - Gone Song.flac", (AUDIO / "silence.flac").read_bytes(), "audio/flac"))]
    batch = batch_of(post_files(client, files))
    client.post(f"/missing/upload/{batch}/import", data={"song_1": "spotify:s3", "from_1": "free"})
    con = db.connect(settings.db_path)
    try:
        row = con.execute(
            "SELECT o.kind, o.site, o.file = s.file FROM origins o JOIN songs s ON s.key = o.song_key"
        ).fetchone()
        assert tuple(row) == ("free", "Hypeddit", 1)
        e = con.execute("SELECT url FROM events WHERE song = 'spotify:s3' ORDER BY id DESC").fetchone()
        assert e[0] == "https://hypeddit.com/c/gone"
    finally:
        con.close()


def test_an_uploaded_json_is_no_record_of_the_batch(settings: Settings) -> None:
    """Only the batch's own numbered records count, and only for files inside the batch: an upload named
    "x.json" (saved as "01 x.json") can't make the import file another path."""
    paths = Paths(settings.library_dir.parent)
    batch = upload.start(paths)
    d = upload.folder(paths, batch)
    (d / "01 evil.json").write_text('{"n": 9, "name": "x", "path": "/etc/hostname"}')
    (d / "02.json").write_text('{"n": 2, "name": "y", "path": "/etc/hostname"}')
    found = upload.files(paths, batch)
    assert [f.n for f in found] == [2] and found[0].path is None


def test_each_file_of_a_batch_keeps_its_own_close_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A close match chosen for a later file of the batch stays one, after a song covered by a close match too."""
    monkeypatch.setattr("echolot.library.upload.finish", lambda *a, **k: None)
    paths = Paths(tmp_path / "music")
    paths.create()
    db.init(tmp_path / "data" / "echolot.db")
    con = db.connect(tmp_path / "data" / "echolot.db")
    remix = paths.tracks / "Artist A" / "Artist A - One (Remix).mp3"
    remix.parent.mkdir(parents=True)
    remix.write_bytes(b"not really audio")
    covered = ("Artist A/Artist A - One (Remix).mp3", '["Artist A", "One (Remix)", 1]')
    sql = "INSERT INTO songs (key, service, artist, title, length) VALUES (?, 'spotify', ?, ?, 1)"
    with con:
        con.execute(sql, ("spotify:one", "Artist A", "One"))
        con.execute(sql, ("spotify:two", "Artist B", "Two"))
        con.execute("UPDATE songs SET file = ?, close_match = 1, link = ? WHERE key = 'spotify:one'", covered)
    batch = upload.start(paths)
    for name in ("a.flac", "b.flac"):
        upload.add(paths, batch, name, io.BytesIO((AUDIO / "silence.flac").read_bytes()))
    chosen = {1: "spotify:one", 2: "spotify:two"}
    v = vault.Vault.from_env(tmp_path / "data", {})
    upload.import_files(con, paths, v, batch, chosen, close={2: ("Artist B", "Two (Live Version)")})
    row = con.execute("SELECT file, close_match FROM songs WHERE key = 'spotify:two'").fetchone()
    assert tuple(row) == ("Artist B/Artist B - Two (Live Version).flac", 1)
    con.close()


def test_an_upload_is_not_another_versions_file_of_the_same_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The song is the short one, the library has the long "(Original Mix)": the upload is filed, not a duplicate."""
    monkeypatch.setattr("echolot.library.upload.finish", lambda *a, **k: None)
    monkeypatch.setattr(audio, "prepare", lambda p, keep=False: audio.Prepared(p, False, {"verdict": "ok"}))
    paths = Paths(tmp_path / "music")
    paths.create()
    db.init(tmp_path / "data" / "echolot.db")
    con = db.connect(tmp_path / "data" / "echolot.db")
    songs = {"spotify:long": ("Megator (Original Mix)", 419), "spotify:short": ("Megator", 330)}
    sql = "INSERT INTO songs (key, service, artist, title, length) VALUES (?, 'spotify', 'Yahel', ?, ?)"
    with con:
        con.executemany(sql, [(key, *names) for key, names in songs.items()])
    for key, (title, seconds) in songs.items():
        batch = upload.start(paths)
        upload.add(paths, batch, f"Yahel - {title}.wav", io.BytesIO(silence(seconds)))
        upload.import_files(con, paths, vault.Vault.from_env(tmp_path / "data", {}), batch, {1: key})
    held = "SELECT s.key, f.duration FROM songs s JOIN files f ON f.path = s.file"
    assert {k: round(d) for k, d in con.execute(held)} == {"spotify:long": 419, "spotify:short": 330}
    con.close()


def silence(seconds: int) -> bytes:
    """A silent WAV (100 frames per second)."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(100)
        w.writeframes(b"\x80" * 100 * seconds)
    return out.getvalue()


def test_a_long_name_beyond_latin_letters_is_uploaded(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    batch = upload.start(paths)
    upload.add(paths, batch, "\u6f22" * 100 + ".wav", io.BytesIO(silence(1)))
    assert len([p for p in upload.folder(paths, batch).iterdir() if p.suffix == ".wav"]) == 1
