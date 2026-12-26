"""A song search over several catalogues (Deezer, Apple Music, SoundCloud), their hits merged and ranked."""

import difflib
import functools
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from echolot.library import rules

LENGTH = 3.0  # s: two hits of one song may differ this much
SOURCES = ("deezer", "apple", "soundcloud")  # order of their icons
WEIGHT = {"deezer": 1.0, "apple": 0.9, "soundcloud": 0.85}  # how much a top place counts per source
TOGETHER = 0.6  # bonus per further source with the same song
LONGEST = 20 * 60  # s: longer is a DJ mix or an album
INVISIBLE = "\u2800\u200b\u200c\u200d\u2060\ufeff"  # blanks some uploads pad names with
ARTISTS = re.compile(r"\s*[,;/]\s*|\s+(?:&|and|x|feat\.?|ft\.?|featuring|vs\.?|with)\s+", re.I)
TYPO = 0.75  # difflib ratio from which two words count as one with a typo
PREFIX = 3  # letters a half-typed word needs to count as the start of a longer one
HEAVY = 8  # letters from which a word weighs no more
UNASKED = 0.05  # cost of a version not searched for (remix, live)
PARTS = {"pt", "ii", "iii", "iv"}  # version words of a part, which is another song
NAMES_KEPT = 20_000  # names match keeps, some 25 MB for a large library
SINGLE = re.compile(r"\s+-\s+(?:single|ep)$", re.I)  # what Apple Music adds to a single's name
# the name match counts by far the most, the rest only orders like matches
MATCH, PLACES, KNOWN_WELL, IN_LIBRARY, FOLLOWED = 10.0, 0.8, 0.6, 0.4, 0.5


@dataclass
class Hit:
    source: str
    position: int
    artist: str
    title: str
    seconds: float = 0
    album: str = ""
    url: str = ""  # the song's page at the source
    preview: str = ""  # 30 s mp3
    cover: str = ""
    year: str = ""
    known: float = 0  # 0 to 1, Apple Music tells none

    def __post_init__(self) -> None:
        self.artist, self.title = (" ".join(v.strip(INVISIBLE).split()) for v in (self.artist, self.title))

    @property
    def akeys(self) -> set[str]:
        """The full name's key and each artist's."""
        return rules.artist_keys(self.artist) | {k for a in ARTISTS.split(self.artist) if (k := rules.artist_key(a))}

    @property
    def tkey(self) -> str:
        return rules.title_key(self.title)

    @property
    def single(self) -> bool:
        return bool(self.album) and rules.title_key(SINGLE.sub("", self.album)) == self.tkey


@dataclass
class Result:
    hits: list[Hit] = field(default_factory=list)
    score: float = 0.0

    @property
    def best(self) -> Hit:
        return self.hits[0]

    @property
    def artist(self) -> str:
        """Apple Music joins all artists in one name, so Deezer's main artist where it has the song."""
        return next((h.artist for h in self.sources if h.source == "deezer" and h.artist), self.best.artist)

    @property
    def title(self) -> str:
        return self.best.title

    @property
    def seconds(self) -> float:
        return next((h.seconds for h in self.hits if h.seconds), 0)

    @property
    def album(self) -> str:
        return next((h.album for h in self.hits if h.album), "")

    @property
    def year(self) -> str:
        return next((h.year for h in self.hits if h.year), "")

    @property
    def cover(self) -> str:
        return next((h.cover for h in sorted(self.hits, key=lambda h: not h.single) if h.cover), "")

    @property
    def preview(self) -> str:
        return next((h.preview for h in self.hits if h.preview), "")

    @property
    def sources(self) -> list[Hit]:
        first: dict[str, Hit] = {}
        for h in sorted(self.hits, key=lambda h: h.position):
            first.setdefault(h.source, h)
        return [first[s] for s in SOURCES if s in first]


def same(a: Hit, b: Hit) -> bool:
    if not a.tkey or a.tkey != b.tkey or not a.akeys & b.akeys:
        return False
    return not a.seconds or not b.seconds or abs(a.seconds - b.seconds) <= LENGTH


def merge(hits: Iterable[Hit]) -> list[Result]:
    """Best first. Hits join the first result they match, its names are the best placed hit's."""
    results: list[Result] = []
    songs = [h for h in hits if h.seconds <= LONGEST]
    for hit in sorted(songs, key=lambda h: (h.position, SOURCES.index(h.source) if h.source in SOURCES else 9)):
        home = next((r for r in results if any(same(hit, h) for h in r.hits)), None)
        if home is None:
            results.append(Result([hit]))
        else:
            home.hits.append(hit)
    for r in results:
        places = {s.source: s.position for s in r.sources}
        r.score = sum(WEIGHT.get(src, 0.5) / (1 + pos) for src, pos in places.items()) + TOGETHER * (len(places) - 1)
    return sorted(results, key=lambda r: -r.score)


def _words(s: str) -> list[str]:
    return rules.words(s).split()


def _weighted(words: list[str], values: list) -> float:
    weights = [min(len(w), HEAVY) for w in words]
    return sum(w * v for w, v in zip(weights, values, strict=True)) / sum(weights) if words else 0.0


def _like(typed: str, word: str) -> float:
    """1 the same, 0.9 `typed` is its start, else by shared letters (a typo), 0 below TYPO."""
    if typed == word:
        return 1.0
    if len(typed) >= PREFIX and word.startswith(typed):
        return 0.9
    if min(len(typed), len(word)) < 4 or 2 * min(len(typed), len(word)) < TYPO * (len(typed) + len(word)):
        return 0.0  # lengths alone keep the ratio below TYPO
    same = difflib.SequenceMatcher(None, typed, word)
    ratio = same.ratio() if same.quick_ratio() >= TYPO else 0.0  # a cheap upper bound, most words differ
    return 0.95 * ratio if ratio >= TYPO else 0.0


@functools.lru_cache(maxsize=NAMES_KEPT)
def _names(artist: str, title: str) -> tuple[list[str], str, list[str], list[str], set[str]]:
    """What match reads of a result (do not change it). The second item is the artist as one word ("memphislk"
    for "Memphis LK")."""
    own = _words(artist)
    named = own + _words(rules.segments(title)[0])
    return own, rules.artist_key(artist), own + _words(title), named, rules.version_words(title) - PARTS


@functools.lru_cache(maxsize=256)
def _asked(query: str) -> tuple[list[str], set[str]]:
    """Cached, do not change the result."""
    return _words(query), rules.version_words(query)


def match(query: str, artist: str, title: str = "") -> float:
    """0 to 1: mostly how much of the search the names hold, a little how much of artist and core title it names."""
    asked, wanted = _asked(query)
    if not asked:
        return 0.0
    own, joined, words, named, versions = _names(artist, title)
    best = [max([_like(q, w) for w in words] + [0.9 * _like(q, joined)]) for q in asked]
    typed = "".join(asked)  # the last word may be half typed
    typing = len(typed) >= PREFIX and joined.startswith(typed) and asked[-1] not in own
    covered = [(typing and n < len(own)) or max(_like(q, w) for q in asked) >= TYPO for n, w in enumerate(named)]
    held, share = _weighted(asked, best), _weighted(named, covered)
    unasked = bool(versions - wanted)
    return max(0.0, 0.8 * held + 0.2 * share - UNASKED * unasked)


def song_match(query: str, artists: list[str], title: str) -> float:
    """As match, but a search for the artist alone or the title alone is not judged by how long the other is, and one
    for the first artist not by the guests."""
    names = ", ".join(artists)
    return max(match(query, *asked) for asked in ((names, title), (names,), (artists[0],), ("", title)))


def known(songs: int, followed: bool, playlists: int) -> float:
    """What orders library songs that match alike: how many songs of the artist there are, following them, and how many
    playlists have the song. Below 0.08, the least a half-typed word costs."""
    return 0.012 * min(math.log10(1 + songs), 3) + 0.018 * followed + 0.008 * min(playlists, 3)


def rank(results: list[Result], query: str, library: set[str], followed: set[str]) -> list[Result]:
    """By name match, then places, popularity, in library, followed."""
    for r in results:
        akeys = {k for h in r.hits for k in h.akeys}
        places = min(r.score, 2.0) / 2.0
        boost = PLACES * places + KNOWN_WELL * max(h.known for h in r.hits)
        boost += IN_LIBRARY * bool(akeys & library) + FOLLOWED * bool(akeys & followed)
        r.score = MATCH * max(match(query, h.artist, h.title) for h in r.hits) + boost
    return sorted(results, key=lambda r: -r.score)


def steady(results: list[Result], shown: list[Result]) -> list[Result]:
    """Keeps songs already `shown` in their order, so a slow source's late answer moves none the user sees."""
    seen = {id(h): n for n, r in enumerate(shown) for h in r.hits}
    place = {id(r): min((seen[id(h)] for h in r.hits if id(h) in seen), default=-1) for r in results}
    again = iter(sorted((r for r in results if place[id(r)] >= 0), key=lambda r: place[id(r)]))
    return [next(again) if place[id(r)] >= 0 else r for r in results]


FANS, ARTIST_IN_LIBRARY, ARTIST_FOLLOWED = 0.03, 0.12, 0.15  # artist score beside match, FANS per tenfold fans
LIKELY = 0.6  # an artist named this well at least is shown


def rank_artists(found: list[dict], query: str, library: set[str], followed: set[str]) -> list[dict]:
    """Artists named at least LIKELY well, best first."""
    scored = []
    for a in found:
        named = match(query, a["name"])
        if named >= LIKELY:
            boost = FANS * math.log10(1 + (a.get("fans") or 0)) + ARTIST_FOLLOWED * (a["id"] in followed)
            scored.append((named + boost + ARTIST_IN_LIBRARY * (rules.artist_key(a["name"]) in library), a))
    return [a for _, a in sorted(scored, key=lambda x: -x[0])]
