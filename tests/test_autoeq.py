"""The equalizer: its sound worked out as the browser does it (static/eq.js, read with node), and the headphones'
corrections from AutoEq (services/autoeq.py)."""

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot import web
from echolot.config import Settings
from echolot.services import autoeq
from echolot.web import create_app

STATIC = Path(web.__file__).parent / "static"
LIST = """# Results
- [Denon AH-D600](./Innerfidelity/over-ear/Denon%20AH-D600) by Innerfidelity
- [Sennheiser HD 600 (2020)](./crinacle/GRAS%2043AG-7%20over-ear/Sennheiser%20HD%20600%20(2020)) by crinacle
- [Sennheiser HD 600](./oratory1990/over-ear/Sennheiser%20HD%20600) by oratory1990
"""
FILTERS = """Preamp: -6.4 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.5 dB Q 0.70
Filter 2: ON PK Fc 8445 Hz Gain -3.3 dB Q 2.10
Filter 3: ON HSC Fc 10000 Hz Gain -3.1 dB Q 0.70
Filter 4: ON XX Fc 1 Hz Gain 1 dB Q 1
"""
READ = """
import { readFileSync } from "node:fs";
const eq = await import("data:text/javascript;base64," + readFileSync(process.argv[1]).toString("base64"));
const at = (filter, f) => eq.gainAt(filter, f, 48000), off = (bands) => {
  const { own } = eq.worked({ on: true, bands, phones: null }, 44100);
  return Math.max(...eq.BANDS.map((f, i) => Math.abs(eq.curve(own, f, 44100) - bands[i])));
};
const even = (g) => {  // every band alike: how far the sound strays from it, 25 Hz to 20 kHz
  const { own } = eq.worked({ on: true, bands: Array(10).fill(g), phones: null }, 44100);
  return Math.max(...Array.from({ length: 97 }, (_, i) => Math.abs(eq.curve(own, 25 * 2 ** (i / 10), 44100) - g)));
};
const low = { type: "lowshelf", f: 105, g: 6, q: 0.7 }, high = { type: "highshelf", f: 8000, g: -5, q: 0.7 };
const phones = { filters: [["highshelf", 8000, 7, 0.7]] };
console.log(JSON.stringify({
  low: [at(low, 5), at(low, 105), at(low, 15000)], high: [at(high, 20), at(high, 8000), at(high, 23500)],
  off: eq.PRESETS.map(([, bands]) => off(bands)), sizes: eq.PRESETS.map(([, bands]) => bands.length),
  even: [even(-9), even(6)], names: eq.PRESETS.map(([name]) => name),
  drops: [eq.PRESETS[0][1], [-9, -7, -4.5, -2, 0, 0, 0, 0, 0, 0]].map((bands) => eq.worked({ on: true, bands, phones: null }).drop),
  phones: eq.worked({ on: true, bands: eq.PRESETS[0][1], phones }).drop,
  none: eq.worked({ on: false, bands: eq.PRESETS[1][1], phones }),
}));
"""


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def get(path: str) -> str:
        asked.append(path)
        return LIST if path == "README.md" else FILTERS

    monkeypatch.setattr(autoeq, "_get", get)
    monkeypatch.setattr(autoeq, "_list", {})
    monkeypatch.setattr(autoeq, "_due", 0.0)
    return asked


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_what_the_sliders_say_is_what_is_heard() -> None:
    run = ["node", "--input-type=module", "-e", READ, str(STATIC / "eq.js")]
    found = json.loads(subprocess.run(run, capture_output=True, text=True, check=True).stdout)
    assert found["low"] == pytest.approx([6, 3, 0], abs=0.05)
    assert found["high"] == pytest.approx([0, -2.5, -5], abs=0.05)
    assert max(found["off"]) < 0.05 and set(found["sizes"]) == {10}
    assert max(found["even"]) < 1.2  # (no sag between two bands, no fall to 0 past the outer ones)
    assert "Bass boost" in found["names"] and not any("treble" in name.lower() for name in found["names"])
    assert found["drops"] == pytest.approx([0, 0], abs=0.3)  # (nothing is raised, so nothing gets quieter)
    assert found["phones"] == pytest.approx(7, abs=0.1)
    assert found["none"]["drop"] == 0 and not found["none"]["theirs"]
    assert not any(f["g"] for f in found["none"]["own"])


def test_headphones_by_name(github: list[str]) -> None:
    names = [h["name"] for h in autoeq.search("hd 600")]
    assert names == ["Sennheiser HD 600", "Sennheiser HD 600 (2020)", "Denon AH-D600"]
    assert autoeq.search("HD600 senn")[0]["by"] == "oratory1990"
    assert autoeq.search("  ") == autoeq.search("()") == [] and autoeq.search("nothing") == []
    assert github == ["README.md"]


def test_an_old_list_serves_while_github_is_away(github: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def away(path: str) -> str:
        raise autoeq.AutoEqError("away")

    assert autoeq.search("denon")
    monkeypatch.setattr(autoeq, "_due", 0.0)
    monkeypatch.setattr(autoeq, "_get", away)
    assert autoeq.search("denon")


def test_the_player_asks_for_them(settings: Settings, login: Callable[..., TestClient], github: list[str]) -> None:
    client = login(create_app(settings), "friend")
    chosen = client.get("/player/headphones", params={"q": "sennheiser 2020"}).json()[0]
    assert chosen["id"] == "crinacle/GRAS 43AG-7 over-ear/Sennheiser HD 600 (2020)"
    found = client.get("/player/headphones/filters", params={"id": chosen["id"]}).json()["filters"]
    assert found == [["lowshelf", 105, 6.5, 0.7], ["peaking", 8445, -3.3, 2.1], ["highshelf", 10000, -3.1, 0.7]]
    assert github[-1].endswith("Sennheiser%20HD%20600%20%282020%29%20ParametricEQ.txt")
    before = len(github)
    assert client.get("/player/headphones/filters", params={"id": "../../secret"}).status_code == 404
    assert len(github) == before  # (only what is in the list is asked for)


def test_no_list_is_said_plainly(
    settings: Settings, login: Callable[..., TestClient], github: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(autoeq, "_get", lambda path: "")
    answer = login(create_app(settings)).get("/player/headphones", params={"q": "hd 600"})
    assert answer.status_code == 503 and answer.json()["detail"].startswith("The headphone list")
