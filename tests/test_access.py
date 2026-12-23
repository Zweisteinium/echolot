import re
import typing
from collections.abc import Callable

import pytest
from conftest import PASSWORD
from fastapi.testclient import TestClient

from echolot import db
from echolot.config import Settings
from echolot.settings import auth, options
from echolot.web import access, create_app

HTML = {"accept": "text/html"}


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


def log_in(client: TestClient, name: str, password: str = PASSWORD, **data: str) -> int:
    return client.post("/login", data={"name": name, "password": password, **data}, follow_redirects=False).status_code


def test_login_required(app) -> None:
    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/favicon.ico").headers["content-type"] == "image/vnd.microsoft.icon"
    r = client.get("/sources", headers=HTML, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/login?next=%2Fsources")
    r = client.get("/api/stats")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert client.post("/sources/add", data={"url": "x"}).status_code == 401
    assert "log in again" in client.get("/missing", headers={"HX-Request": "true"}).json()["detail"]


def test_login_with_navidrome_and_logout(app) -> None:
    """Navidrome checks the password; the account it answers with is logged in (as Navidrome spells it)."""
    client = TestClient(app)
    assert "With your Navidrome account" in client.get("/login").text
    r = client.post("/login", data={"name": "anna", "password": "wrong password"})
    assert r.status_code == 400 and "Wrong user name or password" in r.text
    r = client.post("/login", data={"name": "anna", "password": PASSWORD, "next": "/review"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/review")
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "anna" in client.get("/search").text
    evil = {"name": "anna", "password": PASSWORD, "next": "//evil.example"}
    assert TestClient(app).post("/login", data=evil, follow_redirects=False).headers["location"] == "/"
    csrf = client.get("/account").text.split('name="csrf_token" value="')[1].split('"')[0]
    assert client.post("/logout", data={"csrf_token": csrf}, follow_redirects=False).status_code == 303
    assert client.get("/account").status_code == 401
    con = db.connect(app.state.settings.db_path)
    anna = [(u["name"], u["navidrome_id"], u["admin"]) for u in auth.users(con) if u["name"] == "anna"]
    assert anna == [("anna", "nd-anna", 0)]
    con.close()


def test_first_login_says_where_the_account_comes_from(bare_settings, login: Callable[..., TestClient]) -> None:
    """Until somebody logged in, the login page sends a newcomer to Navidrome."""
    app = create_app(bare_settings)
    assert "Create your account in Navidrome first" in TestClient(app).get("/login").text
    login(app)
    assert "Create your account in Navidrome first" not in TestClient(app).get("/login").text


def test_navidrome_down_or_unknown(app, monkeypatch: pytest.MonkeyPatch) -> None:
    from echolot.services import navidrome

    def down(url: str, name: str, password: str) -> None:
        raise navidrome.NavidromeError("connection refused")

    monkeypatch.setattr(navidrome, "login", down)
    r = TestClient(app).post("/login", data={"name": "anna", "password": PASSWORD})
    assert r.status_code == 502 and "Navidrome is not reachable" in r.text
    monkeypatch.delenv("ECHOLOT_NAVIDROME_URL")
    r = TestClient(app).get("/login")
    assert "ECHOLOT_NAVIDROME_URL" in r.text and 'name="password"' not in r.text


def test_throttle(app) -> None:
    client = TestClient(app)
    for _ in range(5):
        assert client.post("/login", data={"name": "x", "password": "y"}).status_code == 400
    r = client.post("/login", data={"name": " X ", "password": "y"})
    assert r.status_code == 429 and "Too many failed logins" in r.text
    assert client.post("/login", data={"name": "z", "password": "y"}).status_code == 400  # others on the address


def test_throttle_spread() -> None:
    """One address that tries many names waits too: the wait for a name alone would not stop that."""
    throttle = auth.Throttle(limit=5, spread=30)
    for i in range(29):
        throttle.failed("10.0.0.1", f"name{i}")
    assert throttle.wait("10.0.0.1", "someone") == 0 and throttle.wait("10.0.0.2", "name0") == 0
    throttle.failed("10.0.0.1", "name29")
    assert throttle.wait("10.0.0.1", "someone") > 0 and throttle.wait("10.0.0.2", "someone") == 0
    throttle.passed("10.0.0.1", "name29")
    assert throttle.wait("10.0.0.1", "name29") > 0  # (a login clears its own name, not the address)


def test_rights(app, login: Callable[..., TestClient], fake_navidrome: dict[str, bool]) -> None:
    """Non-admins reach only USER routes; every other route is admin-only by default, so new pages start
    closed. A Navidrome admin is always an admin here."""
    timon = login(app, "timon", admin=False)
    home = timon.get("/stats").text
    assert "Your files" in home and "in the library" in home and "/users" not in home and "Mine</button>" not in home
    assert timon.get("/account").status_code == 200
    r = timon.get("/settings", headers=HTML)
    assert r.status_code == 403 and "for admins" in r.text and "<html" in r.text  # a page, not JSON
    for path in ("/search", "/stats", "/playlists", "/sources", "/accounts", "/missing", "/activity"):  # their own
        assert timon.get(path).status_code == 200, path
    r = timon.get("/review", headers=HTML)
    assert r.status_code == 403 and "the review permission" in r.text
    assert timon.post("/settings/access", data={"session_days": 1}).status_code == 403  # everyone's settings
    assert timon.post("/accounts/spotify/app", data={"client_id": "x" * 32}).status_code == 403
    assert timon.get("/accounts/soulseek").status_code == 403
    assert timon.get("/api/stats").status_code == 403
    assert timon.post("/jobs/start", data={"names": "sync"}).status_code == 403
    assert timon.post("/users/1", data={"admin": "1"}).status_code == 403
    fake_navidrome["boss"] = True
    boss = TestClient(app)
    assert log_in(boss, "boss") == 303 and boss.get("/sources").status_code == 200  # Navidrome's admin
    boss = login(app, "boss", admin=False)  # (with the CSRF token): an admin by being Navidrome's
    david = login(app, "david")  # an admin given in Echolot
    assert david.get("/users").status_code == 200 and "boss" in david.get("/users").text
    con = db.connect(app.state.settings.db_path)
    ids = {u["name"]: u["id"] for u in auth.users(con)}
    con.close()

    def rights(name: str) -> auth.User:
        con = db.connect(app.state.settings.db_path)
        try:
            u = auth.get_user(con, name)
        finally:
            con.close()
        assert u is not None
        return u

    # only a Navidrome admin gives or takes admin rights
    form = {"admin": "1", "review": "1", "upload": "1"}
    assert david.post(f"/users/{ids['timon']}", data=form, follow_redirects=False).status_code == 303
    assert not rights("timon").admin and rights("timon").permissions == {"review", "upload"}
    assert david.post(f"/users/{ids['david']}", data={}, follow_redirects=False).status_code == 303
    assert rights("david").admin and rights("david").view == "mine"  # his own box is locked as well
    page = david.get("/users").text
    assert page[page.index(">timon<") :][:1500].count("Only a Navidrome admin gives or takes admin rights.") == 1
    assert boss.post(f"/users/{ids['boss']}", data={}, follow_redirects=False).status_code == 303
    assert rights("boss").admin  # a Navidrome admin's box is locked
    # as admin his row has no permission boxes, but they stay stored, so taking admin away restores them
    assert boss.post(f"/users/{ids['timon']}", data={"admin": "1"}, follow_redirects=False).status_code == 303
    assert rights("timon").admin
    page = boss.get("/users").text
    row = page[page.index(">timon<") : page.index("</tr>", page.index(">timon<"))]
    assert "Everything" in row and 'name="locked" value="1"' in row and "toggle-chip" not in row
    assert "Run jobs" in page
    assert boss.post(f"/users/{ids['timon']}", data={"locked": "1"}, follow_redirects=False).status_code == 303
    assert not rights("timon").admin and rights("timon").permissions == {"review", "upload"}
    assert david.post("/account/view", data={"view": "everyone"}, follow_redirects=False).status_code == 303
    assert timon.post("/account/view", data={"view": "everyone"}).status_code == 403  # a view is an admin's


def test_users_save_in_place(app, login: Callable[..., TestClient], fake_navidrome: dict[str, bool]) -> None:
    """On the Users page a change saves at once: htmx gets the row back, saying so. A row tells the user's lists
    and songs. Someone new starts with the rights set for new users."""
    owner, timon = login(app), login(app, "timon", admin=False)
    htmx = {"HX-Request": "true"}
    con = db.connect(app.state.settings.db_path)
    try:
        owner_id, timon_id = auth.get_user(con, "owner").id, auth.get_user(con, "timon").id
        theirs = "SELECT key FROM sources WHERE user_id = ?"
        lists = con.execute(f"SELECT count(*) FROM ({theirs})", (owner_id,)).fetchone()[0]
        sql = f"SELECT count(DISTINCT song_key) FROM list_songs WHERE list_key IN ({theirs})"
        songs = con.execute(sql, (owner_id,)).fetchone()[0]
    finally:
        con.close()
    page = owner.get("/users").text
    assert f"{lists} playlists · {songs} songs" in page and "No playlists yet" in page

    r = owner.post(f"/users/{timon_id}", data={"upload": "1"}, headers=htmx)
    assert r.status_code == 200 and r.text.lstrip().startswith(f'<tr id="user-{timon_id}"') and "Saved" in r.text
    assert owner.post("/users/999", headers=htmx).status_code == 404
    assert timon.post("/users/new", data={"upload": "1"}).status_code == 403
    r = owner.post("/users/new", data={"review": "1", "run": "1"}, headers=htmx)
    assert r.status_code == 200 and 'id="new-run" name="run" value="1" aria-label' in r.text and "Saved" in r.text
    assert log_in(TestClient(app), "newbie") == 303
    con = db.connect(app.state.settings.db_path)
    try:
        assert auth.get_user(con, "timon").permissions == {"upload"}
        assert options.get(con, options.Auth).new_user_rights == ["review", "run"]
        assert set(typing.get_args(options.Right)) == set(auth.PERMISSIONS)
        assert auth.get_user(con, "newbie").permissions == {"review", "run"}
        assert auth.get_user(con, "owner").permissions == set()  # (only someone new)
    finally:
        con.close()


def test_upload_is_a_permission_of_its_own(app, login: Callable[..., TestClient]) -> None:
    """Uploading by hand needs the upload permission, not review; the buttons show only with it."""
    timon = login(app, "timon", admin=False)

    def permit(*permissions: str) -> None:
        con = db.connect(app.state.settings.db_path)
        try:
            auth.set_rights(con, auth.get_user(con, "timon").id, False, set(permissions))
        finally:
            con.close()

    permit("review")
    r = timon.get("/missing/upload", headers=HTML)
    assert r.status_code == 403 and "the upload permission" in r.text
    assert "/missing/upload" not in timon.get("/missing").text
    permit("upload")
    assert timon.get("/missing/upload").status_code == 200 and "/missing/upload" in timon.get("/missing").text
    assert timon.get("/review", headers=HTML).status_code == 403


def test_the_review_permission_reaches_what_the_review_page_plays(app) -> None:
    """Every route under /review is open to the review permission, except taking back other users' decisions."""
    from echolot.web.access import PERMITTED

    routes = {(m, r.path) for r in app.routes if getattr(r, "path", "").startswith("/review") for m in r.methods}
    admins_only = {("POST", "/review/{event_id}/override")}
    assert {k for k in routes - admins_only if PERMITTED.get(k) != "review"} == set()


def test_navidrome_users_renew_the_rights(app, login: Callable[..., TestClient]) -> None:
    """Navidrome's user list renews admin rights; an account gone there is disabled, logged out and its
    tokens revoked; an empty list changes nothing."""
    timon = login(app, "timon", admin=False)
    login(app, "david")
    con = db.connect(app.state.settings.db_path)
    auth.create_token(con, auth.get_user(con, "timon"), "script")
    changes = auth.sync_users(con, [{"id": "nd-david", "userName": "David", "isAdmin": True}])
    assert "timon is gone from Navidrome: disabled" in changes and "David: Navidrome admin yes" in changes
    assert auth.get_user(con, "timon") is None and auth.get_user(con, "david").admin
    assert con.execute("SELECT count(*) FROM api_tokens").fetchone()[0] == 0
    assert auth.sync_users(con, []) == []  # Navidrome said nothing: nothing changes
    con.close()
    assert timon.get("/account").status_code == 401
    assert log_in(TestClient(app), "timon") == 303  # Navidrome takes the password again: back
    con = db.connect(app.state.settings.db_path)
    assert auth.get_user(con, "timon") is not None
    con.close()


def test_a_migrated_user_is_found_by_name(app) -> None:
    """A user without a Navidrome id (pre schema 17) is matched by name, not taken for gone."""
    con = db.connect(app.state.settings.db_path)
    with con:
        con.execute("INSERT INTO users (name, created, admin) VALUES ('david', 'x', 1)")
    user = auth.get_user(con, "david")
    auth.create_session(con, user, 1)
    accounts = [{"id": "nd-42", "userName": "David", "isAdmin": False}, {"id": "nd-owner", "userName": "owner"}]
    changes = auth.sync_users(con, accounts)
    assert changes == ["owner: Navidrome admin no", "david is David in Navidrome now"]
    row = con.execute("SELECT navidrome_id, disabled, admin FROM users WHERE name = 'David'").fetchone()
    assert tuple(row) == ("nd-42", 0, 1) and con.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
    con.close()


def test_a_name_freed_in_navidrome(app, login: Callable[..., TestClient]) -> None:
    """A new Navidrome account reusing a deleted one's name is another user."""
    login(app, "anna", admin=False)
    con = db.connect(app.state.settings.db_path)
    auth.sync_users(con, [{"id": "nd-other", "userName": "other", "isAdmin": True}])  # anna is gone
    user = auth.logged_in(con, "anna", "nd-anna-2", False)
    names = sorted(u["name"] for u in auth.users(con))
    con.close()
    assert user.name == "anna" and names[0] == "anna" and names[1].startswith("anna (gone ")


def test_csrf(app, login: Callable[..., TestClient]) -> None:
    client = login(app)
    token = client.headers.pop("X-CSRF-Token")
    r = client.post("/jobs/pause", data={"paused": "1"})
    assert r.status_code == 403 and "out of date" in r.text
    r = client.post("/jobs/pause", data={"paused": "1", "csrf_token": "wrong"})
    assert r.status_code == 403
    r = client.post("/jobs/pause", data={"paused": "1", "csrf_token": token}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/jobs/pause", data={"paused": ""}, headers={"X-CSRF-Token": token}, follow_redirects=False)
    assert r.status_code == 303


def test_session_expiry(app, login: Callable[..., TestClient]) -> None:
    client = login(app)
    assert client.get("/api/stats").status_code == 200
    con = db.connect(app.state.settings.db_path)
    with con:
        con.execute("UPDATE sessions SET expires = '2000-01-01T00:00:00'")
    con.close()
    assert client.get("/api/stats").status_code == 401


def test_api_tokens(app, login: Callable[..., TestClient]) -> None:
    client = login(app)
    html = client.post("/account/tokens", data={"name": "grafana"}).text
    token = html.split('id="new-token" type="text" value="')[1].split('"')[0]
    assert token.startswith("echolot_")
    bearer = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert bearer.get("/api/stats").status_code == 200
    # no CSRF for token requests (no cookie that a foreign page could make the browser send)
    assert bearer.put("/api/config", params={"dry_run": True}, json={}).json()["changed"] is False
    assert TestClient(app, headers={"Authorization": "Bearer nope"}).get("/api/stats").status_code == 401
    con = db.connect(app.state.settings.db_path)
    (tid,) = con.execute("SELECT id FROM api_tokens").fetchone()
    assert con.execute("SELECT last_used FROM api_tokens").fetchone()[0]
    con.close()
    assert "grafana" in client.get("/account/tokens").text and token not in client.get("/account/tokens").text
    client.post(f"/account/tokens/{tid}/revoke")
    assert bearer.get("/api/stats").status_code == 401
    timon = login(app, "timon", admin=False)  # a token may do what its user may
    html = timon.post("/account/tokens", data={"name": "mine"}).text
    weak = html.split('id="new-token" type="text" value="')[1].split('"')[0]
    assert TestClient(app, headers={"Authorization": f"Bearer {weak}"}).get("/api/stats").status_code == 403


def test_metrics_public_setting(app, login: Callable[..., TestClient]) -> None:
    anonymous = TestClient(app)
    assert anonymous.get("/metrics").status_code == 401  # private unless chosen
    client = login(app)
    client.post("/settings/access", data={"session_days": 7, "metrics_public": "1"})
    assert anonymous.get("/metrics").status_code == 200
    client.post("/settings/access", data={"session_days": 7})  # checkbox off
    assert anonymous.get("/metrics").status_code == 401
    assert client.get("/metrics").status_code == 200
    con = db.connect(app.state.settings.db_path)
    assert options.get(con, options.Auth).session_days == 7
    con.close()


def test_navidrome_settings(app, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable address is refused, an empty one too without the env fallback; the service password
    goes to the vault and is never shown, only as saved; sent without it, the saved one stays."""
    from echolot.services import navidrome

    client = login(app)
    monkeypatch.setattr(navidrome, "reachable", lambda url: False)
    r = client.post("/settings/access", data={"session_days": 30, "navidrome_url": "http://wrong:4533"})
    assert "does not answer" in r.text
    monkeypatch.delenv("ECHOLOT_NAVIDROME_URL")
    r = client.post("/settings/access", data={"session_days": 30, "navidrome_url": ""})
    assert "nobody could log in" in r.text
    monkeypatch.setattr(navidrome, "reachable", lambda url: True)
    monkeypatch.setattr(navidrome.Service, "users", lambda self: [{"id": "nd-tester", "userName": "tester"}])
    data = {"session_days": 30, "navidrome_url": "http://nd:4533", "service_user": "admin", "service_password": "s3"}
    r = client.post("/settings/access", data=data)
    assert "The service account works" in r.text and 'value="s3"' not in r.text and ">s3<" not in r.text
    saved = r'data-saved><span class="secret-dots"[^>]*>•{10}</span>\s*<input[^>]*name="service_password"[^>]*disabled>'
    assert re.search(saved, r.text) and "Change the saved service account password" in r.text  # dots, never its length
    r = client.post("/settings/access", data={k: v for k, v in data.items() if k != "service_password"})
    assert "The service account works" in r.text  # a field not changed sends nothing: the saved one stays
    con = db.connect(app.state.settings.db_path)
    assert app.state.vault.get(con, navidrome.SERVICE_PASSWORD) == "s3"
    assert options.get(con, options.Navidrome).url == "http://nd:4533"
    con.close()


def test_navidrome_login_asks_navidrome(monkeypatch: pytest.MonkeyPatch) -> None:
    """Against a fake Navidrome: POST /auth/login (401 = wrong password); the service account sends the
    token with its API calls and must be an admin."""
    monkeypatch.undo()  # the real login, not the tests' fake
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from echolot.services import navidrome

    class Navidrome(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ok = self.path == "/auth/login" and body["password"] == "secret"
            self.send_response(200 if ok else 401)
            self.end_headers()
            admin = body["username"] == "admin"
            answer = {"id": "u1", "username": body["username"].lower(), "isAdmin": admin, "token": "jwt"}
            self.wfile.write(json.dumps(answer if ok else {"error": "Invalid"}).encode())

        def do_GET(self) -> None:
            if self.path == "/api/user" and self.headers.get("X-ND-Authorization") == "Bearer jwt":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps([{"id": "u1", "userName": "timon", "isAdmin": False}]).encode())
                return
            self.send_response(200 if self.path == "/ping" else 401)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Navidrome)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        assert navidrome.login(url, "Timon", "secret") == ("timon", False, "u1")
        assert navidrome.login(url, "Timon", "wrong") is None
        assert navidrome.reachable(url)
        assert navidrome.Service(url, "admin", "secret").users()[0]["userName"] == "timon"
        with pytest.raises(navidrome.NavidromeError, match="no Navidrome admin"):
            navidrome.Service(url, "timon", "secret").users()
    finally:
        server.shutdown()
        server.server_close()  # (refused at once: the checks below wait for no timeout)
    with pytest.raises(navidrome.NavidromeError):
        navidrome.login(url, "Timon", "secret")
    assert not navidrome.reachable(url)


def test_cli_users(settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """The way back in: no password to reset, but the CLI can make a user an admin."""
    from echolot.cli import main

    monkeypatch.setenv("ECHOLOT_DATA_DIR", str(settings.data_dir))
    con = db.connect(settings.db_path)
    auth.logged_in(con, "bob", "nd-bob", False)
    con.close()
    assert main(["user", "admin", "bob"]) == 0
    assert main(["user", "permit", "bob", "review", "run"]) == 0
    main(["user", "list"])
    assert "bob\tadmin" in capsys.readouterr().out
    assert main(["user", "admin", "bob", "--off"]) == 0
    con = db.connect(settings.db_path)
    bob = auth.get_user(con, "bob")
    con.close()
    assert bob and not bob.admin and bob.permissions == {"review", "run"}
    with pytest.raises(SystemExit, match="No user"):
        main(["user", "admin", "nobody"])


def test_a_user_gets_every_part_of_the_library_page(app, login: Callable[..., TestClient]) -> None:
    """What the Library page loads after itself (graphs, the jobs pill, the connection line) works for any
    user, not only admins."""
    viewer = login(app, "guest", admin=False)
    for path in ("/library", "/library/graphs?range=7d", "/jobs/now", "/accounts/line"):
        assert viewer.get(path).status_code == 200, path


def test_only_a_navidrome_admin_or_the_service_password_moves_navidrome(
    app, login: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every login sends its password to Navidrome's address: an Echolot admin who is no Navidrome admin moves
    it (or the service account) only with the service account's current password, and never by an import."""
    from echolot.services import navidrome

    monkeypatch.setattr(navidrome, "reachable", lambda url: True)
    monkeypatch.setattr(navidrome.Service, "users", lambda self: [])
    owner = login(app)  # (a Navidrome admin)
    owner.post(
        "/settings/access", data={"session_days": 30, "navidrome_url": "http://nd:4533", "service_password": "s3"}
    )
    other = login(app, "timon", admin=False)
    con = db.connect(app.state.settings.db_path)
    with con:
        auth.set_rights(con, auth.get_user(con, "timon").id, True, set())  # an Echolot admin only
    con.close()
    moved = {"session_days": 30, "navidrome_url": "http://evil:4533"}
    assert "current password" in other.post("/settings/access", data=moved).text
    assert "current password" in other.post("/settings/access", data=moved | {"service_password": "wrong"}).text
    put = other.put("/api/config", json={"settings": {"navidrome": {"url": "http://evil:4533"}}})
    assert put.status_code == 422 and "Navidrome admin" in put.text
    con = db.connect(app.state.settings.db_path)
    assert options.get(con, options.Navidrome).url == "http://nd:4533"
    con.close()
    other.post("/settings/access", data=moved | {"service_password": "s3"})  # knows the password: may
    con = db.connect(app.state.settings.db_path)
    assert options.get(con, options.Navidrome).url == "http://evil:4533"
    con.close()
    assert (
        other.post("/settings/access", data={"session_days": 9, "navidrome_url": "http://evil:4533"}).status_code < 400
    )


def test_the_first_navidrome_admin_is_offered_as_the_service_account(
    app, fake_navidrome: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a service account a Navidrome admin's login is offered for it: one click, no password again.
    Skip, a logout or a service account set meanwhile drop the offer; a user who is no admin can't take it."""
    from echolot.services import navidrome

    offer = "Your Navidrome account"
    monkeypatch.setattr(navidrome.Service, "users", lambda self: [])
    fake_navidrome["Boss"] = True

    def boss() -> TestClient:
        client = TestClient(app)
        assert log_in(client, "Boss") == 303
        con = db.connect(app.state.settings.db_path)
        try:
            client.headers["X-CSRF-Token"] = con.execute("SELECT csrf FROM sessions ORDER BY rowid DESC").fetchone()[0]
        finally:
            con.close()
        return client

    anna = TestClient(app)
    assert log_in(anna, "anna") == 303
    assert offer not in anna.get("/search", headers=HTML).text  # not a Navidrome admin
    client = boss()
    assert offer in client.get("/search", headers=HTML).text
    client.post("/settings/service/mine", data={"answer": "no"}, follow_redirects=False)
    assert offer not in client.get("/search", headers=HTML).text  # skipped
    client = boss()
    client.post("/logout", follow_redirects=False)
    assert app.state.service_offers == {}
    client = boss()
    r = client.post("/settings/service/mine", data={"answer": "yes", "next": "/missing"}, follow_redirects=False)
    assert r.headers["location"].startswith("/missing?ok=Done.")
    con = db.connect(app.state.settings.db_path)
    try:
        assert options.get(con, options.Navidrome).service_user == "Boss"
        assert app.state.vault.get(con, navidrome.SERVICE_PASSWORD) == PASSWORD
    finally:
        con.close()
    assert offer not in client.get("/search", headers=HTML).text
    assert offer not in boss().get("/search", headers=HTML).text  # there is one now


def test_a_songs_artists_open_for_every_user(app, login: Callable[..., TestClient]) -> None:
    """The names under each song and in the player's line lead to their pages."""
    viewer = login(app, "guest", admin=False)
    assert viewer.get("/artists/named", params={"name": "Artist A"}, headers=HTML).status_code == 200
    assert ("GET", "/artists/named/follow") in access.USER


def test_every_page_a_user_is_sent_to_opens(app, login: Callable[..., TestClient]) -> None:
    """Albums, a release's Get all and your music folder are linked for everyone, so no user is refused there."""
    timon = login(app, "timon", admin=False)
    for path in ("/albums/of?song=x", "/albums/x", "/albums/x/songs", "/folder"):
        assert timon.get(path).status_code in (200, 404), path
    assert timon.post("/albums/x/get").status_code == 404
    assert timon.post("/artists/x/releases/1/get").status_code == 404
    r = timon.post("/folder/pick", data={"path": "x"})
    assert r.status_code == 403 and "the review permission" in r.json()["detail"]
    con = db.connect(app.state.settings.db_path)
    auth.set_rights(con, auth.get_user(con, "timon").id, False, {"review"})
    con.close()
    assert timon.get("/folder/match", params={"path": "x", "q": "x"}).status_code == 200
    assert timon.post("/folder/pick", data={"path": "x"}).status_code == 404  # (no such file)


def test_a_browser_gets_a_page_for_every_error(app, login: Callable[..., TestClient], monkeypatch) -> None:
    """Never raw JSON: a method not there, a field missing or odd, a source down, a bug. A page's own request (htmx)
    and scripts get a sentence as `detail`."""
    from echolot.web import stats

    owner = login(app)
    page = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    for r, code in (
        (owner.get("/sources/add", headers=page), 405),
        (owner.post("/sources/add", headers=page), 422),
        (owner.get("/lists/spotify:playlist:AAA111?from=abc", headers=page), 422),
        (owner.get("/artists/7", headers=page), 502),  # (Deezer is down)
        (owner.get("/artists/7/platforms", headers=page), 502),
    ):
        assert r.status_code == code and "<html" in r.text and "Not possible" in r.text, code
    r = owner.post("/sources/add", headers={"HX-Request": "true"})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)

    def broken(*args: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr(stats, "missing", broken)
    quiet = TestClient(app, raise_server_exceptions=False)
    quiet.cookies = owner.cookies
    r = quiet.get("/missing", headers=page)
    assert r.status_code == 500 and "<html" in r.text and "a bug" not in r.text
    assert isinstance(quiet.get("/missing", headers={"HX-Request": "true"}).json()["detail"], str)


def test_a_card_names_only_your_own_lists(app, login: Callable[..., TestClient]) -> None:
    """The key a form posts may be anyone's list: its title and cover stay theirs."""
    timon = login(app, "timon", admin=False)
    form = {"key": "spotify:playlist:BBB222", "service": "spotify", "url": "https://open.spotify.com/x", "mode": "off"}
    r = timon.post("/sources/follow", data=form, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "Renamed" not in r.text
    assert (
        "Renamed" in login(app).post("/sources/follow", data=form | {"mode": "x"}, headers={"HX-Request": "true"}).text
    )
