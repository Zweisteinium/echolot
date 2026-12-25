"""The frame every page shares: the sidebar, the phone's tab bar, the search field on every page and its list
(web/discover.quick), and the Search page at /search."""

import difflib
import re
from pathlib import Path

from fastapi.testclient import TestClient

from echolot import db, web
from echolot.library import discover
from echolot.settings import auth
from echolot.web import create_app

SOURCE = "user_id, key, service, url, position, added"  # (a list followed)


def labels(html: str) -> list[str]:
    """The sidebar's items and groups, in their order."""
    nav = html.split('<nav class="side-nav"')[1].split("</nav>")[0]
    return re.findall(r'<span class="label">([^<]+)</span>|<p class="side-group">([^<]+)</p>', nav)


def tabs(html: str) -> str:
    return html.split('<nav class="tabbar"')[1].split("</nav>")[0]


def test_the_sidebar_and_the_tab_bar(settings, login) -> None:
    """Home, Library and Artists on top, then Your turn and Status; Search is the field on every page. The tab
    bar's Your turn is Review for those who may review, else Missing, and the sheet leaves out the tabs' pages."""
    app = create_app(settings)
    html = login(app).get("/missing").text
    names = [name for label, group in labels(html) if (name := label or group) != "Queue"]  # (while a song plays)
    assert names[:4] == ["Home", "Library", "Artists", "Your turn"] and names[-6:-5] == ["Status"]
    assert names[4:6] == ["Review", "Missing"] and names[-7] == "Sync" and "Search" not in names
    assert names[-5:] == ["Quality", "Jobs", "History", "Changes", "Availability"]
    for href in ('href="/" ', 'href="/library" ', 'href="/sync" ', 'href="/quality" '):
        assert href in html.split('<nav class="side-nav"')[1], href
    assert 'href="/review" data-tab' in html and 'href="/missing" aria-current="page" title' in html
    bar = tabs(html)
    assert [t for t in re.findall(r"<span>([^<]+)</span>", bar)] == ["Home", "Search", "Library", "Your turn", "More"]
    assert 'href="/search" data-quick-open' in bar and 'href="/review"' in bar and 'class="here"' in bar  # (More)
    plain = login(app, "timon", admin=False).get("/missing").text
    assert "Review</span>" not in plain and 'href="/missing" aria-current="page" data-tab' in plain
    assert 'href="/missing" aria-current="page">' in tabs(plain) and 'class="here"' not in tabs(plain)


def test_the_search_opens_over_every_page_but_search(settings, login) -> None:
    """From the sidebar, the tab bar or /. The Search page has its own field."""
    client = login(create_app(settings))
    for path in ("/missing", "/jobs", "/settings", "/artists", "/lists/spotify:likes:1"):
        html = client.get(path).text
        assert 'role="combobox"' in html and 'action="/search"' in html and "/static/quick.js" in html, path
        assert html.count(" data-quick-open") == 2 and "data-quick hidden>" in html.split("</main>")[1], path
    search = client.get("/search").text
    assert "data-quick hidden>" not in search and 'action="/search" class="discover-search"' in search
    assert 'href="/search" data-quick-open aria-current="page"' in search


def test_the_search_page_moved(settings, login) -> None:
    """Search is at /search, /discover leads there with its query, and a page opened from it leads back."""
    client = login(create_app(settings))
    assert 'id="discover-results"' in client.get("/search", params={"q": "first song"}).text
    r = client.get("/discover?q=a+b", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (301, "/search?q=a+b")
    page = client.get("/lists/spotify:likes:1", headers={"Referer": "http://testserver/search?q=x"}).text
    assert 'href="/search?q=x" data-back>Search' in page


ROW = re.compile(
    r'(?:href="([^"]+)"|data-player-song="([^"]+)")[^>]*>\s*<span class="quick-pic.*?quick-title">([^<]+)<', re.S
)


def rows(html: str) -> list[tuple[str, str]]:
    """The list's rows: (where it leads or the song it plays, its title)."""
    return [(href or song, title) for href, song, title in ROW.findall(html)]


def test_quick_search_finds_the_library(settings, login) -> None:
    """Artists, songs that have a file and playlists whose names have words starting with those typed, the best
    first; then Search with them. A followed artist's page, else Search with their name."""
    client = login(create_app(settings))
    assert client.get("/search/quick", params={"q": "a"}).text.strip() == ""  # (two characters at least)
    html = client.get("/search/quick", params={"q": "first"}).text
    assert rows(html) == [("spotify:s1", "First Song"), ("/search?q=first", "Search everywhere for “first”")]
    assert "Song · Artist A" in html and 'class="chip q-lossy-low"' in html and 'role="option"' in html
    trance = rows(client.get("/search/quick", params={"q": "tran"}).text)
    playlist = ("/lists/soundcloud:someone/sets/trance", "Trance")
    assert ("soundcloud:1001", "Trance Tune") in trance and playlist in trance
    artists = rows(client.get("/search/quick", params={"q": "artist"}).text)
    assert artists[:2] == [("/artists/named?name=Artist+A", "Artist A"), ("/artists/named?name=Artist+B", "Artist B")]
    assert ("spotify:s2", "Second Song (Original Mix)") in artists and "Artist C" not in str(artists)  # (no file)
    assert "Nothing in your library for “gone”" in client.get("/search/quick", params={"q": "gone"}).text
    con = db.connect(settings.db_path)
    try:
        con.execute("INSERT INTO artist_settings (artist, name) VALUES ('123', 'Artist A')")
        follow = (1, "artist:deezer:123", "artist", "https://www.deezer.com/artist/123", 9, "2026-12-19")
        con.execute(f"INSERT INTO sources ({SOURCE}) VALUES (?, ?, ?, ?, ?, ?)", follow)
        con.commit()
    finally:
        con.close()
    html = client.get("/search/quick", params={"q": "artist a"}).text
    assert rows(html)[0] == ("/artists/123", "Artist A") and "Artist · 1 song · following" in html


def boss_finds(app, login, words: str) -> str:
    """What an admin finds who looks at everyone's."""
    boss = login(app, "boss")
    boss.post("/account/view", data={"view": "everyone"})
    return boss.get("/search/quick", params={"q": words}).text


def test_quick_search_finds_every_library_file(settings, login) -> None:
    """A user finds their songs by their own key and all others of the library by file, also one no playlist ever
    had, but not another user's unreleased ones. Playlists are theirs only (Mine), or everyone's for an admin."""
    app = create_app(settings)
    timon = login(app, "timon", admin=False)
    con = db.connect(settings.db_path)
    try:
        uid = con.execute("SELECT id FROM users WHERE name = 'timon'").fetchone()[0]
        follow = "SELECT ?, key, service, url, 0, '2026-12-19' FROM lists WHERE key = 'spotify:playlist:AAA111'"
        con.execute(f"INSERT INTO sources ({SOURCE}) {follow}", (uid,))
        for path in ("Someone/Someone - Found There.flac", "Unreleased/Boss - Secret Found.flac"):
            con.execute(
                "INSERT INTO files (path, size, mtime, duration, kbps, quality) VALUES (?, 1, 1, 200, 900, 'FLAC')",
                (path,),
            )
        con.commit()
    finally:
        con.close()
    assert ("spotify:s1", "First Song") in rows(timon.get("/search/quick", params={"q": "song"}).text)
    second = rows(timon.get("/search/quick", params={"q": "second"}).text)[0]
    assert second[0].startswith("file:") and second[1] == "Second Song (Original Mix)"
    assert '<span class="quick-sub">Artist</span>' in timon.get("/search/quick", params={"q": "artist b"}).text
    bare = dict(rows(timon.get("/search/quick", params={"q": "found"}).text))
    assert bare["file:Someone/Someone - Found There.flac"] == "Found There" and "Secret" not in str(bare)
    assert timon.get("/player/queue", params={"song": "file:Someone/Someone - Found There.flac"}).status_code == 200
    assert "Secret Found" in boss_finds(app, login, "found")
    assert "Liked Songs" not in timon.get("/search/quick", params={"q": "liked"}).text
    boss = login(app, "boss")
    boss.post("/account/view", data={"view": "everyone"})
    assert ("/lists/spotify:likes:1", "Liked Songs") in rows(boss.get("/search/quick", params={"q": "liked"}).text)
    assert "Second Song" in boss.get("/search/quick", params={"q": "second"}).text


def test_typo_bounds_change_no_match() -> None:
    """_like skips difflib's ratio where its cheap bounds keep it below TYPO: the same likes as without them."""
    words = "levels levles avicii avici trancemaster trancem remix remixed original orignal sonne sonnentanz memphis"
    words += " memphislk the them there deadmau5 deadmaus beyonce beyoncé"

    def plain(typed: str, word: str) -> float:
        if typed == word:
            return 1.0
        if len(typed) >= discover.PREFIX and word.startswith(typed):
            return 0.9
        if min(len(typed), len(word)) < 4:
            return 0.0
        ratio = difflib.SequenceMatcher(None, typed, word).ratio()
        return 0.95 * ratio if ratio >= discover.TYPO else 0.0

    assert all(discover._like(a, b) == plain(a, b) for a in words.split() for b in words.split())


def test_quick_search_answers_without_a_login(settings) -> None:
    r = TestClient(create_app(settings)).get("/search/quick", params={"q": "first"}, follow_redirects=False)
    assert r.status_code in (303, 401) and "First Song" not in r.text


def test_each_user_chooses_light_or_dark_and_an_accent(settings, login) -> None:
    client = login(create_app(settings))
    assert '<html lang="en">' in client.get("/account").text
    client.post("/account/look", data={"scheme": "dark", "accent": "violet"})
    page = client.get("/account").text
    assert '<html lang="en" data-scheme="dark" data-accent="violet">' in page and 'media="(prefers' not in page
    client.post("/account/look", data={"scheme": "neon", "accent": ""})  # (no such choice: nothing changes)
    assert 'data-scheme="dark"' in client.get("/account").text
    client.post("/account/look", data={"scheme": "", "accent": ""})
    assert '<html lang="en">' in client.get("/account").text


def test_every_accent_has_its_colours() -> None:
    style = (Path(web.__file__).parent / "static" / "style.css").read_text()
    assert all(f'data-accent="{a}"' in style for a in auth.ACCENTS if a)
