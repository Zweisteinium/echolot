"""The player's server side after the QA of the "player first" overhaul: copies asked for ahead that stop for a
newer one or a browser that left (no thread held while they wait), Safari's first request of a copy being made,
the waveform for everyone, plays that keep the sender alive and go once, a heart taken back after an upgrade,
and a copy a dropped job leaves alone."""

import asyncio
import shutil
import socket
import threading
import time
import urllib.error
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import listening, transcode
from echolot.services import navidrome
from echolot.web import create_app, player

FLAC_SONG = "spotify:s2"  # Artist B - Second Song.flac
FLAC_FILE = "Artist B/Artist B - Second Song.flac"
MP3_FILE = "Artist A/Artist A - First Song.mp3"
COPY = bytes(range(256)) * 400


@pytest.fixture(autouse=True)
def fresh_jobs(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(transcode, "available", lambda: True)
    monkeypatch.setattr(transcode, "_remux", lambda ogg, final: Path(shutil.copyfile(ogg, f"{final}.x.part")))
    yield
    for job in list(transcode._jobs.values()):
        job.dropped = True
        job.finished.wait(5)
    transcode._jobs.clear()
    transcode._failed.clear()
    transcode._totals.clear()
    player._warming.clear()


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


class Ffmpeg:
    """Popen for ffmpeg: writes a first piece of COPY at once, the rest once `gate` is set (or killed)."""

    def __init__(self, gate: threading.Event) -> None:
        self.gate, self.killed, self.cmds = gate, [], []

    def __call__(self, cmd: list[str], **kwargs: object) -> "Ffmpeg.Proc":
        self.cmds.append(cmd)
        return self.Proc(self, Path(cmd[-1]))

    class Proc:
        def __init__(self, fake: "Ffmpeg", out: Path) -> None:
            self.fake, self.out, self.returncode, self.dead = fake, out, None, threading.Event()

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            with self.out.open("r+b") as f:
                f.write(COPY[:1000])
                f.flush()
                while not self.fake.gate.wait(0.01) and not self.dead.is_set():
                    pass
                if not self.dead.is_set():
                    f.write(COPY[1000:])
            self.returncode = -9 if self.dead.is_set() else 0
            return b"", b""

        def poll(self) -> int | None:
            return self.returncode

        def kill(self) -> None:
            self.fake.killed.append(self.out)
            self.dead.set()


def _get(client: TestClient, url: str, params: dict[str, str], out: dict[str, Any], name: str) -> threading.Thread:
    go = threading.Thread(target=lambda: out.update({name: client.get(url, params=params)}))
    go.start()
    return go


def test_the_audio_and_the_copies_ahead_wait_without_a_thread() -> None:
    """A request that waits for a copy (up to 2 min) holds none of the server's 40 threads, which every request
    needs (the login looks itself up in one)."""
    assert asyncio.iscoroutinefunction(player.play) and asyncio.iscoroutinefunction(player.warm)


def test_a_newer_copy_ahead_stops_the_older_one(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skip: the player asks for the next song's copy, and the copy of the one skipped is dropped (its ffmpeg
    stops) once nobody waits for it. The song that plays (now) is stopped by none."""
    monkeypatch.setattr(transcode, "GRACE_S", 0.05)
    gate = threading.Event()
    fake = Ffmpeg(gate)
    monkeypatch.setattr(transcode.subprocess, "Popen", fake)
    out: dict[str, Any] = {}
    first = _get(client, "/player/warm", {"song": FLAC_SONG, "q": "160"}, out, "skipped")
    now = _get(client, "/player/warm", {"song": FLAC_SONG, "q": "96", "now": "1"}, out, "now")
    time.sleep(0.3)
    assert not out  # (both wait)
    file = "file:" + MP3_FILE  # (another song: the next one now)
    with db.connect(settings.db_path) as con:
        con.execute("UPDATE files SET kbps = 320 WHERE path = ?", (MP3_FILE,))
    newer = _get(client, "/player/warm", {"song": file, "q": "160"}, out, "next")
    first.join(3)
    assert out["skipped"].status_code == 202 and "now" not in out  # (not whole: it stopped waiting)
    deadline = time.monotonic() + 3
    while len(fake.killed) < 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    skipped = transcode.entry(settings.data_dir, settings.library_dir / FLAC_FILE, 160)
    assert [p.name.split(".")[0] for p in fake.killed] == [skipped.stem]
    gate.set()
    for go in (now, newer):
        go.join(5)
    assert out["now"].status_code == 204 and out["next"].status_code == 204


def test_a_browser_that_left_stops_waiting(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the whole app, its middlewares too: the browser goes 0.2 s after it asked, the request ends, and its
    copy (nobody waits for it now) is dropped."""
    monkeypatch.setattr(transcode, "GRACE_S", 0.05)
    fake = Ffmpeg(threading.Event())  # (never done by itself)
    monkeypatch.setattr(transcode.subprocess, "Popen", fake)
    app = client.app
    cookie = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
    headers = [(b"host", b"testserver"), (b"cookie", cookie.encode())]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "headers": headers,
    }
    query = f"song={FLAC_SONG}&q=160".encode()
    scope |= {"method": "GET", "scheme": "http", "path": "/player/warm", "raw_path": b"/player/warm", "root_path": ""}
    scope |= {"query_string": query, "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}
    sent: list[dict] = []
    asked = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict:
        if asked:
            return asked.pop()
        await asyncio.sleep(0.2)
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    started = time.monotonic()
    asyncio.run(app(scope, receive, send))  # type: ignore[operator]
    assert time.monotonic() - started < 2 and sent[0]["status"] == 202
    deadline = time.monotonic() + 3
    while not fake.killed and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(fake.killed) == 1


def test_safari_gets_the_first_bytes_of_a_copy_being_made(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Safari asks for bytes 0-1 first: what is written, without the length, once FIRST_S passed (not 2 min, then a
    503). A browser's own request from the start streams as before."""
    monkeypatch.setattr(player, "FIRST_S", 0.2)
    gate = threading.Event()
    monkeypatch.setattr(transcode.subprocess, "Popen", Ffmpeg(gate))
    asked = {"song": FLAC_SONG, "q": "160"}
    started = time.monotonic()
    probe = client.get("/player/audio", params=asked, headers={"Range": "bytes=0-1"})
    assert time.monotonic() - started < 2
    assert probe.status_code == 206 and probe.content == COPY[:2]
    assert probe.headers["content-range"] == "bytes 0-1/*" and probe.headers["content-type"] == "audio/ogg"
    threading.Timer(0.3, gate.set).start()
    grown = client.get("/player/audio", params=asked)
    assert grown.status_code == 200 and grown.content == COPY
    whole = client.get("/player/audio", params=asked, headers={"Range": "bytes=0-1"})
    assert whole.status_code == 206 and whole.headers["content-range"] == f"bytes 0-1/{len(COPY)}"


def test_ffmpeg_makes_opus_and_puts_it_into_webm_with_its_index_in_front(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CI has no ffmpeg: its arguments are checked here (the real run: test_streaming, with ffmpeg)."""
    gate = threading.Event()
    gate.set()
    fake = Ffmpeg(gate)
    monkeypatch.setattr(transcode.subprocess, "Popen", fake)
    song = settings.library_dir / FLAC_FILE
    job = transcode.offer(settings.data_dir, song, 96)
    assert isinstance(job, transcode.Job) and job.finished.wait(5)
    [cmd] = fake.cmds
    assert cmd[cmd.index("-i") + 1] == str(song) and cmd[cmd.index("-c:a") + 1] == "libopus"
    assert cmd[cmd.index("-b:a") + 1] == "96k" and cmd[cmd.index("-f") + 1] == "ogg" and cmd[-1] == str(job.part)
    assert cmd[cmd.index("-map_metadata") + 1] == "-1" and cmd[cmd.index("-map") + 1] == "0:a:0"
    remux = transcode.remux_command(Path("in.ogg"), Path("out.webm.part"))
    assert remux[remux.index("-i") + 1] == "in.ogg" and remux[remux.index("-c") + 1] == "copy"
    assert remux[remux.index("-cues_to_front") + 1] == "1" and remux[remux.index("-f") + 1] == "webm"
    assert remux[-1] == "out.webm.part" and remux[remux.index("-map") + 1] == "0:a:0"


def test_a_dropped_job_leaves_a_newer_copy_alone(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dropped while it put its copy into WebM, and a newer job for the same song finished meanwhile: the newer
    copy stays, the cache's count with it, and the dropped job's own files go."""
    gate = threading.Event()
    gate.set()
    monkeypatch.setattr(transcode.subprocess, "Popen", Ffmpeg(gate))
    song = settings.library_dir / FLAC_FILE
    final = transcode.entry(settings.data_dir, song, 160)

    def remux(ogg: Path, into: Path) -> Path:
        transcode._jobs[into].dropped = True  # (nobody waits any more)
        into.write_bytes(b"the newer job's copy")  # (made meanwhile, and handed out)
        transcode._totals[into.parent] = len(b"the newer job's copy")
        part = into.with_name("mine.webm.part")
        part.write_bytes(COPY)
        return part

    monkeypatch.setattr(transcode, "_remux", remux)
    job = transcode.offer(settings.data_dir, song, 160)
    assert isinstance(job, transcode.Job) and job.finished.wait(5)
    assert job.failed and final.read_bytes() == b"the newer job's copy"
    assert transcode._totals[final.parent] == len(b"the newer job's copy")
    assert sorted(p.name for p in final.parent.iterdir()) == [final.name]


def test_a_user_without_rights_sees_the_waveform(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(player.audio, "envelope", lambda path: [10, 100, 40])  # (no ffmpeg)
    user = login(create_app(settings), "guest", admin=False)
    r = user.get("/player/wave", params={"song": "file:" + FLAC_FILE})
    assert r.status_code == 200 and r.json() == [10, 100, 40]


# ---------------------------------------------------------------- plays and hearts in Navidrome


class Listener:
    """Navidrome as the user: its songs by path, a scrobble that fails as `fail` says."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.url, self.user, self.timeout, self.fail, self.sent = "http://nd", "owner", 4, fail, []

    def songs(self, **query: Any) -> list[dict]:
        return [{"id": "id:" + query["path"], "path": query["path"], "missing": False}]

    def scrobble(self, song_id: str, at: float | None = None) -> None:
        if at is not None and at != at:  # (nan: what navidrome.Listener.scrobble raises on)
            int(at * 1000)
        if self.fail is not None:
            raise self.fail
        self.sent.append((song_id, at))

    def star(self, song_id: str, on: bool = True) -> None:
        self.sent.append(("star" if on else "unstar", song_id))


def _cause(error: Exception) -> navidrome.NavidromeError:
    try:
        raise navidrome.NavidromeError(f"Navidrome not reachable: {error}") from error
    except navidrome.NavidromeError as e:
        return e


@pytest.fixture
def plays(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(listening, "_start", lambda: None)
    monkeypatch.setattr(listening, "RETRY", 0)
    listening.forget()
    yield
    listening.forget()


def _play(me: Listener, file: str, at: float | None = 1_800_000_000.0) -> None:
    listening.tell(listening.Play(me, file, "1:1", "tracks", at))  # type: ignore[arg-type]


def test_a_play_with_a_broken_time_leaves_the_others(plays: None) -> None:
    """One play whose time is no number is dropped: the sender (every user's plays) goes on."""
    me = Listener()
    _play(me, FLAC_FILE, float("nan"))
    _play(me, MP3_FILE)
    assert listening.send_due() == 1 and me.sent == [(f"id:tracks/{MP3_FILE}", 1_800_000_000.0)]
    assert not listening._plays


def test_the_form_s_since_must_be_a_number(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[listening.Play] = []
    monkeypatch.setattr(listening, "tell", told.append)
    for since in ("nan", "inf", "-inf"):
        r = client.post("/player/played", data={"song": "spotify:s1", "state": "done", "since": since})
        assert r.status_code == 204
    assert len(told) == 3 and all(abs(p.at - time.time()) < 5 for p in told if p.at is not None)


@pytest.mark.parametrize(
    ("fail", "again"),
    [
        (_cause(TimeoutError("timed out")), False),  # (sent, the answer late: Navidrome may have counted it)
        (_cause(urllib.error.URLError(ConnectionRefusedError(111, "refused"))), True),  # (never reached it)
        (_cause(urllib.error.URLError(socket.gaierror("no such name"))), True),
        (_cause(urllib.error.HTTPError("http://nd", 502, "Bad Gateway", {}, None)), True),  # type: ignore[arg-type]
        (_cause(urllib.error.HTTPError("http://nd", 500, "Server Error", {}, None)), False),  # type: ignore[arg-type]
        (navidrome.NavidromeError("Navidrome: scrobble as owner: failed"), False),
    ],
)
def test_a_play_goes_again_only_if_it_never_reached_navidrome(plays: None, fail: Exception, again: bool) -> None:
    _play(Listener(fail), MP3_FILE)
    assert listening.send_due() == 0
    assert len(listening._plays) == int(again)


def test_a_play_of_a_file_navidrome_has_not_read_goes_again(plays: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(listening, "UNREAD", 0)
    me = Listener()
    me.songs = lambda **query: []  # type: ignore[method-assign]
    _play(me, MP3_FILE)
    assert listening.send_due() == 0 and len(listening._plays) == 1


def test_the_sender_survives_what_it_did_not_expect(plays: None, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def broken() -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("unexpected")
        raise SystemExit  # (ends the loop of this test)

    monkeypatch.setattr(listening, "send_due", broken)
    _play(Listener(), MP3_FILE, None)
    with pytest.raises(SystemExit):
        listening._send_forever()
    assert len(calls) == 2


def test_a_heart_taken_back_after_an_upgrade_stays_off(settings: Settings) -> None:
    """The likes list's heart went to the song's file before (stars.file): taken back on its new file in the
    player, it stays off at the next sync."""
    con = db.connect(settings.db_path)
    try:
        song = con.execute("SELECT key FROM songs WHERE file = ?", (FLAC_FILE,)).fetchone()[0]
        with con:
            con.execute("INSERT INTO stars VALUES (1, 'spotify:likes:1', ?, 'Artist B/old copy.mp3', 1, 0)", (song,))
        me = Listener()
        listening.heart(con, 1, me, FLAC_FILE, "1:1", "tracks", False)  # type: ignore[arg-type]
        assert me.sent == [("unstar", f"id:tracks/{FLAC_FILE}")]
        row = con.execute("SELECT taken_back FROM stars WHERE song_key = ?", (song,)).fetchone()
        assert row[0] == 1
    finally:
        con.close()
        listening.forget()
