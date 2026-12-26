"""Recorder apps (library/recording, web/recorders): device connection (PKCE), sessions, leases, answers,
uploads into the song handed out, export."""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import availability
from echolot.library import audio, filing, recording, review, spotify_links, upload
from echolot.settings import auth, sources
from echolot.web import create_app, stats

APP = "Mitschnitt 0.4.0"


def connect(client: TestClient, app: FastAPI, name: str = "DESKTOP-DAVID") -> str:
    """Approve in the browser, then trade the code with the PKCE verifier (once) for the token."""
    verifier = secrets.token_urlsafe(40)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    ask = {"name": name, "app": APP, "challenge": challenge, "state": "st1", "redirect": "mitschnitt://connected"}
    page = client.get("/recorders/connect", params=ask)
    assert page.status_code == 200 and "asks to be connected" in page.text and name in page.text
    done = client.post("/recorders/connect", data=ask | {"decision": "connect"})
    assert "mitschnitt://connected?code=" in done.text and "state=st1" in done.text
    code = re.search(r'id="recorder-code" type="text" value="([^"]+)"', done.text).group(1)
    device = TestClient(app)  # (no login: the device has its token only)
    assert device.post("/api/recorder/connect", json={"code": code, "verifier": "wrong" * 10}).status_code == 400
    r = device.post("/api/recorder/connect", json={"code": code, "verifier": verifier, "app": APP})
    assert r.status_code == 200, r.text
    assert device.post("/api/recorder/connect", json={"code": code, "verifier": verifier}).status_code == 400  # once
    return r.json()["token"]


def as_device(app: FastAPI, token: str) -> TestClient:
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def poll(device: TestClient, state: str = "idle") -> dict:
    r = device.post("/api/recorder/poll?wait=0", json={"state": state, "spotify": "idle", "app": APP})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


def test_connecting_and_each_device_its_users_alone(app: FastAPI, login: Callable[..., TestClient]) -> None:
    owner = login(app)
    token = connect(owner, app)
    me = as_device(app, token).get("/api/recorder/me").json()
    assert me["user"] == "owner" and me["recorder"]["name"] == "DESKTOP-DAVID" and me["session"] is None
    assert TestClient(app).get("/api/recorder/me").status_code == 401  # no token
    assert as_device(app, "echolot_rec_nope").get("/api/recorder/me").status_code == 401
    page = owner.get("/account/recorders").text
    assert "DESKTOP-DAVID" in page and "mitschnitt://connect?url=" in page
    bad = {"name": "x", "challenge": "c" * 43, "redirect": "https://evil.example/"}
    assert owner.get("/recorders/connect", params=bad).status_code == 400  # only Mitschnitt's own link

    timon = login(app, "timon", admin=False)
    assert timon.get("/recorders/connect", params=bad | {"redirect": "mitschnitt://connected"}).status_code == 403
    con = db.connect(app.state.settings.db_path)
    tid = con.execute("SELECT id FROM users WHERE name = 'timon'").fetchone()[0]
    auth.set_rights(con, tid, False, {"upload"})
    con.close()
    timon_token = connect(timon, app, "TIMONS-PC")
    assert "DESKTOP-DAVID" not in timon.get("/account/recorders").text  # (not even an admin sees another's devices)
    assert "TIMONS-PC" not in owner.get("/account/recorders").text
    con = db.connect(app.state.settings.db_path)
    owners = con.execute("SELECT id FROM recorders WHERE name = 'DESKTOP-DAVID'").fetchone()[0]
    con.close()
    r = timon.post("/recordings", data={"recorder": owners, "below": "lossless"}, follow_redirects=False)
    assert "No+such+device" in r.headers["location"]  # timon can't record on the owner's device
    assert (
        timon.post(f"/recorders/{owners}/disconnect", follow_redirects=False)
        .headers["location"]
        .endswith("/account?error=No+such+device.#recorders")
    )
    assert as_device(app, timon_token).delete("/api/recorder/me").status_code == 204  # disconnect itself
    assert as_device(app, timon_token).get("/api/recorder/me").status_code == 401


def test_an_admin_records_a_list_only_someone_else_follows(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the everyone view an admin can record a list they do not follow, and its recordings are filed (not
    turned away as songs of none of their lists)."""
    rec = upload.File(1, "rec.flac", Path("/x/rec.flac"), 200, 900, "lossless")
    monkeypatch.setattr(upload, "add", lambda *a, **k: rec)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    monkeypatch.setattr(upload, "compare", lambda paths, f, song: upload.Copy(True, "genuine lossless"))
    filed = [("Artist B – Second Song: replaced the copy: Artist B/Artist B - Second Song.flac", "spotify:s2")]
    monkeypatch.setattr(upload, "import_files", lambda *a, **k: filed)
    owner = login(app)
    device = as_device(app, connect(owner, app))
    con = db.connect(app.state.settings.db_path)
    with con:  # the owner no longer follows Liked Songs (nor Playlist A, with its first song)
        con.execute("DELETE FROM sources WHERE key IN ('spotify:likes:1', 'spotify:playlist:AAA111')")
    con.close()
    params = {"list": "spotify:likes:1"}
    assert owner.get("/recordings/new", params=params).status_code == 404  # their own view: not theirs
    assert owner.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
    assert owner.get("/lists/spotify:likes:1").status_code == 200
    dialog = owner.get("/recordings/new", params=params).text
    assert "DESKTOP-DAVID" in dialog and "2 songs" in dialog
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless", **params}, follow_redirects=False)
    assert r.headers["location"] == "/lists/spotify:likes:1"  # started: back without a message
    item = poll(device)["item"]
    r = device.post(f"/api/recorder/items/{item['id']}/file", files={"file": ("rec.flac", b"fLaC", "audio/flac")})
    assert r.json()["result"] == "filed", r.text


def test_in_the_everyone_view_an_admin_records_everyones_lists(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Record all lists follows the view: an admin's Everyone view records the songs of lists only others follow
    too (and files them), Mine only their own. A user who is no admin gets their own lists, whatever they send."""
    rec = upload.File(1, "rec.flac", Path("/x/rec.flac"), 240, 900, "lossless")
    monkeypatch.setattr(upload, "add", lambda *a, **k: rec)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    monkeypatch.setattr(upload, "import_files", lambda *a, **k: [("UNKZWN – Poker Face: filed", "spotify:t1")])
    owner, timon = login(app), login(app, "timon", admin=False)
    device = as_device(app, connect(owner, app))
    key, url = "spotify:playlist:TTT333", "https://open.spotify.com/playlist/TTT333"
    con = db.connect(app.state.settings.db_path)
    tid = auth.get_user(con, "timon").id
    auth.set_rights(con, tid, False, {"upload"})
    with con:  # a list only timon follows, with a song none of the owner's lists has
        listed = "INSERT INTO lists (key, service, title, url, position) VALUES (?, 'spotify', 'Erika', ?, 9)"
        con.execute(listed, (key, url))
        song = "INSERT INTO songs (key, service, artist, title, length) VALUES ('spotify:t1', 'spotify', ?, ?, 240)"
        con.execute(song, ("UNKZWN", "Poker Face"))
        con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, 0, 'spotify:t1')", (key,))
        follows = "INSERT INTO sources (user_id, key, service, url, position, added) VALUES (?, ?, 'spotify', ?, 0, '')"
        con.execute(follows, (tid, key, url))
    con.close()
    mine = owner.get("/recordings/new").text
    assert "Record all your playlists" in mine and 'name="lists"' not in mine
    assert owner.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
    dialog = owner.get("/recordings/new").text
    assert "Record everyone&#39;s playlists" in dialog and 'name="lists" value="everyone"' in dialog
    assert "lists=everyone&amp;below=lossless" in dialog  # (as a file too)
    assert "Record everyone&#39;s playlists" in owner.get("/quality").text  # the Add music menu's
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "lists": "everyone"})
    con = db.connect(app.state.settings.db_path)
    session = con.execute("SELECT id, title, everyone FROM recordings").fetchone()
    assert tuple(session)[1:] == ("Everyone's playlists · All but FLAC", 1)
    keys = [r[0] for r in con.execute("SELECT song_key FROM recording_items ORDER BY position")]
    assert keys == ["spotify:t1", "spotify:s1", "spotify:s2"]  # the worst first: missing, lossy, fake FLAC
    with con:  # the device asks for timon's song: it is in the session's choice still
        con.execute("DELETE FROM recording_items WHERE song_key != 'spotify:t1'")
    item = recording.hand_out(con, 1)
    con.close()
    r = device.post(f"/api/recorder/items/{item['id']}/file", files={"file": ("rec.flac", b"fLaC", "audio/flac")})
    assert (item["key"], r.json()["result"]) == ("spotify:t1", "filed")
    export = {"below": "lossless", "lists": "everyone"}
    assert "spotify:t1" in [t["key"] for t in owner.get("/api/recorder/export", params=export).json()["tracks"]]
    data = timon.get("/api/recorder/export", params=export).json()
    assert data["title"] == "All your playlists · All but FLAC" and [t["key"] for t in data["tracks"]] == ["spotify:t1"]


def test_a_session_song_by_song(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """Songs go out one at a time to an idle device, as the release that plays. lossy_only skips for 30 days,
    took_over pauses, two stalls fail the song."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    con = db.connect(app.state.settings.db_path)
    with con:  # s1 plays here as another release
        con.execute("INSERT INTO availability VALUES ('spotify:s1', 'replaced', '', 'x', 'spotify:s1b', NULL, NULL)")
    tracks = recording.candidates(con, 1)
    assert [t.key for t in tracks] == ["spotify:s1", "spotify:s2"]  # not s3 (greyed out), s1 once (two lists)
    have = {t.key: t.have for t in tracks}
    con.close()
    dialog = owner.get("/recordings/new", params={"list": "spotify:likes:1"}).text
    assert "All but FLAC" in dialog and "DESKTOP-DAVID" in dialog and "2 songs" in dialog
    rid = 1
    data = {"recorder": rid, "below": "lossless", "list": "spotify:likes:1"}
    r = owner.post("/recordings", data=data, follow_redirects=False)
    assert r.headers["location"] == "/lists/spotify:likes:1"

    assert poll(device, "busy")["item"] is None  # the user plays Spotify: nothing for it
    first = poll(device)
    item = first["item"]
    assert item["key"] == "spotify:s1" and item["uri"] == "spotify:track:s1b" and item["have"] == have["spotify:s1"]
    assert item["duration_ms"] == 200000 and first["session"]["total"] == 2 and first["session"]["recording"]
    assert poll(device)["item"]["key"] == "spotify:s2"
    r = device.post(f"/api/recorder/items/{item['id']}/result", json={"result": "lossy_only"})
    assert r.json()["session"]["lossy_only"] == 1
    assert device.post(f"/api/recorder/items/{item['id']}/result", json={"result": "failed"}).status_code == 409

    con = db.connect(app.state.settings.db_path)
    s2 = con.execute("SELECT id FROM recording_items WHERE song_key = 'spotify:s2'").fetchone()[0]
    con.close()
    r = device.post(f"/api/recorder/items/{s2}/result", json={"result": "took_over"})
    assert r.json()["session"]["state"] == "paused" and r.json()["session"]["reason"] == "took_over"
    assert poll(device)["item"] is None
    panel = owner.get("/recordings/panel", params={"list": "spotify:likes:1"}).text
    assert "You took over Spotify on DESKTOP-DAVID" in panel and "Resume" in panel
    assert device.post("/api/recorder/session", json={"action": "resume"}).json()["session"]["state"] == "running"
    for _ in range(2):  # stalled twice: failed
        assert poll(device)["item"]["key"] == "spotify:s2"
        device.post(f"/api/recorder/items/{s2}/result", json={"result": "stalled"})
    done = device.get("/api/recorder/me").json()
    assert done["session"] is None  # (ended)
    panel = owner.get("/recordings/panel", params={"list": "spotify:likes:1"}).text
    assert "Done" in panel and "only lossy on Spotify" in panel and "could not be recorded" in panel
    con = db.connect(app.state.settings.db_path)
    assert [t.key for t in recording.candidates(con, 1)] == ["spotify:s2"]  # s1: not again for 30 days
    con.close()
    owner.post("/recordings/1/dismiss")
    assert 'id="recording" hidden' in owner.get("/recordings/panel", params={"list": "spotify:likes:1"}).text


def test_found_meanwhile_and_leases(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A song the library got meanwhile is skipped as found; an answer after the lease ran out still counts
    while the song is not handed out again."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    con = db.connect(app.state.settings.db_path)
    s1 = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
    with con:
        con.execute("UPDATE files SET quality = 'lossless' WHERE path = ?", (s1,))
    con.close()
    item = poll(device)["item"]
    assert item["key"] == "spotify:s2"
    con = db.connect(app.state.settings.db_path)
    with con:  # the lease ran out
        con.execute("UPDATE recording_items SET lease_until = 1 WHERE id = ?", (item["id"],))
    con.close()
    assert poll(device, "busy")["session"]["found"] == 1
    late = device.post(f"/api/recorder/items/{item['id']}/result", json={"result": "wrong_song"})
    assert late.status_code == 200 and late.json()["session"]["wrong_song"] == 1  # late, but not handed out again
    assert late.json()["session"]["state"] == "done"


def test_the_upload_into_the_song(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upload passes the upload checks and is filed into the song handed out (source mitschnitt), once;
    a different recording is rejected with its scores and blocked."""
    seen: list[tuple] = []

    def add(paths, batch, name, fileobj, keep_hires=False):
        return upload.File(1, name, Path("/x/rec.flac"), 200, 900, "lossless")

    monkeypatch.setattr(upload, "add", add)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    monkeypatch.setattr(upload, "compare", lambda paths, f, song: upload.Copy(True, "genuine lossless"))

    def import_files(con, paths, vault, batch, chosen, remove=frozenset(), source="manual", data=None, review=None):
        seen.append((dict(chosen), source))
        return [("Artist B – Second Song: replaced the copy: Artist B/Artist B - Second Song.flac", "spotify:s2")]

    monkeypatch.setattr(upload, "import_files", import_files)
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    files = {"file": ("rec.flac", b"fLaC", "audio/flac")}
    r = device.post(f"/api/recorder/items/{item['id']}/file", files=files, data={"note": "faded in 10 ms"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"] == "filed" and "faded in 10 ms" in body["detail"]
    assert seen == [({1: item["key"]}, "mitschnitt")]  # History shows it as recorded by Mitschnitt
    assert device.post(f"/api/recorder/items/{item['id']}/file", files=files).json()["result"] == "filed"
    assert len(seen) == 1
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(6, 0.4, 0.1))  # another recording
    nxt = poll(device)["item"]
    r = device.post(f"/api/recorder/items/{nxt['id']}/file", files=files)
    assert r.json()["result"] == "rejected" and "Sounds different" in r.json()["detail"]
    assert "(fingerprint 0.40, waveform 0.10)" in r.json()["detail"]
    con = db.connect(app.state.settings.db_path)
    assert item["key"] not in recording.blocks(con)  # filed genuine lossless: no mark
    best = recording.blocks(con)[nxt["key"]]  # Spotify's is another recording: not offered again
    assert best["reason"] == "other" and "fingerprint 0.40" in best["detail"]
    assert nxt["key"] not in [t.key for t in recording.candidates(con, 1)]
    session = con.execute("SELECT recording_id FROM recording_items WHERE id = ?", (nxt["id"],)).fetchone()[0]
    assert recording.summary(con, session)["other"] == 1  # skipped for good, not failed
    con.close()


def test_a_relinked_song_by_the_names_it_plays_as(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relinked song goes out under the names it plays as (the player shows those), also when it may be
    another recording and there is no copy to check against (its audio tells, or you in Review); an unknown
    relink under the list's names. Against the copy, another recording is rejected and blocked, another master
    is filed."""
    con = db.connect(app.state.settings.db_path)
    plays = {"key": "spotify:s1b", "artist": "evaness", "artists": ["evaness"], "title": "Heineken", "album": "H"}
    plays |= {"length": 201, "isrc": "QZTAS2444552"}
    with con:
        con.execute(
            "INSERT INTO availability VALUES ('spotify:s1', 'replaced', '', 'x', 'spotify:s1b', NULL, ?)",
            (json.dumps(plays),),
        )

    def handed() -> tuple:
        t = next(t for t in recording.candidates(con, 1) if t.key == "spotify:s1")
        return t.uri, t.artist, t.artists, t.title, t.album, t.length, t.isrc

    assert handed() == ("spotify:track:s1b", "evaness", ["evaness"], "Heineken", "H", 201, "QZTAS2444552")
    copy = con.execute("SELECT file FROM songs WHERE key = 'spotify:s1'").fetchone()[0]
    with con:  # no copy to check against
        con.execute("UPDATE songs SET file = NULL WHERE key = 'spotify:s1'")
    assert handed()[1:4] == ("evaness", ["evaness"], "Heineken")
    with con:  # same ISRC
        con.execute("UPDATE songs SET isrc = 'QZTAS2444552' WHERE key = 'spotify:s1'")
    assert handed()[3] == "Heineken"
    with con:  # relinked again, not known yet
        con.execute("UPDATE availability SET detail = 'spotify:s1c'")
    assert handed()[:4] == ("spotify:track:s1c", "Artist A", ["Artist A"], "First Song")
    with con:
        con.execute("UPDATE availability SET detail = 'spotify:s1b'")
        con.execute("UPDATE songs SET file = ?, isrc = NULL WHERE key = 'spotify:s1'", (copy,))
    con.close()

    scores = {"preview": (None, None), "copy": (0.58, 0.04)}  # fingerprint, waveform (the song has no ISRC)

    def add(paths, batch, name, fileobj, keep_hires=False):
        return upload.File(1, name, Path("/x/rec.flac"), 201, 900, "lossless")

    def import_files(con, paths, vault, batch, chosen, remove=frozenset(), source="manual", data=None, review=None):
        return [("Artist A – First Song: replaced the copy", "spotify:s1")]

    monkeypatch.setattr(upload, "add", add)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, *scores["preview"], *scores["copy"]))
    monkeypatch.setattr(upload, "compare", lambda paths, f, song: upload.Copy(True, "genuine lossless"))
    monkeypatch.setattr(upload, "import_files", import_files)
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    files = {"file": ("rec.flac", b"fLaC", "audio/flac")}
    item = poll(device)["item"]
    assert item["key"] == "spotify:s1" and item["title"] == "Heineken"
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=files).json()
    assert body["result"] == "rejected"
    assert body["detail"] == (
        "Sounds different: another recording than your copy (fingerprint 0.58, waveform 0.04) "
        "(Spotify plays it as evaness – Heineken)"
    )
    con = db.connect(app.state.settings.db_path)
    assert recording.blocks(con)["spotify:s1"]["reason"] == "other"  # not offered again
    recording.unblock(con, "spotify:s1")
    con.close()
    scores["preview"] = (0.97, 0.95)  # it is the release's recording: your copy is the odd one (DEVO - Whip It)
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=files).json()
    assert item["key"] == "spotify:s1" and body["result"] == "filed"
    scores["preview"] = (None, None)
    scores["copy"] = (0.95, 0.75)  # another master of the same recording
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=files).json()
    assert item["key"] == "spotify:s1" and body["result"] == "filed"


def test_a_relink_nothing_tells_waits_in_review(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing song Spotify plays as another release that may be another recording goes out under that
    release's names. With no preview to tell, its recording is filed on a probable match that waits in Review,
    named as Spotify played it. No match there takes the file out, and the release is not recorded again."""
    settings = app.state.settings
    paths = filing.Paths(settings.library_dir.parent)
    plays = {"key": "spotify:s3b", "artist": "Nostalgiacore", "artists": ["Nostalgiacore"], "album": "Lofi"}
    plays |= {"title": "Gone Song - Bitcrushed Lofi Mix", "length": 180, "isrc": "GBLPF2530870"}
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET unavailable = NULL, isrc = 'QZTB42425714' WHERE key = 'spotify:s3'")
        replaced = "INSERT INTO availability VALUES ('spotify:s3', 'replaced', '', 'x', 'spotify:s3b', NULL, ?)"
        con.execute(replaced, (json.dumps(plays),))

    def prepare(path: Path, keep_hires: bool = False) -> audio.Prepared:  # (no ffmpeg)
        return audio.Prepared(path, False, {"verdict": "ok"})

    monkeypatch.setattr(audio, "prepare", prepare)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0))  # Deezer has no preview
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "missing", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    handed = (item["key"], item["uri"], item["artist"], item["title"])
    assert handed == ("spotify:s3", "spotify:track:s3b", "Nostalgiacore", "Gone Song - Bitcrushed Lofi Mix")
    flac = {"file": ("rec.flac", (Path(__file__).parent / "fixtures/audio/silence.flac").read_bytes(), "audio/flac")}
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=flac).json()
    played = "Nostalgiacore – Gone Song - Bitcrushed Lofi Mix"
    assert body["result"] == "filed" and body["detail"].endswith(f", waits in Review (Spotify plays it as {played})")
    [waiting] = review.items(con, paths.music, 1)["filed"]
    e, name = waiting.event, "Nostalgiacore - Gone Song - Bitcrushed Lofi Mix"
    filed = (e["song"], e["source"], e["matched"], e["found"], e["audio"])
    assert filed == ("spotify:s3", "mitschnitt", "probable", name, recording.DOUBT)
    assert waiting.close_name == name  # what Close match files it as
    page = owner.get("/review").text
    assert name in page and page.count("Echolot has nothing to compare it with, so only you can tell.") == 1
    review.decide(con, paths.music, e["id"], "wrong")
    with con:
        con.execute("UPDATE review_decisions SET decided = '2000-01-01T00:00:00'")
    assert review.apply_due(SimpleNamespace(paths=paths), con)[-1].endswith(": retired")
    assert not (paths.tracks / e["path"]).exists()
    held = recording.blocks(con)["spotify:s3"]  # what Spotify plays is another recording
    assert (held["uri"], held["reason"]) == ("spotify:track:s3b", "other")
    assert held["detail"] == f"No match in Review: {name}"
    assert "spotify:s3" not in [t.key for t in recording.candidates(con, 1)]
    con.close()


def test_a_song_skipped_on_the_device(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """A song skipped on the device counts as skipped, is not handed out again in that session, and is
    offered by the next one (no block)."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    r = device.post(
        f"/api/recorder/items/{item['id']}/result", json={"result": "skipped", "detail": "skipped by the user"}
    )
    assert r.status_code == 200, r.text
    session = r.json()["session"]
    assert session["state"] == "running" and session["skipped"] == 1 and session["by_user"] == 1
    rest = poll(device)["item"]
    assert rest["key"] != item["key"]
    device.post(f"/api/recorder/items/{rest['id']}/result", json={"result": "lossy_only"})
    assert poll(device)["item"] is None
    con = db.connect(app.state.settings.db_path)
    assert item["key"] in [t.key for t in recording.candidates(con, 1)]
    assert item["key"] not in recording.blocks(con)
    con.close()
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"})
    assert poll(device)["item"]["key"] == item["key"]


def test_the_export(app: FastAPI, login: Callable[..., TestClient]) -> None:
    owner = login(app)
    r = owner.get("/api/recorder/export", params={"list": "spotify:likes:1", "below": "lossless"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert data["title"] == "Liked Songs · All but FLAC" and [t["key"] for t in data["tracks"]] == [
        "spotify:s1",
        "spotify:s2",
    ]
    assert {"uri", "duration_ms", "isrc", "have", "artists"} <= set(data["tracks"][0])
    con = db.connect(app.state.settings.db_path)
    with con:
        con.execute("UPDATE lists SET title = 'ソング Ü' WHERE key = 'spotify:likes:1'")
    con.close()
    r = owner.get("/api/recorder/export", params={"list": "spotify:likes:1", "below": "lossless"})
    assert r.headers["content-disposition"] == 'attachment; filename="echolot-all-but-flac.json"'
    assert owner.get("/api/recorder/export", params={"below": "nope"}).status_code == 400
    other = login(app, "timon", admin=False)
    con = db.connect(app.state.settings.db_path)
    with con:
        auth.set_rights(con, auth.get_user(con, "timon").id, False, {"upload"})
    con.close()
    assert other.get("/api/recorder/export", params={"list": "spotify:likes:1"}).status_code == 404  # not theirs


def test_the_devices_own_stop_keeps_its_reason(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """The device's Stop (pause, then took_over) keeps the pause reason by_user and costs the song no try."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    item = poll(device)["item"]
    panel = owner.get("/recordings/panel").text
    assert "Pause after this song" in panel and "Stop after this song" in panel
    assert device.post("/api/recorder/session", json={"action": "pause"}).json()["session"]["reason"] == "by_user"
    assert "Pausing after this song" in owner.get("/recordings/panel").text
    r = device.post(
        f"/api/recorder/items/{item['id']}/result", json={"result": "took_over", "detail": "listening was stopped"}
    )
    assert (r.json()["session"]["state"], r.json()["session"]["reason"]) == ("paused", "by_user")
    device.post("/api/recorder/session", json={"action": "resume"})
    again = poll(device)["item"]
    assert again["key"] == item["key"]
    con = db.connect(app.state.settings.db_path)
    assert con.execute("SELECT tries FROM recording_items WHERE id = ?", (item["id"],)).fetchone()[0] == 1
    con.close()


def test_the_panels_clock_runs_on(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """The panel's clock adds the time since the device's last report, capped at the song's end; its bar
    totals the session's songs."""
    import datetime

    then = (datetime.datetime.now() - datetime.timedelta(seconds=10)).isoformat(timespec="seconds")
    device = {"state": "recording", "detail": "1:12 / 3:45", "last_seen": then}
    now = recording.clock(device)
    assert now["total"] == 225 and 82 <= now["at"] <= 83  # last_seen is in whole seconds
    assert recording.clock(device | {"detail": "3:40 / 3:45"})["at"] == 225
    assert recording.clock(device | {"state": "idle"}) is None
    owner = login(app)
    dev = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    poll(dev)
    dev.post("/api/recorder/poll?wait=0", json={"state": "recording", "detail": "0:30 / 3:20"})
    panel = owner.get("/recordings/panel").text
    assert re.search(r'data-clock data-at="3[01]"', panel) and 'data-all="500"' in panel  # s1 200 s + s2 300 s


def test_spotify_has_nothing_better(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recording no better than the library's copy (also genuine lossless but quieter) blocks the song for
    everyone while Spotify plays that track; lists mark it, the dialog counts it out; a relink or Try again
    lifts it."""
    tiers = {"spotify:s1": "lossless", "spotify:s2": "fake"}

    def add(paths, batch, name, fileobj, keep_hires=False):
        return upload.File(1, name, Path("/x/rec.flac"), 200, 900, tiers[name])

    monkeypatch.setattr(upload, "add", add)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    why = {"lossless": "6.7 dB quieter than your 127 kbps", "fake": "~128 kbps source, your copy fake FLAC"}
    monkeypatch.setattr(upload, "compare", lambda paths, f, song: upload.Copy(False, why[f.tier]))
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    for _ in range(2):
        item = poll(device)["item"]
        device.post(f"/api/recorder/items/{item['id']}/file", files={"file": (item["key"], b"fLaC", "audio/flac")})
    con = db.connect(app.state.settings.db_path)
    best = recording.blocks(con)
    assert {k: r["reason"] for k, r in best.items()} == {"spotify:s1": "same", "spotify:s2": "same"}
    assert best["spotify:s2"]["uri"] == "spotify:track:s2" and "quieter" in best["spotify:s1"]["detail"]
    assert recording.unblock(con, "spotify:s1")  # the rest is about s2
    assert "spotify:s2" not in [t.key for t in recording.candidates(con, 1)]
    assert "1 Spotify has nothing better of" in recording.survey(con, 1)[1]
    timon = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, timon, "https://open.spotify.com/playlist/AAA111")
    con.close()
    page = owner.get("/lists/spotify:likes:1").text
    assert (
        '<button type="button" class="spotify-best"' in page
        and "Spotify has nothing better: Spotify&#39;s stream is no better" in page
    )
    assert "1 Spotify has nothing better of" in owner.get("/recordings/new").text
    con = db.connect(app.state.settings.db_path)
    with con:  # s2 now plays as another release
        con.execute("INSERT INTO availability VALUES ('spotify:s2', 'replaced', '', 'x', 'spotify:s2new', NULL, NULL)")
    assert recording.blocks(con) == {}
    with con:
        con.execute("DELETE FROM availability WHERE song_key = 'spotify:s2'")
    assert list(recording.blocks(con)) == ["spotify:s2"]
    con.close()
    assert owner.post("/songs/spotify:s2/spotify-again").status_code == 200
    con = db.connect(app.state.settings.db_path)
    assert recording.blocks(con) == {} and not any("better" in w for w in recording.survey(con, 1)[1])
    con.close()


def test_best_marks_and_the_record_dialog_agree(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """List marks (recording.marks) and the Record dialog's count-outs agree: nothing better and no longer
    played both count as Best; played as another song lately is left out for SKIP_DAYS."""
    owner = login(app)
    connect(owner, app)
    con = db.connect(app.state.settings.db_path)
    recording.block(con, "spotify:s2", "spotify:track:s2", "same")  # s2: the fake FLAC; s3: greyed out
    with con:  # s3 searched everywhere in vain: it seems wiped off the internet, left out of the share
        con.execute(
            "INSERT OR REPLACE INTO attempts (song_key, tries, last_try, last_fallback) VALUES ('spotify:s3', 12, 1, 1)"
        )

    def state() -> tuple:
        liked = next(r for r in stats.lists(con, 1) if r["key"] == "spotify:likes:1")
        marks = recording.marks(con, 1, stats.list_songs(con, "spotify:likes:1"))
        tracks, left = recording.survey(con, 1, "spotify:likes:1")
        return (
            (liked["best"], liked["songs"] - liked["unobtainable"]),
            {k: m.kind for k, m in marks.items()},
            [t.key for t in tracks],
            left,
        )

    assert state() == (
        (1, 2),
        {"spotify:s2": "best", "spotify:s3": "gone"},
        ["spotify:s1"],
        ["1 Spotify has nothing better of", "1 Spotify no longer plays"],
    )
    with con:  # s1 played as another song
        con.execute(
            "INSERT INTO recordings (id, user_id, recorder_id, title, below, state, created) "
            "VALUES (1, 1, 1, 'Liked Songs', 'lossless', 'done', ?)",
            (db.now(),),
        )
        con.execute(
            "INSERT INTO recording_items (recording_id, position, song_key, state, result, finished) "
            "VALUES (1, 0, 'spotify:s1', 'done', 'wrong_song', ?)",
            (db.now(),),
        )
    best, marks, tracks, left = state()
    assert best == (1, 2) and marks["spotify:s1"] == "lately" and tracks == []
    assert left[-1] == "1 played as another song lately"
    page = owner.get("/recordings/new?list=spotify:likes:1").text
    assert "Nothing to record: 1 Spotify has nothing better of, 1 Spotify no longer plays, 1 played as another" in page
    with con:
        con.execute(
            "INSERT INTO availability (song_key, state, since, checked) VALUES ('spotify:s1', 'taken_down', '', '')"
        )
    assert state()[:2] == ((2, 2), {"spotify:s1": "gone", "spotify:s2": "best", "spotify:s3": "gone"})
    with con:  # another release of s1, same file
        con.execute(
            "INSERT INTO songs (key, service, artist, title, length, file) SELECT 'spotify:s1b', service, artist, "
            "title, length, file FROM songs WHERE key = 'spotify:s1'"
        )
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('spotify:likes:1', 3, 'spotify:s1b')"
        )
    con.close()
    rows = owner.get("/lists/spotify:likes:1").text.split('<tbody id="list-rows">', 1)[1].split("</tr>")[:4]
    assert all('<span class="nowrap"><span class="chip' in r and "spotify-best" in r for r in rows)
    assert "The same song as #1, another release at its source: one file, recorded once" in rows[3]
    assert "Spotify no longer plays it (taken down): it cannot be recorded, this copy stays" in rows[0]
    assert set(recording.GONE) == set(availability.UNPLAYABLE)


def test_spotify_lossy_only_is_for_good_and_migrated(settings: Settings) -> None:
    """lossy_only blocks for good; the schema 31 migration turns old lossy_only answers into blocks."""
    con = db.connect(settings.db_path)
    with con:
        con.execute("INSERT INTO recorders (user_id, name, token, created) VALUES (1, 'PC', 't', 'x')")
        con.execute(
            "INSERT INTO recordings (user_id, recorder_id, title, below, state, created) VALUES (1, 1, 'S', 'lossless', 'done', 'x')"
        )
        item = "INSERT INTO recording_items (recording_id, position, song_key, state, result, detail, finished) "
        con.execute(
            item + "VALUES (1, 0, 'spotify:s1', 'done', 'lossy_only', 'grid check failed', '2020-01-01T00:00:00')"
        )
        con.execute("CREATE INDEX snapshots_metric ON snapshots(metric, ts)")  # (until schema 78)
        con.execute("ALTER TABLE jobs DROP COLUMN fails")  # (schema 77's)
        con.execute("ALTER TABLE discover_likes DROP COLUMN hearted")  # (schema 75's)
        con.execute("DROP TABLE existing")  # (schema 76's columns)
        con.execute("CREATE TABLE existing (path TEXT PRIMARY KEY, artists TEXT, title TEXT, isrc TEXT)")
        con.execute("DROP TABLE spotify_best")
        con.execute("ALTER TABLE recording_items DROP COLUMN uri")
        for column in ("peer", "peer_path", "arrived"):  # (schema 32's)
            con.execute(f"ALTER TABLE events DROP COLUMN {column}")
        con.execute("DROP TABLE lossy_checks")
        con.execute("ALTER TABLE availability DROP COLUMN plays")  # (schema 35's)
        con.execute("ALTER TABLE list_songs DROP COLUMN added")  # (schema 38's)
        con.execute("ALTER TABLE files DROP COLUMN pages")  # (schema 41's)
        con.execute("ALTER TABLE files DROP COLUMN tier")  # (schema 43's)
        con.execute("DROP TABLE free_links")  # (schema 42's)
        con.execute("DROP TABLE origins")  # (schema 44's)
        con.execute("DROP INDEX events_path")  # (schema 45's)
        con.execute("DROP INDEX events_song")
        con.execute("ALTER TABLE recording_items DROP COLUMN offered_again")  # (schema 46's)
        con.execute("DROP TABLE song_releases")  # (schema 47's)
        con.execute("ALTER TABLE recordings DROP COLUMN everyone")  # (schema 56's)
        con.execute("ALTER TABLE artist_releases DROP COLUMN upc")  # (schema 62's)
        for column in ("sp_id", "sp_name", "sp_how", "sp_releases", "sp_count", "sp_read"):
            con.execute(f"ALTER TABLE artist_settings DROP COLUMN {column}")
        con.execute("DROP TABLE artist_isrcs")
        con.execute("ALTER TABLE artist_settings DROP COLUMN sp_picture")  # (schema 63's)
        for column in ("mb_id", "mb_how", "mb_spotify", "mb_read"):  # (schema 64's)
            con.execute(f"ALTER TABLE artist_settings DROP COLUMN {column}")
        con.execute("ALTER TABLE stars DROP COLUMN taken_back")  # (schema 71's)
        for column in ("scheme", "accent"):  # (schema 79's)
            con.execute(f"ALTER TABLE users DROP COLUMN {column}")
        con.execute("PRAGMA user_version = 30")
    con.close()
    db.init(settings.db_path)
    con = db.connect(settings.db_path)
    row = recording.blocks(con)["spotify:s1"]
    assert (row["reason"], row["uri"], row["since"]) == ("lossy", "spotify:track:s1", "2020-01-01T00:00:00")
    assert "spotify:s1" not in [t.key for t in recording.candidates(con, 1)]  # years later
    con.close()


def test_closing_a_sessions_summary_closes_it(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """An ended session's panel has no hx-get (a click inside would reload it) and closing it shows no older one."""
    owner = login(app)
    connect(owner, app)
    for _ in range(2):
        owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
        con = db.connect(app.state.settings.db_path)
        sid = con.execute("SELECT max(id) FROM recordings").fetchone()[0]
        recording.control(con, sid, "stop")
        con.close()
    panel = owner.get("/recordings/panel").text
    assert "Close" in panel and "hx-get=" not in panel.split("<section", 1)[1].split(">", 1)[0]
    after = owner.post(f"/recordings/{sid}/dismiss").text
    assert 'id="recording" hidden' in after


@pytest.mark.parametrize(
    ("stream", "tier", "reason"),
    [("lossless", "fake", "recorded"), ("lossy", "fake", "lossy"), ("", "lossy-high", "lossy")],
)
def test_a_recording_made_from_lossy(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, stream: str, tier: str, reason: str
) -> None:
    """A recording judged made from lossy is filed with that tier whatever the stream, and blocks the song:
    "lossy" when the stream (device or file) was lossy, else "recorded"."""
    imported: list[tuple[str, str]] = []

    def add(paths, batch, name, fileobj, keep_hires=False):
        f = upload.File(1, name, Path("/x/rec.flac"), 200, 900 if tier == "fake" else 320, tier, source="AAC ~258 kbps")
        upload._save(upload.folder(paths, batch), f)
        return f

    def import_files(con, paths, vault, batch, chosen, remove=frozenset(), source="manual", data=None, review=None):
        f = upload.files(paths, batch)[0]
        imported.append((f.tier, f.source))
        return [("Artist B – Second Song: replaced the copy: Artist B/Artist B - Second Song.flac", "spotify:s2")]

    monkeypatch.setattr(upload, "add", add)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    monkeypatch.setattr(upload, "import_files", import_files)
    monkeypatch.setattr(audio, "spectrum", lambda path: {"verdict": "lossy", "cutoff_hz": 16000})  # the copy's
    owner = login(app)
    device = as_device(app, connect(owner, app))
    con = db.connect(app.state.settings.db_path)
    with con:  # put the fake FLAC behind s3, the list's only song
        con.execute("UPDATE songs SET unavailable = NULL WHERE key = 'spotify:s3'")
        con.execute("UPDATE songs SET file = 'Artist B/Artist B - Second Song.flac' WHERE key = 'spotify:s3'")
    con.close()
    owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:playlist:BBB222"})
    item = poll(device)["item"]
    files = {"file": ("rec.flac", b"fLaC", "audio/flac")}
    r = device.post(f"/api/recorder/items/{item['id']}/file", files=files, data={"stream": stream}).json()
    con = db.connect(app.state.settings.db_path)
    best = recording.blocks(con).get(item["key"])
    con.close()
    assert r["result"] == "filed" and imported == [(tier, "AAC ~258 kbps")]
    assert r["recording"] == {"tier": tier, "source": "AAC ~258 kbps"}
    assert best["reason"] == reason


@pytest.fixture
def files_in(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Uploads pass the checks and are filed; returns the keys filed."""
    filed: list[str] = []
    monkeypatch.setattr(
        upload,
        "add",
        lambda paths, batch, name, fileobj, keep_hires=False: upload.File(
            1, name, Path("/x/r.flac"), 200, 900, "lossless"
        ),
    )
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(0, 0.97, 0.95))
    monkeypatch.setattr(upload, "compare", lambda paths, f, song: None)

    def import_files(con, paths, vault, batch, chosen, remove=frozenset(), source="manual", data=None, review=None):
        filed.extend(chosen.values())
        return [(f"{k}: filed as x", k) for k in chosen.values()]

    monkeypatch.setattr(upload, "import_files", import_files)
    return filed


def item_row(app: FastAPI, item_id: int) -> tuple:
    con = db.connect(app.state.settings.db_path)
    row = con.execute(
        "SELECT state, tries, detail, lease_until FROM recording_items WHERE id = ?", (item_id,)
    ).fetchone()
    con.close()
    return tuple(row)


def test_a_restart_or_a_stop_releases_the_song(
    app: FastAPI, login: Callable[..., TestClient], files_in: list[str]
) -> None:
    """A fresh poll after a device restart, or a stopped session, requeues the song without a try; its upload
    is still accepted."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    item = poll(device)["item"]
    r = device.post("/api/recorder/poll?wait=0", json={"state": "busy", "fresh": True})
    assert r.json()["item"] is None and item_row(app, item["id"])[:3] == ("queued", 0, recording.RELEASED)
    up = device.post(f"/api/recorder/items/{item['id']}/file", files={"file": ("r.flac", b"fLaC", "audio/flac")})
    assert up.json()["result"] == "filed" and files_in == [item["key"]]  # saved before the restart
    again = poll(device)["item"]
    assert again["key"] != item["key"]
    owner.post(f"/recordings/{1}/stop")
    assert item_row(app, again["id"])[:3] == ("queued", 0, recording.STOPPED)
    late = device.post(f"/api/recorder/items/{again['id']}/file", files={"file": ("r.flac", b"fLaC", "audio/flac")})
    assert late.json()["result"] == "filed" and late.json()["session"]["state"] == "stopped"
    assert (
        device.post(f"/api/recorder/items/{again['id']}/file", files={"file": ("r.flac", b"x", "audio/flac")}).json()[
            "result"
        ]
        == "filed"
    )


def test_a_late_took_over_costs_no_second_try(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """A took_over after the device restarted (the song released, its try given back) gives no try back again:
    tries never goes below 0."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    item = poll(device)["item"]
    device.post("/api/recorder/poll?wait=0", json={"state": "busy", "fresh": True})
    device.post(f"/api/recorder/items/{item['id']}/result", json={"result": "took_over"})
    assert item_row(app, item["id"])[:2] == ("queued", 0)


def test_a_new_request_stops_the_old_session(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """One session per device: a new one stops the running one, releases its song and says so."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    assert "recording (stops that session)" not in owner.get("/recordings/new").text
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, follow_redirects=False)
    assert r.headers["location"] == "/quality"  # no message: nothing stopped
    item = poll(device)["item"]
    assert "recording (stops that session)" in owner.get("/recordings/new").text
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, follow_redirects=False)
    assert "previous+session" in r.headers["location"] and "stopped" in r.headers["location"]
    con = db.connect(app.state.settings.db_path)
    states = [tuple(x) for x in con.execute("SELECT id, state FROM recordings ORDER BY id")]
    con.close()
    assert states == [(1, "stopped"), (2, "running")] and item_row(app, item["id"])[:2] == ("queued", 0)
    assert poll(device)["session"]["id"] == 2


def test_a_session_started_from_the_dialog(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """From the dialog (htmx) a start loads no page: the panel takes the place of the page's, and the dialog
    closes with what was stopped. The Playlists page has no panel: it goes on to the Quality page. A failure
    is a toast, and the dialog stays."""
    owner = login(app)
    connect(owner, app)
    hx = {"HX-Request": "true", "HX-Current-URL": "https://testserver/quality"}
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, headers=hx)
    assert r.status_code == 200 and 'id="recording"' in r.text and "All your playlists" in r.text
    assert (r.headers["HX-Retarget"], r.headers["HX-Reswap"]) == ("#recording", "outerHTML")
    assert json.loads(r.headers["HX-Trigger"]) == {"recording-started": ""}
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, headers=hx)
    assert "stopped" in json.loads(r.headers["HX-Trigger"])["recording-started"]  # the one before
    on_list = hx | {"HX-Current-URL": "https://testserver/lists/spotify%3Alikes%3A1?tab=songs"}
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless", "list": "spotify:likes:1"}, headers=on_list)
    assert r.headers["HX-Retarget"] == "#recording" and "/recordings/panel?list=spotify%3Alikes%3A1" in r.text
    playlists = hx | {"HX-Current-URL": "https://testserver/playlists"}
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, headers=playlists)
    assert r.headers["HX-Redirect"].startswith("/quality?ok=") and "HX-Retarget" not in r.headers
    r = owner.post("/recordings", data={"recorder": 9, "below": "lossless"}, headers=hx)
    assert r.status_code == 409 and r.json()["detail"] == "No such device."
    dialog = owner.get("/recordings/new").text
    assert 'hx-post="/recordings"' in dialog and "Offer" not in dialog


def test_a_song_that_fails_to_start_goes_to_the_end(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """A song that fails to start goes to the end of its session, and of a new session within a day."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "lossless"})
    first = poll(device)["item"]
    device.post(
        f"/api/recorder/items/{first['id']}/result", json={"result": "stalled", "detail": "No silence before the track"}
    )
    second = poll(device)["item"]
    assert second["key"] != first["key"]
    device.post(f"/api/recorder/items/{second['id']}/result", json={"result": "took_over"})  # no try, keeps its place
    device.post("/api/recorder/session", json={"action": "resume"})
    assert poll(device)["item"]["key"] == second["key"]
    r = owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, follow_redirects=False)
    assert r.status_code == 303
    con = db.connect(app.state.settings.db_path)
    order = [x[0] for x in con.execute("SELECT song_key FROM recording_items WHERE recording_id = 2 ORDER BY position")]
    con.close()
    assert order == [second["key"], first["key"]]


def test_stop_start_stop_start(app: FastAPI, login: Callable[..., TestClient], files_in: list[str]) -> None:
    """Repeated stop/start (browser, device, device restart): at most one session runs, nothing stays leased,
    no try is lost or doubled, late uploads come in, every song stays offered."""
    owner = login(app)
    device = as_device(app, connect(owner, app))
    upload_ = {"file": ("r.flac", b"fLaC", "audio/flac")}

    def state() -> tuple[list, list]:
        con = db.connect(app.state.settings.db_path)
        active = [
            tuple(r) for r in con.execute("SELECT id, state FROM recordings WHERE state IN ('running', 'paused')")
        ]
        leased = [tuple(r) for r in con.execute("SELECT id, tries FROM recording_items WHERE state = 'recording'")]
        con.close()
        return active, leased

    def start() -> int:
        assert (
            owner.post("/recordings", data={"recorder": 1, "below": "lossless"}, follow_redirects=False).status_code
            == 303
        )
        con = db.connect(app.state.settings.db_path)
        sid = con.execute("SELECT max(id) FROM recordings").fetchone()[0]
        con.close()
        return sid

    s1 = start()
    a = poll(device)["item"]
    owner.post(f"/recordings/{s1}/stop")  # 1. stop in the browser while A records
    assert state() == ([], [])
    s2 = start()  # 2. start again: A is first again, its try not lost
    b = poll(device)["item"]
    assert b["key"] == a["key"] and item_row(app, b["id"])[1] == 1
    up = device.post(f"/api/recorder/items/{a['id']}/file", files=upload_)  # A of session 1, late
    assert up.json()["result"] == "filed" and files_in == [a["key"]]
    device.post("/api/recorder/session", json={"action": "pause"})  # 3. the device's own Stop: pause, then took_over
    device.post(
        f"/api/recorder/items/{b['id']}/result", json={"result": "took_over", "detail": "listening was stopped"}
    )
    assert state() == ([(s2, "paused")], []) and item_row(app, b["id"])[:2] == ("queued", 0)
    s3 = start()  # 4. start again while paused: the paused one is stopped
    assert state() == ([(s3, "running")], [])
    c = poll(device)["item"]
    r = device.post("/api/recorder/poll?wait=0", json={"state": "idle", "fresh": True})  # 5. the device restarts
    d = r.json()["item"]
    assert d["id"] == c["id"] and item_row(app, c["id"])[:2] == ("recording", 1)  # released, handed out again
    assert state() == ([(s3, "running")], [(c["id"], 1)])  # try not counted twice
    owner.post(f"/recordings/{s3}/stop")  # 6. stop, 7. start
    assert state() == ([], [])
    s4 = start()
    e = poll(device)["item"]
    assert state() == ([(s4, "running")], [(e["id"], 1)])
    con = db.connect(app.state.settings.db_path)
    offered = [t.key for t in recording.candidates(con, 1)]
    failed = con.execute("SELECT count(*) FROM recording_items WHERE result = 'failed'").fetchone()[0]
    con.close()
    assert failed == 0 and e["key"] in offered


def test_the_lists_own_track_is_the_song(settings: Settings) -> None:
    """A recording of the list's own track, as Spotify lists it and as long, is the song though the preview
    says otherwise (Deezer's release under its ISRC may be another: LilC4 - V4MP); a relinked one, or one of
    another length, is checked as before."""
    con = db.connect(settings.db_path)
    assert recording.as_listed(con, "spotify:s1", "spotify:track:s1")
    assert not recording.as_listed(con, "spotify:s1", "spotify:track:s1b")
    with con:
        con.execute("INSERT INTO availability VALUES ('spotify:s1', 'replaced', '', 'x', 'spotify:s1b', NULL, NULL)")
    assert not recording.as_listed(con, "spotify:s1", "spotify:track:s1")  # Spotify plays another release
    con.close()
    other = upload.Fit(1, 0.6, 0.29)
    assert upload.recorded_different(other, True, False) == (
        "",
        "the song as its playlist has it, though another recording than the release's (fingerprint 0.60, waveform 0.29)",
    )
    assert upload.recorded_different(upload.Fit(6, 0.6, 0.29), True, False)[0].startswith("another recording")
    assert upload.recorded_different(other, False, False)[0].startswith("another recording")
    assert upload.recorded_different(upload.Fit(0, 0.9, 0.95, 0.5, 0.1), False, True) == ("", "")
    assert upload.recorded_different(upload.Fit(0, None, None, 0.5, 0.1), False, True)[0].endswith(
        "than your copy (fingerprint 0.50, waveform 0.10)"
    )


def test_like_your_copy_outweighs_a_preview_unlike_both() -> None:
    """A file that sounds like your copy is the song though the release's preview is unlike both: Deezer's
    release under the ISRC is another (Metallica's is a brass band's cover). The upload dialog says so."""
    fit = upload.Fit(0, 0.57, 0.04, 0.95, 0.9)
    assert upload.different(fit) == "" and upload.like_copy(fit)
    assert upload.recorded_different(fit, False, True) == (
        "",
        "it sounds like your copy, though not like the release's preview (fingerprint 0.57, waveform 0.04)",
    )
    unlike = upload.Fit(0, 0.57, 0.04, 0.6, 0.1)  # unlike your copy too: another recording
    assert upload.recorded_different(unlike, False, True)[0].startswith("another recording than the release's")
    song = {"length": 200, "file": "A/A - B.flac", "close_match": 0, "isrc": "X", "quality": "lossy-high", "kbps": 320}
    f = upload.File(1, "B.flac", Path("/x/B.flac"), 200, 900, "lossless")
    labels = upload.labels(f, song, fit, upload.Copy(True, "genuine lossless"))
    assert ("Unlike the preview", "warn") in [label[:2] for label in labels]


def test_a_relink_with_the_songs_title_that_sounds_different_waits_in_review(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing song Spotify plays as a release with its title and length (another artist's copy) whose
    recording sounds unlike the release's preview is kept for Review (Worth a look), not thrown away, named as
    Spotify plays it; accepted, it is the song and Spotify's block goes. Another title is rejected as before."""
    settings = app.state.settings
    paths = filing.Paths(settings.library_dir.parent)
    plays = {"key": "spotify:s3b", "artist": "moo", "artists": ["moo", "Maiz Fahim"], "album": "Nasheeds"}
    plays |= {"title": "Gone Song", "length": 181, "isrc": "QZP7F2234908"}
    con = db.connect(settings.db_path)
    with con:
        con.execute("UPDATE songs SET unavailable = NULL, isrc = 'SE5XG2306812', length = 180 WHERE key = 'spotify:s3'")
        replaced = "INSERT INTO availability VALUES ('spotify:s3', 'replaced', '', 'x', 'spotify:s3b', NULL, ?)"
        con.execute(replaced, (json.dumps(plays),))
    assert recording.alike(con, "spotify:s3", "spotify:track:s3b") == "moo - Gone Song"
    assert recording.alike(con, "spotify:s3", "spotify:track:s3c") == ""  # not the release it plays

    def prepare(path: Path, keep_hires: bool = False) -> audio.Prepared:  # (no ffmpeg)
        return audio.Prepared(path, False, {"verdict": "ok"})

    monkeypatch.setattr(audio, "prepare", prepare)
    monkeypatch.setattr(upload, "fit", lambda con, f, song, tracks: upload.Fit(1, 0.57, 0.03))  # unlike the preview
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "missing", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    assert (item["key"], item["uri"]) == ("spotify:s3", "spotify:track:s3b")
    flac = {"file": ("rec.flac", (Path(__file__).parent / "fixtures/audio/silence.flac").read_bytes(), "audio/flac")}
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=flac).json()
    said = "(Spotify plays it as moo – Gone Song), waits in Review"
    assert body["result"] == "rejected" and body["detail"].endswith(said)
    [kept] = review.items(con, paths.music, 1)["kept"]
    e = kept.event
    kept_as = ("spotify:s3", "mitschnitt", "mismatch", "moo - Gone Song")
    assert (e["song"], e["source"], e["action"], e["found"]) == kept_as
    assert kept.close_name == "moo - Gone Song" and e["path"].startswith(review.KEPT)
    assert "Sounds different: another recording than the release" in owner.get("/review").text
    assert recording.blocks(con)["spotify:s3"]["reason"] == "other"  # not recorded again meanwhile
    monkeypatch.setattr("echolot.library.review.finish", lambda *a, **k: None)
    review.decide(con, paths.music, e["id"], "accept")
    with con:
        con.execute("UPDATE review_decisions SET decided = '2000-01-01T00:00:00'")
    line = review.apply_due(SimpleNamespace(paths=paths), con)[-1]
    assert ": new " in line and (paths.tracks / line.rsplit(": new ", 1)[1]).is_file()  # filed as the song
    assert "spotify:s3" not in recording.blocks(con)  # it is the song: Spotify's is no other recording
    with con:  # another title: another version, rejected
        con.execute("UPDATE songs SET file = NULL WHERE key = 'spotify:s3'")
        con.execute("UPDATE availability SET plays = ?", (json.dumps(plays | {"title": "Gone Song (Remix)"}),))
    con.close()
    owner.post("/recordings", data={"recorder": 1, "below": "missing", "list": "spotify:likes:1"})
    item = poll(device)["item"]
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=flac).json()
    assert body["result"] == "rejected" and not body["detail"].endswith("waits in Review")


def test_songs_played_as_another_song_are_offered_again(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """The Record dialog lists the songs left out as played as another song lately; Offer again makes them
    recordable again (the app's glitch), until Spotify plays another song for one again."""
    owner = login(app)
    connect(owner, app)
    con = db.connect(app.state.settings.db_path)

    def wrong_song(session: int) -> None:
        with con:
            con.execute(
                "INSERT INTO recordings (id, user_id, recorder_id, title, below, state, created) "
                "VALUES (?, 1, 1, 'Liked Songs', 'lossless', 'done', ?)",
                (session, db.now()),
            )
            con.execute(
                "INSERT INTO recording_items (recording_id, position, song_key, state, result, finished) "
                "VALUES (?, 0, 'spotify:s1', 'done', 'wrong_song', ?)",
                (session, db.now()),
            )

    def recordable() -> list[str]:
        return [t.key for t in recording.candidates(con, 1, "spotify:likes:1")]

    assert "spotify:s1" in recordable() and recording.played_other(con, 1) == []
    wrong_song(1)
    assert "spotify:s1" not in recordable() and [s["key"] for s in recording.played_other(con, 1)] == ["spotify:s1"]
    dialog = owner.get("/recordings/new?list=spotify:likes:1").text
    assert "1 song left out for 30 days" in dialog and '"1 song becomes available for recording again.' in dialog
    page = owner.post("/recordings/again", data={"list": "spotify:likes:1"})
    assert page.status_code == 200 and "1 song offered for recording again." in page.text
    assert "left out for 30 days" not in page.text and "spotify:s1" in recordable()
    wrong_song(2)  # played as another song again: left out again
    assert "spotify:s1" not in recordable()
    assert owner.post("/recordings/again", data={"list": "spotify:nope"}).status_code == 404


LOCKED = {"id": "x1002", "name": "Locked (Radio Edit)", "artists": [{"name": "Label"}, {"name": "Guest"}]}
LOCKED |= {"album": {"name": "Locked EP"}, "duration_ms": 251000, "external_ids": {"isrc": "gbx1002"}}


def test_a_song_from_elsewhere_records_as_its_spotify_track(app: FastAPI, login: Callable[..., TestClient]) -> None:
    """A song from elsewhere (SoundCloud's, which SoundCloud hands out to nobody) with a track on Spotify is
    recorded as that track, under its names; its list gets Record. Spotify having nothing better holds it while
    the link plays that track; without a track it is no song to record."""
    owner = login(app)
    likes = "soundcloud:someone/likes"
    assert owner.get("/recordings/new", params={"list": likes}).status_code == 404
    assert "record-button" not in owner.get(f"/lists/{likes}").text
    con = db.connect(app.state.settings.db_path)
    assert [t.key for t in recording.candidates(con, 1)] == ["spotify:s1", "spotify:s2"]
    spotify_links.keep(con, "soundcloud:1002", LOCKED, "names")
    track = next(t for t in recording.candidates(con, 1) if t.key == "soundcloud:1002")
    uri, title = "spotify:track:x1002", "Locked (Radio Edit)"
    assert (track.uri, track.artist, track.artists, track.length) == (uri, "Label", ["Label", "Guest"], 251)
    assert (track.title, track.album, track.isrc, track.have) == (title, "Locked EP", "GBX1002", "missing")
    assert [t.key for t in recording.candidates(con, 1, likes)] == ["soundcloud:1002"]
    assert recording.recordable(con, [likes, "soundcloud:someone/sets/trance"]) == {likes}
    assert "Record “SoundCloud Likes”" in owner.get("/recordings/new", params={"list": likes}).text
    assert "record-button" in owner.get(f"/lists/{likes}").text

    recording.block(con, "soundcloud:1002", None, "lossy")  # as the device found
    assert recording.blocks(con)["soundcloud:1002"]["uri"] == "spotify:track:x1002"
    assert "soundcloud:1002" not in [t.key for t in recording.candidates(con, 1)]
    row = {"key": "soundcloud:1002", "file": None, "close_match": 0, "quality": None}
    rows = [row | {"unavailable": "not downloadable on SoundCloud (DRM)", "state": None}]  # (SoundCloud's)
    assert recording.marks(con, 1, rows)["soundcloud:1002"].kind == "best"
    spotify_links.keep(con, "soundcloud:1002", LOCKED | {"id": "x1002b"}, "isrc")  # another release now
    assert [t.uri for t in recording.candidates(con, 1, likes)] == ["spotify:track:x1002b"]
    spotify_links.keep(con, "soundcloud:1002", None, "isrc")  # none plays here
    assert recording.candidates(con, 1, likes) == [] and not recording.recordable(con, [likes])
    assert spotify_links.get(con, "soundcloud:1002") is None
    con.close()


def test_a_song_from_elsewhere_nothing_confirms_waits_in_review(
    app: FastAPI, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recording of a song from elsewhere is checked against its track's preview (by the track's ISRC: the
    song has none) and your copy. With neither to tell, it waits in Review, named as Spotify plays it."""
    settings = app.state.settings
    paths = filing.Paths(settings.library_dir.parent)
    con = db.connect(settings.db_path)
    spotify_links.keep(con, "soundcloud:1002", LOCKED, "names")
    checked: list[str] = []

    def prepare(path: Path, keep_hires: bool = False) -> audio.Prepared:  # (no ffmpeg)
        return audio.Prepared(path, False, {"verdict": "ok"})

    def fit(con, f, song, tracks) -> upload.Fit:
        checked.append(song["isrc"])
        return upload.Fit(0)  # no preview

    monkeypatch.setattr(audio, "prepare", prepare)
    monkeypatch.setattr(upload, "fit", fit)
    owner = login(app)
    device = as_device(app, connect(owner, app))
    owner.post("/recordings", data={"recorder": 1, "below": "missing", "list": "soundcloud:someone/likes"})
    item = poll(device)["item"]
    handed = (item["key"], item["uri"], item["title"])
    assert handed == ("soundcloud:1002", "spotify:track:x1002", "Locked (Radio Edit)")
    flac = {"file": ("rec.flac", (Path(__file__).parent / "fixtures/audio/silence.flac").read_bytes(), "audio/flac")}
    body = device.post(f"/api/recorder/items/{item['id']}/file", files=flac).json()
    assert checked == ["GBX1002"]
    played = "Label – Locked (Radio Edit)"
    assert body["result"] == "filed" and body["detail"].endswith(f"waits in Review (Spotify plays it as {played})")
    [waiting] = review.items(con, paths.music, 1)["filed"]
    e = waiting.event
    assert (e["song"], e["matched"], e["found"]) == ("soundcloud:1002", "probable", "Label - Locked (Radio Edit)")
    assert e["audio"] == recording.found("names") and "by its names and length" in e["audio"]
    con.close()
