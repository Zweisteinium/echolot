"""Deezer playlists as a source (services/deezer, jobs/deezer): links, the public API's answers, reading a
list (again only when its checksum changed), its songs searched by their names and ISRC, and the account by a
profile's link on the Playlists page."""

import io
import json
import threading
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire
from echolot.jobs import deezer as job
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.services import deezer
from echolot.settings import sources
from echolot.settings.sources import ConfigError
from echolot.settings.vault import Vault
from echolot.web import create_app

PID = "908622995"
URL = f"https://www.deezer.com/playlist/{PID}"
KEY = f"deezer:playlist:{PID}"


def test_links() -> None:
    for link in (URL, f"https://www.deezer.com/de/playlist/{PID}?utm_source=x", f"deezer.com/en-gb/playlist/{PID}"):
        assert sources.parse_url(link) == ("deezer", URL)
    with pytest.raises(ConfigError, match="Paste a Deezer playlist link"):
        sources.parse_url("https://www.deezer.com/en/album/302127")
    with pytest.raises(ConfigError, match="Short Deezer links"):
        sources.parse_url("https://link.deezer.com/s/30abcd")
    for text in ("[Artist] Title", "https://[x"):  # (no link: said so, not a crash)
        assert deezer.full_link(text) == text
        with pytest.raises(sources.ConfigError, match="Not a playlist link"):
            sources.parse_url(text)
    assert (
        deezer.profile_id("https://www.deezer.com/fr/profile/1234567") == "1234567" and deezer.profile_id("42") == "42"
    )
    assert deezer.profile_id(URL) is None
    config = {"deezer": {"playlists": [{"url": URL, "title": "Mine", "playlist": False}]}}
    assert [(s.key, s.name, s.title, s.playlist) for s in sources.check(config)] == [
        (KEY, f"deezer-{PID}", "Mine", False)
    ]
    with pytest.raises(ConfigError, match="deezer: unknown setting 'likes'"):
        sources.check({"deezer": {"likes": True}})


def answers(monkeypatch: pytest.MonkeyPatch, pages: dict[str, list]) -> list[str]:
    """The API's answers by URL (each a list, taken in turn); the URLs asked."""
    asked: list[str] = []

    def urlopen(req, timeout=0):
        asked.append(req.full_url)
        return io.BytesIO(json.dumps(pages[req.full_url].pop(0)).encode())

    monkeypatch.setattr(deezer.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deezer.time, "sleep", lambda s: None)
    return asked


def test_the_api_pages_retries_and_says_what_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    track = {"id": 1, "title": "Song A", "duration": 201, "isrc": "GBAAA2600001", "time_add": 1790000000}
    track |= {"artist": {"name": "Artist A"}, "album": {"title": "Album"}, "readable": True}
    first = f"{deezer.API}/playlist/{PID}/tracks?limit={deezer.PAGE}"
    busy = {"error": {"type": "Exception", "message": "Quota limit exceeded", "code": deezer.QUOTA}}
    asked = answers(
        monkeypatch,
        {
            first: [busy, {"data": [track], "next": "https://api.deezer.com/next"}],
            "https://api.deezer.com/next": [{"data": [track | {"id": 2, "isrc": "", "readable": False}]}],
            f"{deezer.API}/playlist/1": [{"error": {"type": "DataException", "message": "no data", "code": 800}}],
        },
    )
    songs = deezer.tracks(PID)
    assert asked == [first, first, "https://api.deezer.com/next"]  # too many requests: asked again
    song = {"id": "1", "title": "Song A", "artist": "Artist A", "album": "Album", "length": 201, "isrc": "GBAAA2600001"}
    assert songs[0] == song | {"readable": True, "added": 1790000000, "url": "https://www.deezer.com/track/1"}
    assert songs[1]["isrc"] is None and songs[1]["readable"] is False
    with pytest.raises(deezer.DeezerError, match="private, deleted or the link is wrong"):
        deezer.playlist("1")


def test_a_song_by_its_isrc_with_its_whole_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """The song of an ISRC with its release as the album asks give it (its kind, main artist, cover); none for an
    ISRC Deezer does not know."""
    short = {"id": 7, "title": "Paradise"}
    album = short | {"record_type": "single", "artist": {"name": "Vize"}, "nb_tracks": 1, "cover_xl": "c/1000"}
    no_data = {"error": {"type": "DataException", "message": "no data", "code": deezer.NO_DATA}}
    answers(
        monkeypatch,
        {
            f"{deezer.API}/track/isrc:DEN062004339": [{"id": 1, "isrc": "DEN062004339", "album": short}],
            f"{deezer.API}/album/7": [album],
            f"{deezer.API}/track/isrc:XX0000000000": [no_data],
        },
    )
    assert deezer.by_isrc("DEN062004339") == {"id": 1, "isrc": "DEN062004339", "album": album}
    assert deezer.by_isrc("XX0000000000") is None


SONG_A = {
    "id": "11",
    "title": "Song A",
    "artist": "Artist A",
    "album": "Album A",
    "length": 201,
    "isrc": "GBAAA2600001",
}
TUNE = {"id": "12", "title": "Tune (Remix)", "artist": "Artist B", "album": "Tunes", "length": 300, "isrc": None}
TRACKS = [
    SONG_A | {"readable": True, "added": 1790000000, "url": "https://www.deezer.com/track/11"},
    TUNE | {"readable": True, "added": None, "url": "https://www.deezer.com/track/12"},
]


@pytest.fixture
def dz(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The list Deezer hands out: its checksum and songs, `read` counts how often its songs were asked for."""
    state: dict = {"checksum": "c1", "tracks": list(TRACKS), "read": 0, "fail": None}

    def playlist(pid: str) -> dict:
        if state["fail"]:
            raise deezer.DeezerError(state["fail"])
        facts = {"id": pid, "title": "Deep Tunes", "image": "https://img/deep", "songs": len(state["tracks"])}
        return facts | {"owner": "Someone", "owner_id": "7", "checksum": state["checksum"], "url": URL, "loved": False}

    def tracks(pid: str) -> list[dict]:
        state["read"] += 1
        return state["tracks"]

    monkeypatch.setattr(deezer, "playlist", playlist)
    monkeypatch.setattr(deezer, "tracks", tracks)
    return state


def read(settings: Settings) -> tuple[str, Run]:
    r = Run(BY_NAME["deezer"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return job.run(r), r


def test_a_deezer_list(settings: Settings, dz: dict) -> None:
    con = Run(BY_NAME["deezer"], settings, Vault.from_env(settings.data_dir, {}), "manual").connect()
    assert read(settings)[0] == "no Deezer playlists"
    sources.add_list(con, 1, URL)
    assert sources.as_config(con, 1)["deezer"] == {"playlists": [URL]}  # (the configuration file)
    message, run = read(settings)
    assert message == "1 playlist, 1 changed; 2 new songs to search" and "search_new" in run.after
    names = "SELECT key, service, artist, title, album, length, isrc, url FROM songs WHERE service = 'deezer'"
    assert [tuple(r) for r in con.execute(names + " ORDER BY key")] == [
        (
            "deezer:11",
            "deezer",
            "Artist A",
            "Song A",
            "Album A",
            201.0,
            "GBAAA2600001",
            "https://www.deezer.com/track/11",
        ),
        ("deezer:12", "deezer", "Artist B", "Tune (Remix)", "Tunes", 300.0, None, "https://www.deezer.com/track/12"),
    ]
    listed = "SELECT song_key, added FROM list_songs WHERE list_key = ? ORDER BY position"
    assert tuple(con.execute(listed, (KEY,)).fetchone()) == ("deezer:11", "2026-09-21T14:13:20Z")
    row = con.execute("SELECT title, cover_url, snapshot, creator FROM lists WHERE key = ?", (KEY,)).fetchone()
    assert tuple(row) == ("Deep Tunes", "https://img/deep", "c1", "Someone")
    assert {r[0] for r in acquire._missing(con)} >= {"deezer:11", "deezer:12"}  # searched like Spotify's songs
    assert read(settings)[0] == "1 playlist, 0 changed" and dz["read"] == 1  # the same checksum: not read again
    dz["checksum"], dz["tracks"] = "c2", TRACKS[1:]
    assert read(settings)[0] == "1 playlist, 1 changed" and dz["read"] == 2
    assert [r[0] for r in con.execute(listed, (KEY,))] == ["deezer:12"]
    dz["fail"] = "Deezer has nothing there. It is private, deleted or the link is wrong."
    assert "failed: " in read(settings)[0]
    assert [r[0] for r in con.execute(listed, (KEY,))] == ["deezer:12"]  # the last listing stays
    con.close()


def test_loved_tracks_are_deezer_likes() -> None:
    """Loved Tracks, whatever Deezer calls them in the profile's language, are Deezer Likes; another profile's
    are named after it, as SoundCloud's likes are."""
    loved = {"title": "Lieblingssongs", "loved": True, "owner": "Rick D", "owner_id": "1"}
    assert deezer.title(loved, "1") == "Deezer Likes"
    assert deezer.title(loved, "2") == deezer.title(loved, None) == "Rick D – Deezer Likes"
    assert deezer.title(loved | {"loved": False}, "1") == "Lieblingssongs"


def test_the_account_by_a_profile_link(
    settings: Settings, login: Callable[..., TestClient], dz: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A profile's link connects it: its public playlists show as cards, Loved Tracks first (as Deezer Likes); a
    playlist link syncs a list; disconnecting keeps the lists."""
    me = {"id": "1234567", "name": "Rick D", "image": None}
    loved = {"id": "55", "title": "Loved Tracks", "image": None, "songs": 3, "loved": True, "owner": "Rick D"}
    loved |= {"owner_id": "1234567", "url": "https://www.deezer.com/playlist/55"}
    theirs = loved | {"id": PID, "title": "Deep Tunes", "loved": False, "owner": "Someone", "owner_id": "7", "url": URL}
    monkeypatch.setattr(deezer, "user", lambda uid: me if uid == "1234567" else pytest.fail(uid))
    monkeypatch.setattr(deezer, "playlists", lambda uid: [loved, theirs])
    client = login(create_app(settings))
    page = client.get("/sync").text
    assert 'id="deezer"' in page and "Connect Deezer</button>" in page
    r = client.post("/accounts/deezer", data={"profile": "https://www.deezer.com/en/album/1"}, follow_redirects=False)
    assert "Paste+the+link+of+your+Deezer+profile" in r.headers["location"]
    r = client.post("/accounts/deezer", data={"profile": "https://www.deezer.com/de/profile/1234567"})
    assert "Deezer connected as Rick D." in r.text and "Connected as Rick D" in r.text
    cards = client.get("/sources/found/deezer").text
    assert cards.index("Deezer Likes") < cards.index("Deep Tunes") and f'value="deezer:playlist:{PID}"' in cards
    r = client.post("/sources/add", data={"url": f"https://www.deezer.com/fr/playlist/{PID}"}, follow_redirects=False)
    assert "Syncing+Deep+Tunes" in r.headers["location"] and "deezer" in client.app.state.worker.requested
    r = client.post("/accounts/deezer/disconnect")
    assert "Deezer disconnected. Your playlists and songs stay." in r.text and "Connect Deezer</button>" in r.text
    con = db.connect(settings.db_path)
    assert KEY in [s.key for s in sources.user_lists(con, 1)]  # the list stays synced
    con.close()
