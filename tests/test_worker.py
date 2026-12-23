"""The worker (worker.py): jobs start when due, one per resource, paused jobs wait, Run now works."""

import threading
import time
from datetime import datetime, timedelta

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import schedule, worker
from echolot.settings import options
from echolot.settings.vault import Vault


@pytest.fixture
def w(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    started: list[str] = []
    release = threading.Event()

    def job(name: str):
        def run(r: worker.Run) -> str:
            started.append(name)
            release.wait(5)
            if name == "artists":
                raise RuntimeError("no network")
            return f"{name} done"

        return run

    monkeypatch.setattr(worker, "FUNCTIONS", {n: job(n) for n in worker.FUNCTIONS})
    wk = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
    yield wk, started, release, settings
    release.set()
    wk.stop()


def last(settings: Settings, name: str):
    con = db.connect(settings.db_path)
    try:
        return con.execute("SELECT * FROM jobs WHERE name = ?", (name,)).fetchone()
    finally:
        con.close()


def wait_for(cond, seconds: float = 5) -> None:
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_paused_jobs_wait_but_run_now_works(w) -> None:
    wk, started, release, settings = w  # the takeover left the jobs paused
    wk._start_due()
    assert started == []
    wk.trigger("library")
    wk._start_due()
    wait_for(lambda: started == ["library"])
    release.set()
    wait_for(lambda: last(settings, "library")["finished"] is not None)
    assert last(settings, "library")["message"] == "library done"


def test_one_job_per_resource_and_failures_recorded(w) -> None:
    wk, started, release, settings = w
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=False)
        con.execute("DELETE FROM jobs")  # never run: everything is due
        con.execute(
            "INSERT INTO sources (user_id, key, service, url, position, added) VALUES (1, 'soundcloud:x', 'soundcloud', 'u', 9, '')"
        )
    con.close()
    wk._start_due()
    wait_for(lambda: {"sync", "soundcloud", "library"} <= set(started))
    assert {"spotify", "web", "local"} <= {r.job.resource for r in wk.runs.values()}
    assert sum(r.job.resource == "soulseek" for r in wk.runs.values()) <= 1  # one at a time
    release.set()
    wait_for(lambda: not wk.runs)
    started.clear()
    release.clear()
    con = db.connect(settings.db_path)
    with con:  # sweep and upgrade run at fixed times: one may be due at this hour, so they just ran
        now = datetime.now().isoformat(timespec="seconds")
        ran = [(n, now, now) for n in ("sweep", "upgrade", "availability")]
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')", ran
        )
    con.close()
    wk._start_due()
    wait_for(lambda: len(started) == 1)
    assert started == ["artists"]  # (it waited behind SoundCloud)
    release.set()
    wait_for(lambda: not wk.runs)
    artists = last(settings, "artists")
    assert artists["ok"] == 0 and artists["message"] == "RuntimeError: no network"


def none_due(settings: Settings) -> None:
    """Unpaused, with nothing due by the schedule."""
    con = db.connect(settings.db_path)
    now = datetime.now().isoformat(timespec="seconds")
    sql = "INSERT OR IGNORE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')"
    with con:
        options.update(con, options.Jobs, paused=False)
        con.executemany(sql, [(n, now, now) for n in worker.FUNCTIONS])
    con.close()


def test_a_run_cut_off_by_a_stop_goes_on_after_the_restart(w) -> None:
    """A restart without a pause: the run goes on as it was started, without the songs it did, whether it ended in
    time or was killed. One somebody cancelled does not. None of it is a failure of the job."""
    wk, _, _, settings = w
    none_due(settings)
    killed = threading.Event()

    def upgrade(r: worker.Run) -> str:
        r.handled.add("spotify:a")
        r.say("1 of 5 songs", 1, 5)
        r.stop.wait(5)
        r.handled.add("spotify:b")
        return "2 of 5 songs"

    def slow(r: worker.Run) -> str:
        r.stop.wait(5)
        killed.wait(5)
        return ""

    worker.FUNCTIONS.update(upgrade=upgrade, covers=slow, library=slow)
    for name in ("upgrade", "covers", "library"):
        wk.trigger(name, only=2 if name == "upgrade" else None)
    wk._start_due()
    rows = "SELECT count(*) FROM jobs WHERE name IN ('upgrade', 'covers', 'library') AND finished IS NULL"
    con = db.connect(settings.db_path)
    wait_for(lambda: con.execute(rows).fetchone()[0] == 3 and wk.runs["upgrade"].total == 5)
    con.close()
    wk.cancel("library")
    wk.stop()
    wait_for(lambda: "upgrade" not in wk.runs)
    row = last(settings, "upgrade")
    assert row["ok"] is None and row["fails"] == 0 and row["message"] == "interrupted (Echolot stopped): 2 of 5 songs"

    again = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
    con = db.connect(settings.db_path)
    again._load_resume(con)
    again._interrupted(con)
    con.close()
    assert again.resume == {
        "upgrade": (4, "manual", frozenset({"spotify:a", "spotify:b"})),
        "covers": (0, "manual", frozenset()),
    }
    assert again.resume_for == {"upgrade": {2}}
    assert last(settings, "covers")["ok"] is None and last(settings, "library")["ok"] == 0
    killed.set()


def test_a_run_cut_off_by_a_crash_goes_on_once(w) -> None:
    """No stop came first (out of memory, a power cut): it goes on once, as the job itself may be what kills the
    worker. After a run that ended it may again."""
    _, started, release, settings = w
    none_due(settings)
    release.set()
    con = db.connect(settings.db_path)

    def crash() -> worker.Worker:
        with con:
            con.execute(
                "UPDATE jobs SET started = ?, finished = NULL WHERE name = 'sweep'", (datetime.now().isoformat(),)
            )
        after = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
        after._load_resume(con)
        after._interrupted(con)
        return after

    with con:
        state = '{"trigger": "manual", "only": [2]}'
        con.execute("INSERT INTO worker_runs (job, running, state) VALUES ('sweep', 1, ?)", (state,))
    assert crash().resume == {"sweep": (0, "manual", frozenset())} and last(settings, "sweep")["ok"] is None
    with con:  # (taken up)
        db.set_meta(con, worker.RESUME, "{}")
    again = crash()
    row = last(settings, "sweep")
    assert again.resume == {} and (row["ok"], row["fails"]) == (0, 1) and "twice" in row["message"]
    again.trigger("sweep")
    again._start_due()
    wait_for(lambda: not again.runs)
    assert started == ["sweep"] and "sweep" in crash().resume
    con.close()


def test_cancel(w) -> None:
    wk, started, _, settings = w

    def slow(r: worker.Run) -> str:
        started.append("sync")
        r.stop.wait(5)
        return "stopped early"

    worker.FUNCTIONS["sync"] = slow
    wk.trigger("sync")
    wk._start_due()
    wait_for(lambda: "sync" in wk.runs)
    assert wk.cancel("sync") and not wk.cancel("sweep")
    wait_for(lambda: (row := last(settings, "sync")) is not None and row["finished"] is not None)
    assert last(settings, "sync")["message"] == "cancelled: stopped early"


def test_the_upgrade_gives_way_and_goes_on_after(w) -> None:
    """New songs make a running upgrade give way after its songs in progress; it then resumes with the
    songs left, as started. Spotify lists (no Soulseek) does not stop it."""
    wk, _, _, settings = w
    con = db.connect(settings.db_path)
    with con:  # nothing due by the schedule
        options.update(con, options.Jobs, paused=False)
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')",
            [(n, now, now) for n in worker.FUNCTIONS],
        )
    con.close()
    ran: list[tuple[str, int | None, str, frozenset[str]]] = []
    in_progress = threading.Event()

    def upgrade(r: worker.Run) -> str:
        ran.append(("upgrade", r.budget, r.trigger, r.skip))
        if r.budget is None and r.give_way.wait(5):
            in_progress.wait(5)
            r.handled, r.left = {"spotify:a", "spotify:b"}, 7
        return "upgrade done"

    def search_new(r: worker.Run) -> str:
        ran.append(("search_new", r.budget, r.trigger, r.skip))
        return "searched"

    worker.FUNCTIONS["upgrade"] = upgrade
    worker.FUNCTIONS["search_new"] = search_new
    worker.FUNCTIONS["sync"] = lambda r: "lists checked"  # at once (the fixture's waits up to 5 s: a race in CI)
    wk.trigger("upgrade")
    wk._start_due()
    wait_for(lambda: ran == [("upgrade", None, "manual", frozenset())])
    wk.trigger("sync")
    wk._start_due()  # Spotify lists has its own queue: the upgrade goes on
    assert not wk.runs["upgrade"].give_way.is_set()
    wk.trigger("search_new")
    wk._start_due()  # new songs, Soulseek busy: the upgrade gives way, the new songs start beside its last ones
    wait_for(lambda: ("search_new", None, "manual", frozenset()) in ran)
    assert wk.runs["upgrade"].give_way.is_set()
    wk._start_due()  # the upgrade does not start again while it ends
    in_progress.set()
    wait_for(lambda: not wk.runs)
    done = frozenset({"spotify:a", "spotify:b"})
    assert wk.resume == {"upgrade": (7, "manual", done)}
    wk._start_due()
    wait_for(lambda: len(ran) == 3)
    assert ran[2] == ("upgrade", 7, "manual", done)  # without the songs it did
    wait_for(lambda: not wk.runs)
    assert wk.resume == {}


def test_pausing_ends_scheduled_runs_after_their_songs(w) -> None:
    """A pause makes running jobs give way, also ones started by hand before it; one started by hand while
    paused goes on."""
    wk, _, release, settings = w  # paused
    wk.trigger("sync")
    wk._start_due()
    wait_for(lambda: "sync" in wk.runs)
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=False)
        con.execute("DELETE FROM jobs WHERE name != 'sync'")  # never run: due
    con.close()
    wk.trigger("covers")
    wk._start_due()
    wait_for(lambda: {"soundcloud", "library", "covers"} <= set(wk.runs))
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=True)
    con.close()
    wk._start_due()
    assert all(wk.runs[n].give_way.is_set() for n in ("soundcloud", "library", "covers"))
    assert wk.runs["sync"].trigger == "manual" and not wk.runs["sync"].give_way.is_set()
    release.set()


def test_only_a_more_urgent_job_makes_one_give_way(w) -> None:
    """The evening search is not stopped by a due FLAC upgrade (less urgent), the full upgrade is."""
    wk, _, release, settings = w
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=False)
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')",
            [(n, now, now) for n in worker.FUNCTIONS],
        )
    con.close()
    wk.trigger("sweep")
    wk._start_due()
    wait_for(lambda: "sweep" in wk.runs)
    wk.trigger("upgrade")
    wk._start_due()
    assert not wk.runs["sweep"].give_way.is_set()
    release.set()
    wait_for(lambda: not wk.runs)
    release.clear()
    wk.requested.clear()
    wk.trigger("upgrade_all")
    wk._start_due()
    wait_for(lambda: "upgrade_all" in wk.runs)
    wk.trigger("upgrade")
    wk._start_due()
    assert wk.runs["upgrade_all"].give_way.is_set()
    release.set()


def test_a_run_that_gave_way_goes_on_after_a_restart(w) -> None:
    """A run that gave way is resumed by the next worker (after a restart) once unpaused, minus the songs
    it did."""
    wk, started, release, settings = w  # paused
    wk.resume = {"fallback": (50, "manual", frozenset({"spotify:a", "spotify:b"}))}
    wk._save_resume()
    again = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
    again.start()
    try:
        assert again.resume == wk.resume
        again._start_due()
        assert "fallback" not in again.runs  # paused: it waits
        con = db.connect(settings.db_path)
        with con:  # resumed, nothing else due
            options.update(con, options.Jobs, paused=False)
            now = datetime.now().isoformat(timespec="seconds")
            ran = [(n, now, now) for n in worker.FUNCTIONS]
            con.executemany(
                "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')", ran
            )
        con.close()
        again._start_due()
        wait_for(lambda: "fallback" in started)
        run = again.runs["fallback"]
        assert (run.trigger, run.budget, run.skip) == ("manual", 50, frozenset({"spotify:a", "spotify:b"}))
        con = db.connect(settings.db_path)
        assert db.get_meta(con, worker.RESUME) == "{}"  # taken up: a later restart does not run it again
        con.close()
    finally:
        release.set()
        again.stop()


def test_a_list_check_runs_beside_the_search_and_claims_only_to_download(w) -> None:
    """A SoundCloud list check runs beside the search; only Run.claim (to download) makes the search give
    way. A second list check waits (one beside is enough)."""
    wk, started, release, settings = w
    con = db.connect(settings.db_path)
    with con:  # nothing due by the schedule
        options.update(con, options.Jobs, paused=False)
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')",
            [(n, now, now) for n in worker.FUNCTIONS],
        )
    con.close()
    checking, claim = threading.Event(), threading.Event()

    def soundcloud(r: worker.Run) -> str:
        checking.set()
        if claim.wait(5):
            r.claim()
        return "1 new song"

    worker.FUNCTIONS["soundcloud"] = soundcloud
    wk.trigger("fallback")
    wk._start_due()
    wait_for(lambda: "fallback" in started)
    search = wk.runs["fallback"]
    wk.trigger("soundcloud")
    wk._start_due()
    wait_for(checking.is_set)
    assert "soundcloud" in wk.runs and not search.give_way.is_set()  # beside, the search goes on
    wk.trigger("youtube")
    wk._start_due()
    assert "youtube" not in wk.runs  # waits for the check
    claim.set()
    assert search.give_way.wait(5)  # downloads: the search gives way after its songs in progress
    release.set()


def test_a_follow_up_waits_while_paused_and_keeps_the_songs_waits(w) -> None:
    """A follow-up (Run.after) is not a manual run: it waits while paused and runs with trigger "after",
    so each song's wait counts."""
    wk, _, release, settings = w  # paused
    con = db.connect(settings.db_path)
    with con:  # nothing due by the schedule
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')",
            [(n, now, now) for n in worker.FUNCTIONS],
        )
    con.close()
    triggers: dict[str, str] = {}

    def search_new(r: worker.Run) -> str:
        r.after.add("fallback")
        return "searched"

    def fallback(r: worker.Run) -> str:
        triggers["fallback"] = r.trigger
        return "searched"

    worker.FUNCTIONS["search_new"], worker.FUNCTIONS["fallback"] = search_new, fallback
    wk.trigger("search_new")  # by hand: runs while paused
    wk._start_due()
    wait_for(lambda: "search_new" not in wk.runs and "fallback" in wk.requested)
    wk._start_due()
    assert "fallback" not in wk.runs and "fallback" in wk.requested  # paused: it waits
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=False)
    con.close()
    wk._start_due()
    wait_for(lambda: "fallback" in triggers)
    assert triggers["fallback"] == "after"  # as scheduled: each song's wait counts
    release.set()


def test_a_run_starts_a_job_of_another_resource_at_once(w) -> None:
    """Run.start: the fallback starts while the search still runs (as a follow-up: trigger "after"), not
    when the search ends."""
    wk, _, release, settings = w
    con = db.connect(settings.db_path)
    with con:  # nothing due by the schedule
        options.update(con, options.Jobs, paused=False)
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')",
            [(n, now, now) for n in worker.FUNCTIONS],
        )
    con.close()
    triggers: dict[str, str] = {}

    def search_new(r: worker.Run) -> str:
        r.start("fallback")
        release.wait(5)
        return "searched"

    def fallback(r: worker.Run) -> str:
        triggers["fallback"] = r.trigger
        return "searched"

    worker.FUNCTIONS["search_new"], worker.FUNCTIONS["fallback"] = search_new, fallback
    wk.trigger("search_new")
    wk._start_due()
    wait_for(lambda: "fallback" in wk.requested)
    wk._start_due()
    wait_for(lambda: "fallback" in triggers)
    assert "search_new" in wk.runs and triggers["fallback"] == "after"
    release.set()


def test_slskd_rescans_its_share_after_the_library_changed(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """slskd only scans at its start: ask for a rescan after library changes, at most hourly, only with
    slskd set up; a refused ask (already scanning) is retried."""
    from echolot.jobs.schedule import BY_NAME
    from echolot.services import slskd

    vault = Vault.from_env(settings.data_dir, {})
    run = worker.Run(BY_NAME["library"], settings, vault, "manual")
    asked: list[str] = []

    class Client:
        scanning = False

        def rescan_shares(self) -> bool:
            asked.append("rescan")
            return not self.scanning

    client = Client()
    monkeypatch.setattr(slskd, "connect", lambda con, vault, opts, timeout=30: client)
    con = db.connect(settings.db_path)
    assert worker._reshare(run, con) == "" and asked == []  # no slskd set up
    vault.set(con, slskd.SECRET, "secret")
    assert worker._reshare(run, con) == "slskd scans its share again" and asked == ["rescan"]
    assert worker._reshare(run, con) == "" and len(asked) == 1  # nothing changed
    with con:
        con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES ('A/A - New.flac', 1, 9e9, 1, 1)")
    assert worker._reshare(run, con) == "" and len(asked) == 1  # changed, but within the hour
    with con:
        db.set_meta(con, "shares_scanned", str(time.time() - worker.RESHARE_SECONDS - 1))
    client.scanning = True
    assert worker._reshare(run, con) == "" and len(asked) == 2  # scanning: asked again next time
    client.scanning = False
    assert worker._reshare(run, con) == "slskd scans its share again" and len(asked) == 3
    con.close()


def test_a_service_nobody_follows_is_not_asked(w) -> None:
    """The readers of services without playlists, and Your music folder without one, start only by hand."""
    wk, started, release, settings = w
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Jobs, paused=False)
        con.execute("DELETE FROM sources WHERE service != 'spotify'")
        con.execute("DELETE FROM lists WHERE service != 'spotify'")
        con.execute("DELETE FROM jobs")
    assert schedule.idle(con) == {"soundcloud", "youtube", "deezer", "existing"}
    with con:  # followed artists' SoundCloud uploads come through the SoundCloud job
        con.execute("INSERT INTO artist_settings (artist, soundcloud) VALUES ('1', 1)")
    assert "soundcloud" not in schedule.idle(con)
    with con:
        con.execute("DELETE FROM artist_settings")
    con.close()
    release.set()
    for _ in range(3):
        wk._start_due()
        wait_for(lambda: not wk.runs)
    assert "sync" in started and not {"soundcloud", "youtube", "deezer", "existing"} & set(started)
    wk.trigger("deezer")
    wk._start_due()
    wait_for(lambda: "deezer" in started)


def test_upkeep_starts_what_something_waits_for(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A job of WAITING starts after upkeep while something waits for it, at most every JobInfo.waits minutes."""
    monkeypatch.setattr(worker.navidrome, "service", lambda con, vault: None)
    waiting = {"lyrics", "loudness"}
    monkeypatch.setattr(worker, "WAITING", {n: lambda con, run, n=n: n in waiting for n in worker.WAITING})

    def after() -> set[str]:
        job = schedule.BY_NAME["library"]
        run = worker.Run(job, settings, Vault.from_env(settings.data_dir, {}), "schedule")
        worker.upkeep(run)
        return run.after

    assert after() == {"lyrics", "loudness"}
    con = db.connect(settings.db_path)
    with con:
        now = datetime.now().isoformat(timespec="seconds")
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, message) VALUES (?, ?, '')", [(n, now) for n in waiting]
        )
    assert after() == {"loudness"}  # (what lyrics could not do waits an hour)
    with con:
        con.execute(
            "UPDATE jobs SET started = ? WHERE name = 'lyrics'", ((datetime.now() + timedelta(hours=1)).isoformat(),)
        )
    assert after() == {"lyrics", "loudness"}  # (the clock went back)
    con.close()
    assert all(schedule.BY_NAME[n].waits is not None for n in worker.WAITING)


def test_upkeep_says_what_navidrome_left_undone(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    class Down:
        def users(self) -> list:
            raise worker.navidrome.NavidromeError("Navidrome not reachable: timed out")

    def down(*a) -> str:
        raise worker.navidrome.NavidromeError("Navidrome not reachable: timed out")

    monkeypatch.setattr(worker.navidrome, "service", lambda con, vault: Down())
    monkeypatch.setattr(worker.playlists, "sync_owners", down)
    monkeypatch.setattr(worker.stars, "sync", down)
    monkeypatch.setattr(worker, "WAITING", {})
    run = worker.Run(schedule.BY_NAME["library"], settings, Vault.from_env(settings.data_dir, {}), "schedule")
    message = worker.upkeep(run)
    for part in ("Navidrome's users not read: ", "Navidrome's playlists not updated: ", "hearts not synced: "):
        assert f"{part}Navidrome not reachable: timed out" in message


def test_a_users_run_that_gave_way_goes_on_for_their_songs(w) -> None:
    """Asked for one user's songs, it is not resumed for everyone's (by hand: whatever the waits), also after a
    restart. The schedule's own run, due by then, still follows for everyone."""
    wk, _, _, settings = w
    con = db.connect(settings.db_path)
    now = datetime.now().isoformat(timespec="seconds")
    with con:  # nothing due by the schedule
        rows = [(n, now, now) for n in worker.FUNCTIONS]
        con.executemany(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES (?, ?, ?, 1, '')", rows
        )
    ran: list[tuple[str, set[int] | None]] = []

    def fallback(r: worker.Run) -> str:
        ran.append((r.trigger, r.only))
        r.left = 3 if len(ran) == 1 else 0
        return "searched"

    worker.FUNCTIONS["fallback"] = fallback
    wk.trigger("fallback", only=2)
    wk._start_due()
    wait_for(lambda: not wk.runs)
    again = worker.Worker(settings, Vault.from_env(settings.data_dir, {}))
    again._load_resume(con)
    with con:
        options.update(con, options.Jobs, paused=False)
    con.close()
    again.follow("fallback")
    for _ in range(3):
        again._start_due()
        wait_for(lambda: not again.runs)
    assert ran == [("manual", {2}), ("manual", {2}), ("after", None)]
