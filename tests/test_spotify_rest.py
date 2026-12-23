"""Spotify's rate limit (services/spotify): a short Retry-After is waited out, a long one stops every request
until then, across a restart. An app capped at 10 results a request gets the rest page by page. Also reading
Liked Songs only up to the first known one."""

import email.message
import io
import json
import threading
import time
import urllib.error

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import lists
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.services import spotify
from echolot.settings.vault import Vault


@pytest.fixture
def client(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(spotify, "_rest", {"until": 0.0})
    monkeypatch.setattr(spotify, "SPACING", 0)
    monkeypatch.setattr(spotify, "_me", {})
    monkeypatch.setattr(spotify, "_capped", {"app": False})
    con = db.connect(settings.db_path)
    sp = spotify.Spotify.__new__(spotify.Spotify)
    sp.con, sp.vault, sp.creds = con, None, spotify.Credentials("id", "secret", "refresh", 1)
    monkeypatch.setattr(sp, "token", lambda: "token")
    yield sp
    con.close()


def answer(monkeypatch: pytest.MonkeyPatch, *responses: object) -> list[str]:
    """Spotify's answers in turn: a dict (JSON) or (status, Retry-After); returns the URLs asked."""
    asked: list[str] = []
    queue = list(responses)

    def urlopen(req, timeout=0):
        asked.append(req.full_url)
        r = queue.pop(0)
        if isinstance(r, tuple):
            headers = email.message.Message()
            headers["Retry-After"] = str(r[1])
            raise urllib.error.HTTPError(req.full_url, r[0], "Too Many Requests", headers, io.BytesIO(b""))
        return io.BytesIO(json.dumps(r).encode())

    monkeypatch.setattr(spotify.urllib.request, "urlopen", urlopen)
    return asked


def test_a_long_retry_after_stops_every_request_until_then(client, monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr(spotify.time, "sleep", slept.append)
    asked = answer(monkeypatch, (429, 5), {"id": "me"}, (429, 25000))
    assert client.get("/me") == {"id": "me"} and slept == [5]  # a short wait: waited out, asked again
    with pytest.raises(spotify.SpotifyResting, match="wait until"):
        client.get("/me/tracks")
    assert len(asked) == 3
    with pytest.raises(spotify.SpotifyResting):
        client.get("/me/playlists")  # not asked: still resting
    assert len(asked) == 3
    spotify._rest["until"] = 0.0  # a restart: kept in the database
    assert spotify.resting_until(client.con) > time.time() + 24000
    with pytest.raises(spotify.SpotifyResting):
        client.get("/me/playlists")
    assert len(asked) == 3


def test_an_app_capped_at_10_results_gets_the_rest_page_by_page(client, monkeypatch: pytest.MonkeyPatch) -> None:
    def page(n: int, offset: int) -> dict:
        nxt = f"{spotify.API}/search?q=x&type=track&offset={offset + 10}&limit=10" if offset + 10 < 30 else None
        return {"tracks": {"items": [{"id": f"t{offset + i}"} for i in range(n)], "next": nxt}}

    asked = answer(monkeypatch, (400, 0), page(10, 0), page(10, 10), page(10, 20))
    found = client.search("x", 25)
    assert [t["id"] for t in found] == [f"t{i}" for i in range(25)]
    assert "limit=25" in asked[0] and all("limit=10" in url for url in asked[1:]) and len(asked) == 4
    asked = answer(monkeypatch, {"items": []})
    client.get("/artists/a/albums?limit=50")
    assert asked == [f"{spotify.API}/artists/a/albums?limit=10"]  # (known now: not asked for more again)


def test_only_the_songs_liked_since_are_read(client, monkeypatch: pytest.MonkeyPatch) -> None:
    def page(ids: list[str], total: int, more: bool) -> dict:
        items = [
            {"track": {"id": i, "name": f"Song {i}", "artists": [{"name": "A"}], "duration_ms": 1000}} for i in ids
        ]
        return {"items": items, "total": total, "next": "https://api.spotify.com/v1/next" if more else None}

    asked = answer(monkeypatch, page(["n1", "n2", "o1"], 4, True))
    assert [s["id"] for s in client.liked_since({"o1", "o2"}, 2) or []] == ["n1", "n2"] and len(asked) == 1
    answer(monkeypatch, page(["n1", "o1"], 2, True))  # one added, one unliked: read all
    assert client.liked_since({"o1", "o2"}, 2) is None
    answer(monkeypatch, {"id": "me"})
    assert client.me() == client.me() == {"id": "me"}  # asked once


def test_the_lists_wait_while_spotify_rests(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    con = db.connect(settings.db_path)
    with con:
        db.set_meta(con, spotify.REST_KEY, str(time.time() + 3600))
    con.close()
    monkeypatch.setattr(spotify, "Spotify", lambda *a, **k: pytest.fail("asked Spotify while it rests"))
    run = Run(BY_NAME["sync"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    assert "asked Echolot to wait until" in lists.fetch_spotify(run)
    con = db.connect(settings.db_path)
    assert not con.execute("SELECT 1 FROM changes WHERE change = 'unreadable'").fetchone()
    con.close()


def test_a_playlist_is_read_from_its_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    tracks = [{"uri": "spotify:track:t1"}, {"uri": "spotify:episode:x"}, {"uri": "spotify:track:t2"}]
    cover = {"sources": [{"url": "https://img/c"}]}
    entity = {"name": "This Is Someone", "subtitle": "Spotify", "coverArt": cover, "trackList": tracks}
    data = json.dumps({"props": {"pageProps": {"state": {"data": {"entity": entity}}}}})
    page = f'<html><script id="__NEXT_DATA__" type="application/json">{data}</script></html>'
    monkeypatch.setattr(spotify.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(page.encode()))
    got = spotify.embedded("37i9")
    assert got == {"name": "This Is Someone", "image": "https://img/c", "owner": "Spotify", "tracks": ["t1", "t2"]}
    monkeypatch.setattr(spotify.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(b"<html></html>"))
    with pytest.raises(spotify.SpotifyError, match="embed not readable"):
        spotify.embedded("37i9")
    gone = json.dumps({"props": {"pageProps": {"status": 404, "title": "Page not found"}}})  # (with HTTP 200)
    page = f'<html><script id="__NEXT_DATA__" type="application/json">{gone}</script></html>'
    monkeypatch.setattr(spotify.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(page.encode()))
    with pytest.raises(spotify.SpotifyNotFound, match="deleted or made private"):
        spotify.embedded("47Tl")


def test_an_artists_picture_is_the_smallest_wide_enough() -> None:
    """Of Spotify's images of an artist, the smallest at least PICTURE px wide is shown, else the largest."""
    images = [{"url": f"https://i.scdn.co/{w}", "width": w, "height": w} for w in (640, 160, 320)]
    assert spotify.picture(images) == "https://i.scdn.co/320"
    assert spotify.picture(images[1:2]) == "https://i.scdn.co/160" and spotify.picture([]) is None
    assert spotify._artist({"id": "a", "images": images})["picture"] == "https://i.scdn.co/320"


def test_an_answer_cut_off_or_no_json_is_asked_again(client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spotify.time, "sleep", lambda s: None)
    bodies = [b"<html>busy</html>", b'{"id": "m', b'{"id": "me"}']
    monkeypatch.setattr(spotify.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(bodies.pop(0)))
    assert client.get("/me") == {"id": "me"}
    monkeypatch.setattr(spotify.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(b"<html>busy</html>"))
    with pytest.raises(spotify.SpotifyError, match="not reachable"):
        client.get("/me")
