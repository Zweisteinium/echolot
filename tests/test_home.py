"""Home and Library (web/home.py): Home's shelves, the Library's playlists and songs with their queue, the
Quality page they moved the figures to, each for the user's own songs or everyone's."""

import json
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.library import catalog
from echolot.settings import auth, sources
from echolot.web import create_app, home, stats

HTML = {"accept": "text/html"}
FIRST, SECOND, TRANCE = "spotify:s1", "spotify:s2", "soundcloud:1001"  # the small collection's songs with a file


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def client(app, login: Callable[..., TestClient]) -> TestClient:
    return login(app)


def rows(html: str) -> list[str]:
    """The songs of the Library's rows, in order."""
    return [part.split('"')[0] for part in html.split('class="row-title" data-player-list="')[1:]]


def keys(html: str) -> list[str]:
    return [part.split('data-player-song="')[1].split('"')[0] for part in html.split('class="row-title"')[1:]]


def test_home_shows_your_playlists_what_came_in_and_what_waits(client: TestClient, settings: Settings) -> None:
    page = client.get("/").text
    assert "<title>Home · Echolot</title>" in page and 'id="greeting" data-name="owner"' in page
    assert 'class="mix-link" href="/lists/spotify:likes:1"' in page  # Your playlists
    assert 'data-player-list="spotify:likes:1"' in page and 'data-player-list="spotify:playlist:BBB222"' not in page
    added = page.split('id="shelf-added"')[1].split("</section>")[0]  # Recently added: First Song came in first
    assert added.index(f'data-player-song="{FIRST}"') < added.index(f'data-player-song="{SECOND}"')
    assert 'data-player-list="library:newest"' in added and 'href="/library?tab=songs&amp;sort=newest"' in added
    assert "New from your artists" not in page  # (no artist followed)
    needs = page.split('id="shelf-needs"')[1].split("</section>")[0]
    missing = stats.missing(db.connect(settings.db_path), uid=1)
    assert f'<div class="label">Missing</div><div class="value">{len(missing)}</div>' in needs  # as the sidebar's
    assert f'title="Missing: {len(missing)}"' in page
    assert '<a class="kpi" href="/quality"><div class="label">FLAC</div>' in needs
    assert "nothing waits for you" not in needs


def test_home_for_someone_new(app, login: Callable[..., TestClient]) -> None:
    """No playlist yet: the library's songs to play, what brings in their own, and nothing waits for them."""
    page = login(app, "newbie", admin=False).get("/").text
    assert "3 songs to play" in page and 'href="/sync"' in page and 'href="/library?tab=songs">' in page
    assert "Recently added" not in page and "Needs you" not in page
    library = login(app, "newbie", admin=False).get("/library").text  # (it opens where something is)
    assert "First Song" in library and "0 playlists · 3 songs" in library  # (every song is everyone's)
    assert "No playlists yet" in login(app, "newbie", admin=False).get("/library?tab=playlists").text


def test_home_with_an_empty_library(app, settings: Settings, login: Callable[..., TestClient]) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET file = NULL")
        con.execute("DELETE FROM files")
    con.close()
    me = login(app, "newbie", admin=False)
    assert "Nothing here yet" in me.get("/").text and "No playlists yet" in me.get("/library").text


def test_home_before_the_first_song(app, bare_settings: Settings, login: Callable[..., TestClient]) -> None:
    """A playlist synced and nothing in yet: songs are on their way, not "all done"."""
    me = login(app, "newbie", admin=False)
    con = db.connect(bare_settings.db_path)
    uid = con.execute("SELECT id FROM users WHERE name = 'newbie'").fetchone()[0]
    sources.add_list(con, uid, "https://www.deezer.com/playlist/1", "New")
    sources.sync_table(con)
    con.close()
    page = me.get("/").text
    assert "The first songs are on their way" in page and "nothing waits for you" not in page


def test_new_from_your_artists(client: TestClient, settings: Settings) -> None:
    """A followed artist's recent release whose song their list takes: it plays from the artist's list when it
    has a file, else it leads to the artist's page. An old release, or one their list does not take, is left out."""
    con = db.connect(settings.db_path)
    key, recent = "artist:deezer:42", str(date.today() - timedelta(days=3))
    release = "INSERT INTO artist_releases (artist, release, title, kind, released, songs) VALUES (?, ?, ?, ?, ?, ?)"
    song = "INSERT INTO songs (key, service, artist, title, file) SELECT 'deezer:7', 'deezer', artist, 'New One', file"
    artist = "INSERT INTO lists (key, service, title, url, position) VALUES (?, 'artist', 'Artist A', '', 9)"
    with con:
        con.execute(artist, (key,))
        con.execute(f"{song} FROM songs WHERE key = ?", (FIRST,))
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, 0, 'deezer:7')", (key,))
        con.execute(release, ("42", "100", "New One", "single", recent, json.dumps([{"id": "7"}])))
        con.execute(release, ("42", "101", "Old One", "single", "2020-01-01", json.dumps([{"id": "7"}])))
        con.execute(release, ("42", "102", "Not Taken", "single", recent, json.dumps([{"id": "8"}])))
    sources.add_list(con, 1, "https://www.deezer.com/artist/42")
    con.close()
    page = client.get("/").text
    news = page.split('id="shelf-news"')[1].split("</section>")[0]
    assert "New One" in news and "Old One" not in news and "Not Taken" not in news
    assert f'data-player-list="{key}" data-player-song="deezer:7"' in news
    with db.connect(settings.db_path) as con:
        con.execute("UPDATE songs SET file = NULL WHERE key = 'deezer:7'")
    news = client.get("/").text.split('id="shelf-news"')[1].split("</section>")[0]
    assert 'href="/artists/42"' in news and "Not in the library yet" in news and "data-player-song" not in news


def test_library_playlists(app, client: TestClient) -> None:
    page = client.get("/library").text
    assert "<h1>Library</h1>" in page and "5 playlists · 3 songs" in page and 'href="/sync"' in page
    assert (
        '<a href="/library?tab=playlists" aria-current="page">Playlists</a>' in page
        and 'href="/library?tab=songs"' in page
    )
    assert page.count('class="lib-card"') == 5 and 'data-grp="soundcloud"' in page
    assert '<input type="radio" name="grp" value="spotify"> Spotify <span class="n">3</span>' in page  # the chips
    assert 'class="cover-play" data-player-list="spotify:likes:1"' in page
    assert 'data-player-list="spotify:playlist:BBB222"' not in page  # (none of its songs in the library)
    assert '<span class="nowrap">3 songs</span></span>' in page  # (synced: when it is known)
    with db.connect(app.state.settings.db_path) as con:
        con.execute("UPDATE lists SET fetched_at = '2026-12-01T10:00:00' WHERE key = 'spotify:likes:1'")
        con.execute("UPDATE lists SET fetched = 0 WHERE key = 'spotify:playlist:AAA111'")
    page = client.get("/library").text
    assert '<span class="nowrap">3 songs</span> · <span class="nowrap">synced ' in page and "not synced yet" in page


def test_playlists_in_recent_order(settings: Settings) -> None:
    """The latest changed first (a song came in), then by the latest sync; a list without a picture shows its
    songs' covers."""
    con = db.connect(settings.db_path)
    added = "UPDATE list_songs SET added = ? WHERE list_key = ?"
    release = "INSERT INTO song_releases (song_key, album_id, album, image, how, checked) VALUES (?, '', '', ?, '', '')"
    with con:
        con.execute(added, ("2026-12-01T10:00:00Z", "soundcloud:someone/sets/trance"))
        con.execute(added, ("2026-11-01T10:00:00Z", "spotify:playlist:AAA111"))
        con.execute(release, (TRANCE, "https://i.scdn.co/image/ab67616d0000b273aaaa"))
    lists = stats.library_lists(con, 1)
    con.close()
    assert [p["key"] for p in lists][:2] == ["soundcloud:someone/sets/trance", "spotify:playlist:AAA111"]
    trance = lists[0]
    assert trance["cover"] == "https://i.scdn.co/image/ab67616d00001e02aaaa" and trance["mosaic"] == []  # (one cover)


def test_library_songs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    page = client.get("/library", params={"tab": "songs"}).text
    assert '<a href="/library?tab=songs" aria-current="page">Songs</a>' in page
    assert keys(page) == [FIRST, TRANCE, SECOND] and set(rows(page)) == {"library:newest"}  # the newest first
    assert '<button type="button" data-player-list="library:newest"' in page  # Play and Shuffle, for all of them
    assert '<button type="button" data-shuffle="library:newest"' in page
    assert keys(client.get("/library", params={"tab": "songs", "sort": "title"}).text) == [FIRST, SECOND, TRANCE]
    found = client.get("/library", params={"tab": "songs", "q": "trance"}).text
    assert keys(found) == [TRANCE] and set(rows(found)) == {"library:newest:trance"}
    nothing = {"tab": "songs", "q": "nothing like it"}
    none = client.get("/library", params=nothing, headers={"hx-target": "library-rows"})
    assert "No song matches “nothing like it”." in none.text and "<html" not in none.text  # (the rows alone)
    monkeypatch.setattr(home, "ROWS", 2)
    first = client.get("/library", params={"tab": "songs", "sort": "artist"}).text
    assert keys(first) == [FIRST, SECOND] and 'hx-get="/library?tab=songs&amp;from=2&amp;sort=artist"' in first
    more = client.get("/library", params={"tab": "songs", "sort": "artist", "from": 2}).text
    assert keys(more) == [TRANCE] and "more-rows" not in more and "<html" not in more


def test_a_file_two_songs_share_is_one_row(settings: Settings) -> None:
    """Named as its own song, not a close match. A file came in when a song that has it was filed, else when
    something was filed at its place."""
    close = "INSERT INTO songs (key, service, artist, title, file, close_match) SELECT 'spotify:x', 'spotify', artist"
    with db.connect(settings.db_path) as con:
        con.execute(f"{close}, 'First Song (Edit)', file, 1 FROM songs WHERE key = ?", (FIRST,))
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', 9, 'spotify:x')")
        second = con.execute("SELECT file FROM songs WHERE key = ?", (SECOND,)).fetchone()[0]
        filed = "INSERT INTO events (ts, action, path, song) VALUES ('2026-10-01T09:00:00', 'new', ?, 'other')"
        con.execute(filed, (second,))
    with db.connect(settings.db_path) as con:
        songs = {s["key"]: s for s in stats.library_songs(con, 1)}
    assert "spotify:x" not in songs and songs[FIRST]["added"] == "2026-09-26T10:00:00"
    assert songs[SECOND]["added"] == "2026-10-01T09:00:00" and songs[TRANCE]["added"] == ""


def test_songs_on_no_list_are_in_the_library(client: TestClient, settings: Settings) -> None:
    """Files there before Echolot and those of a playlist nobody follows any more, not what was left out on purpose.
    One goes on a playlist as a song of its own."""
    assert settings.library_dir is not None
    before = settings.library_dir / "Old/Old - Before Echolot.mp3"
    before.parent.mkdir()
    before.write_bytes(b"0123456789")
    con = db.connect(settings.db_path)
    catalog.refresh(con, settings.library_dir)
    with con:
        con.execute("DELETE FROM list_songs WHERE song_key IN (?, ?)", (SECOND, TRANCE))
        out = "INSERT INTO list_choices (list_key, song_key, choice, at) VALUES ('spotify:likes:1', ?, 'out', 't')"
        con.execute(out, (TRANCE,))
    titles = {s["title"]: s["key"] for s in stats.library_songs(con, 1)}
    assert set(titles) == {"First Song", "Second Song (Original Mix)", "Before Echolot"}
    old = titles["Before Echolot"]
    assert old == "file:Old/Old - Before Echolot.mp3"
    assert [s["title"] for s in stats.other_songs(con, None)] == ["Trance Tune"]  # (the search still finds it)
    assert "Before Echolot" in client.get("/library", params={"tab": "songs"}).text
    assert client.get("/songs/menu", params={"song": old}).json()["playlists"] == []  # (none made yet, but it may)
    about = client.get("/song", params={"key": old}, headers={"hx-request": "true"}).text
    assert "Before Echolot</h2>" in about and "data-player-song" not in about  # (the row plays it)
    made = client.post("/playlists/new", data={"name": "Mine", "song": old}, headers={"accept": "application/json"})
    catalog.refresh(con, settings.library_dir)
    sql = "SELECT s.artist, s.title, s.file FROM list_songs l JOIN songs s ON s.key = l.song_key WHERE l.list_key = ?"
    assert tuple(con.execute(sql, (made.json()["key"],)).fetchone()) == ("Old", "Before Echolot", old[5:])
    con.close()


def test_the_library_plays_as_shown(client: TestClient) -> None:
    """A Library key plays its songs in its order, filtered; `start` is the clicked one."""
    queue = client.get("/player/queue", params={"list": "library:title", "song": SECOND}).json()
    assert queue["title"] == "Library" and queue["start"] == 1
    assert [s["key"] for s in queue["songs"]] == [FIRST, SECOND, TRANCE]
    found = client.get("/player/queue", params={"list": "library:newest:artist b"}).json()
    assert [s["key"] for s in found["songs"]] == [SECOND] and found["start"] == 0
    assert client.get("/player/queue", params={"list": "library:newest:nothing"}).status_code == 404
    # not in the list any more: it plays alone, not the list's first
    left = client.get("/player/queue", params={"list": "library:newest:artist b", "song": FIRST}).json()
    assert [s["key"] for s in left["songs"]] == [FIRST]
    assert client.get("/player/queue", params={"list": "library:title", "song": "gone"}).status_code == 404
    assert (
        client.get("/player/queue", params={"list": "spotify:likes:1"}).json()["title"] == "Liked Songs"
    )  # (lists still)


def test_quality_has_the_figures(client: TestClient) -> None:
    page = client.get("/quality").text
    assert "<h1>Quality</h1>" in page and "<title>Quality · Echolot</title>" in page and "/quality/graphs?" in page
    assert "Quality by playlist" in page and 'data-ring="files"' in page
    assert client.get("/stats", follow_redirects=False).headers["location"] == "/quality"
    assert client.get("/quality/graphs").status_code == 200 and client.get("/library/graphs").status_code == 200
    assert 'class="crumb" href="/quality" data-back>Quality' in client.get("/lyrics").text
    song = client.get("/lists/spotify:likes:1", headers={"Referer": "http://testserver/quality"}).text
    assert 'class="crumb" href="/quality" data-back>Quality' in song
    home_crumb = client.get("/lists/spotify:likes:1", headers={"Referer": "http://testserver/"}).text
    assert 'class="crumb" href="/" data-back>Home' in home_crumb


def test_each_sees_their_own(app, client: TestClient, login: Callable[..., TestClient]) -> None:
    """A user who follows Playlist A (First Song) sees that and every song of the library, by their own key only where it
    is on their list. Home shows what is new on their own. An admin sees their playlists, or everyone's."""
    con = db.connect(app.state.settings.db_path)
    uid = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, uid, "https://open.spotify.com/playlist/AAA111")
    con.close()
    timon = login(app, "timon", admin=False)
    library = timon.get("/library").text
    assert library.count('class="lib-card"') == 1 and "1 playlist · 3 songs" in library
    files = ["file:Uploader/Uploader - Trance Tune.m4a", "file:Artist B/Artist B - Second Song.flac"]
    assert keys(timon.get("/library", params={"tab": "songs"}).text) == [FIRST, *files]
    queue = timon.get("/player/queue", params={"list": "library:newest"}).json()["songs"]
    assert [s["key"] for s in queue] == [FIRST, *files]
    assert f'data-player-song="{SECOND}"' not in timon.get("/").text
    assert timon.get("/quality").status_code == 200 and timon.get("/quality/graphs").status_code == 200
    assert f'data-player-song="{SECOND}"' in client.get("/").text  # the owner's own
    assert client.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
    everyone = client.get("/library").text
    assert everyone.count('class="lib-card"') == 5 and "owner, timon" in everyone  # (whose, in everyone's)
