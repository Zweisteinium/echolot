"""YouTube Music with a login (services/youtube, jobs/lists.youtube, web/accounts): the browser's cookie as it
is pasted, the library with Liked Music first, Liked Music and a private list read with a follower's login (a
public list as nobody), and connecting and disconnecting on the Playlists page."""

import json
import threading
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import lists
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.services import youtube, ytdlp
from echolot.settings import sources
from echolot.settings.vault import Vault
from echolot.web import create_app

COOKIE = "VISITOR_INFO1_LIVE=v1; SID=s.1; __Secure-3PAPISID=abc/DEF; LOGIN_INFO=AFm:QUQ="
LOGIN = {"cookie": COOKIE, "authuser": "0"}
PRIVATE = "PLprivateaaaaaaaaaaaaaaaaaaaaaaaaa"


def test_a_pasted_login() -> None:
    """The cookie header's value, the headers or the request as cURL (Chrome: -b, Firefox: -H 'Cookie: ...')."""
    assert youtube.parse_login(f" {COOKIE}\n") == LOGIN
    headers = f"accept: */*\ncookie: {COOKIE}\nx-goog-authuser: 1\nx-origin: https://music.youtube.com"
    assert youtube.parse_login(headers) == LOGIN | {"authuser": "1"}
    browse = "curl 'https://music.youtube.com/youtubei/v1/browse?prettyPrint=false' -H 'content-type: application/json'"
    for cookie in (f"-b '{COOKIE}'", f"-H 'Cookie: {COOKIE}'"):
        pasted = f"{browse} {cookie} -H 'X-Goog-AuthUser: 0' --data-raw '{{\"context\":{{}}}}'"
        assert youtube.parse_login(pasted) == LOGIN
    with pytest.raises(youtube.YouTubeError, match="no YouTube login"):
        youtube.parse_login("VISITOR_INFO1_LIVE=v1; YSC=y")  # logged out: nothing to sign with


def test_a_login_bound_to_its_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chrome and Edge may bind a login to the device: Google ends a copy within hours. It is refused when pasted,
    and one stored before says why it ended."""
    bound = f"{COOKIE}; __Secure-1PSIDTS=sidts-1; __Secure-1PSIDRTS=rts-1; __Secure-3PSIDRTS=rts-3"
    with pytest.raises(youtube.YouTubeError, match=r"only in the browser it came from.*Firefox"):
        youtube.parse_login(f"cookie: {bound}")

    class LoggedOut:
        def get_account_info(self) -> dict:
            raise KeyError("activeAccountHeaderRenderer")  # (YouTube answered as to nobody)

    monkeypatch.setattr(youtube, "_client", lambda login=None: LoggedOut())
    with pytest.raises(youtube.YouTubeError, match=r"YouTube ended this login.*Firefox"):
        youtube.me({"cookie": bound, "authuser": "0"})
    with pytest.raises(youtube.YouTubeError, match=r"did not accept the login\. Copy the cookie again\."):
        youtube.me(LOGIN)


class FakeYTMusic:
    """YouTube Music's answers as ytmusicapi parses them."""

    def get_library_playlists(self, limit=None) -> list[dict]:
        mine = {"playlistId": "PLmine", "title": "Mine", "thumbnails": [{"url": "s"}, {"url": "https://img/mine"}]}
        hits = {"playlistId": "RDCLAKhits", "title": "Hits", "thumbnails": [], "count": "50"}
        return [
            mine | {"count": "1,204", "owned": True, "description": "Rick • 1,204 songs"},
            {"playlistId": "SE", "title": "Episodes for later", "description": "Auto playlist"},
            {"playlistId": "LM", "title": "Liked Music", "thumbnails": [{"url": "https://img/liked"}]},
            hits | {"owned": False, "description": "YouTube Music • 50 songs"},
        ]

    def get_playlist(self, pid: str, limit=None) -> dict:
        song = {"videoId": "v1", "title": "Song A", "artists": [{"name": "Artist A"}], "album": {"name": "Album"}}
        tracks = [
            song | {"duration_seconds": 200, "videoType": "MUSIC_VIDEO_TYPE_ATV", "isAvailable": True},
            {"videoId": "v2", "title": "Blocked", "artists": [], "album": None, "isAvailable": False},
            {"videoId": None, "title": "Deleted video"},
        ]
        return {"title": "Liked Music", "thumbnails": [], "author": None, "tracks": tracks}


def test_the_library_and_a_list_with_the_login(monkeypatch: pytest.MonkeyPatch) -> None:
    used: list = []
    monkeypatch.setattr(youtube, "_client", lambda login=None: used.append(login) or FakeYTMusic())
    found = youtube.library(LOGIN)
    assert [(p["id"], p["liked"], p["own"], p["owner"], p["songs"]) for p in found] == [
        ("LM", True, False, "", None),
        ("PLmine", False, True, "", 1204),
        ("RDCLAKhits", False, False, "YouTube Music", 50),
    ]  # Liked Music first, Episodes for later left out
    assert found[0]["image"] == "https://img/liked" and found[1]["image"] == "https://img/mine"
    liked = youtube.playlist("LM", LOGIN)
    assert liked["listed"] == ["v1", "v2"]  # greyed out: listed, but not a song that plays
    song = {"id": "v1", "title": "Song A", "artists": ["Artist A"], "album": "Album", "length": 200, "kind": "atv"}
    assert liked["songs"] == [song]
    assert used == [LOGIN, LOGIN]


def test_a_library_without_liked_music_still_has_it(monkeypatch: pytest.MonkeyPatch) -> None:
    class Bare(FakeYTMusic):
        def get_library_playlists(self, limit=None) -> list[dict]:
            return [p for p in super().get_library_playlists() if p["playlistId"] != "LM"]

    monkeypatch.setattr(youtube, "_client", lambda login=None: Bare())
    assert [p["id"] for p in youtube.library(LOGIN)] == ["LM", "PLmine", "RDCLAKhits"]


@pytest.fixture
def yt(monkeypatch: pytest.MonkeyPatch) -> dict:
    """What YouTube Music hands out: a public list to nobody, Liked Music and the private list only with a
    login. `asked`: (list, whose cookie); `listed`: the lists yt-dlp was asked for."""
    state: dict = {"asked": [], "listed": []}
    song = {"title": "Song A", "artists": ["Artist A"], "album": "", "length": 200, "kind": "atv"}
    songs = {"v1": song | {"id": "v1"}, "v3": song | {"id": "v3", "title": "Song C"}}
    content = {"LM": ["v1"], PRIVATE: ["v1", "v3"]}

    def playlist(pid: str, login: dict | None = None) -> dict:
        state["asked"].append((pid, login and login["cookie"]))
        if login is None:
            raise youtube.YouTubeError("not readable: private, deleted or no answer")
        ids = content[pid]
        about = {"title": "Liked Music" if pid == "LM" else "Secret", "image": None, "author": None}
        return about | {"songs": [songs[v] for v in ids], "listed": [*ids, "v9"]}  # v9: greyed out

    monkeypatch.setattr(youtube, "playlist", playlist)
    monkeypatch.setattr(ytdlp.YtDlp, "video_ids", lambda self, url, stop: state["listed"].append(url) or None)
    return state


def read(settings: Settings) -> str:
    r = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return lists.youtube(r)


def test_liked_music_and_a_private_list_are_read_with_a_login(settings: Settings, yt: dict) -> None:
    vault = Vault.from_env(settings.data_dir, {})
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (2, 'sam', 'now')")
    sources.set_likes(con, 1, "youtube", True)
    sources.add_list(con, 1, f"https://music.youtube.com/playlist?list={PRIVATE}")
    sources.add_list(con, 2, f"https://www.youtube.com/playlist?list={PRIVATE}")  # (followed by two)
    assert sources.as_config(con, 1)["youtube"] == {"likes": True, "playlists": [youtube.playlist_url(PRIVATE)]}
    assert "failed: " in read(settings)  # nobody's login yet
    with con:
        vault.set(con, youtube.login_name(2), json.dumps(LOGIN))  # the private list's other follower
        vault.set(con, youtube.login_name(1), json.dumps(LOGIN | {"cookie": "SID=1; __Secure-3PAPISID=one"}))
    yt["asked"].clear()
    assert read(settings) == "2 playlists, 2 changed; 2 new songs to search"
    assert yt["asked"] == [
        ("LM", "SID=1; __Secure-3PAPISID=one"),  # Liked Music: only its user's login, never as nobody
        (PRIVATE, None),
        (PRIVATE, "SID=1; __Secure-3PAPISID=one"),  # the oldest follower's login
    ]
    assert yt["listed"] == []  # yt-dlp has no login: the order YouTube Music gives
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, ("youtube:likes:1",))] == ["youtube:v1"]
    assert [r[0] for r in con.execute(listed, (f"youtube:playlist:{PRIVATE}",))] == ["youtube:v1", "youtube:v3"]
    titles = {r[0]: r[1:] for r in con.execute("SELECT key, title, cover_url FROM lists WHERE service = 'youtube'")}
    assert titles["youtube:likes:1"] == ("YouTube Likes", youtube.LIKES_IMAGE)  # as the other likes: their own
    assert titles[f"youtube:playlist:{PRIVATE}"][0] == "Secret"
    con.close()


def test_the_account_on_the_playlists_page(
    settings: Settings, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cookie connects the account if YouTube names it; its library shows as cards, Liked Music first;
    disconnecting keeps the lists."""
    me = {"name": "Rick D", "handle": "@rickd"}
    monkeypatch.setattr(youtube, "me", lambda login: me if login == LOGIN else pytest.fail(str(login)))
    liked = {"id": "LM", "title": "Liked Music", "liked": True, "own": False, "owner": "", "image": None, "songs": None}
    mine = liked | {"id": PRIVATE, "title": "Secret", "liked": False, "own": True, "songs": 3}
    hits = mine | {"id": "RDCLAKhits", "title": "Hits", "own": False, "owner": "YouTube Music"}
    monkeypatch.setattr(youtube, "library", lambda login: [liked, mine, hits])
    client = login(create_app(settings))
    assert 'id="youtube"' in client.get("/sync").text
    r = client.post("/accounts/youtube", data={"login": "SID=1; HSID=2"}, follow_redirects=False)
    assert "That+has+no+YouTube+login" in r.headers["location"]
    r = client.post("/accounts/youtube", data={"login": f"cookie: {COOKIE}"})
    assert "YouTube Music connected as Rick D." in r.text and "Connected as Rick D" in r.text
    assert "YouTube Music: connected as Rick D" in client.get("/accounts/line").text
    cards = client.get("/sources/found/youtube").text
    assert cards.index("YouTube Likes") < cards.index("Secret") < cards.index("By YouTube Music")
    assert youtube.LIKES_IMAGE in cards
    uid = int(cards.split('value="youtube:likes:')[1].split('"')[0])
    form = {"key": f"youtube:likes:{uid}", "service": "youtube", "url": "likes", "mode": "playlist"}
    assert client.post("/sources/follow", data=form).status_code == 200
    con = db.connect(settings.db_path)
    assert sources.as_config(con, uid)["youtube"] == {"likes": True}
    assert "youtube" in client.app.state.worker.requested
    r = client.post("/accounts/youtube/disconnect")
    assert "YouTube Music disconnected. Your playlists and songs stay." in r.text
    assert not client.app.state.vault.has(con, youtube.login_name(uid))
    assert sources.as_config(con, uid)["youtube"] == {"likes": True}  # the list stays synced
    con.close()
