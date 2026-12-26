"""The library as albums (library/albums, web/albums, the Library's Albums tab): which songs are one album, which
release on Deezer it surely is, and getting the songs it lacks."""

import json
import re
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import albums, covers
from echolot.services import catalogs, deezer
from echolot.web import create_app, kept, stats, wishes


def song(file: str, **facts) -> dict:
    names = facts.pop("names", ["The Boats"])
    row = {"file": file, "key": file, "artist": ", ".join(names), "names": names, "title": file, "length": 200}
    row |= {"album": "Harbour", "album_artist": None, "album_id": None, "released": "2019", "track": None}
    return row | {"tracks": None, "disc": None, "image": None, "added": ""} | facts


def test_songs_of_one_album_meet() -> None:
    """By the release's id, a guest on a song or not, and with the files of a music folder tagged as it."""
    found = albums.grouped(
        [
            song("b", album_id="x1", track=2, tracks=6),
            song("a", album_id="x1", track=1, tracks=6, names=["The Boats", "Guest"], added="2026-02"),
            song("../m/Boats/Harbour/3.mp3", album_artist="the boats", track=3),
            song("c", album="Other", album_id="x2", tracks=1),
            song("d", album=""),
        ]
    )
    assert [(a["title"], a["artist"], a["have"], a["total"], a["album"]) for a in found] == [
        ("Harbour", "The Boats", 3, 6, True),
        ("Other", "The Boats", 1, 1, False),
    ]
    assert [s["file"] for s in found[0]["songs"]] == ["a", "b", "../m/Boats/Harbour/3.mp3"]
    assert not found[0]["whole"] and found[1]["whole"]


def test_a_compilation_is_one_album_in_its_folder() -> None:
    """Without an album artist: the folder's songs, its discs as one. Two compilations of one name stay two."""
    names = [["A"], ["B"], ["C"], ["D"], ["E"], ["F"]]
    songs = [
        song(f"../m/Hits/CD{1 + n // 3}/{n}.mp3", album="Hits", names=by, track=n + 1) for n, by in enumerate(names)
    ]
    songs += [song(f"../m/Hits 2/{n}.mp3", album="Hits", names=by, track=n + 1) for n, by in enumerate(names)]
    found = albums.grouped(songs)
    assert [(a["artist"], a["have"]) for a in found] == [(albums.VARIOUS, 6)] * 2
    assert len({a["id"] for a in found}) == 2


TRACKS = [("First Song", 200), ("Second Song", 210), ("Third", 220), ("Fourth", 230), ("Fifth", 240)]


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient], monkeypatch) -> TestClient:
    """Two songs of the library are on Harbour, which has five songs on Deezer (and a namesake there)."""
    con = db.connect(settings.db_path)
    with con:
        for n, key in enumerate(("spotify:s1", "spotify:s2"), 1):
            facts = (key, "al1", "Harbour", "2019-05-01", n, 5, 1, "https://x/a.jpg", "isrc", "2026-01-01")
            columns = "song_key, album_id, album, released, track, tracks, disc, image, how, checked"
            con.execute(
                f"INSERT OR REPLACE INTO song_releases ({columns}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", facts
            )
        artist, length = con.execute("SELECT artist, length FROM songs WHERE key = 'spotify:s1'").fetchone()
        second = con.execute("SELECT artist, title, length FROM songs WHERE key = 'spotify:s2'").fetchone()
        titles = [("First Song", length), (second["title"], second["length"]), *TRACKS[2:]]
    con.close()

    def release_songs(rid: str) -> list[dict]:
        named = [("Something else", 100)] * 5 if rid == "9" else titles  # (9: the namesake)
        by = {"artist": artist, "artist_id": "7", "readable": True, "disc": 1}
        return [
            by | {"id": f"{rid}{n}", "title": t, "length": s, "isrc": None, "position": n}
            for n, (t, s) in enumerate(named, 1)
        ]

    about = {
        "title": "Harbour",
        "kind": "album",
        "released": "2019-05-01",
        "upc": None,
        "artist": artist,
        "artist_id": "7",
    }
    found = {rid: about | {"id": rid, "tracks": 5, "cover": "https://e-cdn/250x250-0.jpg"} for rid in ("9", "8")}
    monkeypatch.setattr(deezer, "search_albums", lambda q, limit=25: list(found.values()))
    monkeypatch.setattr(deezer, "album", lambda rid: found[rid])
    monkeypatch.setattr(deezer, "release_songs", release_songs)
    monkeypatch.setattr(catalogs, "track", lambda tid: {})
    kept.clear()
    return login(create_app(settings))


def test_the_albums_tab_and_an_albums_page(client: TestClient, settings: Settings, login) -> None:
    con = db.connect(settings.db_path)
    album = next(a for a in stats.albums(con, 1) if a["title"] == "Harbour")
    tab = client.get("/library?tab=albums").text
    assert f'href="/albums/{album["id"]}"' in tab and "2 of 5 songs" in tab
    assert "No album matches" in client.get("/library?tab=albums&q=nowhere").text
    page = client.get(f"/albums/{album['id']}").text
    assert len(re.findall(r'class="row-cover" aria-hidden="true"><svg.*?</svg><img src="[^"]', page)) == 2
    assert "2 of 5 songs here" in page and f'hx-get="/albums/{album["id"]}/songs" hx-trigger="load"' in page
    queue = client.get("/player/queue", params={"list": f"album:{album['id']}"}).json()
    assert [s["key"] for s in queue["songs"]] == ["spotify:s1", "spotify:s2"] and queue["title"] == "Harbour"
    assert (
        client.get("/albums/of?song=spotify:s1", follow_redirects=False).headers["location"] == f"/albums/{album['id']}"
    )
    assert client.get("/songs/menu?song=spotify:s1").json()["album"] == f"/albums/{album['id']}"
    assert "Harbour" in client.get("/search/quick?q=harb").text
    assert client.get("/albums/nothing").status_code == 404
    other = login(client.app, "timon", admin=False)  # (on none of their lists: its files play all the same)
    queue = other.get("/player/queue", params={"list": f"album:{album['id']}"}).json()["songs"]
    assert len(queue) == 2 and all(s["key"].startswith("file:") for s in queue)
    assert all(stats.playable(con, s["key"], 99) for s in queue)
    assert f"/albums/{album['id']}" in other.get("/search/quick?q=harb").text
    con.close()


def test_the_whole_album_is_got_with_one_click(client: TestClient, settings: Settings) -> None:
    """The release with the album's songs, not its namesake. Its missing songs are downloaded and keep its name, cover
    and track."""
    con = db.connect(settings.db_path)
    key = next(a["id"] for a in stats.albums(con, 1) if a["title"] == "Harbour")
    songs = client.get(f"/albums/{key}/songs").text
    assert (
        songs.count('class="row-cover"') == songs.count('referrerpolicy="no-referrer" onerror') == 5
    )  # (missing ones too)
    assert "3 songs missing." in songs and "Get the 3 songs" in songs and "Something else" not in songs
    got = client.post(f"/albums/{key}/get", headers={"hx-request": "true"}).text
    assert "missing." not in got and "Third" in got
    wanted = [
        json.loads(d)
        for (d,) in con.execute("SELECT data FROM discover_songs s JOIN discover_likes l ON l.song_id = s.id")
    ]
    assert sorted((d["title"], d["release"]["track"]) for d in wanted) == [("Fifth", 5), ("Fourth", 4), ("Third", 3)]
    assert {r[0] for r in con.execute("SELECT hearted FROM discover_likes")} == {0}
    row = con.execute("SELECT * FROM songs WHERE title = 'Third' AND service = 'discover'").fetchone()
    finder = covers.Covers.__new__(covers.Covers)
    finder.con = con
    own = finder.chosen(row)
    assert own and (own["album"], own["track"], own["tracks"], own["how"]) == ("Harbour", 3, 5, "chosen")
    assert own["image"].endswith("/1000x1000-0.jpg")
    con.close()


def test_no_release_is_guessed(client: TestClient, settings: Settings, monkeypatch) -> None:
    con = db.connect(settings.db_path)
    key = next(a["id"] for a in stats.albums(con, 1) if a["title"] == "Harbour")
    con.close()
    only = [deezer.album("9")]
    monkeypatch.setattr(deezer, "search_albums", lambda q, limit=25: only)
    kept.clear()
    assert "Deezer has no release that is surely this album." in client.get(f"/albums/{key}/songs").text
    assert client.post(f"/albums/{key}/get").status_code == 409


def test_wishes_keep_the_release(settings: Settings) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO discover_songs VALUES ('ex-1', '{\"title\": \"A\"}', 't')")
        wishes.of_release(
            con, "ex-1", {"id": "8", "title": "Harbour", "released": None, "cover": "c"}, {"position": 2}, 5
        )
    assert wishes.song(con, "ex-1")["release"]["tracks"] == 5
    con.close()
