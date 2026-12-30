import sqlite3
import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.web import cache, common, create_app


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The cache's clock, set by the test; FRESH 30 s, STALE 120 s, no warming after a change."""
    now = [1000.0]
    monkeypatch.setattr(cache, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(cache, "FRESH", 30)
    monkeypatch.setattr(cache, "STALE", 120)
    return now


def counting() -> tuple[list[int], Callable[[sqlite3.Connection, int], tuple[int, int]]]:
    calls = []

    def figures(con: sqlite3.Connection, uid: int) -> tuple[int, int]:
        calls.append(uid)
        return uid, len(calls)

    return calls, figures


def eventually(test: Callable[[], bool]) -> bool:
    for _ in range(200):
        if test():
            return True
        time.sleep(0.01)
    return False


def test_figures_are_shared_while_fresh_then_renewed(settings: Settings, clock: list[float]) -> None:
    calls, figures = counting()
    con = db.connect(settings.db_path)
    try:
        assert cache.get(con, figures, 1) == (1, 1) and cache.get(con, figures, 1) == (1, 1)
        assert cache.get(con, figures, 2) == (2, 2)  # other arguments: their own value
        clock[0] += 60  # stale: the old value answers, a thread computes the new one
        assert cache.get(con, figures, 1) == (1, 1)
        assert eventually(lambda: cache.get(con, figures, 1) == (1, 3))
        clock[0] += 500  # too old: computed before the answer
        assert cache.get(con, figures, 1) == (1, 4) and calls == [1, 2, 1, 1]
    finally:
        con.close()


def test_a_change_drops_the_figures_and_they_are_computed_again(
    settings: Settings, clock: list[float], login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, figures = counting()
    client = login(create_app(settings))
    con = db.connect(settings.db_path)
    try:
        cache.get(con, figures, 1)
        client.get("/library")  # reading changes nothing
        assert cache.get(con, figures, 1) == (1, 1)
        monkeypatch.setattr(cache, "WARM", 0.01)
        assert client.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
        assert eventually(lambda: len(calls) == 2)  # computed again after the change, without a page asking
        assert cache.get(con, figures, 1) == (1, 2) and len(calls) == 2
    finally:
        con.close()


def test_only_what_pages_ask_for_is_computed_again(
    settings: Settings, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A playlist opened once is not read again after every change for as long as Echolot runs."""
    (calls, figures), con = counting(), db.connect(settings.db_path)
    try:
        cache.clear()
        cache.get(con, figures, 1)
        clock[0] += cache.RECENT + 1
        cache.get(con, figures, 2)
        monkeypatch.setattr(cache, "WARM", 0.01)
        cache.clear()
        assert eventually(lambda: calls == [1, 2, 2])
        time.sleep(0.05)
        assert calls == [1, 2, 2]
    finally:
        con.close()


def test_a_search_that_notes_its_songs_keeps_the_figures(
    settings: Settings, clock: list[float], login: Callable[..., TestClient]
) -> None:
    app = create_app(settings)

    @app.get("/noted")
    def noted(con: common.DB) -> None:
        with con:
            db.set_meta(con, "noted", "x")

    client, con = login(app), db.connect(settings.db_path)
    try:
        cache.get(con, counting()[1], 1)
        before = dict(cache._values)
        assert client.get("/noted").json() is None and before and cache._values == before
    finally:
        con.close()


def test_a_jobs_change_shows_at_once(settings: Settings, clock: list[float]) -> None:
    """The jobs write from another process: a quick figure is computed anew, a slow one by a thread."""
    _, figures = counting()

    def slow(con: sqlite3.Connection) -> int:
        clock[0] += 0.5
        return con.execute("SELECT count(*) FROM meta WHERE key LIKE 'job%'").fetchone()[0]

    con, job = db.connect(settings.db_path), db.connect(settings.db_path)
    try:
        assert cache.get(con, figures, 1) == (1, 1) and cache.get(con, slow) == 0
        with job:
            job.execute("INSERT INTO meta (key, value) VALUES ('job', '1')")
        assert cache.get(con, figures, 1) == (1, 2) == cache.get(con, figures, 1)
        assert cache.get(con, slow) == 0  # just computed: not again yet
        clock[0] += 11
        assert cache.get(con, slow) == 0 and eventually(lambda: cache.get(con, slow) == 1)
    finally:
        con.close()
        job.close()


def test_a_slow_figure_answers_after_a_pause_and_stays_young(settings: Settings, clock: list[float]) -> None:
    """The first page after a while does not wait. Its parts are never computed from old ones."""
    calls = []

    def part(con: sqlite3.Connection) -> int:
        calls.append("part")
        clock[0] += 0.5
        return calls.count("part")

    def whole(con: sqlite3.Connection) -> int:
        calls.append("whole")
        return cache.get(con, part) * 10

    con = db.connect(settings.db_path)
    try:
        assert cache.get(con, whole) == 10
        clock[0] += 1000
        assert cache.get(con, whole) == 10  # at once
        assert eventually(lambda: cache.get(con, whole) == 20)
        clock[0] += 600
        cache.renew_slow()  # no page asks
        assert calls == ["whole", "part"] * 3 and cache.get(con, whole) == 30
        clock[0] += cache.OLD + 1
        assert cache.get(con, whole) == 40
        clock[0] += cache.KEEP + 1
        cache.renew_slow()
        assert not cache._values
    finally:
        con.close()
