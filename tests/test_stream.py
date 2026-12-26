"""A file as the player streams it: by Range, with its embedded pictures hidden, every byte where the file has it."""

import hashlib
import io
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import APIC, ID3, TIT2
from mutagen.ogg import OggPage

from echolot.config import Settings
from echolot.web import create_app, stream

SONG = "spotify:s2"  # its file: Artist B/Artist B - Second Song.flac
PICTURE = b"\xff\xd8\xff\xe0" + b"p" * 3000


def _block(kind: int, body: bytes, last: bool = False) -> bytes:
    return bytes([(0x80 if last else 0) | kind]) + len(body).to_bytes(3, "big") + body


def _flac(*blocks: bytes) -> bytes:
    return b"fLaC" + _block(0, bytes(34)) + b"".join(blocks) + b"\xff\xf8" + b"frames" * 100


def _atom(kind: bytes, body: bytes) -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + kind + body


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


@pytest.fixture
def song_file(settings: Settings) -> Path:
    assert settings.library_dir is not None
    return settings.library_dir / "Artist B/Artist B - Second Song.flac"


def test_a_flacs_picture_becomes_padding(client: TestClient, song_file: Path) -> None:
    """Its block keeps its size: one byte changes, the last block's mark kept. The whole file, any range of it and
    HEAD answer as for the file, kept a year by an address with its version."""
    data = _flac(_block(4, b"comments"), _block(6, PICTURE, last=True))
    song_file.write_bytes(data)
    at = data.index(PICTURE) - 4
    assert stream.patches(song_file) == ((at, b"\x81"),)
    hidden = data[:at] + b"\x81" + data[at + 1 :]
    whole = client.get("/player/audio", params={"song": SONG, "v": "1"})
    assert whole.status_code == 200 and whole.content == hidden and whole.headers["content-type"] == "audio/flac"
    assert whole.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert whole.headers["accept-ranges"] == "bytes" and whole.headers["etag"].endswith('-hidden"')
    size = len(data)
    ranges = ((f"bytes={at - 2}-{at + 5}", at - 2, at + 6), ("bytes=100-", 100, size), ("bytes=-50", size - 50, size))
    for asked, start, end in ranges:
        part = client.get("/player/audio", params={"song": SONG, "v": "1"}, headers={"Range": asked})
        assert part.status_code == 206 and part.content == hidden[start:end]
        assert part.headers["content-range"] == f"bytes {start}-{end - 1}/{len(data)}"
        assert part.headers["content-length"] == str(end - start)
    far = client.get("/player/audio", params={"song": SONG}, headers={"Range": f"bytes={len(data)}-"})
    assert far.status_code == 416 and far.headers["content-range"] == f"bytes */{len(data)}"
    other = client.get("/player/audio", params={"song": SONG}, headers={"Range": "bytes=0-1", "If-Range": '"old"'})
    assert other.status_code == 200 and other.content == hidden  # (another version: all of this one)
    head = client.head("/player/audio", params={"song": SONG, "v": "1"})
    assert head.status_code == 200 and head.content == b"" and head.headers["content-length"] == str(len(data))
    assert "cache-control" not in client.get("/player/audio", params={"song": SONG}).headers  # (no version: no keeping)


def test_a_file_without_a_picture_streams_as_it_is(client: TestClient, song_file: Path) -> None:
    data = _flac(_block(4, b"comments", last=True))
    song_file.write_bytes(data)
    assert stream.patches(song_file) == ()
    assert client.get("/player/audio", params={"song": SONG}).content == data
    head = client.head("/player/audio", params={"song": SONG})
    assert head.status_code == 200 and head.headers["content-length"] == str(len(data))
    song_file.write_bytes(b"fLaC" + b"\x00\xff\xff\xff")  # (a broken header: as it is)
    assert stream.patches(song_file) == ()


def test_a_picture_as_a_comment_is_hidden(tmp_path: Path) -> None:
    """FLAC and Ogg files may carry a picture as METADATA_BLOCK_PICTURE, in any case."""
    comment = b"\x05\x00\x00\x00title" + b"metadata_block_picture=" + b"A" * 5000
    path = tmp_path / "a.flac"
    path.write_bytes(_flac(_block(4, comment, last=True)))
    (at, new), *more = stream.patches(path)
    assert path.read_bytes()[at : at + 8] == b"metadata" and new == b"X" and not more


@pytest.mark.parametrize("version", [3, 4])
def test_an_mp3s_picture_frame_gets_another_name(tmp_path: Path, version: int) -> None:
    path = tmp_path / "a.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + bytes(400))
    tags = ID3()
    tags.add(TIT2(encoding=3, text="A Song"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=PICTURE))
    tags.save(path, v2_version=version)
    data = path.read_bytes()
    ((at, new),) = stream.patches(path)
    assert data[at : at + 4] == b"APIC" and new == b"X"
    path.write_bytes(data[:at] + new + data[at + 1 :])
    assert not ID3(path).getall("APIC") and str(ID3(path)["TIT2"]) == "A Song"  # (the rest of the tag as it was)


def test_an_m4as_cover_atom_becomes_free(tmp_path: Path) -> None:
    """Behind the sound too, where an M4A often has its moov."""
    cover = _atom(b"covr", _atom(b"data", bytes(8) + PICTURE))
    ilst = _atom(b"ilst", _atom(b"\xa9nam", _atom(b"data", bytes(8) + b"A Song")) + cover)
    meta = _atom(b"meta", bytes(4) + _atom(b"hdlr", bytes(25)) + ilst)
    data = _atom(b"ftyp", b"M4A " + bytes(4)) + _atom(b"mdat", bytes(500)) + _atom(b"moov", _atom(b"udta", meta))
    path = tmp_path / "a.m4a"
    path.write_bytes(data)
    assert stream.patches(path) == ((data.index(b"covr"), b"free"),)


def test_an_ogg_picture_comment_is_hidden_and_its_page_checked_again(tmp_path: Path) -> None:
    """The page's checksum, as mutagen computes it for the changed page."""
    pages, tags = [], b"OpusTags" + bytes(8) + b"METADATA_BLOCK_PICTURE=QUJD"
    for sequence, (granule, packet) in enumerate([(0, b"OpusHead" + bytes(11)), (0, tags), (960, b"sound")]):
        page = OggPage()
        page.serial, page.sequence, page.position, page.packets = 7, sequence, granule, [packet]
        page.first = sequence == 0
        pages.append(page.write())
    data = b"".join(pages)
    path = tmp_path / "a.opus"
    path.write_bytes(data)
    fixes = stream.patches(path)
    hidden = b"".join(stream._chunks(path, 0, len(data), fixes))
    assert len(fixes) == 2 and b"XETADATA_BLOCK_PICTURE" in hidden and len(hidden) == len(data)
    second = OggPage(io.BytesIO(hidden[len(pages[0]) :]))
    assert second.write() == hidden[len(pages[0]) : len(pages[0]) + len(pages[1])]  # (its checksum right)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_browser_finds_no_picture_and_the_same_sound(client: TestClient, song_file: Path, tmp_path: Path) -> None:
    """A real FLAC with a cover: ffprobe sees no picture in what the player gets, and the sound is the file's."""
    cover, mixed, ffmpeg = tmp_path / "c.png", tmp_path / "m.flac", ["ffmpeg", "-v", "error", "-y"]
    subprocess.run([*ffmpeg, "-f", "lavfi", "-i", "color=c=blue:s=64x64", "-frames:v", "1", str(cover)], check=True)
    tone = ["-f", "lavfi", "-i", "sine=f=440:d=2", "-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "png"]
    subprocess.run([*ffmpeg, *tone, "-disposition:v", "attached_pic", "-c:a", "flac", str(song_file)], check=True)
    mixed.write_bytes(client.get("/player/audio", params={"song": SONG}).content)

    def look(path: Path) -> tuple[str, str]:
        kinds = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)]
        decode = [*ffmpeg, "-i", str(path), "-map", "0:a", "-f", "s16le", "-"]
        pcm = subprocess.run(decode, capture_output=True, check=True)
        last = subprocess.run(kinds, capture_output=True, text=True).stdout.split()[-1]
        return last, hashlib.md5(pcm.stdout).hexdigest()

    (file_kind, file_sound), (got_kind, got_sound) = look(song_file), look(mixed)
    assert file_kind == "video" and got_kind == "audio" and got_sound == file_sound


@pytest.mark.parametrize("hides", [True, False])
def test_an_open_range_gets_one_piece(client: TestClient, song_file: Path, hides: bool) -> None:
    """Unread rests of whole songs filled the connection that clicks share."""
    sound = bytes(2 * stream.PIECE)
    song_file.write_bytes(_flac(_block(6, PICTURE, last=True)) + sound if hides else sound)
    size, last = song_file.stat().st_size, stream.PIECE - 1
    first = client.get("/player/audio", params={"song": SONG}, headers={"Range": "bytes=0-"})
    assert first.status_code == 206 and first.headers["content-range"] == f"bytes 0-{last}/{size}"
    assert len(first.content) == stream.PIECE
    rest = client.get("/player/audio", params={"song": SONG}, headers={"Range": f"bytes={size - 9}-"})
    assert rest.headers["content-range"] == f"bytes {size - 9}-{size - 1}/{size}"
