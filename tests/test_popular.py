"""An artist's songs, the most popular first (Deezer) or the user's most played (Navidrome): the order, their page
and its queues."""

import json
import sqlite3
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import listening
from echolot.services import deezer, navidrome
from echolot.web import cache, create_app, kept, popular

AID, NAME = "777", "Artist A"
TITLES = ["Alpha", "Bravo", "Charlie", "Delta"]


def songs(*titles: str) -> list[dict]:
    return [{"title": t, "file": f"{n}.flac"} for n, t in enumerate(titles)]


def names(rows: list[dict]) -> list[str]:
    return [s["title"] for s in rows]


def test_the_popular_come_first_each_title_once() -> None:
    mine = songs("Rare", "Hit (Extended Mix)", "Second", "Hit", "Second (Live)", "Often")
    plays = {"5.flac": 9, "3.flac": 2, "1.flac": 1}
    found, known = popular.ranked(mine, ["Hit (Radio Edit)", "Hit", "Elsewhere", "Second (feat. A Guest)"], plays)
    assert known == 2 and names(found) == ["Hit", "Second", "Often", "Hit (Extended Mix)", "Rare", "Second (Live)"]
    assert names(popular.most_played(found, plays))[:4] == ["Often", "Hit", "Hit (Extended Mix)", "Second"]


def test_without_an_answer_they_stay_as_they_came() -> None:
    mine = songs("B", "A", "C")
    assert popular.ranked(mine, [], {}) == (mine, 0)


PLAYS = {"Delta": 5, "Alpha": 2, "Bravo": 1}


class Listener:
    """Navidrome, where the user played Delta 5 times, Alpha twice and Bravo once."""

    def __init__(self, url: str, user: str, timeout: float = 4) -> None:
        self.url, self.user = url, user

    def songs(self, **query: str | int) -> list[dict]:
        rows = [{"id": t, "path": f"tracks/{t}.flac", "playCount": n} for t, n in PLAYS.items()]
        return rows if query.get("_sort") == "play_count" else []


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch):
    about = {"id": AID, "name": NAME, "picture": None, "fans": 1, "releases": 0, "url": deezer.artist_url(AID)}
    monkeypatch.setattr(deezer, "artist", lambda aid: about)
    monkeypatch.setattr(deezer, "albums", lambda aid: [])
    monkeypatch.setattr(deezer, "top", lambda aid: [{"title": "Charlie"}, {"title": "Bravo"}])
    monkeypatch.setattr(navidrome, "Listener", Listener)
    con: sqlite3.Connection = db.connect(settings.db_path)
    file = "INSERT INTO files (path, size, mtime, duration, kbps, quality) VALUES (?, 1, 1, 200, 900, 'lossless')"
    song = (
        "INSERT INTO songs (key, service, artist, artists, title, length, file) VALUES (?, 'spotify', ?, ?, ?, 200, ?)"
    )
    with con:
        for n, t in enumerate(TITLES, 50):
            path, key = f"{t}.flac", f"spotify:{t}"
            con.execute(file, (path,))
            con.execute(song, (key, NAME, json.dumps([NAME]), t, path))
            con.execute(
                "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', ?, ?)", (n, key)
            )
    con.close()
    cache.clear()
    kept.clear()
    listening.forget()
    yield login(create_app(settings))
    kept.clear()
    listening.forget()


def shown(page: str, body: str) -> list[str]:
    part = page.split(f'<tbody id="{body}">')[1].split("</tbody>")[0]
    return [x.split('data-player-song="spotify:')[1].split('"')[0] for x in part.split('class="row-title"')[1:]]


def queued(client: TestClient, key: str) -> list[str]:
    return names(client.get("/player/queue", params={"list": key}).json()["songs"])


def test_the_page_and_its_queues_share_their_orders(client: TestClient) -> None:
    page = client.get(f"/artists/{AID}").text
    popular_first = shown(page, "artist-songs")
    assert popular_first[:4] == ["Charlie", "Bravo", "Delta", "Alpha"]
    assert shown(page, "artist-played") == ["Delta", "Alpha", "Bravo"]
    assert queued(client, f"popular:{AID}:{NAME}")[:4] == popular_first[:4]
    assert queued(client, f"played:{AID}:{NAME}")[:4] == ["Delta", "Alpha", "Bravo", "Charlie"]
    assert client.get("/player/queue", params={"list": "popular::Nobody"}).status_code == 404


def test_deezer_away_shows_the_most_played_alone(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def away(aid: str) -> list:
        raise deezer.DeezerError("away")

    monkeypatch.setattr(deezer, "top", away)
    page = client.get(f"/artists/{AID}").text
    assert shown(page, "artist-songs")[:3] == ["Delta", "Alpha", "Bravo"] and "artist-played" not in page
