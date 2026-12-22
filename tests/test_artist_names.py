"""An artist's name wherever a song shows it leads to their page (web/format.credit, _macros.credit_links), and the
page of an artist nobody follows, by their name (web/artists.named)."""

import datetime
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.services import deezer
from echolot.web import cache, create_app
from echolot.web import discover as discover_page
from echolot.web.format import artist_url, credit, credit_names

FIRST = "spotify:s1"  # the small collection's: Artist A's, on two of the user's playlists


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


def credited(settings: Settings, key: str, artist: str, artists: str | None) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET artist = ?, artists = ? WHERE key = ?", (artist, artists, key))
    con.close()
    cache.clear()


def test_a_credit_in_names() -> None:
    """The platform's names where it credits several; else the credit as it is, cut only at a featuring word:
    never at "&", "," or "x", which band names have."""
    two = [("Chicane", True), (", ", False), ("Máire Brennan", True)]
    assert credit("Chicane", '["Chicane", "Máire Brennan"]') == two
    assert credit("A feat. B & C") == [("A", True), (" feat. ", False), ("B & C", True)]
    assert credit("Above & Beyond", '["Above & Beyond"]') == [("Above & Beyond", True)]
    assert credit_names("Earth, Wind & Fire", None) == ["Earth, Wind & Fire"]
    assert credit_names("Malcolm x Ray", "[]") == ["Malcolm x Ray"] and credit_names("A ft. B") == ["A", "B"]
    assert credit_names("", '["Only"]') == ["Only"] and credit(None) == []
    assert artist_url("AC/DC & Co") == "/artists/named?name=AC%2FDC+%26+Co"


def test_names_link_everywhere(client: TestClient, settings: Settings) -> None:
    """The Library's rows, a playlist's rows, the song panel, Home's tiles and the player's entry link each name."""
    credited(settings, FIRST, "Artist A", '["Artist A", "Guest & Co"]')
    a, guest = '<a href="/artists/named?name=Artist+A">Artist A</a>', '<a href="/artists/named?name=Guest+%26+Co">'
    pages = [client.get("/library", params={"tab": "songs"}).text, client.get("/lists/spotify:likes:1").text]
    pages += [client.get("/song", params={"key": FIRST}).text, client.get("/").text]
    for page in pages:
        assert f'<span class="credit">{a}, {guest}Guest &amp; Co</a></span>' in page
    entry = client.get("/player/queue", params={"song": FIRST}).json()["songs"][0]
    assert entry["artist"] == "Artist A" and entry["credit"] == [["Artist A", 1], [", ", 0], ["Guest & Co", 1]]


def test_an_artists_page_by_name(client: TestClient, settings: Settings) -> None:
    """Their songs in the library (playable as a list), the playlists that have them, the way back; any spelling of
    their name; none of theirs yet; no name, no page."""
    credited(settings, FIRST, "Artist A", '["Artist A", "Guest & Co"]')
    page = client.get("/artists/named", params={"name": "guest  &  co"}, headers={"Referer": "http://testserver/"}).text
    assert "<h1>Guest &amp; Co</h1>" in page and "1 song in your library · on 2 playlists" in page
    assert 'data-player-list="by:Guest &amp; Co" data-player-song="spotify:s1"' in page
    assert 'href="/lists/spotify:likes:1"' in page and 'href="/lists/spotify:playlist:AAA111"' in page
    assert '<a class="crumb" href="/" data-back>Home</a>' in page and "/artists/named/follow?name=Guest+%26+Co" in page
    queue = client.get("/player/queue", params={"list": "by:Guest & Co"}).json()
    assert queue["title"] == "Guest & Co" and [s["key"] for s in queue["songs"]] == [FIRST]
    assert client.get("/player/queue", params={"list": "by:Nobody"}).status_code == 404
    page = client.get("/artists/named", params={"name": "Nobody/Else"}).text
    assert "<h1>Nobody/Else</h1>" in page and "No songs of theirs in your library yet." in page
    assert 'href="/artists?view=library" data-back>Artists</a>' in page  # (opened from elsewhere)
    assert client.get("/artists/named", params={"name": " - "}).status_code == 404


def test_a_shared_file_counts_for_each_songs_artists(client: TestClient, settings: Settings) -> None:
    """A file two songs share is one row, on the page of every artist either song credits."""
    con = db.connect(settings.db_path)
    with con:
        sql = "UPDATE songs SET file = (SELECT file FROM songs WHERE key = ?), artists = ? WHERE key = 'spotify:s2'"
        con.execute(sql, (FIRST, '["Artist B", "Shared Guest"]'))
    con.close()
    cache.clear()
    page = client.get("/artists/named", params={"name": "Shared Guest"}).text
    assert "1 song in your library" in page and f'data-player-song="{FIRST}"' in page


def test_a_followed_artists_name_leads_to_their_page(client: TestClient, settings: Settings) -> None:
    """Followed by anyone, their name leads to their own page."""
    con = db.connect(settings.db_path)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with con:
        con.execute(
            "INSERT INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, added) "
            "VALUES (1, 'artist:deezer:123', 'artist', 0, 'https://www.deezer.com/artist/123', 'Artist A', 0, 1, 50, ?)",
            (now,),
        )
        con.execute("INSERT INTO artist_settings (artist, name) VALUES ('123', 'Artist A')")
    con.close()
    cache.clear()
    r = client.get("/artists/named", params={"name": "artist a"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/artists/123")


def test_follow_an_artist_from_their_page_by_name(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deezer's artist of that name to follow (the answer is their own page), several Echolot can't tell apart,
    none, or Deezer not answering."""
    url = "https://www.deezer.com/artist/"
    found = [{"id": "7", "name": "Artist A", "picture": None, "fans": 12, "releases": 3, "url": url + "7"}]
    found += [{"id": "8", "name": "Artist A Tribute", "picture": None, "fans": 1, "releases": 1, "url": url + "8"}]
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: found)
    monkeypatch.setattr(deezer, "top", lambda aid: [])  # (no proof: library/named)
    discover_page._artist_cache.clear()
    part = client.get("/artists/named/follow", params={"name": "Artist A"}).text
    assert 'On Deezer: <a href="/artists/7">Artist A</a> · 12 fans · 3 releases' in part and "Tribute" not in part
    assert 'name="key" value="artist:deezer:7"' in part and 'name="at" value="page"' in part
    found.append(found[0] | {"id": "9", "fans": 5})
    discover_page._artist_cache.clear()
    assert "Deezer has 2 artists of this name." in client.get("/artists/named/follow", params={"name": "Artist A"}).text
    assert "Deezer has no artist of this name" in client.get("/artists/named/follow", params={"name": "Zed"}).text

    def fails(q: str, limit: int = 10) -> list:
        raise deezer.DeezerError("Deezer is busy.")

    monkeypatch.setattr(deezer, "search_artists", fails)
    discover_page._artist_cache.clear()
    part = client.get("/artists/named/follow", params={"name": "Other"}).text
    assert "Deezer did not answer, so Echolot can't follow them yet." in part
