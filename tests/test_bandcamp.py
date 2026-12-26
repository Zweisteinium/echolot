"""Bandcamp: offers read from a song's linked page (services/bandcamp), the run after New SoundCloud songs and
by hand (jobs/bandcamp), the Buy page and the badge."""

import html
import json
import shutil
import sqlite3
import threading
import urllib.error
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import published
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire
from echolot.jobs import bandcamp as job
from echolot.jobs.schedule import BY_NAME, TASK_OF
from echolot.jobs.worker import Run
from echolot.library import audio
from echolot.services import bandcamp, free_links
from echolot.services import soundcloud as sc_api
from echolot.settings import vault
from echolot.web import create_app, stats
from echolot.web.format import price

FIXTURES = Path(__file__).parent / "fixtures" / "audio"


def page(tralbum: dict, currency: str = "EUR") -> bytes:
    blob = {"item_sellers": {"1": {"currency": currency}}}
    attr = html.escape(json.dumps(tralbum), quote=True)
    return f'<html><div data-blob="{html.escape(json.dumps(blob), quote=True)}" data-tralbum="{attr}"></div>'.encode()


def track(title: str, price: float, free: bool = False, seconds: float = 200) -> dict:
    return {
        "item_type": "track",
        "url": f"https://artist.bandcamp.com/track/{title.lower().replace(' ', '-')}",
        "artist": "Uploader",
        "current": {"title": title, "minimum_price": price},
        "trackinfo": [{"title": title, "duration": seconds, "is_downloadable": True}],
        "freeDownloadPage": "https://bandcamp.com/download?fsig=x" if free else None,
    }


def test_links_are_track_and_album_pages() -> None:
    text = "Buy: https://x.bandcamp.com/track/tune?from=sc, label https://x.bandcamp.com/music, again x.bandcamp.com"
    assert bandcamp.links(text, None, "https://y.bandcamp.com/album/ep") == [
        "https://x.bandcamp.com/track/tune",
        "https://y.bandcamp.com/album/ep",
    ]


def test_an_offer_from_a_track_or_its_album(monkeypatch: pytest.MonkeyPatch) -> None:
    album = {
        "item_type": "album",
        "trackinfo": [
            {"title": "First Light", "duration": 239, "title_link": "/track/first-light"},
            {"title": "Artist - First Light (Remix)", "duration": 319, "title_link": "/track/first-light-remix"},
        ],
    }
    pages = {
        "https://artist.bandcamp.com/album/ep": page(album),
        "https://artist.bandcamp.com/track/first-light-remix": page(track("First Light (Remix)", 1.0, seconds=319)),
        "https://artist.bandcamp.com/track/poison": page(track("Poison", 0.0, free=True), "AUD"),
    }
    monkeypatch.setattr(bandcamp, "_get", lambda url, **kw: pages[url])
    o = bandcamp.offer("https://artist.bandcamp.com/album/ep", "First Light (Remix)")
    assert (o.title, o.price, o.currency, o.free, o.seconds) == ("First Light (Remix)", 1.0, "EUR", False, 319)
    free = bandcamp.offer("https://artist.bandcamp.com/track/poison", "Poison")
    assert (free.price, free.currency, free.free) == (0.0, "AUD", True)


def test_a_bot_check_is_not_got_around(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bandcamp, "_get", lambda url, **kw: b"<html><title>Client Challenge</title></html>")
    with pytest.raises(bandcamp.Challenged):
        bandcamp.offer("https://artist.bandcamp.com/track/poison")


def test_prices() -> None:
    assert [price(1.5, "EUR"), price(2.0, "AUD"), price(1.5), price(0.0, "EUR"), price(3, "USD", free=True)] == [
        "1.50 €",
        "2.00 AUD",
        "1.50",
        "free",
        "free",
    ]
    assert price(None) == "" and price(1.5, "USD") == "$1.50"


@pytest.fixture
def run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Run]:
    monkeypatch.setattr(sc_api, "any_token", lambda con, v: "token")
    tracks = [{"id": 1001, "purchase_url": "https://artist.bandcamp.com/track/trance-tune"}, {"id": 1002}]
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [t for t in tracks if str(t["id"]) in ids])

    def make(trigger: str) -> Run:
        r = Run(BY_NAME["bandcamp"], settings, vault.Vault.from_env(settings.data_dir, {}), trigger)
        r.stop = threading.Event()
        return r

    return make


def offers(settings: Settings) -> dict[str, sqlite3.Row]:
    con = db.connect(settings.db_path)
    try:
        return {r["song_key"]: r for r in con.execute("SELECT * FROM bandcamp")}
    finally:
        con.close()


def test_after_soundcloud_only_new_songs_and_by_hand_all(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []

    def offer(url: str, title: str = "", seconds: float = 0) -> bandcamp.Offer:
        asked.append(url)
        return bandcamp.Offer(url, "Uploader", "Trance Tune", 400, 1.5, "EUR", False)

    monkeypatch.setattr(bandcamp, "offer", offer)
    assert "1 on Bandcamp, 0 free" in job.run(run("after"))
    found = offers(settings)
    assert (found["soundcloud:1001"]["price"], found["soundcloud:1001"]["currency"]) == (1.5, "EUR")
    assert found["soundcloud:1002"]["url"] == ""  # no link: not looked at again after the next sync
    assert job.run(run("after")) == "nothing new" and len(asked) == 1  # Bandcamp is not asked again
    job.run(run("manual"))  # Refresh: every song again
    assert len(asked) == 2
    assert "bandcamp" not in TASK_OF and BY_NAME["bandcamp"].default is None  # not on the Jobs page, no schedule


def test_a_page_that_did_not_come_is_asked_again_the_next_day(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """A timeout at a song's first look is not "no offer" for good, nor asked at every run."""

    def down(url: str, title: str = "", seconds: float = 0) -> bandcamp.Offer:
        raise bandcamp.BandcampError("Bandcamp not reachable: timed out")

    monkeypatch.setattr(bandcamp, "offer", down)
    job.run(run("after"))
    assert job.run(run("after")) == "nothing new"
    con = db.connect(settings.db_path)
    yesterday = (datetime.now() - timedelta(hours=25)).isoformat(timespec="seconds")
    with con:
        con.execute("UPDATE bandcamp SET checked = ?", (yesterday,))
    assert job.waits(con)
    con.close()
    o = bandcamp.Offer("https://artist.bandcamp.com/track/trance-tune", "Uploader", "Trance Tune", 400, 1.5, "", False)
    monkeypatch.setattr(bandcamp, "offer", lambda url, title="", seconds=0: o)
    assert job.run(run("after")).startswith("1 songs looked at: 1 on Bandcamp")
    assert job.run(run("after")) == "nothing new"


def test_a_free_download_is_filed_from_bandcamp(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    o = bandcamp.Offer("https://artist.bandcamp.com/track/trance-tune", "Uploader", "Trance Tune", 400, 0.0, "", True)
    monkeypatch.setattr(bandcamp, "offer", lambda url, title="", seconds=0: o)

    def free_flac(offer: bandcamp.Offer, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy(FIXTURES / "silence.flac", folder / "Uploader - Trance Tune.flac"))

    monkeypatch.setattr(bandcamp, "free_flac", free_flac)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr(audio, "probe", lambda p: (400.0, 900))  # as long as the song (no ffprobe on CI)
    copy = "Uploader/Uploader - Trance Tune.m4a"
    monkeypatch.setattr(acquire, "same_audio", lambda *a: (copy, "the same audio as your copy (0.999)"))
    monkeypatch.setattr(job, "finish", lambda *a, **k: None)
    r = run("after")
    assert job.run(r).endswith("1 free, 1 filed") and "library" in r.after  # (it matches the song to the FLAC)
    assert offers(settings)["soundcloud:1001"]["result"] == "upgrade"
    con = db.connect(settings.db_path)
    try:
        e = con.execute(
            "SELECT action, source, url FROM events WHERE song = 'soundcloud:1001' ORDER BY id DESC"
        ).fetchone()
        assert tuple(e) == ("upgrade", "bandcamp", o.url)
        assert (settings.library_dir / "Uploader" / "Uploader - Trance Tune.flac").is_file()
    finally:
        con.close()


def test_the_buy_page_and_the_badge(settings, login: Callable[..., TestClient]) -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO bandcamp (song_key, url, artist, title, price, currency, checked) VALUES "
            "('soundcloud:1001', 'https://artist.bandcamp.com/track/trance-tune', 'Uploader', 'Trance Tune', 1.5, "
            "'EUR', '2026-10-18T20:00:00')"
        )
    con.close()
    client = login(create_app(settings))
    buy = client.get("/buy").text
    assert "Trance Tune" in buy and "Bandcamp 1.50 €" in buy and 'action="/buy/refresh"' in buy
    assert 'href="https://artist.bandcamp.com/track/trance-tune"' in client.get("/lists/soundcloud:someone/likes").text
    assert 'href="/buy" title="Buy: 1"' in client.get("/library").text  # in the sidebar, with its count
    viewer = login(create_app(settings), "guest", admin=False)
    assert 'action="/buy/refresh"' not in viewer.get("/buy").text
    assert viewer.post("/buy/refresh", follow_redirects=False).status_code == 403


class Curl:
    """subprocess.run for curl: the HTTP status and body per address (a file for -o)."""

    def __init__(self, answers: dict[str, tuple[int, bytes]]) -> None:
        self.answers, self.asked, self.cmd = answers, [], []

    def __call__(self, cmd: list[str], **kw) -> object:
        url = cmd[-1]
        self.asked.append(url)
        self.cmd = cmd
        code, body = self.answers.get(url, (404, b""))
        if "-o" in cmd:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(body)
            body = b""
        return type("Done", (), {"returncode": 0, "stdout": body, "stderr": str(code).encode()})()


def test_curl_status_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bandcamp, "PAUSE", 0)
    curl = Curl({"https://a.bandcamp.com/track/gone": (410, b""), "https://a.bandcamp.com/track/busy": (429, b"")})
    monkeypatch.setattr(bandcamp.subprocess, "run", curl)
    with pytest.raises(bandcamp.Gone):
        bandcamp.offer("https://a.bandcamp.com/track/gone")
    with pytest.raises(bandcamp.Challenged):
        bandcamp.offer("https://a.bandcamp.com/track/busy")
    with pytest.raises(bandcamp.BandcampError):
        bandcamp.offer("https://example.com/track/x")  # never asked: not Bandcamp
    assert "https://example.com/track/x" not in curl.asked


def test_an_unreadable_page_is_an_error_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = [b'<html data-tralbum="{not json"></html>', b'<html data-tralbum="[1, 2]"></html>']
    for body in pages:
        monkeypatch.setattr(bandcamp, "_get", lambda url, body=body, **kw: body)
        assert bandcamp.offer("https://a.bandcamp.com/track/x") is None
    tralbum = {"item_type": "track", "trackinfo": [{"duration": "long"}], "current": {}}
    monkeypatch.setattr(bandcamp, "_get", lambda url, **kw: page(tralbum))
    with pytest.raises(bandcamp.BandcampError):
        bandcamp.offer("https://a.bandcamp.com/track/x")


def test_a_free_flac_by_a_fresh_link(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(bandcamp, "PAUSE", 0)
    flac = "https://popplers5.bandcamp.com/download/track?enc=flac&fsig=old&id=1"
    blob = {"download_items": [{"downloads": {"flac": {"url": flac}}}]}
    download = f'<html><div data-blob="{html.escape(json.dumps(blob), quote=True)}"></div></html>'.encode()
    fresh = "https://popplers5.bandcamp.com/download/track?enc=flac&fsig=new&id=1"
    stat = f'if ( window.Downloads ) {{ Downloads.statResult ( {{"result":"err","retry_url":"{fresh}"}} ) }};'
    curl = Curl(
        {
            "https://bandcamp.com/download?fsig=x": (200, download),
            "https://popplers5.bandcamp.com/statdownload/track?enc=flac&fsig=old&id=1&.vrs=1": (200, stat.encode()),
            fresh: (200, (FIXTURES / "silence.flac").read_bytes()),
        }
    )
    monkeypatch.setattr(bandcamp.subprocess, "run", curl)
    o = bandcamp.Offer(
        "https://a.bandcamp.com/track/poison",
        "Ned",
        "Poison",
        250,
        0.0,
        "AUD",
        True,
        "https://bandcamp.com/download?fsig=x",
    )
    got = bandcamp.free_flac(o, tmp_path / "dl")
    assert got.name == "Ned - Poison.flac" and got.read_bytes()[:4] == b"fLaC" and curl.asked[-1] == fresh


def test_bandcamps_refusal_leaves_it_alone_for_a_day(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(url: str, title: str = "", seconds: float = 0) -> None:
        raise bandcamp.Challenged("Bandcamp refused (HTTP 429)")

    monkeypatch.setattr(bandcamp, "offer", refused)
    assert job.run(run("after")).startswith("stopped: Bandcamp refused")
    assert "left alone for a day" in job.run(run("after"))
    assert job.run(run("manual")).startswith("stopped")  # Refresh asks again


def test_a_page_that_did_not_come_keeps_the_offer(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        bandcamp, "offer", lambda url, title="", seconds=0: bandcamp.Offer(url, "Up", "Tune", 400, 1.5, "EUR", False)
    )
    job.run(run("after"))

    def down(url: str, title: str = "", seconds: float = 0) -> None:
        raise bandcamp.BandcampError("Bandcamp: timed out")

    monkeypatch.setattr(bandcamp, "offer", down)
    job.run(run("manual"))
    assert offers(settings)["soundcloud:1001"]["price"] == 1.5


def test_a_free_flac_under_the_artists_name_waits_in_review(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    o = bandcamp.Offer("https://real.bandcamp.com/track/trance-tune", "Real Artist", "Trance Tune", 400, 0.0, "", True)
    monkeypatch.setattr(bandcamp, "offer", lambda url, title="", seconds=0: o)

    def free_flac(offer: bandcamp.Offer, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy(FIXTURES / "silence.flac", folder / "Real Artist - Trance Tune.flac"))

    monkeypatch.setattr(bandcamp, "free_flac", free_flac)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr(audio, "probe", lambda p: (400.0, 900))
    monkeypatch.setattr(acquire, "same_audio", lambda *a: None)  # not the audio of your copy: you decide
    job.run(run("after"))
    assert offers(settings)["soundcloud:1001"]["result"] == "confirm"


def test_no_schedule_for_bandcamp(settings) -> None:
    from echolot.jobs import schedule
    from echolot.settings.sources import ConfigError

    with pytest.raises(ConfigError):
        schedule.parse_rules({"bandcamp": 60})
    con = db.connect(settings.db_path)
    try:
        with con:
            schedule.store(con, {"bandcamp": 60})
        assert schedule.rules(con)["bandcamp"] is None and "bandcamp" not in schedule.scheduled(schedule.rules(con))
    finally:
        con.close()


def test_free_links_from_a_soundcloud_page() -> None:
    from echolot.services import free_links

    text = (
        "Free DL: http://www.dropbox.com/scl/fi/abc/Artist-Tune-Master.wav?rlkey=k&dl=0. Folder "
        "https://www.dropbox.com/scl/fo/xyz/stems?rlkey=j, insta https://instagram.com/artist, "
        "gate (https://toneden.io/artist/post/tune)"
    )
    found = free_links.links("https://hypeddit.com/artist/tune", "FREE DL", text)
    assert [(link.site, link.fetch, link.label) for link in found] == [
        ("Dropbox", True, ""),  # a file Echolot fetches first
        ("Hypeddit", False, "FREE DL"),  # the buy button's name
        ("Dropbox", False, ""),  # a folder: by hand
        ("ToneDen", False, ""),
    ]
    assert found[0].url == "https://www.dropbox.com/scl/fi/abc/Artist-Tune-Master.wav?rlkey=k&dl=0"
    assert free_links.links(None, None, "https://soundcloud.com/x https://open.spotify.com/y") == []


def test_a_dropbox_file_is_fetched_as_a_download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from echolot.services import free_links

    link = free_links.links(None, None, "https://www.dropbox.com/scl/fi/abc/Artist%20-%20Tune.wav?rlkey=k&dl=0")[0]
    curl = Curl({"https://www.dropbox.com/scl/fi/abc/Artist%20-%20Tune.wav?rlkey=k&dl=1": (200, b"RIFF")})
    monkeypatch.setattr(free_links.subprocess, "run", curl)
    got = free_links.fetch(link, tmp_path / "dl")
    assert got.name == "Artist - Tune.wav" and got.read_bytes() == b"RIFF"
    assert "--proto-redir" in curl.cmd and free_links.USER_AGENT in curl.cmd  # https only, as Echolot
    curl.answers.clear()  # (gone: 404)
    with pytest.raises(free_links.LinkError):
        free_links.fetch(link, tmp_path / "dl2")
    assert not (tmp_path / "dl2" / "Artist - Tune.wav").exists()
    gate = free_links.links("https://hypeddit.com/a/b", None, None)[0]
    with pytest.raises(free_links.LinkError):
        free_links.fetch(gate, tmp_path / "dl3")  # a gate is not fetched


def free(settings: Settings) -> dict[str, sqlite3.Row]:
    con = db.connect(settings.db_path)
    try:
        return {r["song_key"]: r for r in con.execute("SELECT * FROM free_links")}
    finally:
        con.close()


SERUM = b"CcnK\0\0\0\0FPCh\0\0\0\1XfsX" + bytes(40)  # an .fxp preset's header: Serum's ID at bytes 16 to 20


class MacName(zipfile.ZipInfo):
    """A name in UTF-8 without the flag that says so, as a Mac's Archive Utility zips it."""

    def _encodeFilenameFlags(self) -> tuple[bytes, int]:
        return self.filename.encode(), self.flag_bits


def _zip(path: Path, files: dict[str, bytes], mac: bool = False) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(MacName(name) if mac else zipfile.ZipInfo(name), data)
    return path


def test_a_download_without_audio_says_what_it_holds(tmp_path: Path) -> None:
    presets = {f"Pack/Presets/DK_FREE_{n:02}.fxp": SERUM for n in range(20)}
    extras = {"Pack/Read Me.txt": b"Serum 1.334", "__MACOSX/Pack/._Read Me.txt": b""}
    pack = _zip(tmp_path / "Pack.zip", presets | extras)
    with pytest.raises(free_links.NoTrack, match=r"^20 Serum presets, no audio$") as e:
        free_links.unpack(pack, "Digital Koala Free Serum Presets", 200)
    assert not e.value.by_hand and not pack.exists()
    kit = _zip(tmp_path / "Kit.zip", {"a.mid": b"x", "b.mid": b"x", "c.flp": b"x", "cover.jpg": b"x"})
    with pytest.raises(free_links.NoTrack, match=r"^2 MIDI files and a project file, no audio$"):
        free_links.unpack(kit, "Tune", 200)
    with pytest.raises(free_links.NoTrack, match=r"^An empty zip$"):
        free_links.unpack(_zip(tmp_path / "Empty.zip", {}), "Tune", 200)
    (tmp_path / "Tune.rar").write_bytes(b"Rar!")
    with pytest.raises(free_links.NoTrack, match="Echolot opens only zips") as e:
        free_links.unpack(tmp_path / "Tune.rar", "Tune", 200)
    assert e.value.by_hand  # (it may hold the song)
    samples = {f"Kicks/Kick {n:02}.wav": b"x" for n in range(13)}
    with pytest.raises(free_links.NoTrack, match=r"^13 audio files, none named like the song$"):
        free_links.unpack(_zip(tmp_path / "Samples.zip", samples), "Trance Tune", 200)


@pytest.mark.parametrize(("seconds", "got"), [(171.5, "(ILYAA Remix).wav"), (226.0, "(ILYAA Extended Remix).wav")])
def test_a_zip_gives_the_song_as_long_as_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds, got) -> None:
    """A remix and its extended mix, each as WAV and MP3 (a real gate's zip): the length decides, lossless first."""
    versions = {"Remix": 171.4, "Extended Remix": 226.3}
    names = {f"Mix/Coolio - Gangsta´s Paradise (ILYAA {v}).{x}": v.encode() for v in versions for x in ("mp3", "wav")}
    monkeypatch.setattr(audio, "probe", lambda p: (versions[p.read_text()], 1411))
    pack = _zip(tmp_path / "Mix.zip", names | {"Mix/Cover.png": b"x", "__MACOSX/Mix/._a.wav": b"x"})
    song = free_links.unpack(pack, "Gangsta´s Paradise (ILYAA Remix) [TECHNO]", seconds)
    assert song.name == f"Coolio - Gangsta_s Paradise {got}" and [p.name for p in tmp_path.iterdir()] == [song.name]


def test_a_zips_names_from_a_mac_are_read_as_utf8(tmp_path: Path) -> None:
    pack = _zip(tmp_path / "Tune.zip", {"Röyksopp - Tune.wav": b"x", "Röyksopp - Tune.txt": b"x"}, mac=True)
    assert free_links.unpack(pack, "Tune", 0).name == "Röyksopp - Tune.wav"  # (not "R├╢yksopp")


def test_a_linked_dropbox_file_is_filed(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from echolot.services import free_links

    url = "https://www.dropbox.com/scl/fi/abc/Trance-Tune.wav?rlkey=k"
    tracks = [{"id": 1001, "purchase_url": url, "purchase_title": "Free DL"}]
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [t for t in tracks if str(t["id"]) in ids])
    monkeypatch.setattr(bandcamp, "offer", lambda *a, **k: pytest.fail("no Bandcamp link: Bandcamp is not asked"))

    def fetch(link: free_links.Link, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy(FIXTURES / "silence.flac", folder / "Trance-Tune.flac"))

    monkeypatch.setattr(free_links, "fetch", fetch)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr(audio, "probe", lambda p: (400.0, 900))
    copy = "Uploader/Uploader - Trance Tune.m4a"
    monkeypatch.setattr(acquire, "same_audio", lambda *a: (copy, "the same audio as your copy (0.999)"))
    monkeypatch.setattr(job, "finish", lambda *a, **k: None)
    r = run("after")
    assert job.run(r).endswith("1 filed") and "library" in r.after
    row = free(settings)["soundcloud:1001"]
    assert (row["site"], row["fetch"], row["result"]) == ("Dropbox", 1, "upgrade")
    con = db.connect(settings.db_path)
    try:
        e = con.execute(
            "SELECT action, source, url FROM events WHERE song = 'soundcloud:1001' ORDER BY id DESC"
        ).fetchone()
        assert tuple(e) == ("upgrade", "dropbox", url)
    finally:
        con.close()


def test_a_gate_is_listed_to_get_by_hand(run, settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    tracks = [{"id": 1001, "purchase_url": "https://hypeddit.com/up/trancetune", "purchase_title": "Free DL"}]
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [t for t in tracks if str(t["id"]) in ids])
    monkeypatch.setattr(bandcamp, "offer", lambda *a, **k: pytest.fail("no Bandcamp link: Bandcamp is not asked"))
    assert "1 free downloads to get by hand" in job.run(run("after"))
    assert (free(settings)["soundcloud:1001"]["site"], free(settings)["soundcloud:1002"]["url"]) == ("Hypeddit", "")
    client = login(create_app(settings))
    buy = client.get("/buy").text
    assert "Trance Tune" in buy and 'href="https://hypeddit.com/up/trancetune"' in buy and "Free · Hypeddit" in buy
    row = client.get("/lists/soundcloud:someone/likes").text
    assert 'title="A free download on Hypeddit' in row and "</svg>Free</a>" in row  # short: its site is on hover
    assert 'href="/buy" title="Buy: 1"' in client.get("/library").text


def test_songs_looked_at_before_get_their_free_links_without_bandcamp(run, settings, monkeypatch) -> None:
    """Songs without free_links rows get them read again; Bandcamp is asked only for songs never looked at."""
    monkeypatch.setattr(bandcamp, "offer", lambda url, title="", seconds=0: None)
    job.run(run("after"))
    con = db.connect(settings.db_path)
    with con:
        con.execute("DELETE FROM free_links")  # (as after the update)
    con.close()
    monkeypatch.setattr(bandcamp, "offer", lambda *a, **k: pytest.fail("looked at before: Bandcamp is not asked"))
    assert "2 songs looked at" in job.run(run("after")) and set(free(settings)) == {
        "soundcloud:1001",
        "soundcloud:1002",
    }


def test_refresh_keeps_an_offer_found_without_a_link(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    found = "https://guessed.bandcamp.com/track/locked"
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT INTO bandcamp (song_key, url, artist, title, price, currency, checked) VALUES "
            "('soundcloud:1002', ?, 'Label', 'Locked', 1.5, 'EUR', '2026-11-07T20:00:00')",
            (found,),
        )
    con.close()
    asked = []

    def offer(url: str, title: str = "", seconds: float = 0) -> bandcamp.Offer:
        asked.append(url)
        return bandcamp.Offer(url, "Label", "Locked", 250, 2.0, "EUR", False)

    monkeypatch.setattr(bandcamp, "offer", offer)
    job.run(run("manual"))
    assert found in asked and (
        offers(settings)["soundcloud:1002"]["url"],
        offers(settings)["soundcloud:1002"]["price"],
    ) == (found, 2.0)


def test_short_links_lead_where_their_page_says(monkeypatch: pytest.MonkeyPatch) -> None:
    from echolot.services import short_links

    linkfire = '<script>window.linkfire.destination = {"url":"https:\\/\\/hypeddit.com\\/dorey\\/strobe"};</script>'
    stores = '<a href="https://open.spotify.com/track/1"></a><a href="https://label.bandcamp.com/album/tune?from=lf">'
    pages = {
        "https://lnk.to/strobe": ("https://lnk.to/strobe", linkfire),
        "https://artist.lnk.to/tune": ("https://artist.lnk.to/tune", stores),
        "https://bit.ly/store": ("https://music.apple.com/album/1", "<html>a store, no download</html>"),
    }

    def get(url: str) -> tuple[str, str]:
        status = {"https://bit.ly/gone": 404, "https://bit.ly/bot": 403}.get(url)
        if status:
            raise urllib.error.HTTPError(url, status, "", Message(), None)
        if url == "https://bit.ly/down":
            raise TimeoutError
        return pages[url]  # (a locker is never asked)

    monkeypatch.setattr(short_links, "_get", get)
    text = "FREE DL: http://bit.ly/store. https://soundcloud.com/x https://linkvertise.com/1/tt https://lnk.to/strobe"
    assert short_links.find("https://lnk.to/strobe", text) == [
        "https://lnk.to/strobe",
        "https://bit.ly/store",
        "https://linkvertise.com/1/tt",
    ]
    assert short_links.resolve("https://lnk.to/strobe").targets == ("https://hypeddit.com/dorey/strobe",)
    assert short_links.resolve("https://artist.lnk.to/tune").targets == ("https://label.bandcamp.com/album/tune",)
    found = [short_links.resolve(f"https://bit.ly/{name}") for name in ("store", "gone", "bot", "down")]
    assert [(s.targets, s.by_hand) for s in found] == [((), False), ((), False), ((), True), ((), True)]
    locker = short_links.resolve("https://linkvertise.com/1/tt")
    assert (locker.host, locker.targets, locker.by_hand) == ("linkvertise.com", (), True)
    with pytest.raises(short_links._Arrived) as arrived:  # a redirect into a page Echolot uses is not asked
        short_links._Follow().redirect_request(None, None, 301, "", Message(), "http://artist.bandcamp.com/track/a")
    assert arrived.value.url == "https://artist.bandcamp.com/track/a"


def test_a_short_link_counts_as_where_it_leads(run, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from echolot.services import short_links

    tracks = [
        {"id": 1001, "purchase_url": "https://lnk.to/trancetune", "purchase_title": "DL"},
        {"id": 1002, "description": "Free DL: http://bit.ly/tt2 (or https://bit.ly/tt2)"},
    ]
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [t for t in tracks if str(t["id"]) in ids])
    two = "https://artist.bandcamp.com/track/two"
    leads = {"https://lnk.to/trancetune": "https://hypeddit.com/up/trancetune", "https://bit.ly/tt2": two}
    asked: list[str] = []

    def resolve(url: str) -> short_links.Short:
        asked.append(url)
        return short_links.Short(url, short_links.host(url), (leads[url],), False)

    monkeypatch.setattr(short_links, "resolve", resolve)
    offered: list[str] = []
    monkeypatch.setattr(bandcamp, "offer", lambda url, title="", seconds=0: offered.append(url))
    job.run(run("after"))
    row = free(settings)["soundcloud:1001"]
    assert (row["url"], row["site"], row["label"]) == ("https://hypeddit.com/up/trancetune", "Hypeddit", "DL")
    assert offered == [two] and asked == list(leads)  # (each short link asked once)


def test_a_short_link_echolot_cant_follow_waits_for_where_it_leads(run, settings, login, monkeypatch) -> None:
    from echolot.services import short_links

    tracks = [{"id": 1001, "description": "FREE DL https://linkvertise.com/1/tt"}]
    monkeypatch.setattr(sc_api, "tracks", lambda token, ids: [t for t in tracks if str(t["id"]) in ids])
    monkeypatch.setattr(short_links, "_get", lambda url: pytest.fail("a locker is not asked"))
    monkeypatch.setattr(bandcamp, "offer", lambda *a, **k: pytest.fail("no Bandcamp link: Bandcamp is not asked"))
    job.run(run("after"))
    row = free(settings)["soundcloud:1001"]
    assert (row["url"], row["site"], row["result"]) == ("https://linkvertise.com/1/tt", "linkvertise.com", "needs link")
    client = login(create_app(settings))
    buy = client.get("/buy").text
    assert "Link · linkvertise.com" in buy and 'action="/buy/link"' in buy and "Trance Tune" in buy
    paste = {"song": "soundcloud:1001", "url": "https://open.spotify.com/track/1"}
    assert "error=" in client.post("/buy/link", data=paste, follow_redirects=False).headers["location"]
    paste["url"] = " https://hypeddit.com/up/trancetune "
    assert "ok=" in client.post("/buy/link", data=paste, follow_redirects=False).headers["location"]
    assert "soundcloud:1001" not in free(settings)  # read again by the run it starts
    job.run(run("after"))
    row = free(settings)["soundcloud:1001"]
    assert (row["url"], row["site"], row["result"]) == ("https://hypeddit.com/up/trancetune", "Hypeddit", "")
    job.run(run("manual"))  # Refresh keeps it
    assert free(settings)["soundcloud:1001"]["url"] == "https://hypeddit.com/up/trancetune"
    assert client.post("/buy/link", data=paste, follow_redirects=False).status_code == 404  # nothing to paste now


def _hypeddit_gate(settings: Settings, result: str = "", url: str = "https://hypeddit.com/up/tune") -> None:
    con = db.connect(settings.db_path)
    with con:
        con.execute(
            "INSERT OR REPLACE INTO free_links (song_key, url, site, label, fetch, result, checked) "
            "VALUES ('soundcloud:1001', ?, 'Hypeddit', 'Free DL', 0, ?, '2026-01-01')",
            (url, result),
        )
    con.close()


def _gates_run(settings: Settings) -> Run:
    r = Run(BY_NAME["hypeddit"], settings, vault.Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return r


@pytest.mark.parametrize(("seconds", "matched"), [(400.0, "exact"), (405.0, "probable")])
def test_a_hypeddit_gate_is_got_and_recorded_as_a_free_download(
    settings, monkeypatch: pytest.MonkeyPatch, seconds: float, matched: str
) -> None:
    _hypeddit_gate(settings)
    monkeypatch.setattr(job.hypeddit, "read", lambda url: SimpleNamespace(email=False, url=url))
    monkeypatch.setattr(job.hypeddit, "unlock", lambda gate, email="": SimpleNamespace(name="Artist - Tune", size=0))

    def fetch(file: object, folder: Path, max_bytes: int = 0) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy(FIXTURES / "silence.flac", folder / "Artist - Tune.flac"))

    monkeypatch.setattr(job.hypeddit, "fetch", fetch)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr(audio, "probe", lambda p: (seconds, 900))  # (no ffprobe on CI)
    copy = "Uploader/Uploader - Trance Tune.m4a"
    monkeypatch.setattr(acquire, "same_audio", lambda *a: (copy, "the same audio as your copy (0.999)"))
    monkeypatch.setattr(job, "finish", lambda *a, **k: None)
    r = _gates_run(settings)
    assert "1 filed" in job.gates(r) and "library" in r.after
    assert free(settings)["soundcloud:1001"]["result"] == "upgrade"
    con = db.connect(settings.db_path)
    try:
        origin = con.execute("SELECT kind, site FROM origins WHERE song_key = 'soundcloud:1001'").fetchone()
        assert tuple(origin) == ("free", "Hypeddit")  # the artist's own: off the Buy list, kept even lossy
        q = "SELECT action, source, matched FROM events WHERE song = 'soundcloud:1001' ORDER BY id DESC"
        assert tuple(con.execute(q).fetchone()) == ("upgrade", "hypeddit", matched)  # the same length: no Review
    finally:
        con.close()


def test_an_email_gate_without_an_address_waits(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _hypeddit_gate(settings)
    monkeypatch.setattr(job.hypeddit, "read", lambda url: SimpleNamespace(email=True, url=url))
    monkeypatch.setattr(job.hypeddit, "unlock", lambda *a, **k: pytest.fail("no email set: must not download"))
    assert "1 need an email" in job.gates(_gates_run(settings))
    assert free(settings)["soundcloud:1001"]["result"] == "needs email"


def test_the_buy_page_offers_to_get_the_gates(settings, login) -> None:
    _hypeddit_gate(settings)
    buy = login(create_app(settings)).get("/buy").text
    assert "Get 1 free download" in buy and 'action="/buy/gates"' in buy


REVIEW_NOTE = 'title="It may be another version. Have a look in Review.">In review</a>'
GATE_NOTE = 'title="Hypeddit gave no file. Open the page and do its steps by hand.">No file</span>'
ELSEWHERE = "https://odymel.bandcamp.com/track/tune"


@pytest.mark.parametrize(
    ("result", "shown"),
    [
        (
            "download failed: Hypeddit gave no answer",
            '"Hypeddit gave no answer. Echolot tries again next time.">Download',
        ),
        ("download failed", 'warn-text" title="Echolot tries again next time.">Download failed</span>'),
        ("needs email", '<span class="offer-note warn-text" title="Set one in Settings, Files.">Needs an email</span>'),
        ("duplicate", '<span class="offer-note muted" title="It is no better than your copy.">Not better</span>'),
        ("confirm", f'<a class="offer-note" href="/review" {REVIEW_NOTE}'),
        ("bad file: codec 'none' in a .zip file", 'title="Codec &#39;none&#39; in a .zip file.">Bad file</span>'),
        ("no song: 20 Serum presets, no audio", '<span class="offer-note muted">20 Serum presets, no audio</span>'),
        ("by hand: A .rar archive. Echolot opens only zips.", '">A .rar archive. Echolot opens only zips.</span>'),
        ("no file", f'<span class="offer-note warn-text" {GATE_NOTE}'),
        (f"elsewhere: {ELSEWHERE}", f'<a class="offer-note" href="{ELSEWHERE}" title="The download page sends you'),
    ],
)
def test_the_buy_page_says_what_a_free_download_came_to(settings, login, result: str, shown: str) -> None:
    """Beside its badge, in a few words: the tone says whether it comes by itself, the hover text what it means."""
    _hypeddit_gate(settings, result)
    buy = login(create_app(settings)).get("/buy").text
    assert '<div class="offer"><a class="pill accent-pill"' in buy and shown in buy


def _gate_raises(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def unlock(gate: object, email: str = "") -> None:
        raise error

    monkeypatch.setattr(job.hypeddit, "read", lambda url: SimpleNamespace(email=False, url=url))
    monkeypatch.setattr(job.hypeddit, "unlock", unlock)


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (job.hypeddit.NoFile("no file"), "no file"),
        (job.hypeddit.GateError("Hypeddit gave no answer"), "download failed: Hypeddit gave no answer"),
    ],
)
def test_a_gate_without_a_file_says_why(
    settings, monkeypatch: pytest.MonkeyPatch, error: Exception, result: str
) -> None:
    _hypeddit_gate(settings)
    _gate_raises(monkeypatch, error)
    job.gates(_gates_run(settings))
    assert free(settings)["soundcloud:1001"]["result"] == result
    con = db.connect(settings.db_path)
    try:
        assert stats.gates_to_get(con) == result.startswith("download failed")  # (only a failure is tried again)
    finally:
        con.close()


@pytest.mark.parametrize("price", [3.0, None])
def test_a_gate_that_leads_to_bandcamp_gets_its_offer(settings, monkeypatch: pytest.MonkeyPatch, price) -> None:
    """Hypeddit answers with the page instead of a file: a Bandcamp page counts as the song's link to it."""
    _hypeddit_gate(settings)
    _gate_raises(monkeypatch, job.hypeddit.Elsewhere(ELSEWHERE))
    offer = bandcamp.Offer(ELSEWHERE, "Odymel", "Trance Tune", 400, price or 0, "EUR", free=price is None)
    monkeypatch.setattr(
        job, "_offer", lambda urls, title, seconds: (offer, False) if urls == [ELSEWHERE] else (None, False)
    )
    monkeypatch.setattr(job, "_download", lambda run, con, o, want: "duplicate")
    job.gates(_gates_run(settings))
    assert free(settings)["soundcloud:1001"]["result"] == f"elsewhere: {ELSEWHERE}"
    con = db.connect(settings.db_path)
    try:
        row = con.execute("SELECT url, price, free, result FROM bandcamp WHERE song_key = 'soundcloud:1001'").fetchone()
    finally:
        con.close()
    assert tuple(row) == ((ELSEWHERE, 3.0, 0, "") if price else (ELSEWHERE, 0, 1, "duplicate"))


def test_a_gates_zip_of_presets_says_what_it_holds(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _hypeddit_gate(settings)
    monkeypatch.setattr(job.hypeddit, "read", lambda url: SimpleNamespace(email=False, url=url))
    monkeypatch.setattr(job.hypeddit, "unlock", lambda gate, email="": SimpleNamespace(name="Pack", size=28_000_000))

    def fetch(file: object, folder: Path, max_bytes: int = 0) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return _zip(folder / "Pack.zip", {f"Pack/DK_FREE_{n:02}.fxp": SERUM for n in range(20)})

    monkeypatch.setattr(job.hypeddit, "fetch", fetch)
    job.gates(_gates_run(settings))
    assert free(settings)["soundcloud:1001"]["result"] == "no song: 20 Serum presets, no audio"


def test_the_buy_page_shows_each_gate_of_the_run_live(settings, login) -> None:
    """Running, it polls and says each song's stage; done, it keeps the outcomes and stops polling (286)."""
    _hypeddit_gate(settings, "no song: 20 Serum presets, no audio")
    app = create_app(settings)
    client = login(app)
    r = _gates_run(settings)
    r.queue, r.fetching = ["soundcloud:1001"], {"soundcloud:1001": {"stage": "Downloading 28 MB"}}
    published(settings, runs={"hypeddit": r})
    buy = client.get("/buy").text
    assert 'id="buy-live" class="buy-live" hx-get="/buy"' in buy and "Getting free downloads" in buy
    assert "Downloading 28 MB" in buy
    polled = client.get("/buy", headers={"HX-Request": "true"})
    assert polled.status_code == 200 and "<!doctype" not in polled.text and 'id="buy-actions"' in polled.text

    r.handled.add("soundcloud:1001")
    published(settings, last={"hypeddit": r})
    polled = client.get("/buy", headers={"HX-Request": "true"})
    assert polled.status_code == 286 and 'id="buy-live" class="buy-live">' in polled.text  # (no more polling)
    presets = '<span class="gate-what"><span class="offer-note muted">20 Serum presets, no audio</span></span>'
    assert presets in polled.text  # (what it holds says it all: no second line)


@pytest.mark.parametrize(
    ("name", "said", "result"),
    [
        ("Label - Trance Tune.mp3", "same audio", "upgrade"),  # an MP3 320 over your AAC 160
        ("Label - Trance Tune (Original Mix).mp3", "same recording, another master", "confirm"),  # other names
        ("Uploader - Trance Tune (OG).mp3", "another version, 11 s longer", "wrong-song"),  # the audio: full stop
        ("Someone Else - Unrelated.mp3", "same recording, another master", "wrong-song"),  # names wholly different
    ],
)
def test_a_gates_audio_decides_not_its_names(
    settings, monkeypatch: pytest.MonkeyPatch, name: str, said: str, result: str
) -> None:
    _hypeddit_gate(settings)
    monkeypatch.setattr(job.hypeddit, "read", lambda url: SimpleNamespace(email=False, url=url))
    monkeypatch.setattr(job.hypeddit, "unlock", lambda gate, email="": SimpleNamespace(name=name, size=0))

    def fetch(file: object, folder: Path, max_bytes: int = 0) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy(FIXTURES / "silence.mp3", folder / name))

    monkeypatch.setattr(job.hypeddit, "fetch", fetch)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr(audio, "probe", lambda p: (400.0, 320 if p.suffix == ".mp3" else 160))  # (no ffprobe on CI)
    monkeypatch.setattr(acquire, "same_audio", lambda *a: None)  # (lossy against lossy: under its bar)
    monkeypatch.setattr(acquire, "copy_of", lambda con, want: "Uploader/Uploader - Trance Tune.m4a")
    monkeypatch.setattr(job.identity, "compare", lambda a, b: said)
    monkeypatch.setattr(job, "finish", lambda *a, **k: None)
    job.gates(_gates_run(settings))
    assert free(settings)["soundcloud:1001"]["result"] == result
    kept = list((settings.library_dir.parent / "inbox" / "review").rglob("*.mp3"))
    assert bool(kept) == (result != "upgrade")  # a doubt or a reject is kept to look at, never deleted
