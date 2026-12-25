"""An artist's discography (library/discography, web/discography): a library song plays on every release that has its
recording, the others say where they are, an artist nobody follows is matched with the library, a release plays in
its order, its left out songs are taken there; and what stands in for a preview Deezer does not give."""

import json
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from test_artists import AID, KEY, URL, song

from echolot import db
from echolot.config import Settings
from echolot.jobs import artists as artists_job
from echolot.jobs import lists
from echolot.library import artists, discography, takes
from echolot.library.discover import Hit
from echolot.services import catalogs, deezer
from echolot.settings import sources
from echolot.web import create_app, kept

LEVELS, REMIX = song("1", "Levels", 199, "SE1"), song("2", "Levels (Skrillex Remix)", 280, "SE2")
ALBUM = [song("3", "Levels", 199, "SE1"), song("4", "Hey Brother", 255, "SE4", position=2)]
ALBUM += [song("5", "Doubtful", 240, "SE5", position=3)]
APPEARS = song("7", "Night (Avicii Remix)", 300, "SE7", aid="9") | {"release": "30", "album": "Night"}
APPEARS |= {"released": "2015-05-05", "main": False}
UPLOAD = {
    "id": "50",
    "title": "Only Here",
    "url": "https://soundcloud.com/avicii/only-here",
    "length": 200,
    "isrc": None,
}
UPLOAD |= {"released": "2016-01-01", "policy": "ALLOW"}
RELEASES = [("10", "Levels", "single", "2011-10-28", [LEVELS, REMIX]), ("11", "True", "album", "2013-09-13", ALBUM)]


@pytest.fixture
def con(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    """Avicii followed: Levels is in the library as a Spotify song of its ISRC, Hey Brother is missing, Doubtful waits
    for the user, the remix is left out by the rule."""
    kept.clear()
    monkeypatch.setattr(deezer, "artist", lambda aid: {"id": aid, "name": "Avicii", "picture": None, "url": URL})
    covers = [
        {"id": r[0], "title": r[1], "kind": r[2], "released": r[3], "cover": f"https://img/{r[0]}"} for r in RELEASES
    ]
    monkeypatch.setattr(deezer, "albums", lambda aid: covers[::-1])
    con = db.connect(settings.db_path)
    yield con
    con.close()


def follow(con, uid: int = 1) -> None:
    sources.add_list(con, uid, URL, playlist=False)
    con.commit()
    sources.sync_table(con)
    with con:
        for rid, title, kind, day, songs in RELEASES:
            sql = (
                "INSERT INTO artist_releases (artist, release, title, kind, released, songs) VALUES (?, ?, ?, ?, ?, ?)"
            )
            con.execute(sql, (AID, rid, title, kind, day, json.dumps(songs)))
        sql = "INSERT INTO artist_songs (artist, source, id, theirs, song) VALUES (?, ?, ?, 1, ?)"
        con.execute(sql, (AID, "deezer", "7", json.dumps(APPEARS)))
        con.execute(sql, (AID, "soundcloud", "50", json.dumps(artists.upload(UPLOAD, "Avicii", "Only Here"))))
        artists.save_settings(con, AID, name="Avicii", soundcloud=1, sp_how="off")
        for s in artists_job._artist_songs(con, AID):
            about = {k: s[k] for k in ("artist", "title", "album", "length", "isrc", "released")}
            lists.store_song(con, artists.song_key(s), s.get("service") or "deezer", **about)
    source = next(s for s in sources.followed(con) if s.key == KEY)
    lists.store(con, source, [artists.song_key(s) for s in artists_job._artist_songs(con, AID)], "Avicii", None)
    with con:
        con.execute("DELETE FROM list_songs WHERE song_key = 'deezer:5'")
        con.execute(
            "INSERT INTO list_held (list_key, position, song_key, why) VALUES (?, 99, 'deezer:5', 'doubt')", (KEY,)
        )


def library_song(con, title: str, isrc: str | None, length: float, key: str = "spotify:a") -> str:
    path = f"Avicii/Avicii - {title}.flac"
    with con:
        sql = "INSERT INTO files (path, size, mtime, quality, kbps, duration) VALUES (?, 1, 1, 'lossless', 900, ?)"
        con.execute(sql, (path, length))
        sql = "INSERT INTO songs (key, service, artist, title, length, isrc, file) VALUES (?, 'spotify', 'Avicii', ?, ?, ?, ?)"
        con.execute(sql, (key, title, length, isrc, path))
    return path


def test_a_recording_is_on_each_of_its_releases(con) -> None:
    """The library's file of a recording shows on each release that has it, however the song came there; the others
    have their place on the list. Another version of the same ISRC is not that song."""
    path = library_song(con, "Levels", "SE-1", 200)
    library_song(con, "Hey Brother (Live)", "SE4", 255, "spotify:b")  # (it carries the studio recording's ISRC)
    follow(con)
    found = discography.followed(con, AID)
    releases = {r["id"]: r for r in found["releases"]}
    assert [r["id"] for r in found["releases"]] == ["30", "11", "10"]  # (the newest first)
    shown = lambda rid: [(s["title"], s["place"], s["file"]) for s in releases[rid]["songs"]]  # noqa: E731
    assert shown("10") == [("Levels", "in", path), ("Levels (Skrillex Remix)", "skip", None)]
    assert shown("11") == [("Levels", "in", path), ("Hey Brother", "in", None), ("Doubtful", "doubt", None)]
    assert (releases["10"]["have"], releases["11"]["have"], releases["30"]["have"]) == (1, 1, 0)
    assert (releases["30"]["group"], releases["30"]["by"], releases["11"]["group"]) == ("appears", "Other", "albums")
    assert [s["title"] for s in found["uploads"]] == ["Only Here"]


def test_the_discography_of_a_followed_artist(settings: Settings, login: Callable[..., TestClient], con) -> None:
    """The page asks nothing per release: covers by group with how many songs are in the library, Play where one is.
    A release plays in its order, its songs elsewhere say where they are, and one left out is taken there."""
    library_song(con, "Levels", "SE1", 200)
    follow(con)
    client = login(app := create_app(settings))
    page = client.get(f"/artists/{AID}").text
    assert "1 of 3 songs" in page and "1 of 2 songs" in page and f'data-player-list="release:{AID}:11"' in page
    assert f'data-player-list="release:{AID}:30"' not in page and "Only on SoundCloud" in page and "Only Here" in page
    assert "https://img/11" in page and "https://api.deezer.com/album/30/image?size=big" in page
    assert 'deezer.com/album/11"' not in page  # (a release opens here, not on Deezer)
    queue = client.get("/player/queue", params={"list": f"release:{AID}:11"}).json()
    assert queue["title"] == "True" and [s["title"] for s in queue["songs"]] == ["Levels"]
    assert client.get("/player/queue", params={"list": f"release:{AID}:30"}).status_code == 404
    page = client.get(f"/artists/{AID}/releases/11").text
    assert "1 of 3 songs in the library" in page and "Waits for you" in page and "Waiting" in page
    assert f'data-player-list="release:{AID}:11" data-player-song=' in page and "/discover/preview?track=4" in page
    page = client.get(f"/artists/{AID}/releases/10").text
    assert "Not taken" in page and "Take it" in page
    choice = {"choice": "keep", "song": "deezer:2"}
    answer = client.post(f"/artists/{AID}/releases/10/choose", data=choice, headers={"HX-Request": "true"}).text
    assert "Not taken" not in answer and con.execute("SELECT 1 FROM list_songs WHERE song_key = 'deezer:2'").fetchone()
    assert "search_new" in app.state.worker.requested
    other = login(app, "timon", admin=False)
    theirs = other.get(f"/artists/{AID}/releases/11")  # (only those who follow them choose)
    assert theirs.status_code == 200 and "Take it" not in theirs.text and "Waits for you" not in theirs.text
    assert other.get(f"/artists/{AID}/discography").status_code == 200
    assert other.post(f"/artists/{AID}/releases/10/choose", data=choice).status_code == 404
    assert client.get(f"/artists/{AID}/releases/99").status_code == 404
    assert "Only Here" in client.get(f"/artists/{AID}/releases/soundcloud").text


def test_their_page_opens_without_deezer(settings: Settings, login, con, monkeypatch: pytest.MonkeyPatch) -> None:
    """A followed artist's page needs no answer of Deezer's; another's says that Deezer does not answer."""

    def down(aid: str) -> dict:
        raise deezer.DeezerError("Deezer did not answer.")

    monkeypatch.setattr(deezer, "artist", down)
    follow(con)
    client = login(create_app(settings))
    page = client.get(f"/artists/{AID}")
    assert page.status_code == 200 and "<h1>Avicii</h1>" in page.text and ">True</span>" in page.text
    assert client.get("/artists/77").status_code == 502
    assert "Deezer did not list their releases." in client.get("/artists/77/discography").text


def test_the_discography_of_an_artist_nobody_follows(
    settings: Settings, login: Callable[..., TestClient], con, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their releases are Deezer's; a release's songs are asked when it opens, once, and matched with the library by
    ISRC, else by name and length. The others can be downloaded."""
    library_song(con, "Levels", "SE1", 200)
    library_song(con, "Hey Brother", None, 254, "spotify:b")
    asked: list[str] = []
    songs = {r[0]: r[4] for r in RELEASES}
    monkeypatch.setattr(deezer, "release_songs", lambda rid: asked.append(rid) or songs[rid])
    client = login(create_app(settings))
    page = client.get(f"/artists/{AID}").text
    assert ">True</span>" in page and 'value="own" form="follow" checked' in page and not asked
    page = client.get(f"/artists/{AID}/releases/11").text
    assert "2 of 3 songs in the library" in page and page.count("get-download") == 1 and "Take it" not in page
    assert page.count('class="row-cover"') == page.count('loading="lazy" decoding="async"') == 3
    queue = client.get("/player/queue", params={"list": f"release:{AID}:11"}).json()
    assert [s["title"] for s in queue["songs"]] == ["Levels", "Hey Brother"] and asked == ["11"]
    assert client.get(f"/artists/{AID}/releases/99").status_code == 404


def test_the_choice_of_songs_counts_each_step(con) -> None:
    """takes.steps: how many songs each step brings, the remix with the last alone."""
    follow(con)
    steps = takes.steps(con, KEY)
    assert steps["main"] < steps["own"] < steps["all"]


def test_a_preview_deezer_does_not_give(
    settings: Settings, login: Callable[..., TestClient], con, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A song's own preview, else Apple Music's of the same song; without either why, and where to hear it. The held
    songs ask for it instead of showing Deezer's player."""
    facts = {"id": 5, "title": "Doubtful", "artist": {"name": "Avicii"}, "duration": 240, "preview": "https://p/5"}
    monkeypatch.setattr(catalogs, "track", lambda tid: facts)
    found = [Hit("apple", 0, "Avicii", "Doubtful (Live)", 240, preview="https://a/live")]
    monkeypatch.setattr(catalogs, "apple", lambda query, country: found)
    client = login(create_app(settings))
    listen = lambda: client.get("/discover/listen", params={"track": "5"}).json()  # noqa: E731
    assert listen() == {"src": "https://p/5", "source": "Deezer"}
    facts |= {"preview": "", "readable": False}
    assert listen()["say"] == "Deezer does not offer this song in your country."  # (Apple's is another version)
    assert listen()["find"] == "https://www.youtube.com/results?search_query=Avicii+Doubtful"
    assert client.get("/discover/preview", params={"track": "5"}).status_code == 404
    kept.clear()
    found.append(Hit("apple", 1, "Avicii", "Doubtful", 241, preview="https://a/5"))
    assert listen() == {"src": "https://a/5", "source": "Apple Music"}
    r = client.get("/discover/preview", params={"track": "5"}, follow_redirects=False)
    assert r.headers["location"] == "https://a/5"
    follow(con)
    page = client.get(f"/lists/{KEY}").text
    assert 'data-listen="5"' in page and "widget.deezer.com" not in page
