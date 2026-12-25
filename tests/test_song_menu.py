"""A song's menu (web/songmenu.py, static/songmenu.js): its ⋯ on every kind of song row, the player's entry it
queues, the user's own playlists it adds songs to (made there or in the Library, library/unreleased), and the
Artists view In your library (web/artists.py)."""

import datetime
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import unreleased
from echolot.web import create_app, stats

FIRST, SECOND, GONE = "spotify:s1", "spotify:s2", "spotify:s3"  # the small collection's: s3 has no file
JSON = {"accept": "application/json"}


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app, login: Callable[..., TestClient]) -> TestClient:
    return login(app)


def user_id(settings: Settings, name: str) -> int:
    con = db.connect(settings.db_path)
    try:
        return con.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()[0]
    finally:
        con.close()


def songs_of(settings: Settings, key: str) -> list[str]:
    con = db.connect(settings.db_path)
    try:
        sql = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
        return [r[0] for r in con.execute(sql, (key,))]
    finally:
        con.close()


def test_every_song_row_has_the_menu(client: TestClient) -> None:
    """The ⋯ of a playlist's rows, the Library's songs and Missing's rows opens the one menu of the page."""
    page = client.get("/lists/spotify:likes:1").text
    assert f'data-song-menu="{FIRST}" data-title="First Song" data-artist="Artist A" aria-haspopup="menu"' in page
    assert 'aria-controls="song-menu"' in page and 'song-more" hx-get=' not in page  # (not the song panel at once)
    menu = page.split('id="song-menu"')[1].split("</template>")[0]
    labels = ("Play next", "Add to queue", "Add to playlist", "Go to artist", "Like", "About this song", "New playlist")
    for label in labels:
        assert f"<span>{label}</span>" in menu or f"<span data-label>{label}</span>" in menu, label
    assert 'role="menu"' in page and "/static/songmenu.js" in page
    for act, key in (("next", "N"), ("queue", "A"), ("playlists", "P"), ("like", "H"), ("about", "I")):
        entry = menu.split(f'data-act="{act}"')[1].split("</button>")[0]
        assert f'aria-keyshortcuts="{key}"' in entry and f">{key}</kbd>" in entry, act  # (each says its letter key)
    whole = menu.split('data-part="list"')[1].split('data-part="playlists"')[0]  # a cover's, by right click
    assert whole.count("data-queue-list") == 2 and "data-shuffle" in whole
    assert "song-menu" in page.split('class="stage-now"')[1].split('class="stage-keys"')[0]  # the full player has it
    library = client.get("/library", params={"tab": "songs"}, headers={"hx-target": "library-rows"}).text
    assert f'data-song-menu="{FIRST}"' in library and f'data-song-menu="{SECOND}"' in library
    assert f'data-song-menu="{GONE}"' in client.get("/missing").text  # (no file: the menu leaves out what plays)


def test_the_queue_entry_of_a_song(client: TestClient) -> None:
    """Play next and Add to queue put a song's entry into the player's queue, as /player/queue gives it."""
    entry = client.get("/player/queue", params={"song": FIRST}).json()["songs"]
    assert [e["key"] for e in entry] == [FIRST] and entry[0]["title"] == "First Song" and entry[0]["v"]
    file = stats.FILE + "Artist A/Artist A - First Song.mp3"  # (Search's key of a library file)
    assert client.get("/player/queue", params={"song": file}).json()["songs"][0]["key"] == file
    assert client.get("/player/queue", params={"song": GONE}).status_code == 404  # (no file to play)


def test_what_the_menu_knows_of_a_song(client: TestClient, settings: Settings) -> None:
    """Its artists lead to their page where Echolot knows them, else to their page by name; the user's playlists
    say whether they have it."""
    facts = client.get("/songs/menu", params={"song": FIRST}).json()
    assert facts == {
        "artists": [{"name": "Artist A", "href": "/artists/named?name=Artist+A"}],
        "playlists": [],
        "album": "",
    }
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO artist_settings (artist, name) VALUES ('123', 'Artist A')")
    key = unreleased.create(con, 1, "Road trip")
    con.close()
    facts = client.get("/songs/menu", params={"song": FIRST}).json()
    assert facts["artists"] == [{"name": "Artist A", "href": "/artists/123"}]
    assert facts["playlists"] == [{"key": key, "title": "Road trip", "has": False}]
    assert client.get("/songs/menu", params={"song": "spotify:nope"}).status_code == 404


def test_adding_to_your_own_playlist(client: TestClient, settings: Settings) -> None:
    """New playlist with the song in it, then more songs; one on it already stays once, and says so."""
    made = client.post("/playlists/new", data={"name": "Road trip", "song": FIRST}, headers=JSON).json()
    key = made["key"]
    assert made["said"] == "Added to “Road trip”." and key.startswith("local:list:")
    again = client.post("/playlists/add", data={"list": key, "song": FIRST}).json()
    assert again == {"added": False, "said": "It is in “Road trip” already."}
    assert client.post("/playlists/add", data={"list": key, "song": SECOND}).json()["added"] is True
    assert client.post("/playlists/add", data={"list": key, "song": GONE}).json()["added"] is True  # (no file yet)
    assert songs_of(settings, key) == [FIRST, SECOND, GONE]
    assert client.get("/songs/menu", params={"song": SECOND}).json()["playlists"][0]["has"] is True
    page = client.get(f"/lists/{key}").text
    assert "Your playlist" in page and f'data-remove="{SECOND}"' in page and "data-alone title=" not in page
    assert "/song/edit?song=" not in page  # (a library song: its names are not the user's to edit)
    r = client.post(f"/unreleased/{key}/song", data={"song": SECOND, "to": "remove"}, follow_redirects=False)
    assert "ok=" in r.headers["location"] and songs_of(settings, key) == [FIRST, GONE]  # (on none of theirs now)
    library = client.get("/library").text
    assert "Road trip" in library and 'data-dialog="new-playlist"' in library and 'action="/playlists/new"' in library


def test_only_your_own_playlists_and_songs(app, client: TestClient, login: Callable[..., TestClient], settings) -> None:
    """A followed playlist or someone else's takes no song from the menu; a user adds songs with a library file
    and their own songs, an admin any."""
    assert client.post("/playlists/add", data={"list": "spotify:likes:1", "song": FIRST}).status_code == 403
    owners = client.post("/playlists/new", data={"name": "Mine", "song": FIRST}, headers=JSON).json()["key"]
    other = login(app, "newbie", admin=False)
    assert other.post("/playlists/add", data={"list": owners, "song": SECOND}).status_code == 403
    theirs = other.post("/playlists/new", data={"name": "Theirs"}, headers=JSON).json()["key"]
    assert other.post("/playlists/add", data={"list": theirs, "song": GONE}).status_code == 404  # (not theirs, no file)
    assert other.post("/playlists/add", data={"list": theirs, "song": FIRST}).json()["added"] is True  # (has a file)
    assert other.get("/songs/menu", params={"song": GONE}).status_code == 404
    assert songs_of(settings, owners) == [FIRST] and songs_of(settings, theirs) == [FIRST]
    assert client.post("/playlists/add", data={"list": owners, "song": GONE}).json()["added"] is True  # (an admin)


def test_anyone_keeps_their_own_playlists(app, login: Callable[..., TestClient], settings: Settings) -> None:
    """A user without rights makes, renames, orders and deletes playlists of their own; deleting an unreleased
    song needs the upload permission."""
    other = login(app, "newbie", admin=False)
    r = other.post("/playlists/new", data={"name": "  "}, follow_redirects=False)
    assert "error=A+playlist+needs+a+name." in r.headers["location"]
    r = other.post("/playlists/new", data={"name": "Gym"}, follow_redirects=False)
    key = r.headers["location"].split("?")[0].removeprefix("/lists/")
    assert r.status_code == 303 and key.startswith("local:list:") and "ok=" in r.headers["location"]
    page = other.get(f"/lists/{key}").text
    assert "No songs yet. Add any song with the ⋯ beside it." in page and "Upload unreleased" not in page
    assert 'data-dialog="rename-dialog"' in page and 'data-dialog="delete-dialog"' in page
    for song in (FIRST, SECOND):
        other.post("/playlists/add", data={"list": key, "song": song})
    page = other.get(f"/lists/{key}").text
    assert "data-drag" in page and f'data-remove="{FIRST}"' in page and "kept as uploaded" not in page
    assert other.post(f"/unreleased/{key}/order", data={"song": [SECOND, FIRST]}).status_code == 204
    assert songs_of(settings, key) == [SECOND, FIRST]
    r = other.post(f"/unreleased/{key}/rename", data={"name": "Gym 🏋️"}, follow_redirects=False)
    assert "ok=Renamed." in r.headers["location"]
    r = other.post(f"/unreleased/{key}/song", data={"song": FIRST, "to": unreleased.DROP}, follow_redirects=False)
    assert r.status_code == 403
    r = other.post(f"/unreleased/{key}/delete", data={"songs_to": ""}, follow_redirects=False)
    assert r.headers["location"].startswith("/library?ok=Playlist+deleted.") and songs_of(settings, key) == []


def follow(settings: Settings, uid: int, aid: str, name: str) -> None:
    """The user follows an artist (their list's source; Deezer's name in their settings)."""
    con = db.connect(settings.db_path)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with con:
        con.execute(
            "INSERT INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, added) "
            "VALUES (?, ?, 'artist', 0, ?, ?, 0, 1, 50, ?)",
            (uid, f"artist:deezer:{aid}", f"https://www.deezer.com/artist/{aid}", name, now),
        )
        con.execute("INSERT INTO artist_settings (artist, name) VALUES (?, ?)", (aid, name))
    con.close()


def test_artists_in_your_library(client: TestClient, app, login: Callable[..., TestClient], settings: Settings) -> None:
    """Every artist of the user's songs that have a file, the most songs first, followed ones marked, each to
    their page where Echolot knows them (else their page by name); narrowed by name; a user's own songs only."""
    follow(settings, 1, "123", "Artist A")
    page = client.get("/artists", params={"view": "library"}).text
    names = [part.split(">")[1].split("<")[0] for part in page.split('<td class="artist-name"><a href="')[1:]]
    assert names == ["Artist A", "Artist B", "Uploader"]  # (one song each: by name)
    assert '<a href="/artists/123">Artist A</a>' in page and "Following</span>" in page
    assert '<a href="/artists/named?name=Uploader">Uploader</a>' in page
    assert 'aria-current="page">In your library</a>' in page and '<span class="count">3</span>' in page
    rows = client.get("/artists", params={"view": "library", "q": "upl"}, headers={"hx-target": "artist-rows"}).text
    assert "Uploader" in rows and "Artist A" not in rows and "<html" not in rows
    none = client.get("/artists", params={"view": "library", "q": "zzz"}).text
    assert "No artist of your songs matches “zzz”." in none
    other = login(app, "newbie", admin=False).get("/artists", params={"view": "library"}).text
    assert "No artists yet" in other and "artist-name" not in other  # (follows nothing: no songs)


def test_the_artists_page_has_one_field(client: TestClient) -> None:
    """Like Search, the Artists page shows its own field in place of the search field of the other pages."""
    for params in ({}, {"view": "library"}):
        page = client.get("/artists", params=params).text
        assert "data-quick>" not in page and 'role="combobox"' not in page and page.count(" data-page-field") == 1
    assert 'placeholder="Find an artist, or paste a link to them"' in client.get("/artists").text


def test_nobody_takes_someone_elses_unreleased_song(app, login: Callable[..., TestClient], settings) -> None:
    """An unreleased song stays on its owner's playlists: another user cannot add it (and so cannot delete or edit
    it through a playlist of theirs), its owner can put it on a second playlist."""
    owner, other = login(app, "felix", admin=False), login(app, "newbie", admin=False)
    first = owner.post("/playlists/new", data={"name": "Demos"}, headers=JSON).json()["key"]
    con = db.connect(settings.db_path)
    with con:
        song = "INSERT INTO songs (key, service, artist, title, file) VALUES ('local:demo', 'local', ?, ?, ?)"
        con.execute(song, ("Felix", "Demo", "Unreleased/Felix - Demo.mp3"))
        on = "INSERT INTO list_songs (list_key, position, song_key, added) VALUES (?, 0, 'local:demo', '')"
        con.execute(on, (first,))
    con.close()
    theirs = other.post("/playlists/new", data={"name": "Theirs"}, headers=JSON).json()["key"]
    r = other.post("/playlists/add", data={"list": theirs, "song": "local:demo"})
    assert r.status_code == 403 and "belongs to someone else" in r.text
    assert other.post("/playlists/new", data={"name": "Grab", "song": "local:demo"}, headers=JSON).status_code == 403
    with pytest.raises(unreleased.Refused):
        con = db.connect(settings.db_path)
        try:
            unreleased.add_to(con, user_id(settings, "newbie"), theirs, "local:demo")
        finally:
            con.close()
    second = owner.post("/playlists/new", data={"name": "More"}, headers=JSON).json()["key"]
    assert owner.post("/playlists/add", data={"list": second, "song": "local:demo"}).json()["added"] is True
    assert songs_of(settings, theirs) == [] and songs_of(settings, second) == ["local:demo"]


def test_a_long_own_playlist_pages_and_takes_out_one_row(app, login: Callable[..., TestClient], settings) -> None:
    """An own playlist longer than a page loads in pages without drag handles; taking a song out moves only the
    rows after it up, the numbers stay without gaps."""
    from echolot.web import playlist

    owner = login(app, "felix", admin=False)
    key = owner.post("/playlists/new", data={"name": "Long"}, headers=JSON).json()["key"]
    con = db.connect(settings.db_path)
    keys = [f"spotify:x{n}" for n in range(playlist.DRAGGED + 5)]
    with con:
        song = "INSERT INTO songs (key, service, artist, title, file) VALUES (?, 'spotify', 'A', ?, ?)"
        con.executemany(song, [(k, k, f"A/A - {k}.mp3") for k in keys])
        on = "INSERT INTO list_songs (list_key, position, song_key, added) VALUES (?, ?, ?, '')"
        con.executemany(on, [(key, n, k) for n, k in enumerate(keys)])
    page = owner.get(f"/lists/{key}").text
    assert 'drag-handle" data-drag' not in page and f"from={playlist.ROWS}" in page
    unreleased.remove(con, user_id(settings, "felix"), key, keys[1])
    rows = con.execute("SELECT position, song_key FROM list_songs WHERE list_key = ? ORDER BY position", (key,))
    assert [tuple(r) for r in rows][:3] == [(0, keys[0]), (1, keys[2]), (2, keys[3])]
    assert con.execute("SELECT max(position) FROM list_songs WHERE list_key = ?", (key,)).fetchone()[0] == len(keys) - 2
    con.close()
