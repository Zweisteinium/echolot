"""The polish of the player-first pages: one cover rule for a playlist on the Library, Home and its page, the search
field in place of a page's own, the word playlist for every list you play, and Home in the Everyone view."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot.config import Settings
from echolot.jobs import lists
from echolot.web import create_app, stats

COVER = "https://i.scdn.co/image/ab67616d0000b273{}aaaaaaaaaaaaaaaaaaaaaaaa"


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


def test_a_playlist_picture_is_its_own_then_four_covers_then_one() -> None:
    four = [COVER.format(n) for n in range(4)]
    assert stats.list_picture("own.jpg", four) == ("own.jpg", [])
    assert stats.list_picture(None, [four[0], four[0], *four[1:], "fifth"]) == ("", four)  # (each cover once)
    assert stats.list_picture(None, ["", four[0], four[1], four[0]]) == (four[0], [])  # (fewer: the first)
    assert stats.list_picture("", []) == ("", [])  # (none: its kind's icon)


def test_only_a_list_of_your_own_asks_a_file_for_its_picture() -> None:
    assert stats.song_picture("local", "local:1", "a.flac", None) == "/player/cover?song=local%3A1"
    assert stats.song_picture("local", "local:1", None, None) == ""  # (no file: nothing to ask)
    assert stats.song_picture("spotify", "spotify:1", "a.flac", None) == ""  # (its release has none: the icon)
    assert stats.song_picture("local", "local:1", "a.flac", "cover.jpg") == "cover.jpg"


def test_search_has_its_own_field(client: TestClient) -> None:
    """/ focuses it there, and opens the search over every other page (static/quick.js)."""
    page = client.get("/search").text
    assert "data-quick hidden>" not in page and "data-page-field" in page
    for path in ("/library", "/artists", "/artists?view=library"):
        page = client.get(path).text
        assert "data-quick hidden>" in page and "data-page-field" not in page, path
    assert "<h2>Following</h2>" not in client.get("/artists").text  # (the tab says it)


def test_search_lights_the_tab_bar_and_no_sidebar_item(client: TestClient) -> None:
    page = client.get("/search").text
    assert '<a href="/search" data-quick-open aria-current="page">' in page
    assert "aria-current" not in page.split('<nav class="side-nav"')[1].split("</nav>")[0]  # (Search is no item)


def test_lists_you_play_are_playlists(client: TestClient) -> None:
    assert "Songs of your playlists that are not in the library yet." in client.get("/missing").text
    quality = client.get("/quality").text
    assert "Playlists complete" in quality and "Quality by playlist" in quality and "Lists complete" not in quality
    assert lists.playlists(1) == "1 playlist" and lists.playlists(3) == "3 playlists"


def test_home_names_whose_playlists_show_in_the_everyone_view(client: TestClient) -> None:
    assert "mix-owner" not in client.get("/").text and "Your playlists" in client.get("/").text
    client.post("/account/view", data={"view": "everyone"}, follow_redirects=False)
    page = client.get("/").text
    assert "Everyone&#39;s playlists" in page and '<span class="mix-owner">owner</span>' in page
