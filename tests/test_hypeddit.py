"""Hypeddit free downloads: reading a gate, unlocking it (no steps performed), and fetching the file
(services/hypeddit). The gate's download request returns the file regardless of the follow or repost it asks for;
a Spotify step it checks unless the page has a Skip link for it, and an email gate needs an address."""

import io
import json
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from echolot.services import hypeddit

URL = "https://hypeddit.com/artist/tune"


def gate_page(steps: str = "dw,sc", body: str = "") -> str:
    return (
        '<html><head><meta name="csrf-token" content="CSRF">'
        "<title>Tune by Artist | Free Download on Hypeddit</title></head><body>"
        f'<input id="steps_select" value="{steps}">'
        '<input id="current_download_file_listner" value="fileX">'
        '<input id="fan_gate_id" value="123"><input id="wrndk" value="w"><input id="nwSteps" value="sc">'
        '<input id="is_skippable" value="0"><input id="duration" value="200000"><input id="gvf" value="0">'
        f'<script>var j = {{"externID":"ext123"}};</script>{body}</body></html>'
    )


class FakeResp(io.BytesIO):
    def __enter__(self) -> "FakeResp":
        return self

    def __exit__(self, *a: object) -> None:
        self.close()


class FakeOpener:
    def __init__(self, page: str, answers: dict[str, dict]) -> None:
        self.page, self.answers, self.posted, self.sent = page, answers, [], []

    def open(self, req: object, timeout: int = 30) -> FakeResp:
        url = req if isinstance(req, str) else req.full_url  # type: ignore[union-attr]
        if url == URL:
            return FakeResp(self.page.encode())
        path = url.removeprefix(hypeddit.BASE)
        self.posted.append(path)
        self.sent.append(parse_qsl(req.data.decode()))  # type: ignore[union-attr]
        return FakeResp(json.dumps(self.answers[path]).encode())


def wire(monkeypatch: pytest.MonkeyPatch, page: str, answers: dict[str, dict]) -> FakeOpener:
    opener = FakeOpener(page, answers)
    monkeypatch.setattr(hypeddit, "_opener", lambda: opener)
    return opener


def test_unlock_gets_the_file_without_doing_the_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "/gate/download/ul": {
            "download_status": "True",
            "URL": "https://s3/f?sig=1",
            "name": "Artist - Tune",
            "ext": "wav",
            "size": 1234,
            "type": "audio/wav",
        }
    }
    opener = wire(monkeypatch, gate_page("dw,sc"), answers)
    gate = hypeddit.read(URL)
    assert gate.steps == ["sc"] and not gate.email and gate.file_id == "fileX"
    file = hypeddit.unlock(gate)
    assert (file.url, file.ext, file.size) == ("https://s3/f?sig=1", "wav", 1234)
    assert opener.posted == ["/gate/download/ul"]  # no step was performed or checked


def test_an_email_gate_needs_an_address(monkeypatch: pytest.MonkeyPatch) -> None:
    wire(monkeypatch, gate_page("dw,email,sc"), {})
    gate = hypeddit.read(URL)
    assert gate.email
    with pytest.raises(hypeddit.GateError, match="wants an email"):
        hypeddit.unlock(gate)


def test_an_email_gate_verifies_then_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "/verifyEmailAddress": {"status": "T", "attempts": "notover"},
        "/gate/download/ul": {"download_status": "True", "URL": "https://s3/f", "ext": "wav", "size": 9},
    }
    opener = wire(monkeypatch, gate_page("dw,email,sc"), answers)
    hypeddit.unlock(hypeddit.read(URL), "you@example.com")
    assert opener.posted == ["/verifyEmailAddress", "/gate/download/ul"]  # email registered first


def test_a_store_gate_gives_no_file(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = {"download_status": False, "URL": "", "social_currency": 0}  # (a real one)
    wire(monkeypatch, gate_page("dw,sc"), {"/gate/download/ul": answer})
    with pytest.raises(hypeddit.NoFile, match="a store gate"):
        hypeddit.unlock(hypeddit.read(URL))


SKIP_SP = '<p>Don\'t have Spotify? <a href="javascript:void(0)" id="skipper" data-step="sp" class="link">Skip</a></p>'
NEXT_SC = '<button type="button" data-step="sc" id="skipper_sc_next" class="hype-btn button-next hide ">Next</button>'
SKIP_EMAIL = '<a href="javascript:void(0)" id="skipper_email" data-step="email">Skip</a>'


def test_a_spotify_step_with_a_skip_link_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hypeddit checks a Spotify step: the request says it was skipped, as the page's Skip link does. A hidden
    Next button skips nothing, and the email step is done, not skipped."""
    answer = {"download_status": "True", "URL": "https://s3/f", "ext": "mp3", "size": 9}
    answers = {"/verifyEmailAddress": {"status": "T"}, "/gate/download/ul": answer}
    opener = wire(monkeypatch, gate_page("dw,email,sc,sp", SKIP_SP + NEXT_SC + SKIP_EMAIL), answers)
    gate = hypeddit.read(URL)
    assert gate.skips == ["sp"]
    assert hypeddit.unlock(gate, "you@example.com").ext == "mp3"
    sent = opener.sent[-1]
    assert [v for k, v in sent if k == "skip_gate_steps[]"] == ["sp"] and ("is_skippable", "1") in sent


def test_a_spotify_step_without_a_skip_link_gives_no_file(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = {"download_status": False, "social_currency": 0}  # (a real one)
    opener = wire(monkeypatch, gate_page("dw,sc,sp,ig"), {"/gate/download/ul": answer})
    gate = hypeddit.read(URL)
    with pytest.raises(hypeddit.NoFile, match="Spotify step"):
        hypeddit.unlock(gate)
    assert gate.skips == [] and ("is_skippable", "0") in opener.sent[-1]


def test_a_link_gate_leads_to_its_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real answer: the download is the artist's Bandcamp page, not a file."""
    page = "http://odymel.bandcamp.com/track/odymel-thank-you-rework"
    answer = {"download_status": True, "URL": "", "custom_redirection_url": page}
    wire(monkeypatch, gate_page("dw,sc"), {"/gate/download/ul": answer})
    with pytest.raises(hypeddit.Elsewhere) as e:
        hypeddit.unlock(hypeddit.read(URL))
    assert str(e.value) == page.replace("http://", "https://")


def test_fetch_writes_the_file_and_checks_its_size(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(hypeddit.urllib.request, "urlopen", lambda req, timeout=60: FakeResp(b"x" * 20))
    file = hypeddit.File("https://s3/f", "Artist - Tune", "wav", 20, "audio/wav")
    got = hypeddit.fetch(file, tmp_path / "dl")
    assert got.read_bytes() == b"x" * 20 and got.name == "Artist - Tune.wav"

    short = hypeddit.File("https://s3/f", "Artist - Tune", "wav", 99, "audio/wav")
    with pytest.raises(hypeddit.GateError, match="of 99 bytes"):
        hypeddit.fetch(short, tmp_path / "dl2")  # a truncated download is rejected


def test_a_broken_answer_fails_only_the_gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    opener = wire(monkeypatch, gate_page("dw,sc"), {"/gate/download/ul": ["not", "a", "dict"]})  # type: ignore[dict-item]
    gate = hypeddit.read(URL)
    with pytest.raises(hypeddit.GateError, match="no answer"):
        hypeddit.unlock(gate)

    def reset(req: object, timeout: int = 30) -> None:
        raise ConnectionResetError("reset")

    monkeypatch.setattr(opener, "open", reset)
    with pytest.raises(hypeddit.GateError, match="reset"):
        hypeddit.unlock(gate)
    with pytest.raises(hypeddit.GateError, match="https"):
        hypeddit.fetch(hypeddit.File("file:///etc/passwd", "x", "wav", 0, ""), tmp_path)
