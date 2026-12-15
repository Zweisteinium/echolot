"""Followed artists (library/artists, jobs/lists.artists): a release's songs of the artist, one song per recording,
their own songs or all, Deezer's answers, the job reading only what changed, the artists followed on Spotify
offered one by one, the search order, and the pages: Search, Playlists, the list's rule."""

import json
import threading
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from test_deezer import answers

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire, lists
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import artists, spotify_links, takes
from echolot.services import deezer, spotify
from echolot.settings import sources
from echolot.settings.sources import ConfigError
from echolot.settings.vault import Vault
from echolot.web import create_app, held
from echolot.web import discover as discover_page

AID = "293585"
URL = f"https://www.deezer.com/artist/{AID}"
KEY = f"artist:deezer:{AID}"


def song(sid: str, title: str, length: int = 200, isrc: str | None = None, aid: str = AID, **more) -> dict:
    """A release's song as deezer.release_songs gives it."""
    out = {"id": sid, "title": title, "artist": "Avicii" if aid == AID else "Other", "artist_id": aid}
    return out | {"length": length, "isrc": isrc, "position": more.get("position", 1), "disc": 1, "readable": True}


# ---------------------------------------------------------------- library/artists


def test_a_release_gives_the_artists_songs() -> None:
    """An album gives the artist's songs and those crediting them; a single or a short release all its songs
    (shared with another main artist); a long one mostly of others only theirs of SEGMENT s or more; a cut from a
    DJ mix none, nor a radio show's episode (its songs share a title part naming no variant)."""
    album = [song("1", "Mine"), song("2", "Theirs", aid="9"), song("3", "Other Song (feat. Avicii)", aid="9")]
    album += [song(str(n), f"Filler {n}") for n in range(4, 8)]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "album", album)] == ["1", "3", "4", "5", "6", "7"]
    single = [song("1", "Duet", aid="9"), song("2", "Duet (Instrumental)", aid="9")]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "single", single)] == ["1", "2"]
    show = [song(str(n), f"Track {n}", aid="9") for n in range(10)] + [song("a", "Shout Out", 20), song("b", "Hit")]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "compile", show)] == ["b"]
    mix = [song(str(n), f"Track {n} (Mixed)") for n in range(8)]
    assert artists.of_release(AID, "Avicii", "album", mix) == []
    episode = [song(str(n), f"Track {n} (ASOT 1307)") for n in range(8)]
    assert artists.of_release(AID, "Avicii", "album", episode) == []  # (a radio show's)
    for part in ("Remastered 2011", "feat. Aloe Blacc", "Avicii By Avicii", "Live at Wembley"):
        album = [song(str(n), f"Track {n} ({part})") for n in range(8)]
        assert len(artists.of_release(AID, "Avicii", "album", album)) == 8, part
    kept = {"id", "title", "artist", "length", "isrc", "position", "disc"}  # (as artist_releases keeps them)
    assert set(artists.of_release(AID, "Avicii", "single", single)[0]) == kept


def release(rid: str, title: str, kind: str, released: str | None, songs: list[dict]) -> dict:
    """An artist_releases row."""
    return {"release": rid, "title": title, "kind": kind, "released": released, "songs": json.dumps(songs)}


def test_one_song_per_recording() -> None:
    """The same ISRC at the same length, or the same title within LENGTH s, is one song; its place is its earliest
    release's, the newest first; a known song, then one of an ISRC the library has, then the plain title stands
    for it."""
    picked = lambda s: {k: s[k] for k in ("id", "album", "released")}  # noqa: E731
    single = release("10", "Wake Me Up", "single", "2013-06-17", [song("1", "Wake Me Up (Radio Edit)", 247, "SE1")])
    album = release("11", "True", "album", "2013-09-13", [song("2", "Wake Me Up", 247, "SE1"), song("3", "Hey", 255)])
    again = release("12", "Best Of", "compile", "2017-01-01", [song("4", "Hey", 256), song("5", "Hey", 300)])
    got = artists.songs_of([album, again, single])
    assert [picked(s) for s in got] == [
        {"id": "5", "album": "Best Of", "released": "2017-01-01"},  # (Hey, 45 s longer: another recording)
        {"id": "3", "album": "True", "released": "2013-09-13"},  # (and its re-release a second longer)
        {"id": "2", "album": "True", "released": "2013-09-13"},  # (the single's ISRC: the plain title stands)
    ]
    assert got[0]["tracks"] == 2 and got[0]["release"] == "12" and got[0]["kind"] == "compile"
    assert [s["id"] for s in artists.songs_of([album, again, single], known={"deezer:4"})] == ["5", "4", "2"]
    first = release("20", "Hey", "single", "2013-01-01", [song("6", "Hey", 255, "SE7")])
    later = release("21", "True", "album", "2013-09-13", [song("7", "Hey", 256, "SE8")])
    assert [s["id"] for s in artists.songs_of([first, later])] == ["6"]  # (one title, one recording)
    assert [s["id"] for s in artists.songs_of([first, later], isrcs={"se-8"})] == ["7"]  # (the library's ISRC)


def test_their_own_songs_or_all() -> None:
    """own takes a song's originals, else one edit (the radio edit first), and holds remixes and other edits;
    all takes everything; a choice wins either way."""
    kinds = {"Levels": "original", "Levels (Radio Edit)": "edit", "Levels - Skrillex Remix": "version"}
    kinds |= {"Song (Pt. 2)": "original", "Song (feat. X)": "original", "Song - Live": "version"}
    kinds |= {"Song (Extended Mix)": "edit", "Song (From the Movie)": "original", "Song (Acoustic)": "version"}
    kinds |= {"Wake Me Up (Avicii By Avicii)": "version"}
    assert {title: artists.kind_of(title) for title in kinds} == kinds
    titles = ["Levels", "Levels (Radio Edit)", "Levels (Skrillex Remix)", "Fade (Extended Mix)", "Fade (Radio Edit)"]
    songs = [{"title": t} for t in titles]
    none = [None] * len(songs)
    assert artists.whys("own", songs, none) == [None, "skip", "skip", "skip", None]
    assert artists.whys("all", songs, none) == none
    assert artists.whys("own", songs, [None, None, "keep", None, "out"]) == [None, "skip", None, "skip", "out"]


def test_an_artist_found_by_name() -> None:
    found = [{"id": "1", "name": "Avicii Tribute", "fans": 9}, {"id": "2", "name": "AVICII", "fans": 5}]
    assert artists.match("Avicii", [*found, {"id": "3", "name": "avicii", "fans": 50}])["id"] == "3"
    assert artists.match("Tiësto", found) is None


def test_spotify_follows_are_offered_one_by_one(settings: Settings) -> None:
    """Each artist a user follows on Spotify is looked up on Deezer once (again if Deezer did not answer); one
    turned down or followed is not offered again; one no longer followed there goes."""
    con = db.connect(settings.db_path)
    asked: list[str] = []

    def find(name: str) -> str | None:
        asked.append(name)
        if name == "Busy":
            raise LookupError("no answer")
        return {"Avicii": AID, "Kygo": "4768753"}.get(name)

    follows = [{"id": "s1", "name": "Avicii", "picture": "p"}, {"id": "s2", "name": "Kygo"}]
    follows += [{"id": "s3", "name": "Unknown"}, {"id": "s4", "name": "Busy"}]
    with con:
        assert artists.remember_follows(con, 1, follows, find) == 3
    assert [r["name"] for r in artists.suggestions(con, 1)] == ["Avicii", "Kygo"] and artists.unmatched(con, 1) == 1
    with con:
        assert artists.remember_follows(con, 1, follows, find) == 0
        artists.decide(con, 1, "s2", "skip")
    assert asked == ["Avicii", "Kygo", "Unknown", "Busy", "Busy"]
    sources.add_list(con, 1, URL, playlist=False)
    assert artists.suggestions(con, 1) == []  # (Avicii followed here, Kygo turned down)
    with con:
        artists.remember_follows(con, 1, follows[1:2], find)
    assert [r[0] for r in con.execute("SELECT spotify_id FROM artist_suggestions WHERE user_id = 1")] == ["s2"]
    con.close()


# ---------------------------------------------------------------- Deezer and the configuration


def test_deezers_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """An artist; their releases (the album search adds older ones of theirs, without a date); a release's songs
    with their version in the title."""
    api, page = deezer.API, f"limit={deezer.PAGE}"
    track = {"id": 5, "title": "Levels", "title_version": "(Radio Edit)", "duration": 199, "isrc": "SE1"}
    track |= {"artist": {"id": int(AID), "name": "Avicii"}, "track_position": 2, "disk_number": 1}
    facts = {"id": int(AID), "name": "Avicii", "nb_fan": 7, "nb_album": 2, "picture_medium": "p"}
    single = {"id": 11, "title": "Levels", "record_type": "single", "release_date": "2011-10-28"}
    found = [{"id": 11, "artist": {"id": int(AID)}}, {"id": 12, "title": "Old", "record_type": "ep", "artist": facts}]
    found.append({"id": 13, "title": "Other", "artist": {"id": 9}})  # (another artist of the name)
    tracks = [track, track | {"id": 6, "title": "Levels (Radio Edit)"}, track | {"readable": False}]
    pages = {f"{api}/artist/{AID}": [facts], f"{api}/artist/{AID}/albums?{page}": [{"data": [single]}]}
    pages[f"{api}/search/album?q=artist%3A%22Avicii%22&{page}"] = [{"data": found}]
    answers(monkeypatch, pages | {f"{api}/album/11/tracks?{page}": [{"data": tracks}]})
    assert deezer.artist(AID) == {"id": AID, "name": "Avicii", "picture": "p", "fans": 7, "releases": 2, "url": URL}
    old = {"id": "12", "title": "Old", "kind": "ep", "released": None}
    levels = {"id": "11", "title": "Levels", "kind": "single", "released": "2011-10-28"}
    assert deezer.releases(AID, "Avicii") == [levels, old]
    got = deezer.release_songs("11")
    first = {"id": "5", "title": "Levels (Radio Edit)", "artist": "Avicii", "artist_id": AID, "length": 199}
    assert got[0] == first | {"isrc": "SE1", "position": 2, "disc": 1, "readable": True}
    assert got[1]["title"] == "Levels (Radio Edit)" and got[2]["readable"] is False


def test_an_artist_in_the_configuration() -> None:
    """A Deezer artist link is an artist to follow, without a playlist unless asked."""
    assert sources.parse_url(f"https://www.deezer.com/de/artist/{AID}?app_id=1") == ("artist", URL)
    got = sources.check({"artists": [URL, {"url": URL.replace(AID, "1"), "playlist": True}]})
    other = ("artist:deezer:1", "artist", True)
    assert [(s.key, s.service, s.playlist) for s in got] == [(KEY, "artist", False), other]
    with pytest.raises(ConfigError, match="needs an artist's Deezer link"):
        sources.check({"artists": ["https://www.deezer.com/playlist/1"]})


# ---------------------------------------------------------------- the job


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Avicii on Deezer: their releases and each one's songs; `read` lists the releases whose songs were asked."""
    levels = {"id": "10", "title": "Levels", "kind": "single", "released": "2011-10-28"}
    true = {"id": "11", "title": "True", "kind": "album", "released": "2013-09-13"}
    early = {"id": "12", "title": "Early", "kind": "ep", "released": None}  # (only the search found it)
    songs = {"10": [song("1", "Levels", 199, "SE1"), song("2", "Levels (Skrillex Remix)", 280, "SE2")]}
    songs["11"] = [song("3", "Wake Me Up", 247, "SE3"), song("4", "Hey Brother", 255, "SE4", position=2)]
    songs["12"] = [song("5", "First", 300)]
    state: dict = {"read": [], "listed": 0, "releases": [levels, true, early], "songs": songs}

    def artist(aid: str) -> dict:
        n = len(state["releases"])
        return {"id": aid, "name": "Avicii", "picture": "https://img/avicii", "fans": 9, "releases": n, "url": URL}

    def releases(aid: str, name: str) -> list[dict]:
        state["listed"] += 1
        return list(state["releases"])

    def release_songs(rid: str) -> list[dict]:
        state["read"].append(rid)
        return state["songs"][rid]

    monkeypatch.setattr(deezer, "artist", artist)
    monkeypatch.setattr(deezer, "releases", releases)
    monkeypatch.setattr(deezer, "release", lambda rid: {"released": "2008-05-01"})
    monkeypatch.setattr(deezer, "release_songs", release_songs)
    monkeypatch.setattr(lists.spotify, "Spotify", NoSpotify)
    return state


class NoSpotify:
    def __init__(self, *args) -> None:
        raise spotify.SpotifyError("Spotify is not connected.")


def run_artists(settings: Settings) -> tuple[str, Run]:
    r = Run(BY_NAME["artists"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return lists.artists(r), r


def test_an_artists_songs_and_what_changed(settings: Settings, api: dict) -> None:
    """The first read takes every release's songs: one per recording, the newest release first, the remix held by
    the default rule. Then the same count of releases reads nothing for a week; a new one is read alone; the rule
    all takes the remix; an artist nobody follows any more leaves nothing behind."""
    con = db.connect(settings.db_path)
    assert run_artists(settings)[0] == "no followed artists"
    sources.add_list(con, 1, URL, playlist=False)
    lists.sync_table(con)
    message, run = run_artists(settings)
    assert message == "1 lists, 1 changed; 4 new songs to search" and "search_new" in run.after
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, (KEY,))] == ["deezer:3", "deezer:4", "deezer:1", "deezer:5"]
    held = "SELECT song_key, why FROM list_held WHERE list_key = ?"
    assert [tuple(r) for r in con.execute(held, (KEY,))] == [("deezer:2", "skip")]
    row = con.execute("SELECT artist, artists, album, released, track, tracks, url FROM songs WHERE key = 'deezer:4'")
    assert tuple(row.fetchone()) == ("Avicii", '["Avicii"]', "True", "2013-09-13", 2, 2, f"{lists.TRACK}4")
    assert con.execute("SELECT released FROM songs WHERE key = 'deezer:5'").fetchone()[0] == "2008-05-01"
    title, snapshot = con.execute("SELECT title, snapshot FROM lists WHERE key = ?", (KEY,)).fetchone()
    assert title == "Avicii" and snapshot.startswith("3 ")
    assert sorted(api["read"]) == ["10", "11", "12"] and api["listed"] == 1
    assert run_artists(settings)[0] == "1 lists, 0 changed" and api["listed"] == 1  # (the same count)
    api["releases"].insert(0, {"id": "13", "title": "New", "kind": "single", "released": "2026-12-01"})
    api["songs"]["13"] = [song("6", "New Song", 180, "SE6")]
    assert run_artists(settings)[0] == "1 lists, 1 changed; 1 new songs to search"
    assert api["read"][3:] == ["13"] and con.execute(listed, (KEY,)).fetchone()[0] == "deezer:6"
    with con:  # (a week on: listed again whatever the count)
        con.execute("UPDATE lists SET snapshot = '4 2026-01-01' WHERE key = ?", (KEY,))
    run_artists(settings)
    assert api["listed"] == 3 and api["read"][4:] == []  # (no release read twice)
    takes.set_rule(con, KEY, "all", None)
    assert takes.apply(con, KEY) == ({"deezer:2"}, set())
    sources.remove_list(con, 1, KEY)
    lists.sync_table(con)
    run_artists(settings)
    assert con.execute("SELECT count(*) FROM artist_releases").fetchone()[0] == 0
    con.close()


def test_the_search_takes_the_lists_songs_first(settings: Settings, api: dict) -> None:
    """Songs only followed artists have come after the lists' songs, ARTIST_BATCH a run; a song a list has too is
    a list's song. Spotify is asked about one of theirs only once Soulseek did not find it."""
    con = db.connect(settings.db_path)
    sources.add_list(con, 1, URL, playlist=False)
    lists.sync_table(con)
    run_artists(settings)
    missing = acquire._missing(con)
    flags = [r["artist_only"] for r in missing]
    assert flags == sorted(flags) and flags[-1] == 1 and flags[0] == 0  # (the collection's lists first)
    only = [r for r in missing if r["artist_only"]]
    assert {r["key"] for r in only} == {"deezer:1", "deezer:3", "deezer:4", "deezer:5"}
    room = [2]
    assert acquire._admit(missing, room) == [r for r in missing if not r["artist_only"]] + only[:2] and room == [0]
    pick = f"SELECT s.key FROM songs s WHERE {spotify_links.SEARCHED_FIRST} AND s.key LIKE 'deezer:%'"
    assert [r[0] for r in con.execute(pick)] == []
    with con:
        con.execute("INSERT INTO attempts (song_key, tries, last_try) VALUES ('deezer:3', 1, 1)")
    assert [r[0] for r in con.execute(pick)] == ["deezer:3"]
    con.close()


def test_artists_followed_on_spotify(settings: Settings, api: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job keeps each connected user's Spotify follows as suggestions, found on Deezer by name; a login
    without the permission is noted for the page."""
    follows = [{"id": "s1", "name": "Avicii", "picture": None}]
    state = {"scope": False}

    class Fake:
        def __init__(self, con, vault, uid) -> None:
            pass

        def followed_artists(self) -> list[dict]:
            if state["scope"]:
                raise spotify.SpotifyScope("Connect Spotify again to see the artists you follow there.")
            return follows

    monkeypatch.setattr(lists.spotify, "Spotify", Fake)
    monkeypatch.setattr(deezer, "search_artists", lambda q: [{"id": AID, "name": "Avicii", "fans": 9}])
    con = db.connect(settings.db_path)
    assert run_artists(settings)[0] == "no followed artists; 1 artists followed on Spotify to look at"
    assert [r["deezer_id"] for r in artists.suggestions(con, 1)] == [AID]
    state["scope"] = True
    run_artists(settings)
    assert db.get_meta(con, f"{lists.FOLLOWS}1") == lists.NO_PERMISSION
    con.close()


# ---------------------------------------------------------------- the pages


def test_follow_an_artist_from_search(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search shows the artists it names with Follow and the choice of their songs; following one sets the rule
    for everyone, starts the job, and the card says so; a Deezer or Spotify artist link shows their card."""
    found = [{"id": AID, "name": "Avicii", "picture": "p", "fans": 9, "releases": 3, "url": URL}]
    found += [{"id": "2", "name": "Avicii Tribute Band", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    found += [{"id": "3", "name": "Someone Else", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    found += [{"id": "4", "name": "Avicii & Someone", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: found)
    monkeypatch.setattr(discover_page, "search", lambda *a, **k: ([], {}))
    discover_page._artist_cache.clear()
    client = login(create_app(settings))
    page = client.get("/discover/results", params={"q": "avicii"}).text
    assert "Avicii Tribute Band" in page and "Someone" not in page and "Remixes too" in page  # (nor their duet)
    assert "9 fans · 3 releases" in page and "Nothing found" not in page
    data = {"key": KEY, "service": "artist", "url": URL, "mode": "songs", "at": "artist", "takes": "all"}
    card = client.post("/sources/follow", data=data, headers={"HX-Request": "true"}).text
    assert "Following" in card and "All their songs" in card and 'name="takes"' not in card
    assert takes.rule_of(db.connect(settings.db_path), KEY).takes == "all"
    assert "artists" in client.app.state.worker.requested
    again = client.post("/sources/follow", data=data | {"mode": "songs"}, headers={"HX-Request": "true"}).text
    assert "Following" in again  # (followed already: the playlist switch, no error)
    page = client.get("/discover/results", params={"q": f"https://www.deezer.com/en/artist/{AID}"}).text
    assert "Artist on" in page and "Following" in page and "Manage them under" in page
    con = db.connect(settings.db_path)
    assert [s.key for s in sources.user_lists(con, 1) if s.service == "artist"] == [KEY]
    con.close()


def test_artists_on_the_playlists_page(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Playlists page has an Artists section: those followed as cards, those followed on Spotify offered
    with Follow and No thanks; one turned down can be offered again; a pasted artist link follows them."""
    client = login(app := create_app(settings))
    assert 'id="artists"' in client.get("/playlists").text
    assert login(app, "timon", admin=False).get("/sources/artists").status_code == 200  # (every user's)
    con = db.connect(settings.db_path)
    with con:
        follows = [{"id": "s1", "name": "Kygo", "picture": None}, {"id": "s2", "name": "Nobody"}]
        artists.remember_follows(con, 1, follows, lambda name: "4768753" if name == "Kygo" else None)
    section = client.get("/sources/artists").text
    assert "Artists you follow show up here" in section and "You follow on Spotify" in section
    assert "Kygo" in section and "1 of them is not on Deezer." in section and 'value="skip"' in section
    htmx = {"HX-Request": "true"}
    section = client.post("/sources/artists/offer", data={"choice": "skip", "spotify_id": "s1"}, headers=htmx).text
    assert "Kygo" not in section and "You turned down 1." in section
    section = client.post("/sources/artists/offer", data={"choice": "again"}, headers=htmx).text
    assert "Kygo" in section
    r = client.post("/sources/add", data={"url": f"https://www.deezer.com/fr/artist/{AID}"}, follow_redirects=False)
    assert "Following+Avicii" in r.headers["location"]
    assert takes.rule_of(con, KEY).takes == "own"
    section = client.get("/sources/artists").text
    assert "Avicii" in section and "Their own songs" in section
    con.close()


def test_an_artists_rule_on_their_list(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The list page asks own songs or all; saving it sorts the list again. Of many songs left out it lists the
    first LEFT_SHOWN, all on request, folded until then (their songs first)."""
    con = db.connect(settings.db_path)
    sources.add_list(con, 1, URL, playlist=False)
    lists.sync_table(con)
    run_artists(settings)
    client = login(create_app(settings))
    page = client.get(f"/lists/{KEY}").text
    assert "Their own songs" in page and "Open on Deezer" in page and 'name="longest"' not in page
    assert "another version of their song" in page and '<details class="held-left">' in page
    assert 'data-remember="lists-artist"' in client.get("/library").text  # (the Library's group of them)
    monkeypatch.setattr(held, "LEFT_SHOWN", 0)
    assert "Show all 1</a>" in client.get(f"/lists/{KEY}").text
    assert "Skrillex Remix" in (page := client.get(f"/lists/{KEY}?left=all").text) and 'held-left" open' in page
    assert client.post("/held/rule", data={"key": KEY, "takes": "songs"}).status_code == 400
    r = client.post("/held/rule", data={"key": KEY, "takes": "all"}, follow_redirects=False)
    assert r.status_code == 303 and takes.rule_of(con, KEY).takes == "all"
    assert con.execute("SELECT count(*) FROM list_held WHERE list_key = ?", (KEY,)).fetchone()[0] == 0
    con.close()
