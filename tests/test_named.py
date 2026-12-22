"""The artist on Deezer of a name nobody follows, proven by their songs there (library/named): asked when their page
opens, by the Artist pictures job ahead of it (jobs/faces), and shown wherever their picture shows."""

import datetime
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import faces
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import named
from echolot.services import deezer
from echolot.settings.vault import Vault
from echolot.web import cache, create_app
from echolot.web import discover as discover_page

URL = "https://www.deezer.com/artist/"
PIC = "https://cdn-images.dzcdn.net/images/artist/abc/250x250-000000-80-0-0.jpg"


def artist(aid: str, name: str = "Artist A", picture: str | None = None) -> dict:
    return {"id": aid, "name": name, "picture": picture, "fans": 10, "releases": 2, "url": URL + aid}


def song(title: str) -> dict:
    return {"id": "1", "title": title, "artist_id": "", "release": ""}


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))


@pytest.fixture
def deezer_of(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """Deezer's answers: the artists a search finds, each artist's top songs (by id), the requests asked."""
    found: dict[str, list] = {"artists": [], "asked": []}

    def top(aid: str) -> list[dict]:
        found["asked"].append(aid)
        return [song(t) for t in found.get(aid, [])]

    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: list(found["artists"]))
    monkeypatch.setattr(deezer, "top", top)
    discover_page._artist_cache.clear()
    return found


def test_only_the_one_their_songs_prove_counts(deezer_of: dict) -> None:
    """A namesake counts when its top songs share theirs (any version), and no other's do."""
    deezer_of |= {"7": ["First Song (Radio Edit)", "Else"], "8": ["Other"], "9": ["First Song"]}
    assert named.identify([artist("7"), artist("8")], ["First Song"])["id"] == "7"
    assert named.identify([artist("8")], ["First Song"]) is None
    assert named.identify([artist("7"), artist("9")], ["First Song"]) is None  # (two alike: none)
    assert named.identify([artist("7")], ["First Song", "Second", "Third"]) is None  # (two shared where there are)


def test_their_page_asks_once_and_shows_them(client: TestClient, settings: Settings, deezer_of: dict) -> None:
    """The page's Follow asks Deezer, offers only the proven one and gives the page their picture; the next visit
    asks nothing. The Artists view, the search field and Search show the picture."""
    deezer_of |= {"artists": [artist("7", picture=PIC), artist("8")], "7": ["First Song"], "8": ["Other"]}
    part = client.get("/artists/named/follow", params={"name": "Artist A"}).text
    assert 'name="key" value="artist:deezer:7"' in part and "artist:deezer:8" not in part
    assert 'id="artist-photo" hx-swap-oob="true"><img src="' + PIC in part
    assert sorted(deezer_of["asked"]) == ["7", "8"]
    client.get("/artists/named/follow", params={"name": "artista"})
    assert len(deezer_of["asked"]) == 2  # (known for 30 days)
    cache.clear()
    assert f'<img src="{PIC}"' in client.get("/artists/named", params={"name": "Artist A"}).text
    assert f'<img src="{PIC}"' in client.get("/artists", params={"view": "library"}).text
    assert f'<img src="{PIC}"' in client.get("/search/quick", params={"q": "artista"}).text


def test_no_proof_is_remembered_and_asked_again_later(client: TestClient, settings: Settings, deezer_of: dict) -> None:
    """Without proof every namesake stays offered and no picture shows, until 30 days later."""
    deezer_of |= {"artists": [artist("7"), artist("8")], "7": ["Else"]}
    part = client.get("/artists/named/follow", params={"name": "Artist A"}).text
    assert "Deezer has 2 artists of this name." in part and "<img" not in part
    client.get("/artists/named/follow", params={"name": "Artist A"})
    assert len(deezer_of["asked"]) == 2
    con = db.connect(settings.db_path)
    old = (datetime.datetime.now() - datetime.timedelta(days=31)).isoformat(timespec="seconds")
    with con:
        con.execute("UPDATE named_artists SET checked = ?", (old,))
    con.close()
    client.get("/artists/named/follow", params={"name": "Artist A"})
    assert len(deezer_of["asked"]) == 4


def test_the_job_identifies_the_artists_with_the_most_songs(
    settings: Settings, deezer_of: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Those not followed and not asked about lately, most songs first. Upkeep forgets names no song credits any
    more."""
    deezer_of |= {"artists": [artist("7", picture=PIC)], "7": ["First Song"]}
    con = db.connect(settings.db_path)
    assert [a["key"] for a in named.due(con)][:1] == ["artista"]
    run = Run(BY_NAME["faces"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    monkeypatch.setattr(faces, "BREATH", 0)
    assert faces.run(run).startswith("1 found")
    assert named.faces(con) == {"artista": {"id": "7", "picture": PIC}}
    assert "artista" not in [a["key"] for a in named.due(con)]
    with con:
        con.execute("INSERT INTO named_artists (key, checked) VALUES ('goneartist', '2026-12-01T10:00:00')")
    assert named.forget(con) == 1 and list(named.faces(con)) == ["artista"]
    con.close()


def test_a_followed_artist_is_not_asked_about(settings: Settings) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO artist_settings (artist, name) VALUES ('123', 'Artist A')")
    assert "artista" not in [a["key"] for a in named.due(con)]
    con.close()
