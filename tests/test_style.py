"""Code style the formatter cannot enforce."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
MARKER = "# fmt: " + "skip"  # (split, so this file does not count itself)
OLD_SKIPS = 59  # hand-compacted code from before ruff laid out the code; may only go down


def test_no_new_fmt_skip() -> None:
    """New code is laid out by ruff (CLAUDE.md, Formatting), never kept by the marker."""
    found = sum(p.read_text().count(MARKER) for d in ("src", "tests") for p in (ROOT / d).rglob("*.py"))
    assert found <= OLD_SKIPS, f"{found - OLD_SKIPS} new '{MARKER}': remove it and let ruff format the code"


def test_no_browser_dialogs() -> None:
    """Confirmations ask in Echolot's own dialog (base.html: data-confirm, hx-confirm), never with the browser's."""
    call = re.compile(r"\b(?:confirm|alert|prompt)\(")
    templates = {p.name: p.read_text().splitlines() for p in (ROOT / "src/echolot/web/templates").glob("*.html")}
    found = [f"{name}:{n}" for name, lines in templates.items() for n, line in enumerate(lines, 1) if call.search(line)]
    assert not found, f"browser dialogs in {found}: use data-confirm on the form or hx-confirm"


def test_style_braces_balance() -> None:
    """Every block in style.css is closed: a lost brace (a merge) puts all rules after it inside a media query."""
    text = (ROOT / "src/echolot/web/static/style.css").read_text()
    css = re.sub(r"/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)  # (lines stay where they are)
    depth, line = 0, 1
    for ch in css:
        line += ch == "\n"
        depth += (ch == "{") - (ch == "}")
        assert depth >= 0, f"style.css:{line}: a closing brace without an opening one"
    assert depth == 0, f"style.css: {depth} block(s) not closed"
