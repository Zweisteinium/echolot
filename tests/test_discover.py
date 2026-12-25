"""Discover: the merged search over Deezer, Apple Music and SoundCloud, on the page and in the players."""

import json
import time
import types
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import pytest

from echolot import db
from echolot.library import discover, rules
from echolot.library.discover import Hit
from echolot.services import catalogs, deezer
from echolot.services import soundcloud as sc_api


def test_one_release_from_several_sources_is_one_result() -> None:
    """Hits differing only in edit punctuation merge; another mix or a much longer length stays apart. The
    catalogue's names win over an uploader's."""
    hits = [
        Hit("deezer", 0, "Avicii", "Levels - Radio Edit", 199, "Levels"),
        Hit("apple", 1, "Avicii", "Levels (Radio Edit)", 200),
        Hit("soundcloud", 0, "Avicii", "Levels (Radio Edit) [FREE DL]", 198),
        Hit("deezer", 1, "Avicii", "Levels - Extended Mix", 336),
        Hit("apple", 0, "Avicii", "Levels - Radio Edit", 240),  # 40 s longer: another song
        Hit("soundcloud", 1, "Other Artist", "Levels - Radio Edit", 199),
    ]
    results = discover.merge(hits)
    first = results[0]
    assert (first.artist, first.title, first.album) == ("Avicii", "Levels - Radio Edit", "Levels")
    assert [h.source for h in first.sources] == ["deezer", "apple", "soundcloud"]  # three sources: first
    assert len(results) == 4 and sum(len(r.hits) for r in results) == 6
    assert {r.title for r in results[1:]} == {"Levels - Extended Mix", "Levels - Radio Edit"}


def test_a_source_naming_only_the_main_artist_is_the_same_song() -> None:
    """A hit naming only one of the artists merges; an hour-long mix is dropped; invisible blanks go."""
    hits = [
        Hit("deezer", 0, "Aexhy", "Sternschauer (Stars In Your Eyes)\u2800", 277),
        Hit("apple", 0, "1luu, Happysadgirl & Aexhy", "Sternschauer (Stars In Your Eyes)", 277),
        Hit("soundcloud", 0, "Transcend with me", "VICTRONICA Trance Mix", 3660),
    ]
    (one,) = discover.merge(hits)
    assert [h.source for h in one.sources] == ["deezer", "apple"] and one.title.endswith("Eyes)")


def test_a_result_shows_the_cover_of_its_single() -> None:
    """The cover of a hit on the song's single (named as the song), as its file gets it, else the best hit's."""
    hits = [
        Hit("deezer", 0, "Vize", "Paradise", 156, "BRAVO Hits 111", cover="d/bravo"),
        Hit("apple", 1, "VIZE, Joker Bra & Leony", "Paradise", 156, "Paradise - Single", cover="a/single"),
    ]
    (one,) = discover.merge(hits)
    assert one.cover == "a/single" and one.album == "BRAVO Hits 111"
    hits[1].album = "Kontor Sports"
    assert discover.merge(hits)[0].cover == "d/bravo"


def test_more_sources_rank_higher() -> None:
    """A song two catalogues list comes before one only the top of one list has."""
    hits = [Hit("deezer", 0, "A", "Solo", 100), Hit("deezer", 3, "B", "Both", 150), Hit("apple", 2, "B", "Both", 151)]
    assert [r.title for r in discover.merge(hits)] == ["Both", "Solo"]


def test_the_second_answer_moves_no_song_shown() -> None:
    names = [("A", "One"), ("B", "Two"), ("C", "Two")]
    a, b, c = (Hit("deezer", n, artist, title, 200) for n, (artist, title) in enumerate(names))
    shown = discover.merge([a, b, c])
    late = [Hit("soundcloud", 0, "C", "Two", 200), Hit("soundcloud", 1, "D", "Four", 200)]  # (C now on two sources)
    now = discover.merge([a, b, c, *late])
    assert [r.artist for r in now][:2] == ["C", "A"]
    assert [r.artist for r in discover.steady(now, shown)] == ["A", "B", "C", "D"]


def test_names_matching_the_search_rank_first() -> None:
    """How well the names match counts by far the most, typos and a word typed half allowed: the matching song
    comes first even from a source's last place, a version not asked for after the original. Being well known,
    in the library or followed only orders songs matched about as well."""
    assert (
        discover.match("avici levles", "Avicii", "Levels") > 0.8 > discover.match("avici levles", "Levelz", "Avicious")
    )
    assert discover.match("durdenhaur oudezidjs", "Durdenhauer", "Oudezijds") >= 0.85
    assert discover.match("levels", "Avicii", "Levels (Skrillex Remix)") < discover.match("levels", "Avicii", "Levels")
    assert discover.match("levels skrillex remix", "Avicii", "Levels (Skrillex Remix)") > 0.85
    assert discover.match("odymel love bullet", "Odymel", "Love Bullet (Pt.2)") > 0.9  # (a part is no version)
    hits = [
        Hit("deezer", 0, "FOVOS", "No Sleep", 200, known=0.9),
        Hit("deezer", 7, "Trancemaster Krause", "Party", 210),
    ]
    ranked = discover.rank(discover.merge(hits), "trancemaster krause", set(), set())
    assert [r.artist for r in ranked] == ["Trancemaster Krause", "FOVOS"]
    two = [Hit("deezer", 0, "Avicii", "Levels", 200, known=0.9), Hit("deezer", 1, "BigXthaPlug", "Levels", 180)]
    assert discover.rank(discover.merge(two), "levels", set(), set())[0].artist == "Avicii"  # (well known)
    keys = rules.artist_keys("BigXthaPlug")
    assert discover.rank(discover.merge(two), "levels", keys, keys)[0].artist == "BigXthaPlug"  # (yours)


def test_artists_named_by_the_search() -> None:
    """An artist comes up from a name typed half or with a typo, the full name before longer ones; among those
    named alike the library's and followed ones first, then the better known."""
    found = [{"id": "1", "name": "Trance M", "fans": 1}, {"id": "2", "name": "Trancemaster Krause", "fans": 356}]
    found += [{"id": "3", "name": "Trancemission", "fans": 315}, {"id": "4", "name": "Someone", "fans": 9999}]
    assert [a["id"] for a in discover.rank_artists(found, "Trancem", set(), set())] == ["2", "3", "1"]
    library = rules.artist_keys("Trancemaster Krause")
    assert discover.rank_artists(found, "Trancem", set(), {"3"})[0]["id"] == "3"  # (followed)
    assert discover.rank_artists(found, "trancemaster kruase", library, set())[0]["id"] == "2"
    named = [{"id": "5", "name": "Avicii Tribute Band", "fans": 50000}, {"id": "6", "name": "Avicii", "fans": 10}]
    assert [a["id"] for a in discover.rank_artists(named, "avicii", set(), set())] == ["6", "5"]


def test_the_sources_answers_become_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    deezer = {
        "data": [
            {
                "title": "Fade",
                "duration": 264,
                "link": "https://www.deezer.com/track/1",
                "preview": "https://cdn/p.mp3",
                "artist": {"name": "Alan Walker"},
                "album": {"title": "Fade", "cover_medium": "https://img/c.jpg"},
            }
        ]
    }
    monkeypatch.setattr(catalogs, "_get", lambda url: deezer)
    (d,) = catalogs.deezer("alan walker fade")
    assert (d.source, d.artist, d.title, d.seconds, d.preview, d.cover) == (
        "deezer",
        "Alan Walker",
        "Fade",
        264,
        "https://cdn/p.mp3",
        "https://img/c.jpg",
    )
    monkeypatch.setattr(catalogs, "_get", lambda url: {"error": {"message": "Quota limit exceeded"}})
    with pytest.raises(catalogs.CatalogError, match="Quota"):
        catalogs.deezer("x")
    apple = {
        "results": [
            {
                "artistName": "Alan Walker",
                "trackName": "Faded",
                "trackTimeMillis": 212627,
                "collectionName": "Faded - Single",
                "trackViewUrl": "https://music.apple.com/x?uo=4",
                "artworkUrl100": "https://a/100x100bb.jpg",
                "releaseDate": "2015-12-03T08:00:00Z",
            }
        ]
    }
    monkeypatch.setattr(catalogs, "_get", lambda url: apple)
    (a,) = catalogs.apple("faded")
    assert (a.title, a.seconds, a.url, a.cover, a.year) == (
        "Faded",
        212.627,
        "https://music.apple.com/x",
        "https://a/250x250bb.jpg",
        "2015",
    )
    sc = {
        "collection": [
            {
                "title": "Alan Walker - Fade [NCS Release]",
                "duration": 264000,
                "user": {"username": "NoCopyrightSounds"},
                "permalink_url": "https://soundcloud.com/n/fade",
                "artwork_url": "https://i/x-large.jpg",
                "publisher_metadata": {},
            }
        ]
    }
    monkeypatch.setattr(sc_api, "_get", lambda token, path: sc)
    (s,) = sc_api.search("token", "fade")
    assert (s.artist, s.title, s.seconds, s.cover) == ("Alan Walker", "Fade", 264, "https://i/x-t300x300.jpg")


def test_the_page(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Any user may search. The library's songs answer at once, the catalogues' in the next answer: one of them
    the library has is its row once, with their pages. A failing source is named, the others show. Answers are
    cached (case and spacing aside) only when every source answered."""
    import threading

    from echolot.web import create_app
    from echolot.web import discover as page

    asked, go = [], threading.Event()

    def deezer(q: str) -> list[Hit]:
        asked.append(q)
        go.wait(5)
        return [Hit("deezer", 0, "Artist A", "First Song", 0, "An Album", url="https://www.deezer.com/t/1")]

    def apple(q: str, country: str = "US") -> list[Hit]:
        raise catalogs.CatalogError("HTTP 403")

    soundcloud = [Hit("soundcloud", 0, "Artist A", "First Song", 0, url="https://soundcloud.com/a/first")]
    monkeypatch.setattr(catalogs, "deezer", deezer)
    monkeypatch.setattr(catalogs, "apple", apple)
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")
    monkeypatch.setattr(sc_api, "search", lambda token, q: go.wait(5) and soundcloud)
    page._cache.clear()
    page._asked.clear()
    page._resting.clear()
    client = login(create_app(settings), "timon", admin=False)
    assert 'hx-get="/discover/results"' in client.get("/search").text
    r = client.get("/discover/results", params={"q": "first song"})
    html = r.text
    assert r.headers["HX-Replace-Url"] == "/search?q=first+song"  # the address bar keeps the search page
    assert "Deezer and SoundCloud still answering" in html and html.count("<li") == 1  # (on none of timon's lists)
    assert 'hx-get="/discover/results?q=first+song&amp;more=1&amp;only=all"' in html
    go.set()
    html = client.get("/discover/results", params={"q": "first song", "more": 1}).text
    assert "Apple Music did not answer" in html and "more=" not in html
    assert html.count('<li class="discover-item') == 1  # the library's song, Deezer's and SoundCloud's hit of it
    assert 'href="https://www.deezer.com/t/1"' in html and 'href="https://soundcloud.com/a/first"' in html
    assert 'class="get-here"' in html and "In your library" not in html and "Download" not in html
    client.get("/discover/results", params={"q": "first song", "more": 1})
    assert len(asked) == 2  # Apple Music failed: asked again
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    page._resting.clear()  # Apple Music failed: it rested
    client.get("/discover/results", params={"q": "First  Song", "more": 1})
    client.get("/discover/results", params={"q": "first song"})
    assert len(asked) == 3  # every source answered: kept (the same query, any case or spacing)
    assert "Type a few more letters" in client.get("/discover/results", params={"q": "x"}).text


def test_search_sections_and_filters(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Search has three sections: artists (the library's and Deezer's as one), songs (the library's at once, a
    SoundCloud file the catalogues lack too, the catalogues' joining; one the library has shows once, as its row)
    and the library's playlists. A filter shows its section alone and stays in the address."""
    import threading

    from echolot.services import deezer
    from echolot.web import create_app
    from echolot.web import discover as page

    go = threading.Event()
    hits = [
        Hit("deezer", 0, "Uploader", "Trance Tune", 400, url="https://www.deezer.com/track/5"),
        Hit("deezer", 1, "DJ X", "Trance Anthem", 300, url="https://www.deezer.com/track/6"),
    ]
    artist = {"id": "77", "name": "Trance Artist", "fans": 1000, "releases": 3, "picture": "https://i/a.jpg"}
    monkeypatch.setattr(catalogs, "deezer", lambda q: go.wait(5) and hits)
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    monkeypatch.setattr(page, "_soundcloud", lambda request, con, user_id: lambda q: [])
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: go.wait(5) and [artist])
    for kept in (page._cache, page._resting, page._asked, page._artist_cache, page._artists_asked):
        kept.clear()
    client = login(create_app(settings), "owner")
    html = client.get("/discover/results", params={"q": "trance"}).text
    assert 'data-player-song="soundcloud:1001"' in html and "Trance Anthem" not in html  # the library's at once
    assert 'href="/lists/soundcloud:someone/sets/trance"' in html and 'class="lib-card"' in html
    assert "/artists/77" not in html and "more=1" in html
    go.set()
    html = client.get("/discover/results", params={"q": "trance", "more": 1}).text
    assert html.count(">Trance Tune</div>") == 1 and 'href="https://www.deezer.com/track/5"' in html
    assert html.index("Trance Tune") < html.index("Trance Anthem") and ">Download</span>" in html
    assert 'href="/artists/77"' in html and "Trance Artist" in html and "more=" not in html
    assert html.index('id="found-artists"') < html.index('id="found-songs"') < html.index('id="found-playlists"')
    r = client.get("/discover/results", params={"q": "trance", "only": "songs"})
    assert r.headers["HX-Replace-Url"] == "/search?q=trance&only=songs"
    assert 'id="found-songs"' in r.text and "found-artists" not in r.text and "found-playlists" not in r.text
    html = client.get("/discover/results", params={"q": "trance", "only": "playlists"}).text
    assert 'id="found-playlists"' in html and "found-songs" not in html and "found-artists" not in html
    html = client.get("/discover/results", params={"q": "trance", "only": "artists"}).text
    assert 'id="found-artists"' in html and "found-songs" not in html and "found-playlists" not in html
    page_html = client.get("/search", params={"q": "trance", "only": "artists"}).text
    assert 'value="artists" checked' in page_html and 'value="all" checked' not in page_html
    monkeypatch.setattr(catalogs, "deezer", lambda q: [])
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: [])
    html = client.get("/discover/results", params={"q": "zzqx", "more": 1}).text
    assert "No songs, artists or playlists found for “zzqx”." in html
    html = client.get("/discover/results", params={"q": "zzqx", "only": "playlists"}).text
    assert "None of your playlists matches “zzqx”." in html


def test_a_slow_source_joins_in_the_second_answer(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Search's second answer shows what came within FIRST. A source still answering goes on, and the page's third
    answer has its songs too: each source asked once."""
    import threading

    from echolot.web import create_app
    from echolot.web import discover as page

    go, asked = threading.Event(), []

    def slow(q: str) -> list[Hit]:
        asked.append(q)
        go.wait(5)
        return [Hit("soundcloud", 0, "Artist S", "Slow Song", 0, url="https://soundcloud.com/s/slow")]

    quick = [Hit("deezer", 0, "Artist D", "Quick Song", 0, url="https://www.deezer.com/t/2")]
    monkeypatch.setattr(catalogs, "deezer", lambda q: quick)
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    monkeypatch.setattr(page, "_soundcloud", lambda request, con, user_id: slow)
    monkeypatch.setattr(page, "FIRST", 0.2)
    for kept in (page._cache, page._resting, page._asked):
        kept.clear()
    client = login(create_app(settings), "timon", admin=False)
    html = client.get("/discover/results", params={"q": "song"}).text
    assert "Slow Song" not in html and "more=1" in html  # the library's at once, and what came by then
    html = client.get("/discover/results", params={"q": "song", "more": 1}).text
    assert "Quick Song" in html and "Slow Song" not in html and "SoundCloud still answering" in html
    assert 'hx-get="/discover/results?q=song&amp;more=2&amp;only=all"' in html
    go.set()
    html = client.get("/discover/results", params={"q": "song", "more": 2}).text
    assert "Quick Song" in html and "Slow Song" in html and "still answering" not in html and "more=1" not in html
    assert asked == ["song"]


def test_soundcloud_without_a_login_is_searched_quickly(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without any SoundCloud login yt-dlp searches, not spaced like a download. Its hits link the songs' pages,
    with their pictures and plays."""
    import subprocess

    from echolot.services import ytdlp
    from echolot.web import discover as page

    found = {"url": "https://api.soundcloud.com/tracks/1", "webpage_url": "https://soundcloud.com/a/s"}
    found |= {"title": "Artist A - Song", "uploader": "uploads", "duration": 200.5, "view_count": 10**7}
    found |= {"release_year": 2024, "thumbnails": [{"url": "https://i1.sndcdn.com/artworks-x-original.jpg"}]}
    ran = []

    def run(self, args: list[str], stop=None, timeout: float = 3600, gentle: bool = True):
        ran.append((args, gentle))
        return subprocess.CompletedProcess(args, 0, json.dumps(found) + "\n", "")

    monkeypatch.setattr(ytdlp.YtDlp, "run", run)
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: None)
    state = types.SimpleNamespace(vault=None, settings=settings)
    [hit] = page._soundcloud(types.SimpleNamespace(app=types.SimpleNamespace(state=state)), None, None)("song")
    assert (hit.artist, hit.title, hit.url, hit.year) == ("Artist A", "Song", "https://soundcloud.com/a/s", "2024")
    assert hit.cover == "https://i1.sndcdn.com/artworks-x-t300x300.jpg" and hit.known == 1.0
    assert ran == [(["--flat-playlist", "-j", f"scsearch{page.SC_FOUND}:song"], False)]


def test_a_deezer_preview_comes_at_a_fresh_address(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """A kept preview address expires: Search asks for the track's current one, which the audio follows."""
    from echolot.web import create_app

    def track(track_id: str) -> dict[str, str]:
        if track_id != "42":
            raise catalogs.CatalogError("no data")
        return {"preview": "https://cdnt-preview.dzcdn.net/fresh.mp3"}

    monkeypatch.setattr(catalogs, "track", track)
    client = login(create_app(settings), "timon", admin=False)
    r = client.get("/discover/preview", params={"track": "42"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://cdnt-preview.dzcdn.net/fresh.mp3"
    assert client.get("/discover/preview", params={"track": "7"}, follow_redirects=False).status_code == 404
    assert client.get("/discover/preview", params={"track": "x/../1"}, follow_redirects=False).status_code == 422


def test_a_players_search_and_hearts(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """A player's search gets Navidrome's songs, then Discover hits the library lacks, marked "♥ to add".
    A heart wishes the hit (with Deezer's ISRC) and passes only library ids on to Navidrome."""
    from fastapi.testclient import TestClient

    from echolot import db
    from echolot.settings import sources
    from echolot.web import create_app, subsonic
    from echolot.web import discover as page

    library = {"id": "nd1", "title": "First Song", "artist": "Artist A"}
    calls: list[tuple[str, list[tuple[str, str]]]] = []

    def navidrome(con, method: str, params: list[tuple[str, str]]) -> tuple[int, str, bytes]:
        calls.append((method, params))
        good = ("t", "good") in params
        body: dict = {"status": "ok" if good else "failed"}
        if good and method == "search3.view":
            body["searchResult3"] = {"song": [library]}
        return 200, "application/json", json.dumps({"subsonic-response": body}).encode()

    cover = "https://img/new.jpg"
    new_song = Hit("deezer", 1, "New Artist", "New Song", 215, "New Album", "https://www.deezer.com/track/9")
    new_song.preview, new_song.cover = "https://p/9", cover
    deezer = [Hit("deezer", 0, "Artist A", "First Song", 200), new_song]
    monkeypatch.setattr(subsonic, "_navidrome", navidrome)
    monkeypatch.setattr(catalogs, "deezer", lambda q: deezer)
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    monkeypatch.setattr(catalogs, "track", lambda track_id: {"isrc": "USAB12345678", "preview": "https://p/9b"})
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: None)
    monkeypatch.setattr(page, "_soundcloud", lambda request, con, user_id: lambda q: [])
    monkeypatch.setattr(subsonic, "_preview", lambda hit: b"ID3 preview")
    monkeypatch.setattr(subsonic, "_picture", lambda url: (b"JPEG", "image/jpeg"))
    page._cache.clear()
    page._asked.clear()
    page._resting.clear()
    client = TestClient(create_app(settings))
    triggered: list[str] = []
    monkeypatch.setattr(client.app.state.worker, "trigger", lambda name, only=None: triggered.append(name))
    who = {"u": "owner", "t": "good", "s": "salt", "v": "1.16.1", "c": "Feishin", "f": "json"}

    def search() -> list[dict]:
        found = client.get("/rest/search3.view", params={**who, "query": "new song", "songCount": 20}).json()
        return found["subsonic-response"]["searchResult3"]["song"]

    songs = search()
    assert [s["title"] for s in songs] == ["First Song", "New Song"]
    new = songs[1]
    sid = new["id"]
    assert sid.startswith("ex-") and new["album"] == "♥ to add · Deezer · 30 s preview"
    assert new["artists"][0]["name"] == "New Artist · ♥ to add" and new["artist"] == "New Artist · ♥ to add"
    assert (new["duration"], new["coverArt"], "year" in new) == (30, f"{sid}~new", False)
    paged = client.get("/rest/search3.view", params={**who, "query": "new song", "songOffset": 20}).json()
    assert len(paged["subsonic-response"]["searchResult3"]["song"]) == 1  # later pages: Navidrome's only
    xml = client.get("/rest/search3", params={**who, "f": "xml", "query": "new song"})
    assert xml.headers["content-type"].startswith("application/json")  # (passed on as Navidrome answered)
    art = client.get("/rest/getCoverArt.view", params={**who, "id": new["coverArt"]})
    assert art.headers["content-type"] == "image/svg+xml" and "data:image/jpeg;base64,SlBFRw==" in art.text
    assert ">30s</text>" in art.text and "#1f6bcf" in art.text  # the preview's mark, the "+" badge

    wrong = client.get("/rest/star.view", params={**who, "t": "bad", "id": sid}).json()
    assert wrong["subsonic-response"]["error"]["code"] == 40
    calls.clear()
    starred = client.get("/rest/star.view", params=[*who.items(), ("id", sid), ("id", "nd1")]).json()
    assert starred["subsonic-response"]["status"] == "ok"
    assert [m for m, _ in calls] == ["star.view"] and ("id", "nd1") in calls[0][1]  # (login checked: cover)
    assert ("id", sid) not in calls[0][1]  # Navidrome gets its own song only
    assert triggered == ["search_new", "library"]
    con = db.connect(settings.db_path)
    key = "discover:" + sid.removeprefix("ex-")
    listed = con.execute("SELECT song_key FROM list_songs WHERE list_key = 'discover:wished:1'").fetchall()
    row = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
    assert [r[0] for r in listed] == [key] and (row["service"], row["length"], row["isrc"]) == (
        "discover",
        215,
        "USAB12345678",
    )
    assert row["url"] == "https://www.deezer.com/track/9" and row["file"] is None
    assert "discover" not in sources.as_config(con, 1)  # Echolot's own list, not in the configuration
    assert [s.title for s in sources.user_lists(con, 1) if s.service == "discover"] == ["Downloads"]
    (again,) = [s for s in search() if s["id"] == sid]
    assert again["starred"] and again["artist"] == "New Artist · on its way" and again["coverArt"] == f"{sid}~wished"
    detail = client.get("/rest/getSong.view", params={**who, "id": sid}).json()["subsonic-response"]
    assert detail["song"]["album"] == "On its way · Deezer · 30 s preview"
    mine = login(client.app, "owner").get("/search").text
    assert "Downloads" in mine and "Waits for the next search" in mine
    with con:
        con.execute("UPDATE songs SET file = 'New Artist/New Artist - New Song.flac' WHERE key = ?", (key,))
    detail = client.get("/rest/getSong.view", params={**who, "id": sid}).json()["subsonic-response"]
    assert detail["song"]["artist"] == "New Artist · in your library"
    monkeypatch.setattr(subsonic, "_token_user", lambda con, header: "owner" if header == "Bearer jwt" else None)
    native = client.get(f"/rest/navidrome/song/{sid}", headers={"x-nd-authorization": "Bearer jwt"}).json()
    assert (native["id"], native["starred"], native["participants"]["artist"][0]["name"]) == (
        sid,
        True,
        "New Artist · in your library",
    )
    assert client.get(f"/rest/navidrome/song/{sid}").status_code == 401
    played = client.get("/rest/stream.view", params={**who, "id": sid})
    assert (played.content, played.headers["content-type"]) == (b"ID3 preview", "audio/mpeg")  # (no file there yet)
    (settings.library_dir / "New Artist").mkdir(parents=True, exist_ok=True)
    (settings.library_dir / "New Artist" / "New Artist - New Song.flac").write_bytes(b"fLaC whole")

    async def transcoded(path: str) -> AsyncIterator[bytes]:
        yield b"MP3 of " + Path(path).read_bytes()

    monkeypatch.setattr(subsonic, "_mp3", transcoded)
    played = client.get("/rest/stream.view", params={**who, "id": sid})  # here: the library's file, never the preview
    assert (played.content, played.headers["content-type"]) == (b"MP3 of fLaC whole", "audio/mpeg")
    here = client.get("/rest/getSong.view", params={**who, "id": sid}).json()["subsonic-response"]["song"]
    assert (here["album"], here["duration"]) == ("In your library · Deezer", 215)
    client.get("/rest/unstar.view", params={**who, "id": sid})
    assert not con.execute("SELECT 1 FROM list_songs WHERE list_key = 'discover:wished:1'").fetchone()
    con.close()
    assert "Waits for the next search" not in login(client.app, "owner").get("/discover").text
    gone = client.get("/rest/getSong", params={**who, "f": "", "id": "ex-0000"})
    assert 'code="70"' in gone.text and gone.text.startswith("<?xml")  # XML when not asked for JSON


def test_get_on_the_page_and_the_wished_progress(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Get wishes a result and starts its search. The Wished list is the page's one poll: it shows where each song
    is (queued, each stage of its fetch, in the library and then playable, not found and why, in Review, waiting)
    and answers the results' songs on their way out of band. It polls fast while a song is fetched, slower while
    one waits for its job, and stops when nothing will change soon. ▶ plays a preview, else SoundCloud's player,
    and a song in the library its file."""
    from echolot import db
    from echolot.jobs import acquire
    from echolot.library import catalog
    from echolot.web import create_app
    from echolot.web import discover as page

    new_song = Hit("deezer", 0, "New Artist", "New Song", 215, "New Album", "https://www.deezer.com/track/9")
    new_song.preview = "https://p/9"
    sc_only = Hit("soundcloud", 1, "Other Artist", "Edit", 300, url="https://soundcloud.com/o/edit")
    monkeypatch.setattr(catalogs, "deezer", lambda q: [new_song])
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    monkeypatch.setattr(catalogs, "track", lambda track_id: {"isrc": "USAB12345678"})
    monkeypatch.setattr(page, "_soundcloud", lambda request, con, user_id: lambda q: [sc_only])
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")  # (SoundCloud's API: in the first answer)
    page._cache.clear()
    page._asked.clear()
    page._resting.clear()
    client = login(create_app(settings), "owner")
    runs: dict[str, types.SimpleNamespace] = {}
    requested: set[str] = set()
    monkeypatch.setattr(client.app.state.worker, "state", lambda: (runs, requested))
    monkeypatch.setattr(client.app.state.worker, "trigger", lambda name, only=None: requested.add(name) or True)
    html = client.get("/discover/results", params={"q": "new song", "more": 1, "only": "songs"}).text
    assert 'data-player-src="https://p/9" data-kind="preview"' in html  # a preview first (a loose match too: Songs)
    assert 'data-player-src="https://soundcloud.com/o/edit" data-kind="soundcloud"' in html  # else SoundCloud's player
    assert "data-player-song" not in html
    assert html.count('class="get-box get-download"') == 2 and ">Download</span>" in html and "Get" not in html
    con = db.connect(settings.db_path)
    sid = con.execute("SELECT id FROM discover_songs WHERE data LIKE '%New Song%'").fetchone()[0]
    other = con.execute("SELECT id FROM discover_songs WHERE data LIKE '%Other Artist%'").fetchone()[0]
    key, other_key = "discover:" + sid.removeprefix("ex-"), "discover:" + other.removeprefix("ex-")

    def poll(*shown: str) -> str:
        return client.get("/discover/wished", params={"shown": list(shown)}).text

    def oob(html: str, sid: str, what: str = "get") -> str:
        """The out-of-band answer for a result (its Get state, or its ▶: play), after the Wished list: up to the
        next answer."""
        rest = html.split("</section>", 1)[1].split(f'id="{what}-{sid}" hx-swap-oob="morph"', 1)[1]
        return rest.split(' hx-swap-oob="morph"', 1)[0]

    def item(html: str, sid: str) -> str:
        """A song's row on the Wished list."""
        return html.split(f'id="wished-{sid}"', 1)[1].split("</li>", 1)[0]

    got = client.post(f"/discover/{sid}/get")
    assert got.headers["HX-Trigger"] == "wished" and requested == {"search_new", "library"}
    assert f'id="get-{sid}"' in got.text and "On its way" in got.text
    assert f'name="shown" value="{sid}"' in got.text  # on its way: the poll asks for it
    wished = poll(sid)
    assert "Waiting for its search" in wished and "every 5s" in wished  # waiting for its job: the slow poll
    assert "On its way" in oob(wished, sid)
    results = client.get("/discover/results", params={"q": "new song", "only": "songs"})
    assert results.headers["HX-Trigger"] == "wished"  # (the poll starts, should it not run)
    assert f'name="shown" value="{sid}"' in results.text and results.text.count('class="get-box get-download"') == 1

    requested.discard("search_new")
    runs["search_new"] = types.SimpleNamespace(fetching={key: {"stage": "searching", "done": 0, "total": 0}})
    wished = poll(sid)
    assert "Searching Soulseek" in wished and "every 2s" in wished and "get-busy sweep" in item(wished, sid)
    assert 'class="echo' not in wished and " busy" not in wished  # (a plain bar: no mark, no spinner)
    assert "Searching" in oob(wished, sid) and 'class="echo' not in oob(wished, sid)  # (a plain badge)
    runs["search_new"].fetching[key] = {"stage": "downloading", "done": 2_000_000, "total": 8_000_000}
    wished = poll(sid)
    assert "Downloading · 2 MB of 8 MB" in wished and "--done: 25%" in item(wished, sid)
    assert "25 %" in oob(wished, sid) and "--done: 25%" in oob(wished, sid)
    runs["search_new"].fetching[key] = {"stage": "checking", "done": 0, "total": 0}
    wished = poll(sid)
    assert "Checking the audio" in wished and "--done: 100%" in wished
    runs["search_new"].fetching[key] = {"stage": "filing", "done": 0, "total": 0}
    assert "Adding it to your library" in poll(sid) and "Adding" in oob(poll(sid), sid)

    path, now = "New Artist/New Artist - New Song.flac", datetime.now().isoformat(timespec="seconds")
    with con:  # filed (filing.file_into: its files row and event) while the run tags it, then matches (acquire.filed)
        con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, 1, 1, 215, 900)", (path,))
        con.execute("INSERT INTO events (ts, action, path, song) VALUES (?, 'new', ?, ?)", (now, path, key))
    wished = poll(sid)
    assert "Adding it to your library" in wished and "every 2s" in wished  # (not in the library before it plays)
    runs.clear()  # the run over, the file not matched yet: in the library, and its ▶ once it plays the file
    wished = poll(sid)
    assert ">Added</span>" in item(wished, sid) and "every 5s" in wished  # (it asks until the file plays)
    assert "data-player-s" not in item(wished, sid) and "get-busy" not in item(wished, sid)  # (no preview)
    assert ">Added</span>" in oob(wished, sid) and f'name="shown" value="{sid}"' in oob(wished, sid)
    assert "data-player-s" not in oob(wished, sid, "play")  # nor the result's ▶
    found = client.get("/discover/results", params={"q": "new song", "only": "songs"}).text
    assert ">Added</span>" in found and "data-player-s" not in found.split(f'id="play-{sid}"')[1].split("</span>")[0]
    catalog.match_song(con, key)  # (acquire.filed)
    assert con.execute("SELECT file FROM songs WHERE key = ?", (key,)).fetchone()[0] == path
    wished = poll(sid)
    assert f'data-player-song="{key}"' in item(wished, sid) and "every" not in wished  # its file plays: done
    assert f'data-player-song="{key}"' in oob(wished, sid, "play") and 'name="shown"' not in oob(wished, sid)
    found = client.get("/discover/results", params={"q": "new song", "only": "songs"}).text
    in_library = 'class="get-here"' in found and f'data-player-song="{key}"' in found
    assert in_library and 'data-player-src="https://p/9"' not in found
    assert f'data-player-song="{key}"' in client.post(f"/discover/{sid}/get").text  # (Get again: its ▶ too)
    requested.clear()
    with con:  # an upgrade filed at another path, the old file retired, not matched yet: no ▶ until it is
        con.execute("UPDATE files SET path = 'New Artist/New Artist - New Song.opus' WHERE path = ?", (path,))
    wished = poll(sid)
    assert ">Added</span>" in item(wished, sid) and "data-player-s" not in item(wished, sid) and "every 5s" in wished
    catalog.match_song(con, key)
    assert "New Song.opus" in con.execute("SELECT file FROM songs WHERE key = ?", (key,)).fetchone()[0]
    assert f'data-player-song="{key}"' in item(poll(sid), sid)
    with con:  # a Library upkeep after the filing did not match it: not in the library after all, no more asking
        con.execute("UPDATE songs SET file = NULL WHERE key = ?", (key,))
        sql = "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES ('library', ?, ?, 1, '')"
        con.execute(sql, ("2999-01-01T00:00:00", "2999-01-01T00:00:01"))
    wished = poll(sid)
    assert ">Added</span>" not in item(wished, sid) and "get-here" not in item(wished, sid) and "every" not in wished

    client.post(f"/discover/{other}/get")
    with con:
        sql = "INSERT INTO attempts (song_key, tries, last_try, result) VALUES (?, 1, ?, ?)"
        con.execute(sql, (other_key, int(time.time()), json.dumps({"results": 12, "fits": 0, "tried": []})))
    requested.add("fallback")
    wished = poll(other)
    assert "Not on Soulseek · YouTube and SoundCloud next" in wished and "every 5s" in wished
    runs["fallback"] = types.SimpleNamespace(fetching={other_key: {"stage": "soundcloud", "done": 0, "total": 0}})
    assert "Searching SoundCloud" in poll(other) and "Searching" in oob(poll(other), other)
    requested.clear()
    runs.clear()
    wished = poll(other)
    assert "12 results on Soulseek, none fit</button> · again in" in wished and "every" not in wished
    assert "at=tried" in wished and ">Not found</span>" in oob(wished, other)  # what was tried, in the song's panel
    monkeypatch.setattr(page, "_review", lambda request, con: {other_key})
    wished = poll(other)
    assert "A download of another length waits in Review." in wished and 'href="/review"' in oob(wished, other)
    with con:
        con.execute("DELETE FROM attempts")
        sql = "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES ('search_new', ?, ?, ?, ?)"
        con.execute(sql, ("2026-01-01T00:00:00", "2026-01-01T00:01:00", 0, "Soulseek not logged in"))
    assert "Waits for the next search" in poll()  # neither searched nor asked for: the evening search takes it
    with con:
        con.execute("UPDATE jobs SET finished = '2999-01-01T00:00:00' WHERE name = 'search_new'")
    assert "The search failed · Echolot tries again later" in poll()
    assert "get-&lt;" not in client.get("/discover/wished", params={"shown": "<b>"}).text  # (only ids)

    gone = client.post(f"/discover/{other}/forget", data={"shown": other}).text
    assert "Other Artist" not in gone.split("</section>")[0]
    assert f'hx-post="/discover/{other}/get"' in oob(gone, other)  # the result offers Get again
    client.post(f"/discover/{sid}/forget")
    assert not con.execute("SELECT 1 FROM discover_likes").fetchone()
    con.close()

    run = types.SimpleNamespace(fetching={})
    acquire.track(run, "k", "downloading", 10, 100)
    assert run.fetching == {"k": {"stage": "downloading", "done": 10, "total": 100}}
    acquire.track(run, "k", None)
    assert run.fetching == {}


def test_search_takes_links_and_the_menu(settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    """Search is the start page: a playlist link offers to sync it, a track link searches that song. Pins
    the menu, the account page's sections and the redirects from old addresses."""
    from echolot.web import create_app
    from echolot.web import discover as page
    from echolot.web import sources as sources_page

    monkeypatch.setattr(sources_page, "_preview", lambda con, request, service, url: ("Trance Set", "https://i/c.jpg"))
    monkeypatch.setattr(catalogs, "deezer", lambda q: [Hit("deezer", 0, "Artist Z", "Track Z", 200)])
    monkeypatch.setattr(catalogs, "apple", lambda q, country="US": [])
    monkeypatch.setattr(page, "_soundcloud", lambda request, con, user_id: lambda q: [])
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")  # (SoundCloud's API: in the first answer)
    asked, track = [], page._track
    monkeypatch.setattr(page, "_track", lambda request, con, url: asked.append(url) or ("Artist Z", "Track Z"))
    page._cache.clear()
    page._asked.clear()
    page._resting.clear()
    client = login(create_app(settings), "owner")
    html = client.get("/search", params={"q": "https://soundcloud.com/someone/sets/trance-set"}).text
    url = "https://soundcloud.com/someone/sets/trance-set"
    assert "Trance Set" in html and 'action="/sources/follow"' in html and f'value="{url}"' in html
    assert 'name="at" value="link"' in html and "Sync</button>" in html  # the Playlists cards' button
    card = {"key": "soundcloud:someone/sets/trance-set", "service": "soundcloud", "url": url, "at": "link"}
    html = client.post("/sources/follow", data=card | {"mode": "playlist"}, headers={"HX-Request": "true"}).text
    assert 'class="link-card"' in html and "Synced</span>" in html and 'class="as-playlist" aria-pressed="true"' in html
    con = db.connect(settings.db_path)
    assert con.execute("SELECT title FROM lists WHERE key = ?", (card["key"],)).fetchone()[0] == "Trance Set"
    con.close()
    assert "Synced</span>" in client.get("/discover/results", params={"q": url}).text  # synced already
    html = client.get("/discover/results", params={"q": "https://soundcloud.com/artist-z/track-z"}).text
    assert "From your link: <b>Artist Z – Track Z</b>" in html and "Track Z" in html
    assert asked == ["https://soundcloud.com/artist-z/track-z"]
    monkeypatch.setattr(page, "_track", lambda request, con, url: None)
    assert "Not a playlist link" in client.get("/discover/results", params={"q": "https://example.com/x"}).text
    monkeypatch.setattr(deezer, "_get", lambda url: {"title": "Track Z", "artist": {"name": "Artist Z"}, "asked": url})
    monkeypatch.setattr(page, "_track", track)
    html = client.get("/discover/results", params={"q": "https://www.deezer.com/en/track/42"}).text
    assert "From your link: <b>Artist Z – Track Z</b>" in html
    old_new = (
        ("/discover?q=x", "/search?q=x"),
        ("/sources", "/sync"),
        ("/accounts", "/sync"),
        ("/playlists", "/sync"),
        ("/stats", "/quality"),
    )
    for old, new in old_new:
        r = client.get(old, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, new), old
    nav = client.get("/missing").text
    pages = ("Home", "Library", "Artists", "Review", "Missing", "Sync", "Quality", "Jobs", "History", "Changes")
    assert all(f'<span class="label">{n}</span>' in nav for n in pages)  # the sidebar
    assert '<a href="/missing" aria-current="page" title="Missing' in nav and 'class="tabbar"' in nav  # (phones)
    assert ">Server settings</a>" in nav and "Inbox" not in nav and "Stats" not in nav
    account = client.get("/account").text
    assert 'id="recorders"' in account and 'id="tokens"' in account and 'aria-label="Your account"' not in account
    for old, new in (("/account/recorders", "/account#recorders"), ("/account/tokens", "/account#tokens")):
        r = client.get(old, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, new), old
    playlists = client.get("/sync").text
    assert "Connect Spotify" in playlists and 'id="soundcloud"' in playlists and "By link" in playlists
    assert 'id="soulseek-client"' in client.get("/settings").text


def test_search_shows_the_catalogues_results_only(settings, login) -> None:
    """Search has no box of the songs on your lists any more: its results say which are in the library."""
    from echolot.web import create_app

    client = login(create_app(settings))
    assert client.get("/discover/own", params={"q": "first"}).status_code == 404
    page = client.get("/search", params={"q": "first song"}).text
    assert "On your lists" not in page and 'id="discover-results"' in page
