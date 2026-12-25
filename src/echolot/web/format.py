"""Template filters."""

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

from markupsafe import Markup, escape

from echolot.library import artists


def num(n: int | None) -> str:
    return f"{n or 0:,}"


def size(b: int | None) -> str:
    b = b or 0
    return f"{b / 1e12:.2f} TB" if b >= 1e12 else f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


def pct(part: int, whole: int) -> int:
    """rounded down: 100 only when complete"""
    return 100 * part // whole if whole else 0


def share(part: int, whole: int) -> str:
    """rounded down, '< 0.1' for a tiny share"""
    if not whole:
        return "0.0"
    tenths = 1000 * part // whole
    return "< 0.1" if part and not tenths else f"{tenths / 10:.1f}"


def _span(s: float) -> str:
    if s < 3600:
        return f"{max(s, 60) // 60:.0f} min"
    if s < 86400:
        return f"{s / 3600:.0f} h" if s >= 36000 else f"{s / 3600:.1f} h".replace(".0 h", " h")
    return f"{s / 86400:.0f} d" if s >= 864000 else f"{s / 86400:.1f} d".replace(".0 d", " d")


def _parse(value: str | int) -> datetime:
    return datetime.fromtimestamp(value) if isinstance(value, int) else datetime.fromisoformat(value)


def ago(value: str | int | None) -> str:
    if not value:
        return "never"
    s = (datetime.now() - _parse(value)).total_seconds()
    return "just now" if s < 60 else f"{_span(s)} ago"


def until(value: str | int | None) -> str:
    if not value:
        return "–"
    s = (_parse(value) - datetime.now()).total_seconds()
    return "due now" if s < 60 else f"in {_span(s)}"


def minutes(rule: int | list[str] | None) -> str:
    if rule is None:
        return "off"
    if isinstance(rule, list):
        return _times(rule)
    return f"every {_span(rule * 60)}"


def _times(rule: list[str]) -> str:
    daily = [entry for entry in rule if " " not in entry]
    out = ["at " + ", ".join(daily)] if daily else []
    for days, _, at in (entry.partition(" ") for entry in rule if " " in entry):
        names = [day.capitalize() for day in days.split(",")]
        out.append(" and ".join(filter(None, (", ".join(names[:-1]), names[-1]))) + f" at {at}")
    return ", ".join(out)


def mmss(seconds: float | None) -> str:
    """– for none."""
    if not seconds:
        return "–"
    h, m, s = int(seconds) // 3600, int(seconds) // 60 % 60, int(seconds) % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


SOURCES = {"soulseek": "Soulseek", "youtube": "YouTube", "soundcloud": "SoundCloud", "spotify": "Spotify"}
SOURCES |= {"soundcloud-search": "SoundCloud", "manual": "By hand", "mitschnitt": "Mitschnitt"}
SOURCES |= {"bandcamp": "Bandcamp", "dropbox": "Dropbox", "deezer": "Deezer"}
SOURCES["echolot"] = "Echolot"  # Echolot's own lists (Downloads, Unreleased)
SOURCES["artist"] = "Artists"


def source(name: str | None) -> str:
    return SOURCES.get(name or "", (name or "").capitalize())


def span(seconds: float | None) -> str:
    return _span(seconds or 0)


def playtime(seconds: float | None) -> str:
    """'42 min', '2 h 15 min', from 10 h '31 h'."""
    minutes = round((seconds or 0) / 60)
    h, m = divmod(minutes, 60)
    if not h:
        return f"{m} min"
    return f"{h} h {m} min" if h < 10 and m else f"{h} h"


CURRENCIES = {"EUR": "{} €", "USD": "${}", "GBP": "£{}", "JPY": "¥{}"}  # others: "2.00 AUD"


def price(amount: float | None, currency: str = "", free: bool = False) -> str:
    if free or amount == 0:
        return "free"
    if amount is None:
        return ""
    return CURRENCIES.get(currency, "{} " + currency).format(f"{amount:.2f}").strip()


_SCORE = re.compile(r"\((0\.\d{2})\)")  # an audio comparison's score in a reason: "(0.62)"


def scores(text: str | None) -> str:
    """ "(0.62)" -> "(62 % alike)"."""
    return _SCORE.sub(lambda m: f"({round(float(m.group(1)) * 100)} % alike)", text or "")


def sentence(text: str | None) -> str:
    """Only the first letter changes ("fake FLAC": "Fake FLAC")."""
    return text[:1].upper() + text[1:] if text else ""


def breakable(text: str | None) -> Markup:
    """A word of 25 letters or more may break after - _ . / and every 15 letters (<wbr>, not copied)."""
    out = []
    for i, part in enumerate(re.split(r"(\S{25,})", text or "")):
        if i % 2:
            pieces = [p[j : j + 15] for p in re.split(r"(?<=[-_./])", part) for j in range(0, len(p), 15)]
            out.append(Markup("<wbr>").join(escape(p) for p in pieces if p))
        else:
            out.append(escape(part))
    return Markup("").join(out)


def width(text: str | None) -> int:
    """Width in Latin letters: a wide character counts two."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text or "")


_FEATURING = re.compile(r"(\s+(?:feat\.?|ft\.|featuring)\s+)", re.I)


def credit(artist: str | None, artists: str | Sequence[str] | None = None) -> list[tuple[str, bool]]:
    """A credit in parts: (name, True) or what joins two. Several platform credits are joined by commas; else
    `artist` is cut only at "feat.", never at "&", "," or "x": band names have those."""
    names = json.loads(artists) if isinstance(artists, str) else artists or []
    names = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
    if len(names) > 1:
        return [part for i, n in enumerate(names) for part in ((", ", False), (n, True))[not i :]]
    text = (artist or "").strip() or (names[0] if names else "")
    return [(part, i % 2 == 0) for i, part in enumerate(_FEATURING.split(text)) if part]


def credit_names(artist: str | None, artists: str | Sequence[str] | None = None) -> list[str]:
    return [text for text, name in credit(artist, artists) if name]


def artist_url(name: str) -> str:
    return "/artists/named?" + urlencode({"name": name})


def list_url(key: str) -> str:
    """The page of a list: a playlist's, an artist's, or all their songs (by:<name>)."""
    if aid := artists.artist_of(key):
        return f"/artists/{aid}"
    if key.startswith(artists.BY):
        return "/artists/named/songs?" + urlencode({"name": key.removeprefix(artists.BY)})
    return f"/lists/{key}"


FILTERS = {
    "list_url": list_url,
    "num": num,
    "size": size,
    "ago": ago,
    "until": until,
    "mmss": mmss,
    "minutes": minutes,
    "source": source,
}
FILTERS["sentence"] = sentence
FILTERS["scores"] = scores
FILTERS["width"] = width
FILTERS["breakable"] = breakable
FILTERS["filename"] = lambda path: (path or "").rsplit("/", 1)[-1]
FILTERS["fromjson"] = lambda text: json.loads(text) if text else []
FILTERS["span"] = span
FILTERS["price"] = price
FILTERS["playtime"] = playtime
FILTERS["artist_url"] = artist_url


OUTCOMES = {  # outcome in a job line -> (icon, tone), the word is the hover text
    "new": ("add", "ok"),
    "upgrade": ("arrow-up", "ok"),
    "linked": ("link", "ok"),
    "not found": ("search-off", ""),
    "interrupted": ("pause", "warn"),
    "failed": ("close", "bad"),
    "bad file": ("block", "bad"),
}
SAID = {"upgrade": "upgraded"}  # the word where the action's name reads wrong after a count
_COUNT = re.compile(r"(\d+)(?: of (\d+))?(?: ([a-z][\w '’()-]*))?", re.ASCII)  # "43 lists", "163 of 200 songs"


@dataclass(frozen=True)
class Fact:
    """A count or plain text."""

    n: int | None = None
    of: int | None = None
    label: str = ""
    icon: str = ""
    tone: str = ""


def _fact(part: str) -> Fact | None:
    if not (m := _COUNT.fullmatch(part)) or not (m[2] or m[3]):
        return None
    icon, tone = OUTCOMES.get(m[3] or "", ("", ""))
    return Fact(int(m[1]), int(m[2]) if m[2] else None, SAID.get(m[3] or "", m[3] or ""), icon, tone)


def facts(line: str | None, step: str = "") -> list[Fact]:
    """ "163 of 200 songs: 4 interrupted, 158 not found" in pieces. Clauses split at "; ", head at ": ". A part is
    counts only if every ", " piece is one (song names stay text). A head equal to the step name is dropped."""
    out = []
    for clause in (line or "").split("; "):
        head, colon, rest = clause.partition(": ")
        for part in (head, rest) if colon else (head,):
            pieces = [_fact(p) for p in part.split(", ")]
            out += [f for f in pieces if f] if all(pieces) else [Fact(label=part)]
    if out and step and out[0] == Fact(label=step):
        out = out[1:]
    return [f for f in out if f.n is not None or f.label]


FILTERS["facts"] = facts
