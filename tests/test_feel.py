"""The visualizer's sense of a song (static/feel.js), read with node: whatever the analysis or the colours are, the
picture gets numbers it can draw, and a new song's colours come without a guess in between."""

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
const { create } = await import("data:text/javascript;base64," + Buffer.from(readFileSync(process.argv[1] + "/feel.js")).toString("base64"));
globalThis.window = {};
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const make = () => {
  const lists = Object.fromEntries(["raw", "struck", "bands", "levels"].map((name) => [name, new Float32Array(64)]));
  const quiet = Object.fromEntries(["low", "mid", "high", "loud", "sub", "kick", "spark", "punch", "burst", "bright", "full", "lean"].map((name) => [name, 0.3]));
  const feel = create({ ...lists, ...quiet }, { getPropertyValue: () => "" });
  let time = 0;
  return { feel, now: feel.now, run(seconds) { for (let i = 0; i < 60 * seconds; i++) feel.step(1 / 60, { time: (time += 1 / 60), paused: false }); } };
};
const sick = (x, path = "") => (typeof x === "number" ? (Number.isFinite(x) ? [] : [path]) : x && typeof x === "object" ? Object.entries(x).flatMap(([k, v]) => sick(v, `${path}.${k}`)) : []);
const moods = Object.fromEntries(["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"].map((name) => [name, 0.4])), energy = Buffer.from([90, 200, 120, 30]).toString("base64");
const good = { moods, curves: { energy }, parts: [[0, 0.5], [2, 0.8]], kinds: { dance: 0.9 }, genre: "House", length: 4, bpm: 120, beat: 0.1, down: 0.1, bar: 4 };
const broken = {
  moods: { moods: {} }, a_mood: { moods: { party: "x" } }, curves: { curves: {} }, curve: { curves: { energy: "%" } }, parts: { parts: undefined }, no_parts: { parts: [] }, a_part: { parts: [null, [3], [NaN, 1]] },
  kinds: { kinds: { rave: null } }, genre: { genre: 7 }, length: { length: undefined }, zero: { length: 0 }, bpm: { bpm: 0 }, slow: { bpm: 40 }, quick: { bpm: 260 }, never: { bpm: Infinity }, beat: { beat: NaN }, bar: { bar: "x" },
};
const found = {};
for (const [name, change] of Object.entries(broken)) {
  const { feel, now, run } = make();
  feel.song({ key: name, title: "x", length: 4, saved: { ...good, ...change } });
  await wait(2);
  run(5);
  const { song, info, ...rest } = now;
  found[name] = sick(rest);
}
const own = {};
for (const colours of ["#ffee00", "#ffffff", "#808080", "#000000", "#2255ff", "#000000,#ff0000"]) {
  const { feel, now, run } = make();
  feel.want({ colour: "own", own: colours.split(",") });
  feel.song({ key: "a", title: "x", length: 4, saved: good });
  await wait(2);
  run(3);
  own[colours] = [now.palette.a, now.palette.lead, now.palette.above];
}
// a red picture's song, then a blue one's whose picture takes a while
const flat = (...rgb) => Uint8ClampedArray.from({ length: 4 * 48 * 48 }, (_, i) => [...rgb, 255][i % 4]), { feel, now, run } = make(), seen = [];
feel.song({ key: "red", title: "x", length: 4, saved: good, pixels: flat(200, 20, 30) });
await wait(100);
run(4);
let give;
feel.song({ key: "blue", title: "x", length: 4, saved: good, pixels: new Promise((done) => (give = done)) });
await wait(2);
const fresh = [];
for (let i = 0; i < 90; i++) {
  if (i === 30) { give(flat(20, 40, 210)); await wait(100); }
  run(1 / 60);
  seen.push(now.palette.a);
  fresh.push(now.fresh);
}
// the ear moves the clock back a little right after a beat: still one beat
const pulse = { period: 0.5, anchor: 0, down: 0, count: 0, bar: 4, sure: 1, placed: 1 }, lists = Object.fromEntries(["raw", "struck"].map((name) => [name, new Float32Array(64)]));
const other = create({ ...lists, low: 0, loud: 0, sub: 0, full: 0, ear: { pulse, hits: [], reset() {}, told() {} } }, { getPropertyValue: () => "" });
let beats = 0;
for (let i = 0; i < 600; i++) { pulse.anchor = i % 30 === 4 ? 0.045 : 0; other.step(1 / 60, { time: i / 60, paused: false }); beats += other.now.beat.hit; }
console.log(JSON.stringify({ found, own, held: seen.slice(0, 30), last: seen.at(-1), fresh: fresh.filter(Boolean).length, beats }));
"""


@pytest.fixture(scope="module")
def felt() -> dict:
    asked = ["node", "--input-type=module", "-e", READ, str(STATIC)]
    ran = subprocess.run(asked, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr[-2000:]
    return json.loads(ran.stdout)


def test_a_broken_analysis_never_reaches_the_picture(felt: dict) -> None:
    assert {name: paths for name, paths in felt["found"].items() if paths} == {}


def test_own_colours_keep_their_hue(felt: dict) -> None:
    (r, g, b), *_ = felt["own"]["#ffee00"]
    assert min(r, g) > 0.8 and b < 0.2  # (a bright yellow, not white)
    for grey in ("#ffffff", "#808080", "#000000"):
        for colour in felt["own"][grey]:
            assert max(colour) - min(colour) < 0.12


def test_a_new_song_keeps_the_old_colours_until_its_own_are_known(felt: dict) -> None:
    assert all(r > 0.8 and g < 0.4 and b < 0.4 for r, g, b in felt["held"])
    r, _, b = felt["last"]
    assert b > 0.8 and r < 0.5
    assert felt["fresh"] == 1


def test_a_beat_counts_once(felt: dict) -> None:
    assert 19 <= felt["beats"] <= 20
