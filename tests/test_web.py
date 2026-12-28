import json
import re
import time
import urllib.parse
from collections.abc import Callable

import pytest
from conftest import published
from fastapi.testclient import TestClient

from echolot import __version__, db
from echolot.config import Settings
from echolot.jobs import schedule
from echolot.library import filing, history, recording, spotify_links
from echolot.library.filing import Paths
from echolot.services import soundcloud, spotify
from echolot.settings import options
from echolot.web import cache, create_app, playlist, stats
from echolot.web import sources as sources_web

OWNER = 1  # conftest: the owner of the small collection


@pytest.fixture
def client(settings: Settings, login: Callable[..., TestClient]) -> TestClient:
    return login(create_app(settings))  # no `with`: the worker thread stays off


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    page = client.get("/")
    build = re.search(r'data-build="(\w{10})"', page.text)
    assert build and page.headers["cache-control"] == "no-cache"  # (an open app compares the two: static/player.js)
    state = {"status": "ok", "version": __version__, "commit": "", "build": build[1], "worker": "down"}  # (not started)
    assert response.json() == state
    assert response.headers["server-timing"].startswith("app;dur=")  # (web/timing.py)


def test_overview(client: TestClient, settings: Settings) -> None:
    assert "<b>Jobs stopped</b>" in client.get("/stats").text  # (no worker: the client starts none)
    published(settings)
    html = client.get("/stats").text
    assert 'hx-get="/jobs/now"' in html and ">With lyrics</div>" not in html  # (no file looked at for lyrics)
    assert "<b>Jobs paused</b>" in html  # the sidebar's jobs line comes with the page
    assert '<button type="button" popovertarget="add-music"' in html and "Record from Spotify" in html  # Add music
    assert "Quality by playlist" in html and "Playlist A" in html and 'href="/lists/spotify:playlist:BBB222"' in html
    assert "no playlist" in html and 'data-remember="lists-spotify">' in html  # folded at first
    jobs = client.get("/jobs").text
    assert (
        "Run now" in jobs and "Resume" in jobs and '<a href="/jobs" aria-current="page"' in jobs
    )  # paused since the takeover
    assert "Jobs paused" in client.get("/jobs/now").text


def test_sizes_and_shares() -> None:
    """Sizes in the fitting unit (TB with two decimals); shares round down, so 100.0 only when complete."""
    from echolot.web import format

    assert [format.size(b) for b in (5e8, 146.4e9, 9.3456e12)] == ["500 MB", "146.4 GB", "9.35 TB"]
    cases = ((4682, 5605), (1, 5605), (5604, 5605), (0, 5), (5, 5), (1, 0))
    assert [format.share(*a) for a in cases] == ["83.5", "< 0.1", "99.9", "0.0", "100.0", "0.0"]


def test_names_fit_their_column() -> None:
    """A long word may break (after - _ . / and every 15 letters), a shorter one not; the text stays escaped. A
    wide character counts two letters."""
    from echolot.web import format

    assert format.breakable("Kids (2026 Trance Rework) <b>") == "Kids (2026 Trance Rework) &lt;b&gt;"
    long = format.breakable("Supercalifragilistic_Extended_Mix & more")
    assert long == "Supercalifragil<wbr>istic_<wbr>Extended_<wbr>Mix &amp; more"
    assert str(long).replace("<wbr>", "") == "Supercalifragilistic_Extended_Mix &amp; more"
    assert [format.width(t) for t in ("Abba", "夜に駆ける", "🔥 x", None)] == [4, 10, 4, 0]


def test_overview_growth_graph(client: TestClient, settings: Settings) -> None:
    """Graphs load from /quality/graphs: none without a snapshot; with one, from it to now, the last point
    being the current value."""
    con = db.connect(settings.db_path)
    with con:
        con.execute("DELETE FROM snapshots")
    con.close()
    page = client.get("/stats").text
    assert "data-graphs" in page and '<figure class="growth"' not in page and "/quality/graphs?" in page
    html = client.get("/quality/graphs").text
    assert "starts with the first hourly snapshot" in html and '<figure class="growth"' not in html
    con = db.connect(settings.db_path)
    history.snapshot(con)
    with con:
        con.execute("UPDATE snapshots SET ts = '2026-09-27T10:00:00Z'")
        con.execute("UPDATE snapshots SET value = 1 WHERE metric = 'library_files'")  # (one file then)
    con.close()
    html = client.get("/library/graphs").text  # (a Quality page from before it moved)
    assert html.count('<figure class="growth') == 3 and 'name="growth" value="quality"' in html
    con = db.connect(settings.db_path)
    files = stats.overview(con)["library_files"]
    con.close()
    assert 'data-panel="size" hidden' in html and f'<span class="figure">{files} files</span>' in html  # everyone's
    assert "&#34;1 files&#34;" in html and f">+{files - 1} files</span>" in html  # one file at the snapshot
    assert "data-stack" in html and 'class="band q-lossless"' in html  # the quality over time, its tiers as bands
    assert 'class="line also"' in html and "on the playlists</p>" in html  # the listed songs beside the files


def test_graphs_for_a_stretch_of_time(client: TestClient, settings: Settings) -> None:
    """A range chip or a dragged stretch limits the graphs (plus the point before); the shown tab stays."""
    con = db.connect(settings.db_path)
    history.snapshot(con)
    with con:
        con.execute("UPDATE snapshots SET ts = '2026-09-01T10:00:00Z'")
    history.snapshot(con, force=True)
    with con:
        con.execute("UPDATE snapshots SET ts = '2026-10-01T10:00:00Z' WHERE ts > '2026-09-02'")
    con.close()
    html = client.get("/quality/graphs", params={"range": "7d", "show": "quality"}).text
    assert (
        'data-graphs data-range="7d"' in html
        and 'value="quality" checked' in html
        and 'data-panel="songs" hidden' in html
    )
    assert 'data-range="7d" aria-pressed="true"' in html
    stretch = {"from": "2026-09-20T00:00:00.000Z", "to": "2026-10-05T00:00:00.000Z"}
    html = client.get("/quality/graphs", params=stretch).text
    assert 'data-range=""' in html and "20 Sep – 5 Oct" in html and "aria-pressed" not in html
    assert "1 Sep" in html  # the point before the stretch
    html = client.get("/quality/graphs", params={"from": "nonsense", "to": "2026-10-05"}).text
    assert 'data-range="all"' in html  # not a stretch: all of it


def test_best_ring(client: TestClient, settings: Settings) -> None:
    """The Best ring sums to the wanted songs and sits behind the quality ring's toggle."""
    con = db.connect(settings.db_path)
    try:
        tiers = dict((k, n) for k, _, n in stats.best_tiers(con, OWNER))
        mine, args = stats._mine(con, OWNER)
        wanted, have = con.execute(f"SELECT count(*), count(file) FROM wanted s WHERE {mine}", args).fetchone()
    finally:
        con.close()
    assert sum(tiers.values()) == wanted and tiers["best"] + tiers["better"] == have
    html = client.get("/quality").text
    assert 'data-ring="best" hidden' in html and 'value="best"' in html and "At their best" in html
    assert 'data-ring="files">' in html and 'data-ring="songs" hidden' in html  # Files first, Songs and Best behind
    assert "1 fake FLAC counted as lossy" in html and "Seems wiped off the internet :(</span>" in html


def test_missing(client: TestClient) -> None:
    html = client.get("/missing").text
    assert "Gone Song" in html and "Locked" in html
    assert "Greyed out</span>" in html
    html = client.get("/missing", params={"list": "soundcloud:someone/likes"}).text
    assert "Locked" in html and "Gone Song" not in html


def test_missing_tells_the_songs_wiped_off_the_internet(client: TestClient, settings: Settings) -> None:
    """A song gone from Spotify and searched for everywhere in vain is marked, and Missing shows it alone or
    leaves it out; the Songs ring counts it apart from the songs still searched for."""
    con = db.connect(settings.db_path)
    with con:
        con.execute("DELETE FROM attempts")
        con.execute("INSERT INTO attempts (song_key, tries, last_try, last_fallback) VALUES ('spotify:s3', 12, 1, 1)")
    con.close()
    mark = "Seems wiped off the internet :("
    html = client.get("/missing").text
    assert mark in html and "Wiped off the internet" in html and "Gone Song" in html and "Locked" in html
    wiped = client.get("/missing", params={"show": "wiped"}).text
    assert "Gone Song" in wiped and "Locked" not in wiped
    searching = client.get("/missing", params={"show": "searching"}).text
    assert "Gone Song" not in searching and "Locked" in searching
    ring = client.get("/quality").text
    assert '"name">Still searching<' in ring and f'"name">{mark}<' in ring


def test_list_page(client: TestClient, settings: Settings) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET url = 'https://soundcloud.com/up/trance-tune' WHERE key = 'soundcloud:1001'")
    con.close()
    html = client.get("/lists/soundcloud:someone/sets/trance").text
    assert '<a href="https://soundcloud.com/up/trance-tune" target="_blank" rel="noopener">Trance Tune</a>' in html
    assert client.get("/lists/nope").status_code == 404


def test_a_recording_twice_in_a_list(client: TestClient, settings: Settings) -> None:
    """A recording listed twice (two releases, same file or ISRC) is marked as the same song, not shown twice."""
    rows = [
        {"position": 0, "key": "s:a", "file": "A/A - Song.flac", "isrc": "X1"},
        {"position": 1, "key": "s:y", "file": None, "isrc": "Y1"},
        {"position": 2, "key": "s:a2", "file": "A/A - Song.flac", "isrc": "X2"},  # another release, the same file
        {"position": 3, "key": "s:y2", "file": None, "isrc": "Y-1"},  # missing twice: the same ISRC
        {"position": 4, "key": "s:b", "file": "B/B - Other.flac", "isrc": None},
        {"position": 5, "key": "s:z", "file": None, "isrc": None},
        {"position": 6, "key": "s:z", "file": None, "isrc": None},  # the same song again
    ]
    assert stats.same_as(rows) == {2: 0, 3: 1, 6: 5}
    con = db.connect(settings.db_path)
    with con:
        file = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
        con.execute(
            "INSERT INTO songs (key, service, artist, title, length, file) "
            "VALUES ('spotify:s1b', 'spotify', 'Somebody', 'First Song', 200, ?)",
            (file,),
        )
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:playlist:AAA111', 1, 'spotify:s1b')"
        )
    con.close()
    html = client.get("/lists/spotify:playlist:AAA111").text
    assert 'class="same"' in html and "same song as #1, another release" in html


def test_a_page_opened_from_another_leads_back_there(client: TestClient) -> None:
    """A list's or song's page names the page it was opened from in its back link, the query kept, and the menu
    stays there; without one (a bookmark, another site) it leads to Library. The error page and Missing's
    buttons go back there too."""

    def crumb(html: str) -> str:
        return html.split('class="crumb" ')[1].split("</a>")[0]

    lst, here = "/lists/spotify:playlist:AAA111", "http://testserver"
    html = client.get(lst, headers={"Referer": f"{here}/library"}).text
    assert crumb(html) == 'href="/library" data-back>Library' and 'href="/library" aria-current="page"' in html
    assert 'href="/sync" aria-current' not in html
    html = client.get(lst, headers={"Referer": f"{here}/missing?list=x&show=wiped"}).text
    assert crumb(html) == 'href="/missing?list=x&amp;show=wiped" data-back>Missing'
    assert crumb(client.get(lst, headers={"Referer": f"{here}/sync"}).text).endswith(">Sync")
    assert crumb(client.get(lst, headers={"Referer": "https://example.com/playlists"}).text).endswith(">Library")
    assert crumb(client.get(lst).text).endswith(">Library")
    other = {"Referer": f"{here}/lists/spotify:likes:1?q=a"}  # (another playlist: its title, the filter kept)
    assert crumb(client.get(lst, headers=other).text) == 'href="/lists/spotify:likes:1?q=a" data-back>Liked Songs'
    assert crumb(client.get(lst, headers={"Referer": f"{here}{lst}?q=a"}).text).endswith(">Library")  # (itself)
    assert crumb(client.get(lst, headers={"Referer": f"{here}/lists/nope"}).text).endswith(">Library")
    html = client.get(lst, headers={"Referer": f"{here}/artists/27"}).text
    assert crumb(html) == 'href="/artists/27" data-back>Artist' and 'href="/artists" aria-current="page"' in html
    assert crumb(client.get(lst, headers={"Referer": f"{here}/song?key=x"}).text).endswith(">Song")
    named = {"Referer": f"{here}/artists/named?name=Daft%20Punk"}  # (an artist nobody follows: the name)
    assert crumb(client.get(lst, headers=named).text).endswith(">Daft Punk")
    song = client.get("/song", params={"key": "spotify:s1"}, headers={"Referer": f"{here}/review"}).text
    assert crumb(song).endswith(">Review") and 'href="/review" aria-current="page"' in song
    gone = client.get("/lists/nope", headers={"Referer": f"{here}/library", "Accept": "text/html"})
    assert gone.status_code == 404 and "data-back>Library</a>" in gone.text
    missing = {"Referer": f"{here}/missing?list=x&show=wiped"}
    r = client.post("/songs/spotify:s1/search", headers=missing, follow_redirects=False)
    assert r.headers["location"].startswith("/missing?list=x&show=wiped&error=")


def test_a_song_listed_twice_is_missing_once(client: TestClient, settings: Settings) -> None:
    """A list's Missing count is the songs its Missing link shows: one listed twice, or under two track ids
    with one ISRC, once; a song on two lists counts in each."""
    con = db.connect(settings.db_path)
    with con:  # Gone Song (missing, on Liked Songs and Renamed) again in Liked Songs, and its twin
        con.execute("UPDATE songs SET isrc = 'GB-AAA-26-00001' WHERE key = 'spotify:s3'")
        twin = "VALUES ('spotify:s3b', 'spotify', 'Artist C', 'Gone Song', 180, 'GBAAA2600001')"
        con.execute(f"INSERT INTO songs (key, service, artist, title, length, isrc) {twin}")
        member = "(list_key, position, song_key) VALUES ('spotify:likes:1', ?, ?)"
        con.executemany(f"INSERT INTO list_songs {member}", [(3, "spotify:s3"), (4, "spotify:s3b")])
    likes = {r["key"]: r for r in stats.lists(con)}["spotify:likes:1"]
    assert (likes["songs"], likes["have"], likes["missing"]) == (5, 2, 1)
    assert len(stats.missing(con, "spotify:likes:1")) == 1  # what its link shows
    assert stats.missing_count(con) == len(stats.missing(con))  # the sidebar's count
    con.close()
    link = '<a class="bad-text" href="/missing?list=spotify%3Alikes%3A1">1'
    assert f"{link}</a>" in client.get("/quality").text and ">Liked Songs (1)</option>" in client.get("/missing").text
    page = client.get("/lists/spotify:likes:1").text
    assert "2 in your library" in page and f"{link} to get</a>" in page


def test_a_long_list_loads_its_rows_as_the_page_scrolls(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(playlist, "ROWS", 2)
    con = db.connect(settings.db_path)
    with con:  # a fourth row, another release of the first song: marked in the second part too
        file = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
        song = "VALUES ('spotify:s1b', 'spotify', 'Artist A', 'First Song', 200, ?)"
        con.execute(f"INSERT INTO songs (key, service, artist, title, length, file) {song}", (file,))
        member = "(list_key, position, song_key) VALUES ('spotify:likes:1', 3, 'spotify:s1b')"
        con.execute(f"INSERT INTO list_songs {member}")
    con.close()
    html = client.get("/lists/spotify:likes:1").text
    assert "4 songs" in html and "First Song" in html and "Second Song" in html
    assert "Gone Song" not in html and 'hx-get="/lists/spotify:likes:1?from=2" hx-trigger="near"' in html
    rows = client.get("/lists/spotify:likes:1?from=2").text
    assert "Gone Song" in rows and "same song as #1, another release" in rows and "<html" not in rows
    assert "from=4" not in rows  # the last part
    con = db.connect(settings.db_path)
    with con:  # one left out after the first part came: the second still begins with the song after it
        con.execute("DELETE FROM list_songs WHERE list_key = 'spotify:likes:1' AND position = 0")
    con.close()
    assert "Gone Song" in client.get("/lists/spotify:likes:1?from=2").text


def test_a_list_page_finds_its_songs(client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A list's filter searches all of its songs (not just the rows shown): words at a word's start, any case,
    or its missing or lossy songs; the filter's own request gets the rows alone, and scrolling keeps it."""
    monkeypatch.setattr(playlist, "ROWS", 1)
    monkeypatch.setattr(playlist, "FILTER_FROM", 0)
    html = client.get("/lists/spotify:likes:1", params={"q": "second"}).text
    assert 'class="list-filter"' in html and 'value="second"' in html and "Second Song" in html
    rows = client.get("/lists/spotify:likes:1", params={"q": "SECOND"}, headers={"HX-Target": "list-rows"}).text
    assert "Second Song" in rows and "First Song" not in rows
    rows = client.get("/lists/spotify:likes:1", params={"show": "missing"}, headers={"HX-Target": "list-rows"}).text
    assert "Gone Song" in rows and "First Song" not in rows and "<html" not in rows
    rows = client.get(
        "/lists/spotify:likes:1", params={"q": "song", "show": "lossy"}, headers={"HX-Target": "list-rows"}
    ).text
    assert "First Song" in rows and "Gone Song" not in rows and "from=1&amp;q=song&amp;show=lossy" in rows
    assert "No song matches “nothing”." in client.get("/lists/spotify:likes:1?q=nothing").text


def test_activity(client: TestClient) -> None:
    html = client.get("/activity").text
    assert "Artist A – First Song" in html and ">Added</span>" in html and ">Soulseek</span>" in html
    html = client.get("/activity", params={"kind": "rejected"}).text
    assert "Gone Song" in html and "First Song" not in html and ">Another artist</span>" in html


def test_activity_names_the_list_a_song_came_from(client: TestClient) -> None:
    """Mine: the list's service and title; everyone's: who follows it (its other lists on hover)."""
    origin = '<div class="origin" title="Liked Songs, Playlist A">{} · Liked Songs</div>'
    assert origin.format("Spotify") in client.get("/activity").text
    assert client.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
    assert origin.format("owner") in client.get("/activity").text


@pytest.mark.parametrize(
    ("why", "source", "ext", "fake", "was"),
    [  # "genuine lossless" replaced a lossy or fake file; by hand (Replace anyway) even a genuine FLAC
        ("replaced by genuine lossless", "soulseek", "mp3", None, ("lossy-high", 320)),
        ("replaced by genuine lossless", "soulseek", "flac", None, ("fake", 320)),
        ("replaced by hand", "manual", "opus", None, ("lossy-high", 320)),
        ("replaced by hand", "manual", "flac", 0, ("lossless", 320)),
        ("replaced by hand", "mitschnitt", "flac", 1, ("fake", 320)),  # marked when it was removed
    ],
)
def test_activity_upgrade_is_one_entry(
    settings: Settings, why: str, source: str, ext: str, fake: int | None, was: tuple
) -> None:
    """An upgrade and the file it replaced are one entry (from -> to), for everyone and the song's user."""
    con = db.connect(settings.db_path)
    old = f"Artist A/Artist A - First Song.{ext}"
    columns = "ts, action, path, ext, bytes, kbps, reason, fake, source, song, artist, title"
    retired = ("retired", f"/music/inbox/replaced/2026-09-30/{old}", ext, 8000000, 320, f"{why} (was {old})", fake)
    upgrade = ("upgrade", "Artist A/Artist A - First Song.flac", "flac", 30000000, 900, None, 0)
    with con:
        sql = f"INSERT INTO events ({columns}) VALUES ('2026-09-30T10:00:00', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        con.execute(sql, (*retired, None, None, None, None))
        con.execute(sql, (*upgrade, source, "spotify:s1", "Artist A", "First Song"))
    for uid in (None, OWNER):
        first, *rest = stats.activity(con, uid=uid)
        assert (first["label"], first["was"], first["quality"]) == ("Upgraded", was, ("lossless", 900))
        assert first["was_bytes"] == 8000000 and not any(a["label"] == "Removed" for a in rest)
    con.close()


def test_activity_a_merge_of_the_same_audio_is_one_entry(settings: Settings) -> None:
    """A merge of the same audio (link plus removed file, recordings.merge_same) is one entry."""
    con = db.connect(settings.db_path)
    kept, gone = "Artist A/Artist A - First Song - Edit.flac", "Artist A/Artist A - FIRST SONG (EDIT).m4a"
    columns = "ts, action, path, ext, reason, song, artist, title"
    with con:
        sql = f"INSERT INTO events ({columns}) VALUES ('2026-10-19T12:00:00', ?, ?, ?, ?, ?, ?, ?)"
        why = f"same recording as {kept} (the same audio, 0.993)"
        con.execute(sql, ("linked", kept, "flac", why, "soundcloud:1", "Artist A", "FIRST SONG (EDIT)"))
        con.execute(sql, ("retired", f"/music/inbox/replaced/{gone}", "m4a", f"the same audio as {kept} (was {gone})",
                          None, None, None))  # fmt: skip
    first, *rest = stats.activity(con)
    assert (first["label"], first["note"]) == (
        "Linked",
        "Same audio as Artist A - First Song - Edit · its own file removed",
    )
    assert not any(a["label"] == "Removed" and "FIRST SONG (EDIT)" in a["song"] for a in rest)
    con.close()


def test_jobs(client: TestClient) -> None:
    response = client.post("/jobs/library/run", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/jobs?ok=")
    assert set(client.app.state.worker.requested) == {"library"}
    assert client.post("/jobs/nope/run").status_code == 404
    html = client.post("/jobs/pause", data={}, headers={"HX-Request": "true"}).text  # resumes
    assert 'id="jobs"' in html and "Pause all" in html
    assert "after Spotify, YouTube and Deezer playlists" in html  # New songs search has no schedule
    jobs = {j["name"]: j for j in client.get("/api/jobs").json()["jobs"]}
    assert jobs["sync"]["schedule"] == 5 and not jobs["sync"]["running"]
    html = client.post("/jobs/sync/run", headers={"HX-Request": "true"}).text  # polled every second
    assert "starts in a moment" in html and ">Starting</span>" in html and 'hx-trigger="every 1s[' in html


def test_static_stylesheet(client: TestClient) -> None:
    assert client.get("/static/style.css").status_code == 200
    # root-relative: no http:// link on an https page behind a proxy
    assert 'href="/static/style.css?v=' in client.get("/search").text
    assert "immutable" in client.get("/static/style.css?v=1").headers["cache-control"]


def test_sources_page(client: TestClient) -> None:
    html = client.get("/sources").text
    assert "Connect Spotify" in html and "Connect SoundCloud" in html  # no accounts yet
    cards = client.get("/sources/other").text  # lists followed without an account
    assert "Playlist A" in cards and "Renamed" in cards and "Trance" in cards
    assert 'aria-pressed="false"' in cards and 'aria-pressed="true"' in cards  # songs only, songs and a playlist
    assert "<b>Sync</b>: its songs come into the library" in html and 'id="spotify-account"' in html
    assert all(f'<a href="#{s}">' in html for s in ("spotify", "soundcloud", "link"))  # the jump marks


def test_found_cards_by_kind(client: TestClient, monkeypatch) -> None:
    class FakeSpotify:
        def __init__(self, con, vault, user_id=None) -> None:
            pass

        def liked_count(self) -> int:
            return 7

        def playlists(self) -> list[dict]:
            p = {"url": "https://open.spotify.com/playlist/x", "songs": 3, "image": None, "readable": True}
            own = p | {"id": "O1", "name": "Mine", "owner": "me", "own": True, "collaborative": False}
            shared = p | {"id": "C1", "name": "Shared", "owner": "Ann", "own": False, "collaborative": True}
            return [own, shared, shared | {"id": "X1", "name": "Hers", "collaborative": False, "readable": False}]

    monkeypatch.setattr(spotify, "Spotify", FakeSpotify)
    sources_web._found.clear()
    html = client.get("/sources/found/spotify").text
    assert 'class="seg kind-filter" id="kinds-spotify" hx-swap-oob="true"' in html  # into the section's head
    assert "By others" in html and "Collaborative" in html
    assert html.count('data-kind="own"') == 2 and 'data-kind="other"' in html and "· collaborative" in html
    assert html.count('class="pl-note"') == 1  # only on the one Spotify withholds
    sources_web._found.clear()


def test_soundcloud_likes_have_their_cover(client: TestClient, monkeypatch) -> None:
    """SoundCloud has no likes cover: Echolot's own (soundcloud.LIKES_IMAGE), not the profile picture."""
    monkeypatch.setattr(soundcloud, "token_of", lambda con, vault, uid: "token")
    me = {"user": "me", "avatar": "https://i1.sndcdn.com/a.jpg", "likes": 9}
    monkeypatch.setattr(soundcloud, "me", lambda token: me)
    monkeypatch.setattr(soundcloud, "sets", lambda token: [])
    sources_web._found.clear()
    html = client.get("/sources/found/soundcloud").text
    assert f'src="{soundcloud.LIKES_IMAGE}"' in html and "sndcdn" not in html
    assert client.get(soundcloud.LIKES_IMAGE).headers["content-type"] == "image/png"
    sources_web._found.clear()


def test_lyrics_page(client: TestClient, settings: Settings) -> None:
    """Quality's lyrics figure leads to the songs whose file has lyrics, by kind, found by name."""
    con = db.connect(settings.db_path)
    mine, args = stats._mine(con, 1)
    on_file = f"SELECT s.key, s.file, s.title FROM songs s WHERE {mine} AND s.file IN (SELECT path FROM files)"
    (k1, f1, t1), (k2, f2, t2), (k3, f3, t3) = con.execute(f"{on_file} ORDER BY s.key LIMIT 3", args).fetchall()
    add = "INSERT INTO lyrics (path, song_key, state, size, mtime, checked) VALUES (?, ?, ?, 1, 1, '2026-11-27')"
    with con:
        con.executemany(add, [(f1, k1, "synced"), (f2, k2, "own"), (f3, k3, "none")])
        other = "INSERT INTO songs (key, service, artist, title, file) VALUES ('spotify:zz', 'spotify', 'X', 'Not Yours', ?)"
        con.execute(other, (f1,))  # a file two songs share, looked up as the one not on the user's lists
        con.execute("UPDATE lyrics SET song_key = 'spotify:zz' WHERE path = ?", (f1,))
    con.close()
    cache.clear()
    assert '<a class="kpi" href="/lyrics"' in client.get("/quality").text
    html = client.get("/lyrics").text
    assert t1 in html and "Not Yours" not in html  # (shown as the user's own song)
    assert 'Synced <span class="n">1</span>' in html and 'Own <span class="n">1</span>' in html and t3 not in html
    own = client.get("/lyrics", params={"kind": "own"}).text
    assert t2 in own and 'class="pill">Own</span>' in own and "accent-pill" not in own
    assert "No song matches “zzz”." in client.get("/lyrics", params={"q": "zzz"}).text


def test_missing_shows_what_was_tried(client: TestClient, settings: Settings) -> None:
    con = db.connect(settings.db_path)
    key = con.execute("SELECT key FROM wanted WHERE file IS NULL AND service = 'spotify' ORDER BY key").fetchone()[0]
    soulseek = {
        "stage": 1,
        "results": 12,
        "fits": 1,
        "rejected": {"another length": 7, "another version": 4},
        "tried": [["Song (Original Mix).mp3", "failed", "no progress (queued at the peer)"]],
    }
    youtube = {"results": 5, "fits": 0, "rejected": {"another length": 5}, "tried": []}
    drm = {"results": 1, "fits": 1, "rejected": {}, "tried": [["Song", "download failed", "DRM-protected"]]}
    near = ["youtube", "Song (Official Visualizer)", 219, "mismatch", ""]
    fallback = {"youtube": youtube, "soundcloud": drm, "near": near}
    with con:
        row = (key, json.dumps(soulseek), json.dumps(fallback))  # song_key, tries, last_try, last_fallback, results
        con.execute("INSERT OR REPLACE INTO attempts VALUES (?, 3, 1, 1, ?, ?)", row)
    con.close()
    html = client.get("/missing").text
    row = html.split(f'data-song="{key}"')[1].split("</tr>")[0]
    badges = '</svg>Greyed out</span><span class="pill" title="It fits, but SoundCloud only serves it'
    assert badges in row.replace("\n", "").replace("  ", "")  # two in a line, the third on hover
    assert '<span class="pill" title="Stalls at peers">+1</span>' in row and "Soulseek 3×" in row
    assert f'hx-get="/song?key={urllib.parse.quote(key, safe="")}&amp;at=tried"' in row  # the panel, at its searches
    assert "Last search" not in html
    html = client.get("/song", params={"key": key, "at": "tried"}, headers={"HX-Request": "true"}).text
    assert 'data-at="tried"' in html and 'id="song-part-tried"' in html
    assert "Last search: 12 results, 1 fit" in html and "7 another length, 4 another version" in html
    assert "no progress (queued at the peer)" in html and "Kept for review" in html and "3:39" in html
    assert "Stalls at peers" in html.split('class="song-panel-state"')[1].split("</div>")[0]  # every badge


def test_follow_and_stop_following(client: TestClient, settings: Settings, monkeypatch) -> None:
    card = {"key": "spotify:playlist:NEW1", "service": "spotify", "url": "https://open.spotify.com/playlist/NEW1"}
    found = [card | {"name": "New list", "owner": "you", "songs": 12, "image": ""}]
    monkeypatch.setitem(sources_web._found, ("spotify", 1), (time.time(), found))
    html = client.post("/sources/follow", data=card | {"mode": "songs"}, headers={"HX-Request": "true"}).text
    assert 'class="pl on"' in html and 'aria-pressed="false"' in html and " data-fresh>" in html
    con = db.connect(settings.db_path)
    assert con.execute("SELECT playlist FROM sources WHERE key = 'spotify:playlist:NEW1'").fetchone()[0] == 0
    assert con.execute("SELECT title FROM lists WHERE key = 'spotify:playlist:NEW1'").fetchone()[0] == "New list"
    client.post("/sources/follow", data=card | {"mode": "playlist"}, headers={"HX-Request": "true"})
    assert con.execute("SELECT playlist FROM sources WHERE key = 'spotify:playlist:NEW1'").fetchone()[0] == 1
    html = client.post("/sources/follow", data=card | {"mode": "off"}, headers={"HX-Request": "true"}).text
    assert 'class="pl"' in html and 'name="mode" value="playlist" class="follow"' in html
    assert not con.execute("SELECT 1 FROM sources WHERE key = 'spotify:playlist:NEW1'").fetchone()
    likes = {"key": "spotify:likes:1", "service": "spotify", "url": "likes", "name": "Liked Songs", "mode": "off"}
    client.post("/sources/follow", data=likes, headers={"HX-Request": "true"})
    assert con.execute("SELECT enabled FROM sources WHERE key = 'spotify:likes:1'").fetchone()[0] == 0
    con.close()
    assert set(client.app.state.worker.requested) == {"sync"}


def test_a_list_synced_names_no_other_list(client: TestClient, settings: Settings, monkeypatch) -> None:
    monkeypatch.setattr("echolot.web.sources._preview", lambda con, request, service, url: ("Mine", None))
    theirs = "spotify:playlist:THEIRS"
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (2, 'sam', '2026-12-23')")
    assert sources_web.sources.add_list(con, 2, "https://open.spotify.com/playlist/THEIRS") == theirs
    sources_web.sources.sync_table(con)
    before = con.execute("SELECT title FROM lists WHERE key = ?", (theirs,)).fetchone()[0]
    card = {"key": theirs, "service": "spotify", "url": "https://open.spotify.com/playlist/NEW2"}
    client.post("/sources/follow", data=card | {"mode": "songs"}, headers={"HX-Request": "true"})
    titles = dict(con.execute("SELECT key, title FROM lists WHERE key LIKE 'spotify:playlist:%'").fetchall())
    con.close()
    assert titles[theirs] == before != "Mine" and titles["spotify:playlist:NEW2"] == "Mine"


def test_add_by_link(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("echolot.web.sources._preview", lambda con, request, service, url: ("Their list", None))
    r = client.post("/sources/add", data={"url": "https://soundcloud.com/other/sets/techno", "mode": "songs"},
                    follow_redirects=False)  # fmt: skip
    assert "Syncing+Their+list" in r.headers["location"]
    assert "Their list" in client.get("/sources/other").text
    r = client.post("/sources/add", data={"url": "https://example.com/x"}, follow_redirects=False)
    assert "error=" in r.headers["location"] and r.headers["location"].endswith("#follow")
    page = client.get(r.headers["location"].split("#")[0]).text  # the link stays in its field
    assert 'value="https://example.com/x"' in page and 'aria-invalid="true" autofocus' in page


def test_accounts_page(client: TestClient, settings: Settings) -> None:
    """Connecting the accounts (Spotify on the Playlists page)."""
    html = client.get("/sync").text
    assert "developer.spotify.com/dashboard" in html and "http://127.0.0.1:0/accounts/spotify/callback" in html
    r = client.post("/accounts/spotify/app", data={"client_id": "short"}, follow_redirects=False)
    assert "32+characters" in r.headers["location"]
    r = client.post("/accounts/soulseek", data={"user": "me", "password": "secret pw"}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    assert "user = me\n" in (settings.daemon_dir / "daemon.conf").read_text()  # (the file: test_soulseek)
    # a pasted callback with another state is refused
    r = client.post("/accounts/spotify/paste", data={"url": "http://127.0.0.1:48721/callback?code=x&state=y"},
                    follow_redirects=False)  # fmt: skip
    assert "not+the+address+of+the+last" in r.headers["location"]


def test_spotify_login_over_https(client: TestClient, monkeypatch) -> None:
    """Behind an https proxy the redirect and the token exchange use the https address."""
    callback = "https://testserver/accounts/spotify/callback"
    html = client.get("https://testserver/accounts").text
    assert callback in html and "Spotify Premium needed" in html and "?code=" not in html
    r = client.post("/accounts/spotify/app", data={"client_id": "x" * 32, "client_secret": "s"}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    r = client.post("https://testserver/accounts/spotify/login", follow_redirects=False)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(r.headers["location"]).query)
    assert query["redirect_uri"] == [callback]
    used = []
    monkeypatch.setattr(spotify, "exchange", lambda con, vault, code, redirect, uid: used.append((redirect, uid)))
    r = client.get(f"/accounts/spotify/callback?code=c&state={query['state'][0]}", follow_redirects=False)
    assert "Spotify+connected" in r.headers["location"] and used == [(callback, 1)]  # the owner's own login


def test_connection_line(client: TestClient) -> None:
    """The sidebar's services come after the first page has loaded; a later page brings the last line and renews it."""
    first = client.get("/stats").text
    assert 'hx-get="/accounts/line"' in first and "not connected" not in first
    html = client.get("/accounts/line").text
    assert 'title="Spotify not connected"' in html and 'title="SoundCloud not connected"' in html
    assert 'title="Soulseek not reachable: ' in html and 'class="service bad tip"' in html and " free</span>" in html
    assert "hx-get" not in html  # (renewed once per page)
    later = client.get("/stats").text
    assert 'title="Spotify not connected"' in later and '"Services" hx-get="/accounts/line" hx-trigger="load"' in later


def test_a_lost_soulseek_login_shows(client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A daemon that dropped its Soulseek login shows as disconnected."""
    from echolot.services import soulseek

    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Soulseek, user="someone")
    con.close()
    state = {"ready": False, "state": "Disconnected", "flags": ["Disconnected"], "version": "", "started": ""}
    monkeypatch.setattr(soulseek.Daemon, "status", lambda self: state)
    assert "Soulseek dropped the login" in client.get("/accounts/line").text


def test_settings_save(client: TestClient, settings: Settings) -> None:
    page = client.get("/settings").text
    assert (
        "Spotify playlists" in page
        and "New songs search" not in page
        and 'name="covers_as_listed" value="1" checked' in page
    )  # (the default)
    form = {j.name: schedule.when_text(j.default) for j in schedule.JOBS} | {
        "sync": "20",
        "youtube": "0",
        "upgrade": "13:00; sat 10:00",
        "parallel": "3",
        "keep_hires": "1",
        "covers_as_listed": "1",
        "lyrics": "1",
        "versions": "reject",
        "tags": "clean",
    }
    assert 'name="versions" value="review" checked' in page  # other versions: Worth a look
    response = client.post("/settings", data=form)
    assert "Settings saved." in response.text and "covers that change" not in response.text
    con = db.connect(settings.db_path)
    rules = schedule.rules(con)
    kept, versions = options.get(con, options.Files).keep_hires, options.get(con, options.Review).versions
    con.close()
    assert (rules["sync"], rules["youtube"], rules["upgrade"]) == (20, None, ["13:00", "sat 10:00"]) and kept
    assert versions == "reject" and 'name="versions" value="reject" checked' in response.text
    off = client.post("/settings", data={k: v for k, v in form.items() if k != "covers_as_listed"})
    assert "The covers that change come next" in off.text  # the files whose cover changes (jobs/covers.resync)
    assert "covers" in client.app.state.worker.state()[1]
    con = db.connect(settings.db_path)
    files = options.get(con, options.Files)
    assert files.lyrics and not files.covers_as_listed
    con.close()
    assert 'value="3"' in client.get("/settings").text
    bad = client.post("/settings", data=form | {"youtube": "2", "sync": "every hour", "parallel": "4"})
    assert bad.status_code == 422 and "Not saved:" in bad.text  # the page as typed, the field at fault focused
    assert 'name="sync" value="every hour" aria-invalid="true" autofocus' in bad.text
    assert 'value="2"' in bad.text and 'value="4"' in bad.text  # the rest as typed too
    con = db.connect(settings.db_path)
    with con:  # a run of 3 h: the next one no sooner than a third of it after
        con.execute(
            "INSERT OR REPLACE INTO jobs (name, started, finished, ok, message) VALUES ('youtube', '2026-12-09T20:00', '2026-12-09T23:00', 1, '')"
        )
    con.close()
    bad = client.post("/settings", data=form | {"youtube": "2"})
    assert "its last run took 3 h, so runs at least 1 h apart" in bad.text
    assert 'name="youtube" value="2" aria-invalid="true"' in bad.text


def test_schedule_words(client: TestClient) -> None:
    """Each schedule field offers its recommended value, and says as it is typed what can't be saved or what a
    value risks (/settings/pace)."""
    page = client.get("/settings").text
    assert 'data-fill="when-sweep" data-value="20:00; sat,sun 15:00"' in page and "Recommended: every 5 min" in page
    r = client.post("/settings/pace/youtube", data={"youtube": "2"})
    assert '<span class="pace warn" id="pace-youtube" role="status">Each run reads every playlist' in r.text
    assert 'class="pace bad"' in client.post("/settings/pace/youtube", data={"youtube": "25:00"}).text
    fine = client.post("/settings/pace/youtube", data={"youtube": "30"}).text
    assert '<span class="pace warn" id="pace-youtube" role="status"></span>' in fine
    assert client.post("/settings/pace/export").status_code == 404  # (no schedule of its own)


def test_file_tags_setting(client: TestClient, settings: Settings) -> None:
    """A new library cleans what players show; a switch starts the File tags job, Reset asks first."""
    page = client.get("/settings").text
    assert 'name="tags" value="clean" checked' in page and 'data-was="clean"' in page  # (a new library's default)
    form = {j.name: schedule.when_text(j.default) for j in schedule.JOBS} | {"covers_as_listed": "1", "tags": "reset"}
    saved = client.post("/settings", data=form)
    assert "Settings saved. The files are reset to release info next, under Jobs." in saved.text
    assert "filetags" in client.app.state.worker.state()[1]
    con = db.connect(settings.db_path)
    assert options.get(con, options.Files).tags == "reset"
    con.close()
    assert "release info next" not in client.post("/settings", data=form).text  # (no switch: nothing to do)
    assert client.post("/settings", data=form | {"tags": "wipe"}).status_code == 422


def test_review(client: TestClient, settings: Settings) -> None:
    from echolot.library import filing

    music = settings.library_dir.parent
    paths = Paths(music)
    kept = music / "inbox" / "review" / "2026-09-27" / "Artist C - Gone Song [soulseek].flac"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"audio")
    other = kept.with_name("Artist C - Gone Song [soulseek] (2).flac")
    other.write_bytes(b"audio")
    con = db.connect(settings.db_path)
    filing.event(con, paths, "new", paths.tracks / "Artist A" / "Artist A - First Song.mp3", song="spotify:s1",
                 artist="Artist A", title="First Song", source="youtube", matched="probable",
                 found="First Song (Official Video)", tries=2)  # fmt: skip
    filing.event(con, paths, "wrong-song", kept, song="spotify:s3", artist="Artist C", title="Gone Song",
                 source="soulseek", found="Gone Song (Club Mix)", reason="title differs")  # fmt: skip
    filing.event(con, paths, "wrong-song", other, song="spotify:s3", artist="Artist C", title="Gone Song",
                 found="Requiem in D minor", reason="artist 'Artist C' not in ['Mozart']")  # fmt: skip
    with con:
        con.execute("INSERT INTO events (ts, action, path, song, artist, title) VALUES "
                    "('2026-09-27T12:00:00', 'wrong-song', '/etc/passwd', 'spotify:s3', 'Artist C', 'Gone Song')")  # fmt: skip
    ids = [r[0] for r in con.execute("SELECT id FROM events WHERE song IS NOT NULL ORDER BY id DESC LIMIT 4")][::-1]
    with con:
        con.execute("""UPDATE songs SET artists = '["Artist C", "Remixer"]' WHERE key = 'spotify:s3'""")
    html = client.get("/review").text
    assert "First Song (Official Video)" in html
    assert 'href="https://open.spotify.com/track/s1" data-app="spotify:track:s1"' in html  # desktop app first
    assert "Gone Song (Club Mix)" in html and "title differs" in html
    assert "Artist C, Remixer – Gone Song" in html  # all the wanted song's artists
    assert html.count("data-volume aria-label") == 1 and "data-mute" in html  # one volume for the page's player
    assert "/etc/passwd" not in html and "Requiem in D minor" not in html  # no near miss
    assert client.get(f"/review/{ids[1]}/audio").content == b"audio"
    assert client.get(f"/review/{ids[2]}/audio").status_code == 404
    r = client.post(f"/review/{ids[0]}", data={"decision": "accept"}, follow_redirects=False)
    assert "error=" in r.headers["location"]  # not a decision for a filed song
    client.post(f"/review/{ids[0]}", data={"decision": "wrong"})
    client.post(f"/review/{ids[1]}", data={"decision": "accept"})
    decided = {r["event_id"]: r["decision"] for r in con.execute("SELECT * FROM review_decisions")}
    assert decided == {ids[0]: "wrong", ids[1]: "accept"}
    html = client.get("/review").text
    assert "applied soon" in html and "Revert" in html
    r = client.post(f"/review/{ids[1]}/revert", follow_redirects=False)
    assert "ok=" in r.headers["location"]
    assert con.execute("SELECT count(*) FROM review_decisions").fetchone()[0] == 1
    html = client.post(f"/review/{ids[1]}", data={"decision": "discard"}, headers={"HX-Request": "true"}).text
    assert html.startswith('<article class="song-review" id="song-spotify-s3">')  # only this song's card
    assert 'class="download settled"' in html and "Revert" in html
    html = client.post(f"/review/{ids[1]}/revert", headers={"HX-Request": "true"}).text
    assert 'class="download"' in html and ">Close match</button>" in html and ">No match</button>" in html
    close = {"decision": "close", "name": "Artist A - First Song"}
    html = client.post(f"/review/{ids[1]}", data=close, headers={"HX-Request": "true"}).text
    assert "already a file in your library" in html and 'role="alert"' in html  # next to the download
    assert 'value="Artist A - First Song"' in html  # the typed name is kept
    close["name"] = " Artist C  -  Gone Song (Club Mix) "
    html = client.post(f"/review/{ids[1]}", data=close, headers={"HX-Request": "true"}).text
    assert "Close match as “Artist C - Gone Song (Club Mix)” · applied soon" in html
    con.close()


def test_a_review_card_tells_its_evidence_and_details_tell_all(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kept download says what its evidence says: a probable match by what differs in its names, the
    Soulseek user and folder it came from, the preview it was held against (its Deezer page, and to hear beside
    it). Details opens the song panel at This download: wanted and found side by side, every check."""
    music = settings.library_dir.parent
    kept = music / "inbox" / "review" / "2026-11-27" / "Artist C - Gone Song [soulseek].flac"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"audio")
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET isrc = 'GBTST2600003' WHERE key = 'spotify:s3'")
        con.execute("INSERT INTO refs VALUES ('GBTST2600003', 2132712637, 181, x'00', 0)")  # its preview on Deezer
    reason = "probable: 'Gone Song (Tiny Desk)' has the core title, but adds 'Tiny Desk'; length within 3 s "
    reason += "(not filed: soulseek probable matches need a review)"
    info = {"song": "spotify:s3", "artist": "Artist C", "title": "Gone Song", "source": "soulseek", "seconds": 181}
    info |= {"found": "Gone Song (Tiny Desk)", "reason": reason, "audio": "audio unclear (0.75)", "peer": "sw123"}
    info["peer_path"] = "@@x\\soulseek downloads\\Total Bootlegs Volume 3\\10 - Gone Song (Tiny Desk).flac"
    filing.event(con, Paths(music), "wrong-song", kept, **info)
    event = con.execute("SELECT max(id) FROM events").fetchone()[0]
    con.close()
    html = client.get("/review").text
    card = html.split('id="song-spotify-s3"')[1].split("</article>")[0]
    assert '<span class="pill ok-pill"' in card and ">Very probably the song</span>" in card
    assert "It adds “Tiny Desk”" in card
    assert "Not the song:" not in card and "from sw123 · Total Bootlegs Volume 3" in card
    preview = '<a href="https://www.deezer.com/track/2132712637" target="_blank" rel="noopener" class="warn-text">'
    assert "Preview: " + preview + "audio unclear (75 % alike) ↗</a>" in card
    assert f'data-play="/review/{event}/preview"' in card and 'class="download reference"' in card
    monkeypatch.setattr(
        "echolot.library.identity.preview", lambda isrc: b"ID3 preview" if isrc == "GBTST2600003" else None
    )
    assert client.get(f"/review/{event}/preview").content == b"ID3 preview"
    details = f'hx-get="/song?key=spotify%3As3&amp;event={event}" hx-target="#song-panel-body"'
    assert details in card
    panel = client.get("/song", params={"key": "spotify:s3", "event": event}, headers={"HX-Request": "true"}).text
    assert 'data-at="download"' in panel and 'id="song-part-download"' in panel
    part = panel.split('id="song-part-download"')[1].split("</section>")[0]
    assert "<th>Wanted</th><th>This download</th>" in part and "Total Bootlegs Volume 3" in part
    assert "user sw123" in part and "audio unclear (75 % alike)" in part.lower() and "on Deezer ↗" in part
    assert "soulseek probable matches need a review" in part  # the matcher's own words
    other = client.get("/song", params={"key": "spotify:s1", "event": event}, headers={"HX-Request": "true"}).text
    assert 'id="song-part-download"' not in other  # not that song's download


def test_a_review_card_links_the_preview_on_apple_music(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where Deezer has no preview, the download was held against Apple Music's (found by the song's names): the
    card and the song panel link it, and it plays (AAC). An ISRC written with dashes finds it too."""
    music = settings.library_dir.parent
    kept = music / "inbox" / "review" / "2026-12-11" / "Artist C - Gone Song [soulseek].flac"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"audio")
    page, address = "https://music.apple.com/de/song/7", "https://a/7.m4a"
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET isrc = 'gb-tst-26-00003' WHERE key = 'spotify:s3'")
        con.execute("INSERT INTO refs VALUES ('GBTST2600003', NULL, NULL, NULL, 0)")  # Deezer: none
        con.execute("INSERT INTO apple_refs VALUES ('GBTST2600003', ?, ?, 181, x'00', 0)", (page, address))
    info = {"song": "spotify:s3", "artist": "Artist C", "title": "Gone Song", "source": "soulseek"}
    info |= {"found": "Gone Song (Bootleg)", "reason": "probable: adds 'Bootleg'", "audio": "audio unclear (0.75)"}
    filing.event(con, Paths(music), "wrong-song", kept, **info)
    event = con.execute("SELECT max(id) FROM events").fetchone()[0]
    con.close()
    card = client.get("/review").text.split('id="song-spotify-s3"')[1].split("</article>")[0]
    assert f'Preview: <a href="{page}" target="_blank" rel="noopener" class="warn-text">' in card
    assert f'found by the song\'s names · <a href="{page}" target="_blank" rel="noopener">Apple Music ↗</a>' in card
    monkeypatch.setattr("echolot.library.identity.clip", lambda url: b"aac" if url == address else None)
    played = client.get(f"/review/{event}/preview")
    assert played.content == b"aac" and played.headers["content-type"] == "audio/mp4"
    panel = client.get("/song", params={"key": "spotify:s3", "event": event}, headers={"HX-Request": "true"}).text
    assert "on Apple Music ↗" in panel.split('id="song-part-download"')[1].split("</section>")[0]


def test_review_plays_your_copy_and_confirms_all(client: TestClient, settings: Settings) -> None:
    """A FLAC that would replace your lossy copy plays beside it. Confirm all answers Perfect match for every
    probable match in Please confirm that has no answer yet, and leaves the others."""
    music, paths = settings.library_dir.parent, Paths(settings.library_dir.parent)
    kept = music / "inbox" / "review" / "2026-12-03" / "Artist A - First Song [soulseek].flac"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"flac")
    con = db.connect(settings.db_path)
    info = {"song": "spotify:s1", "artist": "Artist A", "title": "First Song", "source": "soulseek"}
    filing.event(con, paths, "wrong-song", kept, found="First Song", reason="audio unclear", **info)
    copy = con.execute("SELECT max(id) FROM events").fetchone()[0]
    for key, song in (("spotify:s2", "Artist B/Artist B - Second Song.flac"), ("spotify:s3", "Other/Other - Song.txt")):
        filing.event(con, paths, "new", paths.tracks / song, song=key, artist="A", title="T", matched="probable")
    filed = [r[0] for r in con.execute("SELECT id FROM events WHERE id > ? ORDER BY id", (copy,))]
    card = client.get("/review").text.split('id="song-spotify-s1"')[1].split("</article>")[0]
    assert f'data-play="/review/{copy}/copy"' in card and ">Your copy <" in card
    assert client.get(f"/review/{copy}/copy").content == b"0123456789"  # the library's MP3
    assert client.get(f"/review/{filed[0]}/copy").status_code == 404  # a probable match replaces nothing
    client.post(f"/review/{filed[1]}", data={"decision": "wrong"})
    assert "Confirm all</button>" in client.get("/review").text
    r = client.post("/review/confirm-all", follow_redirects=False)
    assert "1+song+confirmed" in r.headers["location"]
    decided = dict(con.execute("SELECT event_id, decision FROM review_decisions").fetchall())
    assert decided == {filed[0]: "ok", filed[1]: "wrong"}  # the kept FLAC waits for you
    assert "Confirm all</button>" not in client.get("/review").text
    con.close()


def test_every_close_match_button_is_wired(client: TestClient, settings: Settings) -> None:
    """Every data-close-line points at a line whose input and button submit a decision=close form."""
    two_kept_downloads(settings)
    html = client.get("/review").text
    lines = re.findall(r'data-close-line="([^"]+)"', html)
    assert lines
    for line in lines:
        block = re.search(rf'<div class="close-line" id="{line}"[^>]*>(.*?)</div>', html, re.S)
        assert block, line
        forms = set(re.findall(r'form="([^"]+)"', block[1]))
        assert len(forms) == 1 and 'name="name"' in block[1]
        assert re.search(rf'<form id="{forms.pop()}"[^>]*>.*?name="decision" value="close"', html, re.S)


def two_kept_downloads(settings: Settings) -> None:
    """Two kept downloads of one song (the fixture library has none)."""
    music = settings.library_dir.parent
    con = db.connect(settings.db_path)
    info = {"song": "spotify:s3", "artist": "Artist C", "title": "Gone Song", "source": "soulseek"}
    for n in (1, 2):
        kept = music / "inbox" / "review" / "2026-10-01" / f"Artist C - Gone Song [soulseek] ({n}).flac"
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(b"audio" * n)
        filing.event(con, Paths(music), "wrong-song", kept, found=f"Gone Song (Club Mix {n})", reason="differs", **info)
    con.close()


def test_a_card_shows_its_likeliest_download_and_another_performance(client: TestClient, settings: Settings) -> None:
    """A song's card shows the likeliest download, the others folded; one of the piece by other performers
    says so."""
    two_kept_downloads(settings)
    con = db.connect(settings.db_path)
    differs = "audio differs from the release (0.60)"
    with con:
        con.execute("""UPDATE songs SET artists = '["Artist C", "Pianist"]' WHERE key = 'spotify:s3'""")
        con.execute("UPDATE events SET audio = ?, reason = ?", (differs, f"tags, but the {differs}"))
    con.close()
    html = client.get("/review").text
    assert "<summary>1 more download</summary>" in html
    assert html.count(">Another performance</span>") == 2


def test_close_matches_on_the_missing_page(client: TestClient, settings: Settings) -> None:
    con = db.connect(settings.db_path)
    path, link = "Artist A/Artist A - First Song (Extended Mix).flac", '["Artist A", "First Song (Extended Mix)"]'
    with con:
        con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, 1, 1, 320, 900)", (path,))
        close = "UPDATE songs SET file = ?, close_match = 1, link = ? WHERE key = 'spotify:s1'"
        con.execute(close, (path, link))
    html = client.get("/missing").text
    assert "Covered by a close match" in html and "Artist A - First Song (Extended Mix)" in html
    assert "· 1 close match<" in client.get("/stats").text
    r = client.post("/songs/spotify:s1/search", follow_redirects=False)
    assert "ok=" in r.headers["location"]
    song = con.execute("SELECT link, close_match FROM songs WHERE key = 'spotify:s1'").fetchone()
    assert tuple(song) == (None, 0)
    assert con.execute("SELECT tries, last_try FROM attempts WHERE song_key = 'spotify:s1'").fetchone()[1] == 0
    assert "error=" in client.post("/songs/spotify:s1/search", follow_redirects=False).headers["location"]
    con.close()


def test_library_job(client: TestClient, settings: Settings) -> None:
    """The library job writes the playlists (contents: test_lists.test_playlists)."""
    import threading

    from echolot.jobs import worker

    playlists = settings.library_dir.parent / "playlists"
    assert playlists.is_dir()  # made at startup
    assert (settings.library_dir.parent / "inbox" / ".ndignore").is_file()  # Navidrome skips the inbox
    (playlists / "My own.m3u").write_text("#EXTM3U\n")
    run = worker.Run(__import__("echolot.jobs.schedule", fromlist=["BY_NAME"]).BY_NAME["library"], settings,
                     client.app.state.vault, "manual")  # fmt: skip
    run.stop = threading.Event()
    message = worker.upkeep(run)
    assert "playlists written" in message and message.startswith("database backed up; ")
    assert "Last backup just now" in client.get("/settings").text
    assert (playlists / "owner" / "Spotify Liked Songs.m3u").exists() and (playlists / "My own.m3u").exists()


def test_the_jobs_card_shows_tasks_with_their_run(client: TestClient, settings: Settings, login) -> None:
    """A card per task, a tile per step: a running job's counts, progress, Stop and live log; Start and Stop
    act on the task's jobs."""
    from echolot.jobs.worker import Run
    from echolot.settings.vault import Vault

    wk = client.app.state.worker
    run = Run(schedule.BY_NAME["upgrade"], settings, Vault.from_env(settings.data_dir, {}), "schedule")
    long = "Artist – A Very Long Title (Extended Mix) [https://soundcloud.com/some/very/long/link/" + "x" * 120 + "]"
    run.say("12 of 250 songs: 2 upgrade, 10 not found", 12, 250)
    run.note(f"{long}: not found")
    published(settings, runs={"upgrade": run})
    html = client.get("/jobs").text
    headings = [f'<h2 class="job-group">{g}</h2>' for g in ("Upkeep",)]
    assert "Finishing touches" in html and "Your music folder" not in html  # (no folder set)
    assert all(label in html for label in ("New songs", "Missing songs", "FLAC upgrade", *headings))
    upgrade = html.split("<h3>FLAC upgrade</h3>")[1].split("</article>")[0]  # running: Stop, its other jobs' buttons
    assert " Stop</button>" in upgrade and ">All songs</button>" in upgrade and ">Check FLACs</button>" in upgrade
    assert ">Run now</button>" not in upgrade
    assert 'aria-valuenow="12"' in html and 'style="width: 4.8%"' in html  # 12 of 250
    assert "<b>12</b><i>/250</i> <span>songs</span>" in html
    assert 'title="2 upgraded"' in html and 'title="10 not found"' in html and "<span>not found</span>" not in html
    run.say(f"13 of 250: {long}", 12, 250)
    published(settings, runs={"upgrade": run})
    assert f'<span class="fact-text" title="{long}">' in client.get("/jobs").text  # cut in the tile, whole on hover
    assert (
        'name="names" value="upgrade"' in html
        and " Stop</button>" in html
        and 'Live log <span class="muted">1</span>' in html
    )
    run.fetching = {"spotify:s1": {"stage": "searching"}, "spotify:nope": {"stage": "searching"}}  # (one unknown)
    published(settings, runs={"upgrade": run})
    searched = client.get("/jobs").text
    assert '<li title="Artist A – First Song">' in searched and searched.count("<li title=") == 1  # the song searched
    assert '<li title="Artist A' not in login(client.app, "guest", admin=False).get("/jobs").text  # admins only
    assert client.post("/jobs/stop", data={"names": "upgrade"}).status_code in (200, 303)
    assert wk.state()[0]["upgrade"].stop.is_set() and "Stopping" in client.get("/jobs").text  # (asked, not taken yet)
    run.say("SoundCloud: listing Likes")  # the step name is not repeated
    run.job = schedule.BY_NAME["soundcloud"]
    published(settings, runs={"soundcloud": run})
    html = client.get("/jobs").text
    assert 'title="SoundCloud"' not in html and 'title="listing Likes"' in html
    published(settings)
    client.post("/jobs/start", data={"names": "sync,soundcloud"})
    assert {"sync", "soundcloud"} <= set(wk.requested)
    assert client.post("/jobs/start", data={"names": "nope"}).status_code == 404
    settings_html = client.get("/settings").text
    groups = [f'<h3 class="field-group">{g}</h3>' for g in ("New songs", "Upkeep")]  # the schedule, by task
    assert all(g in settings_html for g in groups) and 'name="lyrics" value="1"' in settings_html


def test_soulseek_backend_choice(client: TestClient, settings: Settings) -> None:
    """The Soulseek backend is chosen on the Accounts page; the slskd secret goes to the vault."""
    form = {
        "backend": "slskd",
        "slskd_url": "http://slskd:5030/",
        "slskd_user": "admin",
        "slskd_secret": "pw",
        "slskd_downloads": "/music/inbox/slskd/",
    }
    r = client.post("/accounts/soulseek/backend", data=form, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    con = db.connect(settings.db_path)
    opts = options.get(con, options.Soulseek)
    assert (opts.backend, opts.slskd_url, opts.slskd_downloads) == ("slskd", "http://slskd:5030", "/music/inbox/slskd")
    assert client.app.state.vault.get(con, "slskd.secret") == "pw"
    con.close()
    html = client.get("/settings").text
    assert "through slskd" in html and "Soulseek client: slskd" in html
    client.post("/accounts/soulseek/backend", data={"backend": "sockseek"})
    con = db.connect(settings.db_path)
    assert options.get(con, options.Soulseek).backend == "sockseek"
    con.close()


def test_spotify_403_says_to_check_the_users_email(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Spotify 403 hints at the User Management e-mail; other errors keep the general hint."""
    from echolot.web import accounts

    error = "Spotify: HTTP 403 for https://api.spotify.com/v1/me"
    monkeypatch.setattr(accounts, "_spotify_status", lambda state, uid: {"connected": False, "error": error})
    html = client.get("/sync").text
    assert "must add its email under User Management" in html
    monkeypatch.setattr(
        accounts, "_spotify_status", lambda state, uid: {"connected": False, "error": "Spotify: timeout"}
    )
    html = client.get("/sync").text
    assert "must add its email" not in html and "lost Premium" in html


def test_spotify_asking_to_wait_is_no_login_error(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """While Spotify asks to wait (429), the card and the line say until when: no hint to connect again, no app
    set-up."""
    import time

    from echolot.services import spotify

    until = time.time() + 3600
    monkeypatch.setattr(spotify.Credentials, "load", lambda con, vault, uid=None: spotify.Credentials("i", "s", "r", 1))
    monkeypatch.setattr(spotify.Spotify, "me", lambda self: (_ for _ in ()).throw(spotify.SpotifyResting(until)))
    html = client.get("/sync").text
    when = time.strftime("%H:%M", time.localtime(until))
    assert f"wait until {when} after too many requests" in html and "Your login is fine" in html
    assert "Connect again below" not in html and "Premium needed" not in html and "Save app" not in html
    assert f'title="Spotify asked Echolot to wait until {when}."' in client.get("/accounts/line").text


def test_pages_are_compressed_and_pictures_not(client: TestClient) -> None:
    r = client.get("/stats", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip" and "Library" in r.text
    r = client.get("/static/apple-touch-icon.png", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and "content-encoding" not in r.headers  # (a PNG: compressed already)


def test_connection_line_answers_from_the_last_check(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The line answers from the last Spotify/SoundCloud check and refreshes it in the background once old;
    the daemon is asked every time; Playlists asks at once."""
    import threading

    from echolot.services import soulseek
    from echolot.web import accounts

    calls: list[int] = []

    def spotify_status(state: object, uid: int) -> dict:
        calls.append(uid)
        return {"connected": True, "name": f"account{len(calls)}"}

    monkeypatch.setattr(accounts, "_spotify_status", spotify_status)
    assert "connected as account1" in client.get("/accounts/line").text and len(calls) == 1
    assert "connected as account1" in client.get("/accounts/line").text and len(calls) == 1  # young: kept
    state = {"ready": False, "state": "Disconnected", "flags": ["Disconnected"], "version": "", "started": ""}
    monkeypatch.setattr(soulseek.Daemon, "status", lambda self: state)
    monkeypatch.setattr(accounts, "ONLINE_SECONDS", 0)
    html = client.get("/accounts/line").text
    assert "connected as account1" in html and "Soulseek not reachable" not in html  # (asked now)
    for t in threading.enumerate():
        if t.name.startswith("accounts-"):
            t.join(5)
    monkeypatch.setattr(accounts, "ONLINE_SECONDS", 600)
    assert len(calls) == 2 and "connected as account2" in client.get("/accounts/line").text
    client.get("/sync")
    assert len(calls) == 3


def test_messages_are_toasts(settings: Settings, login: Callable[..., TestClient]) -> None:
    """An action's message (?ok=, ?error=: common.back) is a toast on every page, the login page's too."""
    page = login(create_app(settings)).get("/library", params={"ok": "Saved for tim."}).text
    assert '<div class="toast ok" role="status" data-toast>Saved for tim.</div>' in page and 'class="flash' not in page
    wrong = TestClient(create_app(settings)).post("/login", data={"name": "owner", "password": "nope"}).text
    assert '<div class="toast error" role="alert" data-toast>Wrong user name or password.</div>' in wrong


def test_a_songs_panel(client: TestClient, settings: Settings) -> None:
    """Everything about a song in one place: its file and quality, its lists with its place, its lyrics, what
    happened to it; for a missing one what was tried. In the song dialog (htmx) or as a page of its own."""
    con = db.connect(settings.db_path)
    with con:
        file = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
        con.execute(
            "INSERT INTO lyrics (path, song_key, state, source, size, mtime, checked) "
            "VALUES (?, 'spotify:s1', 'none', '', 0, 0, '2026-11-26')",
            (file,),
        )
    con.close()
    assert ">With lyrics</div>" in client.get("/quality").text  # the figure, once the Lyrics job looked
    panel = client.get("/song", params={"key": "spotify:s1"}, headers={"HX-Request": "true"}).text
    assert '<h2 id="song-panel-title">First Song</h2>' in panel and "<html" not in panel
    assert 'href="/lists/spotify%3Alikes%3A1">Liked Songs</a> <span class="muted small">#1</span>' in panel
    assert "None on LRCLIB yet" in panel and ">New</span>" in panel and "Open on Spotify" in panel
    missing = client.get("/song", params={"key": "spotify:s3"}).text
    assert "<html" in missing and '<h1 id="song-panel-title">Gone Song</h1>' in missing and "What was tried" in missing
    assert client.get("/song", params={"key": "spotify:nope"}).status_code == 404
    rows = client.get("/lists/spotify:likes:1").text
    assert 'data-song-menu="spotify:s1"' in rows and 'id="song-menu"' in rows and 'id="song-panel"' in rows


def test_a_songs_panel_tells_what_spotify_plays_and_why_mitschnitt_leaves_it_out(
    client: TestClient, settings: Settings
) -> None:
    """Spotify plays s2 (a fake FLAC) as another release, a recording of which sounded different: the row's mark
    opens the panel at its Spotify part, which names the release, says why and offers it again; the recording is
    in its history beside the downloads, with links to the release Spotify plays and the preview it was held
    against. A song from elsewhere tells the track it records as."""
    other = {"key": "spotify:s2b", "artist": "Other", "artists": ["Other", "Guest"], "title": "Second Song"}
    other |= {"album": "Other Album"}
    detail = "Sounds different: another recording than the release's (fingerprint 0.57, waveform 0.03)"
    con = db.connect(settings.db_path)
    with con:
        sql = "INSERT INTO availability (song_key, state, since, checked, detail, plays) VALUES (?, 'replaced', '', ?, ?, ?)"
        con.execute(sql, ("spotify:s2", "2026-11-01T05:30:00", "spotify:s2b", json.dumps(other)))
        recorder = "INSERT INTO recorders (id, user_id, name, token, created) VALUES (1, 1, 'PC', 't', '2026-11-01')"
        con.execute(recorder)
        session = "INSERT INTO recordings (id, user_id, recorder_id, title, below, state, created) VALUES (?, ?, ?, ?, ?, ?, ?)"
        con.execute(session, (1, 1, 1, "Liked Songs · Missing only", "missing", "done", "2026-11-11T11:00:00"))
        item = "INSERT INTO recording_items (recording_id, position, song_key, state, result, detail, finished) "
        con.execute(item + "VALUES (1, 0, 'spotify:s2', 'done', 'rejected', ?, '2026-11-11T11:40:45')", (detail,))
        con.execute("UPDATE songs SET isrc = 'GBTST2600002' WHERE key = 'spotify:s2'")
        con.execute("INSERT INTO refs VALUES ('GBTST2600002', 2132712637, 243, x'00', 0)")  # its preview on Deezer
    recording.block(con, "spotify:s2", "spotify:track:s2b", "other", detail)
    con.close()
    rows = client.get("/lists/spotify:likes:1").text  # (s2: a fake FLAC)
    assert 'data-mark="spotify:s2"' in rows and 'hx-get="/song?key=spotify%3As2&amp;at=spotify"' in rows
    panel = client.get("/song", params={"key": "spotify:s2", "at": "spotify"}, headers={"HX-Request": "true"}).text
    part = panel.split('id="song-part-spotify"')[1].split("</section>")[0]
    link = '<a href="https://open.spotify.com/track/s2b" data-app="spotify:track:s2b" target="_blank" rel="noopener">'
    assert f"Plays another release of it: <b>{link}Other, Guest – Second Song</a></b>" in part and "Other Album" in part
    preview = '<a href="https://www.deezer.com/track/2132712637" target="_blank" rel="noopener"'
    assert "The recording sounded unlike " + preview in part
    assert "the release&#39;s preview on Deezer ↗</a>: fingerprint 57 %, waveform 3 %." in part
    assert "Spotify plays another recording of this song than the release" in part and ">Offer again</button>" in part
    assert "Not offered since " in part  # (the day it was blocked)
    history = panel.split("<h3>History</h3>")[1]
    assert ">Sounds different</span>" in history and ">Mitschnitt</span>" in history
    again = client.post("/songs/spotify%3As2/spotify-again", params={"panel": "1"}).text
    assert 'id="song-part-spotify"' in again and "Offered for recording." in again and "Offer again" not in again
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO songs (key, service, artist, title, isrc) VALUES ('youtube:v1', 'youtube', 'A', 'B', '')"
        )
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', 9, 'youtube:v1')")
    track = {"id": "t1", "name": "B", "artists": [{"name": "A"}], "album": {"name": "Album B"}, "duration_ms": 1000}
    spotify_links.keep(con, "youtube:v1", track, "isrc", checked=True)
    con.close()
    panel = client.get("/song", params={"key": "youtube:v1"}, headers={"HX-Request": "true"}).text
    assert 'Plays it as <b><a href="https://open.spotify.com/track/t1"' in panel and ">A – B</a></b>" in panel
    assert "Found by its ISRC." in panel
    assert "Offered for recording." in panel


def test_answers_carry_the_security_headers(client: TestClient) -> None:
    for url in ("/library", "/login", "/static/style.css"):
        r = client.get(url)
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "SAMEORIGIN", url
        assert r.headers["referrer-policy"] == "same-origin", url


def test_activity_and_changes_find_in_all_of_them(client: TestClient) -> None:
    """A search on Activity and Changes goes through all of them, not just the newest shown."""
    html = client.get("/activity", params={"q": "first SONG"}).text
    assert "Artist A – First Song" in html and "Gone Song" not in html and 'value="first SONG"' in html
    assert "Gone Song" in client.get("/activity", params={"q": "gone", "kind": "rejected"}).text
    assert "First Song" not in client.get("/activity", params={"q": "nothing like it"}).text
    assert 'id="change-rows"' in client.get("/changes", params={"q": "first"}).text


def test_an_error_page_says_what_kind(client: TestClient) -> None:
    html = {"accept": "text/html"}
    gone = client.get("/song", params={"key": "spotify:nope"}, headers=html)
    assert gone.status_code == 404 and "<h1>Not found</h1>" in gone.text and "Not found · Echolot" in gone.text


def test_reviews_reasons_in_plain_words() -> None:
    from echolot.web.stats import plainly

    matcher = "probable: 'x' has the core title, the same version words, length within 3 s, but the audio differs"
    assert plainly(f"{matcher} from the release (0.58)") == "the audio differs from the release (0.58)"
    assert plainly("title 'A': no reading of tag 'B' or file name 'C' has the same core title") == ""  # (the badge)
    adds = "probable: 'A (Live at X)' has the core title, but adds 'Live at X'; length within 3 s"
    assert plainly(adds) == "it adds “Live at X”"
    assert plainly("this download was marked wrong in review") == "you answered No match to it before"


def test_a_schedule_reads_as_words() -> None:
    from echolot.web import format

    said = [format.minutes(rule) for rule in (30, ["13:00", "16:00"], ["20:00", "sat,sun 15:00"], ["mon 04:00"], None)]
    assert said == ["every 30 min", "at 13:00, 16:00", "at 20:00, Sat and Sun at 15:00", "Mon at 04:00", "off"]
