"""The visualizer in the player's line (_player.html, static/player.js): the setup card a device's first song opens,
the Visualizer key that is always there, the panel the line grows into, and one accent for every pressed key."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echolot.config import Settings
from echolot.web import create_app

STATIC = Path(__file__).resolve().parents[1] / "src/echolot/web/static"


@pytest.fixture
def page(settings: Settings, login: Callable[..., TestClient]) -> str:
    return login(create_app(settings)).get("/lists/spotify:likes:1").text


def test_the_setup_card_offers_four_ways_and_two_colors(page: str) -> None:
    start = page.index('<dialog class="viz-setup" id="viz-setup"')
    card = page[start : page.index("</dialog>", start)]
    assert 'aria-labelledby="viz-setup-title"' in card
    assert '<form method="dialog">' in card  # (Esc closes it, Done keeps the choice)
    assert re.findall(r'name="mode" value="(\w+)"', card) == ["off", "line", "panel", "full"]
    assert re.findall(r'name="colors" value="(\w+)"', card) == ["cover", "theme"]
    assert '<button class="primary" value="done">Done</button>' in card
    assert ";" not in re.sub(r"<[^>]+>", "", card)  # (no semicolons in its words)


def test_the_line_names_the_visualizer_and_keeps_its_settings(page: str) -> None:
    bar = page[page.index('id="playbar"') : page.index('<dialog class="viz-setup"')]
    assert bar.count('data-player="visualizer"') == 2  # (named on a wide line, an icon beside play on a phone)
    assert '<span class="playbar-visual-name">Visualizer</span>' in bar
    assert 'data-player="setup" aria-haspopup="dialog"' in bar
    assert 'class="playbar-panel" data-show="panel" hidden' in bar and 'data-player="fold"' in bar
    assert "<span>Full screen</span>" in bar
    assert 'class="seek-wave"' in bar  # (In the line: the seek bar can show the song's waveform)
    assert "playbar-glimpse" not in page
    stage = page[page.index('id="stage-settings"') :]
    back = '<span>In the player</span><button type="button" data-player="setup"'
    assert back in stage  # (a phone's way back to the card)


def test_the_heart_is_a_soft_line_filled_once_given(page: str) -> None:
    heart = page[page.index('data-player="like"') : page.index("</button>", page.index('data-player="like"'))]
    assert heart.count('stroke-width="1.9"') == 2
    assert 'fill="none"' in heart and 'fill="currentColor"' in heart


def test_every_pressed_key_of_the_player_takes_the_accent() -> None:
    css = (STATIC / "style.css").read_text()
    keys = [line for line in css.splitlines() if 'icon-button[aria-pressed="true"]' in line]
    pressed = [line for line in keys if "playbar" in line or ".stage" in line]
    assert pressed and all("var(--accent)" in line and "accent-2" not in line for line in pressed)


def test_the_cover_gives_one_tone() -> None:
    feel = (STATIC / "feel.js").read_text()
    assert "export function tone(image)" in feel  # (player.js asks it for the panel's and the line's colors)
    js = (STATIC / "player.js").read_text()
    assert 'const VIZ = "echolot:visualizer"' in js and "m.tone?.(img)" in js
