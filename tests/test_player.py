"""The player: a list's queue, a song's file, picture, waveform and feel, and what its page frame needs of every answer."""

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.requests import Request

from echolot import db
from echolot.config import Settings
from echolot.library import audio
from echolot.web import access, create_app, player

LIKES = "spotify:likes:1"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
FOUND = {"artist": "Artist F", "title": "Found Song", "cover": "https://cdn-images.dzcdn.net/images/cover/c/250.jpg"}


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


def test_a_list_plays_its_songs_that_have_a_file(client: TestClient) -> None:
    queue = client.get("/player/queue", params={"list": LIKES, "song": "spotify:s2"}).json()
    assert queue["title"] == "Liked Songs" and queue["start"] == 1  # (s3 is missing: not in it)
    assert [(s["key"], s["artist"], s["quality"]) for s in queue["songs"]] == [
        ("spotify:s1", "Artist A", "Lossy"),
        ("spotify:s2", "Artist B", "Fake FLAC"),
    ]
    assert queue["songs"][0]["v"] != queue["songs"][1]["v"]  # (each file its own address)
    assert client.get("/player/queue", params={"list": LIKES}).json()["start"] == 0
    one = client.get("/player/queue", params={"song": "soundcloud:1001"}).json()
    assert [s["title"] for s in one["songs"]] == ["Trance Tune"] and one["title"] == ""
    nothing = client.get("/player/queue", params={"list": "spotify:playlist:BBB222"})
    assert nothing.status_code == 404 and nothing.json()["detail"] == "No song of this playlist is in the library yet."
    assert client.get("/player/queue", params={"list": "spotify:playlist:none"}).status_code == 404
    assert client.get("/player/queue", params={"song": "spotify:s3"}).status_code == 404


def test_a_file_changed_in_place_gets_a_new_address(client: TestClient, settings: Settings) -> None:
    """A song has one address in a list and alone. A file changed at its path (the covers job replaced the
    uploader's compilation cover) gets a new one once the library's scan sees it: the browser kept the old
    picture a day, and the old waveform a year, by the address."""
    listed = client.get("/player/queue", params={"list": LIKES}).json()["songs"][0]
    alone = client.get("/player/queue", params={"song": "spotify:s1"}).json()["songs"][0]
    assert listed["key"] == "spotify:s1" and listed["v"] == alone["v"]
    with db.connect(settings.db_path) as con:
        con.execute("UPDATE files SET mtime = mtime + 60 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    again = client.get("/player/queue", params={"song": "spotify:s1"}).json()["songs"][0]
    assert again["v"] != alone["v"]


def test_a_song_plays_from_its_file_and_seeks_in_it(client: TestClient) -> None:
    whole = client.get("/player/audio", params={"song": "spotify:s1"})
    assert whole.status_code == 200 and whole.content == b"0123456789"
    assert whole.headers["content-type"] == "audio/mpeg" and whole.headers["accept-ranges"] == "bytes"
    part = client.get("/player/audio", params={"song": "spotify:s2"}, headers={"Range": "bytes=2-5"})
    assert part.status_code == 206 and part.content == b"2345" and part.headers["content-type"] == "audio/flac"
    assert part.headers["content-range"] == "bytes 2-5/10"
    assert client.get("/player/audio", params={"song": "spotify:s3"}).status_code == 404  # missing
    assert client.get("/player/audio", params={"song": "spotify:nothing"}).status_code == 404


def test_a_songs_picture_is_its_files(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    none = client.get("/player/cover", params={"song": "spotify:s1"})
    assert none.status_code == 404 and none.headers["cache-control"] == "private, max-age=86400"  # (none in the file)
    monkeypatch.setattr(audio, "picture", lambda path: JPEG if path.name.endswith("First Song.mp3") else None)
    picture = client.get("/player/cover", params={"song": "spotify:s1"})
    assert picture.content == JPEG and picture.headers["content-type"] == "image/jpeg"
    assert picture.headers["cache-control"] == "private, max-age=86400"
    assert client.get("/player/cover", params={"song": "spotify:s2"}).status_code == 404


def test_a_file_without_a_picture_shows_the_pages_one(client: TestClient, settings: Settings) -> None:
    """Its own release's cover, else the picture Search showed of a song got there, by its address: the browser
    has it already. For an hour: the covers job may give the file its own."""
    with db.connect(settings.db_path) as con:
        release = "INSERT INTO song_releases (song_key, album_id, album, image, how, checked) VALUES (?, ?, ?, ?, ?, ?)"
        con.execute(release, ("spotify:s2", "al1", "An Album", "https://i.scdn.co/image/a1", "isrc", "2026-12-17"))
        found = "INSERT INTO discover_songs (id, data, seen) VALUES ('ex-f00', ?, '2026-12-17')"
        con.execute(found, (json.dumps(FOUND),))
        assert player.shown(con, "discover:f00") == FOUND["cover"] and player.shown(con, "discover:other") is None
        con.execute(release, ("discover:f00", "deezer:7", "Found Song", "https://cdn/f.jpg", "deezer", "2026-12-18"))
        assert player.shown(con, "discover:f00") == "https://cdn/f.jpg"  # (its file's, not the one Search showed)
    lent = client.get("/player/cover", params={"song": "spotify:s2"}, follow_redirects=False)
    assert lent.status_code == 307 and lent.headers["location"] == "https://i.scdn.co/image/a1"
    assert lent.headers["cache-control"] == "private, max-age=3600"


def test_a_file_that_does_not_decode_has_no_waveform(client: TestClient) -> None:
    flat = client.get("/player/wave", params={"song": "spotify:s1"})  # (not real audio)
    assert flat.json() == [] and flat.headers["cache-control"] == "private, max-age=600"
    assert client.get("/player/wave", params={"song": "spotify:s3"}).status_code == 404


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_songs_waveform_follows_its_loudness(client: TestClient, settings: Settings) -> None:
    """A quiet half, then a loud one: 400 levels, the loud half at the top, kept a year by its address."""
    assert settings.library_dir is not None
    song = settings.library_dir / "Artist B/Artist B - Second Song.flac"
    tone = "sine=f=220:d=4,volume=0.1[a];sine=f=220:d=4,volume=0.8[b];[a][b]concat=n=2:v=0:a=1"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", tone, "-c:a", "flac", str(song)], check=True)
    answer = client.get("/player/wave", params={"song": "spotify:s2"})
    levels = answer.json()
    assert len(levels) == 400 and answer.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert max(levels[:190]) < 25 and min(levels[210:]) > 95


def test_a_songs_lyrics_come_from_its_file(client: TestClient, settings: Settings) -> None:
    """With their times where they have some, as they are where not (the page puts them in as text)."""
    assert settings.library_dir is not None
    song = settings.library_dir / "Artist B/Artist B - Second Song.flac"
    ask = {"song": "spotify:s2"}
    nothing = client.get("/player/lyrics", params=ask)  # (not even an audio file)
    assert nothing.json() == {"synced": False, "lines": []}
    shutil.copy(Path(__file__).parent / "fixtures/audio/silence.flac", song)
    assert audio.write_lyrics(song, "[00:01.00]One & <i>two</i>\r\n[00:02.50]Three")
    synced = client.get("/player/lyrics", params=ask)
    assert synced.json() == {"synced": True, "lines": [[1.0, "One & <i>two</i>"], [2.5, "Three"]]}
    assert synced.headers["cache-control"] == "private, max-age=600"
    assert synced.headers["content-type"] == "application/json"
    assert audio.write_lyrics(song, "One\nTwo")
    assert client.get("/player/lyrics", params=ask).json() == {"synced": False, "lines": [[None, "One"], [None, "Two"]]}
    assert client.get("/player/lyrics", params={"song": "spotify:s3"}).status_code == 404  # missing


def test_only_their_own_songs_play(settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(settings)
    login(app)
    guest = login(app, "guest", admin=False)  # follows no list
    assert guest.get("/player/queue", params={"list": LIKES}).status_code == 404
    assert guest.get("/player/queue", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/audio", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/cover", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/feel", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/lyrics", params={"song": "spotify:s1"}).status_code == 404
    for what in ("audio", "lyrics"):
        stranger = TestClient(app).get(f"/player/{what}", params={"song": "spotify:s1"}, follow_redirects=False)
        assert stranger.status_code != 200


def test_pages_carry_the_player(client: TestClient) -> None:
    page = client.get(f"/lists/{LIKES}")
    assert 'id="playbar"' in page.text and 'id="stage"' in page.text and "/static/player.js?v=" in page.text
    assert 'data-visualizer="/static/visualizer.js?v=' in page.text
    assert 'data-feel="/static/feel.js?v=' in page.text and 'data-figures="/static/figures.js?v=' in page.text
    assert 'data-ear="/static/ear.js?v=' in page.text
    assert page.text.count('data-player="up-next"') == 3  # the line's Queue key, the menu's, the queue's Close
    assert page.text.count('class="icon-button playbar-menu" data-song-menu=""') == 1  # and the song's menu
    assert page.text.count('data-dialog="shortcuts"') == 1 and '<dialog id="shortcuts"' in page.text
    assert 'data-themes="/static/themes.js?v=' in page.text and 'data-festival="/static/festival.js?v=' in page.text
    assert 'data-places="/static/places.js?v=' in page.text and 'data-gear="/static/gear.js?v=' in page.text
    assert 'data-ships="/static/ships.js?v=' in page.text
    themes = re.findall(r'<input type="radio" name="theme" value="(\w*)">', page.text)
    assert themes == ["", "festival", "lab", "fluid"]  # (T goes through them in this order)
    assert f'<button type="button" class="primary" data-player-list="{LIKES}"' in page.text  # Play, in the head
    assert page.text.count(f'data-queue-list="{LIKES}"') == 2  # Play next and Add to queue, in the More menu
    assert page.text.count('class="row-play"') == 2  # a song with a file plays from its number, a missing one not
    assert f'data-player-list="{LIKES}" data-player-song="spotify:s2"' in page.text
    assert page.headers["x-frame-options"] == "SAMEORIGIN"  # (the player frames Echolot's own pages)
    panel = client.get("/song", params={"key": "spotify:s1"}, headers={"HX-Request": "true"}).text
    assert "First Song" in panel and "data-player-song" not in panel  # (the row and the player bar have the keys)
    login_page = TestClient(client.app).get("/login").text
    assert 'id="playbar"' not in login_page and "window.top.location.replace(location.href)" in login_page


def test_the_stage_offers_every_choice_the_player_keeps(client: TestClient) -> None:
    """player.js keeps a choice only if the stage's form offers it, so a field it asks for must be there."""
    page, script = client.get("/").text, client.get("/static/player.js").text
    for form, asked in (
        ("stage-visual", script.split("const visuals =")[1]),
        ("stage-settings", script.split("const setup =")[1]),
    ):
        names = set(re.findall(r'\bone\("(\w+)"', asked.split("  };")[0]))
        fields = set(re.findall(r'name="(\w+)"', page.split(f'id="{form}"')[1].split("</form>")[0]))
        assert len(names) >= 3 and names <= fields, form
    assert 'offered("stage-visual", "look"' in script and '<select name="look">' in page


def test_a_kept_queue_knows_its_user(settings: Settings, login: Callable[..., TestClient]) -> None:
    """The queue kept in the browser names its user: the page tells the player who that is, and the script in the
    head leaves room for the line only for them."""
    app = create_app(settings)
    pages = [login(app).get("/").text, login(app, "timon").get("/").text]
    users = [re.search(r'id="playbar"[^>]* data-user="(\d+)"', page)[1] for page in pages]
    assert users[0] != users[1]
    assert all(f'kept?.user === "{user}"' in page for user, page in zip(users, pages, strict=True))
    assert "echolot:player:kept" not in TestClient(app).get("/login").text


def test_the_shortcuts_are_the_keys_the_player_takes(client: TestClient) -> None:
    """Each letter the dialog lists is one player.js or songmenu.js acts on, and the other way."""
    page = client.get("/").text
    dialog = page.split('<dialog id="shortcuts"')[1].split("<h3>Review</h3>")[0]
    listed = {key.lower() for key in re.findall(r"<kbd>([A-Z])</kbd>", dialog)}
    script = client.get("/static/player.js").text.split("listed in _player.html #shortcuts")[1]
    menu = client.get("/static/songmenu.js").text.split("listed in _player.html #shortcuts")[1]
    song = set(re.findall(r'"([a-z])"', menu.split(".includes(key)")[0]))
    assert song == {"n", "a", "p", "h", "i"} and listed == set(re.findall(r'key === "([a-z])"', script)) | song


def test_the_shortcuts_can_be_turned_off(client: TestClient) -> None:
    """All, without the letters or none: every script that hears a key for the whole page asks page.js first."""
    page = client.get("/").text
    choice = page.split('class="shortcuts-choice"')[1].split("</fieldset>")[0]
    assert re.findall(r'name="shortcut-keys" value="(\w+)"', choice) == ["all", "basic", "off"]
    assert 'dataset.keys = localStorage.getItem("echolot:keys")' in page.split("</head>")[0]  # (before it shows)
    dialog = page.split('<dialog id="shortcuts"')[1].split("</dialog>")[0]
    assert '<div class="letters"><dt><kbd>M</kbd>' in dialog and "<div><dt><kbd>Space</kbd>" in dialog
    for script in ("player.js", "songmenu.js", "quick.js"):
        assert "!window.shortcut(e)" in client.get(f"/static/{script}").text, script
    assert (
        'contains("quick-open") && !e.target.closest?.(".pop-menu")) return false' in client.get("/static/page.js").text
    )


def test_a_double_click_plays_a_row_on_every_page(client: TestClient) -> None:
    """The player hears it for the whole page. It finds the play button of each kind of song row."""
    script = client.get("/static/player.js").text
    found = script.split('addEventListener("dblclick"')[1].split("querySelector(")[1].split(")")[0]
    templates = Path(player.__file__).parent / "templates"
    for name in ("library_rows", "list_rows", "release_songs", "folder_rows", "discover_macros"):
        buttons = re.findall(r'<button [^>]*class="([\w-]+)" data-player-', (templates / f"_{name}.html").read_text())
        assert buttons and all(f".{b}" in found for b in buttons), name


def _asked(dest: str) -> Request:
    headers = [(b"host", b"echolot.test"), (b"sec-fetch-dest", dest.encode())]
    scope = {"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": headers, "scheme": "http"}
    return Request(scope)


def test_a_framed_page_sent_to_another_site_takes_the_whole_window() -> None:
    away = RedirectResponse("https://accounts.spotify.test/authorize?state=a1", 303)
    away.set_cookie("state", "abc")
    out = access._out_of_frame(_asked("iframe"), away)
    assert out.status_code == 200 and out.headers["x-frame-options"] == "SAMEORIGIN"
    there = b'"https://accounts.spotify.test/authorize?state=a1"'
    assert out.body == b"<!doctype html><script>top.location.replace(" + there + b")</script>"
    assert out.headers.getlist("set-cookie") == away.headers.getlist("set-cookie")  # (the login's state goes along)
    assert access._out_of_frame(_asked("document"), away) is away  # not framed: as ever
    for here in ("/library", "http://echolot.test/playlists"):
        stays = RedirectResponse(here, 303)
        assert access._out_of_frame(_asked("iframe"), stays) is stays


def test_search_plays_a_file_as_a_song_of_the_users(settings: Settings) -> None:
    """A library file Search finds plays as a song of the user's lists (stats.playing_files) where one has it,
    else as the file itself: every file the library has plays. A path the library lacks plays nothing."""
    from echolot import db
    from echolot.web import stats

    con = db.connect(settings.db_path)
    first = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
    assert stats.playing_files(con, [first, first, "Nobody/Nobody - Nothing.flac"], 1) == {first: "spotify:s1"}
    assert stats.playing_files(con, [first], None) == {first: "spotify:s1"}  # (an admin's view of everyone's)
    assert stats.playing_files(con, [first], 999) == {first: stats.FILE + first}  # (on no list of theirs)
    assert stats.playing_files(con, [], 1) == {}
    con.close()


def test_a_library_file_always_plays(settings: Settings, login: Callable[..., TestClient]) -> None:
    """A file no song of the user's lists has (its song left them all, or it never had one) plays by its own key,
    for every user: Search shows it in the library, so its ▶ never plays a preview of it. It is named as a song
    that has it names it, else by its place; its panel is that song's. A path the library lacks plays nothing."""
    from echolot.web import stats

    gone, alone = "Artist A/Artist A - First Song.mp3", "Psy/Psy - Gangnam Style.flac"
    (settings.library_dir / "Psy").mkdir()
    (settings.library_dir / alone).write_bytes(b"fLaC whole")
    with db.connect(settings.db_path) as con:
        con.execute("DELETE FROM list_songs WHERE song_key = 'spotify:s1'")  # (its like was taken back)
        con.execute("INSERT INTO files VALUES (?, 10, 1, 219.5, 1095, 'lossless', NULL, 'lossless')", (alone,))
        assert stats.playing_files(con, [gone, alone], 1) == {gone: stats.FILE + gone, alone: stats.FILE + alone}
    guest = login(create_app(settings), "guest", admin=False)
    for path, names in ((gone, ("Artist A", "First Song")), (alone, ("Psy", "Gangnam Style"))):
        (entry,) = guest.get("/player/queue", params={"song": stats.FILE + path}).json()["songs"]
        assert (entry["key"], entry["artist"], entry["title"]) == (stats.FILE + path, *names)
    assert entry["quality"] == "FLAC" and entry["length"] == 219.5
    assert guest.get("/player/audio", params={"song": stats.FILE + alone}).content == b"fLaC whole"
    assert guest.get("/player/feel", params={"song": stats.FILE + alone}).json() == {}  # (by ear: no song of it)
    assert guest.get("/player/lyrics", params={"song": stats.FILE + alone}).json()["lines"] == []
    owner = login(create_app(settings))
    panel = owner.get("/song", params={"key": stats.FILE + gone}, headers={"HX-Request": "true"})
    assert panel.status_code == 200 and "First Song" in panel.text
    for wrong in ("Nobody/Nobody - Nothing.flac", "../outside.flac", ""):
        assert guest.get("/player/audio", params={"song": stats.FILE + wrong}).status_code == 404


def test_the_queue_opens_beside_every_page(client: TestClient) -> None:
    """The line's key opens the queue beside the page, without the visualizer; its rows move by drag or arrow keys."""
    for url in ("/", "/library", f"/lists/{LIKES}"):
        page = client.get(url).text
        assert page.count('id="queue-side"') == 1 and 'id="queue-keys"' in page and "drag-handle" in page
    source = (Path(player.__file__).parent / "static" / "player.js").read_text()
    assert 'act === "up-next") openSide()' in source and "P.move(" in source
