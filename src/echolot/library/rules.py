"""Is this the same song? The matching rules in one place: the library lookup (same song), the check of
downloads (identify) and of search results before download (prejudge), and the search terms. Pure functions.

Same song = same artist (case, accents and punctuation ignored; the first of several artists counts too) +
same title without noise that does not change the recording ("(Free DL)", "[HAK003]", "(Original Mix)",
"(feat. X)", "- 2011 Remaster", punctuation) + length within max(10 s, 4 %) when both are known. Version
words (Remix, Edit, Extended, VIP, II, Pt. 2, Mashup, ...) stay in the title: "Glow" and "Glow - X Remix",
or "Fire" and "Fire II", are different songs. A DJ-mix cut ("Song - Mixed", "Song (Mixed)") is the song
itself, at any length.
"""

import functools
import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping

# ---------------------------------------------------------------- normalisation

_LETTERS = str.maketrans(
    {
        "ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ß": "ss", "ł": "l",
        "Ł": "l", "đ": "d", "Đ": "d", "þ": "th", "Þ": "th", "ı": "i", "$": "s",  # Ke$ha, A$AP
    }
)  # fmt: skip


def fold(s: str | None) -> str:
    """Lower case without accents (ø -> o); other scripts stay (an ASCII fold would erase "СВЕТЛАНА")."""
    s = (s or "").translate(_LETTERS)
    if s.isascii():  # (most names: nothing to take apart)
        return s.lower()
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def tidy_name(s: str | None) -> str:
    """A name as written, for songs and tags: NFC, single spaces (clean_name makes file names)."""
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


@functools.lru_cache(maxsize=1 << 18)  # (the library's names come by again and again: catalog, matching, merges)
def artist_key(a: str | None) -> str:
    return re.sub(r"[\W_]+", "", fold(a).replace("&", "and"))


PART_BYTES = 105  # of an artist's or a title's file name: two, a suffix and a temporary name fit into 255 bytes
_CUT_AT = re.compile(r"\s*[(\[{•]|\s+(?:feat|ft|featuring)\b", re.I)  # (title_key may drop what follows, mark and all)


@functools.lru_cache(maxsize=1 << 18)
def file_part(s: str | None) -> str:
    """clean_name for an artist or a title in a library file's name. One longer than PART_BYTES is cut, and with one
    of forbidden signs alone ("?": Unknown) marked by a digest of the whole name: two of them stay two."""
    name, whole = clean_name(s), tidy_name(s)
    nameless = name == "Unknown" and whole.casefold() not in ("", "unknown")
    if len(data := name.encode()) <= PART_BYTES and not nameless:
        return name
    mark = hashlib.sha256((artist_key(whole) or whole).encode()).hexdigest()[:6]
    text = data[: PART_BYTES - 8].decode("utf-8", "ignore")
    return f"{_CUT_AT.split(text)[0].rstrip()} ~{mark}".strip()


def artist_keys(a: str | None) -> set[str]:
    """Full name and first artist ("Above & Beyond" -> {aboveandbeyond, above}); empty keys dropped."""
    return {k for k in (artist_key(a), artist_key(first_artist(a))) if k}


# Words that mark another recording of a song: request and download must agree on them.
VERSION_WORDS = {
    "remix", "remixed", "rmx", "live", "acoustic", "instrumental", "inst", "slowed", "sped",
    "nightcore", "reverb", "cover", "karaoke", "vip", "bootleg", "mashup", "rework", "flip",
    "remake", "reprise", "unplugged", "demo", "acapella", "orchestral", "piano", "lofi", "8d",
    "medley", "tribute", "dub", "megamix", "pt", "ii", "iii", "iv",
    # other recordings and treatments that keep a song's length: an a cappella ("A Cappella", "Acappella"),
    # the isolated vocals, a stripped or session or concert take, an outtake, a bass-boosted or slowed copy
    "cappella", "capella", "acappella", "accapella", "isolated", "stripped", "session", "sessions", "concert",
    "outtake", "rehearsal", "boosted", "refix", "daycore", "chopped", "screwed", "drumless", "reworked",
}  # fmt: skip
# a bracket starting with one names a version, never a catalog number or id ("[Mashup 2019]", not "[HAK003]")
_VERSIONISH = "|".join(sorted(VERSION_WORDS | {"edit", "mix", "version"}))
_NO_VERSION = f"(?!{_VERSIONISH})"
_MIX_CUT_RE = r"[\(\[]\s*mixed\s*[\)\]]|\s+-\s+mixed\s*$"
_NOISE = [
    r"[\(\[\{]\s*(?:free\s*(?:dl|d/l|download)|freel\s*dl|free|out\s*now|premiere|official(?:\s+(?:4k|hd))?"
    r"(?:\s+(?:audio|video|music\s+video|lyrics?\s+video|visuali[sz]er))?(?:\s+(?:4k|hd|hq))?|lyrics?\s+video"
    # (OM): Original Mix
    r"|visuali[sz]er|lyrics?|audio|4k|hq|hd|explicit|clean|original(?:\s+(?:mix|version))?|om)\s*[\)\]\}]",
    # catalog numbers [HAK003]
    rf"\[\s*{_NO_VERSION}[a-z]{{2,8}}\s?-?\d{{2,5}}\s*\]",
    r"[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]",
    r"\s+(?:feat|ft|featuring)\.?\s[^\-\(\[]*(?=[\(\[]|$)",
    r"[\(\[]\s*prod(?:uced)?\.?\s[^\)\]]*[\)\]]",  # (prod. X), (Produced by X)
    # a video's or label's decoration: [NCS Release], (Offizielles Video), [720p]; never one naming a version
    rf"[\(\[](?![^\)\]]*\b(?:{_VERSIONISH})\b)[^\)\]]*\b(?:release|video|musikvideo|clip|\d{{3,4}}p)\b[^\)\]]*[\)\]]",
    r"(?<=[\(\[])\s*official\s+(?=(?:remix|mix|edit|version)\b)",  # [Official Remix]: the remix
    r"\s+[|\u2022]\s.*$",  # a video's series or channel after the title: "| JCC 2020", "\u2022 TopPop"
    r"\s+(?:official\s+(?:music\s+)?|music\s+|offizielles\s+(?:musik)?)video\s*$",
    r"\s+-\s+youtube\s*$|\s+out\s+now\s*$",
    r"\s+[a-z]{2,5}\d{3,6}\s*$",  # a catalog number after the title: "Coming Back To Life MH1644"
    r"\s+-\s+original(?:\s+(?:mix|version))?\s*$",
    r"\s+-\s+free\s*(?:dl|download)\s*$",
    r"\s+\*?free\s+(?:dl|download)\*?\s*$",
    r"[\(\[]\s*(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*[\)\]]",
    r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$",
    # ids and catalog numbers like [///A001], [2157720717]
    rf"\[\s*{_NO_VERSION}[/\\\-_#]*[a-z]{{0,6}}[/\\\-_#\s]*\d{{3,}}\s*\]",
    r"_\d{6,}\b",  # upload ids glued to titles: Title_1554143200
    r"[\(\[]\s*(?:clean|dirty|explicit)\s*[\)\]]",  # DJ-pool edition tags
    r"\s+(?:clean|dirty)(?=\s+\d{1,2}[ab]\s+\d{2,3}\s*$|\s*$)",
    r"\s+\d{1,2}[ab]\s+\d{2,3}\s*$",  # DJ-pool Camelot key + BPM: "1A 132"
    r"[\(\[][^a-z0-9\(\)\[\]]+[\)\]]",  # parentheses without Latin letters (translations)
    _MIX_CUT_RE,  # DJ-mix cut, see mix_cut()
]
_MIX_CUT = re.compile(_MIX_CUT_RE, re.I)


def mix_cut(title: str | None) -> bool:
    """A cut from a continuous DJ mix ("Song - Mixed", "Song (Mixed) - X Remix"): 1-4 minutes with
    transitions, never released alone. It is the release's song, and its length says nothing: no length
    checks."""
    return bool(_MIX_CUT.search(title or ""))


def release_title(title: str | None) -> str:
    """The title without a DJ-mix cut marker ("Song (Mixed) - X Remix" -> "Song - X Remix")."""
    return re.sub(r"\s+", " ", _MIX_CUT.sub("", title or "")).strip()


_FEAT = re.compile(
    r"[\(\[]\s*(?:feat|ft|featuring|with)\.?\s([^\)\]]*)[\)\]]|\s(?:feat|ft|featuring)\.?\s([^\-\(\[]*)$", re.I
)


def feat_keys(t: str | None) -> set[str]:
    """Artist keys of the featured artists in a title ("Swervin (feat. 6ix9ine)" -> {"6ix9ine"})."""
    names = [n for m in _FEAT.finditer(t or "") for n in m.groups() if n]
    return {k for n in names for a in re.split(r"\s*(?:,|&|\band\b|\bx\b)\s*", n, flags=re.I) if (k := artist_key(a))}


def same_feat(a: str | None, b: str | None) -> bool:
    """Titles with featured artists on both sides must share one: "Swervin (feat. 6ix9ine)" and
    "Swervin (feat. Veysel)" are two recordings; a credit on one side only is not."""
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
    return re.sub(r"\bpart\b", "pt", s)  # "Pt. III" == "Part III"


def same_length(a: float | str | None, b: float | str | None) -> bool:
    a, b = float(a or 0), float(b or 0)
    return not a or not b or abs(a - b) <= max(10.0, 0.04 * max(a, b))


def same_recording(a: Mapping | None, b: Mapping | None) -> bool:
    """Two songs (artist, title, length, isrc) are one recording: the same ISRC, else the same artist and
    title within 2 s."""
    if a is None or b is None:
        return False
    if a["isrc"] and b["isrc"]:
        return a["isrc"] == b["isrc"]
    same_title = fold(release_title(a["title"])) == fold(release_title(b["title"]))
    same_names = fold(a["artist"]) == fold(b["artist"]) and same_title
    return same_names and abs((a["length"] or 0) - (b["length"] or 0)) <= 2


def norm_key(key: str | None) -> str:
    """Song keys are 'spotify:<id>' / 'soundcloud:<id>'; Sockseek knows songs as 'spotify:track:<id>'."""
    return re.sub(r"^spotify:track:", "spotify:", key or "")


_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"  # kana and Han (not Hangul: Korean spaces words)
_CJK_GAP = re.compile(rf"(?<=[{_CJK}]) (?=[{_CJK}])")


def words(s: str | None) -> str:
    """' w1 w2 ... ': whole-word form for 'contains' checks. Apostrophes go ("N'to" = "NTO"), as do spaces
    between Chinese or Japanese characters (written with or without: "祖堅 正慶" = "祖堅正慶")."""
    s = re.sub(r"['’`´]", "", fold(s)).replace("&", " and ")
    return " " + _CJK_GAP.sub("", re.sub(r"[\W_]+", " ", s).strip()) + " "


_TRACK_NO = re.compile(r"^\s*(?:(?:cd|disc|disk)[\s\-_]?\d{1,2}|\d{1,2}-\d{1,3}|[a-z]?\d{1,4})[\s.\-_)]+(?=\S)", re.I)


def _strip_track_no(s: str) -> str:
    """Without a leading track number: "07 ", "A2. ", disc-track "1-04 ", "CD-01 - ", "Disc 2 - "."""
    return _TRACK_NO.sub("", s)


# ---------------------------------------------------------------- is this download the song?


def non_latin(s: str | None) -> bool:
    """A name in another script than Latin (祖堅 正慶, Квашеная): Spotify may know it in English as well."""
    return any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in s or "")


def artist_words(artist: str, aliases: Iterable[str] = ()) -> list[str]:
    """The requested artist as whole-word forms: full name, first artist, without a disambiguation
    suffix (Spotify: "Vegas (Brazil)"); the same for its other names (aliases: the English one)."""
    forms: set[str] = set()
    for name in [artist, *aliases]:
        base = re.sub(r"\s*\([^)]*\)\s*$", "", name or "")
        forms |= {words(name).strip(), words(first_artist(name)).strip(), words(base).strip()}
    return [w for w in forms if w]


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
    """Is this download <artist> - <title>? (A search result can be another artist's song of that title.)
    (match, reason), match one of
      'exact'     the artist as whole words in the artist tags or the file/folder names, and the title tag
                  or file name (never a folder: the album), read without track number and artist prefix,
                  gives the requested title (title_key's noise rules)
      'probable'  the artist as above, the same core title (before any bracket, ' - ', '|' or 'feat.'), the
                  same version words, a named variant ("(Hard Trance Mix)") only if the request names it,
                  and the length within `tol`; also a name crediting the song's own artist where the
                  request names no version ("Title - HIGH TEKK REMIX" for High Tekk's "Title": only a
                  listener can tell); also a name written another way (alike_names: NAMED_ALIKE)
      None        neither; the reason says when a name has the title but another version (a remix, live)."""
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
    # the file name can name a version the tags leave out ("Infinity 2008 - Klaas Vocal Edit")
    if c := other_version(title, readings["file name"], known, want):
        return None, f"file name '{c}' {OTHER_VERSION} than '{title}'"
    own = _own(title, want)
    credited = any(without_own(x, own) != x for x in (tag_title, file_name) if x)  # "- HIGH TEKK REMIX"
    for source, names in readings.items():
        if tk and not credited and any(title_key(c) == tk and same_feat(c, title) for c in names):
            return "exact", source
    names = readings["tags"] + readings["file name"]
    if c := other_version(title, names, known, want, alike=True):  # by its tags too: "(Chuckie remix)"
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
        if extra := added(title, c, known):  # (Tiny Desk), (Vocals Only): maybe another take, a listener tells
            return "probable", f"probable: '{c}' has the core title, but adds '{extra[0]}'; length within {tol:.0f} s"
        return "probable", f"probable: '{c}' {CORE_TITLE}, length within {tol:.0f} s"
    if c := probable(title, names, known, want, alike=True):  # "Kickin' In The Beat", "#leckerbierchen"
        return "probable", f"probable: '{c}' {NAMED_ALIKE}, length within {tol:.0f} s"
    return None, (
        f"title '{title}': no reading of tag '{tag_title}' or file name '{file_name}' "
        "has the same core title and version"
    )


UNLIKE_COPY = "unlike your copy"  # the audio check of a FLAC upgrade against the song's lossy copy (acquire)
OTHER_VERSION = "names another version"  # identify's and prejudge's reason for a remix, live take, ... of the song
# a probable match by the core title (identify): filed without review from a search (all but 2 of 25 were
# confirmed as they were, those 2 renamed); a probable match crediting the song's own artist still waits
CORE_TITLE = "has the core title, the same version words"
_FILLER = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "my", "me", "you", "i", "is", "it", "no", "s"}
_FILLER |= {"op", "d"}  # opus, Deutsch catalogue
_FILLER |= {"bwv", "hob", "major", "minor", "flat", "sharp"}  # a classical title's key and catalogue words


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w  # "Sweaters" = "Sweater"


def shares_title(title: str, artists: Iterable[str], names: Iterable[str]) -> bool:
    """A word of the title's core (no filler, no artist's name) is in the names, also as its singular or run
    together ("#leckerbierchen" for "Lecker Bierchen"); a title without such words shares one always."""
    core = segments(release_title(title))[0] or title
    own = {w for a in artists if a for w in words(a).split()}
    want = [_stem(w) for w in words(core).split() if w not in _FILLER and w not in own] or words(core).split()
    have = {_stem(w) for w in words(" ".join(n for n in names if n)).split()}
    joined = "".join(words(" ".join(n for n in names if n)).split())
    return not want or any(w in have or (len(w) >= 4 and w in joined) for w in want)


def hopeless(why: str, audio_differs: bool, title: str, artists: Iterable[str], names: Iterable[str]) -> bool:
    """A download whose names miss the title (identify's reason "title '...'") that is no near miss either:
    its audio differs from the release's (or, for a FLAC upgrade, from your copy's), or its names share no
    word of the title. Review discarded all 93 such downloads (to 2026-11-25), so they are neither kept nor
    shown."""
    return why.startswith("title '") and (audio_differs or not shares_title(title, artists, names))


_DASHES = re.compile(r"\s+[–—~]\s+")  # other dashes between artist, title and suffix ("Song ~ 'Label'")
# 'Artist - Album - 07 - Title', 'Album - 01-01 Title': the title is what follows the number, never the album
_ALBUM_TRACK = re.compile(r"^(.+?) - (?:\d{1,2}-\d{1,3}\.?|\d{1,3}\.? -) (.+)$")
_QUOTED = re.compile(r'["“]([^"”]{2,})["”]')


def _readings(name: str, has_artist: Callable[[str], bool]) -> list[str]:
    """Readings of a tag title / file name as a plain title, for comparing with the requested one:
    - with and without a leading track number ("07 ", "1-04 ", "CD-01 - ")
    - without (repeated) artist prefixes "Artist - ", reversed 'Title - Artist', another artist's name before
      a title crediting the song's own ("Raket One - Techno & Tekk (Actek Remix)" for Actek)
    - the title after an album and track number ('Album - 07 - Title', 'Album - 01-01 Title'; the album is
      never read as the title), after 'Album : ', and a quoted title ('T78, Akki "New World" (Original Mix)')
    - 'Artist_Album_13_Title'
    - " – ", " — " and " ~ " read as " - " ("Artist – Title ~ 'Label'": video titles), as is a dash glued to
      the word before it ("Zedd- Ignite": a colon a file name could not hold)
    - scene names without ' - ': "02-solo_viking-war_harangue-grp" -> "war harangue"; every dash is
      tried as the end of the artist ("a-ha-take_on_me"), and a trailing group tag or id is dropped
      only in real scene names (lower case, no spaces) or when it is a number."""
    out: list[str] = []

    def add(x: str) -> None:
        if x and x not in out:
            out.append(x)

    if m := re.match(r"^[^_]+_[^_]+_\d{1,3}_(.+)$", name):  # "Artist_Album_13_Title"
        add(m.group(1).replace("_", " "))
    scene = bool(re.fullmatch(r"[a-z0-9_\-().&'!]+", name))
    name = name.replace("_-_", " - ").replace("_", " ") if name.count("_") > 2 else name
    name = re.sub(r"(?<=\w)- (?=\w)", " - ", _DASHES.sub(" - ", name))
    for quoted in _QUOTED.findall(re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", name)):  # (not 'From "Film"')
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
        for i in range(1, len(parts)):  # dash-joined names (scene releases)
            if not has_artist("-".join(parts[:i])):
                continue
            tail = parts[i:]
            add(" - ".join(tail))
            if len(tail) > 1 and (scene or tail[-1].isdigit()):
                add(" - ".join(tail[:-1]))
    return [x for x in out if not _ALBUM_TRACK.match(x)]


# Words that name no other recording (an edit or extended mix differs in length, which is checked)
PLAIN_WORDS = {
    "original", "radio", "extended", "club", "album", "single", "edit", "mix", "version",
    "remaster", "remastered", "mono", "stereo", "explicit", "clean", "dirty", "short", "long",
    "full", "unmixed", "mixed", "official", "video", "audio", "music", "lyric", "lyrics",
    "visualizer", "visualiser", "4k", "hd", "hq", "upgrade", "prod", "feat", "ft", "featuring",
    "with", "x", "and", "vs", "by", "von", "und", "a", "the", "at", "in", "on", "of", "from",
    "for", "to", "de", "der", "die", "das", "deluxe", "anniversary", "expanded", "bonus",
}  # fmt: skip
_MARKERS = VERSION_WORDS | {"mix", "edit", "version", "vers", "edition"}  # a segment with one names a variant
# a segment crediting only the song's own artist with one of these ("- HIGH TEKK REMIX" by High Tekk) is the
# song as released, the list leaving the word out (own_credit)
OWN_WORDS = {"remix", "remixed", "rmx", "bootleg", "rework", "flip", "remake"}
_SEGMENT = re.compile(r"[\(\)\[\]\{\}|•]|\s+[-–—~]\s+|\s+//\s+|\s+(?=(?:feat|ft|featuring|prod)\.?\s)", re.I)


def segments(title: str | None) -> tuple[str, list[str]]:
    """'Run Run Run feat. X (prod. Y) [Official Remix]' -> 'Run Run Run', ['feat. X', 'prod. Y',
    'Official Remix']."""
    parts = [p.strip() for p in _SEGMENT.split(title or "") if p and p.strip()]
    return (parts[0], parts[1:]) if parts else ("", [])


def version_words(title: str | None) -> set[str]:
    """The words of a title that mark another recording of its song (VERSION_WORDS: remix, live, instrumental,
    Pt. ...): two titles name the same version only with the same of these."""
    return set(_vwords(title or "")) & VERSION_WORDS


def _vwords(s: str) -> list[str]:
    """Words of s, 'part' as 'pt' (as title_key does), "lo fi" as 'lofi'."""
    out: list[str] = []
    for w in words(s).split():
        if w == "fi" and out and out[-1] == "lo":
            out[-1] = "lofi"
        else:
            out.append("pt" if w == "part" else w)
    return out


def _named(segs: list[str], known: set[str]) -> set[str]:
    """Words that name a variant ("RL Grime" in "(RL Grime Remix)") and are not in `known`."""
    return {
        w
        for seg in segs
        if set(_vwords(seg)) & _MARKERS
        for w in _vwords(seg)
        if w not in PLAIN_WORDS and w not in VERSION_WORDS and w not in known and not w.isdigit()
    }


def own_credit(seg: str, own: Iterable[str]) -> bool:
    """A segment that credits only the song's own artist (`own`: artist_words) with a version word:
    "HIGH TEKK REMIX" for High Tekk."""
    w, phrases = words(seg), list(own)
    rest = set(_vwords(seg)) - set(" ".join(phrases).split())
    return any(f" {p} " in w for p in phrases) and bool(rest & OWN_WORDS) and rest <= OWN_WORDS | PLAIN_WORDS


def without_own(name: str, own: Iterable[str]) -> str:
    """The name without segments crediting the song's own artist (own_credit), for comparing it with a
    request that names no version; the name itself if it has none."""
    head, segs = segments(name)
    keep = [s for s in segs if not own_credit(s, own)]
    return name if len(keep) == len(segs) else " ".join([head, *(f"({s})" for s in keep)])


def _own(title: str, own: Iterable[str]) -> list[str]:
    """The artist forms whose own credit counts as the song: none when the request names a version."""
    return [] if set(_vwords(title)) & VERSION_WORDS else list(own)


def _head(title: str, own: Iterable[str]) -> tuple[str, list[str]]:
    """segments() of a requested title, a leading segment that is the song's artist left out ("Marge - Waves"
    by MARGE: "Waves", not "Marge")."""
    head, tail = segments(title)
    return (tail[0], tail[1:]) if tail and words(head).strip() in set(own) else (head, tail)


def other_version(
    title: str, names: list[str], artist_words_: set[str], own: Iterable[str] = (), alike: bool = False
) -> str | None:
    """The first of `names` with the requested core title (`alike`: one named alike) that names another
    version: a version word or a named variant the request lacks (a credit of the song's own artist, `own`,
    is none); None if none does."""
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
    """The segments of `name` (a reading of a download with the requested core title) that add words the
    request lacks, neither plain (PLAIN_WORDS, numbers), a credit (feat., prod.) nor the song's artist
    (`known`): "Tiny Desk", "Vocals Only". A match that adds them is no core-title match (CORE_TITLE)."""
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
    """The first of `names` (readings of the download) that is probably the requested title (a credit of
    the song's own artist, `own`, left out): its core title (`alike`: one named alike, alike_names), the same
    version words, a variant only if the request names it."""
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


# a probable match by names written another way (alike_names): filed for review, never as exact
NAMED_ALIKE = "is named alike"
_AND = {"and", "und", "n", "un", "et"}  # "Rock & Roll", "Rock 'n' Roll", "Rock und Roll", the dialect "un"


def _same_word(a: str, b: str) -> bool:
    """One word in two forms: the same, one the other with up to 3 letters more ("Dream" "Dreams", "Kickin'"
    "Kicking"), or long words agreeing in their first 5 letters ("eskaliert" "Eskalation"). Numbers and short
    words only as they are ("Love" is not "Lover", "Part 1" not "Part 2")."""
    if a == b:
        return True
    if a.isdigit() or b.isdigit() or min(len(a), len(b)) < 5:
        return False
    short = min(len(a), len(b))
    common = next((i for i, (p, q) in enumerate(zip(a, b, strict=False)) if p != q), short)
    return (common == short and abs(len(a) - len(b)) <= 3) or (common >= 5 and short >= 7)


def alike_names(a: str, b: str) -> bool:
    """Two core titles naming one song, written another way: the same words run together or not ("Lecker
    Bierchen", "#leckerbierchen"), "and" in any form, at most one word in another form (_same_word), or the
    shorter title's 2 words or more (besides filler: not "Without You" in "Without You~Me") a run of the
    longer one's, with at most as many more around it ("Warsongs: Piercing Light", "Piercing Light"; "Pleasant
    Compulsive Madness"). Numbers must agree, a year besides."""
    x, y = ([w for w in title_key(t).split() if w not in _AND] for t in (a, b))
    if not x or not y or "".join(x) == "".join(y):
        return bool(x and y)
    short, long_ = sorted((x, y), key=len)
    kept = [w for w in short if w not in _FILLER]  # (a run within a longer title: 2 words that say something)
    if len(short) < 2 or len(long_) - len(short) > len(short) or (len(long_) > len(short) and len(kept) < 2):
        return False
    for i in range(len(long_) - len(short) + 1):
        pairs = list(zip(short, long_[i : i + len(short)], strict=True))
        if all(_same_word(p, q) for p, q in pairs) and sum(p != q for p, q in pairs) <= 1:
            rest = long_[:i] + long_[i + len(short) :]
            return not any(w.isdigit() and not re.fullmatch(r"(?:19|20)\d\d", w) for w in rest)
    return False


def version_named(title: str, name: str, known: Iterable[str] = ()) -> str:
    """The parts of a download's name that make it another version of the requested title: the segments with a
    version word or a named variant the title lacks ("Ghosts 'n' Stuff (Chuckie remix)": "Chuckie remix");
    '' when none does."""
    want, known = set(_vwords(title)), set(known)
    found = [x for x in segments(name)[1] if (set(_vwords(x)) & VERSION_WORDS) - want or _named([x], want | known)]
    return ", ".join(found)


# ---------------------------------------------------------------- search results before download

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
    """A search result judged by its path and length before download: (verdict, rank, reason). Only
    certainties reject: the artist missing (when required), a file name naming another version, another
    song's length, a download marked wrong in review, or the title without the version it asks for
    ("Paradies" for "Paradies - Abrissgebeat Remix"). With the artist in the path, a name showing the title
    is accepted (rank 0 exact, 1 probable); one saying nothing about it is unknown (rank 2: the tags decide)
    if the path names the artist as a name of its own ("HK", not "HK Gruber") and, when `loosened`, the
    length is known. Without the artist (loosened), only a name showing the title is worth a download."""
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    name = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", parts[-1]) if parts else ""
    # the artist is often a few levels up: Music\\Artist\\Singles\\Song\\01. Song.flac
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
    versions = set(_vwords(title)) & VERSION_WORDS  # a remix, live, Pt. 2 ... is asked for
    core = title_key(segments(title)[0])
    cores = [c for c in names if title_key(segments(c)[0]) == core]
    if versions and cores and not any(versions <= set(_vwords(c)) for c in cores):
        return REJECT, 9, f"the file name lacks '{' '.join(sorted(versions))}' (another recording)"
    tk = title_key(title)
    exact = bool(tk) and any(title_key(c) == tk and same_feat(c, title) for c in names)
    close = exact or bool(length and wanted and abs(length - wanted) <= 3 and probable(title, names, known, want))
    if not artist_seen:  # a loosened search: the tags must name the artist
        if close:
            return UNKNOWN, 2, "title in the file name, artist unseen"
        return REJECT, 9, "neither artist nor title in the path"
    if exact:
        return ACCEPT, 0, "exact"
    if close:
        return ACCEPT, 1, "probable"
    if not any(named(artist, t) for t in [name, *folders]):
        return REJECT, 9, "the artist only as part of another name"
    if loosened and not length:  # a desperate search brings anything by the artist, of unknown length
        return REJECT, 9, "title not in the file name, length unknown"
    return UNKNOWN, 2, "title not in the file name"


_NAME_SEP = re.compile(r"\s+(?:-|–|—|&|x|vs\.?|feat\.?|ft\.?|featuring|with|and|und)\s+|\s*[,;/+|()\[\]{}]\s*|_", re.I)


def named(artist: str, text: str) -> bool:
    """The artist as a name of its own in a file or folder name ("HK - Was", "01 HK", "GRiNGO, HK"), not
    as the start of another name ("HK Gruber")."""
    keys = artist_keys(artist) | {artist_key(re.sub(r"\s*\([^)]*\)\s*$", "", artist))}
    return any(artist_key(_strip_track_no(piece)) in keys for piece in _NAME_SEP.split(text) if piece)


# ---------------------------------------------------------------- search terms


def search_title(title: str) -> str:
    """Title for a loosened search: without feat. credits, 'From "Film"' and a trailing ' - Radio Edit',
    ' - Unmixed Version', ' - 2011 Remaster' (plain words only; ' - X Remix' stays)."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with|from)\.?\s[^\)\]]*[\)\]]", "", title, flags=re.I)
    t = re.sub(r"\s+-\s+from\s.*$", "", t, flags=re.I)
    m = re.match(r"^(.+?)\s+-\s+([^-]+)$", t)
    if m and all(w in PLAIN_WORDS or w.isdigit() for w in words(m.group(2)).split()):
        t = m.group(1)
    return t.strip() or title


def search_terms(artist: str, title: str, length: float = 0, loosen: bool = False) -> tuple[str, str, int]:
    """(artist, title, length) to search for; loosen: the first artist and search_title. A DJ-mix cut is
    searched as the release at any length. "/" and "\\" stay: Sockseek matches them like "_" since
    fiso64/sockseek#211 ("AC/DC" finds AC_DC; as spaces far fewer)."""
    cut = mix_cut(title)  # of the requested title: search_title drops a plain " - Mixed"
    if loosen:
        artist, title = first_artist(artist) or artist, search_title(title)
    if cut:
        title = release_title(title)
    return artist, title, 0 if cut else int(length or 0)
