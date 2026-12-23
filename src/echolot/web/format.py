"""Template filters: numbers, sizes, times, schedules, prices, job lines."""

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode

from markupsafe import Markup, escape


def num(n: int | None) -> str:
    return f"{n or 0:,}"


def size(b: int | None) -> str:
    b = b or 0
    return f"{b / 1e12:.2f} TB" if b >= 1e12 else f"{b / 1e9:.1f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


def pct(part: int, whole: int) -> int:
    """Whole percent, rounded down (100 only when complete)."""
    return 100 * part // whole if whole else 0


def share(part: int, whole: int) -> str:
    """One decimal, rounded down (100.0 only when complete); '< 0.1' for a tiny non-zero share."""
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
    """'5 min ago' for a local ISO timestamp or unix time."""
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
    """'every 30 min', 'every 2 h', 'at 20:00, Sat and Sun at 15:00' or 'off'."""
    if rule is None:
        return "off"
    if isinstance(rule, list):
        return _times(rule)
    return f"every {_span(rule * 60)}"


def _times(rule: list[str]) -> str:
    """Fixed times in words: those of every day behind one "at", the others behind their days."""
    daily = [entry for entry in rule if " " not in entry]
    out = ["at " + ", ".join(daily)] if daily else []
    for days, _, at in (entry.partition(" ") for entry in rule if " " in entry):
        names = [day.capitalize() for day in days.split(",")]
        out.append(" and ".join(filter(None, (", ".join(names[:-1]), names[-1]))) + f" at {at}")
    return ", ".join(out)


def mmss(seconds: float | None) -> str:
    """3:05, an hour or more 1:58:20; – for none."""
    if not seconds:
        return "–"
    h, m, s = int(seconds) // 3600, int(seconds) // 60 % 60, int(seconds) % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


SOURCES = {"soulseek": "Soulseek", "youtube": "YouTube", "soundcloud": "SoundCloud", "spotify": "Spotify"}
SOURCES |= {"soundcloud-search": "SoundCloud", "manual": "By hand", "mitschnitt": "Mitschnitt"}
SOURCES |= {"bandcamp": "Bandcamp", "dropbox": "Dropbox", "deezer": "Deezer"}
SOURCES["echolot"] = "Echolot"  # the lists Echolot keeps itself (Downloads, the Unreleased lists)
SOURCES["artist"] = "Artists"  # the artists followed (library/artists)


def source(name: str | None) -> str:
    return SOURCES.get(name or "", (name or "").capitalize())


def span(seconds: float | None) -> str:
    return _span(seconds or 0)


def playtime(seconds: float | None) -> str:
    """A playlist's length: '42 min', '2 h 15 min', from 10 h on whole hours ('31 h', '612 h')."""
    minutes = round((seconds or 0) / 60)
    h, m = divmod(minutes, 60)
    if not h:
        return f"{m} min"
    return f"{h} h {m} min" if h < 10 and m else f"{h} h"


# a cover's address at another size where its site serves any (Spotify: three, by a code in the address)
_SPOTIFY_SIZES = {64: "4851", 300: "1e02", 640: "b273"}
_SPOTIFY_COVER = re.compile(r"^(https://i\.scdn\.co/image/ab67616d0000)(?:4851|1e02|b273)")
_ANY_SIZE = re.compile(r"^(https://(?:cdn-images\.dzcdn\.net/images/cover/|[^/]+\.mzstatic\.com/image/).+/)\d+x\d+")


def thumb(url: str | None, px: int) -> str:
    """A song's cover (song_releases.image) at about `px` pixels, so a row loads a small picture."""
    if not url:
        return ""
    if m := _SPOTIFY_COVER.match(url):
        code = _SPOTIFY_SIZES[min(_SPOTIFY_SIZES, key=lambda size: (size < px, abs(size - px)))]
        return m.group(1) + code + url[m.end() :]
    return _ANY_SIZE.sub(lambda m: f"{m.group(1)}{px}x{px}", url, count=1)


CURRENCIES = {"EUR": "{} €", "USD": "${}", "GBP": "£{}", "JPY": "¥{}"}  # others: "2.00 AUD"


def price(amount: float | None, currency: str = "", free: bool = False) -> str:
    """'free', '1.50 €', '$1.50', '2.00 AUD', or '1.50' while the currency is unknown."""
    if free or amount == 0:
        return "free"
    if amount is None:
        return ""
    return CURRENCIES.get(currency, "{} " + currency).format(f"{amount:.2f}").strip()


_SCORE = re.compile(r"\((0\.\d{2})\)")  # an audio comparison's score in a reason: "differs from the release (0.62)"


def scores(text: str | None) -> str:
    """A reason with its audio scores as shares: "(0.62)" -> "(62 % alike)"."""
    return _SCORE.sub(lambda m: f"({round(float(m.group(1)) * 100)} % alike)", text or "")


def sentence(text: str | None) -> str:
    """A badge's text in sentence case: its first letter capital, the rest as it is ("fake FLAC": "Fake FLAC")."""
    return text[:1].upper() + text[1:] if text else ""


def breakable(text: str | None) -> Markup:
    """A name that wraps even where a word of it is wider than its place (a long one without spaces, like
    Some_Song_Extended_Mix): a word of 25 letters or more may break after - _ . / and every 15 letters. Only there
    (<wbr>, nothing changes when it is copied); a shorter word stays whole, as the browser would keep it."""
    out = []
    for i, part in enumerate(re.split(r"(\S{25,})", text or "")):
        if i % 2:
            pieces = [p[j : j + 15] for p in re.split(r"(?<=[-_./])", part) for j in range(0, len(p), 15)]
            out.append(Markup("<wbr>").join(escape(p) for p in pieces if p))
        else:
            out.append(escape(part))
    return Markup("").join(out)


def width(text: str | None) -> int:
    """How wide a text shows, in Latin letters: a wide character (Chinese, Japanese, Korean, most emoji) counts two."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text or "")


_FEATURING = re.compile(r"(\s+(?:feat\.?|ft\.|featuring)\s+)", re.I)  # where a credit names who sings with them


def credit(artist: str | None, artists: str | Sequence[str] | None = None) -> list[tuple[str, bool]]:
    """A song's artists as shown, in parts: a name (True, its page: artist_url) or what joins two. The names the
    platform credits (`artists`: a list or its JSON) where it credits more than one, joined by commas; else
    `artist` as it is, cut only at a word like "feat.", never at "&", "," or "x": band names have those."""
    names = json.loads(artists) if isinstance(artists, str) else artists or []
    names = list(dict.fromkeys(n.strip() for n in names if n and n.strip()))
    if len(names) > 1:
        return [part for i, n in enumerate(names) for part in ((", ", False), (n, True))[not i :]]
    text = (artist or "").strip() or (names[0] if names else "")
    return [(part, i % 2 == 0) for i, part in enumerate(_FEATURING.split(text)) if part]


def credit_names(artist: str | None, artists: str | Sequence[str] | None = None) -> list[str]:
    """The names of a song's credit that lead to an artist's page (credit)."""
    return [text for text, name in credit(artist, artists) if name]


def artist_url(name: str) -> str:
    """The page of an artist by their name (web/artists.named): the followed artist's own where Echolot knows them."""
    return "/artists/named?" + urlencode({"name": name})


FILTERS = {"num": num, "size": size, "ago": ago, "until": until, "mmss": mmss, "minutes": minutes, "source": source}
FILTERS["sentence"] = sentence
FILTERS["scores"] = scores
FILTERS["width"] = width
FILTERS["breakable"] = breakable
FILTERS["fromjson"] = lambda text: json.loads(text) if text else []
FILTERS["span"] = span
FILTERS["price"] = price
FILTERS["playtime"] = playtime
FILTERS["thumb"] = thumb
FILTERS["artist_url"] = artist_url


OUTCOMES = {  # a song outcome in a job's line -> (icon, tone); the word is the hover text
    "new": ("add", "ok"),
    "upgrade": ("arrow-up", "ok"),
    "linked": ("link", "ok"),
    "not found": ("search-off", ""),
    "interrupted": ("pause", "warn"),
    "failed": ("close", "bad"),
    "bad file": ("block", "bad"),
}
SAID = {"upgrade": "upgraded"}  # an outcome's word where the action's name reads wrong after a count
_COUNT = re.compile(r"(\d+)(?: of (\d+))?(?: ([a-z][\w '’()-]*))?", re.ASCII)  # "43 lists", "163 of 200 songs"


@dataclass(frozen=True)
class Fact:
    """A piece of a job's line: a count (n [of a total] label, an outcome with its icon) or plain text."""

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
    """A job's line in pieces: "163 of 200 songs: 4 interrupted, 158 not found" is a count of a total and
    two outcomes. Clauses split at "; ", head and rest at ": "; a part is counts only if every ", " piece is
    one (song names stay text). A leading head equal to the step name is dropped (the tile shows it)."""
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
