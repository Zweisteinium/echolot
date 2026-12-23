"""Notifications (jobs/notices, services/notify, Server settings): what is told, once, and where it goes."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.jobs import notices
from echolot.services import notify, soulseek
from echolot.settings import options, vault
from echolot.web import create_app


@pytest.fixture
def server():
    """What arrives at a real address: (path, headers, body). /moved leads elsewhere, /closed wants a token."""
    got: list[tuple[str, dict, bytes]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path, dict(self.headers), body))
            self.send_response({"/moved": 302, "/closed": 403}.get(self.path, 200))
            if self.path == "/moved":
                self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", got
    httpd.shutdown()


def test_ntfy_and_webhooks(server) -> None:
    url, got = server
    notify.send("ntfy", f"{url}/topic", "tk", "Früh")
    notify.send("webhook", f"{url}/hook", "", "Hi")
    assert (got[0][2].decode(), got[0][1]["Title"], got[0][1]["Authorization"]) == ("Früh", "Echolot", "Bearer tk")
    assert json.loads(got[1][2])["content"] == "Echolot: Hi" and "Authorization" not in got[1][1]
    for path in ("/moved", "/closed"):  # (the token follows no redirect)
        with pytest.raises(notify.NotifyError):
            notify.send("ntfy", url + path, "tk", "x")
    assert [path for path, _, _ in got] == ["/topic", "/hook", "/moved", "/closed"]


def test_each_trouble_is_told_once(settings: Settings, monkeypatch) -> None:
    con, keys, sent = db.connect(settings.db_path), vault.Vault.from_env(settings.data_dir, {}), []
    down = [True]

    class Daemon:
        def __init__(self, url: str, timeout: float) -> None: ...

        def status(self) -> dict:
            if down[0]:
                raise soulseek.DaemonError("no answer")
            return {}

    monkeypatch.setattr(soulseek, "Daemon", Daemon)
    monkeypatch.setattr(notify, "send", lambda kind, address, token, text: sent.append(text))
    monkeypatch.setattr(notices, "_logins", {})
    fails = "INSERT OR REPLACE INTO jobs (name, ok, message, fails) VALUES ('sync', 0, 'Oh no', ?)"

    def look(at: float) -> int:
        sent.clear()
        notices.check(con, keys, None, at)
        return len(sent)

    with con:
        con.execute(fails, (3,))
    assert look(1e6) == 0  # (off)
    with con:
        options.update(con, options.Notify, kind="ntfy")
        keys.set(con, notify.ADDRESS, "https://ntfy.sh/x")
    assert look(1e6) == 1 and sent == ["Spotify playlists failed 3 times in a row: Oh no"]
    assert look(1e6 + 300) == 0
    assert look(1e6 + 3700) == 1 and "Soulseek" in sent[0]  # (out of reach for an hour)
    down[0] = False
    with con:
        con.execute(fails, (0,))
    assert look(1e6 + 9000) == 0
    with con:
        con.execute(fails, (4,))
    assert look(1e6 + 9300) == 1  # (it came back)
    con.close()


def test_the_settings_send_a_test_before_they_save(
    settings: Settings, login: Callable[..., TestClient], server
) -> None:
    url, got = server
    client = login(create_app(settings))
    save = lambda **form: client.post("/settings/notify", data=form, follow_redirects=False).headers["location"]  # noqa: E731
    con, keys = db.connect(settings.db_path), vault.Vault.from_env(settings.data_dir, {})
    assert "error=" in save(kind="ntfy") and "error=" in save(kind="ntfy", address=f"{url}/closed")
    assert options.get(con, options.Notify).kind == "off" and not keys.has(con, notify.ADDRESS)
    assert "ok=" in save(kind="ntfy", address=f"{url}/topic", token="tk") and got[-1][1]["Authorization"] == "Bearer tk"
    assert "ok=" in save(kind="webhook", address=f"{url}/other")  # (another address does not get the old token)
    assert "Authorization" not in got[-1][1] and not keys.has(con, notify.TOKEN)
    page = client.get("/settings").text
    assert "/other" not in page and 'id="notifications"' in page
    assert "ok=" in save(kind="off") and not keys.has(con, notify.ADDRESS)
    con.close()
