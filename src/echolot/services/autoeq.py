"""AutoEq (github.com/jaakkopasanen/AutoEq, MIT): corrections for thousands of measured headphones, for the player's
equalizer (static/eq.js). Its list is read once a week, a headphone's filters when someone picks it."""

import http.client
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from echolot import __version__

RESULTS = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results"
UA = {"User-Agent": f"Echolot/{__version__} (self-hosted music library)"}
TIMEOUT = 15
MOST_BYTES = 4_000_000
FRESH = 7 * 86400  # s the list stays as read
AGAIN = 300  # s until a failed reading of it is tried again, while an older one still serves
KINDS = {"PK": "peaking", "LSC": "lowshelf", "HSC": "highshelf"}
_LINE = re.compile(r"^- \[(?P<name>.+)\]\(\./(?P<path>.+?)\)(?: by .*)?$", re.M)
_FILTER = re.compile(
    r"^Filter \d+: ON (?P<kind>\w+) Fc (?P<at>[\d.]+) Hz Gain (?P<gain>-?[\d.]+) dB Q (?P<q>[\d.]+)", re.M
)
_lock = threading.Lock()
_list: dict[str, tuple[str, str, list[str]]] = {}  # path -> (name, its letters and digits, its words)
_due = 0.0  # when the list is read again (time.monotonic)


class AutoEqError(RuntimeError):
    """AutoEq not reachable, or an answer that is none."""


def _get(path: str) -> str:
    try:
        request = urllib.request.Request(f"{RESULTS}/{path}", headers=UA)
        with urllib.request.urlopen(request, timeout=TIMEOUT) as r:
            return r.read(MOST_BYTES).decode("utf-8", "replace")
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise AutoEqError(f"AutoEq not reachable: {e!r}") from e


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).casefold()
    return "".join(c for c in folded if c.isalnum())


def _words(text: str) -> list[str]:
    return [w for w in map(_plain, re.split(r"[^\w]+", text)) if w]


def _headphones() -> dict[str, tuple[str, str, list[str]]]:
    global _list, _due
    with _lock:
        if _list and time.monotonic() < _due:
            return _list
        try:
            rows = {urllib.parse.unquote(m["path"]): m["name"] for m in _LINE.finditer(_get("README.md"))}
            if not rows:
                raise AutoEqError("AutoEq's list is empty")
            _list = {path: (name, _plain(name), _words(name)) for path, name in rows.items()}
            _due = time.monotonic() + FRESH
        except AutoEqError:
            if not _list:
                raise
            _due = time.monotonic() + AGAIN
        return _list


def search(query: str, most: int = 8) -> list[dict[str, str]]:
    """The headphones whose name has every word of the query, first where each begins a word there, then the shorter
    names ("HD 600" is a Sennheiser HD 600 before a Denon AH-D600)."""
    words = _words(query)
    if not words:
        return []
    found = [(path, *names) for path, names in _headphones().items() if all(w in names[1] for w in words)]
    loose = {f[0]: sum(not any(own.startswith(w) for own in f[3]) for w in words) for f in found}
    found.sort(key=lambda f: (loose[f[0]], len(f[2]), f[2]))
    return [{"id": path, "name": name, "by": path.split("/")[0]} for path, name, *_ in found[:most]]


def filters(path: str) -> list[list[str | float]] | None:
    """A headphone's filters as [type, Hz, dB, Q]. None for one that is not in the list, so no other address is asked."""
    if path not in _headphones():
        return None
    text = _get(urllib.parse.quote(f"{path}/{path.rsplit('/', 1)[-1]} ParametricEQ.txt"))
    rows = [m for m in _FILTER.finditer(text) if m["kind"] in KINDS]
    if not rows:
        raise AutoEqError(f"AutoEq has no filters for {path}")
    return [[KINDS[m["kind"]], float(m["at"]), float(m["gain"]), float(m["q"])] for m in rows]
