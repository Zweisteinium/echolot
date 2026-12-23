"""A song search over several catalogues at once (Deezer, Apple Music, SoundCloud), their hits merged into one
list, best first. The same release from several sources is one result naming them all: an artist in common (a
source may name only the main one) and the same title key (rules.title_key: "(Original Mix)" goes, "Remix" or
"Extended" stays) within LENGTH seconds. A result ranks by how well its names match the search (match: typos and
half-typed words allowed) far above all else, then a little by each source's place for it and how many sources
suggest it, how well known it is, and whether its artist is in the library or followed (rank)."""

import difflib
import functools
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from echolot.library import rules

LENGTH = 3.0  # s: two hits of one song may differ this much (a fade, a silent second)
SOURCES = ("deezer", "apple", "soundcloud")  # the order their icons are shown in
WEIGHT = {"deezer": 1.0, "apple": 0.9, "soundcloud": 0.85}  # how much a top place counts per source
TOGETHER = 0.6  # the bonus per further source that suggests the same song
LONGEST = 20 * 60  # s: a longer upload is a DJ mix or a whole album, no song
INVISIBLE = "\u2800\u200b\u200c\u200d\u2060\ufeff"  # blanks some uploads pad names with
ARTISTS = re.compile(r"\s*[,;/]\s*|\s+(?:&|and|x|feat\.?|ft\.?|featuring|vs\.?|with)\s+", re.I)
TYPO = 0.75  # difflib ratio from which two words count as one with a typo ("levles", "avici")
PREFIX = 3  # letters a word typed so far needs to count as the start of a longer one ("trancem")
HEAVY = 8  # letters from which a word weighs no more (a long word counts more than "a" or "dj")
UNASKED = 0.05  # what a version the search does not ask for costs (a remix, a live take: the original first)
PARTS = {"pt", "ii", "iii", "iv"}  # version words of a part, no version for ranking (a part is another song)
NAMES_KEPT = 20_000  # names whose words match keeps (_names): a large library's songs, some 25 MB
SINGLE = re.compile(r"\s+-\s+(?:single|ep)$", re.I)  # what Apple Music adds to a single's name ("Paradise - Single")
# a song's score: how well its names match counts by far the most; the rest only orders like matches
MATCH, PLACES, KNOWN_WELL, IN_LIBRARY, FOLLOWED = 10.0, 0.8, 0.6, 0.4, 0.5


@dataclass
class Hit:
    """One catalogue's answer: position is its place in that source's list (0 first)."""

    source: str
    position: int
    artist: str
    title: str
    seconds: float = 0
    album: str = ""
    url: str = ""  # the song's page at the source
    preview: str = ""  # a short excerpt (Deezer, Apple Music: 30 s mp3)
    cover: str = ""
    year: str = ""
    known: float = 0  # how well known, 0 to 1 (Deezer's rank, SoundCloud's plays; Apple Music tells none)

    def __post_init__(self) -> None:
        self.artist, self.title = (" ".join(v.strip(INVISIBLE).split()) for v in (self.artist, self.title))

    @property
    def akeys(self) -> set[str]:
        """The full name's key and each artist's ("1luu, Happysadgirl & Aexhy": four keys)."""
        return rules.artist_keys(self.artist) | {k for a in ARTISTS.split(self.artist) if (k := rules.artist_key(a))}

    @property
    def tkey(self) -> str:
        return rules.title_key(self.title)

    @property
    def single(self) -> bool:
        """On the song's single: a release named as the song ("Paradise", "Paradise - Single")."""
        return bool(self.album) and rules.title_key(SINGLE.sub("", self.album)) == self.tkey


@dataclass
class Result:
    """A song as the sources suggest it: the best hit's names, every source's page."""

    hits: list[Hit] = field(default_factory=list)
    score: float = 0.0

    @property
    def best(self) -> Hit:
        return self.hits[0]

    @property
    def artist(self) -> str:
        """Deezer's main artist where Deezer has the song (Apple Music joins all its artists in one name), else the
        best hit's."""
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
        """The picture of a hit on the song's single (as the library's file gets it: library/covers), else the best
        hit's."""
        return next((h.cover for h in sorted(self.hits, key=lambda h: not h.single) if h.cover), "")

    @property
    def preview(self) -> str:
        return next((h.preview for h in self.hits if h.preview), "")

    @property
    def sources(self) -> list[Hit]:
        """One hit per source (its best placed), in SOURCES order: the icons and their links."""
        first: dict[str, Hit] = {}
        for h in sorted(self.hits, key=lambda h: h.position):
            first.setdefault(h.source, h)
        return [first[s] for s in SOURCES if s in first]


def same(a: Hit, b: Hit) -> bool:
    """The same song: a shared artist key, the same title key, lengths within LENGTH (or one unknown)."""
    if not a.tkey or a.tkey != b.tkey or not a.akeys & b.akeys:
        return False
    return not a.seconds or not b.seconds or abs(a.seconds - b.seconds) <= LENGTH


def merge(hits: Iterable[Hit]) -> list[Result]:
    """The hits as songs, best first. A hit joins the first result it is the same song as; a result's names
    are its best-placed hit's (a catalogue's tidy names before an uploader's)."""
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
    """The values' mean, each weighing as much as its word's letters (HEAVY at most); 0 without words."""
    weights = [min(len(w), HEAVY) for w in words]
    return sum(w * v for w, v in zip(weights, values, strict=True)) / sum(weights) if words else 0.0


def _like(typed: str, word: str) -> float:
    """How much `word` is the searched word `typed`: 1 the same, 0.9 its start (typed so far), else by the letters
    they share (a typo or two), 0 below TYPO; short words only the same or a start."""
    if typed == word:
        return 1.0
    if len(typed) >= PREFIX and word.startswith(typed):
        return 0.9
    if min(len(typed), len(word)) < 4 or 2 * min(len(typed), len(word)) < TYPO * (len(typed) + len(word)):
        return 0.0  # (nor when their lengths alone keep the ratio below TYPO: real_quick_ratio)
    same = difflib.SequenceMatcher(None, typed, word)
    ratio = same.ratio() if same.quick_ratio() >= TYPO else 0.0  # (the letters they share bound it: most words differ)
    return 0.95 * ratio if ratio >= TYPO else 0.0


@functools.lru_cache(maxsize=NAMES_KEPT)
def _names(artist: str, title: str) -> tuple[list[str], str, list[str], list[str], set[str]]:
    """What match reads of a result's names (not to be changed): the artist's words, the artist's name written as
    one word ("memphislk" for "Memphis LK"; "trancem" for "Trance M" only as a start), the words of both, those
    of the artist and the core title, the title's version words. Kept: Search and the search field ask again
    for the same names as a search is typed."""
    own = _words(artist)
    named = own + _words(rules.segments(title)[0])
    return own, rules.artist_key(artist), own + _words(title), named, rules.version_words(title) - PARTS


@functools.lru_cache(maxsize=256)
def _asked(query: str) -> tuple[list[str], set[str]]:
    """What match reads of a search (not to be changed): its words and its version words."""
    return _words(query), rules.version_words(query)


def match(query: str, artist: str, title: str = "") -> float:
    """How well names match a search, 0 to 1: mostly how much of the search they hold (each searched word's best
    like among the artist's and title's words, or the artist's name written as one word at most 0.9), a little
    how much of the artist and the core title the search names. A version it does not ask for costs UNASKED."""
    asked, wanted = _asked(query)
    if not asked:
        return 0.0
    own, joined, words, named, versions = _names(artist, title)
    best = [max([_like(q, w) for w in words] + [0.9 * _like(q, joined)]) for q in asked]
    typed = "".join(asked)  # (the artist's name, its last word typed half so far)
    typing = len(typed) >= PREFIX and joined.startswith(typed) and asked[-1] not in own
    covered = [(typing and n < len(own)) or max(_like(q, w) for q in asked) >= TYPO for n, w in enumerate(named)]
    held, share = _weighted(asked, best), _weighted(named, covered)
    unasked = bool(versions - wanted)
    return max(0.0, 0.8 * held + 0.2 * share - UNASKED * unasked)


def rank(results: list[Result], query: str, library: set[str], followed: set[str]) -> list[Result]:
    """The results by their score: MATCH times how well their names match the search, then a little their places
    in the sources (merge), how well known they are and whether their artist (by artist key) has songs in the
    library or is followed."""
    for r in results:
        akeys = {k for h in r.hits for k in h.akeys}
        places = min(r.score, 2.0) / 2.0
        boost = PLACES * places + KNOWN_WELL * max(h.known for h in r.hits)
        boost += IN_LIBRARY * bool(akeys & library) + FOLLOWED * bool(akeys & followed)
        r.score = MATCH * max(match(query, h.artist, h.title) for h in r.hits) + boost
    return sorted(results, key=lambda r: -r.score)


def steady(results: list[Result], shown: list[Result]) -> list[Result]:
    """`results` with the songs `shown` before in the order shown, at the places such songs have in `results`; the
    others keep theirs. Search's second answer adds a slow source's songs and moves none the user sees."""
    seen = {id(h): n for n, r in enumerate(shown) for h in r.hits}
    place = {id(r): min((seen[id(h)] for h in r.hits if id(h) in seen), default=-1) for r in results}
    again = iter(sorted((r for r in results if place[id(r)] >= 0), key=lambda r: place[id(r)]))
    return [next(again) if place[id(r)] >= 0 else r for r in results]


FANS, ARTIST_IN_LIBRARY, ARTIST_FOLLOWED = 0.03, 0.12, 0.15  # an artist's score beside match: per tenfold fans, ...
LIKELY = 0.6  # an artist named this well at least is shown


def rank_artists(found: list[dict], query: str, library: set[str], followed: set[str]) -> list[dict]:
    """Artists a search found (deezer.search_artists) named at least LIKELY well, best first: by how well their
    name matches (match), then a little by their fans and whether the library has their songs (by artist key) or
    the user follows them (Deezer id)."""
    scored = []
    for a in found:
        named = match(query, a["name"])
        if named >= LIKELY:
            boost = FANS * math.log10(1 + (a.get("fans") or 0)) + ARTIST_FOLLOWED * (a["id"] in followed)
            scored.append((named + boost + ARTIST_IN_LIBRARY * (rules.artist_key(a["name"]) in library), a))
    return [a for _, a in sorted(scored, key=lambda x: -x[0])]
