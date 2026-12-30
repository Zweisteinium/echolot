"""Is this the same song? The matching rules: library lookup, download check (identify), search results
(prejudge) and search terms. Pure functions.

Same song = same artist (the first of several counts too) + same title without noise that does not change the
recording + length within max(10 s, 4 %) when both are known. Version words (Remix, VIP, Pt. 2, ...) stay in the
title: "Glow" and "Glow - X Remix" differ. A DJ-mix cut ("Song (Mixed)") is the song itself, at any length.
"""

import functools
import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping

# ---- normalisation

_LETTERS = str.maketrans(
    {
        "ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ß": "ss", "ł": "l",
        "Ł": "l", "đ": "d", "Đ": "d", "þ": "th", "Þ": "th", "ı": "i", "$": "s",  # Ke$ha, A$AP
    }
)  # fmt: skip


def fold(s: str | None) -> str:
    """Lower case without accents. Other scripts stay: an ASCII fold would erase "СВЕТЛАНА"."""
    s = (s or "").translate(_LETTERS)
    if s.isascii():
        return s.lower()
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def tidy_name(s: str | None) -> str:
    """A name as written, for songs and tags."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s or "")).strip()


def clean_name(s: str | None) -> str:
    """File and folder safe name."""
    s = unicodedata.normalize("NFC", s or "").replace("/", " ").replace("\\", " ")
    s = re.sub(r'[:*?"<>|]', " ", s)
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return s or "Unknown"


_ARTIST_SEP = re.compile(r"\s*[,;/]\s*|\s+(?:&|x|feat\.?|ft\.?|featuring|vs\.?)\s+", re.I)


def first_artist(a: str | None) -> str:
    return _ARTIST_SEP.split((a or "").strip())[0].strip()


@functools.lru_cache(maxsize=1 << 18)  # cached: the library's names come by again and again
def artist_key(a: str | None) -> str:
    return re.sub(r"[\W_]+", "", fold(a).replace("&", "and"))


PART_BYTES = 105  # per artist or title: two, a suffix and a temporary name fit into 255 bytes
_CUT_AT = re.compile(r"\s*[(\[{•]|\s+(?:feat|ft|featuring)\b", re.I)  # title_key may drop what follows, mark and all


@functools.lru_cache(maxsize=1 << 18)
def file_part(s: str | None) -> str:
    """An artist or title in a library file name. A cut name, or one of forbidden signs alone ("?"), carries a
    digest of the whole name so two of them stay two."""
    name, whole = clean_name(s), tidy_name(s)
    nameless = name == "Unknown" and whole.casefold() not in ("", "unknown")
    if len(data := name.encode()) <= PART_BYTES and not nameless:
        return name
    mark = hashlib.sha256((artist_key(whole) or whole).encode()).hexdigest()[:6]
    text = data[: PART_BYTES - 8].decode("utf-8", "ignore")
    return f"{_CUT_AT.split(text)[0].rstrip()} ~{mark}".strip()


def artist_keys(a: str | None) -> set[str]:
    """Full name and first artist ("Above & Beyond" -> {aboveandbeyond, above})."""
    return {k for k in (artist_key(a), artist_key(first_artist(a))) if k}


# Words that mark another recording of a song: request and download must agree on them.
VERSION_WORDS = {
    "remix", "remixed", "rmx", "live", "acoustic", "instrumental", "inst", "slowed", "sped",
    "nightcore", "reverb", "cover", "karaoke", "vip", "bootleg", "mashup", "rework", "flip",
    "remake", "reprise", "unplugged", "demo", "acapella", "orchestral", "piano", "lofi", "8d",
    "medley", "tribute", "dub", "megamix", "pt", "ii", "iii", "iv",
    # these treatments keep a song's length
    "cappella", "capella", "acappella", "accapella", "isolated", "stripped", "session", "sessions", "concert",
    "outtake", "rehearsal", "boosted", "refix", "daycore", "chopped", "screwed", "drumless", "reworked",
}  # fmt: skip
# a bracket starting with one names a version, never a catalog number or id
_VERSIONISH = "|".join(sorted(VERSION_WORDS | {"edit", "mix", "version"}))
_NO_VERSION = f"(?!{_VERSIONISH})"
_MIX_CUT_RE = r"[\(\[]\s*mixed\s*[\)\]]|\s+-\s+mixed\s*$"
_NOISE = [
    r"[\(\[\{]\s*(?:free\s*(?:dl|d/l|download)|freel\s*dl|free|out\s*now|premiere|official(?:\s+(?:4k|hd))?"
    r"(?:\s+(?:audio|video|music\s+video|lyrics?\s+video|visuali[sz]er))?(?:\s+(?:4k|hd|hq))?|lyrics?\s+video"
    # om: Original Mix
    r"|visuali[sz]er|lyrics?|audio|4k|hq|hd|explicit|clean|original(?:\s+(?:mix|version))?|om)\s*[\)\]\}]",
    # catalog numbers
    rf"\[\s*{_NO_VERSION}[a-z]{{2,8}}\s?-?\d{{2,5}}\s*\]",
    r"[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]",
    r"\s+(?:feat|ft|featuring)\.?\s[^\-\(\[]*(?=[\(\[]|$)",
    r"[\(\[]\s*prod(?:uced)?\.?\s[^\)\]]*[\)\]]",
    # a video's or label's decoration, unless it names a version
    rf"[\(\[](?![^\)\]]*\b(?:{_VERSIONISH})\b)[^\)\]]*\b(?:release|video|musikvideo|clip|\d{{3,4}}p)\b[^\)\]]*[\)\]]",
    r"(?<=[\(\[])\s*official\s+(?=(?:remix|mix|edit|version)\b)",
    r"\s+[|\u2022]\s.*$",  # a series or channel after the title
    r"\s+(?:official\s+(?:music\s+)?|music\s+|offizielles\s+(?:musik)?)video\s*$",
    r"\s+-\s+youtube\s*$|\s+out\s+now\s*$",
    r"\s+[a-z]{2,5}\d{3,6}\s*$",  # catalog number: "... MH1644"
    r"\s+-\s+original(?:\s+(?:mix|version))?\s*$",
    r"\s+-\s+free\s*(?:dl|download)\s*$",
    r"\s+\*?free\s+(?:dl|download)\*?\s*$",
    r"[\(\[]\s*(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*[\)\]]",
    r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$",
    # ids and catalog numbers: [///A001], [2157720717]
    rf"\[\s*{_NO_VERSION}[/\\\-_#]*[a-z]{{0,6}}[/\\\-_#\s]*\d{{3,}}\s*\]",
    r"_\d{6,}\b",  # upload id glued to the title
    r"[\(\[]\s*(?:clean|dirty|explicit)\s*[\)\]]",  # DJ-pool tags
    r"\s+(?:clean|dirty)(?=\s+\d{1,2}[ab]\s+\d{2,3}\s*$|\s*$)",
    r"\s+\d{1,2}[ab]\s+\d{2,3}\s*$",  # DJ-pool Camelot key and BPM: "1A 132"
    r"[\(\[][^a-z0-9\(\)\[\]]+[\)\]]",  # brackets without Latin letters (translations)
    _MIX_CUT_RE,
]
_MIX_CUT = re.compile(_MIX_CUT_RE, re.I)


def mix_cut(title: str | None) -> bool:
    """A cut from a continuous DJ mix: 1-4 minutes with transitions, never released alone, so no length
    checks."""
    return bool(_MIX_CUT.search(title or ""))


def release_title(title: str | None) -> str:
    """The title without a DJ-mix cut marker."""
    return re.sub(r"\s+", " ", _MIX_CUT.sub("", title or "")).strip()


_FEAT = re.compile(
    r"[\(\[]\s*(?:feat|ft|featuring|with)\.?\s([^\)\]]*)[\)\]]|\s(?:feat|ft|featuring)\.?\s([^\-\(\[]*)$", re.I
)


def feat_keys(t: str | None) -> set[str]:
    """Artist keys of a title's featured artists."""
    names = [n for m in _FEAT.finditer(t or "") for n in m.groups() if n]
    return {k for n in names for a in re.split(r"\s*(?:,|&|\band\b|\bx\b)\s*", n, flags=re.I) if (k := artist_key(a))}


def same_feat(a: str | None, b: str | None) -> bool:
    """Titles that both credit featured artists must share one, else they are two recordings."""
    fa, fb = feat_keys(a), feat_keys(b)
    return not fa or not fb or bool(fa & fb)


@functools.lru_cache(maxsize=1 << 18)
def title_key(t: str | None) -> str:
    s = fold(t).replace("&", " and ")
    prev = None
    while prev != s:
        prev = s
        for pat in _NOISE:
            s = re.sub(pat, " ", s, flags=re.I)
    s = re.sub(r"[\W_]+", " ", s).strip()
    return re.sub(r"\bpart\b", "pt", s)


def same_length(a: float | str | None, b: float | str | None) -> bool:
    a, b = float(a or 0), float(b or 0)
    return not a or not b or abs(a - b) <= max(10.0, 0.04 * max(a, b))


def same_recording(a: Mapping | None, b: Mapping | None) -> bool:
    """One recording: the same ISRC, else the same artist and title within 2 s."""
    if a is None or b is None:
        return False
    if a["isrc"] and b["isrc"]:
        return a["isrc"] == b["isrc"]
    same_title = fold(release_title(a["title"])) == fold(release_title(b["title"]))
    same_names = fold(a["artist"]) == fold(b["artist"]) and same_title
    return same_names and abs((a["length"] or 0) - (b["length"] or 0)) <= 2


def norm_key(key: str | None) -> str:
    """Sockseek writes 'spotify:track:<id>' for our key 'spotify:<id>'."""
    return re.sub(r"^spotify:track:", "spotify:", key or "")


_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"  # kana and Han, not Hangul: Korean spaces words
_CJK_GAP = re.compile(rf"(?<=[{_CJK}]) (?=[{_CJK}])")


@functools.lru_cache(maxsize=1 << 16)  # the search, albums and lists ask for the same names again and again
def words(s: str | None) -> str:
    """' w1 w2 ' for whole-word 'contains' checks. Apostrophes go, and spaces between Chinese or Japanese
    characters, which are written with or without."""
    s = re.sub(r"['’`´]", "", fold(s)).replace("&", " and ")
    return " " + _CJK_GAP.sub("", re.sub(r"[\W_]+", " ", s).strip()) + " "


_TRACK_NO = re.compile(r"^\s*(?:(?:cd|disc|disk)[\s\-_]?\d{1,2}|\d{1,2}-\d{1,3}|[a-z]?\d{1,4})[\s.\-_)]+(?=\S)", re.I)


def _strip_track_no(s: str) -> str:
    return _TRACK_NO.sub("", s)


# ---- is this download the song?


def non_latin(s: str | None) -> bool:
    """Has letters of a non-Latin script: Spotify may know the name in English as well."""
    return any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in s or "")


def artist_words(artist: str, aliases: Iterable[str] = ()) -> list[str]:
    """The artist's and aliases' whole-word forms: full name, first artist, without a suffix like "(Brazil)"."""
    forms: set[str] = set()
    for name in [artist, *aliases]:
        base = re.sub(r"\s*\([^)]*\)\s*$", "", name or "")
        forms |= {words(name).strip(), words(first_artist(name)).strip(), words(base).strip()}
    return [w for w in forms if w]


def tolerance(source: str | None) -> int:
    """Seconds a download's length may differ: videos have intros."""
    return 3 if source == "soulseek" else 6


def identify(
    artist: str,
    title: str,
    tag_artists: Iterable[str] = (),
    tag_title: str = "",
    file_name: str = "",
    folders: Iterable[str] = (),
    dur: float = 0,
    length: float = 0,
    tol: float = 3,
    aliases: Iterable[str] = (),
) -> tuple[str | None, str]:
    """Is this download <artist> - <title>? Returns (match, reason). 'exact': the artist in tags or names, the title
    tag or file name (never a folder: the album) gives the title. 'probable': core title and version words agree
    and the length is within `tol`, so a listener may have to tell. None: neither."""
    want = artist_words(artist, aliases)
    texts = [t for t in [*tag_artists, file_name, *folders] if t]

    def has_artist(x: str) -> bool:
        return any(f" {w} " in words(x) for w in want)

    if not want or not any(has_artist(t) for t in texts):
        return None, f"artist '{artist}' not in {texts}"
    tk = title_key(title)
    known = set(" ".join(want).split())
    readings = {
        "tags": _readings(tag_title, has_artist) if tag_title else [],
        "file name": _readings(file_name, has_artist) if file_name else [],
    }
    # the file name can name a version the tags leave out
    if c := other_version(title, readings["file name"], known, want):
        return None, f"file name '{c}' {OTHER_VERSION} than '{title}'"
    own = _own(title, want)
    credited = any(without_own(x, own) != x for x in (tag_title, file_name) if x)
    for source, names in readings.items():
        if tk and not credited and any(title_key(c) == tk and same_feat(c, title) for c in names):
            return "exact", source
    names = readings["tags"] + readings["file name"]
    if c := other_version(title, names, known, want, alike=True):
        return None, f"'{c}' {OTHER_VERSION} than '{title}'"
    if not (dur and length and abs(dur - float(length)) <= tol):
        return None, (
            f"title '{title}' is neither tag '{tag_title}' nor file name '{file_name}' "
            f"(a probable match needs the length within {tol:.0f} s: {dur or 0:.0f} s, "
            f"wanted {float(length or 0):.0f} s)"
        )
    if c := probable(title, names, known, want):
        if credited:
            return "probable", f"probable: '{c}' credits the song's own artist, length within {tol:.0f} s"
        if extra := added(title, c, known):  # (Tiny Desk), (Vocals Only): maybe another take
            return "probable", f"probable: '{c}' has the core title, but adds '{extra[0]}'; length within {tol:.0f} s"
        return "probable", f"probable: '{c}' {CORE_TITLE}, length within {tol:.0f} s"
    if c := probable(title, names, known, want, alike=True):
        return "probable", f"probable: '{c}' {NAMED_ALIKE}, length within {tol:.0f} s"
    return None, (
        f"title '{title}': no reading of tag '{tag_title}' or file name '{file_name}' "
        "has the same core title and version"
    )


UNLIKE_COPY = "unlike your copy"  # audio check of a FLAC upgrade against the lossy copy
OTHER_VERSION = "names another version"  # a remix, live take, ... of the song
# a probable match by the core title is filed from a search without review (all but 2 of 25 were confirmed as
# they were), unless it credits the song's own artist
CORE_TITLE = "has the core title, the same version words"
_FILLER = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "my", "me", "you", "i", "is", "it", "no", "s"}
_FILLER |= {"op", "d"}  # opus, Deutsch catalogue
_FILLER |= {"bwv", "hob", "major", "minor", "flat", "sharp"}  # classical keys and catalogue


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def shares_title(title: str, artists: Iterable[str], names: Iterable[str]) -> bool:
    """A core word of the title is in the names, also singular or run together. True for a title without such
    words."""
    core = segments(release_title(title))[0] or title
    own = {w for a in artists if a for w in words(a).split()}
    want = [_stem(w) for w in words(core).split() if w not in _FILLER and w not in own] or words(core).split()
    have = {_stem(w) for w in words(" ".join(n for n in names if n)).split()}
    joined = "".join(words(" ".join(n for n in names if n)).split())
    return not want or any(w in have or (len(w) >= 4 and w in joined) for w in want)


def hopeless(why: str, audio_differs: bool, title: str, artists: Iterable[str], names: Iterable[str]) -> bool:
    """A title miss that is no near miss either: other audio, or no word of the title in the names. Review
    discarded all 93 such downloads (to 2026-11-25), so they are neither kept nor shown."""
    return why.startswith("title '") and (audio_differs or not shares_title(title, artists, names))


_DASHES = re.compile(r"\s+[–—~]\s+")  # e.g. video titles: "Song ~ 'Label'"
# in 'Album - 07 - Title' the title follows the number, the album is never the title
_ALBUM_TRACK = re.compile(r"^(.+?) - (?:\d{1,2}-\d{1,3}\.?|\d{1,3}\.? -) (.+)$")
_QUOTED = re.compile(r'["“]([^"”]{2,})["”]')


def _readings(name: str, has_artist: Callable[[str], bool]) -> list[str]:
    """Plain-title readings of a tag title or file name: without track numbers and artist prefixes, reversed,
    after an album number, quoted, or dash-joined scene names ("02-solo_viking-war_harangue-grp")."""
    out: list[str] = []

    def add(x: str) -> None:
        if x and x not in out:
            out.append(x)

    if m := re.match(r"^[^_]+_[^_]+_\d{1,3}_(.+)$", name):
        add(m.group(1).replace("_", " "))
    scene = bool(re.fullmatch(r"[a-z0-9_\-().&'!]+", name))
    name = name.replace("_-_", " - ").replace("_", " ") if name.count("_") > 2 else name
    name = re.sub(r"(?<=\w)- (?=\w)", " - ", _DASHES.sub(" - ", name))
    for quoted in _QUOTED.findall(re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", name)):  # not 'From "Film"'
        add(quoted.strip())
    for rest in (name, _strip_track_no(name)):
        add(rest)
        while " - " in rest:
            head, tail = rest.split(" - ", 1)
            if not has_artist(head):
                if has_artist(tail) and set(_vwords(tail)) & OWN_WORDS:
                    add(tail)
                break
            rest = tail
            add(rest)
            add(_strip_track_no(rest))
            if scene:
                add(re.sub(r"(?<=\S)-[^\s-]+$", "", rest))  # group tag: "in flames-zzzz"
        if m := _ALBUM_TRACK.match(rest):
            add(m.group(2))
        if " : " in rest:
            add(rest.split(" : ", 1)[1])
        if " - " in rest:
            head, tail = rest.rsplit(" - ", 1)
            if has_artist(tail):
                add(head)
        parts = [x.strip() for x in re.split(r"\s*-\s*", rest)]
        for i in range(1, len(parts)):  # scene releases
            if not has_artist("-".join(parts[:i])):
                continue
            tail = parts[i:]
            add(" - ".join(tail))
            if len(tail) > 1 and (scene or tail[-1].isdigit()):
                add(" - ".join(tail[:-1]))
    return [x for x in out if not _ALBUM_TRACK.match(x)]


# words that name no other recording (an edit or extended mix differs in length, which is checked)
PLAIN_WORDS = {
    "original", "radio", "extended", "club", "album", "single", "edit", "mix", "version",
    "remaster", "remastered", "mono", "stereo", "explicit", "clean", "dirty", "short", "long",
    "full", "unmixed", "mixed", "official", "video", "audio", "music", "lyric", "lyrics",
    "visualizer", "visualiser", "4k", "hd", "hq", "upgrade", "prod", "feat", "ft", "featuring",
    "with", "x", "and", "vs", "by", "von", "und", "a", "the", "at", "in", "on", "of", "from",
    "for", "to", "de", "der", "die", "das", "deluxe", "anniversary", "expanded", "bonus",
}  # fmt: skip
_MARKERS = VERSION_WORDS | {"mix", "edit", "version", "vers", "edition"}  # a segment with one names a variant
# "- HIGH TEKK REMIX" by High Tekk is the song as released, the list leaving the word out
OWN_WORDS = {"remix", "remixed", "rmx", "bootleg", "rework", "flip", "remake"}
_SEGMENT = re.compile(r"[\(\)\[\]\{\}|•]|\s+[-–—~]\s+|\s+//\s+|\s+(?=(?:feat|ft|featuring|prod)\.?\s)", re.I)


def segments(title: str | None) -> tuple[str, list[str]]:
    """Splits at brackets, dashes and credits: (core title, [segments])."""
    parts = [p.strip() for p in _SEGMENT.split(title or "") if p and p.strip()]
    return (parts[0], parts[1:]) if parts else ("", [])


def version_words(title: str | None) -> set[str]:
    """The title's words that mark another recording."""
    return set(_vwords(title or "")) & VERSION_WORDS


def _vwords(s: str) -> list[str]:
    # "lo fi" as 'lofi', 'part' as 'pt' as title_key does
    out: list[str] = []
    for w in words(s).split():
        if w == "fi" and out and out[-1] == "lo":
            out[-1] = "lofi"
        else:
            out.append("pt" if w == "part" else w)
    return out


def _named(segs: list[str], known: set[str]) -> set[str]:
    """Words naming a variant ("RL Grime" in "(RL Grime Remix)") that are not in `known`."""
    return {
        w
        for seg in segs
        if set(_vwords(seg)) & _MARKERS
        for w in _vwords(seg)
        if w not in PLAIN_WORDS and w not in VERSION_WORDS and w not in known and not w.isdigit()
    }


def own_credit(seg: str, own: Iterable[str]) -> bool:
    """A segment crediting only the song's own artist (`own`: artist_words) with a version word."""
    w, phrases = words(seg), list(own)
    rest = set(_vwords(seg)) - set(" ".join(phrases).split())
    return any(f" {p} " in w for p in phrases) and bool(rest & OWN_WORDS) and rest <= OWN_WORDS | PLAIN_WORDS


def without_own(name: str, own: Iterable[str]) -> str:
    """The name without segments crediting the song's own artist."""
    head, segs = segments(name)
    keep = [s for s in segs if not own_credit(s, own)]
    return name if len(keep) == len(segs) else " ".join([head, *(f"({s})" for s in keep)])


def _own(title: str, own: Iterable[str]) -> list[str]:
    """Own credits count as the song only when the request names no version."""
    return [] if set(_vwords(title)) & VERSION_WORDS else list(own)


def _head(title: str, own: Iterable[str]) -> tuple[str, list[str]]:
    """segments() of a requested title, without a leading segment that is the artist."""
    head, tail = segments(title)
    return (tail[0], tail[1:]) if tail and words(head).strip() in set(own) else (head, tail)


def other_version(
    title: str, names: list[str], artist_words_: set[str], own: Iterable[str] = (), alike: bool = False
) -> str | None:
    """The first name with the requested core title (`alike`: or one named alike) that names a version or variant
    the request lacks."""
    head, _ = _head(title, own)
    core, want_all = title_key(head), set(_vwords(title))
    own = _own(title, own)
    for name in names:
        c = without_own(name, own)
        c_head, c_tail = segments(c)
        if (
            core
            and (title_key(c_head) == core or (alike and alike_names(c_head, head)))
            and (
                (set(_vwords(c)) & VERSION_WORDS) - want_all - artist_words_
                or _named(c_tail, want_all | artist_words_)
                or not same_feat(c, title)
            )
        ):
            return name
    return None


_CREDIT_SEG = re.compile(r"(?:feat|ft|featuring|prod|with)\b", re.I)


def added(title: str, name: str, known: set[str]) -> list[str]:
    """The segments of a download's name that add unknown words ("Tiny Desk"): then it is no core-title match."""
    want = set(_vwords(title))
    out = []
    for seg in segments(name)[1]:
        if _CREDIT_SEG.match(seg.strip()):
            continue
        if [w for w in _vwords(seg) if w not in want | PLAIN_WORDS | known and not w.isdigit()]:
            out.append(seg)
    return out


def probable(
    title: str, names: list[str], artist_words_: set[str], own: Iterable[str] = (), alike: bool = False
) -> str | None:
    """The first reading that is probably the title: same core title (`alike`: or named alike), same version words,
    a variant only if the request names it."""
    head, tail = _head(title, own)
    core, want_all = title_key(head), set(_vwords(title))
    if not core:
        return None
    need = _named(tail, set())  # remixers etc. the request names must be in the download
    own = _own(title, own)
    for name in names:
        c = without_own(name, own)
        c_head, c_tail = segments(c)
        have_all = set(_vwords(c))
        if (
            (title_key(c_head) == core or (alike and alike_names(c_head, head)))
            and have_all & VERSION_WORDS == want_all & VERSION_WORDS
            and need <= have_all
            and not _named(c_tail, want_all | artist_words_)
            and same_feat(c, title)
        ):
            return name
    return None


# filed for review, never as exact
NAMED_ALIKE = "is named alike"
_AND = {"and", "und", "n", "un", "et"}  # "un": dialect


def _same_word(a: str, b: str) -> bool:
    """The same word, up to 3 letters longer ("Dream", "Dreams"), or long words with the same first 5 letters.
    Numbers and short words only as they are: "Love" is not "Lover"."""
    if a == b:
        return True
    if a.isdigit() or b.isdigit() or min(len(a), len(b)) < 5:
        return False
    short = min(len(a), len(b))
    common = next((i for i, (p, q) in enumerate(zip(a, b, strict=False)) if p != q), short)
    return (common == short and abs(len(a) - len(b)) <= 3) or (common >= 5 and short >= 7)


def alike_names(a: str, b: str) -> bool:
    """Two core titles naming one song: run together or not, "and" in any form, at most one word in another form,
    or the shorter one (2 words beyond filler, not "Without You" in "Without You~Me") a run within the longer.
    Numbers must agree, years aside."""
    x, y = ([w for w in title_key(t).split() if w not in _AND] for t in (a, b))
    if not x or not y or "".join(x) == "".join(y):
        return bool(x and y)
    short, long_ = sorted((x, y), key=len)
    kept = [w for w in short if w not in _FILLER]
    if len(short) < 2 or len(long_) - len(short) > len(short) or (len(long_) > len(short) and len(kept) < 2):
        return False
    for i in range(len(long_) - len(short) + 1):
        pairs = list(zip(short, long_[i : i + len(short)], strict=True))
        if all(_same_word(p, q) for p, q in pairs) and sum(p != q for p, q in pairs) <= 1:
            rest = long_[:i] + long_[i + len(short) :]
            return not any(w.isdigit() and not re.fullmatch(r"(?:19|20)\d\d", w) for w in rest)
    return False


def version_named(title: str, name: str, known: Iterable[str] = ()) -> str:
    """The segments of a download's name that make it another version of the title, '' if none."""
    want, known = set(_vwords(title)), set(known)
    found = [x for x in segments(name)[1] if (set(_vwords(x)) & VERSION_WORDS) - want or _named([x], want | known)]
    return ", ".join(found)


# ---- search results before download

ACCEPT, UNKNOWN, REJECT = "accept", "unknown", "reject"


def prejudge(
    artist: str,
    title: str,
    path: str,
    length: float = 0,
    wanted: float = 0,
    strict_artist: bool = True,
    blocked: Iterable[str] = (),
    loosened: bool = False,
    aliases: Iterable[str] = (),
) -> tuple[str, int, str]:
    """Judge a search result before download: (verdict, rank, reason), rank 0 best. Only certainties reject.
    `loosened` searches bring anything by the artist, so they demand more."""
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    name = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", parts[-1]) if parts else ""
    # the artist is often a few folders up
    folders = parts[:-1]
    if name in set(blocked):
        return REJECT, 9, "marked wrong in review"
    if wanted and length and not mix_cut(title) and not same_length(length, wanted):
        return REJECT, 9, f"length {length:.0f} s, wanted {wanted:.0f} s"
    want = artist_words(artist, aliases)

    def has_artist(x: str) -> bool:
        return any(f" {w} " in words(x) for w in want)

    artist_seen = any(has_artist(t) for t in [name, *folders])
    if not artist_seen and strict_artist:
        return REJECT, 9, "artist not in the path"
    known = set(" ".join(want).split())
    names = _readings(name, has_artist)
    if c := other_version(title, names, known, want):
        return REJECT, 9, f"'{c}' {OTHER_VERSION}"
    versions = set(_vwords(title)) & VERSION_WORDS
    core = title_key(segments(title)[0])
    cores = [c for c in names if title_key(segments(c)[0]) == core]
    if versions and cores and not any(versions <= set(_vwords(c)) for c in cores):
        return REJECT, 9, f"the file name lacks '{' '.join(sorted(versions))}' (another recording)"
    tk = title_key(title)
    exact = bool(tk) and any(title_key(c) == tk and same_feat(c, title) for c in names)
    close = exact or bool(length and wanted and abs(length - wanted) <= 3 and probable(title, names, known, want))
    if not artist_seen:  # the tags must name the artist
        if close:
            return UNKNOWN, 2, "title in the file name, artist unseen"
        return REJECT, 9, "neither artist nor title in the path"
    if exact:
        return ACCEPT, 0, "exact"
    if close:
        return ACCEPT, 1, "probable"
    if not any(named(artist, t) for t in [name, *folders]):
        return REJECT, 9, "the artist only as part of another name"
    if loosened and not length:
        return REJECT, 9, "title not in the file name, length unknown"
    return UNKNOWN, 2, "title not in the file name"


_NAME_SEP = re.compile(r"\s+(?:-|–|—|&|x|vs\.?|feat\.?|ft\.?|featuring|with|and|und)\s+|\s*[,;/+|()\[\]{}]\s*|_", re.I)


def named(artist: str, text: str) -> bool:
    """The artist as a name of its own, not the start of another one ("HK" in "HK Gruber")."""
    keys = artist_keys(artist) | {artist_key(re.sub(r"\s*\([^)]*\)\s*$", "", artist))}
    return any(artist_key(_strip_track_no(piece)) in keys for piece in _NAME_SEP.split(text) if piece)


# ---- search terms


def search_title(title: str) -> str:
    """Title for a loosened search: without feat. credits, 'From "Film"' and a plain suffix like ' - Radio Edit'."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with|from)\.?\s[^\)\]]*[\)\]]", "", title, flags=re.I)
    t = re.sub(r"\s+-\s+from\s.*$", "", t, flags=re.I)
    m = re.match(r"^(.+?)\s+-\s+([^-]+)$", t)
    if m and all(w in PLAIN_WORDS or w.isdigit() for w in words(m.group(2)).split()):
        t = m.group(1)
    return t.strip() or title


def search_terms(artist: str, title: str, length: float = 0, loosen: bool = False) -> tuple[str, str, int]:
    """(artist, title, length) to search for. "/" and "\\\\" stay: Sockseek matches them like "_" since
    fiso64/sockseek#211, as spaces it finds far fewer."""
    cut = mix_cut(title)  # before search_title drops a plain " - Mixed"
    if loosen:
        artist, title = first_artist(artist) or artist, search_title(title)
    if cut:
        title = release_title(title)
    return artist, title, 0 if cut else int(length or 0)
