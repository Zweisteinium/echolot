"""Combined playlists (library/combined, web/combined): several playlists as one, each recording once, in the order
the songs were added; in sync with its playlists or a copy; whose they are; what they must not change elsewhere."""

import json
import sqlite3
from collections.abc import Callable, Iterator

import pytest
from conftest import OWNER, insert
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import lists as list_jobs
from echolot.library import catalog, combined, exports, facts, listening, playlists, unreleased
from echolot.settings import configfile, sources
from echolot.settings.sources import Source
from echolot.web import create_app, stats

A, B, C = "spotify:playlist:A", "spotify:playlist:B", "soundcloud:x/sets/c"
SCRIPT = {"accept": "application/json"}


@pytest.fixture
def con(bare_settings: Settings) -> Iterator[sqlite3.Connection]:
    con = db.connect(bare_settings.db_path)
    facts.check(con)
    with con:
        users = [(1, "owner", "t", "nd-owner", 1), (2, "sam", "t", "nd-sam", 0)]
        insert(con, "users", "id, name, created, navidrome_id, navidrome_admin", users)
    for key in (A, B, C):
        follow(con, key)
    yield con
    con.close()


def follow(con: sqlite3.Connection, key: str, user: int = 1) -> None:
    service, name = key.split(":", 1)[0], key.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    urls = {"spotify": f"https://open.spotify.com/playlist/{name}", "soundcloud": "https://soundcloud.com/x/sets/c"}
    with con:
        row = [(user, key, service, urls[service], 0, "t")]
        insert(con, "sources", "user_id, key, service, url, position, added", row)
    sources.sync_table(con)


def stop(con: sqlite3.Connection, key: str, user: int = 1) -> None:
    sources.remove_list(con, user, key)
    sources.sync_table(con)


def song(con: sqlite3.Connection, key: str, title: str = "", file: str = "", **more) -> str:
    """A song of its own names (its key's), with a FLAC when `file` names one (an .mp3: 320 kbps)."""
    lossy = file.endswith(".mp3")
    row = {"key": key, "service": key.split(":")[0], "artist": "Artist", "title": title or key, "length": 200.0}
    row |= {"file": file or None, "stem": file.rpartition(".")[0] or None} | more
    with con:
        if file:
            values = (file, 1, 1, row["length"], 320 if lossy else 900, "lossy-high" if lossy else "lossless")
            con.execute(
                "INSERT OR IGNORE INTO files (path, size, mtime, duration, kbps, quality) VALUES (?, ?, ?, ?, ?, ?)",
                values,
            )
        insert(con, "songs", ", ".join(row), [tuple(row.values())])
    return key


def read(con: sqlite3.Connection, key: str, *songs: tuple[str, str]) -> None:
    """A reading of the list at its source: (song, the day it was added) in the list's order. Songs not known yet get
    names of their own."""
    for k, _ in songs:
        if not con.execute("SELECT 1 FROM songs WHERE key = ?", (k,)).fetchone():
            song(con, k)
    s = Source(key, key, key.split(":")[0], "", None, True)
    list_jobs.store(
        con, s, [k for k, _ in songs], key[-1].upper(), None, added={k: f"{day}T12:00:00Z" for k, day in songs}
    )


def made(con: sqlite3.Connection, *keys: str, arrange: str = "oldest", copy: bool = False, name: str = "All") -> str:
    return combined.save(con, 1, name, list(keys), arrange, copy)


# ---------------------------------------------------------------- order


def test_the_songs_come_in_the_order_they_were_added(con: sqlite3.Connection) -> None:
    """Across the playlists by their time, whichever way round a playlist lists its songs."""
    read(con, A, ("s:1", "2026-01-01"), ("s:3", "2026-03-01"))
    read(con, B, ("s:4", "2026-04-01"), ("s:2", "2026-02-01"))  # (likes: the newest first)
    assert combined.songs(con, made(con, A, B)) == ["s:1", "s:2", "s:3", "s:4"]
    assert combined.songs(con, made(con, A, B, arrange="newest", name="New")) == ["s:4", "s:3", "s:2", "s:1"]
    assert combined.songs(con, made(con, B, A, arrange="blocks", name="Blocks")) == ["s:4", "s:2", "s:1", "s:3"]


def test_songs_of_one_time_stay_in_their_playlists_order(con: sqlite3.Connection) -> None:
    """Added at once (an album, a set Echolot saw first that day): playlist by playlist, each as it lists them, with
    the oldest or the newest first."""
    day = "2026-05-01"
    read(con, A, ("s:9", day), ("s:1", day), ("s:5", day))
    read(con, B, ("s:8", day), ("s:2", day), ("s:0", "2026-06-01"))
    assert combined.songs(con, made(con, B, A)) == ["s:8", "s:2", "s:9", "s:1", "s:5", "s:0"]
    assert combined.songs(con, made(con, A, B, arrange="newest", name="New")) == [
        "s:0",
        "s:9",
        "s:1",
        "s:5",
        "s:8",
        "s:2",
    ]


# ---------------------------------------------------------------- each recording once


def test_a_song_on_two_playlists_comes_once_at_its_earliest_time(con: sqlite3.Connection) -> None:
    read(con, A, ("s:1", "2026-01-01"), ("s:2", "2026-04-01"))
    read(con, B, ("s:3", "2026-03-01"), ("s:2", "2026-02-01"))
    assert combined.songs(con, made(con, A, B)) == ["s:1", "s:2", "s:3"]
    assert combined.songs(con, made(con, A, B, arrange="newest", name="New")) == ["s:3", "s:2", "s:1"]


def test_one_recording_under_several_keys_comes_once(con: sqlite3.Connection) -> None:
    """The same file, the same ISRC, or the same names while neither has a file: the one with the best file stands
    for it, at the earliest time of them all."""
    song(con, "spotify:file", "One", "A/A - One.flac")
    song(con, "soundcloud:file", "One (free dl)", "A/A - One.flac")
    song(con, "spotify:isrc", "Two", "A/A - Two.mp3", isrc="DE-ABC-26-00001")
    song(con, "youtube:isrc", "Two", "B/B - Two.flac", isrc="deabc2600001")
    song(con, "spotify:gone", "Three", isrc="DEABC2600009")
    song(con, "deezer:here", "Three", "A/A - Three.mp3", isrc="DEABC2600009")
    song(con, "spotify:names", "Four")
    song(con, "soundcloud:names", "Four", length=203.0)
    first = ("spotify:file", "spotify:isrc", "spotify:gone", "spotify:names")
    second = ("soundcloud:file", "youtube:isrc", "deezer:here", "soundcloud:names")
    read(con, A, *[(k, f"2026-01-0{n}") for n, k in enumerate(first, 1)])
    read(con, C, *[(k, "2026-02-01") for k in second])
    assert combined.songs(con, made(con, A, C)) == ["spotify:file", "youtube:isrc", "deezer:here", "spotify:names"]


def test_other_versions_stay(con: sqlite3.Connection) -> None:
    """A remix, a live take under the song's ISRC, an extended mix, another artist's song of that name, and an
    unreleased song named as a released one."""
    song(con, "s:song", "Song", isrc="X1")
    song(con, "s:remix", "Song (Someone Remix)")
    song(con, "s:live", "Song - Live", isrc="X1")
    song(con, "s:extended", "Song (Extended Mix)", isrc="X1", length=420.0)
    song(con, "s:other", "Song", artist="Somebody Else")
    song(con, "local:mine", "Song")
    keys = ["s:song", "s:remix", "s:live", "s:extended", "s:other", "local:mine"]
    read(con, A, *[(k, "2026-01-01") for k in keys[:3]])
    read(con, B, *[(k, "2026-01-01") for k in keys[3:]])
    assert combined.songs(con, made(con, A, B)) == keys


# ---------------------------------------------------------------- in sync, a copy, a playlist gone


def test_in_sync_follows_its_playlists(con: sqlite3.Connection) -> None:
    """A song that comes is in at once, one that leaves is out, unless another of its playlists has it."""
    read(con, A, ("s:1", "2026-01-01"), ("s:2", "2026-01-02"))
    read(con, B, ("s:2", "2026-01-03"), ("s:3", "2026-01-04"))
    key = made(con, A, B)
    read(con, A, ("s:4", "2026-01-05"))
    assert combined.songs(con, key) == ["s:2", "s:3", "s:4"]
    song(con, "soundcloud:4", "s:4", "S/S - 4.flac")  # (the same song elsewhere, with a file)
    read(con, B, ("s:3", "2026-01-04"), ("soundcloud:4", "2026-01-06"))
    with con:
        con.execute("UPDATE songs SET isrc = 'Z' WHERE key IN ('s:4', 'soundcloud:4')")
    assert combined.songs(con, key) == ["s:3", "soundcloud:4"]


def test_a_copy_stays_and_goes_back_in_sync(con: sqlite3.Connection) -> None:
    song(con, "s:1", file="S/S - 1.flac")
    read(con, A, ("s:1", "2026-01-01"))
    read(con, B, ("s:2", "2026-01-02"))
    read(con, C, ("s:8", "2026-01-03"))
    key = made(con, A, B, copy=True)
    since = combined.get(con, key)["copied"]
    read(con, A, ("s:3", "2026-01-03"))
    read(con, B)
    assert combined.songs(con, key) == ["s:1"]  # (s:2 is missing and on no playlist: nothing gets it any more)
    song(con, "s:x", file="S/S - x.flac")
    with con:
        con.execute("UPDATE songs SET file = 'S/S - x.flac' WHERE key = 's:2'")
        con.execute("DELETE FROM songs WHERE key = 's:x'")
    assert combined.songs(con, key) == ["s:1", "s:2"]
    combined.save(con, 1, "All", [A, B, C], "oldest", True, key)  # one more in the copy: its songs of now
    read(con, C)
    with con:
        con.execute("UPDATE songs SET file = 'S/S - x.flac', close_match = 1 WHERE key = 's:8'")
    assert "s:2" in combined.songs(con, key) and combined.get(con, key)["copied"] == since
    combined.save(con, 1, "All", [A, B], "oldest", False, key)
    assert combined.songs(con, key) == ["s:3"] and not con.execute("SELECT 1 FROM combined_songs").fetchone()


def test_a_playlist_no_longer_synced_keeps_its_songs(con: sqlite3.Connection) -> None:
    """They stay as they were, also while someone else still syncs it, and follow again once it is synced again and
    read; taken out of the combined playlist, they go."""
    song(con, "s:1", file="S/S - 1.flac")
    follow(con, A, user=2)
    read(con, A, ("s:1", "2026-01-01"), ("s:2", "2026-01-02"))
    read(con, B, ("s:3", "2026-01-03"))
    key = made(con, A, B)
    stop(con, A)
    read(con, A, ("s:4", "2026-01-04"))  # (for the other user)
    assert combined.songs(con, key) == ["s:1", "s:3"]
    assert [(p["key"], p["followed"], bool(p["kept"]), p["title"]) for p in combined.parts(con, key)] == [
        (A, 0, True, "A"),
        (B, 1, False, "B"),
    ]
    stop(con, A, user=2)
    assert combined.songs(con, key) == ["s:1", "s:3"] and combined.parts(con, key)[0]["title"] == "A"
    follow(con, A)
    assert combined.songs(con, key) == ["s:1", "s:3"]  # (not read yet)
    read(con, A, ("s:5", "2026-01-05"))
    assert combined.songs(con, key) == ["s:3", "s:5"] and combined.parts(con, key)[0]["kept"] is None
    stop(con, A)
    combined.save(con, 1, "All", [B], "oldest", False, key)
    assert combined.songs(con, key) == ["s:3"]


def test_a_playlist_of_their_own_deleted_goes(con: sqlite3.Connection, bare_settings: Settings) -> None:
    from echolot.library.filing import Paths

    song(con, "s:1", file="S/S - 1.flac")
    own = unreleased.create(con, 1, "Mine")
    unreleased.add_to(con, 1, own, "s:1")
    read(con, A, ("s:2", "2026-01-02"))
    key, copy = made(con, own, A), made(con, own, A, copy=True, name="Copy")
    assert set(combined.songs(con, key)) == {"s:1", "s:2"}
    unreleased.delete(con, Paths(bare_settings.library_dir.parent), 1, own, "")
    assert combined.songs(con, key) == ["s:2"] and set(combined.songs(con, copy)) == {"s:1", "s:2"}


# ---------------------------------------------------------------- whose it is, what it takes


def test_only_the_users_own_playlists_can_be_combined(con: sqlite3.Connection) -> None:
    follow(con, "spotify:playlist:Z", user=2)
    key = made(con, A, B)
    for lists in ([A, "spotify:playlist:Z"], [A, key], [A, "nothing"]):
        with pytest.raises(combined.Refused, match="not your playlist"):
            made(con, *lists, name="Other")
    with pytest.raises(combined.Refused, match="at least two"):
        made(con, A, A, name="Other")
    with pytest.raises(combined.Refused, match="named all already"):
        made(con, A, B, name=" all ")
    with pytest.raises(combined.Refused, match="needs a name"):
        made(con, A, B, name=" ")
    for change in (
        lambda: combined.save(con, 2, "Mine now", ["spotify:playlist:Z"], "oldest", False, key),
        lambda: combined.show_playlist(con, 2, key, False),
        lambda: combined.delete(con, 2, key),
    ):
        with pytest.raises(combined.Refused, match="not one of your"):
            change()
    assert combined.get(con, key, 2) is None and combined.of(con, 2) == []
    with pytest.raises(combined.Refused, match="named ALL already"):  # one of your own takes no combined one's name
        unreleased.create(con, 1, "ALL")
    assert [r["title"] for r in combined.of(con, 1)] == ["All"]


def test_nothing_else_counts_it(con: sqlite3.Connection) -> None:
    """The rows and figures the other pages, the searches and the history go by are the same with one."""
    read(con, A, ("s:1", "2026-01-01"), ("s:2", "2026-01-02"))
    read(con, B, ("s:2", "2026-01-01"))

    def figures() -> list:
        tables = ("lists", "list_songs", "list_history", "sources", "changes", "events", "facts_dirty")
        rows = [[tuple(r) for r in con.execute(f"SELECT * FROM {t}")] for t in tables]
        pages = [
            json.dumps([dict(r) for r in stats.lists(con, 1)]),
            stats.missing_count(con, 1),
            stats.missing(con, uid=1),
        ]
        return rows + pages + [sources.as_config(con, 1), configfile.export_data(con)]

    before = figures()
    made(con, A, B)
    made(con, A, B, copy=True, name="Copy")
    assert figures() == before


def test_it_is_a_navidrome_playlist_of_its_user(con: sqlite3.Connection, bare_settings: Settings) -> None:
    song(con, "s:1", file="S/S - 1.flac")
    read(con, A, ("s:2", "2026-01-02"))
    read(con, B, ("s:1", "2026-01-01"))
    key, folder = made(con, A, B, name="Trance"), bare_settings.library_dir.parent / "playlists"
    playlists.write(con, folder)
    file = folder / "owner" / f"echolot-combined-{key.removeprefix(combined.KEY)}.m3u"
    assert file.read_text().splitlines() == ["#EXTM3U", "#PLAYLIST:Trance", "../../tracks/S/S - 1.flac"]
    rel = f"owner/{file.name}"
    assert playlists.comments(con)[rel] == "Several playlists as one · made in Echolot · 1 song missing"
    combined.show_playlist(con, 1, key, False)
    playlists.write(con, folder)
    assert not file.exists() and rel in json.loads(db.get_meta(con, "playlists_gone"))
    assert [e.song for e in exports.plan(con, key, "original")] == ["s:1"]


# ---------------------------------------------------------------- the pages


@pytest.fixture
def client(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.setattr(listening, "_start", lambda: None)  # (the sender's thread would outlive the test)
    listening.forget()
    yield login(create_app(settings))
    listening.forget()


LIKES, SET = "spotify:likes:1", "soundcloud:someone/sets/trance"


def create(client: TestClient, name: str = "Trance", **more) -> str:
    r = client.post("/playlists/combine", data={"name": name, "list": [LIKES, SET]} | more, headers=SCRIPT)
    assert r.status_code == 200, r.text
    return r.json()["href"].removeprefix("/lists/")


def test_it_is_made_shown_played_and_deleted(client: TestClient, settings: Settings) -> None:
    form = client.get("/playlists/combine", params={"first": SET}).text
    assert form.index("Trance") < form.index("Liked Songs") and form.count(" checked>") == 2  # (the set, In sync)
    key = create(client)
    page = client.get(f"/lists/{key}").text
    assert "Combined playlist</span>" in page and "In sync with its playlists" in page
    assert "<span>4 songs ·</span>" in page and f'href="/lists/{LIKES}"' in page
    assert "/held/choose" not in page and "data-drag" not in page and "?show=missing" in page
    assert client.get(f"/lists/{key}", params={"show": "missing"}).status_code == 200
    for where in ("/library", "/", "/search/quick?q=trance"):
        assert f"/lists/{key}" in client.get(where).text, where
    queue = client.get("/player/queue", params={"list": key}).json()
    assert queue["title"] == "Trance" and len(queue["songs"]) == 3
    assert client.post("/player/played", data={"song": "spotify:s1", "list": key}).status_code == 204
    con = db.connect(settings.db_path)
    assert [r[0] for r in con.execute("SELECT list_key FROM list_plays")] == [key]  # (it moves up on Home)
    con.close()
    assert client.get("/exports/estimate", params={"key": key}).status_code == 200
    r = client.post("/held/choose", data={"key": key, "song": "spotify:s1", "choice": "out"})
    assert r.status_code == 404
    client.post(f"/playlists/combined/{key}/delete")
    assert client.get(f"/lists/{key}").status_code == 404 and client.get(f"/lists/{LIKES}").status_code == 200
    con = db.connect(settings.db_path)
    assert not con.execute("SELECT 1 FROM list_plays UNION SELECT 1 FROM combined_lists").fetchall()
    con.close()


def test_a_song_it_keeps_still_plays(settings: Settings, login: Callable[..., TestClient]) -> None:
    """Of a playlist no longer synced: on none of the user's playlists, yet theirs to play. Not anybody else's."""
    app = create_app(settings)
    con = db.connect(settings.db_path)
    sam, kim = login(app, "sam", admin=False), login(app, "kim", admin=False)
    uid = con.execute("SELECT id FROM users WHERE name = 'sam'").fetchone()[0]
    with con:
        columns = "user_id, key, service, url, position, added"
        insert(
            con,
            "sources",
            columns,
            [(uid, k, k.split(":")[0], f"https://x/{n}", n, "t") for n, k in enumerate((LIKES, SET))],
        )
    sources.sync_table(con)
    key = combined.save(con, uid, "Mix", [LIKES, SET], "oldest", False)
    with con:
        con.execute("DELETE FROM sources WHERE user_id = ?", (uid,))
    sources.sync_table(con)
    con.close()
    page = sam.get(f"/lists/{key}").text
    assert page.count("not synced any more, its songs stay") == 2 and f'href="/lists/{LIKES}"' not in page
    assert len(sam.get("/player/queue", params={"list": key}).json()["songs"]) == 3
    assert sam.get("/player/audio", params={"song": "spotify:s1"}).status_code == 200
    assert kim.get("/player/audio", params={"song": "spotify:s1"}).status_code == 404
    assert kim.get(f"/lists/{key}").status_code == 404 and key not in kim.get("/library").text
    assert kim.get("/playlists/combine", params={"key": key}).status_code == 404
    assert kim.get("/player/queue", params={"list": key}).status_code == 404
    r = kim.post("/playlists/combine", data={"name": "X", "list": [LIKES], "key": key}, headers=SCRIPT)
    assert r.status_code == 400
    kim.post(f"/playlists/combined/{key}/delete")
    assert sam.get(f"/lists/{key}").status_code == 200


def test_why_not_is_said_and_it_can_be_changed(client: TestClient, settings: Settings) -> None:
    r = client.post("/playlists/combine", data={"name": "Trance", "list": [LIKES]}, headers=SCRIPT)
    assert r.status_code == 400 and r.json()["detail"] == "Pick at least two playlists."
    key = create(client)
    changed = {"key": key, "list": [SET, LIKES], "arrange": "blocks", "mode": "copy"}
    assert create(client, "Renamed", **changed) == key
    page = client.get(f"/lists/{key}").text
    assert "<h1>Renamed</h1>" in page and "Copy of " in page and "In sync with" not in page
    con = db.connect(settings.db_path)
    assert combined.songs(con, key)[0] == "soundcloud:1001" and combined.get(con, key, OWNER)["copied"]
    con.close()
    client.post(f"/playlists/combined/{key}/playlist", data={"show": ""})
    assert "no Navidrome playlist" in client.get(f"/lists/{key}").text
    assert catalog.LOCAL not in key
