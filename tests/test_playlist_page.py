"""A playlist's page (web/playlist): its head (cover, kind, sync state, facts, quality, Play, Shuffle, Download),
the More menu with what curates it, for whom may; the Sync page (web/sources) and its old address."""

import datetime
from collections.abc import Callable

from conftest import OWNER, published
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import lists, schedule
from echolot.jobs.worker import Run
from echolot.library import unreleased
from echolot.services import spotify
from echolot.settings import sources
from echolot.settings.vault import Vault
from echolot.web import create_app
from echolot.web.format import playtime, thumb

LIKES = "spotify:likes:1"
COVER = "https://i.scdn.co/image/ab67616d0000b273{}aaaaaaaaaaaaaaaaaaaaaaaa"  # a song's cover, 640 px


def menu(html: str) -> str:
    """The More menu's items."""
    return html.split('id="list-more"')[1].split("</div>\n      </div>")[0] if 'id="list-more"' in html else ""


def test_the_head_tells_the_kind_the_facts_and_how_fresh_it_is(
    settings: Settings, login: Callable[..., TestClient]
) -> None:
    client = login(create_app(settings))
    html = client.get(f"/lists/{LIKES}").text
    assert '<p class="lp-kind">' in html and "Spotify playlist</span>" in html and "lp-sync" not in html
    assert f'<img src="{spotify.LIKED_SONGS_IMAGE}"' in html  # its own picture
    facts = '<span>3 songs ·</span> <span>11 min ·</span> <span>2 in your library ·</span> <span><a class="bad-text"'
    assert facts in html and ">1 to get</a></span>" in html
    assert 'class="qbar large"' in html and "data-shuffle" in html and "data-export-open" in html
    assert f'class="primary" data-player-list="{LIKES}"' in html  # Play
    con = db.connect(settings.db_path)
    two_hours = (datetime.datetime.now() - datetime.timedelta(hours=2)).isoformat(timespec="seconds")
    with con:
        con.execute("UPDATE lists SET fetched_at = ?, creator = 'Rick' WHERE key = ?", (two_hours, LIKES))
    html = client.get(f"/lists/{LIKES}").text
    assert "Spotify playlist by Rick</span>" in html and "Synced 2 h ago" in html
    run = Run(schedule.BY_NAME["sync"], settings, Vault.from_env(settings.data_dir, {}), "schedule")
    run.say("synchronizing: Liked Songs")
    published(settings, runs={"sync": run})
    html = client.get(f"/lists/{LIKES}").text
    assert "Checking now" in html and 'class="echo"' in html
    assert "Checking now" not in client.get("/lists/spotify:playlist:AAA111").text  # (the run reads another)
    published(settings)
    with con:
        db.set_meta(con, f"gone:{LIKES}", two_hours)
    assert "Gone from Spotify" in client.get(f"/lists/{LIKES}").text
    with con:
        con.execute("DELETE FROM meta WHERE key = ?", (f"gone:{LIKES}",))
        con.execute("UPDATE lists SET fetched = 0 WHERE key = ?", (LIKES,))
    assert "Waiting for its first check" in client.get(f"/lists/{LIKES}").text
    con.close()


def test_a_playlist_without_a_picture_shows_its_songs_covers(
    settings: Settings, login: Callable[..., TestClient]
) -> None:
    """Four songs' covers, else the first one's, else its kind's icon; each row has its song's, small."""
    con = db.connect(settings.db_path)
    columns = "song_key, album_id, album, image, how, checked"
    releases = [(key, f"al{n}", COVER.format(n)) for n, key in enumerate(("spotify:s1", "spotify:s2"))]
    with con:
        con.execute("UPDATE lists SET cover_url = NULL WHERE key = ?", (LIKES,))
        con.executemany(f"INSERT INTO song_releases ({columns}) VALUES (?, ?, 'A', ?, 'isrc', '2026-12-19')", releases)
    con.close()
    client = login(create_app(settings))
    html = client.get(f"/lists/{LIKES}").text
    hero = html.split('class="lp-cover')[1].split("</div>")[0]
    assert hero.count("<img") == 1 and COVER.format(0).replace("b273", "1e02") in hero and "mosaic" not in hero
    assert COVER.format(1).replace("b273", "4851") in html  # (a row's)
    assert '<span class="row-cover" aria-hidden="true">' in html
    hero = client.get("/lists/spotify:playlist:BBB222").text.split('class="lp-cover')[1].split("</div>")[0]
    assert "<img" not in hero and "<svg" in hero  # Gone Song: no cover


def test_the_more_menu_holds_what_curates_it_for_whom_may(settings: Settings, login: Callable[..., TestClient]) -> None:
    owner = login(create_app(settings))
    items = menu(owner.get("/lists/spotify:playlist:AAA111").text)
    assert "<b>Upload files</b>" in items and "Open on Spotify ↗" in items and "Rename" not in items
    assert "Which songs" not in items  # (a catalogue's playlist has no rule)
    sc = owner.get("/lists/soundcloud:someone/sets/trance").text
    assert "<b>Which songs</b><span>Everything</span>" in menu(sc) and 'id="rule-dialog"' in sc
    con = db.connect(settings.db_path)
    held = "INSERT INTO list_held (list_key, position, song_key, why) VALUES (?, 5, 'soundcloud:1002', 'long')"
    with con:
        con.execute(held, ("soundcloud:someone/sets/trance",))
    con.close()
    sc = owner.get("/lists/soundcloud:someone/sets/trance").text
    assert "<b>Held back</b><span>1 waits for you</span>" in menu(sc) and 'id="held-dialog"' in sc
    assert 'data-dialog="held-dialog">1 waits for you</button>' in sc and "Waiting for you" in sc
    guest = login(owner.app, "guest", admin=False)  # follows the playlist, may not upload
    con = db.connect(settings.db_path)
    guest_id = con.execute("SELECT id FROM users WHERE name = 'guest'").fetchone()[0]
    sources.add_list(con, guest_id, "https://open.spotify.com/playlist/AAA111")
    lists.sync_table(con)
    con.close()
    items = menu(guest.get("/lists/spotify:playlist:AAA111").text)
    assert "Open on Spotify ↗" in items and "Upload files" not in items and "Record" not in items


def test_only_the_owner_of_an_own_playlist_renames_or_deletes_it(
    settings: Settings, login: Callable[..., TestClient]
) -> None:
    owner = login(create_app(settings))
    felix = login(owner.app, "felix", admin=False)
    con = db.connect(settings.db_path)
    with con:
        felix_id = con.execute("SELECT id FROM users WHERE name = 'felix'").fetchone()[0]
        con.execute("UPDATE users SET permissions = 'upload' WHERE id = ?", (felix_id,))
    theirs, mine = unreleased.create(con, felix_id, "Felix Tapes"), unreleased.create(con, OWNER, "My Tapes")
    con.close()
    html = owner.get(f"/lists/{mine}").text
    items = menu(html)
    assert "Your playlist</span>" in html and "0 songs" in html and "Upload unreleased</button>" in html  # empty
    assert all(f"<b>{a}</b>" in items for a in ("Upload unreleased", "Rename", "Delete"))
    assert "Navidrome playlist</label>" in items
    assert 'id="rename-dialog"' in html and 'id="delete-dialog"' in html and "lp-sync" not in html
    owner.post("/account/view", data={"view": "everyone"})
    html = owner.get(f"/lists/{theirs}").text  # an admin sees it, but it is Felix's
    assert "Felix Tapes" in html and 'id="list-more"' not in html and 'id="rename-dialog"' not in html
    html = felix.get(f"/lists/{theirs}").text
    assert "<b>Rename</b>" in menu(html) and "<b>Delete</b>" in menu(html)


def test_sync_is_the_old_playlists_page(settings: Settings, login: Callable[..., TestClient]) -> None:
    owner = login(create_app(settings))
    html = owner.get("/sync").text
    assert "<h1>Sync <span" in html and "Connect your accounts and pick the playlists Echolot keeps." in html
    assert "<title>Sync · Echolot</title>" in html and "Find a playlist, or paste a link to sync one" in html
    for old in ("/playlists", "/sources", "/accounts"):
        r = owner.get(old, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (301, "/sync"), old
    assert owner.get("/playlists?ok=Saved", follow_redirects=False).headers["location"] == "/sync?ok=Saved"
    r = owner.post("/sources/add", data={"url": "not a link"}, follow_redirects=False)
    assert r.headers["location"].startswith("/sync?error=") and r.headers["location"].endswith("#follow")
    back = owner.get("/lists/spotify:likes:1", headers={"Referer": "http://testserver/sync"}).text
    assert 'class="crumb" href="/sync" data-back>Sync</a>' in back
    assert login(owner.app, "timon", admin=False).get("/sync").status_code == 200


def test_a_playlists_time_and_a_covers_size() -> None:
    times = ["0 min", "42 min", "2 h 15 min", "10 h", "612 h"]
    assert [playtime(s) for s in (0, 2520, 8100, 36000, 2_203_200)] == times
    assert thumb(COVER.format(0), 64) == COVER.format(0).replace("b273", "4851")
    assert thumb(COVER.format(0), 300) == COVER.format(0).replace("b273", "1e02")
    deezer = "https://cdn-images.dzcdn.net/images/cover/abc/1000x1000-000000-80-0-0.jpg"
    assert thumb(deezer, 64) == "https://cdn-images.dzcdn.net/images/cover/abc/64x64-000000-80-0-0.jpg"
    assert thumb("https://i.scdn.co/image/5a3e91a4", 64) == "https://i.scdn.co/image/5a3e91a4" and thumb(None, 64) == ""
