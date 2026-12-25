"""The pages' pictures in the size they are shown at (web/pictures), and what the browser gets compressed."""

import gzip
import shutil
import subprocess
from collections.abc import Callable

import brotli
import pytest
from fastapi.testclient import TestClient

from echolot.config import Settings
from echolot.library import audio, existing
from echolot.web import create_app, pictures, player

SPOTIFY = "https://i.scdn.co/image/ab67616d0000{}e319baafd16e84f0408af2a0"
DEEZER = "https://cdn-images.dzcdn.net/images/{}/abc/{}-000000-80-0-0.jpg"


@pytest.mark.parametrize(
    ("url", "row", "tile"),
    [
        (SPOTIFY.format("b273"), SPOTIFY.format("4851"), SPOTIFY.format("1e02")),
        ("//i.scdn.co/image/ab67616100005174c69b", "//i.scdn.co/image/ab6761610000f178c69b", None),
        ("https://mosaic.scdn.co/640/ab67", "https://mosaic.scdn.co/60/ab67", "https://mosaic.scdn.co/300/ab67"),
        (DEEZER.format("cover", "1000x1000"), DEEZER.format("cover", "80x80"), DEEZER.format("cover", "300x300")),
        (DEEZER.format("artist", "250x250"), DEEZER.format("artist", "80x80"), DEEZER.format("artist", "300x300")),
        ("https://is1.mzstatic.com/image/a/600x600bb.jpg", "https://is1.mzstatic.com/image/a/80x80bb.jpg", None),
        ("https://i1.sndcdn.com/artworks-a-t500x500.jpg", "https://i1.sndcdn.com/artworks-a-large.jpg", None),
        ("/player/cover?song=a", "/player/cover?song=a&size=row", "/player/cover?song=a&size=tile"),
        ("https://i.scdn.co/image/5a3e91a4", "https://i.scdn.co/image/5a3e91a4", "https://i.scdn.co/image/5a3e91a4"),
        ("/static/soundcloud-likes.png", "/static/soundcloud-likes.png", "/static/soundcloud-likes.png"),
        (None, "", ""),
    ],
)
def test_a_picture_comes_in_the_size_it_shows_at(url: str | None, row: str, tile: str | None) -> None:
    assert pictures.thumb(url, "row") == row
    assert tile is None or pictures.thumb(url, "tile") == tile


def test_a_song_without_a_release_shows_its_files_picture() -> None:
    song = {"key": "spotify:s1", "file": "a.flac", "size": 1, "mtime": 2, "image": None}
    changed = pictures.of_song(song | {"mtime": 3}, "row")
    assert pictures.of_song(song, "row").startswith("/player/cover?song=spotify%3As1&v=")
    assert changed.endswith("&size=row") and changed != pictures.of_song(song, "row")
    assert pictures.of_song(song | {"image": SPOTIFY.format("b273")}, "tile") == SPOTIFY.format("1e02")
    assert pictures.of_album({"image": None, "songs": [song]}, "row") == pictures.of_song(song, "row")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_copy_is_as_small_as_asked() -> None:
    noise = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1200x1200", "-frames:v", "1", "-f", "mjpeg", "-"]
    whole = subprocess.run(noise, capture_output=True, check=True).stdout
    row, tile = pictures.shrink(whole, "row"), pictures.shrink(whole, "tile")
    assert len(row) < len(tile) < len(whole) and row.startswith(b"\xff\xd8")
    odd = b"\xff\xd8" + bytes(20_000)
    assert pictures.shrink(odd, "row") == odd  # (not readable: as it is)
    assert pictures.shrink(whole[:500], "row") == whole[:500]  # (small already)


def test_a_files_picture_is_kept_by_its_version(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(player, "_file", lambda *_: settings.db_path)
    monkeypatch.setattr(audio, "picture", lambda _: b"\xff\xd8small")
    client = login(create_app(settings))
    kept = client.get("/player/cover", params={"song": "a", "v": "1", "size": "row"})
    assert kept.content == b"\xff\xd8small" and "immutable" in kept.headers["cache-control"]
    assert "immutable" not in client.get("/player/cover", params={"song": "a"}).headers["cache-control"]
    assert client.get("/player/cover", params={"song": "a", "size": "huge"}).status_code == 422
    monkeypatch.setattr(audio, "picture", lambda _: None)  # the one in its folder: no version tells of a change
    monkeypatch.setattr(audio, "READ_ONLY", [settings.db_path.parent.resolve()])
    monkeypatch.setattr(existing, "picture", lambda _: b"\xff\xd8folder")
    kept = client.get("/player/cover", params={"song": "a", "v": "1"})
    assert kept.content == b"\xff\xd8folder" and "immutable" not in kept.headers["cache-control"]


def test_scripts_go_out_compressed(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    for coding, opened in (("br", brotli.decompress), ("gzip", gzip.decompress)):
        with client.stream("GET", "/static/page.js?v=1", headers={"Accept-Encoding": coding}) as r:
            assert r.headers["content-encoding"] == coding and r.headers["vary"] == "Accept-Encoding"
            assert b"IntersectionObserver" in opened(b"".join(r.iter_raw()))
    plain = client.get("/static/page.js?v=1", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and "immutable" in plain.headers["cache-control"]
