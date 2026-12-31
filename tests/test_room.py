"""The visualizer listening to the room (static/room.js): how much louder it makes what a microphone hears."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOM = Path(__file__).resolve().parents[1] / "src/echolot/web/static/room.js"
READ = """
import { readFileSync } from "node:fs";
const code = readFileSync(process.argv[1]).toString("base64");
const { leveller } = await import("data:text/javascript;base64," + code);
// 40 s at 60 frames a second, after a start without any sound: the loudness made of it, over the last 20 s
const heard = (level) => {
  const louder = leveller(), out = [];
  for (let i = 0; i < 2400; i++) { const dB = i < 6 ? -120 : level(i); out.push(dB + louder(dB, 1 / 60)); }
  return out.slice(1200).sort((a, b) => a - b)[600];
};
const music = (loud) => heard((i) => loud - 20 * ((i % 30) / 30));
const [near, far, fan] = [music(-15), music(-50), heard((i) => -55 + (i % 3) / 2)];
console.log(JSON.stringify({ near, far, fan }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_faint_music_is_raised_and_a_quiet_room_is_not() -> None:
    asked = ["node", "--input-type=module", "-e", READ, str(ROOM)]
    heard = json.loads(subprocess.run(asked, capture_output=True, text=True, check=True, timeout=30).stdout)
    assert -28 < heard["near"] < -12 and abs(heard["near"] - heard["far"]) < 4
    assert heard["fan"] < -28  # (a little life, no show)


def test_only_the_microphone_button_or_an_empty_player_listens() -> None:
    player = (ROOM.parent / "player.js").read_text()
    assert player.count("getUserMedia") == 0 and ROOM.read_text().count("getUserMedia({") == 1
    assert player.count("enter();") == 2  # (the button, and the stage opened without a song)
