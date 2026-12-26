"""Getting songs through the Soulseek daemon (acquire.py), against a fake daemon, with real filing."""

import contextlib
import json
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire, lists
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import arrivals, audio, catalog, filing, identity, lyrics, review, rules, tagging
from echolot.library.filing import Want
from echolot.services import slskd, soulseek
from echolot.settings import options, vault


def wav(path: Path, seconds: int = 200) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(100)
        w.writeframes(b"\x80" * 100 * seconds)


class FakeDaemon:
    """Search results by query title: [(user, path, seconds, behaviour)]; behaviour: ok, stuck, slow, fail,
    held (moving until `release` is set)."""

    files: ClassVar[dict[str, list[tuple[str, str, int, str]]]] = {}
    searches: ClassVar[list[tuple[str, str, int, dict]]] = []
    downloads: ClassVar[list[str]] = []
    lost = False
    moved = 0
    release = threading.Event()

    def __init__(self, url: str, timeout: float = 30) -> None:
        self.jobs: dict[str, object] = {}

    ready = True

    def status(self) -> dict:
        return {"ready": FakeDaemon.ready, "state": "Connected, LoggedIn" if FakeDaemon.ready else "Disconnected"}

    def search(self, artist: str, title: str, length: int, settings: dict) -> str:
        FakeDaemon.searches.append((artist, title, length, settings))
        if FakeDaemon.lost:
            raise soulseek.Lost("gone")
        return f"search:{title}"

    def wait(self, job: str, stop: threading.Event, deadline: float, every: float = 1.0) -> dict:
        return {}

    def results(self, job: str) -> list[soulseek.Candidate]:
        found = FakeDaemon.files.get(job.removeprefix("search:"), [])
        return [  # each file its own size: 1, 2, ...
            soulseek.Candidate(u, p, n + 1, 320, 44100, s, p.rsplit(".", 1)[-1], True, 100, n)
            for n, (u, p, s, _) in enumerate(found)
        ]

    def download(self, search_job: str, c: soulseek.Candidate, parent_dir: str, settings: dict) -> str:
        FakeDaemon.downloads.append(c.path)
        behaviour = next(b for u, p, s, b in FakeDaemon.files[search_job.removeprefix("search:")] if p == c.path)
        self.jobs[c.path] = (behaviour, f"{parent_dir}/{c.parts[-1]}", c.length)
        return c.path

    def transfer(self, job: str) -> soulseek.Transfer:
        behaviour, path, seconds = self.jobs[job]
        if behaviour == "stuck":
            return soulseek.Transfer("running", None, 0, 1000, "")
        if behaviour == "slow":  # a byte more at every look
            self.jobs[job] = (behaviour, path, seconds + 1)
            return soulseek.Transfer("running", None, seconds + 1, 10**9, "")
        if behaviour == "fail":
            return soulseek.Transfer("failed", None, 0, 1000, "AllDownloadsFailed")
        if behaviour == "held" and not FakeDaemon.release.is_set():
            FakeDaemon.moved += 1
            return soulseek.Transfer("running", None, FakeDaemon.moved, 10**9, "")
        wav(Path(path), 300 if behaviour == "long" else seconds)  # long: the peer's length was wrong
        return soulseek.Transfer("done", path, 1000, 1000, "")

    def cancel(self, job: str) -> None:
        self.jobs[job] = ("fail", "", 0)


@pytest.fixture
def run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Run:
    FakeDaemon.files, FakeDaemon.searches, FakeDaemon.downloads, FakeDaemon.lost = {}, [], [], False
    FakeDaemon.ready, FakeDaemon.release = True, threading.Event()
    monkeypatch.setattr(soulseek, "Daemon", FakeDaemon)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))  # no ffmpeg here
    monkeypatch.setattr(arrivals, "pictures", lambda *a, **k: None)  # no Spotify pictures
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Soulseek, daemon_music=str(settings.library_dir.parent), stall_minutes=2)
    con.close()
    r = Run(BY_NAME["sync"], settings, vault.Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return r


def missing(run: Run) -> list:
    con = run.connect()
    try:
        return acquire._missing(con)
    finally:
        con.close()


def test_found_after_skipping_wrong_and_stuck_results(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Loosened search (3 tries): a remix is skipped by name, a stuck transfer given up, a file of another
    version's length rejected; the next fitting one is filed."""
    monotonic = iter(range(0, 10**6, 200))  # every look at the clock: 200 s later
    monkeypatch.setattr(acquire.time, "monotonic", lambda: next(monotonic))
    monkeypatch.setattr(acquire, "POLL_SECONDS", 0)
    FakeDaemon.files["Gone Song"] = [
        ("u1", "Music\\Artist C\\Gone Song (Club Remix).flac", 180, "ok"),
        ("u2", "Music\\Artist C\\Artist C - Gone Song.flac", 180, "stuck"),
        ("u3", "Music\\Artist C\\Artist C - Gone Song.mp3", 181, "long"),
        ("u4", "Music\\Artist C\\Album\\03 Gone Song.m4a", 180, "ok"),
    ]
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    message = acquire._search(run, rows, "search")
    assert message == "1 of 1 songs: 1 new", message
    assert "Club Remix" not in " ".join(FakeDaemon.downloads)  # judged by its name, never downloaded
    assert FakeDaemon.downloads == [
        "Music\\Artist C\\Artist C - Gone Song.flac",
        "Music\\Artist C\\Artist C - Gone Song.mp3",
        "Music\\Artist C\\Album\\03 Gone Song.m4a",
    ]
    con = run.connect()
    files = [r[0] for r in con.execute("SELECT path FROM files WHERE path LIKE 'Artist C/%'")]
    rejected = con.execute("SELECT action, wanted_seconds FROM events WHERE action = 'mismatch'").fetchone()
    con.close()
    assert files == ["Artist C/Artist C - Gone Song.m4a"]
    assert tuple(rejected) == ("mismatch", 180)
    artist, title, length, settings = FakeDaemon.searches[-1]
    assert (artist, title, length) == ("Artist C", "Gone Song", 180)
    assert settings["search"]["desperateSearch"] and not settings["search"]["necessaryCond"]["strictArtist"]


def test_a_missing_songs_other_version_waits_in_review(run: Run) -> None:
    """When all results are other versions (a remix), a missing song gets the first for Review, only while
    nothing of it waits there; with other versions rejected (Settings), none."""
    FakeDaemon.files["Gone Song"] = [
        ("u1", "Music\\Artist C\\Gone Song (Club Remix).flac", 180, "ok"),
        ("u2", "Music\\Artist C\\Gone Song (Live).flac", 180, "ok"),
    ]
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    acquire._search(run, rows, "search")
    assert FakeDaemon.downloads == ["Music\\Artist C\\Gone Song (Club Remix).flac"]
    con = run.connect()
    kept = con.execute("SELECT action, reason FROM events WHERE song = 'spotify:s3' ORDER BY id DESC").fetchone()
    item = review.items(con, run.paths.music)["kept"][0]
    assert kept[0] == "wrong-song" and rules.OTHER_VERSION in kept[1]
    assert item.verdict[:3] == ("Another version", "warn", "Club Remix")
    con.close()
    acquire._search(run, rows, "search")  # the remix waits: no other version comes
    assert len(FakeDaemon.downloads) == 1
    con = run.connect()
    with con:
        options.update(con, options.Review, versions="reject")
    assert review.items(con, run.paths.music)["kept"] == []  # rejected now: not shown either
    con.close()
    FakeDaemon.downloads.clear()
    acquire._search(run, rows, "search")
    assert FakeDaemon.downloads == []


def test_a_download_too_slow_to_end_in_time_is_given_up(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A transfer too slow to finish within TRANSFER_SECONDS is given up early (SLOW_AFTER); the next file is tried."""
    monotonic = iter(range(0, 10**6, 200))  # every look at the clock: 200 s later
    monkeypatch.setattr(acquire.time, "monotonic", lambda: next(monotonic))
    monkeypatch.setattr(acquire, "POLL_SECONDS", 0)
    FakeDaemon.files["Gone Song"] = [("u1", "Music\\Artist C\\Artist C - Gone Song.flac", 180, "slow"),
                                     ("u2", "Music\\Artist C\\Single\\Gone Song.flac", 180, "ok")]  # fmt: skip
    cancelled = []
    monkeypatch.setattr(FakeDaemon, "cancel", lambda self, job: cancelled.append(job))
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert "1 new" in acquire._search(run, rows, "search")
    assert cancelled == ["Music\\Artist C\\Artist C - Gone Song.flac"]
    assert len(FakeDaemon.downloads) == 2
    assert next(monotonic) < acquire.TRANSFER_SECONDS  # given up at its speed, long before the limit


def test_filed_and_attempts_cleared(run: Run) -> None:
    FakeDaemon.files["Gone Song"] = [("u1", "Music\\Artist C\\Singles\\01 - Gone Song.flac", 180, "fail"),
                                     ("u2", "Music\\Artist C\\Artist C - Gone Song.flac", 180, "ok")]  # fmt: skip
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert "1 new" in acquire._search(run, rows, "search")
    con = run.connect()
    assert [r[0] for r in con.execute("SELECT path FROM files WHERE path LIKE 'Artist C/%'")] == [
        "Artist C/Artist C - Gone Song.flac"
    ]
    assert not con.execute("SELECT 1 FROM attempts WHERE song_key = 'spotify:s3'").fetchone()
    assert con.execute("SELECT source, song FROM events ORDER BY id DESC LIMIT 1").fetchone()[:] == (
        "soulseek",
        "spotify:s3",
    )
    con.close()
    assert not any((run.paths.inbox("soulseek")).iterdir())  # nothing left in the inbox


def test_a_find_has_its_file_at_once_and_a_song_keeps_its_stage_until_counted(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pages follow a song through acquire.track's stages: adding to the library after the download, and the
    stage stays until its search is counted (and a miss handed to the fallback), so no page sees it searched and
    neither counted nor found. A find has its file at once, without waiting for Library upkeep."""
    seen: list[tuple[str, str | None]] = []
    count, finish = acquire._count, acquire.finish

    def counting(con, purpose: str, key: str, action: str, report: dict | None = None) -> None:
        seen.append((action, run.fetching.get(key, {}).get("stage")))
        count(con, purpose, key, action, report)

    def finishing(r: Run, con, dest: Path, want: Want, cover: Path | None = None) -> None:
        seen.append(("finish", r.fetching.get(want.key, {}).get("stage")))
        finish(r, con, dest, want, cover)

    monkeypatch.setattr(acquire, "_count", counting)
    monkeypatch.setattr(acquire, "finish", finishing)
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert acquire._search(run, rows, "search", new=True) == "1 of 1 songs: 1 not found"
    assert seen == [("not found", "searching")] and "fallback" in run.after and run.fetching == {}
    FakeDaemon.files["Gone Song"] = [("u2", "Music\\Artist C\\Artist C - Gone Song.flac", 180, "ok")]
    seen.clear()
    assert acquire._search(run, missing(run), "search") == "1 of 1 songs: 1 new"
    assert seen == [("finish", "filing"), ("new", "filing")] and run.fetching == {}
    con = run.connect()
    file = con.execute("SELECT file FROM songs WHERE key = 'spotify:s3'").fetchone()[0]
    con.close()
    assert file == "Artist C/Artist C - Gone Song.flac"  # (before any Library upkeep)


def test_through_slskd(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """slskd backend: its downloads folder (echolot/<name>) is the inbox, the search is closed afterwards."""
    downloads = run.paths.music / "inbox" / "slskd"
    closed = []

    class FakeSlskd(FakeDaemon):
        def download(self, search_job: str, c: soulseek.Candidate, parent_dir: str, settings: dict) -> str:
            assert parent_dir.startswith("echolot/")
            return super().download(search_job, c, str(downloads / parent_dir), settings)

        def close(self, job: str) -> None:
            closed.append(job)

    monkeypatch.setattr(slskd, "connect", lambda con, vault, opts: FakeSlskd(opts.slskd_url))
    con = run.connect()
    with con:
        options.update(con, options.Soulseek, backend="slskd", slskd_downloads=str(downloads))
    con.close()
    FakeDaemon.files["Gone Song"] = [("u2", "Music\\Artist C\\Artist C - Gone Song.flac", 180, "ok")]
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert "1 new" in acquire._search(run, rows, "search")
    assert closed == ["search:Gone Song"]
    assert not any((downloads / "echolot").iterdir())  # moved into the library, nothing left behind


def test_nothing_found_counts_a_try_and_loosens(run: Run) -> None:
    con = run.connect()
    with con:
        con.execute("UPDATE attempts SET tries = 4 WHERE song_key = 'spotify:s3'")
    con.close()
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert "1 not found" in acquire._search(run, rows, "search")
    _, _, _, settings = FakeDaemon.searches[-1]
    assert not settings["search"]["necessaryCond"]["strictArtist"]  # (never: rules.prejudge checks the artist)
    con = run.connect()
    assert con.execute("SELECT tries FROM attempts WHERE song_key = 'spotify:s3'").fetchone()[0] == 5
    con.close()


def test_daemon_restart_counts_no_try(run: Run) -> None:
    FakeDaemon.lost = True
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    assert "1 interrupted" in acquire._search(run, rows, "search")
    con = run.connect()
    assert con.execute("SELECT tries FROM attempts WHERE song_key = 'spotify:s3'").fetchone()[0] == 3
    con.close()
    assert "spotify:s3" not in run.handled  # a run going on from this one searches it again


def test_upgrade_replaces_the_lossy_copy(run: Run) -> None:
    """A genuine FLAC found by the upgrade search replaces the library's MP3."""
    FakeDaemon.files["First Song"] = [("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok")]
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    message = acquire.upgrade(run)
    assert "1 upgrade" in message
    _, _, _, settings = FakeDaemon.searches[-1]
    assert settings["search"]["necessaryCond"]["formats"] == ["flac"]
    con = run.connect()
    paths = sorted(r[0] for r in con.execute("SELECT path FROM files WHERE path LIKE 'Artist A/%'"))
    con.close()
    assert paths == ["Artist A/Artist A - First Song.flac"]
    assert list(run.paths.inbox("replaced").rglob("*.mp3"))


def test_an_upgrade_unlike_the_copy_waits_in_review(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A FLAC whose names say it is the song, but which the release's audio did not confirm and which sounds
    unlike the library's copy (another recording by identity.alike), waits in Review; the copy stays. One
    as alike as the same recording replaces it."""
    FakeDaemon.files["First Song"] = [("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok")]
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    monkeypatch.setattr(acquire.identity, "alike", lambda a, b: 0.61)
    assert "1 upgrade" not in acquire.upgrade(run)
    assert (run.paths.tracks / "Artist A/Artist A - First Song.mp3").exists()
    con = run.connect()
    action, audio_note = con.execute("SELECT action, audio FROM events ORDER BY id DESC LIMIT 1").fetchone()
    con.close()
    assert action == "confirm" and "unlike your copy (0.61)" in audio_note


def test_an_upgrade_alike_the_copy_replaces_it(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeDaemon.files["First Song"] = [("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok")]
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    monkeypatch.setattr(acquire.identity, "alike", lambda a, b: 0.93)  # the same recording
    assert "1 upgrade" in acquire.upgrade(run)


def test_a_song_another_run_searches_is_left_to_it(run: Run) -> None:
    """A file another run is still searching for (SEARCHING) is not searched again."""
    FakeDaemon.files["First Song"] = [("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok")]
    acquire.SEARCHING.add("Artist A/Artist A - First Song.mp3")
    try:
        message = acquire.upgrade(run)
    finally:
        acquire.SEARCHING.clear()
    assert message == "2 of 3 songs: 2 not found" and not FakeDaemon.downloads  # the other two: not on Soulseek
    assert "First Song" not in str(FakeDaemon.searches)
    assert (run.paths.tracks / "Artist A/Artist A - First Song.mp3").exists()


def test_a_fake_flac_is_not_downloaded_again_for_an_upgrade(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A FLAC made from an MP3 is no upgrade and is skipped (name and exact size) by later searches."""
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, True, {"verdict": "lossy"}))
    FakeDaemon.files["First Song"] = [("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok")]
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    acquire.upgrade(run)
    con = run.connect()
    fake = con.execute("SELECT file_name, fake, peer_bytes FROM events WHERE action = 'duplicate'").fetchone()
    con.close()
    assert tuple(fake) == ("Artist A - First Song", 1, 1) and len(FakeDaemon.downloads) == 1
    acquire.upgrade(run)
    assert len(FakeDaemon.downloads) == 1
    assert (run.paths.tracks / "Artist A/Artist A - First Song.mp3").exists()
    FakeDaemon.files["First Song"] = [("u2", "Share\\First Song (2024).flac", 201, "ok")]  # the same file, renamed
    acquire.upgrade(run)
    assert len(FakeDaemon.downloads) == 1


def test_an_identical_copy_of_a_ruled_out_file_is_skipped(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Within one search, a file of the same size as one its content ruled out is not downloaded: a copy."""
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, True, {"verdict": "lossy"}))
    FakeDaemon.files["First Song"] = [
        ("u1", "Music\\Artist A\\Artist A - First Song.flac", 201, "ok"),
        ("u2", "Share\\Artist A - First Song.flac", 201, "ok"),
    ]
    results = FakeDaemon.results
    monkeypatch.setattr(FakeDaemon, "results", lambda self, job: [replace(c, size=7) for c in results(self, job)])
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    acquire.upgrade(run)
    assert FakeDaemon.downloads == ["Music\\Artist A\\Artist A - First Song.flac"]


def test_levels_and_due() -> None:
    assert acquire.level(0) == (False, {}) and acquire.level(2) == (True, {"desperate": True})
    assert acquire.level(7) == (True, {"desperate": True, "strict_artist": False})


def test_login_failure_counts_no_try(run: Run) -> None:
    """Daemon not logged in: no search starts and no try is counted."""
    FakeDaemon.ready = False
    with pytest.raises(soulseek.DaemonError, match="Soulseek not logged in"):
        acquire._search(run, missing(run), "search")
    assert FakeDaemon.searches == []
    con = run.connect()
    assert con.execute("SELECT tries FROM attempts WHERE song_key = 'spotify:s3'").fetchone()[0] == 3
    con.close()


def test_a_lost_login_is_waited_for(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Login lost mid-run: the song counts no try, the run waits for the login and goes on; a login that
    stays out stops the run."""
    con = run.connect()
    with con:
        options.update(con, options.Soulseek, parallel=1)
    con.close()
    monkeypatch.setattr(acquire, "SOULSEEK_POLL", 0.01)
    looks = []
    status = FakeDaemon.status

    def flaky(self) -> dict:
        looks.append(FakeDaemon.ready)
        if not FakeDaemon.ready and looks.count(False) >= 3:
            FakeDaemon.ready = True
        return status(self)

    search = FakeDaemon.search

    def drops_once(self, *args):
        if len(FakeDaemon.searches) == 0:
            FakeDaemon.ready = False
        return search(self, *args)

    monkeypatch.setattr(FakeDaemon, "status", flaky)
    monkeypatch.setattr(FakeDaemon, "search", drops_once)
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"] * 2
    message = acquire._search(run, rows, "search")
    assert "1 interrupted" in message and not run.stop.is_set() and len(FakeDaemon.searches) == 2  # went on
    monkeypatch.setattr(acquire, "SOULSEEK_WAIT", 0)
    monkeypatch.setattr(FakeDaemon, "status", status)
    FakeDaemon.ready, FakeDaemon.searches[:] = True, []
    monkeypatch.setattr(FakeDaemon, "search", lambda self, *a: setattr(FakeDaemon, "ready", False) or search(self, *a))
    with pytest.raises(soulseek.DaemonError, match=r"not logged in for 20 min.*1 of 2 songs: 1 interrupted"):
        acquire._search(run, rows, "search")  # (its message says so, not that somebody cancelled it)
    assert run.stop.is_set() and len(FakeDaemon.searches) == 1  # stays out: the rest waits for the next run


class FakeYtDlp:
    """Search results per site; fetch writes a WAV of the result's length, or fails with errors[url]."""

    def __init__(self, results: dict[str, list[dict]], errors: dict[str, str]) -> None:
        self.results, self.errors, self.fetched, self.queries = results, errors, [], []

    def search(self, query: str, site: str, stop: threading.Event) -> list[dict]:
        self.queries.append(query)
        return self.results.get(site, [])

    def fetch(self, url: str, dest: Path, stop: threading.Event, info: dict | None = None) -> tuple[Path | None, str]:
        self.fetched.append(url)
        if url in self.errors:
            return None, self.errors[url]
        wav(
            dest.with_suffix(".wav"), next(r["duration"] for rs in self.results.values() for r in rs if r["url"] == url)
        )
        return dest.with_suffix(".wav"), ""


def hit(url: str, uploader: str, title: str, seconds: int) -> dict:
    return {"url": url, "uploader": uploader, "title": title, "duration": seconds}


def test_fallback_keeps_another_length_for_review(run: Run) -> None:
    """With only other lengths found (SoundCloud copy DRM-protected), the nearest is kept for review, once,
    and the report says why."""
    want = Want("LAWTON", "Believe In", 200, "spotify:lawton")
    video = "LAWTON, Trancemaster Krause & Caroline Roxy - Believe In (Official Visualizer)"
    extended = hit("yt2", "Trance Paradise", "LAWTON - Believe In (Extended Mix)", 245)
    youtube = [hit("yt1", "Armada Music TV", video, 219), extended]
    soundcloud = [hit("sc1", "LAWTON", "Believe In", 200)]
    ydl = FakeYtDlp({"youtube": youtube, "soundcloud": soundcloud}, {"sc1": "DRM-protected"})
    con = run.connect()
    action, report = acquire._fallback_song(run, con, ydl, want, 2, strict_probable=True)
    assert action == "mismatch" and ydl.fetched == ["sc1", "yt1"]
    assert ydl.queries == ['LAWTON Believe In "Provided to YouTube"', "LAWTON Believe In", "LAWTON Believe In"]
    assert report["youtube"] == {"results": 2, "fits": 0, "rejected": {"another length": 2}, "tried": []}
    assert report["soundcloud"]["tried"] == [["Believe In", "download failed", "DRM-protected"]]
    assert report["near"] == ["youtube", video, 219, "mismatch", ""]
    assert filing.in_review(run.paths, "LAWTON", "Believe In")
    assert acquire._fallback_song(run, con, ydl, want, 2, strict_probable=True)[0] == "not found"
    assert ydl.fetched.count("yt1") == 1  # one waits for review already
    con.close()


def test_a_download_rejected_before_is_not_downloaded_again(run: Run) -> None:
    """A file kept for review is skipped when the same name and length show up again from another peer."""
    FakeDaemon.files["Gone Song"] = [("u1", "Music\\Artist C\\Album\\07 Track Seven.flac", 180, "ok")]
    rows = [r for r in missing(run) if r["key"] == "spotify:s3"]
    acquire._search(run, rows, "search")
    assert len(FakeDaemon.downloads) == 1
    FakeDaemon.files["Gone Song"].append(("u2", "Share\\Artist C\\07 Track Seven.flac", 181, "ok"))  # another peer
    acquire._search(run, [r for r in missing(run) if r["key"] == "spotify:s3"], "search")
    assert len(FakeDaemon.downloads) == 1
    con = run.connect()
    result = con.execute("SELECT result FROM attempts WHERE song_key = 'spotify:s3'").fetchone()[0]
    con.close()
    assert '"rejected before": 2' in result


def test_a_damaged_download_is_skipped_for_the_next_result(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A damaged download is logged and never fetched again (same name and size); the next result is filed."""
    broken = "Music\\Artist C\\Artist C - Gone Song.wav"
    FakeDaemon.files["Gone Song"] = [("u1", broken, 180, "ok"), ("u2", "Share\\Artist C - Gone Song.wav", 180, "ok")]

    checked: list[Path] = []

    def prepare(p: Path, keep_hires: bool = False) -> audio.Prepared:
        checked.append(p)
        if FakeDaemon.downloads[-1] == broken:
            raise audio.Damaged("damaged FLAC (1 decoding error: invalid frame)")
        return audio.Prepared(p, False, None)

    monkeypatch.setattr(audio, "prepare", prepare)
    acquire._search(run, [r for r in missing(run) if r["key"] == "spotify:s3"], "search")
    assert FakeDaemon.downloads == [broken, "Share\\Artist C - Gone Song.wav"]
    con = run.connect()
    row = con.execute("SELECT song, file_name, peer_bytes, reason FROM events WHERE action = 'damaged'").fetchone()
    name = "Artist C - Gone Song"  # (a search result's name: without folders and extension)
    assert tuple(row) == ("spotify:s3", name, 1, "damaged FLAC (1 decoding error: invalid frame)")
    facts = con.execute("SELECT peer, peer_path, arrived FROM events WHERE file_name = ? ORDER BY id", (name,))
    assert [tuple(r) for r in facts] == [("u1", broken, 18044), ("u2", "Share\\Artist C - Gone Song.wav", 18044)]
    assert all(p.parent.name.startswith(".") for p in checked)  # Echolot's own copy, not the daemon's file
    assert filing.was_rejected(filing.rejected_before(con, "spotify:s3"), name, 180, 1)
    assert not filing.was_rejected(filing.rejected_before(con, "spotify:s3"), name, 180, 2)  # another file
    con.close()


def test_a_fallback_download_keeps_its_page(run: Run) -> None:
    """A YouTube download's page is stored in the event and the DOWNLOAD tag."""
    want = Want("Artist C", "Gone Song", 180, "spotify:s3")
    ydl = FakeYtDlp(
        {"youtube": [hit("https://www.youtube.com/watch?v=gone", "Artist C", "Artist C - Gone Song", 180)]}, {}
    )
    con = run.connect()
    action, _ = acquire._fallback_song(run, con, ydl, want, 2, strict_probable=True)
    assert action == "new"
    assert con.execute("SELECT url FROM events WHERE action = 'new' ORDER BY id DESC").fetchone()[0].endswith("v=gone")
    path = run.paths.tracks / con.execute("SELECT path FROM events WHERE action = 'new' ORDER BY id DESC").fetchone()[0]
    con.close()
    assert tagging.read(path)["download"] == "https://www.youtube.com/watch?v=gone"


def test_a_filed_song_is_tagged_from_the_song(run: Run) -> None:
    """Tags come from the song: artist, title, Spotify page; DOWNLOAD is Soulseek."""
    FakeDaemon.files["Gone Song"] = [("u2", "Music\\Artist C\\Artist C - Gone Song.wav", 180, "ok")]
    acquire._search(run, [r for r in missing(run) if r["key"] == "spotify:s3"], "search")
    tags = tagging.read(run.paths.tracks / "Artist C" / "Artist C - Gone Song.wav")
    assert (tags["artists"], tags["title"]) == (["Artist C"], "Gone Song")
    assert (tags["sources"], tags["download"]) == (["https://open.spotify.com/track/s3"], "Soulseek")


def test_a_filed_song_has_its_file_before_its_lyrics_are_looked_up(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """The look-up beside (lyrics.due) finds the song by its file: without it, it had nothing to do."""
    due: list[int] = []
    monkeypatch.setattr(lyrics, "KINDS", (*lyrics.KINDS, "wav"))
    monkeypatch.setattr(lyrics, "arrived", lambda con, paths, rel: due.append(len(lyrics.due(con, rel))))
    FakeDaemon.files["Gone Song"] = [("u2", "Music\\Artist C\\Artist C - Gone Song.wav", 180, "ok")]
    acquire._search(run, [r for r in missing(run) if r["key"] == "spotify:s3"], "search")
    assert due == [1]


def test_a_run_that_gives_way_leaves_the_rest(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """On give_way the song in progress ends and the rest is left for the resumed run."""
    con = run.connect()
    with con:
        options.update(con, options.Soulseek, parallel=1)
    con.close()
    search = FakeDaemon.search

    def search_then_due(self, *args):
        run.give_way.set()
        return search(self, *args)

    monkeypatch.setattr(FakeDaemon, "search", search_then_due)
    rows = missing(run) * 3
    message = acquire._search(run, rows, "search")
    assert len(rows) > 1 and len(FakeDaemon.searches) == 1
    assert run.left == len(rows) - 1 and message.endswith(f"; {run.left} left")


def test_a_soundcloud_songs_flac_waits_for_review(run: Run) -> None:
    """A SoundCloud song's FLAC (uploader's names) waits for review, is not searched again meanwhile, and
    replaces the M4A once accepted."""
    FakeDaemon.files["Trance Tune"] = [("u1", "Music\\Uploader\\Uploader - Trance Tune.flac", 400, "ok")]
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 400 WHERE path = 'Uploader/Uploader - Trance Tune.m4a'")
    con.close()
    assert "1 confirm" in acquire.upgrade(run)
    con = run.connect()
    assert con.execute("SELECT 1 FROM files WHERE path = 'Uploader/Uploader - Trance Tune.m4a'").fetchone()
    (item,) = review.items(con, run.paths.music)["kept"]
    assert item.event["action"] == "confirm" and item.event["song"] == "soundcloud:1001"
    with con:
        con.execute("UPDATE upgrades SET last_try = 0")  # due again, but its FLAC waits for an answer
    con.close()
    searches = len(FakeDaemon.searches)
    acquire.upgrade(run)
    assert [s for s in FakeDaemon.searches[searches:] if s[1] == "Trance Tune"] == []
    con = run.connect()
    review.decide(con, run.paths.music, item.event["id"], "accept")
    with con:
        con.execute("UPDATE review_decisions SET decided = '2000-01-01T00:00:00'")
    assert "upgrade Uploader/Uploader - Trance Tune.flac" in review.apply_due(run, con)[-1]
    paths = sorted(r[0] for r in con.execute("SELECT path FROM files WHERE path LIKE 'Uploader/%'"))
    con.close()
    assert paths == ["Uploader/Uploader - Trance Tune.flac"]


def test_an_isrc_links_only_a_file_as_long_with_the_songs_title(run: Run) -> None:
    """Spotify gives an edit and the album version one ISRC, a compilation even another track's: those stay
    missing (searched each), not linked to the file, and are no twins standing for each other."""
    from echolot.library import recordings

    con = run.connect()
    with con:
        con.execute("UPDATE songs SET isrc = 'QZAAA0000001' WHERE key = 'spotify:s1'")
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
        sql = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, 'spotify', ?, ?, ?, ?)"
        con.execute(sql, ("spotify:album", "Artist A", "First Song - Album Version", 428, "QZAAA0000001"))
        con.execute(sql, ("spotify:other", "Artist Q", "Boombox", 199, "QZAAA0000001"))
        listed = "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', ?, ?)"
        con.executemany(listed, [(10, "spotify:album"), (11, "spotify:other")])
    assert recordings.link_isrc(con, run.paths) == 0
    con.close()
    rows = [{"key": k, "isrc": "QZAAA0000002", "length": n, "tries": 0} for k, n in (("a", 229), ("b", 428))]
    assert recordings.twins(rows) == {}
    assert recordings.twins([*rows, {"key": "c", "isrc": "qzaaa-0000002", "length": 231, "tries": 2}]) == {"a": "c"}


def test_a_song_the_library_has_under_other_names_is_linked(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Songs that are the library's recording (same ISRC, or same release audio) are linked, not searched."""
    con = run.connect()
    with con:
        con.execute("UPDATE songs SET isrc = 'QZAAA0000001' WHERE key = 'spotify:s1'")
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
        sql = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, 'spotify', ?, ?, 201, ?)"
        con.execute(sql, ("spotify:twin", "Artist Z", "First Song - Single Version", "QZAAA0000001"))
        con.execute(sql, ("spotify:single", "Artist Y", "First Song (Radio Edit)", "QZBBB0000002"))
        con.executemany("INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', ?, ?)",
                        [(10, "spotify:twin"), (11, "spotify:single")])  # fmt: skip
    from echolot.library import recordings

    assert recordings.link_isrc(con, run.paths) == 1
    catalog.match_songs(con)
    assert con.execute("SELECT file FROM songs WHERE key = 'spotify:twin'").fetchone()[0] == (
        "Artist A/Artist A - First Song.mp3"
    )
    con.close()
    monkeypatch.setattr(identity, "check", lambda con, isrc, path, *args: identity.Evidence("same", "x"))
    rows = [r for r in missing(run) if r["key"] == "spotify:single"]
    assert acquire._search(run, rows, "search") == "1 of 1 songs: 1 linked"
    assert FakeDaemon.searches == []  # not searched
    con = run.connect()
    catalog.match_songs(con)
    assert con.execute("SELECT file FROM songs WHERE key = 'spotify:single'").fetchone()[0] == (
        "Artist A/Artist A - First Song.mp3"
    )
    reasons = [r[0] for r in con.execute("SELECT reason FROM events WHERE action = 'linked' ORDER BY id")]
    con.close()
    assert reasons == [
        "same recording as Artist A/Artist A - First Song.mp3 (ISRC QZAAA0000001)",
        "same recording as Artist A/Artist A - First Song.mp3 (the release's audio)",
    ]


def test_another_version_is_not_linked_by_its_preview_or_its_isrc(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A remix, an instrumental or a live take of a library song is searched for itself, even when its preview
    sounds like the file or it carries the file's ISRC: their names must agree on the version."""
    from echolot.library import recordings

    con = run.connect()
    with con:
        con.execute("UPDATE songs SET isrc = 'QZAAA0000001' WHERE key = 'spotify:s1'")
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
        sql = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, 'spotify', ?, ?, 201, ?)"
        con.execute(sql, ("spotify:live", "Artist A", "First Song - Live", "QZAAA0000001"))
        con.execute(sql, ("spotify:inst", "Artist A", "First Song (Instrumental)", "QZBBB0000002"))
        listed = "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', ?, ?)"
        con.executemany(listed, [(10, "spotify:live"), (11, "spotify:inst")])
    assert recordings.link_isrc(con, run.paths) == 0
    con.close()
    monkeypatch.setattr(identity, "check", lambda con, isrc, path, *args: identity.Evidence("same", "x"))
    rows = [r for r in missing(run) if r["key"] == "spotify:inst"]
    acquire._search(run, rows, "search")
    assert FakeDaemon.searches  # (searched, not linked)
    con = run.connect()
    links = [r[0] for r in con.execute("SELECT link FROM songs WHERE key IN ('spotify:live', 'spotify:inst')")]
    con.close()
    assert links == [None, None]


def test_links_to_another_version_are_undone_once(run: Run) -> None:
    """Songs a preview or an ISRC alone linked to another version's file are missing again, once; links made by
    hand or by the same audio, and those of the same version, stay."""
    from echolot.library import recordings

    con = run.connect()
    path, link = "Artist A/Artist A - First Song.mp3", json.dumps(["Artist A", "First Song", 201])
    sql = "INSERT INTO songs (key, service, artist, title, length, link) VALUES (?, 'spotify', 'Artist A', ?, 201, ?)"
    event = "INSERT INTO events (ts, action, path, song, reason) VALUES ('2026-12-01', 'linked', ?, ?, ?)"
    cases = [("remix", "First Song - Remix", "the release's audio"), ("live", "First Song - Live", "ISRC QZ1")]
    cases += [("same", "First Song - Remix", "the same audio, 0.998"), ("hand", "First Song (Live)", "merged by hand")]
    cases += [("edit", "First Song - Radio Edit", "the release's audio")]
    with con:
        for key, title, why in cases:
            con.execute(sql, (f"spotify:{key}", title, link))
            con.execute(event, (path, f"spotify:{key}", f"same recording as {path} ({why})"))
    assert recordings.unlink_versions(con) == ["Artist A - First Song - Remix", "Artist A - First Song - Live"]
    linked = "SELECT key FROM songs WHERE link IS NOT NULL AND key LIKE 'spotify:%' ORDER BY key"
    assert [r[0] for r in con.execute(linked)] == ["spotify:edit", "spotify:hand", "spotify:same"]
    with con:
        con.execute("UPDATE songs SET link = ? WHERE key = 'spotify:remix'", (link,))
    assert recordings.unlink_versions(con) == []  # (once)
    con.close()


def add_missing(run: Run, key: str, title: str, tries: int = 0, last_try: int = 0, last_fallback: int = 0) -> None:
    con = run.connect()
    with con:
        sql = "INSERT INTO songs (key, service, artist, title, length) VALUES (?, 'spotify', 'Artist N', ?, 200)"
        con.execute(sql, (key, title))
        sql = (
            "INSERT INTO list_songs (list_key, position, song_key) "
            "SELECT 'spotify:likes:1', max(position) + 1, ? FROM list_songs"
        )
        con.execute(sql, (key,))
        if tries or last_fallback:
            sql = "INSERT INTO attempts (song_key, tries, last_try, last_fallback) VALUES (?, ?, ?, ?)"
            con.execute(sql, (key, tries, last_try, last_fallback))
    con.close()


def test_the_sync_searches_new_songs_and_hands_a_miss_to_the_fallback(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sync queues search_new only for a new song and names only those its run brought in (the rest wait in
    search_new's run); search_new takes never-searched songs and queues the fallback only for a miss."""
    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", lambda run: "3 playlists, 0 changed")
    assert lists.sync(run) == "3 playlists, 0 changed" and "search_new" not in run.after

    def fetch(run: Run) -> str:
        add_missing(run, "spotify:new", "New Song")
        return "3 playlists, 1 changed"

    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", fetch)
    assert lists.sync(run) == "3 playlists, 1 changed; 1 new songs to search" and "search_new" in run.after
    run.after.clear()
    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", lambda run: "3 playlists, 0 changed")
    assert lists.sync(run) == "3 playlists, 0 changed" and "search_new" in run.after  # still waiting: unnamed
    run.after.clear()
    acquire.search_new(run)
    assert [s[1] for s in FakeDaemon.searches] == ["New Song"] and "fallback" in run.after
    run.after.clear()
    FakeDaemon.files["Newer Song"] = [("u1", "Music\\Artist N\\Artist N - Newer Song.flac", 200, "ok")]
    add_missing(run, "spotify:newer", "Newer Song")
    acquire.search_new(run)
    assert "fallback" not in run.after  # found: nothing for the fallback
    assert acquire.search_new(run) == "no new songs"


def test_a_recording_listed_twice_is_searched_and_shown_once(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two track ids with one ISRC: searched and shown once (both places listed); once filed, the twin is linked,
    and until then no list sync takes it for a new song (the Soulseek jobs would give way for nothing)."""
    from echolot.jobs import worker
    from echolot.web import stats

    add_missing(run, "spotify:b", "Rebirth", tries=2)
    add_missing(run, "spotify:a", "Rebirth")
    con = run.connect()
    with con:
        con.execute("UPDATE songs SET isrc = 'HKG732264755' WHERE key = 'spotify:a'")
        con.execute("UPDATE songs SET isrc = 'HK-G73-22-64755' WHERE key = 'spotify:b'")
    assert [r["key"] for r in missing(run) if r["title"] == "Rebirth"] == ["spotify:b"]  # searched before
    shown = [r for r in stats.missing(con) if r["title"] == "Rebirth"]
    assert [r["key"] for r in shown] == ["spotify:b"] and shown[0]["in_lists"].count("#") == 2
    con.close()
    FakeDaemon.files["Rebirth"] = [("u1", "Music\\Artist N\\Artist N - Rebirth.flac", 200, "ok")]
    run.trigger = "manual"
    acquire.sweep(run)
    assert [s[1] for s in FakeDaemon.searches].count("Rebirth") == 1
    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", lambda run: "3 playlists, 0 changed")
    run.after.clear()
    assert lists.sync(run) == "3 playlists, 0 changed" and "search_new" not in run.after  # the twin is not new
    worker.upkeep(run)
    con = run.connect()
    files = {r[0] for r in con.execute("SELECT file FROM songs WHERE key IN ('spotify:a', 'spotify:b')")}
    con.close()
    assert files == {"Artist N/Artist N - Rebirth.flac"}


def test_a_song_is_found_under_its_artists_english_name(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A peer file under the artist's alias matches and is filed under the song's name; the alias is searched
    only when the name finds nothing that fits."""
    add_missing(run, "spotify:k1", "Dynamis")
    con = run.connect()
    with con:
        con.execute("UPDATE songs SET artist = '祖堅 正慶', artist_alias = 'Masayoshi Soken' WHERE key = 'spotify:k1'")
    con.close()
    FakeDaemon.files["Dynamis"] = [
        ("u1", "music\\Masayoshi Soken\\ENDWALKER\\Masayoshi Soken - Dynamis.flac", 200, "ok")
    ]
    rows = [r for r in missing(run) if r["key"] == "spotify:k1"]
    assert acquire._search(run, rows, "search") == "1 of 1 songs: 1 new"
    con = run.connect()
    filed = con.execute("SELECT path FROM events WHERE song = 'spotify:k1' AND action = 'new'").fetchone()[0]
    con.close()
    assert filed == "祖堅 正慶/祖堅 正慶 - Dynamis.flac"
    names: list[str] = []

    def one(self, want, tries, artist_name):
        names.append(artist_name)
        if artist_name == want.artist:
            return acquire.Outcome("not found", "no results", {"fits": 0})
        return acquire.Outcome("new", "x", {"fits": 1})

    monkeypatch.setattr(acquire.Fetcher, "_song", one)
    want = Want("祖堅 正慶", "Dynamis", 240, "spotify:k1", alias="Masayoshi Soken")
    assert acquire.Fetcher(run, "search").song(want, 0).action == "new" and names == ["祖堅 正慶", "Masayoshi Soken"]
    names.clear()
    assert acquire.Fetcher(run, "search").song(Want("A", "B", 200, "x"), 0).action == "not found" and names == ["A"]


def test_the_evening_search_takes_each_song_daily_then_weekly(run: Run) -> None:
    now = int(time.time())
    add_missing(run, "spotify:recent", "Recent Song", tries=1, last_try=now - 3600)  # searched an hour ago
    add_missing(run, "spotify:old", "Old Song", tries=8, last_try=now - 2 * 86400)  # weekly by now
    add_missing(run, "spotify:due", "Due Song", tries=8, last_try=now - 7 * 86400)
    run.trigger = "schedule"
    acquire.sweep(run)
    assert sorted(s[1] for s in FakeDaemon.searches) == ["Due Song", "Gone Song"]
    FakeDaemon.searches.clear()
    assert "none due" in acquire.sweep(run)  # all searched just now
    run.trigger = "manual"  # Run now: every missing song, whatever its wait
    acquire.sweep(run)
    assert sorted(s[1] for s in FakeDaemon.searches) == ["Due Song", "Gone Song", "Old Song", "Recent Song"]


def test_the_fallback_takes_new_misses_first_and_the_upgrade_waits(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never-tried songs go first; a lossy file filed from YouTube waits half a day for its first FLAC search."""
    add_missing(run, "spotify:new", "New Song", tries=1, last_try=int(time.time()))
    con = run.connect()
    with con:
        con.execute(
            "UPDATE attempts SET last_fallback = ? WHERE song_key = 'spotify:s3'", (int(time.time()) - 8 * 86400,)
        )
    con.close()
    ydl = FakeYtDlp({"youtube": [hit("yt-new", "Artist N", "Artist N - New Song", 200)]}, {})
    monkeypatch.setattr(acquire.ytdlp, "YtDlp", lambda *a, **k: ydl)
    assert acquire.fallback(run).startswith("1 of ")
    first = [q.split(' "')[0] for q in ydl.queries if q.endswith('"Provided to YouTube"')]
    assert first.index("Artist N New Song") < first.index("Artist C Gone Song")  # never tried before tried
    con = run.connect()
    tries, last = con.execute("SELECT tries, last_try FROM upgrades WHERE song_key = 'spotify:new'").fetchone()
    con.close()
    assert tries == 1 and not acquire.upgrade_due(tries, last, time.time())


def test_a_failing_search_is_no_try(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A site whose search fails (YouTube's bot check) is left out for the rest of the run, SoundCloud asked all
    the same; such a try is due again a day later, not a week. With both failing the run ends, and waits for its
    schedule (no resume, which would ask both again at once)."""

    class Walled(FakeYtDlp):
        def search(self, query: str, site: str, stop: threading.Event) -> list[dict]:
            self.queries.append(f"{site}: {query}")
            if site in self.walled:
                raise acquire.ytdlp.SearchFailed(f"{site} search failed: Sign in to confirm you're not a bot")
            return []

    for n in range(3):
        add_missing(run, f"spotify:w{n}", f"Walled {n}", tries=1)
    ydl = Walled({}, {})
    ydl.walled = {"youtube"}
    monkeypatch.setattr(acquire.ytdlp, "YtDlp", lambda *a, **k: ydl)
    run.trigger = "manual"
    acquire.fallback(run)
    youtube = [q for q in ydl.queries if q.startswith("youtube")]
    soundcloud = [q for q in ydl.queries if q.startswith("soundcloud")]
    assert len(youtube) == 1 and len(soundcloud) >= 3  # benched after its first failure, the other site on
    con = run.connect()
    rows = con.execute(
        "SELECT last_fallback, fallback_result FROM attempts WHERE song_key LIKE 'spotify:w%'"
    ).fetchall()
    con.close()
    assert rows and all(r["last_fallback"] for r in rows)
    assert all(json.loads(r["fallback_result"])["youtube"]["failed"] for r in rows)
    scheduled = Run(BY_NAME["fallback"], run.settings, run.vault, "schedule")
    scheduled.stop = threading.Event()
    assert acquire.fallback(scheduled) == "none due"  # not before a day
    con = run.connect()
    with con:
        con.execute("UPDATE attempts SET last_fallback = last_fallback - 86400 - 60 WHERE song_key LIKE 'spotify:w%'")
    con.close()
    ydl.queries.clear()
    acquire.fallback(scheduled)
    assert len([q for q in ydl.queries if q.startswith("soundcloud")]) >= 3  # a day later: due again
    ydl.queries.clear()
    ydl.walled = {"youtube", "soundcloud"}
    again = Run(BY_NAME["fallback"], run.settings, run.vault, "manual")
    again.stop = threading.Event()
    acquire.fallback(again)
    assert len(ydl.queries) == 2 and again.left == 0  # one song: both fail, the rest waits for the schedule
    assert any("searches fail" in line for _, line in again.log)


def test_a_song_that_breaks_the_fallback_waits_its_week(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error in one song's search fails the run, but the song is stamped: the next run starts with the
    others instead of failing on it again."""
    for n in range(2):
        add_missing(run, f"spotify:b{n}", f"Broken {n}", tries=1)
    searched: list[str] = []

    def one_song(run_, con, ydl, want, tries, strict, listed=None, down=None):
        searched.append(want.key)
        if len(searched) == 1:
            raise OSError("disk full")
        return "not found", {}

    monkeypatch.setattr(acquire, "_fallback_song", one_song)
    monkeypatch.setattr(acquire.ytdlp, "YtDlp", lambda *a, **k: None)
    with pytest.raises(OSError):
        acquire.fallback(run)
    again = Run(BY_NAME["fallback"], run.settings, run.vault, "schedule")
    again.stop = threading.Event()
    acquire.fallback(again)
    assert len(searched) > 1 and searched.count(searched[0]) == 1  # the others, not the broken one again


def test_a_search_by_hand_that_gives_way_goes_on_where_it_was(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A manual search that gives way resumes without the songs already handled and counts on, so every
    song is searched exactly once."""
    for n in range(4):
        add_missing(run, f"spotify:m{n}", f"Missing {n}", tries=1)
    searched: list[str] = []

    def one_song(run_, con, ydl, want, tries, strict, listed=None, down=None):
        searched.append(want.key)
        if len(searched) == 2:
            run_.give_way.set()  # a more urgent job of the home connection is due
        return "not found", {}

    monkeypatch.setattr(acquire, "_fallback_song", one_song)
    monkeypatch.setattr(acquire.ytdlp, "YtDlp", lambda *a, **k: None)
    run.trigger = "manual"
    message = acquire.fallback(run)
    total = len(searched) + run.left
    assert len(searched) == 2 and run.left == total - 2 and message.endswith(f"; {run.left} left")
    assert run.handled == set(searched)

    again = Run(BY_NAME["fallback"], run.settings, run.vault, "manual")  # as worker.resume builds it
    again.stop, again.skip = threading.Event(), frozenset(run.handled)
    said = []
    monkeypatch.setattr(
        again,
        "say",
        lambda text, done=None, total=None: said.append((text, done, total)) or Run.say(again, text, done, total),
    )
    acquire.fallback(again)
    assert len(searched) == total and len(set(searched)) == total  # every song, each once
    assert said[0][0].startswith(f"3 of {total}: ") and (again.done, again.total) == (total - 1, total)


def test_a_fallback_download_the_library_has_is_linked(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fallback download that sounds like a library file under other names is linked, not filed."""
    monkeypatch.setattr(identity, "same_master", lambda a, b: 0.995)
    wav(run.paths.tracks / "Other Name" / "Other Name - Gone Song (Radio Edit).wav", 181)
    con = run.connect()
    catalog.refresh(con, run.paths.tracks)
    ydl = FakeYtDlp({"youtube": [hit("yt-gone", "Artist C", "Artist C - Gone Song", 180)]}, {})
    action, _ = acquire._fallback_song(run, con, ydl, Want("Artist C", "Gone Song", 180, "spotify:s3"), 2, True)
    con.close()
    assert action == "linked" and not (run.paths.tracks / "Artist C" / "Artist C - Gone Song.wav").exists()


@pytest.mark.parametrize(("names", "for_review"), [("exact", False), ("probable", True)])
def test_a_soundcloud_flac_with_the_same_audio_takes_over(
    run: Run, monkeypatch: pytest.MonkeyPatch, names: str, for_review: bool
) -> None:
    """A FLAC with the M4A's audio replaces it at once; with probable names it is also listed as filed for a
    last look."""
    FakeDaemon.files["Trance Tune"] = [("u1", "Music\\Uploader\\Uploader - Trance Tune.flac", 400, "ok")]
    monkeypatch.setattr(identity, "same_master", lambda a, b: 0.999)
    if names == "probable":
        monkeypatch.setattr(filing, "identify", lambda *a: ("probable", "the artist is not named"))
    con = run.connect()
    with con:
        con.execute("UPDATE files SET duration = 400 WHERE path = 'Uploader/Uploader - Trance Tune.m4a'")
    con.close()
    assert "1 upgrade" in acquire.upgrade(run)
    con = run.connect()
    paths = sorted(r[0] for r in con.execute("SELECT path FROM files WHERE path LIKE 'Uploader/%'"))
    e = con.execute("SELECT matched, audio FROM events WHERE action = 'upgrade' ORDER BY id DESC").fetchone()
    filed = review.items(con, run.paths.music)["filed"]
    con.close()
    assert paths == ["Uploader/Uploader - Trance Tune.flac"] and e["audio"] == "the same audio as your copy (0.999)"
    assert (e["matched"] == "probable") is for_review and bool(filed) is for_review


def test_new_songs_join_a_running_search_and_a_miss_starts_the_fallback_at_once(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow download holds up only its own place: songs that come meanwhile are searched in the same run
    (one filed, one missed), and the miss starts the fallback while the slow one still downloads."""
    monkeypatch.setattr(acquire, "REFILL_SECONDS", 0.05)
    monkeypatch.setattr(acquire, "POLL_SECONDS", 0.01)
    started: list[str] = []
    run.start_job = started.append
    FakeDaemon.files["Slow Song"] = [("u1", "Music\\Artist N\\Artist N - Slow Song.flac", 200, "held")]
    FakeDaemon.files["Late Song"] = [("u2", "Music\\Artist N\\Artist N - Late Song.flac", 200, "ok")]
    add_missing(run, "spotify:slow", "Slow Song")
    result: list[str] = []
    search = threading.Thread(target=lambda: result.append(acquire.search_new(run)))
    search.start()
    try:
        end = time.monotonic() + 10
        while "Music\\Artist N\\Artist N - Slow Song.flac" not in FakeDaemon.downloads:
            assert time.monotonic() < end, "the slow download never started"
            time.sleep(0.02)
        add_missing(run, "spotify:late", "Late Song")
        add_missing(run, "spotify:nowhere", "Nowhere Song")
        while len(run.log) < 2:
            assert time.monotonic() < end, "the songs that came waited for the slow one"
            time.sleep(0.02)
        assert search.is_alive() and started == ["fallback"]  # the slow one still downloads
        assert sorted(line for _, line in run.log) == [
            "Artist N – Late Song: new · Artist N - Late Song.flac",
            "Artist N – Nowhere Song: not found · no results",
        ]
    finally:
        FakeDaemon.release.set()
        search.join(10)
    assert result == ["3 of 3 songs: 2 new, 1 not found"], result


def test_a_long_runs_searches_are_spread_evenly(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not all Soulseek allows at once and then none for two minutes. A few songs are searched right away, and a
    stopped run waits for nothing."""
    waited: list[bool] = []
    with monkeypatch.context() as patched:
        patched.setattr(acquire.Pace, "wait", lambda pace, run: waited.append(True))
        for songs, paced in ((acquire.LONG_RUN - 1, 0), (acquire.LONG_RUN, 1)):
            acquire.Fetcher(run, "upgrade", songs).song(Want("A", "B", 200, "x"), 0)
            assert len(waited) == paced
    monkeypatch.setattr(acquire.Pace, "GAP", 0.05)
    pace, began = acquire.Pace(), time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        ended = sorted(pool.map(lambda _: pace.wait(run) or time.monotonic() - began, range(5)))
    assert all(at >= n * 0.05 for n, at in enumerate(ended))
    run.stop.set()
    pace.free = time.monotonic() + 60
    pace.wait(run)
    assert time.monotonic() - began < 30


def test_a_lossy_song_is_searched_less_and_less() -> None:
    hours = {0: 0, 1: 12, 2: 24, 3: 48, 4: 72, 11: 72, 12: 168, 24: 168, 25: 672, 90: 672}
    for tries, wait in hours.items():
        assert acquire.upgrade_due(tries, 10**9, 10**9 + wait * 3600)
        assert not wait or not acquire.upgrade_due(tries, 10**9, 10**9 + wait * 3600 - 3600)


def unclear(share: float, fit: int) -> identity.Evidence:
    return identity.Evidence("", f"audio unclear ({share:.2f}), {fit} of 5 parts fit", share, fit)


@pytest.mark.parametrize(
    ("sounds", "filed", "downloads"),
    [
        ([unclear(0.75, 5), identity.Evidence("same", "audio of the release (0.95)")], 1, 2),  # the better one
        ([unclear(0.78, 5), unclear(0.72, 4)], 0, 2),  # the more alike of two
        ([unclear(0.75, 5), identity.Evidence("other", "audio differs from the release (0.55)")], 0, 2),
        ([unclear(0.75, 5)], 0, 1),  # nothing else to try
        ([unclear(0.75, 5), *[identity.Evidence("other", "audio differs (0.5)")] * 3], 0, 3),  # two more at most
        ([unclear(0.75, 3), identity.Evidence("same", "audio of the release (0.9)")], 1, 2),
        ([unclear(0.75, 3)], None, 1),  # Review
    ],
)
def test_an_unclear_sound_waits_for_a_better_result(
    run: Run, monkeypatch: pytest.MonkeyPatch, sounds: list, filed: int | None, downloads: int
) -> None:
    add_missing(run, "spotify:grey", "Grey Song")
    files = [(f"u{n}", f"Artist N\\Album {n}\\Artist N - Grey Song.mp3", 200, "ok") for n in range(len(sounds))]
    FakeDaemon.files = {"Grey Song": files}
    heard = iter(sounds)
    monkeypatch.setattr(filing.Want, "heard", lambda self, con, path: next(heard))
    with contextlib.closing(run.connect()) as con:
        row = con.execute("SELECT * FROM songs WHERE key = 'spotify:grey'").fetchone()
    outcome = acquire.Fetcher(run, "search").song(acquire.want_of(row), 0)
    assert len(FakeDaemon.downloads) == downloads
    with contextlib.closing(run.connect()) as con:
        peers = [r[0] for r in con.execute("SELECT peer FROM events WHERE song = 'spotify:grey' AND action = 'new'")]
        waits = con.execute("SELECT path FROM events WHERE song = 'spotify:grey' AND action = 'wrong-song'").fetchall()
    assert peers == ([] if filed is None else [f"u{filed}"])
    assert (outcome.action == "new") is (filed is not None)
    if filed is None:
        assert len(waits) == 1 and "review" in waits[0]["path"]
    assert not list(run.paths.inbox("soulseek").glob(".*"))  # nothing left behind


def test_an_odd_length_without_a_preview_is_filed_to_confirm(run: Run) -> None:
    for key, title, seconds in (("spotify:odd", "Odd Song", 207), ("spotify:even", "Even Song", 203)):
        add_missing(run, key, title)
        FakeDaemon.files[title] = [("u", f"Artist N\\Album\\Artist N - {title}.mp3", seconds, "ok")]
        with contextlib.closing(run.connect()) as con:
            row = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
            assert acquire.Fetcher(run, "search").song(acquire.want_of(row), 0).action == "new"
    with contextlib.closing(run.connect()) as con:
        sql = "SELECT title, matched, reason FROM events WHERE action = 'new' AND song LIKE 'spotify:%' ORDER BY id"
        odd, even = [r for r in con.execute(sql) if r["title"] in ("Odd Song", "Even Song")]
        assert odd["matched"] == "probable" and odd["reason"].startswith("7 s longer") and even["matched"] == "exact"
        up = [i for i in review.items(con, run.paths.music)["filed"] if i.event["title"] in ("Odd Song", "Even Song")]
    assert [(i.event["title"], i.verdict[0]) for i in up] == [("Odd Song", "Odd length")]


def test_another_version_goes_to_review_however_it_sounds(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    add_missing(run, "spotify:grey", "Grey Song")
    FakeDaemon.files = {"Grey Song": [("u", "Artist N\\Album\\Artist N - Grey Song (Somebody Remix).mp3", 200, "ok")]}
    monkeypatch.setattr(filing.Want, "heard", lambda self, con, path: unclear(0.75, 5))
    with contextlib.closing(run.connect()) as con:
        row = con.execute("SELECT * FROM songs WHERE key = 'spotify:grey'").fetchone()
    outcome = acquire.Fetcher(run, "search").song(acquire.want_of(row), 0)
    assert outcome.action == "not found" and outcome.report["version"][1] == "wrong-song"
    assert not list(run.paths.inbox("soulseek").glob(".*"))
