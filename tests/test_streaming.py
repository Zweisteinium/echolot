"""Streaming quality: a song's smaller copy (library/transcode), served whole by Range or while ffmpeg writes it,
and who counts as at home (web/player.at_home)."""

import ipaddress
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from echolot import db
from echolot.config import Settings
from echolot.library import transcode
from echolot.web import create_app, player

FLAC_SONG, MP3_SONG = "spotify:s2", "spotify:s1"  # Artist B - Second Song.flac, Artist A - First Song.mp3
URL = "/player/audio"
COPY = bytes(range(256)) * 400  # what the fake ffmpeg writes: 100 KB
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
REMUX, WEBM = transcode._remux, "matroska,webm"


@pytest.fixture(autouse=True)
def fresh_jobs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(transcode, "available", lambda: True)
    monkeypatch.setattr(transcode, "_remux", lambda ogg, final: Path(shutil.copyfile(ogg, f"{final}.x.part")))
    yield
    for job in list(transcode._jobs.values()):
        job.finished.wait(5)
    transcode._jobs.clear()
    transcode._failed.clear()
    transcode._totals.clear()


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


class FakeFfmpeg:
    """Popen for ffmpeg: writes COPY into its output in pieces, each once `step` is set (or at once without it),
    and fails with `code`. Counts how many run at the same time."""

    def __init__(self, gate: threading.Event | None = None, code: int = 0, pieces: int = 4) -> None:
        self.gate, self.code, self.pieces = gate, code, pieces
        self.running = self.most = self.started = 0
        self.killed: list[Path] = []
        self.lock = threading.Lock()

    def __call__(self, cmd: list[str], **kwargs: object) -> "FakeFfmpeg.Proc":
        return self.Proc(self, Path(cmd[-1]))

    class Proc:
        def __init__(self, fake: "FakeFfmpeg", out: Path) -> None:
            self.fake, self.out, self.returncode, self.dead = fake, out, None, threading.Event()
            with fake.lock:
                fake.running += 1
                fake.started += 1
                fake.most = max(fake.most, fake.running)

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            size = len(COPY) // max(self.fake.pieces, 1)
            with self.out.open("r+b") as f:
                for n in range(self.fake.pieces):
                    if self.fake.gate is not None:
                        while not self.fake.gate.wait(0.01):
                            if self.dead.is_set():
                                break
                    if self.dead.is_set():
                        break
                    f.write(COPY[n * size : (n + 1) * size])
                    f.flush()
                    time.sleep(0.02)
            with self.fake.lock:
                self.fake.running -= 1
            self.returncode = -9 if self.dead.is_set() else self.fake.code
            return b"", b"broken file" if self.fake.code else b""

        def poll(self) -> int | None:
            return self.returncode

        def kill(self) -> None:
            self.fake.killed.append(self.out)
            self.dead.set()


def _fake(monkeypatch: pytest.MonkeyPatch, fake: FakeFfmpeg) -> FakeFfmpeg:
    monkeypatch.setattr(transcode.subprocess, "Popen", fake)
    return fake


def _cache(settings: Settings) -> Path:
    return settings.data_dir / transcode.FOLDER


def _done(timeout: float = 5) -> None:
    for job in list(transcode._jobs.values()):
        assert job.finished.wait(timeout)


def test_a_copy_is_named_by_its_file_its_version_and_its_bitrate(tmp_path: Path) -> None:
    song, other = tmp_path / "a.flac", tmp_path / "b.flac"
    song.write_bytes(b"one")
    other.write_bytes(b"one")
    first = transcode.entry(tmp_path, song, 160)
    assert first == transcode.entry(tmp_path, song, 160) and first.parent == tmp_path / "transcodes"
    assert first.name.endswith("-160.webm") and first != transcode.entry(tmp_path, song, 96)
    assert first != transcode.entry(tmp_path, other, 160)  # (the same bytes elsewhere: another file)
    song.write_bytes(b"two")  # (retagged: same size)
    os.utime(song, ns=(time.time_ns(), time.time_ns() + 10**9))
    assert transcode.entry(tmp_path, song, 160) != first


def test_a_lossy_file_at_or_near_the_bitrate_plays_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    flac, mp3, opus, m4a = Path("a.flac"), Path("a.mp3"), Path("a.opus"), Path("a.m4a")
    assert transcode.target(flac, "160", 950) == 160 and transcode.target(flac, "96", None) == 96
    assert transcode.target(mp3, "160", 320) == 160 and transcode.target(mp3, "160", 128) is None
    assert transcode.target(mp3, "96", 128) == 96  # (Data saver: smaller still)
    assert transcode.target(opus, "160", 132) is None and transcode.target(m4a, "160", 165) is None  # (near it)
    assert transcode.target(m4a, "160", None) == 160  # (a bitrate not known: made smaller)
    assert transcode.target(flac, "", 950) is None and transcode.target(flac, "original", 950) is None
    monkeypatch.setattr(transcode, "available", lambda: False)
    assert transcode.target(flac, "160", 950) is None  # (no ffmpeg: the files)


def test_original_and_a_small_lossy_file_answer_with_the_file(client: TestClient, settings: Settings) -> None:
    with db.connect(settings.db_path) as con:
        con.execute("UPDATE files SET kbps = 128 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    for params in ({"song": MP3_SONG, "q": "160"}, {"song": FLAC_SONG}, {"song": FLAC_SONG, "q": "original"}):
        r = client.get("/player/audio", params=params)
        assert r.status_code == 200 and r.content == b"0123456789" and r.headers["content-type"] != "audio/ogg"
    assert not _cache(settings).exists()  # (nothing made)


def test_a_whole_copy_answers_by_range_and_is_kept(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, FakeFfmpeg())
    asked = {"song": FLAC_SONG, "v": "1", "q": "160"}
    assert client.get("/player/warm", params=asked).status_code == 204  # (answers once the copy is whole)
    [made] = _cache(settings).glob("*-160.webm")
    assert made.read_bytes() == COPY and not list(_cache(settings).glob("*.part"))
    whole = client.get("/player/audio", params=asked, headers={"Range": "bytes=0-"})
    assert whole.status_code == 206 and whole.content == COPY and whole.headers["content-type"] == "audio/webm"
    assert whole.headers["content-length"] == str(len(COPY))
    assert whole.headers["cache-control"] == "private, max-age=31536000, immutable"
    part = client.get("/player/audio", params=asked, headers={"Range": "bytes=1000-1999"})
    assert part.status_code == 206 and part.content == COPY[1000:2000]
    assert part.headers["content-range"] == f"bytes 1000-1999/{len(COPY)}"
    assert client.get("/player/audio", params=asked | {"q": "96"}).status_code == 200  # (another bitrate: another copy)
    _done()
    assert len(list(_cache(settings).glob("*.webm"))) == 2


def test_a_copy_being_made_streams_as_it_grows(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """From its first byte without a length, kept by no one: the next request gets it whole. A Range past its start
    waits until it is whole (an answer from byte 0 would break the browser's seek)."""
    gate = threading.Event()
    fake = _fake(monkeypatch, FakeFfmpeg(gate, pieces=8))
    asked = {"song": FLAC_SONG, "v": "1", "q": "160"}
    threading.Timer(0.2, gate.set).start()
    grown = client.get("/player/audio", params=asked, headers={"Range": "bytes=0-"})
    assert grown.status_code == 200 and grown.content == COPY and grown.headers["cache-control"] == "no-store"
    assert "content-length" not in grown.headers and grown.headers["content-type"] == "audio/ogg"
    gate.clear()
    asked["q"] = "96"
    out: dict[str, Any] = {}

    def fetch(name: str, headers: dict[str, str]) -> threading.Thread:
        go = threading.Thread(target=lambda: out.update({name: client.get(URL, params=asked, headers=headers)}))
        go.start()
        time.sleep(0.1)
        return go

    started = [fetch("grown", {}), fetch("seek", {"Range": "bytes=5000-"})]
    time.sleep(0.1)
    assert not out  # (both wait: for the first bytes, for the whole copy)
    gate.set()
    for go in started:
        go.join(5)
    assert out["grown"].status_code == 200 and out["grown"].content == COPY
    assert out["seek"].status_code == 206 and out["seek"].content == COPY[5000:]
    assert out["seek"].headers["content-range"] == f"bytes 5000-{len(COPY) - 1}/{len(COPY)}"
    assert fake.started == 2  # (one ffmpeg per copy)


def test_ffmpeg_runs_a_few_at_a_time(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = threading.Event()
    fake = _fake(monkeypatch, FakeFfmpeg(gate))
    songs = []
    for n in range(5):
        song = settings.data_dir / f"song{n}.flac"
        song.write_bytes(b"x" * n)
        songs.append(song)
    jobs = [transcode.offer(settings.data_dir, song, 160) for song in songs]
    assert all(isinstance(job, transcode.Job) for job in jobs)
    assert transcode.offer(settings.data_dir, songs[0], 160) is jobs[0]  # (one job per copy)
    time.sleep(0.3)
    assert fake.running == transcode.PARALLEL
    gate.set()
    _done()
    assert fake.most == transcode.PARALLEL and fake.started == 5
    assert all(isinstance(transcode.offer(settings.data_dir, song, 160), Path) for song in songs)


def test_a_failed_copy_leaves_no_part_and_the_file_plays(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file ffmpeg cannot read plays as it is, for a while. One it fails on halfway breaks off its stream: the
    browser sees an error and asks again, not a short song."""
    _fake(monkeypatch, FakeFfmpeg(code=1, pieces=0))
    r = client.get("/player/audio", params={"song": FLAC_SONG, "q": "160"})
    assert r.status_code == 200 and r.content == b"0123456789"  # (the file, as it is)
    assert not list(_cache(settings).iterdir())
    again = client.get("/player/audio", params={"song": FLAC_SONG, "q": "160"})
    assert again.content == b"0123456789" and not transcode._jobs  # (not tried again for a while)
    _fake(monkeypatch, FakeFfmpeg(code=1))
    with pytest.raises(OSError, match="failed"):
        client.get("/player/audio", params={"song": FLAC_SONG, "q": "96"})
    assert not list(_cache(settings).iterdir())
    assert client.get("/player/audio", params={"song": FLAC_SONG, "q": "96"}).content == b"0123456789"


def test_a_copy_nobody_waits_for_is_dropped(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcode, "GRACE_S", 0.05)
    gate = threading.Event()
    fake = _fake(monkeypatch, FakeFfmpeg(gate))
    song = settings.data_dir / "song.flac"
    song.write_bytes(b"x")
    job = transcode.offer(settings.data_dir, song, 160)
    assert isinstance(job, transcode.Job)
    with transcode.waiting(job):
        time.sleep(0.15)  # (someone waits: it runs on)
    assert not job.dropped
    assert job.finished.wait(2) and job.dropped and job.failed and fake.killed == [job.part]
    assert not list(_cache(settings).iterdir()) and not transcode._jobs


def test_the_cache_keeps_the_copies_played_last(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, FakeFfmpeg())
    cache = _cache(settings)
    cache.mkdir(parents=True)
    old = []
    for n in range(4):  # (played 4, 3, 2 and 1 hours ago)
        made = cache / f"old{n}-160.webm"
        made.write_bytes(b"o" * 50_000)
        os.utime(made, (time.time() - 3600 * (4 - n), time.time()))
        old.append(made)
    (cache / "x-160.opus.1234.part").write_bytes(b"left by a stopped server")
    monkeypatch.setattr(transcode, "CACHE_BYTES", 250_000)  # (the new copy is 100 KB: 300 KB in all)
    song = settings.data_dir / "song.flac"
    song.write_bytes(b"x")
    transcode.offer(settings.data_dir, song, 160)
    _done()
    left = sorted(p.name for p in cache.iterdir())
    assert left == sorted(["old2-160.webm", "old3-160.webm", transcode.entry(settings.data_dir, song, 160).name])
    assert transcode._totals[cache] == 100_000 + len(COPY)


def _request(client: str, headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "client": (client, 50000), "headers": raw, "method": "GET", "path": "/"})


def test_who_is_at_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Directly from a private address by a local name, or through a proxy from the public address the name points
    to; through a proxy never from a private one (one address may stand for anyone there)."""
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "192.168.112.1")
    player._proxies.cache_clear()
    monkeypatch.setattr(player, "_gateways", lambda: frozenset([ipaddress.IPv4Address("192.168.96.1")]))
    lan = {"Host": "192.168.178.42:8490"}
    assert player.at_home(_request("192.168.178.20", lan))
    assert player.at_home(_request("::ffff:192.168.178.20", lan))
    assert player.at_home(_request("fd00::12", {"Host": "[fd00::1]:8490"}))
    assert player.at_home(_request("192.168.178.20", {"Host": "server.fritz.box:8490"}))
    assert player.at_home(_request("192.168.178.20", {"Host": "server"}))
    assert not player.at_home(_request("93.184.216.34", lan))  # (from outside)
    assert not player.at_home(_request("192.168.112.1", lan))  # (the proxy's address, or a VPN's through it)
    assert not player.at_home(_request("192.168.96.1", lan))  # (a gateway of Echolot's networks)
    assert not player.at_home(_request("172.24.0.1", lan | {"X-Forwarded-For": "172.24.0.1"}))  # (proxied)
    assert not player.at_home(_request("192.168.178.20", lan | {"X-Real-IP": "192.168.178.20"}))
    home = [ipaddress.ip_address("93.184.215.7"), ipaddress.ip_address("2606:2800:21f:1::10")]
    monkeypatch.setattr(player, "_resolved", lambda host: frozenset(home) if host == "echolot.example.org" else ())
    proxied = {"Host": "echolot.example.org", "X-Forwarded-For": "x"}
    assert player.at_home(_request("93.184.215.7", proxied))  # (round through the home router)
    assert player.at_home(_request("2606:2800:21f:1::99", proxied))  # (the same /64)
    assert not player.at_home(_request("2606:2800:21f:2::99", proxied))
    assert not player.at_home(_request("93.184.216.34", proxied))  # (from outside)
    assert not player.at_home(_request("93.184.215.7", proxied | {"CF-Ray": "x"}))  # (relayed by a CDN)
    assert not player.at_home(_request("93.184.215.7", proxied | {"Host": "other.example.org"}))
    assert not player.at_home(_request("192.168.178.20", {"Host": "echolot.example.org"}))  # (a public name)
    assert not player.at_home(_request("testclient", lan))
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    player._proxies.cache_clear()
    assert not player.at_home(_request("192.168.178.20", lan))  # (every address may be a proxy)
    player._proxies.cache_clear()


def test_the_player_offers_the_streaming_quality(client: TestClient) -> None:
    page = client.get("/changes").text
    assert 'data-home="0"' in page  # (the test client: no address)
    assert '<select name="quality">' in page and 'data-show="quality-hint"' in page
    for label in ("Automatic", "Original", "High · Opus 160 kbps", "Data saver · Opus 96 kbps"):
        assert f">{label}</option>" in page


def test_a_user_without_rights_makes_copies_of_their_songs(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, FakeFfmpeg())
    user = login(create_app(settings), "guest", admin=False)
    assert user.get("/player/warm", params={"song": FLAC_SONG, "q": "160"}).status_code == 404  # (not on their lists)
    file = "file:Artist B/Artist B - Second Song.flac"  # (a library file by its own key: everyone's)
    assert user.get("/player/warm", params={"song": file, "q": "160"}).status_code == 204


def _flac(path: Path, seconds: int) -> None:
    sine = ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}:sample_rate=44100"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *sine, "-ac", "2", "-c:a", "flac", str(path)], check=True)


def _probe(path: Path) -> dict:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name:format=format_name,duration,bit_rate"]
    cmd += ["-of", "json"]
    return json.loads(subprocess.run([*cmd, str(path)], capture_output=True, check=True).stdout)


@needs_ffmpeg
def test_ffmpeg_makes_an_opus_copy_that_streams_while_it_is_made(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """As Ogg while it grows, then WebM with its index in front: the same sound, the length of the song."""
    monkeypatch.setattr(transcode, "_remux", REMUX)
    assert settings.library_dir is not None
    _flac(settings.library_dir / "Artist B/Artist B - Second Song.flac", 30)
    asked = {"song": FLAC_SONG, "v": "1", "q": "96"}
    first = client.get("/player/audio", params=asked, headers={"Range": "bytes=0-"})
    _done(30)
    [made] = _cache(settings).glob("*-96.webm")
    heard = tmp_path / "heard"
    heard.write_bytes(first.content)
    grew = first.headers["content-type"] == "audio/ogg"  # (else whole already)
    for path, kind in ((heard, "ogg" if grew else WEBM), (made, WEBM)):
        found, length = _probe(path), float(_probe(path)["format"]["duration"])
        assert found["streams"][0]["codec_name"] == "opus" and found["format"]["format_name"] == kind
        assert abs(length - 30) < 0.1 and 60_000 < int(found["format"]["bit_rate"]) < 130_000
    assert not list(_cache(settings).glob("*.part"))
    tail = client.get("/player/audio", params=asked, headers={"Range": "bytes=-1000"})
    assert tail.status_code == 206 and tail.content == made.read_bytes()[-1000:]
