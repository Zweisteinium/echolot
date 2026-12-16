"""The player: a list's queue, a song's file, picture and feel, and what its page frame needs of every answer."""

import sqlite3
from collections.abc import Callable
from contextlib import closing

import pytest
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.requests import Request

from echolot.config import Settings
from echolot.library import audio
from echolot.web import access, create_app

LIKES = "spotify:likes:1"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32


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
    assert nothing.status_code == 404 and nothing.json()["detail"] == "No song of this list is in the library yet."
    assert client.get("/player/queue", params={"list": "spotify:playlist:none"}).status_code == 404
    assert client.get("/player/queue", params={"song": "spotify:s3"}).status_code == 404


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
    assert client.get("/player/cover", params={"song": "spotify:s1"}).status_code == 404  # (none in the file)
    monkeypatch.setattr(audio, "picture", lambda path: JPEG if path.name.endswith("First Song.mp3") else None)
    picture = client.get("/player/cover", params={"song": "spotify:s1"})
    assert picture.content == JPEG and picture.headers["content-type"] == "image/jpeg"
    assert picture.headers["cache-control"] == "private, max-age=86400"
    assert client.get("/player/cover", params={"song": "spotify:s2"}).status_code == 404


def test_a_songs_feel_comes_from_the_file_beside_the_database(client: TestClient, settings: Settings) -> None:
    empty = client.get("/player/feel", params={"song": "spotify:s1"})
    assert empty.json() == {} and empty.headers["content-type"] == "application/json"  # (no file: by ear)
    with closing(sqlite3.connect(settings.data_dir / "feel.db")) as store, store:
        store.execute("CREATE TABLE feel (key TEXT PRIMARY KEY, data TEXT NOT NULL) WITHOUT ROWID")
        store.execute("INSERT INTO feel VALUES (?, ?)", ("spotify:s1", '{"v":1,"bpm":128,"genre":"House"}'))
    saved = client.get("/player/feel", params={"song": "spotify:s1"})
    assert saved.json() == {"v": 1, "bpm": 128, "genre": "House"}
    assert saved.headers["cache-control"] == "private, max-age=600"
    assert client.get("/player/feel", params={"song": "spotify:s2"}).json() == {}  # (not in it)
    assert client.get("/player/feel", params={"song": "spotify:s3"}).status_code == 404  # (no file to play)
    (settings.data_dir / "feel.db").write_bytes(b"not a database")
    assert client.get("/player/feel", params={"song": "spotify:s1"}).json() == {}


def test_only_their_own_songs_play(settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(settings)
    login(app)
    guest = login(app, "guest", admin=False)  # follows no list
    assert guest.get("/player/queue", params={"list": LIKES}).status_code == 404
    assert guest.get("/player/queue", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/audio", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/cover", params={"song": "spotify:s1"}).status_code == 404
    assert guest.get("/player/feel", params={"song": "spotify:s1"}).status_code == 404
    stranger = TestClient(app).get("/player/audio", params={"song": "spotify:s1"}, follow_redirects=False)
    assert stranger.status_code != 200


def test_pages_carry_the_player(client: TestClient) -> None:
    page = client.get(f"/lists/{LIKES}")
    assert 'id="playbar"' in page.text and 'id="stage"' in page.text and "/static/player.js?v=" in page.text
    assert 'data-visualizer="/static/visualizer.js?v=' in page.text
    assert 'data-feel="/static/feel.js?v=' in page.text and 'data-figures="/static/figures.js?v=' in page.text
    assert f'<button type="button" data-player-list="{LIKES}"' in page.text  # Play, in the head
    assert page.text.count('class="row-play"') == 2  # a song with a file plays from its number, a missing one not
    assert f'data-player-list="{LIKES}" data-player-song="spotify:s2"' in page.text
    assert page.headers["x-frame-options"] == "SAMEORIGIN"  # (the player frames Echolot's own pages)
    panel = client.get("/song", params={"key": "spotify:s1"}, headers={"HX-Request": "true"}).text
    assert 'data-player-song="spotify:s1"' in panel
    missing = client.get("/song", params={"key": "spotify:s3"}, headers={"HX-Request": "true"}).text
    assert "data-player-song" not in missing
    login_page = TestClient(client.app).get("/login").text
    assert 'id="playbar"' not in login_page and "window.top.location.replace(location.href)" in login_page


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
