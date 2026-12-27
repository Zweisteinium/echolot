"""The festival theme's data (static/festival.js), read with node: its four-dimensional figures, its shows, its dances
and the limits its flashes keep."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from echolot import web

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

STATIC = Path(web.__file__).parent / "static"
FESTIVAL, PLACES, GEAR = STATIC / "festival.js", STATIC / "places.js", STATIC / "gear.js"
SHIPS = STATIC / "ships.js"
READ = """
import { readFileSync } from "node:fs";
const code = readFileSync(process.argv[1], "utf8");
const opened = code + "\\nexport { STEPS, TOYS, FRAMES, COUNT };";
const module = await import("data:text/javascript;base64," + Buffer.from(opened).toString("base64"));
const { FIGURES, SHOWS, DANCES, STEPS, TOYS, FRAMES, COUNT, suits, posed, bake, rate } = module, figures = {}, leaps = {};
for (const [name, edges] of Object.entries(FIGURES)) {
  const ends = edges().flat(), away = ends.map((p) => Math.abs(Math.hypot(...p) - 1));
  figures[name] = [ends.length / 2, Math.max(...away)];
}
const BEAT = 60 / 128, falls = {};
for (const name of Object.keys(DANCES)) {
  const beat = BEAT / rate(name, BEAT), poses = bake(name, beat), step = (COUNT * beat) / FRAMES;
  const gone = (f, j) => Math.hypot(...[0, 1, 2].map((k) => poses[f][j][k] - poses[f - 1][j][k]));
  leaps[name] = Math.max(...poses.slice(1).flatMap((pose, f) => pose.map((_, j) => gone(f + 1, j))));
  // how the hips speed up while both feet are off the floor (the toes stay under 5 cm on it), in m/s2
  const off = (f) => [15, 16].every((j) => poses[f][j][1] > 0.05), high = (f) => poses[f][0][1];
  falls[name] = [];
  for (let f = 2; f < FRAMES - 1; f++) if ([f - 1, f, f + 1].every(off)) falls[name].push((high(f + 1) - 2 * high(f) + high(f - 1)) / step ** 2);
}
const rates = Object.fromEntries([200, 128, 50].map((bpm) => [bpm, rate("pogo", 60 / bpm)]));
const HIPS = 0, STANDS = [14, 11];  // (the ankle that stands while the other foot is up)
const weight = Object.fromEntries(["goa", "shuffle", "stomp", "hakken", "kicks", "skank"].map((name) => [name, [0.5, 1.5].map((b, k) => { const p = posed(DANCES[name](b)); return Math.abs(p[HIPS][0] - p[STANDS[k]][0]); })]));
const limit = (name) => Number(code.match(new RegExp(name + " = ([0-9.]+)"))[1]);
const calm = suits({}, { relaxed: 1, party: 0, dance: 0 }), hard = suits({ hard: 1 }, { relaxed: 0, party: 1, dance: 1 });
const steps = [...Object.values(STEPS), ...Object.values(TOYS).map(([, list]) => list)].flat();
console.log(JSON.stringify({ figures, leaps, falls, rates, weight, steps, shows: SHOWS, calm, hard, gap: limit("FLASH_GAP"), most: limit("FLASH_MOST") }));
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


def test_every_dance_is_known_and_no_limb_jumps(festival: dict) -> None:
    leaps = festival["leaps"]
    assert set(festival["steps"]) <= set(leaps)
    assert all(leap is not None and leap < 0.3 for leap in leaps.values())  # (metres in a sixteenth of a beat)


def test_who_jumps_falls_as_things_fall(festival: dict) -> None:
    falls = festival["falls"]
    for name in ("pogo", "hopper", "pump", "leap", "star", "jumpstyle"):
        assert falls[name], name
        assert all(abs(fall + 9.81) < 0.5 for fall in falls[name]), name


def test_a_dance_goes_at_half_the_beat_where_it_would_be_too_fast(festival: dict) -> None:
    assert festival["rates"] == {"200": 0.5, "128": 1, "50": 2}


def test_large_flashes_stay_within_three_a_second_and_below_white(festival: dict) -> None:
    assert 1 / festival["gap"] <= 3
    assert festival["most"] < 1


def test_the_weight_is_over_the_foot_that_stands(festival: dict) -> None:
    assert {name: far for name, far in festival["weight"].items() if max(far) > 0.08} == {}


def test_every_program_is_named_for_building_it_early() -> None:
    code = FESTIVAL.read_text()
    used = set(re.findall(r"(?:program|mesh)\(([A-Z_]+), ([A-Z_]+)", code))
    named = set(re.findall(r"\[([A-Z_]+), ([A-Z_]+)\]", code.partition("\nconst SHADERS")[2]))
    assert used and used == named


def test_every_place_can_be_chosen_and_has_its_land(festival: dict) -> None:
    code = PLACES.read_text()
    told = "console.log(JSON.stringify({ places: PLACES, suits: SUITS, programs: dressed('', '', '', 34) }));"
    ran = subprocess.run(["node", "--input-type=module", "-e", code + told], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    read = json.loads(ran.stdout)
    lands = set(re.findall(r"(\w+): \d", re.search(r"const LANDS = \{(.*?)\}", code)[1]))
    assert {place["land"] for place in read["places"].values()} <= lands
    assert read["suits"].keys() == festival["shows"].keys()  # (where each kind of show is danced)
    assert {name for places in read["suits"].values() for name in places} == set(read["places"])
    used = re.findall(r"\bD\.(\w+)\.", code) + re.findall(r"scene_\.D\.(\w+)", FESTIVAL.read_text())
    assert set(used) == set(read["programs"])  # (each is built early)
    page = (STATIC.parent / "templates" / "_player.html").read_text()
    select = page.partition('<select name="place">')[2].partition("</select>")[0]
    assert re.findall(r'value="(\w*)"', select) == ["", *read["places"]]


def test_the_ships_light_fits_its_shape() -> None:
    # static/ships.bin holds how open each corner lies. When this fails, make it again with tools/ship_light.py
    told = """
    import { readFileSync } from "node:fs";
    const data = readFileSync(process.argv[1]), file = data.buffer.slice(data.byteOffset, data.byteOffset + data.length);
    const parts = [...PARTS.keys()].slice(1).map((k) => built(k)).map(([list, mark]) => ({ n: list.length / BYTES, mark }));
    const moved = parts.map((part, i) => (i ? part : { ...part, mark: part.mark + 1 })), short = file.slice(0, -1);
    console.log(JSON.stringify([file, short, null].map((f) => !!fits(f, parts)).concat(!!fits(file, moved))));
    """
    asked = ["node", "--input-type=module", "-e", SHIPS.read_text() + told, str(STATIC / "ships.bin")]
    ran = subprocess.run(asked, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == [True, False, False, False]


def test_a_worker_finds_what_it_is_asked_for() -> None:
    # (beside.js calls the modules' functions by name, a missing one would only show as a slow start)
    named = {FESTIVAL: ["lesson", "figures", "crowd", "smoke"], PLACES: ["grown"], SHIPS: ["built"]}
    for script, names in named.items():
        for name in ["HOME", *names]:
            assert f"export const {name} = " in script.read_text(), (script.name, name)


def test_no_joint_is_chosen_inside_its_call() -> None:
    # Direct3D's shader compiler crashed on joint(toy ? 19.0 : 6.0), and Windows browsers lost the whole drawing
    for script in (FESTIVAL, GEAR, SHIPS):
        assert not re.findall(r"\b(?:joint|trailed)\([^()]*\?", script.read_text())


def test_no_vertex_shader_compares_a_shadow() -> None:
    # Direct3D cannot do it there. The browser still calls the program whole, then every drawing with it fails
    told = "console.log(JSON.stringify(Object.values(dressed('', 34, [1, 1])).map(([vertex]) => vertex)));"
    code = SHIPS.read_text() + told
    ran = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert all("Shadow" not in vertex for vertex in json.loads(ran.stdout))


def test_every_stage_can_be_chosen_and_is_whole() -> None:
    told = """
const stages = Object.fromEntries(Object.entries(STAGES).map(([name, make]) => {
  const { panels, solids, shapes, lamps, jets, projectors } = make(34), numbers = [...panels, ...(solids || [])];
  const count = [panels.length % 12, (solids || []).length % 45, lamps.length, jets.length, projectors.length];
  return [name, { count, shapes, whole: numbers.every(Number.isFinite) }];
}));
console.log(JSON.stringify(stages));"""
    ran = subprocess.run(["node", "--input-type=module", "-e", GEAR.read_text() + told], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    stages = json.loads(ran.stdout)
    for stage in stages.values():  # corners and triangles, then what festival.js counts on
        assert stage["count"] == [0, 0, 48, 8, 6] and stage["whole"]
        assert max(stage["shapes"]) <= 11  # (festival.js, formed: the ways the blades stand)
    page = (STATIC.parent / "templates" / "_player.html").read_text()
    select = page.partition('<select name="scene">')[2].partition("</select>")[0]
    assert re.findall(r'value="(\w*)"', select) == ["", *stages]


def test_the_ship_and_its_company_are_whole() -> None:
    told = """
const corners = (data) => {
  const view = new DataView(data.buffer), n = data.length / BYTES; let whole = n % 3 === 0;
  for (let i = 0; i < n; i++) for (let k = 0; k < 3; k++) whole &&= Number.isFinite(view.getFloat32(i * BYTES + 4 * k, true));
  return [n, whole];
};
const parts = PARTS.map((make) => corners(make())), others = [WHEEL, AXLE, ESCORT, HAULER, turret].map((make) => corners(make()));
const wide = Array.from({ length: 13 }, (_, i) => bow(-60 + 10 * i)), programs = Object.keys(dressed("", 34, [1, 1]));
console.log(JSON.stringify({ parts, others, room: WIDE * TALL, wide, programs }));"""
    code = SHIPS.read_text()
    ran = subprocess.run(["node", "--input-type=module", "-e", code + told], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    read = json.loads(ran.stdout)
    assert all(n and whole for n, whole in read["parts"] + read["others"])
    assert (
        sum(n for n, _ in read["parts"][1:]) <= read["room"]
    )  # (each corner has a place in the picture of open light)
    assert set(re.findall(r"\bD\.(\w+)", code)) == set(read["programs"])  # (each is built early)
    painted = re.search(
        r"float bow\(float z\) \{ return ([\d.]+) - max\(z \+ ([\d.]+), 0\.0\) \* ([\d.]+);", PLACES.read_text()
    )
    wide, start, slope = map(
        float, painted.groups()
    )  # (the deck is painted there, and ends where the ship's rail stands)
    assert read["wide"] == pytest.approx([wide - max(z + start, 0) * slope for z in range(-60, 61, 10)])
