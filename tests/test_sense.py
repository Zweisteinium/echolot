"""Genres and BPM: the container's client, the store of what it heard, the job, the settings and the player's
data (services/sense, library/sense, jobs/genres)."""

import base64
import http.server
import importlib.util
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import COMM, ID3, TBPM

from echolot import db
from echolot.config import Settings
from echolot.jobs import genres as job
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import genres, sense
from echolot.services import sense as container
from echolot.services import spotify
from echolot.settings import options
from echolot.settings.vault import Vault
from echolot.web import create_app

ROOT = Path(__file__).parent.parent
FIRST, SECOND, TUNE = (
    "Artist A/Artist A - First Song.mp3",
    "Artist B/Artist B - Second Song.flac",
    "Uploader/Uploader - Trance Tune.m4a",
)
NAMES = [f"Electronic---Style {i}" for i in range(400)]
NAMES[7], NAMES[9] = "Electronic---Trance", "Electronic---House"
READY = {"status": "ok", "version": 1, "ready": True, "licence": True, "missing": [], "workers": 2, "busy": 0}


def pack(values: Any) -> str:
    return base64.b64encode(np.asarray(values, dtype="<f2").tobytes()).decode()


def answer(top: int = 7, maest: bool = False, bpm: float | None = None, duration: float = 200.0) -> dict[str, Any]:
    """What the container says of a file: `top` is the style it hears most."""
    styles = np.full(400, 0.01)
    styles[top] = 0.9
    heads = {"voice": 0.2, "danceable": 0.9, "aggressive": 0.1, "happy": 0.4, "party": 0.6, "relaxed": 0.2, "sad": 0.1}
    curve = base64.b64encode(bytes([10, 200, 90, 40])).decode()
    out = {
        "version": 1,
        "duration": duration,
        "seconds": 1.5,
        "effnet": pack(styles),
        "embedding": pack(np.zeros(1280)),
    }
    out |= {"heads": heads, "maest": pack(styles) if maest else None, "maest_window": [54.0, 146.0], "tempo": None}
    out |= {"key": "A minor", "key_strength": 0.8, "parts": [[0, 0.3], [2, 0.9]]}
    out["curves"] = {n: curve for n in ("voice", "dance", "aggressive", "happy", "party", "relaxed", "sad", "energy")}
    if bpm:
        counted = np.zeros(256)
        counted[round(bpm) - 30] = 1.0
        out["tempo"] = {"multifeature": bpm, "confidence": 3.6, "degara": bpm, "curve": [round(bpm)] * 12}
        out["tempo"] |= {"deeptemp": pack(counted), "deepsquare": pack(counted)}
    return out


@pytest.fixture(autouse=True)
def container_up_again() -> Iterator[None]:
    job._down["until"] = 0.0
    yield
    job._new["mark"] = None
    job._busy.clear()


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool, bool]]:
    """A container that hears trance at 138 BPM in every file. What it was asked."""
    asked: list[tuple[str, bool, bool]] = []

    def analyse(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
        asked.append((path, maest, tempo))
        if "Trance Tune" in path:
            raise container.Unreadable("no audio in it")
        return answer(maest=maest, bpm=138.0 if tempo else None)

    monkeypatch.setattr(container, "health", lambda url, timeout=8: READY)
    monkeypatch.setattr(container, "labels", lambda url: NAMES)
    monkeypatch.setattr(container, "analyse", analyse)
    return asked


def keep(side: Any, path: str, said: dict[str, Any], tag: tuple = (None, False), length: float | None = None) -> None:
    """Store an answer as the job would: what the answer holds is what was asked."""
    w = sense.Waiting(path, said["maest"] is not None, said["tempo"] is not None, length)
    sense.store(side, w, said, tag)


def switch(settings: Settings, **values: Any) -> options.Genres:
    with closing(db.connect(settings.db_path)) as con, con:
        return options.update(con, options.Genres, **values)


def start(settings: Settings) -> Run:
    return Run(BY_NAME["genres"], settings, Vault.from_env(settings.data_dir, {}), "manual")


def paused(settings: Settings, value: bool) -> None:
    with closing(db.connect(settings.db_path)) as con, con:
        options.update(con, options.Jobs, paused=value)


def refile(settings: Settings, path: str, duration: float | None = None) -> None:
    """File `path` again as filing does: its row written anew (another audio when `duration` is given)."""
    with closing(db.connect(settings.db_path)) as con, con:
        con.execute("INSERT OR REPLACE INTO files SELECT * FROM files WHERE path = ?", (path,))
        if duration is not None:
            con.execute("UPDATE files SET duration = ? WHERE path = ?", (duration, path))


def judged(settings: Settings) -> dict[str, tuple]:
    with closing(db.connect(settings.db_path)) as con:
        rows = con.execute("SELECT key, genre, bpm, bpm_sure, via FROM song_genres").fetchall()
        return {r["key"]: tuple(r)[1:] for r in rows}


# ------------------------------------------------------------ the container's client


@pytest.fixture
def served() -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """A container on loopback: its address, and the questions it got."""
    asked: list[dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def say(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/list":
                return self.say(200, ["not", "an", "object"])  # type: ignore[arg-type]
            self.say(200, READY if self.path == "/healthz" else {"labels": NAMES})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append(body | {"at": self.path})
            if self.path == "/models":
                return self.say(202, {"fetching": True})
            if body["path"].endswith(".txt"):
                return self.say(422, {"error": "no audio in it"})
            if body["path"].endswith(".gone"):
                return self.say(500, {"error": "The models ran out of memory."})
            self.say(200, answer(maest=body["maest"], bpm=128.0 if body["tempo"] else None))

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


def test_the_client_asks_the_container_and_reads_its_numbers(served: tuple[str, list[dict[str, Any]]]) -> None:
    url, asked = served
    assert container.health(url)["ready"] and container.labels(url)[7] == "Electronic---Trance"
    got = container.analyse(url, "tracks/a.flac", True, True)
    assert asked[-1] == {"path": "tracks/a.flac", "maest": True, "tempo": True, "at": "/analyse"}
    styles = container.numbers(container.blob(got["effnet"]))
    assert styles.shape == (400,) and styles.dtype == np.float32 and int(styles.argmax()) == 7
    assert container.numbers(container.blob(got["tempo"]["deeptemp"])).argmax() == 98  # (128 BPM, from 30 on)
    assert container.numbers(None) is None and container.blob(None) is None
    container.accept(url)
    assert asked[-1] == {"accept": True, "at": "/models"}


def test_a_file_the_container_cant_read_is_told_from_a_container_in_trouble(
    served: tuple[str, list[dict[str, Any]]],
) -> None:
    url, _ = served
    with pytest.raises(container.Unreadable, match="no audio in it"):
        container.analyse(url, "tracks/cover.txt", False, False)
    with pytest.raises(container.SenseError, match="out of memory") as trouble:
        container.analyse(url, "tracks/a.gone", False, False)
    assert not isinstance(trouble.value, container.Unreadable)
    with pytest.raises(container.SenseError, match="does not answer"):
        container.health("http://127.0.0.1:1")
    with pytest.raises(container.SenseError, match="does not answer"):
        container._ask(url, "/list")  # (something else lives at this address)


# ------------------------------------------------------------ the store


def test_what_was_heard_is_kept_when_a_later_answer_lacks_it(settings: Settings) -> None:
    with closing(sense.connect(settings.data_dir)) as side:
        keep(side, FIRST, answer(maest=True, bpm=128.0), (126.0, True))
        again = sense.Waiting(FIRST, False, False, fresh=False)  # (asked once more, without MAEST and the tempo)
        sense.store(side, again, answer(top=9), (None, False))
        row = side.execute("SELECT * FROM heard WHERE path = ?", (FIRST,)).fetchone()
        assert (
            int(container.numbers(row["effnet"]).argmax()) == 9 and int(container.numbers(row["maest"]).argmax()) == 7
        )
        tempo = json.loads(row["tempo"])
        assert (tempo["multifeature"], tempo["tag"], tempo["beatport"]) == (128.0, 126.0, True)
        assert row["key"] == "A minor" and json.loads(row["feel"])["parts"] == [[0, 0.3], [2, 0.9]]
        sense.fail(side, SECOND, "no audio in it")
        failed = side.execute("SELECT error, effnet FROM heard WHERE path = ?", (SECOND,)).fetchone()
        assert tuple(failed) == ("no audio in it", None)
        sense.fail(side, FIRST, "The worker stopped on this file.")  # (what was heard before stays)
        assert sense.retry(side) == 2
        left = {r["path"]: r["error"] for r in side.execute("SELECT path, error FROM heard")}
        assert left == {FIRST: None}  # (asked again on the next run)


def test_another_audio_at_a_files_place_keeps_nothing_of_the_old(settings: Settings) -> None:
    with closing(sense.connect(settings.data_dir)) as side:
        keep(side, FIRST, answer(maest=True, bpm=128.0), (126.0, True))
        with side:
            grid = json.dumps({"curves": {}, "parts": [], "grid": {"bpm": 128.0, "beat": 0.2}})
            side.execute("UPDATE heard SET feel = ? WHERE path = ?", (grid, FIRST))
        keep(side, FIRST, answer(top=9, duration=260.0))
        row = side.execute("SELECT * FROM heard WHERE path = ?", (FIRST,)).fetchone()
        assert (row["maest"], row["tempo"], row["deeptemp"]) == (None, None, None) and "grid" not in row["feel"]


def test_what_a_short_song_lacks_is_not_asked_again(settings: Settings) -> None:
    full = options.Genres(mode="full", bpm=True)
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        short = answer(duration=12.0) | {"curves": None, "parts": None}  # (under 30 s: MAEST has no window)
        for path in (FIRST, SECOND, TUNE):
            sense.store(side, sense.Waiting(path, True, True), short, (None, False))
        assert sense.waiting(con, side, full) == []
        row = side.execute("SELECT maest, tempo FROM heard WHERE path = ?", (FIRST,)).fetchone()
        assert tuple(row) == (b"", "{}") and sense._heard(side.execute("SELECT * FROM heard").fetchone()).maest is None


def test_files_wait_until_heard_and_for_what_the_settings_ask(settings: Settings) -> None:
    standard, full = options.Genres(mode="standard"), options.Genres(mode="full", bpm=True)
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        assert {w.path for w in sense.waiting(con, side, standard)} == {FIRST, SECOND, TUNE}
        assert len(sense.waiting(con, side, standard, 1)) == 1
        keep(side, FIRST, answer())
        sense.fail(side, TUNE, "no audio in it")
        assert [w.path for w in sense.waiting(con, side, standard)] == [SECOND]  # (a failed file is not asked again)
        more = {w.path: (w.maest, w.tempo) for w in sense.waiting(con, side, full)}
        assert more == {FIRST: (True, True), SECOND: (True, True)}
        keep(side, FIRST, answer(maest=True))
        still = set(sense.waiting(con, side, full))  # (MAEST is there now, the tempo still waits)
        assert still == {sense.Waiting(FIRST, False, True), sense.Waiting(SECOND, True, True)}
        with con:  # (a file of your music folder is not heard: it does not count as one to come)
            con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES ('../mine/x.mp3', 1, 1, 9, 320)")
        assert sense.counts(con, side) == {"files": 3, "heard": 1, "failed": 1, "judged": 0}
        with con:
            con.execute("UPDATE files SET duration = 260 WHERE path = ?", (FIRST,))  # (another audio at its place)
        again = sense.waiting(con, side, standard)
        assert (
            sense.Waiting(FIRST, False, False) in again
            and again[again.index(sense.Waiting(FIRST, False, False))].length == 260
        )
        keep(side, FIRST, answer(duration=251.0), length=260.0)  # (the container counts it shorter)
        assert sense.Waiting(FIRST, False, False) not in sense.waiting(con, side, standard)  # (heard once all the same)
        sense.fail(side, TUNE, "no audio in it", 180.0)
        with con:
            con.execute("UPDATE files SET duration = 181 WHERE path = ?", (TUNE,))
        assert sense.Waiting(TUNE, False, False) not in sense.waiting(con, side, standard)
        with con:
            con.execute("UPDATE files SET duration = 240 WHERE path = ?", (TUNE,))  # (a new file where it failed)
        assert sense.Waiting(TUNE, False, False) in sense.waiting(con, side, standard)


def test_a_better_file_takes_over_what_was_heard(settings: Settings) -> None:
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        keep(side, FIRST, answer(duration=200.0))
        with side:
            grid = json.dumps({"curves": {}, "parts": [], "grid": {"bpm": 128.0, "beat": 0.2}})
            side.execute("UPDATE heard SET feel = ? WHERE path = ?", (grid, FIRST))
        keep(side, "Gone/Gone - Song.mp3", answer())
        with con:
            flac = FIRST.replace(".mp3", ".flac")
            con.execute("UPDATE files SET path = ?, duration = 200.4 WHERE path = ?", (flac, FIRST))
        assert sense.carry(con, side) == 1
        rows = {r["path"]: json.loads(r["feel"]) for r in side.execute("SELECT path, feel FROM heard")}
        assert list(rows) == [flac] and "grid" not in rows[flac]  # (the beats sit elsewhere in another encoding)
        with side:
            side.execute("DELETE FROM heard")
        keep(side, FIRST, answer(duration=200.0))  # (two old files of one name, one new)
        keep(side, FIRST.replace(".mp3", ".m4a"), answer(duration=200.0))
        assert sense.carry(con, side) == 1 and [r[0] for r in side.execute("SELECT path FROM heard")] == [flac]
        with con:
            con.execute("DELETE FROM files")
        assert sense.carry(con, side) == 0  # (a library not scanned forgets nothing)
        assert side.execute("SELECT count(*) FROM heard").fetchone()[0] == 1


def test_a_files_own_tempo_tag_counts_and_a_stores_more(tmp_path: Path) -> None:
    assert sense.tag_tempo(None) == (None, False) and sense.tag_tempo({"kind": ""}) == (None, False)
    flac = {"kind": "vorbis", "pairs": [["BPM", "128,00"], ["Comment", "Purchased at Beatport.com"]]}
    assert sense.tag_tempo(flac) == (128.0, True)
    assert sense.tag_tempo({"kind": "vorbis", "pairs": [["bpm", "0"], ["ENCODER", "Lavf58"]]}) == (None, False)
    assert sense.tag_tempo({"kind": "mp4", "atoms": {"tmpo": [{"i": 174}]}}) == (174.0, False)
    tags = ID3()
    tags.add(TBPM(encoding=3, text=["126.5"]))
    tags.add(COMM(encoding=3, lang="eng", desc="", text=["Purchased at Beatport.com"]))
    tags.save(tmp_path / "tags.id3")
    mp3 = {"kind": "id3", "id3": base64.b64encode((tmp_path / "tags.id3").read_bytes()).decode()}
    assert sense.tag_tempo(mp3) == (126.5, True)


def test_a_bundle_made_elsewhere_is_taken_over(settings: Settings, tmp_path: Path) -> None:
    folder = tmp_path / "bundle"
    folder.mkdir()
    (folder / "genres.npz").write_bytes(b"a model")
    mine = {"yes": ["Trance"], "ok": [], "no": ["House"], "typical": True, "unsure": False, "source": "verdict"}
    labels = {"songs": {"spotify:s1": mine | {"learned": True}}, "bpm": {"spotify:s2": {"bpm": 174.0}}}
    (folder / "labels.json").write_text(json.dumps(labels))
    shop = {"bpm": 138, "how": "isrc", "name": "First Song"}
    refs = {
        "spotify:s1": {"discogs": {"styles": ["Trance"], "release": "First"}, "spotify": [["trance"]], "beatport": shop}
    }
    refs |= {"spotify:s2": {"discogs": None, "spotify": [], "beatport": None, "year": 2020}}
    (folder / "refs.json").write_text(json.dumps(refs))
    with closing(sense.connect(folder)) as other:
        keep(other, FIRST, answer(top=9))
        keep(other, SECOND, answer())
        sense.set_labels(other, NAMES)
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        keep(side, FIRST, answer(top=7))  # (heard here already: stays)
        assert sense.take(con, settings.data_dir, folder) == {"model": 1, "labels": 2, "refs": 1, "heard": 1}
        assert (settings.data_dir / "genres.npz").read_bytes() == b"a model"
        tops = {r["path"]: int(container.numbers(r["effnet"]).argmax()) for r in side.execute("SELECT * FROM heard")}
        assert tops == {FIRST: 7, SECOND: 7} and sense.labels(side) == NAMES
        said = {r["key"]: (json.loads(r["label"]), r["source"]) for r in con.execute("SELECT * FROM genre_labels")}
        assert said["spotify:s1"] == ({k: v for k, v in mine.items() if k != "source"} | {"learned": True}, "verdict")
        assert said["spotify:s2"] == ({"bpm": 174.0}, "bpm")
        ref = con.execute("SELECT * FROM genre_refs").fetchall()
        assert [(r["key"], json.loads(r["tempo"]), json.loads(r["spotify"])) for r in ref] == [
            ("spotify:s1", {"beatport": [138, "isrc"]}, [["trance"]])
        ]
        assert sense.take(con, settings.data_dir, tmp_path) == {"model": 0, "labels": 0, "refs": 0, "heard": 0}


# ------------------------------------------------------------ the job


def test_the_job_is_off_until_switched_on(settings: Settings, heard: list[tuple[str, bool, bool]]) -> None:
    run = start(settings)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)
    assert job.run(run) == "off (Server settings, Genres and BPM)" and not heard


def test_the_job_hears_the_files_and_judges_their_songs(
    settings: Settings, heard: list[tuple[str, bool, bool]]
) -> None:
    switch(settings, mode="standard", bpm=True)
    run = start(settings)
    with closing(db.connect(settings.db_path)) as con:
        assert job.due(con, run)
    said = job.run(run)
    assert sorted(heard) == [(f"tracks/{p}", False, True) for p in (FIRST, SECOND, TUNE)]
    assert said.startswith("2 heard, 1 can't be read") and "judged" in said
    songs = judged(settings)
    assert songs["spotify:s1"][0] == "Trance" and songs["spotify:s1"][1] == pytest.approx(138.0, abs=0.6)
    assert "soundcloud:1001" not in songs  # (its file can't be read)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)
    heard.clear()
    assert job.run(start(settings)) == "nothing to do" and not heard


def test_another_setting_judges_again_without_listening_again(
    settings: Settings, heard: list[tuple[str, bool, bool]]
) -> None:
    switch(settings, mode="standard", bpm=True)
    job.run(start(settings))
    heard.clear()
    switch(settings, mode="standard", bpm=False)
    with closing(db.connect(settings.db_path)) as con:
        assert job.due(con, start(settings))
    assert "judged" in job.run(start(settings)) and not heard
    assert judged(settings)["spotify:s1"][:2] == ("Trance", None)
    switch(settings, mode="off", bpm=True)
    job.run(start(settings))
    assert judged(settings)["spotify:s1"][0] is None and judged(settings)["spotify:s1"][1] is not None


def test_the_full_mode_judges_a_song_once_all_it_asks_for_is_heard(settings: Settings) -> None:
    class Pipeline:
        version = "test"

        def decide(self, song: Any, others: Any) -> genres.Decision:
            return genres.Decision("Trance" if song.heard.maest is not None else "Guess", "audio")

        def bands(self, genre: str | None) -> list[tuple[float, float]]:
            return []

    full, mdl = options.Genres(mode="full"), Pipeline()
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        sense.set_labels(side, NAMES)
        keep(side, FIRST, answer())  # (heard in the standard mode: no MAEST yet)
        assert sense.judge(con, side, options.Genres(mode="standard"), None) == 1
        assert sense.judge(con, side, full, mdl) == 0  # type: ignore[arg-type]
        assert con.execute("SELECT genre, model FROM song_genres").fetchone()[:] == (
            "Trance",
            f"standard:::{sense.RULES}",
        )
        sense.store(side, sense.Waiting(FIRST, True, False, fresh=False), answer(maest=True), (None, False))
        assert sense.judge(con, side, full, mdl) == 0  # type: ignore[arg-type]
        assert con.execute("SELECT genre, model FROM song_genres").fetchone()[:] == (
            "Trance",
            f"full:test::{sense.RULES}",
        )
        keep(side, SECOND, answer())
        sense.fail(side, SECOND, "The worker stopped on this file.")  # (MAEST will not come: judged as it is)
        sense.judge(con, side, full, mdl)  # type: ignore[arg-type]
        assert con.execute("SELECT genre FROM song_genres WHERE key = 'spotify:s2'").fetchone()[0] == "Guess"


def test_a_labelled_song_is_counted_by_its_first_genre_with_a_band() -> None:
    class Bands:
        def bands(self, genre: str | None) -> list[tuple[float, float]]:
            return {"House": [(118.0, 132.0)], "Trance": [(128.0, 145.0)]}.get(genre or "", [])

    mdl: Any = Bands()
    mine = genres.Label(yes=("EDM", "House"), ok=("Trance",))
    assert sense._bands(mdl, mine, "EDM") == [(118.0, 132.0)]
    assert sense._bands(mdl, genres.Label(yes=("EDM",)), "Trance") == []  # (your genres have none: no band decides)
    assert sense._bands(mdl, genres.Label(no=("House",)), "Trance") == [(128.0, 145.0)]
    assert sense._bands(mdl, None, "Trance") == [(128.0, 145.0)] and sense._bands(None, mine, "House") == []


def test_the_full_mode_waits_for_its_model(settings: Settings, heard: list[tuple[str, bool, bool]]) -> None:
    switch(settings, mode="full")
    run = start(settings)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)  # (upkeep leaves it alone: saving the settings says why once)
    assert job.run(run) == "The full mode needs its model: the file genres.npz in Echolot's data folder."
    assert not heard


def test_a_container_that_does_not_answer_is_left_alone_for_a_while(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(url: str, timeout: float = 8) -> dict[str, Any]:
        raise container.SenseError(f"The analysis container at {url} does not answer.")

    monkeypatch.setattr(container, "health", down)
    switch(settings, mode="standard")
    run = start(settings)
    assert job.run(run) == "The analysis container at http://sense:8492 does not answer."
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)
        job._down["until"] = 0.0
        assert job.due(con, run)
    monkeypatch.setattr(container, "health", lambda url, timeout=8: READY | {"ready": False, "licence": False})
    assert job.run(start(settings)).startswith("The analysis container has no models yet.")


def test_a_file_the_container_gives_up_on_does_not_stop_the_run(
    settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    listen = container.analyse

    def analyse(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
        if "Second Song" in path:
            raise container.SenseError("The worker stopped on this file.")
        return listen(url, path, maest, tempo)

    monkeypatch.setattr(container, "analyse", analyse)
    switch(settings, mode="standard", parallel=1)
    assert job.run(start(settings)).startswith("1 heard, 2 can't be read")  # (the container is well: it is the file)
    assert "spotify:s1" in judged(settings) and "spotify:s2" not in judged(settings)
    with closing(sense.connect(settings.data_dir)) as side:
        failed = dict(side.execute("SELECT path, error FROM heard WHERE error IS NOT NULL"))
    assert failed == {SECOND: "The worker stopped on this file.", TUNE: "no audio in it"}


def test_a_container_that_goes_away_stops_the_run_and_keeps_what_was_heard(
    settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    listen, state = container.analyse, {"up": True}

    def analyse(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
        if len(heard) >= 1:
            state["up"] = False
            raise container.SenseError(f"The analysis container at {url} does not answer.")
        return listen(url, path, maest, tempo)

    def health(url: str, timeout: float = 8) -> dict[str, Any]:
        if not state["up"]:
            raise container.SenseError(f"The analysis container at {url} does not answer.")
        return READY

    monkeypatch.setattr(container, "analyse", analyse)
    monkeypatch.setattr(container, "health", health)
    switch(settings, mode="standard", parallel=1)
    said = job.run(start(settings))
    assert said.startswith("The analysis container at http://sense:8492 does not answer. 1 heard")
    assert len(judged(settings)) >= 1 and job._down["until"] > 0  # (what was heard is judged all the same)
    with closing(sense.connect(settings.data_dir)) as side:
        assert side.execute("SELECT count(*) FROM heard WHERE error IS NOT NULL").fetchone()[0] == 0


def test_when_nothing_works_from_the_start_the_run_ends_and_says_so(
    settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def analyse(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
        heard.append((path, maest, tempo))
        raise container.Unreadable("There is no such file.")  # (its music folder is another one)

    monkeypatch.setattr(container, "analyse", analyse)
    monkeypatch.setattr(job, "ALL_FAIL", 2)
    switch(settings, mode="standard", parallel=1)
    said = job.run(start(settings))
    assert said == "The first 2 files all failed. The last: There is no such file. 2 can't be read"
    assert len(heard) == 2 and job._down["until"] > 0  # (the third file was left alone)


def test_a_broken_store_or_model_stops_neither_upkeep_nor_the_pages(
    settings: Settings, heard: list[tuple[str, bool, bool]], login: Callable[..., TestClient]
) -> None:
    switch(settings, mode="full", bpm=True)
    (settings.data_dir / sense.MODEL).write_bytes(b"not a model")
    run = start(settings)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)
    assert job.run(run).startswith("The model file genres.npz can't be read")
    switch(settings, mode="standard")
    (settings.data_dir / sense.FILE).write_bytes(b"not a database, " * 300)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)
    page = login(create_app(settings)).get("/settings")
    assert page.status_code == 200 and 'id="genres"' in page.text and "files heard" not in page.text


def test_songs_wait_for_the_styles_names_and_lose_a_verdict_nothing_backs(settings: Settings) -> None:
    standard = options.Genres(mode="standard")
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        keep(side, FIRST, answer())
        assert sense.judge(con, side, standard, None) == 0  # (no names yet: nothing is stamped)
        assert con.execute("SELECT count(*) FROM song_genres").fetchone()[0] == 0
        sense.set_labels(side, NAMES)
        assert sense.judge(con, side, standard, None) == 1
        assert con.execute("SELECT genre FROM song_genres").fetchone()[0] == "Trance"
        with side:
            side.execute("DELETE FROM heard")  # (its file was replaced by one that can't be read)
        sense.judge(con, side, options.Genres(mode="standard", bpm=True), None)
        assert con.execute("SELECT count(*) FROM song_genres").fetchone()[0] == 0


def test_a_new_file_is_heard_as_it_arrives_and_its_song_judged(
    settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    switch(settings, mode="standard", bpm=True)
    paused(settings, False)
    ears = job.NewFiles(settings, Vault.from_env(settings.data_dir, {}))
    assert ears.tick() == 0 and heard == []  # (what was there at the first look is the job's)
    refile(settings, FIRST)
    assert ears.tick() == 1 and heard == [(f"tracks/{FIRST}", False, True)]
    assert judged(settings)["spotify:s1"][:3] == ("Trance", 138.0, 1)
    assert ears.tick() == 0 and len(heard) == 1  # (nothing new since)
    monkeypatch.setattr(job, "AT_ONCE", 1)
    refile(settings, SECOND)
    refile(settings, FIRST, duration=230.0)
    assert ears.tick() == 1 and len(heard) == 2  # (many at once: one heard, the rest...)
    left = {FIRST, SECOND} - {heard[-1][0].removeprefix("tracks/")}
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        assert left <= {w.path for w in sense.waiting(con, side, options.Genres(mode="standard", bpm=True))}
        assert len(left) == 1 and job.due(con, start(settings))  # (...is the job's)
    with closing(db.connect(settings.db_path)) as con:
        assert job.due(con, start(settings))  # (the files from before still wait for the job)


def test_upkeep_leaves_new_files_to_the_thread_and_the_job_skips_a_file_in_hand(
    settings: Settings, heard: list[tuple[str, bool, bool]]
) -> None:
    switch(settings, mode="standard", bpm=True)
    paused(settings, False)
    job.run(start(settings))
    ears, run = job.NewFiles(settings, Vault.from_env(settings.data_dir, {})), start(settings)
    ears.tick()
    refile(settings, FIRST, duration=230.0)  # (an upgrade: another audio at its place)
    with closing(db.connect(settings.db_path)) as con:
        assert not job.due(con, run)  # (the thread's: no job for it)
        job._busy.add(FIRST)
        job._new["mark"] = None  # (as if the thread had looked: only the claim keeps the job off it)
        assert job.due(con, run) is False
        job._busy.clear()
        assert job.due(con, run)
    heard.clear()
    job._busy.add(FIRST)
    assert job.run(start(settings)) == "nothing to do" and heard == []  # (in the thread's hands)
    job._busy.clear()
    ears.mark = job._new["mark"] = ears.mark - 1  # (the thread looks again)
    assert ears.tick() == 1 and heard == [(f"tracks/{FIRST}", False, True)]
    assert job.run(start(settings)) == "nothing to do" and len(heard) == 1  # (heard since: not again)


def test_new_files_wait_while_paused_and_go_to_the_job_when_the_container_is_down(
    settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    switch(settings, mode="standard")
    with closing(sense.connect(settings.data_dir)) as side:
        sense.set_labels(side, NAMES)  # (asked of the container before: it goes down while it hears the file)
    ears = job.NewFiles(settings, Vault.from_env(settings.data_dir, {}))
    ears.tick()
    refile(settings, FIRST)
    assert ears.tick() == 0 and heard == []  # (the jobs are paused: so is this)
    paused(settings, False)

    def down(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
        heard.append((path, maest, tempo))
        raise container.SenseError("The analysis container at http://sense:8492 does not answer.")

    monkeypatch.setattr(container, "analyse", down)
    monkeypatch.setattr(container, "health", lambda url, timeout=8: {"ready": False})
    assert ears.tick() == 0 and heard == [(f"tracks/{FIRST}", False, False)]
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        assert FIRST in [w.path for w in sense.waiting(con, side, options.Genres(mode="standard"))]
        assert job.due(con, start(settings)) and not job._busy  # (the job's now)
    switch(settings, mode="off")
    refile(settings, SECOND)
    assert ears.tick() == 0 and len(heard) == 1  # (off: looked at, left alone)


def test_the_worker_runs_the_thread(settings: Settings) -> None:
    from echolot.jobs.worker import Worker

    worker = Worker(settings, Vault.from_env(settings.data_dir, {}))
    worker.start()
    try:
        for _ in range(50):
            if job._new["mark"] is not None:
                break
            threading.Event().wait(0.05)
        assert job._new["mark"] is not None and worker.new_files._thread.is_alive()
    finally:
        worker.stop()
    assert job._new["mark"] is None and not worker.new_files._thread.is_alive()


def test_a_run_that_gives_way_leaves_the_rest(settings: Settings, heard: list[tuple[str, bool, bool]]) -> None:
    switch(settings, mode="standard", parallel=1)
    run = start(settings)
    monkeypatch_say = run.say

    def say(progress: str, done: int | None = None, total: int | None = None) -> None:
        monkeypatch_say(progress, done, total)
        if done:
            run.give_way.set()  # (after the first file)

    run.say = say  # type: ignore[method-assign]
    said = job.run(run)
    assert len(heard) == 1 and run.left == 2 and said.endswith("2 left")
    assert "2 left" not in job.run(start(settings)) and len(heard) == 3


def test_spotify_songs_get_their_artists_genres_once(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    class Catalogue:
        def __init__(self, con: Any, vault: Any) -> None:
            pass

        def get(self, url: str) -> dict[str, Any]:
            asked.append(url)
            if url.startswith("/tracks"):
                both = [{"id": "s1", "artists": [{"id": "a1"}, {"id": "a2"}]}, {"id": "s2", "artists": [{"id": "a2"}]}]
                return {"tracks": [*both, None]}
            return {"artists": [{"id": "a1", "genres": ["trance", "uplifting trance"]}, {"id": "a2", "genres": []}]}

    monkeypatch.setattr(spotify, "Spotify", Catalogue)
    run = start(settings)
    with closing(db.connect(settings.db_path)) as con:
        with_file = "SELECT key FROM songs WHERE key LIKE 'spotify:%' AND file IN (SELECT path FROM files) ORDER BY key"
        keys = [r[0] for r in con.execute(with_file)]
        assert job._spotify_genres(run, con) == keys and {"spotify:s1", "spotify:s2"} <= set(keys)
        assert asked[0] == "/tracks?ids=" + ",".join(k.partition(":")[2] for k in keys)
        assert asked[1] == "/artists?ids=a1,a2" and len(asked) == 2
        said = {r["key"]: json.loads(r["spotify"]) for r in con.execute("SELECT key, spotify FROM genre_refs")}
        assert said["spotify:s1"] == [["trance", "uplifting trance"], []] and said["spotify:s2"] == [[]]
        assert job._spotify_genres(run, con) == [] and len(asked) == 2  # (asked once)

        def resting(self: Any, url: str) -> dict[str, Any]:
            raise spotify.SpotifyError("Spotify asked to wait.")

        con.execute("DELETE FROM genre_refs")
        monkeypatch.setattr(Catalogue, "get", resting)
        assert (
            job._spotify_genres(run, con) == [] and run.log[-1][1] == "Spotify's artist genres: Spotify asked to wait."
        )


# ------------------------------------------------------------ the pages


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


def test_the_player_draws_from_what_was_heard(
    client: TestClient, settings: Settings, heard: list[tuple[str, bool, bool]]
) -> None:
    assert client.get("/player/feel", params={"song": "spotify:s1"}).json() == {}  # (no store yet)
    switch(settings, mode="standard", bpm=True)
    job.run(start(settings))
    feel = client.get("/player/feel", params={"song": "spotify:s1"})
    assert feel.headers["cache-control"] == "private, max-age=600"
    got = feel.json()
    assert (got["v"], got["genre"], got["key"], got["length"]) == (1, "Trance", "A minor", 200.0)
    assert got["styles"][0] == ["Trance", 0.9] and got["bpm"] == pytest.approx(138.0, abs=0.6)
    assert got["moods"] == {"voice": 0.2, "dance": 0.9, "aggressive": 0.1, "happy": 0.4, "party": 0.6} | {
        "relaxed": 0.2,
        "sad": 0.1,
    }
    assert set(got["curves"]) >= {"energy", "dance"} and got["parts"] == [[0, 0.3], [2, 0.9]]
    assert client.get("/player/feel", params={"song": "soundcloud:1001"}).json() == {}  # (its file was not heard)
    assert client.get("/player/feel", params={"song": "spotify:s3"}).status_code == 404  # (no file to play)
    (settings.data_dir / sense.FILE).write_bytes(b"not a database")
    assert client.get("/player/feel", params={"song": "spotify:s1"}).json() == {}


def test_the_settings_switch_it_on_and_start_the_job(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    monkeypatch.setattr(client.app.state.worker, "trigger", lambda name, *a, **k: started.append(name))
    monkeypatch.setattr(container, "health", lambda url, timeout=8: READY | {"ready": False, "licence": False})
    page = client.get("/settings").text
    assert 'id="genres"' in page and 'value="off" checked' in page and "Accept and download" not in page
    form = {"mode": "standard", "bpm": "1", "url": "http://sense:8492/", "parallel": "3"}
    saved = client.post("/settings/genres", data=form, follow_redirects=False)
    assert saved.status_code == 303 and "The+files+are+heard+next" in saved.headers["location"]
    with closing(db.connect(settings.db_path)) as con:
        opts = options.get(con, options.Genres)
    assert (opts.mode, opts.bpm, opts.url, opts.parallel) == ("standard", True, "http://sense:8492", 3)
    assert started == ["genres"]
    page = client.get("/settings").text
    assert "Needs its models" in page and "Accept and download" in page and "0 of 3 files heard" in page
    bad = client.post("/settings/genres", data=form | {"url": "sense:8492"}, follow_redirects=False)
    assert "Not+saved" in bad.headers["location"]
    off = client.post("/settings/genres", data={"mode": "off", "url": opts.url}, follow_redirects=False)
    assert "are+off" in off.headers["location"] and started == ["genres"]


def test_failed_files_are_tried_again_on_request(
    client: TestClient, settings: Settings, heard: list[tuple[str, bool, bool]], monkeypatch: pytest.MonkeyPatch
) -> None:
    switch(settings, mode="standard")
    job.run(start(settings))
    started: list[str] = []
    monkeypatch.setattr(client.app.state.worker, "trigger", lambda name, *a, **k: started.append(name))
    page = client.get("/settings").text
    assert "1 can&#39;t be read" in page and 'formaction="/settings/genres/retry"' in page
    again = client.post("/settings/genres/retry", follow_redirects=False)
    assert "1+files+are+tried+again" in again.headers["location"] and started == ["genres"]
    assert 'formaction="/settings/genres/retry"' not in client.get("/settings").text
    with closing(db.connect(settings.db_path)) as con, closing(sense.connect(settings.data_dir)) as side:
        assert [w.path for w in sense.waiting(con, side, options.Genres(mode="standard"))] == [TUNE]


def test_accepting_the_licence_tells_the_container(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    accepted: list[str] = []
    monkeypatch.setattr(container, "accept", accepted.append)
    done = client.post("/settings/genres/models", follow_redirects=False)
    assert accepted == ["http://sense:8492"] and "Accepted" in done.headers["location"]

    def down(url: str) -> None:
        raise container.SenseError(f"The analysis container at {url} does not answer.")

    monkeypatch.setattr(container, "accept", down)
    failed = client.post("/settings/genres/models", follow_redirects=False)
    assert "does+not+answer" in failed.headers["location"]


def test_a_songs_panel_shows_its_genre_and_tempo(
    client: TestClient, settings: Settings, heard: list[tuple[str, bool, bool]]
) -> None:
    assert "<dt>Genre</dt>" not in client.get("/song", params={"key": "spotify:s1"}).text
    switch(settings, mode="standard", bpm=True)
    job.run(start(settings))
    panel = client.get("/song", params={"key": "spotify:s1"}).text
    assert "<dt>Genre</dt><dd>Trance</dd>" in panel and '<dt>Tempo</dt><dd class="num">138 BPM' in panel


def test_container_workers_end_without_work(monkeypatch):
    """deploy/sense/sense.py: a worker that died is replaced, one without work ends, and the next file gets a new one."""
    spec = importlib.util.spec_from_file_location("sense_server", ROOT / "deploy/sense/sense.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    made = []

    class Worker:
        def __init__(self):
            self.up, self.since = True, time.monotonic()
            made.append(self)

        def alive(self):
            return self.up

        def ask(self, job):
            return None if job == "deadly" else {"status": 200, "body": job}

        def stop(self):
            self.up = False

    monkeypatch.setattr(server, "Worker", Worker)
    monkeypatch.setattr(server, "IDLE", 0.05)
    pool = server.Pool(1)
    assert pool.ask("a")["body"] == "a" and pool.ask("b")["body"] == "b" and len(made) == 1
    assert pool.ask("deadly") is None and pool.made == 0 and not made[0].up
    assert pool.ask("c")["body"] == "c" and len(made) == 2
    threading.Thread(target=pool.rest, daemon=True).start()
    until = time.monotonic() + 5
    while made[1].up and time.monotonic() < until:
        time.sleep(0.01)
    assert not made[1].up and pool.made == 0 and pool.idle == []
    assert pool.ask("d")["body"] == "d" and len(made) == 3
