"""The daemon client (soulseek.py) against answers recorded from Sockseek 3.0.6 and 3.1.0 (tests/fixtures/sockseek/v3,
v3.1)."""

import json
import threading
import time
from pathlib import Path

import pytest

from echolot.config import Settings
from echolot.services import soulseek

FIXTURES = Path(__file__).parent / "fixtures" / "sockseek"
VERSIONS = {"v3": "3.0.6.0", "v3.1": "3.1.0.0"}  # fixture folder: the daemon's version
versions = pytest.mark.parametrize("version", VERSIONS)


def fixture(name: str, version: str = "v3") -> dict:
    return json.loads((FIXTURES / version / f"{name}.json").read_text())


class Replay(soulseek.Daemon):
    """Answers requests with the recorded responses, by method and path."""

    def __init__(self, answers: dict[tuple[str, str], str], version: str = "v3") -> None:
        super().__init__("http://daemon")
        self.answers, self.sent, self.version = answers, [], version

    def _call(self, method: str, path: str, body: object = None):
        self.sent.append((method, path, body))
        for (m, prefix), name in self.answers.items():
            if m == method and path.startswith(prefix):
                f = fixture(name, self.version)
                if f["status"] == 404:
                    raise soulseek.Lost(path)
                return f["response"]
        raise AssertionError(f"unexpected {method} {path}")


@versions
def test_search_and_results(version: str) -> None:
    answers = {("POST", "/api/jobs/search/tracks"): "search-submit", ("GET", "/api/jobs/"): "search-done"}
    d = Replay(answers, version)
    job = d.search("Scooter", "Aiii Shot The DJ", 5, soulseek.search_settings(desperate=True))
    body = d.sent[0][2]
    assert body["songQuery"] == {"artist": "Scooter", "title": "Aiii Shot The DJ", "length": 5}
    assert body["includeFullResults"] is False
    assert body["options"]["downloadSettings"]["search"]["desperateSearch"] is True
    assert {"path": "Search.FallbackLevel", "value": 3} in body["options"]["downloadSettings"]["operations"]
    detail = d.wait(job, threading.Event(), time.monotonic() + 5)
    assert detail["summary"]["terminalOutcome"] == "Succeeded"
    d.answers = {("GET", "/api/jobs/"): "search-results"}
    found = d.results(job)
    assert [(c.user, c.name, c.ext, c.length, c.rank) for c in found] == [
        ("local", "Scooter - Aiii Shot The DJ", "flac", 5, 0),
        ("local", "Scooter - Aiii Shot The DJ (Club Mix)", "mp3", 5, 1),
    ]
    assert found[0].folders == ("Scooter",) and found[1].bitrate == 320


@versions
def test_download_states(version: str) -> None:
    d = Replay({("POST", "/api/jobs/"): "download-submit"}, version)
    c = soulseek.Candidate("local", "Scooter\\Scooter - Aiii Shot The DJ.flac", 1, 95, 44100, 5, "flac", True, 100, 0)
    job = d.download("search-1", c, "/music/inbox/soulseek/x", soulseek.search_settings())
    assert d.sent[0][2]["files"] == [{"username": "local", "filename": c.path}]
    assert d.sent[0][2]["options"]["outputParentDir"] == "/music/inbox/soulseek/x"
    assert d.sent[0][2]["options"]["downloadSettings"] == soulseek.wire(soulseek.search_settings())
    for name, state, path in [("download-done", "done", "/out/picked/Scooter - Aiii Shot The DJ.flac"),
                              ("download-running", "running", None), ("download-cancelled", "cancelled", None),
                              ("download-failed", "failed", None)]:  # fmt: skip
        d.answers = {("GET", "/api/jobs/"): name}
        t = d.transfer(job)
        assert (t.state, t.path) == (state, path), name
    assert "download failure" in d.transfer(job).reason  # the daemon's own message


def test_settings_in_the_shapes_of_both_versions() -> None:
    """3.1 takes operations on its settings' paths (and refuses a request without them), 3.0 nested patches with
    lists as {"replace": [...]}: both go in one object, each version ignores the other's keys."""
    sent = soulseek.wire(soulseek.search_settings(desperate=True, flac_only=True))
    flac = {"replace": ["flac"]}
    assert sent["search"]["necessaryCond"] == {"strictArtist": False, "lengthTolerance": 3, "formats": flac}
    assert sent["search"]["preferredCond"]["formats"] == flac
    assert sent["preprocess"] == {"removeFt": True}
    assert sent["operations"] == [
        {"path": "Search.NecessaryCond.StrictArtist", "value": False},
        {"path": "Search.NecessaryCond.LengthTolerance", "value": 3},
        {"path": "Search.NecessaryCond.Formats", "value": ["flac"]},
        {"path": "Search.PreferredCond.Formats", "value": ["flac"]},
        {"path": "Search.PreferredCond.MinBitrate", "value": 200},
        {"path": "Search.PreferredCond.MaxBitrate", "value": 2500},
        {"path": "Search.PreferredCond.MaxSampleRate", "value": 48000},
        {"path": "Search.PreferredCond.StrictTitle", "value": True},
        {"path": "Search.PreferredCond.StrictArtist", "value": True},
        {"path": "Search.MaxStaleTime", "value": 90000},
        {"path": "Search.DesperateSearch", "value": True},
        {"path": "Search.FallbackLevel", "value": 3},
        {"path": "Preprocess.RemoveFt", "value": True},
    ]
    plain = soulseek.wire(soulseek.search_settings())["operations"]
    assert {"path": "Search.FallbackLevel", "value": 0} in plain  # not 3.1's own fallbacks (level 2)
    assert {"path": "Search.NecessaryCond.Formats", "value": ["flac"]} not in plain
    assert soulseek.SEARCH["necessaryCond"] == {"strictArtist": False, "lengthTolerance": 3}  # (a copy was changed)


def test_any_length_leaves_the_length_out() -> None:
    """Sockseek reads a length of 0 as 0 s: with the length tolerance only files without a length would be found."""
    d = Replay({("POST", "/api/jobs/search/tracks"): "search-submit"})
    d.search("Scooter", "Aiii Shot The DJ", 0, soulseek.search_settings())
    assert d.sent[0][2]["songQuery"] == {"artist": "Scooter", "title": "Aiii Shot The DJ"}


@versions
def test_a_peer_that_failed_is_tried_last_then_not_at_all(version: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sockseek counts only successes (its fails-to-ignore never applies): Echolot remembers the failures."""
    monkeypatch.setattr(soulseek, "_peers", {})
    d = Replay({("GET", "/api/jobs/"): "search-results"}, version)
    assert [c.rank for c in d.results("search-1")] == [0, 1]
    soulseek.record("local", False)
    assert [c.rank for c in d.results("search-1")] == [0, 1]  # (the only peer: still tried)
    d.answers = {("POST", "/api/jobs/"): "download-submit"}
    c = soulseek.Candidate("local", "Scooter\\Scooter - Aiii Shot The DJ.flac", 1, 95, 44100, 5, "flac", True, 100, 0)
    job = d.download("search-1", c, "/music/inbox/soulseek/x", soulseek.search_settings())
    d.answers = {("GET", "/api/jobs/"): "download-failed"}
    assert d.transfer(job).state == "failed" and soulseek.peer("local") == -2
    d.answers = {("GET", "/api/jobs/"): "search-results"}
    assert d.results("search-1") == []
    d.answers = {("GET", "/api/jobs/"): "download-failed"}
    d.transfer(job)  # looked at again: counted once
    assert soulseek.peer("local") == -2


@versions
def test_unknown_job_is_lost(version: str) -> None:
    d = Replay({("GET", "/api/jobs/"): "job-unknown"}, version)
    with pytest.raises(soulseek.Lost):
        d.transfer("gone")
    d._submitted["new"] = time.monotonic()  # just started: not registered yet, not lost
    assert d.transfer("new").state == "running"


@versions
def test_status(version: str) -> None:
    answers = {("GET", "/api/server/info"): "server-info", ("GET", "/api/server/status"): "server-status"}
    s = Replay(answers, version).status()
    assert s["version"] == VERSIONS[version] and s["ready"] is False  # the mock daemon logs in nowhere


def test_unreachable_daemon() -> None:
    with pytest.raises(soulseek.DaemonError, match="not reachable"):
        soulseek.Daemon("http://127.0.0.1:9", timeout=2).status()


def test_login_file(tmp_path: Path) -> None:
    soulseek.write_conf(tmp_path / "d", "me", "pw with spaces")
    f = tmp_path / "d" / "daemon.conf"
    assert "user = me\npass = pw with spaces\n" in f.read_text()
    assert oct(f.stat().st_mode & 0o777) == "0o600"


def test_a_new_installation_gets_an_account_of_its_own(bare_settings: Settings) -> None:
    """At the first start the daemon gets a random name and password, once, and never over one set by hand."""
    from echolot import db
    from echolot.settings import options, vault

    secrets, folder = vault.Vault.from_env(bare_settings.data_dir, {}), bare_settings.daemon_dir
    con = db.connect(bare_settings.db_path)
    try:
        name = soulseek.first_account(con, secrets, folder)
        assert name and options.get(con, options.Soulseek).user == name
        password = secrets.get(con, "soulseek.password")
        assert f"user = {name}\npass = {password}\n" in (folder / "daemon.conf").read_text()
        assert soulseek.first_account(con, secrets, folder) == ""  # once
        options.update(con, options.Soulseek, user="")
        assert soulseek.first_account(con, secrets, folder) == ""  # a login file is there: set by hand
        (folder / "daemon.conf").unlink()
        options.update(con, options.Soulseek, backend="slskd")
        assert soulseek.first_account(con, secrets, folder) == ""  # slskd brings its own
        assert soulseek.first_account(con, secrets, None) == ""
    finally:
        con.close()


def test_real_result_shape() -> None:
    """Real peers: an empty extension, length and bitrate only as attributes (or not at all)."""
    item = {"username": "u", "filename": "d:\\music\\Scooter\\07 - Hyper Hyper.flac", "size": 36072568,
            "peer": {"hasFreeUploadSlot": True, "uploadSpeed": 2570908}, "extension": "",
            "attributes": [{"type": "Length", "value": 221}, {"type": "BitRate", "value": 0}]}  # fmt: skip
    d = Replay({})
    d._call = lambda method, path, body=None: {"items": [item, {**item, "attributes": []}]}
    first, second = d.results("job")
    assert (first.ext, first.length, first.name, first.folders[-1]) == ("flac", 221, "07 - Hyper Hyper", "Scooter")
    assert (second.length, second.bitrate) == (0, 0)
