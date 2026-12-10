"""The website's demo (tools/site): demo.js finds a request's file by the name build.py gave it, and build.py finds
the requests a page can make. The build itself runs in CI's Pages workflow."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SITE = Path(__file__).parent.parent / "tools" / "site"
sys.path.insert(0, str(SITE))

from build import Requests, name  # noqa: E402

CASES = [
    ("/library", ""),
    ("/", ""),
    ("/lists/spotify:likes:1", ""),
    ("/lists/spotify%3Alikes%3A1", ""),
    ("/library/graphs?show=songs&range=30d", ""),
    ("/lists/spotify:likes:1?show=missing&q=", "list-rows"),
    ("/lists/spotify:likes:1?show=missing", "song-panel"),
    ("/missing?q=a+b&page=2", ""),
    ("/missing?q=Beyonc%C3%A9", ""),
    ("/song/Beyoncé – Halo", ""),
]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_demo_js_names_a_request_as_the_build_does() -> None:
    js = (SITE / "demo.js").read_text()
    names = js[js.index("(() => {") + len("(() => {") : js.index("window.demoName = name;")]
    script = f"const name = (() => {{{names} return name; }})();\n"
    script += "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(([u, t]) => name(u, [], t))));"
    ran = subprocess.run(["node", "-e", script, json.dumps(CASES)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == [name(url, target) for url, target in CASES]


def test_names() -> None:
    assert name("/library") == "library.html"
    assert name("/") == "index.html"
    assert name("/missing?page=2&q=x") == name("/missing?q=x&page=2&show=")  # (order and empty ones don't count)
    assert name("/lists/a?show=lossy", "list-rows") != name("/lists/a?show=lossy", "song-panel")
    assert name("/lists/a?show=lossy", "song-panel") == name("/lists/a?show=lossy")


def test_a_page_s_requests() -> None:
    found = Requests()
    found.feed(
        '<a href="/review">Review</a><a href="https://example.org/">away</a>'
        '<button hx-get="/song/1" hx-target="#song-panel">open</button>'
        '<form hx-get="/lists/a" hx-target="#list-rows"><input type="hidden" name="user" value="1">'
        '<input type="radio" name="show" value="all"><input type="radio" name="show" value="lossy">'
        '<input type="checkbox" name="mine" checked><input type="text" name="q">'
        '<select name="sort"><option value="added">Added</option><option value="name">Name</option></select></form>'
        '<form id="d" hx-post="/review/7"><input type="hidden" name="csrf_token" value="t"></form>'
        '<input type="hidden" name="decision" value="keep" form="d">'
    )
    asked = found.requests()
    assert ("/review", False, "") in asked
    assert ("/song/1", True, "song-panel") in asked
    lists = [url for url, _, _ in asked if url.startswith("/lists/a")]
    assert len(lists) == 4  # (2 shows by 2 sorts)
    assert "/lists/a?user=1&mine=on&show=lossy&sort=name" in lists
    assert found.posts == [("/review/7", [("csrf_token", "t"), ("decision", "keep")])]
