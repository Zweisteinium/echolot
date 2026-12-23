"""Which songs a list takes (library/takes): the rules, YouTube likes sorted as they are read, choices on the list
page, and SoundCloud's long uploads held before they are downloaded."""

import json
import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import soundcloud, youtube
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import takes
from echolot.library.discover import Hit
from echolot.services import catalogs, spotify
from echolot.services import youtube as youtube_api
from echolot.settings import sources
from echolot.settings.vault import Vault
from echolot.web import create_app

LIKES = "youtube:likes:1"
SONGS = takes.Rule("songs", 12)


def test_where_a_song_goes() -> None:
    p = takes.place
    assert p(SONGS, "spotify", None, 9000) is None  # a catalogue's song: always
    assert p(SONGS, "youtube", "release", 9000) is None  # a release, at any length
    assert p(SONGS, "youtube", "official", 200) is None and p(SONGS, "youtube", "official", 900) == "long"
    assert p(SONGS, "youtube", "upload", 200) == "unreleased" and p(SONGS, "youtube", None, 200) == takes.WAIT
    assert p(SONGS, "soundcloud", None, 600) is None and p(SONGS, "soundcloud", "upload", 3600) == "long"
    assert p(takes.Rule("strict", 12), "youtube", "upload", 200) == "skip"
    assert p(takes.Rule("all", None), "youtube", None, 7200) is None  # everything, no limit: nothing to judge
    assert p(takes.Rule("all", 60), "youtube", "upload", 7200) == "skip"  # everything up to an hour
    assert p(SONGS, "youtube", "upload", 200, "keep") is None and p(SONGS, "spotify", None, 200, "out") == "out"
    assert takes.default(LIKES) == SONGS and takes.default("soundcloud:me/likes") == SONGS
    assert takes.default("youtube:playlist:PL1") == takes.Rule("all", None)
    assert takes.default("spotify:likes:1") == takes.Rule("all", None) and not takes.sorted_by_rule("spotify:likes:1")


def video(vid: str, title: str, seconds: int, kind: str = "ugc", channel: str = "Someone") -> dict:
    return {"id": vid, "title": title, "artists": [channel], "album": "", "length": seconds, "kind": kind}


VIDEOS = [
    video("o1", "Artist O - Official (Official Video)", 200, "omv", "Artist O"),
    video("r1", "Artist R - Tune (Somebody Remix)", 240),
    video("m1", "funny cat song", 90, channel="Cats"),
    video("d1", "Artist D - Released", 180),
    video("s1", "Big DJ set | 2 h", 7200, channel="Club"),
]


class NoSpotify:
    def __init__(self, *a, **k) -> None:
        raise spotify.SpotifyError("not set up")


@pytest.fixture
def liked(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> dict:
    """User 1's YouTube Likes: `videos` as YouTube Music lists them; Deezer has "Artist D - Released" (`down`:
    Deezer does not answer)."""
    state = {"videos": list(VIDEOS), "down": False, "asked": []}

    def playlist(pid: str, login: dict | None = None) -> dict:
        songs = state["videos"]
        return {
            "title": "Liked Music",
            "image": None,
            "author": None,
            "songs": songs,
            "listed": [v["id"] for v in songs],
        }

    def deezer(query: str, limit: int = 20) -> list[Hit]:
        state["asked"].append(query)
        if state["down"]:
            raise catalogs.CatalogError("not reachable")
        return [Hit("deezer", 0, "Artist D", "Released", 181)] if "Released" in query else []

    monkeypatch.setattr(spotify, "Spotify", NoSpotify)
    monkeypatch.setattr(youtube_api, "login_of", lambda con, vault, uid: {"cookie": "SID=1"})
    monkeypatch.setattr(youtube_api, "playlist", playlist)
    monkeypatch.setattr(catalogs, "deezer", deezer)
    monkeypatch.setattr(takes.time, "sleep", lambda s: None)
    con = db.connect(settings.db_path)
    sources.set_likes(con, 1, "youtube", True)
    con.close()
    return state


def read(settings: Settings) -> str:
    r = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return youtube.run(r)


def placed(con, key: str = LIKES) -> tuple[list[str], dict[str, str]]:
    """The list's songs it takes (their ids, in order) and those it holds (id -> why)."""
    taken = con.execute("SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position", (key,)).fetchall()
    held = con.execute("SELECT song_key, why FROM list_held WHERE list_key = ?", (key,)).fetchall()
    return [r[0].split(":")[1] for r in taken], {r[0].split(":")[1]: r[1] for r in held}


def test_youtube_likes_take_the_songs_and_ask_about_the_rest(settings: Settings, liked: dict) -> None:
    assert read(settings).startswith("1 playlist, 1 changed")
    con = db.connect(settings.db_path)
    assert placed(con) == (["o1", "r1", "d1"], {"m1": "unreleased", "s1": "long"})
    kinds = dict(con.execute("SELECT song_key, kind FROM song_uploads WHERE kind IS NOT NULL"))
    assert kinds == {
        "youtube:o1": "official",
        "youtube:r1": "version",
        "youtube:m1": "upload",
        "youtube:d1": "release",
        "youtube:s1": "upload",
    }
    assert len(liked["asked"]) == 3  # Deezer only where a song's own signs leave it open
    title = "SELECT video_title FROM song_uploads WHERE song_key = 'youtube:m1'"
    assert con.execute(title).fetchone()[0] == "funny cat song"  # (what the page shows of it)
    positions = [r[0] for r in con.execute("SELECT position FROM list_songs WHERE list_key = ? ORDER BY 1", (LIKES,))]
    assert positions == [0, 1, 3]  # (its place in the list, shared with list_held)
    assert takes.asks(con, 1) == 2
    con.close()


def test_a_song_waits_while_deezer_does_not_answer(settings: Settings, liked: dict) -> None:
    liked["down"] = True
    read(settings)
    con = db.connect(settings.db_path)
    assert placed(con)[1] == {"m1": "wait", "d1": "wait", "s1": "wait"}  # neither searched nor asked yet
    liked["down"] = False
    read(settings)  # the same list: read again for the waiting ones
    assert placed(con) == (["o1", "r1", "d1"], {"m1": "unreleased", "s1": "long"})
    con.close()


def test_two_reads_must_agree_before_songs_go(settings: Settings, liked: dict) -> None:
    liked["videos"] = [video(f"v{n}", f"Artist - Song {n} (Remix)", 200) for n in range(20)]
    read(settings)
    con = db.connect(settings.db_path)
    liked["videos"] = liked["videos"][:5]  # a part of the list, or the YouTube likes turned off
    assert read(settings) == "1 playlist, 0 changed" and len(placed(con)[0]) == 20
    liked["videos"] = [video(f"v{n}", f"Artist - Song {n} (Remix)", 200) for n in range(20)]
    assert read(settings) == "1 playlist, 0 changed"  # all back: nothing happened
    liked["videos"] = liked["videos"][:5]
    read(settings)
    assert read(settings).startswith("1 playlist, 1 changed") and len(placed(con)[0]) == 5  # twice: gone
    before, after, _ = json.loads(db.get_meta(con, youtube.DROP + LIKES))
    assert (before, after) == (20, 5)  # (the card tells of it)
    con.close()


def test_choices_on_the_list_page(settings: Settings, liked: dict, login: Callable[..., TestClient]) -> None:
    read(settings)
    client = login(create_app(settings))
    page = client.get(f"/lists/{LIKES}").text
    assert "Waiting for you" in page and "funny cat song" in page and "Long videos" in page
    assert "2 wait for you" in page and "Which songs" in page
    assert 'title="Sync: 2"' in page  # (the sidebar)
    r = client.post("/held/choose", data={"key": LIKES, "choice": "keep", "song": "youtube:m1"}, follow_redirects=False)
    assert r.status_code == 303 and "It+comes+in." in r.headers["location"]
    con = db.connect(settings.db_path)
    assert placed(con) == (["o1", "r1", "m1", "d1"], {"s1": "long"})
    assert {"search_new", "library"} <= set(client.app.state.worker.requested)
    out = {"key": LIKES, "choice": "out", "song": ["youtube:s1", "youtube:o1"]}
    r = client.post("/held/choose", data=out, headers={"HX-Request": "true"})
    assert "Left out" in r.text and "left out by you" in r.text
    assert placed(con) == (["r1", "m1", "d1"], {"o1": "out", "s1": "out"})
    client.post("/held/choose", data={"key": LIKES, "choice": "keep", "song": "youtube:o1"})  # Take it
    assert placed(con)[0] == ["o1", "r1", "m1", "d1"]
    assert client.post("/held/choose", data={"key": "spotify:likes:9", "choice": "out", "song": "x"}).status_code == 404
    # the rule: songs only leaves the rest out unasked; everything up to 60 min takes all but the set
    client.post("/held/choose", data={"key": LIKES, "choice": "undo", "song": ["youtube:m1", "youtube:s1"]})
    client.post("/held/rule", data={"key": LIKES, "takes": "strict", "longest": "12"})
    assert placed(con) == (["o1", "r1", "d1"], {"m1": "skip", "s1": "skip"}) and takes.asks(con, 1) == 0
    client.post("/held/rule", data={"key": LIKES, "takes": "all", "longest": "60"})
    assert placed(con) == (["o1", "r1", "m1", "d1"], {"s1": "skip"})
    r = client.post("/held/rule", data={"key": LIKES, "takes": "all", "longest": "0"}, follow_redirects=False)
    assert "1+to+600+minutes" in r.headers["location"]
    con.close()


def test_an_upload_is_the_same_song_as_one_the_library_has(
    settings: Settings, liked: dict, login: Callable[..., TestClient]
) -> None:
    """Chug Life: the video "Thomas the Dank Engine - Lyrics - Chug Life - SFM" is a song the library has (whose
    file has other names: Review linked it), linked to that file by its name and length."""
    liked["videos"] = [video("t1", "First Song - Lyrics - Chug Life - SFM", 215)]  # (Artist A - First Song, 201 s)
    read(settings)
    client = login(create_app(settings))
    page = client.get(f"/lists/{LIKES}").text
    assert "Maybe you have it:" in page and "Artist A – First Song" in page
    found = client.get("/held/match", params={"key": LIKES, "song": "youtube:t1", "q": "first"}).text
    assert "Artist A – First Song" in found
    con = db.connect(settings.db_path)
    with con:
        sql = "UPDATE songs SET artist = 'Artiste A', title = 'Premier Chant', link = ? WHERE key = 'spotify:s1'"
        con.execute(sql, ('["Artist A", "First Song", 201]',))
        con.execute("UPDATE files SET duration = 201 WHERE path = 'Artist A/Artist A - First Song.mp3'")
    con.close()
    client.post("/held/same", data={"key": LIKES, "song": "youtube:t1", "to": "spotify:s1"})
    con = db.connect(settings.db_path)
    assert placed(con) == (["t1"], {})
    row = con.execute("SELECT file, link FROM songs WHERE key = 'youtube:t1'").fetchone()
    assert tuple(row) == ("Artist A/Artist A - First Song.mp3", '["Artist A", "First Song", 201]')  # (no download)
    con.close()


def test_leave_out_any_song_of_a_list(settings: Settings, login: Callable[..., TestClient]) -> None:
    client = login(create_app(settings))
    assert "Leave Artist A – First Song out of this playlist" in client.get("/lists/spotify:likes:1").text
    client.post("/held/choose", data={"key": "spotify:likes:1", "choice": "out", "song": "spotify:s1"})
    con = db.connect(settings.db_path)
    assert placed(con, "spotify:likes:1") == (["s2", "s3"], {"s1": "out"})
    assert "Which songs" not in client.get("/lists/spotify:likes:1").text  # (a catalogue's list has no rule)
    con.close()


def test_soundcloud_holds_a_long_upload_before_downloading_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The likes' download skips one longer than 12 min; it is stored from its page and asked about."""
    from test_lists import FakeYtDlp

    calls: list[tuple[float | None, list[str]]] = []  # (longest, the songs) per download

    class Sets(FakeYtDlp):
        def download(self, tracks, folder, stop, longest=None) -> list[dict]:
            calls.append((longest, [tid for tid, _ in tracks]))
            return super().download([t for t in tracks if t[0] != "3003"], folder, stop)  # (too long: skipped)

        def meta(self, url: str, stop) -> dict:
            if url.endswith("3003"):
                return {"formats": [{}], "uploader": "DJ", "title": "Club night set", "duration": 3600}
            return super().meta(url, stop)

    from echolot.library import audio
    from echolot.services import ytdlp

    monkeypatch.setattr(ytdlp, "YtDlp", Sets)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    monkeypatch.setattr(catalogs, "deezer", lambda q, limit=20: [])
    run = Run(BY_NAME["soundcloud"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    soundcloud.run(run)
    assert sorted(calls, key=str) == [(720, ["3003"]), (None, ["2002"])]  # (2002 is on the set too: any length)
    con = db.connect(settings.db_path)
    assert placed(con, "soundcloud:someone/likes") == (["1001", "2002"], {"3003": "long"})
    calls.clear()
    soundcloud.run(run)
    assert calls == []  # held: not downloaded again
    takes.choose(con, "soundcloud:someone/likes", ["soundcloud:3003"], "keep", 1)
    takes.apply(con, "soundcloud:someone/likes")
    soundcloud.run(run)
    assert calls == [(None, ["3003"])]  # kept: at any length
    con.close()
