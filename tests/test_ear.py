"""The visualizer's ear (static/ear.js) and the beat's clock (static/feel.js), read with node: made up drums whose hits
are known are heard in their lanes, at their time and on their count, however the frames come."""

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
const open = (name) => import("data:text/javascript;base64," + Buffer.from(readFileSync(process.argv[1] + "/" + name)).toString("base64"));
const ears = await open("ear.js"), feeling = await open("feel.js"), RATE = 44100, BPM = 124, BEAT = 60 / BPM, START = 0.7;
globalThis.window = {};
let seed = 7;
const noise = () => { seed = (seed * 16807) % 2147483647; return (2 * seed) / 2147483647 - 1; };
// 28 s: a kick on each beat, a snare on two and four, a hi-hat between the beats, a bass that changes with each bar
const song = new Float32Array(28 * RATE), hits = [[], [], []];
const put = (t, length, gain, sound) => { const from = Math.floor(t * RATE); for (let i = 0; i < length * RATE && from + i < song.length; i++) song[from + i] += gain * sound(i / RATE); };
for (let b = 0; START + b * BEAT < 27; b++) {
  const t = START + b * BEAT, note = [55, 65.4, 49, 58.3][Math.floor(b / 4) % 4];
  let phase = 0, high = 0;
  put(t, 0.3, 0.7, (s) => { phase += (2 * Math.PI * (48 + 190 * Math.exp(-s / 0.02))) / RATE; return Math.sin(phase) * Math.exp(-s / 0.1) + 0.3 * noise() * Math.exp(-s / 0.002); });
  hits[0].push(t);
  if (b % 2) { put(t, 0.25, 0.35, (s) => (noise() * 0.8 + 0.5 * Math.sin(2 * Math.PI * 190 * s)) * Math.exp(-s / 0.07)); hits[1].push(t); }
  put(t + BEAT / 2, 0.1, 0.3, (s) => { const x = noise(), y = x - high; high = x; return y * Math.exp(-s / 0.03); });
  hits[2].push(t + BEAT / 2);
  put(t, BEAT * 0.9, 0.12, (s) => Math.sin(2 * Math.PI * note * s) + 0.5 * Math.sin(4 * Math.PI * note * s));
}
// the song as the player gives it: the ears are 40 ms behind its clock and get their sound in blocks
const play = async (fps, { late = 0, saved = {}, leap = 0, rest = 0 } = {}) => {
  const ear = ears.create(RATE), tape = new Float32Array(32768), lists = Object.fromEntries(["raw", "struck", "bands", "levels"].map((name) => [name, new Float32Array(64)]));
  const quiet = Object.fromEntries(["low", "mid", "high", "loud", "sub", "kick", "spark", "punch", "burst", "bright", "full", "lean"].map((name) => [name, 0]));
  const feel = feeling.create({ ...lists, ...quiet, ear }, { getPropertyValue: () => "" }), { beat } = feel.now, found = [[], [], []], counts = [];
  feel.song({ key: `${fps}`, title: "", length: 28, saved });
  await new Promise((done) => setTimeout(done, 2));
  let t = 0, audio = 5, paused = 0;
  for (let frame = 0; t < 27.5; frame++) {
    const dt = (late && frame % 40 === 0 ? late : 1) / fps;
    audio += dt;
    if (rest && t > 14 && paused < rest) paused += dt;
    else t += dt;
    if (leap && t > 12) { t += leap; leap = 0; }
    const clock = { time: t, paused: paused > 0 && paused < rest }, end = Math.floor(((t - 0.04) * RATE) / 512) * 512;
    for (let i = 0; i < tape.length; i++) tape[i] = clock.paused ? 0 : song[end - tape.length + i] || 0;
    ear.listen(tape, clock.paused ? audio : end / RATE + 5, t, !clock.paused);
    for (const hit of ear.hits) found[hit.lane].push(hit.t - 0.04);
    feel.step(Math.min(dt, 0.1), clock);
    if (!clock.paused) counts.push([t - 0.04, beat.pos + beat.late / beat.period - (beat.down - beat.anchor) / beat.period, beat.lock, beat.placed]);
  }
  // of each lane: how many are found, how many are false. Of the time after `from` seconds: how often it is sure, and right then
  const near = (list, x) => list.some((y) => Math.abs(x - y) < 0.045), lanes = hits.map((known, i) => {
    const those = known.filter((x) => x > 2 && x < 26);
    return [those.filter((x) => near(found[i], x)).length / those.length, found[i].filter((x) => x > 2 && x < 26 && !near(known, x) && !(i === 2 && hits[0].some((y) => x > y - 0.045 && x < y + 0.1))).length / those.length];
  });
  const told = (from) => {
    const after = counts.filter(([x]) => x > from && x < 26), sure = after.filter(([, , lock, placed]) => lock > 0.6 && placed > 0.6);
    const right = sure.filter(([x, pos]) => { const off = ((((pos - (x - START) / BEAT) % 4) + 6) % 4) - 2; return Math.abs(off) < 0.1; });
    return [sure.length / after.length, right.length / Math.max(sure.length, 1)];
  };
  return { lanes, told: told(10), early: told(0), after: told(18), end: told(23), fixed: beat.fixed };
};
const moods = Object.fromEntries(["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"].map((name) => [name, 0.3]));
const saved = { moods, curves: { energy: "" }, parts: [[0, 0.5]], bpm: BPM, beat: START - BEAT, bar: 4, down: START, length: 28 };
console.log(JSON.stringify({ slow: await play(30), usual: await play(60), quick: await play(144), late: await play(60, { late: 6 }), saved: await play(60, { saved }), moved: await play(60, { saved: { ...saved, beat: START - BEAT + 0.17, down: START + 0.17 } }), leap: await play(60, { leap: 3.21 }), rest: await play(60, { rest: 2 }) }));
"""


@pytest.fixture(scope="module")
def heard() -> dict:
    asked = ["node", "--input-type=module", "-e", READ, str(STATIC)]
    ran = subprocess.run(asked, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr[-2000:]
    return json.loads(ran.stdout)


@pytest.mark.parametrize("frames", ["slow", "usual", "quick", "late", "rest"])
def test_the_drums_are_heard_whatever_the_frame_rate(heard: dict, frames: str) -> None:
    for found, false in heard[frames]["lanes"]:
        assert found > 0.95
        assert false < 0.05


@pytest.mark.parametrize("frames", ["slow", "usual", "quick", "late", "rest"])
def test_the_count_is_right_once_it_shows(heard: dict, frames: str) -> None:
    sure, right = heard[frames]["told"]
    assert sure > 0.9
    assert right > 0.99


def test_a_song_with_saved_beats_counts_from_its_start(heard: dict) -> None:
    sure, right = heard["saved"]["early"]
    assert sure == 1
    assert right > 0.99


def test_the_count_is_found_again_after_a_jump(heard: dict) -> None:
    sure, right = heard["leap"]["after"]
    assert sure > 0.8
    assert right > 0.99


def test_saved_beats_of_another_file_give_way_to_the_ear(heard: dict) -> None:
    assert heard["saved"]["fixed"] is True
    assert heard["moved"]["fixed"] is False
    sure, right = heard["moved"]["end"]
    assert sure > 0.8
    assert right > 0.99
