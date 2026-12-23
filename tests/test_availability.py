"""The availability tracker: list changes, unreadable lists, the daily Spotify/SoundCloud check, the Changes
page."""

import datetime
import json
import threading
from collections.abc import Callable
from typing import ClassVar

import numpy as np
import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import availability
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import identity, recording
from echolot.services import soundcloud as sc_api
from echolot.services import spotify
from echolot.settings import auth, sources
from echolot.settings.vault import Vault
from echolot.web import create_app


def changes(con) -> list[tuple]:
    return [tuple(r) for r in con.execute("SELECT song_key, list_key, change, detail FROM changes ORDER BY id")]


def test_a_lists_songs_coming_and_going(settings: Settings) -> None:
    """Added, removed, and a swap for the same recording (same ISRC; on SoundCloud same uploader, title and
    length) as one change; nothing at a list's first reading. Unreadable counts only after an hour."""
    con = db.connect(settings.db_path)
    song = "INSERT INTO songs (key, service, artist, title, length, isrc) VALUES (?, ?, ?, ?, ?, ?)"
    with con:
        con.execute("UPDATE songs SET isrc = 'ISRC1' WHERE key = 'spotify:s1'")
        con.execute(song, ("spotify:s1b", "spotify", "Artist A", "First Song", 200, "ISRC1"))
        con.execute(song, ("soundcloud:1003", "soundcloud", "Uploader", "Trance Tune", 401, None))
        availability.record_list(con, "L", ["spotify:s1", "spotify:s2"], ["spotify:s1b", "spotify:s3"], first=False)
        availability.record_list(con, "S", ["soundcloud:1001"], ["soundcloud:1003"], first=False)
        availability.record_list(con, "N", [], ["spotify:s1"], first=True)
    assert changes(con) == [
        ("spotify:s1", "L", "replaced", "spotify:s1b"),
        ("spotify:s2", "L", "removed", None),
        ("spotify:s3", "L", "added", None),
        ("soundcloud:1001", "S", "re-uploaded", "soundcloud:1003"),
    ]
    availability.list_readable(con, "L", False, "giving up")
    availability.list_readable(con, "L", True)  # a hiccup: no change
    availability.list_readable(con, "L", False, "HTTP 404")
    assert changes(con)[-1][2] == "re-uploaded"  # failing, not for an hour yet
    with con:  # an hour later
        con.execute("UPDATE meta SET value = '2000-01-01T00:00:00' WHERE key = 'failing:L'")
    availability.list_readable(con, "L", False, "HTTP 404")
    availability.list_readable(con, "L", False, "HTTP 404")  # once
    availability.list_readable(con, "L", True)
    availability.list_readable(con, "L", True)
    assert changes(con)[-2:] == [("", "L", "unreadable", "HTTP 404"), ("", "L", "readable", None)]
    con.close()


class FakeSpotify:
    """s1 plays, s2 taken down (no market), s3 blocked here, s9 gone, s7 relinked to s7b. ISRC search finds
    `releases` (ISRC -> id)."""

    releases: ClassVar[dict[str, str]] = {}
    searched: ClassVar[list[str]] = []
    unplayable: ClassVar[set[str]] = set()
    asked: ClassVar[list[str]] = []  # the ids asked for without a market
    relinked: ClassVar[bool] = True
    named: ClassVar[list[dict]] = []  # what a search by names finds
    queries: ClassVar[list[str]] = []

    def __init__(self, con, vault, user_id=None) -> None:
        pass

    def search(self, q: str, limit: int = 5, market: str = "") -> list[dict]:
        self.queries.append(q)
        return self.named[:limit]

    def by_isrc(self, isrc: str, market: str) -> dict | None:
        self.searched.append(isrc)
        return {"id": self.releases[isrc]} if isrc in self.releases else None

    def get(self, url: str) -> dict:
        ids = url.split("ids=")[1].split("&")[0].split(",")
        with_market = "market=" in url
        self.asked.extend([] if with_market else ids)
        out = []
        for sid in ids:
            if sid == "s9":
                out.append(None)
            elif sid in ("s2", "s3") and with_market:
                out.append({"id": sid, "is_playable": False, "restrictions": {"reason": "market"}})
            elif sid in ("s2", "s3"):
                isrc = {"isrc": f"ISRC{sid[1]}"}
                out.append({"id": sid, "available_markets": [] if sid == "s2" else ["US"], "external_ids": isrc})
            elif sid in self.unplayable:
                out.append({"id": sid, "is_playable": False})
            elif sid == "s7" and with_market and self.relinked:  # (with the list's names, as Spotify does)
                out.append({"id": "s7b", "is_playable": True, "linked_from": {"id": "s7"}, "name": "B"})
            elif sid == "s7b":  # by its own names
                artists = [{"name": "A Renamed"}, {"name": "Guest"}]
                names = {"name": "B2", "artists": artists, "album": {"name": "B2"}, "duration_ms": 61400}
                out.append({"id": sid, **names, "external_ids": {"isrc": "ISRC7B"}})
            elif sid == "s7":  # the release in the list
                out.append({"id": sid, "track_number": 5, "disc_number": 1, "album": {"release_date": "2001"}})
            elif sid == "s1":  # with its place on its release
                album = {"release_date": "2020-07-21", "total_tracks": 4}
                out.append({"id": sid, "is_playable": True, "track_number": 2, "disc_number": 1, "album": album})
            else:
                out.append({"id": sid, "is_playable": True})
        return {"tracks": out}


@pytest.fixture
def run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Run:
    monkeypatch.setattr(spotify, "Spotify", FakeSpotify)
    monkeypatch.setattr(FakeSpotify, "releases", {})
    monkeypatch.setattr(FakeSpotify, "searched", [])
    monkeypatch.setattr(FakeSpotify, "unplayable", set())
    monkeypatch.setattr(FakeSpotify, "asked", [])
    monkeypatch.setattr(FakeSpotify, "relinked", True)
    monkeypatch.setattr(FakeSpotify, "named", [])
    monkeypatch.setattr(FakeSpotify, "queries", [])
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")
    found = {"1001": {"id": 1001, "policy": "MONETIZE"}}  # 1002 is gone
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [found[i] for i in ids if i in found])
    r = Run(BY_NAME["availability"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return r


def test_the_daily_check(run: Run) -> None:
    con = run.connect()
    song = "INSERT INTO songs (key, service, artist, title, length) VALUES (?, 'spotify', ?, ?, 1)"
    with con:  # s7 on a list, s9 recently removed (detail gets the reason)
        con.execute(song, ("spotify:s7", "A", "B"))
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:playlist:AAA111', 9, 'spotify:s7')"
        )
        con.execute(song, ("spotify:s9", "C", "D"))
        con.execute("INSERT INTO changes (ts, song_key, list_key, change) VALUES ('x', 'spotify:s9', 'L', 'removed')")
        con.execute("UPDATE songs SET unavailable = NULL WHERE key = 'spotify:s3'")
    con.close()
    message = availability.check(run)
    assert message.startswith("7 songs checked: 1 taken down, 1 blocked, 2 gone, 1 replaced; 0 changes")
    con = run.connect()
    states = dict(con.execute("SELECT song_key, state FROM availability").fetchall())
    spotify_states = {"s1": "available", "s2": "taken_down", "s3": "blocked", "s9": "gone", "s7": "replaced"}
    expected = {f"spotify:{k}": v for k, v in spotify_states.items()}
    assert states == expected | {"soundcloud:1001": "available", "soundcloud:1002": "gone"}
    assert con.execute("SELECT detail FROM changes WHERE song_key = 'spotify:s9'").fetchone()[0] == "it exists no more"
    flags = dict(con.execute("SELECT key, unavailable FROM songs WHERE service = 'spotify'").fetchall())
    assert flags["spotify:s2"] == flags["spotify:s3"] == availability.GREYED_OUT and flags["spotify:s1"] is None
    assert flags["spotify:s7"] is None  # it plays (as another release)
    assert {r[0] for r in con.execute("SELECT since FROM availability")} == {""}  # so at the first check: unknown
    facts = "SELECT released, track, tracks, disc FROM songs WHERE key = ?"
    assert tuple(con.execute(facts, ("spotify:s1",)).fetchone()) == ("2020-07-21", 2, 4, 1)
    assert tuple(con.execute(facts, ("spotify:s7",)).fetchone()) == ("2001", 5, None, 1)  # its own, not the relinked
    with con:  # s2 plays again: a change
        con.execute("UPDATE availability SET state = 'available' WHERE song_key = 'spotify:s2'")
    con.close()
    availability.check(run)
    con = run.connect()
    assert [c[2] for c in changes(con)] == ["removed", "taken_down"]
    since = "SELECT since FROM availability WHERE song_key = 'spotify:s2'"
    assert con.execute(since).fetchone()[0] == datetime.date.today().isoformat()
    con.close()


def test_a_failed_spotify_check_explains_no_removal(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A removal's reason comes from this run's check: when Spotify fails, its stored state (maybe days old)
    explains nothing; the next check does."""
    con = run.connect()
    with con:  # s9 removed yesterday; its state from before still says it plays
        con.execute(
            "INSERT INTO songs (key, service, artist, title, length) VALUES ('spotify:s9', 'spotify', 'C', 'D', 1)"
        )
        con.execute(
            "INSERT INTO availability (song_key, state, since, checked) VALUES ('spotify:s9', 'available', '', '')"
        )
        con.execute("INSERT INTO changes (ts, song_key, list_key, change) VALUES ('x', 'spotify:s9', 'L', 'removed')")
    con.close()

    def down(*a, **k):
        raise spotify.SpotifyError("Spotify: HTTP 500")

    monkeypatch.setattr(availability, "_spotify", down)
    availability.check(run)
    con = run.connect()
    assert con.execute("SELECT detail FROM changes WHERE song_key = 'spotify:s9'").fetchone()[0] is None
    con.close()


def test_a_check_that_failed_says_so(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """The message names the service whose songs were not checked, and never says they all play. With no song checked
    the run fails (jobs.fails: the admin is told), but not while Spotify only asks to wait."""

    def failing(error: Exception):
        def fail(*a, **k):
            raise error

        return fail

    monkeypatch.setattr(availability, "_spotify", failing(spotify.SpotifyError("Spotify: HTTP 500")))
    message = availability.check(run)
    assert message == "2 songs checked: 1 gone; 0 changes. Spotify songs not checked: Spotify: HTTP 500"
    with monkeypatch.context() as m:
        m.setattr(availability, "_spotify", lambda *a: {"spotify:s1": ("available", None)})
        m.setattr(availability.spotify_links, "refresh", failing(spotify.SpotifyError("Spotify: HTTP 502")))
        assert availability.check(run).endswith("Songs from elsewhere not looked up on Spotify: Spotify: HTTP 502")
    monkeypatch.setattr(sc_api, "tracks", failing(sc_api.SoundCloudError("SoundCloud: HTTP 503")))
    with pytest.raises(availability.NothingChecked, match=r"HTTP 500\. SoundCloud songs not checked: Sound"):
        availability.check(run)
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: None)
    monkeypatch.setattr(availability, "_spotify", failing(spotify.SpotifyResting(2e9)))
    message = availability.check(run)
    assert message.startswith("Spotify songs not checked: Spotify asked Echolot to wait until")
    assert message.endswith("SoundCloud songs not checked: nobody is connected to SoundCloud")


def test_what_a_relinked_song_plays_as(run: Run) -> None:
    """A relinked song stores the release it plays as, by its own names (asked without a market, which would
    give the list's), once per release; cleared once it plays as itself."""
    con = run.connect()
    with con:
        con.execute(
            "INSERT INTO songs (key, service, artist, title, length) VALUES ('spotify:s7', 'spotify', 'A', 'B', 61)"
        )
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:playlist:AAA111', 9, 'spotify:s7')"
        )
    con.close()
    plays = "SELECT plays FROM availability WHERE song_key = 'spotify:s7'"
    availability.check(run)
    con = run.connect()
    assert json.loads(con.execute(plays).fetchone()[0]) == {
        "key": "spotify:s7b",
        "artist": "A Renamed",
        "artists": ["A Renamed", "Guest"],
        "title": "B2",
        "album": "B2",
        "length": 61,
        "isrc": "ISRC7B",
    }
    con.close()
    availability.check(run)
    assert FakeSpotify.asked.count("s7b") == 1  # known: not asked again
    FakeSpotify.relinked = False
    availability.check(run)
    con = run.connect()
    assert con.execute(plays).fetchone()[0] is None
    con.close()


def test_a_relink_is_told_apart_before_it_is_recorded(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing song whose relink may be another recording is told apart before anyone records it. Another
    length, or Deezer's previews of both ISRCs sounding different, keeps it from being recorded. Try again
    lifts that for good. Without previews it is asked again next time. A song with a copy is checked against
    it once recorded, and a relink with the song's ISRC is its recording."""
    rng = np.random.default_rng(7)
    tune, other = (rng.integers(0, 2**32, 240, dtype=np.uint32) for _ in range(2))
    refs = {"L1": tune, "R1": tune, "L2": tune, "R2": other}
    monkeypatch.setattr(identity, "reference", lambda con, isrc, length=0: refs.get(isrc))
    con = run.connect()
    songs = {  # key: (length, isrc, relink's length, relink's isrc, file)
        "spotify:m1": (200, "L1", 201, "R1", None),  # the same audio
        "spotify:m2": (200, "L2", 200, "R2", None),  # previews sound different
        "spotify:m3": (208, "L3", 217, "R3", None),  # 9 s longer: a BPM edit
        "spotify:m4": (200, "L4", 200, "R4", None),  # no previews
        "spotify:m5": (200, "L5", 230, "R5", "Artist A/Artist A - First Song.mp3"),  # a copy to check against
        "spotify:m6": (200, "L6", 240, "L6", None),  # the song's ISRC
    }
    song = "INSERT INTO songs (key, service, artist, title, length, isrc, file) VALUES (?, 'spotify', 'A', ?, ?, ?, ?)"
    relinked = "INSERT INTO availability VALUES (?, 'replaced', '', 'x', ?, NULL, ?)"
    with con:
        for key, (length, isrc, plays_length, plays_isrc, file) in songs.items():
            con.execute(song, (key, f"Song {key[-1]}", length, isrc, file))
            plays = {"key": f"{key}b", "artist": "Other", "artists": ["Other"], "title": "Else", "album": "X"}
            plays |= {"length": plays_length, "isrc": plays_isrc}
            con.execute(relinked, (key, f"{key}b", json.dumps(plays)))
    availability._relink_audio(con, run)
    held = recording.blocks(con)
    assert sorted(held) == ["spotify:m2", "spotify:m3"]
    assert held["spotify:m2"]["uri"] == "spotify:track:m2b" and held["spotify:m2"]["reason"] == "other"
    assert held["spotify:m2"]["detail"].startswith("Sounds different: Spotify plays it as Other – Else, whose preview")
    assert held["spotify:m3"]["detail"] == "Sounds different: Spotify plays it as Other – Else, 3:37 long, not 3:28"

    def told(key: str) -> str | None:
        plays = con.execute("SELECT plays FROM availability WHERE song_key = ?", (key,)).fetchone()[0]
        return json.loads(plays).get("audio")

    assert [told(k) for k in songs] == ["same", "other", "other", None, None, None]
    recording.unblock(con, "spotify:m2")  # Try again
    refs |= {"L4": tune, "R4": other}  # Deezer has the previews now
    availability._relink_audio(con, run)
    assert sorted(recording.blocks(con)) == ["spotify:m3", "spotify:m4"]  # m2 stays lifted
    con.close()


def test_a_new_song_is_checked_when_its_list_brings_it_in(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Spotify sync checks the songs it brought in at once (availability.check_new): the recorder knows a
    relink and what it plays as before the daily check; a song checked once is not asked again."""
    from echolot.jobs import acquire

    def fetch(run: Run) -> str:
        con = run.connect()
        with con:
            con.execute(
                "INSERT INTO songs (key, service, artist, title, length) VALUES ('spotify:s7', 'spotify', 'A', 'B', 61)"
            )
            con.execute(
                "INSERT OR IGNORE INTO list_songs (list_key, position, song_key) "
                "VALUES ('spotify:playlist:AAA111', 9, 'spotify:s7')"
            )
        con.close()
        return "1 playlist, 1 changed"

    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", fetch)
    acquire.sync(run)
    con = run.connect()
    row = con.execute("SELECT state, detail, plays FROM availability WHERE song_key = 'spotify:s7'").fetchone()
    assert (row["state"], row["detail"], json.loads(row["plays"])["title"]) == ("replaced", "spotify:s7b", "B2")
    con.close()
    asked = len(FakeSpotify.asked)
    monkeypatch.setattr("echolot.jobs.lists.fetch_spotify", lambda run: "1 playlist, 0 changed")
    acquire.sync(run)
    assert len(FakeSpotify.asked) == asked  # checked: left to the daily check


def test_another_release_by_its_isrc(run: Run, login: Callable[..., TestClient]) -> None:
    """A song unplayable as itself is replaced by another release with its ISRC: rechecked daily, searched
    anew after a week or when it stops playing. Song links open the release that plays."""
    FakeSpotify.releases["ISRC2"] = "s2c"
    con = run.connect()
    with con:  # s2 and s7 (relinked) on the playlist
        con.execute(
            "INSERT INTO songs (key, service, artist, title, length) VALUES ('spotify:s7', 'spotify', 'A', 'B', 1)"
        )
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:playlist:AAA111', 8, 'spotify:s2')"
        )
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:playlist:AAA111', 9, 'spotify:s7')"
        )
    con.close()
    assert "1 blocked, 1 gone, 2 replaced; 0 changes" in availability.check(run)
    assert FakeSpotify.searched == ["ISRC2", "ISRC3"]
    con = run.connect()
    rows = {
        r[0]: tuple(r[1:])
        for r in con.execute("SELECT song_key, state, detail, searched IS NOT NULL FROM availability")
    }
    assert rows["spotify:s2"] == ("replaced", "spotify:s2c", 1) and rows["spotify:s3"] == ("blocked", None, 1)
    assert rows["spotify:s7"] == ("replaced", "spotify:s7b", 0)  # relinked: nothing looked for
    assert con.execute("SELECT unavailable FROM songs WHERE key = 'spotify:s2'").fetchone()[0] is None  # it plays
    con.close()
    availability.check(run)  # the next day: s2c checked, nothing looked for
    assert FakeSpotify.searched == ["ISRC2", "ISRC3"]
    FakeSpotify.unplayable.add("s2c")  # s2c plays no more: looked for anew, found nowhere
    FakeSpotify.releases.clear()
    availability.check(run)
    assert FakeSpotify.searched == ["ISRC2", "ISRC3", "ISRC2"]
    con = run.connect()
    assert con.execute("SELECT state FROM availability WHERE song_key = 'spotify:s2'").fetchone()[0] == "taken_down"
    with con:  # a week later: looked for again
        con.execute("UPDATE availability SET searched = '2000-01-01T00:00:00'")
    con.close()
    availability.check(run)
    assert FakeSpotify.searched[3:] == ["ISRC2", "ISRC3"]
    page = login(create_app(run.settings)).get("/lists/spotify:playlist:AAA111").text
    assert 'href="https://open.spotify.com/track/s7b" data-app="spotify:track:s7b"' in page  # the relinked release
    assert 'data-app="spotify:track:s2"' in page  # plays nowhere: its own


def test_the_availability_and_changes_pages(settings: Settings, login: Callable[..., TestClient]) -> None:
    """A user sees their songs' availability and their lists' changes; the owner's other songs not."""
    app = create_app(settings)
    con = db.connect(settings.db_path)
    uid = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, uid, "https://open.spotify.com/playlist/AAA111")
    change = "INSERT INTO changes (ts, song_key, list_key, change) VALUES (?, ?, ?, ?)"
    with con:
        state = "INSERT INTO availability (song_key, state, since, checked) VALUES (?, ?, ?, 'x')"
        con.execute(state, ("spotify:s3", "taken_down", "2026-10-01"))
        con.execute(state, ("spotify:s1", "blocked", ""))  # first check
        con.execute(change, ("2026-10-01T00:00:00", "spotify:s3", "spotify:likes:1", "taken_down"))
        con.execute(change, ("2026-10-02T00:00:00", "spotify:s2", "spotify:playlist:AAA111", "removed"))
    con.close()
    owner = login(app).get("/availability").text
    assert "Taken down" in owner and "Gone Song" in owner and 'playable <span class="count">2</span>' in owner
    assert "2026-10-01</td>" in owner and ">unknown</span>" in owner  # since when it was so: not known
    assert "Second Song" not in owner  # a list's change: on Changes
    timon = login(app, "timon", admin=False)
    assert "Gone Song" not in timon.get("/availability").text and "Gone Song" not in timon.get("/changes").text
    assert "Second Song" in timon.get("/changes").text  # removed from timon's list


def test_another_release_under_other_names(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A song taken down whose ISRC plays nowhere: a release found by its names, either way round, as long,
    that sounds as its file replaces it (a self-release a label released again: Fayahh - Robinson as
    Robinson - Fayahh). One of other audio or length does not."""

    def track(tid: str, name: str, artist: str, seconds: float, isrc: str) -> dict:
        names = {"name": name, "artists": [{"name": artist}], "duration_ms": seconds * 1000}
        return {"id": tid, **names, "external_ids": {"isrc": isrc}, "is_playable": True}

    FakeSpotify.named = [
        track("long", "Second Song", "Artist B", 330, "ISRCL"),
        track("other", "Second Song (Bootleg)", "Artist B", 300, "ISRCO"),
        track("swapped", "Artist B (Love Me Back Beat)", "Second Song", 300.4, "ISRCS"),
    ]
    checked = []

    def check(con, isrc, path, any_length=False, length=0):
        checked.append(isrc)
        return identity.Evidence("same" if isrc == "ISRCS" else "other")

    monkeypatch.setattr(identity, "check", check)
    con = run.connect()
    assert con.execute("SELECT file FROM songs WHERE key = 'spotify:s2'").fetchone()[0]  # (s3 has none)
    con.close()
    availability.check(run)
    con = run.connect()
    states = {r[0]: tuple(r[1:]) for r in con.execute("SELECT song_key, state, detail FROM availability")}
    assert states["spotify:s2"] == ("replaced", "spotify:swapped") and states["spotify:s3"] == ("blocked", None)
    assert FakeSpotify.queries == ["Artist B Second Song (Original Mix)"] and checked == ["ISRCO", "ISRCS"]
    con.close()
