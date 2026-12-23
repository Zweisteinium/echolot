"""Hearts and plays in Navidrome, as the user (library/listening, web/listening): the player's heart, plays told
now and once heard, the Library's Liked and Recently played, Home's shelf and playlists in the order played, and
the likes lists' hearts leaving one the user took back alone. Navidrome is faked."""

import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import listening, stars
from echolot.services import navidrome
from echolot.web import create_app

HTML = {"accept": "text/html"}
S1, S2, TUNE = (
    "Artist A/Artist A - First Song.mp3",
    "Artist B/Artist B - Second Song.flac",
    "Uploader/Uploader - Trance Tune.m4a",
)
FIRST, SECOND, TRANCE = "spotify:s1", "spotify:s2", "soundcloud:1001"


class Navidrome:
    """Navidrome's songs (each file in tracks/), each user's hearts and plays as it keeps them, the calls made.
    Down: it does not answer; untrusted: it does not take Echolot's header."""

    def __init__(self, files: list[str]) -> None:
        self.ids = {f"tracks/{f}": f"id:{f}" for f in files}
        self.hearts: dict[str, dict[str, str]] = {}  # user -> id -> when
        self.plays: dict[str, dict[str, tuple[int, str]]] = {}  # user -> id -> (count, last)
        self.calls: list[tuple] = []
        self.down = self.untrusted = False
        self.clock = 0

    def stamp(self) -> str:
        self.clock += 1
        return f"2026-12-20T10:{self.clock:02d}:00Z"

    def check(self) -> None:
        if self.down:
            raise navidrome.NavidromeError("Navidrome not reachable: refused")
        if self.untrusted:
            raise navidrome.NavidromeError(navidrome.UNTRUSTED)

    def listener(self, url: str, user: str, timeout: float = 4) -> "Listener":
        return Listener(self, url, user)

    # the service account (library/stars)
    def songs(self) -> list[dict]:
        return [{"id": i, "path": p, "missing": False} for p, i in self.ids.items()]

    def starred(self, user: str) -> set[str]:
        return set(self.hearts.get(user, {}))

    def star(self, user: str, ids: list[str], on: bool = True) -> None:
        for i in ids:
            self.heart(user, i, on)

    def heart(self, user: str, song_id: str, on: bool) -> None:
        mine = self.hearts.setdefault(user, {})
        self.calls.append(("star" if on else "unstar", user, song_id))
        if on:
            mine[song_id] = self.stamp()
        else:
            mine.pop(song_id, None)


class Listener:
    def __init__(self, nd: Navidrome, url: str, user: str) -> None:
        self.nd, self.url, self.user, self.timeout = nd, url, user, 4

    def songs(self, **query: Any) -> list[dict]:
        self.nd.check()
        hearts, plays = self.nd.hearts.get(self.user, {}), self.nd.plays.get(self.user, {})
        out = []
        for path, i in self.nd.ids.items():
            s: dict[str, Any] = {"id": i, "path": path, "missing": False}
            if i in hearts:
                s |= {"starred": True, "starredAt": hearts[i]}
            if i in plays:
                s |= {"playCount": plays[i][0], "playDate": plays[i][1]}
            out.append(s)
        if "path" in query:
            out = [s for s in out if s["path"].startswith(query["path"])]
        if query.get("starred") == "true":
            out = sorted((s for s in out if s.get("starred")), key=lambda s: s["starredAt"], reverse=True)
        if query.get("_sort") == "play_date":
            out = sorted(out, key=lambda s: s.get("playDate") or "", reverse=True)
        return out[: int(query.get("_end", 10**6))]

    def star(self, song_id: str, on: bool = True) -> None:
        self.nd.check()
        self.nd.heart(self.user, song_id, on)

    def scrobble(self, song_id: str, at: float | None = None) -> None:
        self.nd.check()
        self.nd.calls.append(("scrobble", self.user, song_id, at))
        if at:
            count, _ = self.nd.plays.setdefault(self.user, {}).get(song_id, (0, ""))
            self.nd.plays[self.user][song_id] = (count + 1, self.nd.stamp())


@pytest.fixture
def nd(monkeypatch: pytest.MonkeyPatch) -> Navidrome:
    fake = Navidrome([S1, S2, TUNE])
    monkeypatch.setattr(navidrome, "Listener", fake.listener)
    return fake


@pytest.fixture(autouse=True)
def nothing_kept(monkeypatch: pytest.MonkeyPatch):
    """Each test starts with nothing kept, and sends its plays itself (send_due), not by the sender's thread."""
    monkeypatch.setattr(listening, "_start", lambda: None)
    listening.forget()
    yield
    listening.forget()


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


@pytest.fixture
def con(settings: Settings):
    con = db.connect(settings.db_path)
    yield con
    con.close()


def keys(html: str) -> list[str]:
    """The songs of the Library's rows, in order."""
    return [part.split('data-player-song="')[1].split('"')[0] for part in html.split('class="row-title"')[1:]]


def queue(client: TestClient, key: str, song: str = "") -> dict:
    return client.get("/player/queue", params={"list": key, "song": song}).json()


def answered(kept: listening.Kept) -> None:
    """The threads that ask Navidrome for these answers are done."""
    for asked in list(kept.asking.values()):
        asked.wait(3)


def test_a_heart_given_and_taken_back_in_the_player(client: TestClient, nd: Navidrome) -> None:
    """The heart goes to the song's file in Navidrome as the user. The queue's entries say which songs have one,
    once Navidrome has answered; the song that plays is asked for."""
    assert "liked" not in queue(client, "spotify:likes:1")["songs"][0]  # (asked meanwhile)
    assert client.post("/player/like", data={"song": FIRST, "on": "1"}).json() == {"liked": True}
    assert nd.calls == [("star", "owner", f"id:{S1}")]
    assert client.get("/player/like", params={"song": FIRST}).json() == {"liked": True}
    assert client.get("/player/like", params={"song": SECOND}).json() == {"liked": False}
    listening.forget()
    one = client.get("/player/queue", params={"song": FIRST}).json()["songs"]  # (a song's menu: asked alone)
    assert one[0]["liked"] is True
    queue(client, "spotify:likes:1")
    answered(listening.liked)  # (the hearts come in a thread)
    liked = {s["key"]: s["liked"] for s in queue(client, "spotify:likes:1")["songs"]}
    assert liked == {FIRST: True, SECOND: False}
    assert client.post("/player/like", data={"song": FIRST, "on": "0"}).json() == {"liked": False, "still": "Spotify"}
    assert nd.calls[-1] == ("unstar", "owner", f"id:{S1}")
    assert not any(s["liked"] for s in queue(client, "spotify:likes:1")["songs"])  # (the kept hearts changed too)
    assert client.post("/player/like", data={"song": "spotify:s3", "on": "1"}).status_code == 404  # (no file)


def test_a_heart_while_navidrome_is_away_or_has_not_read_the_file(client: TestClient, nd: Navidrome) -> None:
    del nd.ids[f"tracks/{TUNE}"]
    unread = client.post("/player/like", data={"song": TRANCE, "on": "1"})
    assert unread.status_code == 409 and "has not read" in unread.json()["detail"]
    assert client.get("/player/like", params={"song": TRANCE}).status_code == 409
    nd.down = True
    away = client.post("/player/like", data={"song": FIRST, "on": "1"})
    assert away.status_code == 503 and away.json()["detail"] == "Navidrome does not answer. Try it again in a moment."
    assert client.get("/player/like", params={"song": FIRST}).status_code == 503
    assert not [c for c in nd.calls if c[0] == "star"]


def test_a_heart_taken_back_in_the_player_stays_off(client: TestClient, nd: Navidrome, con: sqlite3.Connection) -> None:
    """The likes lists' hearts (library/stars) give it no more, not even to a better file; given again in the
    player, the like may take it back as before."""
    stars.sync(con, nd, "tracks")
    assert f"id:{S1}" in nd.starred("owner")
    client.post("/player/like", data={"song": FIRST, "on": "0"})
    taken = "SELECT taken_back FROM stars WHERE song_key = 'spotify:s1'"
    assert [r[0] for r in con.execute(taken)] == [1]
    assert stars.sync(con, nd, "tracks") == ""
    better = "Artist A/Artist A - First Song.flac"
    nd.ids[f"tracks/{better}"] = f"id:{better}"
    with con:
        con.execute("UPDATE songs SET file = ? WHERE key = 'spotify:s1'", (better,))
    stars.sync(con, nd, "tracks")
    assert not {f"id:{S1}", f"id:{better}"} & nd.starred("owner")
    rows = "SELECT file, taken_back FROM stars WHERE song_key = 'spotify:s1'"
    assert [tuple(r) for r in con.execute(rows)] == [(better, 1)]
    with con:
        con.execute("UPDATE files SET path = ? WHERE path = ?", (better, S1))
    client.post("/player/like", data={"song": FIRST, "on": "1"})
    assert [r[0] for r in con.execute(taken)] == [0] and f"id:{better}" in nd.starred("owner")
    with con:
        con.execute("DELETE FROM list_songs WHERE song_key = 'spotify:s1'")  # unliked on Spotify
    assert stars.sync(con, nd, "tracks") == "1 taken back"


def test_plays_are_told_now_and_once_heard(client: TestClient, nd: Navidrome, con: sqlite3.Connection) -> None:
    """Playing now at the start, the play once heard long enough (from when it began). A playlist played from moves
    up on Home: not a queue of the Library's."""
    now = client.post("/player/played", data={"song": FIRST, "state": "now", "list": "spotify:likes:1"})
    assert now.status_code == 204
    assert listening.send_due() == 1 and nd.calls == [("scrobble", "owner", f"id:{S1}", None)]
    client.post("/player/played", data={"song": FIRST, "state": "done", "list": "spotify:likes:1", "since": "120"})
    assert listening.send_due() == 1
    at = nd.calls[-1][3]
    assert abs(at - (time.time() - 120)) < 5
    client.post("/player/played", data={"song": SECOND, "state": "now", "list": "library:newest"})
    client.post("/player/played", data={"song": "spotify:s3", "state": "now", "list": "spotify:playlist:BBB222"})
    assert listening.send_due() == 1  # (s3 has no file: nothing to tell)
    played = [tuple(r) for r in con.execute("SELECT user_id, list_key FROM list_plays")]
    assert played == [(1, "spotify:likes:1")]


def test_a_play_navidrome_cannot_take_waits(client: TestClient, nd: Navidrome, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file Navidrome has not read: the play is tried again, playing now is not. A Navidrome that does not
    trust Echolot's header drops plays at once, with a word in the log."""
    monkeypatch.setattr(listening, "RETRY", 0)
    monkeypatch.setattr(listening, "UNREAD", 0)
    del nd.ids[f"tracks/{TUNE}"]
    client.post("/player/played", data={"song": TRANCE, "state": "now"})
    client.post("/player/played", data={"song": TRANCE, "state": "done", "since": "300"})
    assert listening.send_due() == 0 and len(listening._plays) == 1
    nd.ids[f"tracks/{TUNE}"] = f"id:{TUNE}"
    assert listening.send_due() == 1 and nd.calls == [("scrobble", "owner", f"id:{TUNE}", nd.calls[0][3])]
    nd.untrusted = True
    client.post("/player/played", data={"song": FIRST, "state": "done", "since": "300"})
    assert listening.send_due() == 0
    assert not listening._plays and any("ND_EXTAUTH_TRUSTEDSOURCES" in line for line in listening._said)


def test_the_library_tabs_of_hearts_and_plays(client: TestClient, nd: Navidrome) -> None:
    """Liked: the newest heart first. Recently played: the latest play first. Each plays as its queue, and its
    filter finds in it."""
    for i in (f"id:{TUNE}", f"id:{S1}"):
        nd.heart("owner", i, True)
    nd.plays["owner"] = {f"id:{S2}": (3, "2026-12-20T09:00:00Z"), f"id:{TUNE}": (1, "2026-12-20T11:00:00Z")}
    nd.ids["other/elsewhere.mp3"] = "id:elsewhere"  # (Navidrome's own, beside Echolot's library: left out)
    nd.heart("owner", "id:elsewhere", True)
    liked = client.get("/library", params={"tab": "liked"}, headers=HTML).text
    assert 'aria-current="page">Liked</a>' in liked and keys(liked) == [FIRST, TRANCE]
    assert 'data-player-list="library:liked"' in liked and 'data-shuffle="library:liked"' in liked
    played = client.get("/library", params={"tab": "played"}).text
    assert keys(played) == [TRANCE, SECOND]
    found = client.get("/library", params={"tab": "liked", "q": "trance"}, headers={"hx-target": "library-rows"})
    assert keys(found.text) == [TRANCE] and 'data-player-list="library:liked:trance"' in found.text
    got = queue(client, "library:liked", TRANCE)
    assert got["title"] == "Liked" and got["start"] == 1 and [s["key"] for s in got["songs"]] == [FIRST, TRANCE]
    assert all(s["liked"] for s in got["songs"])
    assert [s["key"] for s in queue(client, "library:played:artist")["songs"]] == [SECOND]


def test_without_hearts_or_plays_the_tabs_say_what_fills_them(client: TestClient, nd: Navidrome) -> None:
    assert "No liked songs yet" in client.get("/library", params={"tab": "liked"}).text
    assert "Nothing played yet" in client.get("/library", params={"tab": "played"}).text
    assert 'id="shelf-played"' not in client.get("/").text


def test_navidrome_away_leaves_pages_calm(client: TestClient, nd: Navidrome) -> None:
    """A word on the tabs, no shelf on Home, a queue that says so: no page waits long."""
    nd.down = True
    start = time.monotonic()
    for tab in ("liked", "played"):
        assert "Navidrome does not answer" in client.get("/library", params={"tab": tab}).text
    home = client.get("/").text
    assert 'id="shelf-played"' not in home and time.monotonic() - start < 5
    away = client.get("/player/queue", params={"list": "library:liked"})
    assert away.status_code == 503 and "Navidrome does not answer" in away.json()["detail"]
    assert "liked" not in queue(client, "spotify:likes:1")["songs"][0]


def test_home_shows_what_you_played_and_your_playlists_so(client: TestClient, nd: Navidrome) -> None:
    nd.plays["owner"] = {f"id:{S2}": (1, "2026-12-20T09:00:00Z"), f"id:{S1}": (2, "2026-12-20T10:00:00Z")}
    home = client.get("/").text
    shelf = home.split('id="shelf-played"')[1].split("</section>")[0]
    assert shelf.index(f'data-player-song="{FIRST}"') < shelf.index(f'data-player-song="{SECOND}"')
    assert 'data-player-list="library:played"' in shelf and 'href="/library?tab=played"' in shelf

    def mixes(html: str) -> list[str]:
        return [part.split('"')[0] for part in html.split('class="mix-link" href="/lists/')[1:]]

    before = mixes(home)
    client.post("/player/played", data={"song": TRANCE, "state": "now", "list": "soundcloud:someone/sets/trance"})
    after = mixes(client.get("/").text)
    assert after[0] == "soundcloud:someone/sets/trance" and sorted(after) == sorted(before)
    library = client.get("/library").text
    assert library.index("/lists/soundcloud:someone/sets/trance") < library.index("/lists/spotify:likes:1")


def test_the_player_has_a_heart_in_its_line_and_on_its_stage(client: TestClient) -> None:
    page = client.get("/").text
    hearts = page.count('data-player="like"')  # (the line's beside the names and at its end, the stage's)
    assert hearts == 3 and 'aria-label="Like"' in page


def test_kept_answers_are_renewed_behind_the_page(monkeypatch: pytest.MonkeyPatch, nd: Navidrome) -> None:
    """A fresh answer answers. An older one answers at once while a thread asks again. After a failure Navidrome
    is not asked again for a while, and the answer kept still answers."""
    asked: list[str] = []

    def ask(me, tracks: str, yours: str) -> listening.Heard:
        nd.check()
        asked.append(me.user)
        return [(f"{len(asked)}.mp3", "", "")]

    kept = listening.Kept(ask)
    me = nd.listener("http://navidrome.test", "owner")
    assert kept.get(me, "tracks", "", 2) == [("1.mp3", "", "")] and kept.get(me, "tracks", "", 2) == [("1.mp3", "", "")]
    kept.stale(me)
    assert kept.get(me, "tracks", "", 2) == [("1.mp3", "", "")]  # (the kept one, while asked again)
    answered(kept)
    assert kept.get(me, "tracks", "", 2) == [("2.mp3", "", "")] and len(asked) == 2
    nd.down = True
    kept.stale(me)
    kept.get(me, "tracks", "", 2)
    answered(kept)
    assert kept.get(me, "tracks", "", 2) == [("2.mp3", "", "")] and len(asked) == 2
    other = nd.listener("http://navidrome.test", "luca")
    assert kept.get(other, "tracks", "", 0.5) is None


def test_a_heart_given_while_navidrome_is_asked_is_kept(nd: Navidrome) -> None:
    """Navidrome's answer may be from before the heart: the heart goes into it."""
    me, started, go = nd.listener("http://navidrome.test", "owner"), threading.Event(), threading.Event()

    def slow(me, tracks: str, yours: str) -> listening.Heard:
        started.set()
        go.wait(3)
        return [("old.mp3", "", "id:old")]

    kept = listening.Kept(slow)
    assert kept.get(me, "tracks", "", 0) is None
    started.wait(3)
    kept.change(me, lambda hearts: [("new.mp3", "", "id:new"), *hearts])
    go.set()
    answered(kept)
    assert [file for file, _, _ in kept.get(me, "tracks", "", 0)] == ["new.mp3", "old.mp3"]


def test_a_files_song_is_found_where_navidrome_reads_the_library(nd: Navidrome) -> None:
    """Navidrome reads the folder above the library (tracks/...) or the library folder itself."""
    me = nd.listener("http://navidrome.test", "owner")
    assert listening.song(me, S1, "tracks")["id"] == f"id:{S1}"
    listening.forget()
    nd.ids = {S1: "id:root"}
    assert listening.song(me, S1, "tracks")["id"] == "id:root"
    assert listening.song(me, "../yours/x.mp3", "tracks") is None
