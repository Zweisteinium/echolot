"""The festival theme's data (static/festival.js), read with node: its four-dimensional figures, its shows and the
limits its flashes keep."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from echolot import web

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

FESTIVAL = Path(web.__file__).parent / "static" / "festival.js"
READ = """
import { readFileSync } from "node:fs";
const code = readFileSync(process.argv[1], "utf8");
const module = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
const { FIGURES, SHOWS, suits } = module, figures = {};
for (const [name, edges] of Object.entries(FIGURES)) {
  const ends = edges().flat(), away = ends.map((p) => Math.abs(Math.hypot(...p) - 1));
  figures[name] = [ends.length / 2, Math.max(...away)];
}
const limit = (name) => Number(code.match(new RegExp(name + " = ([0-9.]+)"))[1]);
const calm = suits({}, { relaxed: 1, party: 0, dance: 0 }), hard = suits({ hard: 1 }, { relaxed: 0, party: 1, dance: 1 });
console.log(JSON.stringify({ figures, shows: SHOWS, calm, hard, gap: limit("FLASH_GAP"), most: limit("FLASH_MOST") }));
"""


@pytest.fixture(scope="module")
def festival() -> dict:
    asked = ["node", "--input-type=module", "-e", READ, str(FESTIVAL)]
    ran = subprocess.run(asked, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def test_the_figures_are_whole_and_lie_on_the_hypersphere(festival: dict) -> None:
    edges = {name: count for name, (count, _) in festival["figures"].items()}
    regular = {"tesseract": 32, "cross": 24, "octaplex": 96, "tetraplex": 720, "dodecaplex": 1200}
    assert {name: edges[name] for name in regular} == regular
    assert max(edges.values()) <= 1200  # (EDGES: what is drawn of one)
    assert all(off < 1e-6 for _, off in festival["figures"].values())


def test_every_show_names_all_it_needs(festival: dict) -> None:
    shows, figures = festival["shows"], set(festival["figures"])
    assert festival["calm"].keys() == shows.keys()  # (a song is told how much of each show it wants)
    assert all(show.keys() == shows["calm"].keys() for show in shows.values())
    assert all(set(show["figures"]) <= figures for show in shows.values())
    for song, wanted in (("calm", "calm"), ("hard", "hard")):
        assert max(festival[song], key=festival[song].get) == wanted
    assert shows["calm"]["strobes"] == 0


def test_large_flashes_stay_within_three_a_second_and_below_white(festival: dict) -> None:
    assert 1 / festival["gap"] <= 3
    assert festival["most"] < 1
