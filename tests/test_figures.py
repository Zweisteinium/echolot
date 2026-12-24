"""The visualizer's two dancers (static/figures.js) and the beat they dance to (static/feel.js), read with node: a pose
is there on the beat, no limb jumps, and the Macarena's count follows its recording."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from echolot import web

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

STATIC = Path(web.__file__).parent / "static"
READ = """
import { readFileSync } from "node:fs";
const open = (name, more) => import("data:text/javascript;base64," + Buffer.from(readFileSync(process.argv[1] + "/" + name, "utf8") + more).toString("base64"));
const { MOVES, STAND, ORIGINALS, act, struck, swing } = await open("figures.js", "\\nexport { MOVES, STAND, ORIGINALS, act, struck, swing };");
const { create, SCORES, LAG } = await open("feel.js", "\\nexport const LAG = clockAhead + LATE;\\nexport { SCORES };");
const LIMBS = [["hlx", "hly", "hlz"], ["hrx", "hry", "hrz"], ["flx", "fly", "flz"], ["frx", "fry", "frz"]], STEP = 1 / 64, leaps = {}, moving = [];
const pose = (name, b) => { const T = { ...STAND }; MOVES[name](T, b, 0.8, { bar: 0, r: 0 }, Infinity); return T; };
const gone = (P, Q) => Math.max(...LIMBS.map((limb) => Math.hypot(...limb.map((k) => P[k] - Q[k]))));
const leap = (name, beats) => { let most = 0, was = pose(name, 0); for (let b = STEP; b <= beats; b += STEP) { const is = pose(name, b); most = Math.max(most, gone(is, was)); was = is; } return most; };
for (const name of ["house", "clap", "pump", "armsup", "jump", "disco", "hakken", "hiphop", "bounce", "rock", "windmill", "metal", "groove", "leap", "ymca", "rick", "walk", "hips"]) leaps[name] = leap(name, 32);
for (const egg of ["gangnam", "macarena"]) { act.plan = ORIGINALS[egg].plan.map(([bar, move]) => ({ bar, move, r: 0 })); leaps[egg] = leap(egg, 470); }
const ride = [1, -1, 1, 1, -1, 1, -1, -1].map((side, b) => { const T = pose("gallop", b); return Math.abs(T.hx - (side > 0 ? T.frx : T.flx)); });
for (let count = 0; count < 12; count++) moving.push(gone(pose("maca", count + 0.02), pose("maca", count - 0.02)));
const lists = Object.fromEntries(["raw", "struck", "bands", "levels"].map((name) => [name, new Float32Array(64)])), feel = create(lists, { getPropertyValue: () => "" });
globalThis.window = {};
const sung = { moods: { party: 1, happy: 1 }, curves: { energy: "" }, parts: [], bpm: 103, length: 223.8 };
feel.song({ key: "m", title: "Macarena", saved: sung });
await new Promise((done) => setTimeout(done, 5));
const bars = SCORES.macarena.beats.map(([beat, second]) => [beat / 4, feel.now.barOf(second + LAG)]);
feel.song({ key: "n", title: "Macarena", length: 224, saved: {} });  // (a server that has not heard it)
await new Promise((done) => setTimeout(done, 5));
const unheard = SCORES.macarena.beats.map(([beat, second]) => [beat / 4, feel.now.barOf(second + LAG)]);
const { bpm, ...slow } = sung, both = [];  // (one whose tempo was not found, and no party either)
for (const [key, title] of [["o", "Macarena"], ["p", "Gangnam Style"]]) {
  feel.song({ key, title, saved: { ...slow, moods: { party: 0.5 } } });
  const at_once = feel.now.pair;
  await new Promise((done) => setTimeout(done, 5));
  both.push([at_once, feel.now.pair, feel.now.scored]);
}
console.log(JSON.stringify({ both, unheard, leaps, ride, moving, bars, hit: [struck(3, 4), struck(3.5, 4), swing(2), swing(3)] }));
"""


@pytest.fixture(scope="module")
def dancers() -> dict:
    asked = ["node", "--input-type=module", "-e", READ, str(STATIC)]
    ran = subprocess.run(asked, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def test_no_limb_jumps_within_a_move_or_into_the_next(dancers: dict) -> None:
    # (a 64th of a beat, some 8 ms: 0.09 is about 10 m/s)
    assert {name: most for name, most in dancers["leaps"].items() if most > 0.09} == {}


def test_a_hit_is_there_on_the_beat(dancers: dict) -> None:
    on, off, one, other = dancers["hit"]
    assert (on, one, other) == pytest.approx((1, 1, -1))
    assert off < 0.5
    assert max(dancers["moving"]) < 0.02  # the Macarena's hands rest as each count falls


def test_the_macarena_is_counted_by_its_recording(dancers: dict) -> None:
    for bar, heard in dancers["bars"] + dancers["unheard"]:
        assert heard == pytest.approx(bar, abs=0.01)


def test_a_song_with_its_own_dance_is_danced_by_two(dancers: dict) -> None:
    """At once and with its analysis, however much of a party that says; the Macarena keeps its counts without a tempo."""
    assert dancers["both"] == [[True, True, True], [True, True, False]]


def test_the_horse_lands_with_its_weight_over_the_foot(dancers: dict) -> None:
    assert max(dancers["ride"]) < 0.05
