"""The setup guide (web/setup) and Echolot as an app on the home screen."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.settings import options
from echolot.web import admin, create_app, setup


def test_a_new_installs_admin_is_led_through_it(bare_settings: Settings, login: Callable[..., TestClient]) -> None:
    app = create_app(bare_settings)
    me = login(app)
    page = me.get("/setup").text
    for name in ("Music folder", "Navidrome", "Soulseek", "Your country", "Music you have", "First songs"):
        assert f"<h2>{name}" in page
    assert "Finish the setup" in me.get("/").text
    assert me.post("/setup/done", follow_redirects=False).headers["location"].startswith("/?ok=")
    assert "Finish the setup" not in me.get("/").text and me.get("/setup").status_code == 200
    other = login(app, "newbie", admin=False)
    assert other.get("/setup").status_code == 403 and "Finish the setup" not in other.get("/").text


def test_what_does_not_work_says_so(bare_settings: Settings, login: Callable[..., TestClient], monkeypatch) -> None:
    client = login(create_app(bare_settings))
    monkeypatch.setattr(admin, "service_state", lambda request, con: "")
    monkeypatch.setattr(setup, "_soulseek", lambda request, con: {"ok": True, "user": "x"})
    assert ">Finish</button>" in client.get("/setup").text
    monkeypatch.setattr(setup.os, "access", lambda path, mode: False)
    page = client.get("/setup").text
    assert "write there" in page and ">Finish</button>" not in page


@pytest.mark.parametrize(
    ("zone", "language", "expected"),
    [("Europe/Vienna", "en-US,en", "AT"), ("UTC", "fr-CH,fr;q=0.9", "CH"), ("UTC", "de", "US"), ("", "", "US")],
)
def test_the_country_is_guessed_once(settings, tmp_path: Path, monkeypatch, zone, language, expected) -> None:
    zones = tmp_path / "zone.tab"
    zones.write_text("# x\nAT\t+4813+01620\tEurope/Vienna\n")
    monkeypatch.setattr(setup, "ZONES", zones)
    monkeypatch.setenv("TZ", zone)
    request = type("Request", (), {"headers": {"accept-language": language}})
    con = db.connect(settings.db_path)
    with con:
        con.execute("DELETE FROM settings WHERE section = 'spotify'")
    setup.begin(request, con)
    assert options.get(con, options.Spotify).market == expected
    with con:
        options.update(con, options.Spotify, market="JP")
    setup.begin(request, con)
    assert options.get(con, options.Spotify).market == "JP"
    con.close()


def test_the_settings_two_forms_leave_each_others_values(settings: Settings, login: Callable[..., TestClient]) -> None:
    client, con = login(create_app(settings)), db.connect(settings.db_path)
    files = {"tags": "keep", "keep_hires": "1", "covers_as_listed": "1", "gate_email": ""}
    assert "ok=" in client.post("/settings", data=files, follow_redirects=False).headers["location"]
    sent = client.post("/settings", data={"advanced": "1", "parallel": "2"}, follow_redirects=False)
    assert sent.headers["location"].endswith("#advanced")
    assert options.get(con, options.Files).keep_hires and options.get(con, options.Files).tags == "keep"
    assert options.get(con, options.Soulseek).parallel == 2
    wrong = client.post("/settings", data={"advanced": "1", "parallel": "99"}).text
    assert 'id="advanced" open' in wrong and "Not saved" in wrong
    con.close()


def test_it_installs_as_an_app(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    manifest = json.loads(client.get("/static/manifest.json").text)  # (without a login: the browser asks so)
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        assert client.get(f"/static/{icon['src']}").status_code == 200
