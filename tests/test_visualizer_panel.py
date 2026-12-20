"""The visualizer in the player's line (_player.html, static/player.js): one key folds a panel open and shut, and every
pressed key takes the accent."""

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


def test_the_line_folds_the_panel_with_one_key(page: str) -> None:
    bar = page[page.index('id="playbar"') : page.index('<dialog class="stage"')]
    assert bar.count('data-player="visualizer"') == bar.count('aria-expanded="false"') == 2  # (wide, and a phone)
    assert 'class="playbar-panel" data-show="panel" hidden' in bar and 'data-player="fold"' in bar
    assert "<span>Full screen</span>" in bar
    assert "seek-wave" not in bar and "dialog" not in bar  # (no waveform in the line, no setup card)


def test_the_heart_is_a_soft_line_filled_once_given(page: str) -> None:
    heart = page[page.index('data-player="like"') : page.index("</button>", page.index('data-player="like"'))]
    assert heart.count('stroke-width="1.9"') == 2
    assert 'fill="none"' in heart and 'fill="currentColor"' in heart


def test_every_pressed_key_of_the_player_takes_the_accent() -> None:
    css = (STATIC / "style.css").read_text()
    keys = [line for line in css.splitlines() if 'icon-button[aria-pressed="true"]' in line]
    pressed = [line for line in keys if "playbar" in line or ".stage" in line]
    assert pressed and all("var(--accent)" in line and "accent-2" not in line for line in pressed)
