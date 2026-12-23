"""Even volume: each file's loudness (library/loudness, jobs/loudness), and what the player gets of it."""

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import loudness as job
from echolot.jobs import schedule
from echolot.jobs.worker import Run
from echolot.library import loudness
from echolot.settings import vault
from echolot.web import cache, create_app


def test_a_retag_keeps_it_and_another_audio_is_measured_again(settings: Settings, monkeypatch) -> None:
    run = Run(schedule.BY_NAME["loudness"], settings, vault.Vault.from_env(settings.data_dir, {}), "after")
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE files SET duration = 200")
    files = con.execute("SELECT count(*) FROM files").fetchone()[0]
    for (path,) in con.execute("SELECT path FROM files").fetchall():
        (settings.library_dir / path).parent.mkdir(parents=True, exist_ok=True)
        (settings.library_dir / path).touch()
    monkeypatch.setattr(loudness, "measure", lambda path: -8.5)
    assert loudness.due(con) and job.run(run) == f"{files} files measured"
    assert not loudness.due(con) and set(loudness.levels(con).values()) == {-8.5}
    with con:
        con.execute("UPDATE files SET mtime = mtime + 9, size = size + 9")
    assert not loudness.due(con)
    with con:
        con.execute("UPDATE files SET duration = duration + 1 WHERE rowid = 1")
    assert len(loudness.waiting(con)) == 1
    con.close()


def test_the_player_gets_it(settings: Settings, login: Callable[..., TestClient]) -> None:
    client = login(create_app(settings))
    assert "lufs" not in client.get("/player/queue?song=spotify:s1").json()["songs"][0]
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO loudness SELECT path, duration, kbps, -7.5 FROM files WHERE path = "
            "(SELECT file FROM songs WHERE key = 'spotify:s1')"
        )
    con.close()
    cache.clear()
    assert client.get("/player/queue?song=spotify:s1").json()["songs"][0]["lufs"] == -7.5


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_measured_by_ffmpeg(tmp_path: Path) -> None:
    def tone(name: str, volume: str) -> Path:
        make = [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=1000:d=5",
            "-af",
            f"volume={volume}",
            tmp_path / name,
        ]
        subprocess.run(make, check=True)
        return tmp_path / name

    loud, soft = loudness.measure(tone("a.flac", "12dB")), loudness.measure(tone("b.flac", "2dB"))
    assert loud - soft == pytest.approx(10, abs=0.3)
    (tmp_path / "c.flac").write_bytes(b"no audio")
    assert loudness.measure(tmp_path / "c.flac") == loudness.SILENT
