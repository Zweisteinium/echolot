"""An artist is no playlist: all their songs have a page (web/artist_songs), what following them holds back is on
their page, and no place shows their list as a playlist or leads to it."""

import json
import sqlite3
from collections.abc import Callable

import pytest
from conftest import OWNER
from fastapi import FastAPI
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import artists, combined, exports, playlists, recording
from echolot.services import deezer
from echolot.settings import sources
from echolot.web import cache, create_app, kept, stats

AID, KEY, NAME = "77", "artist:deezer:77", "Artist A"
SONGS = {"deezer:1": "Not Here Yet", "deezer:2": "Held (Live)", "deezer:3": "Unsure"}
HTMX = {"HX-Request": "true"}


@pytest.fixture
def con(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    """The owner follows Artist A: their First Song came in, one is missing, one waits, one is left out."""
    monkeypatch.setattr(deezer, "albums", lambda aid: [])
    about = {"id": AID, "name": NAME, "picture": None, "fans": 1, "releases": 0, "url": deezer.artist_url(AID)}
    monkeypatch.setattr(deezer, "artist", lambda aid: about)
    kept.clear()
    con = db.connect(settings.db_path)
    sources.add_list(con, OWNER, deezer.artist_url(AID), NAME)
    sources.sync_table(con)
    song = "INSERT INTO songs (key, service, artist, artists, title, length) VALUES (?, 'deezer', ?, ?, ?, 200)"
    with con:
        con.execute("INSERT INTO artist_settings (artist, name) VALUES (?, ?)", (AID, NAME))
        con.execute("UPDATE lists SET fetched = 1 WHERE key = ?", (KEY,))
        con.executemany(song, [(key, NAME, json.dumps([NAME]), title) for key, title in SONGS.items()])
        listed = [(KEY, 0, "deezer:1"), (KEY, 1, "spotify:s1")]
        con.executemany("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, ?, ?)", listed)
        held = [(KEY, 2, "deezer:2", "skip"), (KEY, 3, "deezer:3", "doubt")]
        con.executemany("INSERT INTO list_held (list_key, position, song_key, why) VALUES (?, ?, ?, ?)", held)
    cache.clear()
    yield con
    con.close()


@pytest.fixture
def app(settings: Settings, con: sqlite3.Connection) -> FastAPI:
    return create_app(settings)


def test_all_songs_of_an_artist(app: FastAPI, con: sqlite3.Connection, login: Callable[..., TestClient]) -> None:
    """The library's first, whichever playlist brought them, then the missing; one credited otherwise that following
    them brought in is theirs too."""
    client = login(app)
    page = client.get(f"/artists/{AID}/songs").text
    assert page.index("First Song") < page.index("Not Here Yet") and "Held (Live)" not in page
    assert "<span>2 songs ·</span>" in page and "<span>1 in your library ·</span>" in page and "1 to get</a>" in page
    assert f'data-player-list="{stats.BY}{NAME}"' in page and "data-export-open" in page and "data-shuffle" in page
    only = client.get(f"/artists/{AID}/songs", params={"show": "missing"}, headers={"hx-target": "list-rows"}).text
    assert "Not Here Yet" in only and "First Song" not in only and "<html" not in only
    assert "First Song" in client.get(f"/artists/{AID}/songs", params={"q": "first"}).text
    with con:
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, 9, 'spotify:s2')", (KEY,))
    cache.clear()
    assert "Second Song" in client.get(f"/artists/{AID}/songs").text
    queue = client.get("/player/queue", params={"list": stats.BY + NAME}).json()
    assert [s["title"] for s in queue["songs"]] == ["First Song", "Second Song (Original Mix)"]


def test_an_artist_known_by_name(app: FastAPI, login: Callable[..., TestClient]) -> None:
    client = login(app)
    assert 'href="/artists/named/songs?name=Artist+B"' in client.get("/artists/named", params={"name": "Artist B"}).text
    page = client.get("/artists/named/songs", params={"name": "Artist B"}).text
    assert "Second Song" in page and "First Song" not in page and 'href="/artists/named?name=Artist+B"' in page
    r = client.get("/artists/named/songs", params={"name": NAME, "show": "lossy"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/artists/{AID}/songs?show=lossy"
    assert client.get("/artists/named/songs", params={"name": "Nobody"}).status_code == 404


def test_old_addresses_lead_to_the_artist(app: FastAPI, login: Callable[..., TestClient]) -> None:
    client = login(app)
    for query, to in {"": "", "?q=x": "", "?left=all": "?left=all"}.items():
        r = client.get(f"/lists/{KEY}{query}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/artists/{AID}{to}"


def test_what_is_held_back_is_on_their_page(
    app: FastAPI, con: sqlite3.Connection, login: Callable[..., TestClient]
) -> None:
    client = login(app)
    page = client.get(f"/artists/{AID}").text
    assert 'id="held-dialog"' in page and "Held (Live)" in page and "Unsure" in page and "1 waits for you" in page
    assert "Songs that come in" not in page and f'href="/artists/{AID}/songs"' in page
    assert 'id="held-dialog"' not in login(app, "timon", admin=False).get(f"/artists/{AID}").text
    r = client.post("/held/choose", data={"key": KEY, "choice": "keep", "song": "deezer:3"}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/artists/{AID}?ok=") and r.headers["location"].endswith("#held")
    with con:
        con.execute("DELETE FROM list_held")
    assert "held-dialog" not in client.get(f"/artists/{AID}").text


def test_a_song_only_following_them_brought_in_can_go(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """Not one a playlist has too: it would be back with the next look."""
    client = login(app)
    page = client.get(f"/artists/{AID}/songs").text
    assert "Leave Artist A – Not Here Yet out of your library" in page and "First Song out of your" not in page
    client.post("/held/choose", data={"key": KEY, "choice": "out", "song": "deezer:1"}, headers=HTMX)
    assert "Not Here Yet" not in client.get(f"/artists/{AID}/songs").text


def test_no_place_shows_them_as_a_playlist(app: FastAPI, login: Callable[..., TestClient]) -> None:
    client = login(app)
    for path in ("/", "/library", "/quality", "/missing", "/artists", f"/artists/{AID}", "/changes", "/discogs"):
        page = client.get(path).text
        assert f"/lists/{KEY}" not in page and f'value="{KEY}"' not in page.split('id="card-')[0].split("lp-hero")[0], (
            path
        )
    assert 'name="grp" value="artist"' not in client.get("/library").text
    assert "From following Artist A" in client.get("/missing").text
    song = client.get("/song", params={"key": "deezer:1"}, headers=HTMX).text
    assert f'From following</span> <a href="/artists/{AID}">Artist A</a>' in song and "None of yours" not in song
    song = client.get("/song", params={"key": "spotify:s1"}, headers=HTMX).text
    assert "Liked Songs" in song and "From following" not in song


def test_a_combined_playlist_with_an_artist(
    app: FastAPI, con: sqlite3.Connection, login: Callable[..., TestClient]
) -> None:
    client = login(app)
    assert f'value="{KEY}"' in client.get("/playlists/combine").text
    made = combined.save(con, OWNER, "Both", [KEY, "spotify:playlist:BBB222"], "blocks", False, "")
    page = client.get(f"/lists/{made}").text
    assert f'class="lp-part" href="/artists/{AID}"' in page and "Not Here Yet" in page


def test_another_user_sees_the_songs_that_are_here(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """All of the library plays for everyone, only what is missing is each one's own."""
    login(app)
    other = login(app, "timon", admin=False)
    page = other.get(f"/artists/{AID}/songs").text
    assert "First Song" in page and "Not Here Yet" not in page
    assert other.get("/artists/named/songs", params={"name": "Artist B"}).status_code == 200
    key = stats.BY + NAME
    queue = other.get("/player/queue", params={"list": key}).json()["songs"]
    assert [s["key"] for s in queue] == ["file:Artist A/Artist A - First Song.mp3"]
    assert other.get("/player/audio", params={"song": queue[0]["key"]}).status_code == 200
    assert "<b>1 song</b>" in other.get("/exports/estimate", params={"key": key}).text
    assert other.get("/recordings/new", params={"list": key}).status_code in (403, 404)
    assert other.post("/held/choose", data={"key": KEY, "choice": "out", "song": "deezer:1"}).status_code == 404


def test_all_their_songs_as_a_zip(app: FastAPI, con: sqlite3.Connection, login: Callable[..., TestClient]) -> None:
    """The songs are chosen when asked for: the job knows no artist's songs of a user."""
    client, key = login(app), stats.BY + NAME
    assert "<b>1 song</b>" in client.get("/exports/estimate", params={"key": key}).text
    r = client.post("/exports", data={"key": key, "format": "original"}, follow_redirects=False)
    assert r.headers["location"].startswith("/artists/named/songs?name=Artist+A&ok=")
    row = con.execute("SELECT * FROM exports").fetchone()
    assert (row["title"], [e.song for e in exports._entries(row["plan"])]) == (NAME, ["spotify:s1"])
    assert "Waits for its turn" in client.get(f"/artists/{AID}/songs").text


def test_all_their_songs_to_record(app: FastAPI, con: sqlite3.Connection, login: Callable[..., TestClient]) -> None:
    client, key = login(app), stats.BY + NAME
    assert [t.key for t in recording.candidates(con, OWNER, key)] == ["spotify:s1"]
    assert recording._title(con, key, "lossless").startswith(f"{NAME} · ")
    assert client.get("/recordings/new", params={"list": key}).status_code == 200
    assert 'aria-label="Record"' in client.get(f"/artists/{AID}/songs").text


def test_no_navidrome_playlist_of_an_artist(con: sqlite3.Connection, settings: Settings) -> None:
    """Nothing switches one on, and the file of an old one goes with the next look, even if it was the only one."""
    sources.set_playlist(con, OWNER, KEY, True)
    config = sources.as_config(con, OWNER)
    config["artists"] = [{"url": deezer.artist_url(AID), "title": NAME, "playlist": True}]  # an old echolot.yml
    sources.replace(con, config, OWNER)
    sources.sync_table(con)
    assert con.execute("SELECT playlist FROM sources WHERE key = ?", (KEY,)).fetchone()[0] == 0
    assert con.execute("SELECT playlist FROM lists WHERE key = ?", (KEY,)).fetchone()[0] == 0
    folder = settings.library_dir.parent / "playlists"
    old = ["owner/artist-77.m3u", "owner/artist-77.jpg", "owner/spotify-AAA111.m3u"]
    for others in (True, False):  # then without any Navidrome playlist
        (folder / "owner").mkdir(parents=True, exist_ok=True)
        for name in old:
            (folder / name).write_text("old")
        with con:
            db.set_meta(con, "playlist_files", json.dumps(old))
            con.execute("UPDATE sources SET playlist = ? WHERE service != ?", (int(others), artists.SERVICE))
        playlists.write(con, folder)
        left = json.loads(db.get_meta(con, "playlist_files"))
        assert not list(folder.glob("owner/artist-*")) and (folder / old[2]).is_file() and old[2] in left
        assert old[0] in json.loads(db.get_meta(con, "playlists_gone"))
