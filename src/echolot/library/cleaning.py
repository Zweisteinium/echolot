"""What the File tags setting (options.Files.tags) takes from a file beside Echolot's own fields (tagging.write),
only in files whose own tags are saved (library/originals), so that it can all come back:
  - keep: nothing.
  - clean (what players show): links to other sites (a value that is a link alone; the song's own pages stay), a
    rip site's stamp (a value that fails a typed field, "PMEDIA" as the language, wherever else it is too), DJ tools' ratings ("04 Energy")
    and remixer credits the song doesn't name ("Peak"), and the album facts (ALBUM, the compilation flag) unless
    they are the album's (originals.agrees). Credits, genre, label, DJ data and ReplayGain stay.
  - reset (to release info): all but Echolot's own fields, the cover, the lyrics, DJ data (DJ), ReplayGain (GAIN,
    the album's when its facts are the album's) and the comment.
In both a comment that is only a link or a stamp goes, and an empty one gets the song's page (players link it)."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from echolot.library import rules

if TYPE_CHECKING:
    from echolot.library.tagging import Tags

MODES = ("keep", "clean", "reset")
OURS = {  # Echolot's fields (tagging.write, the covers and lyrics jobs): never taken or put back
    *("artist", "artists", "albumartist", "title", "album", "source", "download"),
    *("isrc", "date", "releasedate", "tracknumber", "tracktotal", "discnumber", "picture", "lyrics"),
}
TECH = {"encoder", "encodersettings", "itunsmpb", "gapless", "length", "stik"}  # how the file was made: stay
DJ_NAMES = {"bpm", "key", "initialkey", "energy", "energylevel", "beats", "timesignature"}
DJ_WORDS = ("serato", "traktor", "rekordbox", "virtualdj", "vdj", "mixedinkey", "cuepoint", "cue_point", "beatgrid")
DJ_WORDS += ("algorithm",)  # (a DJ tool's analysis: bpmalgorithm, beatsalgorithm)
GAIN = {"replaygain", "replaygain_track_gain", "replaygain_track_peak", "r128_track_gain", "itunnorm"}
GAIN |= {"replaygain_reference_loudness"}
ALBUM_GAIN = {"replaygain_album_gain", "replaygain_album_peak", "r128_album_gain"}
ALBUM = {  # facts of the release the file came from: players group albums by some (Navidrome: the album id)
    *("musicbrainz_albumid", "musicbrainz_releasegroupid", "musicbrainz_albumartistid", "musicbrainz_releasetrackid"),
    *("musicbrainz_albumstatus", "musicbrainz_albumtype", "musicbrainz_albumcomment", "releasetype"),
    *("releasestatus", "releasecountry", "albumversion", "barcode", "upc", "catalognumber", "asin", "media"),
    *("mediatype", "discsubtitle", "totaltracks", "totaldiscs", "disctotal", "script", "compilation"),
}
COMMENT = {"comment", "description"}  # (Navidrome reads both as the comment)
CREDITS = {"remixer", "mixartist"}  # (Navidrome's remixer)
ID3_NAMES = {
    **{"TPE1": "artist", "TPE2": "albumartist", "TIT2": "title", "TALB": "album", "TRCK": "tracknumber"},
    **{"TPOS": "discnumber", "TSRC": "isrc", "TDRC": "date", "TDRL": "releasedate", "WOAS": "source"},
    **{"APIC": "picture", "USLT": "lyrics", "SYLT": "lyrics", "TSSE": "encoder", "TENC": "encodedby", "TLEN": "length"},
    **{"TCON": "genre", "TCOM": "composer", "TEXT": "lyricist", "TPUB": "label", "TCOP": "copyright"},
    **{"TPE3": "conductor", "TPE4": "remixer", "TIT1": "grouping", "GRP1": "grouping", "TIT3": "subtitle"},
    **{"TLAN": "language", "TBPM": "bpm", "TKEY": "initialkey", "TCMP": "compilation", "TMED": "media"},
    **{"TSST": "discsubtitle", "TDOR": "originaldate", "TORY": "originaldate", "TOAL": "originalalbum"},
    **{"TOPE": "originalartist", "TIPL": "involvedpeople", "TMCL": "performer", "RVA2": "replaygain"},
    **{"RVAD": "replaygain", "UFID": "musicbrainz_trackid", "TYER": "year", "TDAT": "year", "TMOO": "mood"},
    **{"POPM": "rating", "PCNT": "playcount", "TOFN": "originalfilename", "WXXX": "url"},
}
MP4_NAMES = {
    **{"\xa9ART": "artist", "aART": "albumartist", "\xa9nam": "title", "\xa9alb": "album", "trkn": "tracknumber"},
    **{"disk": "discnumber", "\xa9day": "date", "covr": "picture", "\xa9lyr": "lyrics", "\xa9cmt": "comment"},
    **{"desc": "description", "ldes": "description", "\xa9too": "encoder", "\xa9enc": "encodedby"},
    **{"\xa9gen": "genre", "gnre": "genre", "\xa9wrt": "composer", "cprt": "copyright", "\xa9grp": "grouping"},
    **{"cpil": "compilation", "tmpo": "bpm", "pgap": "gapless", "rtng": "rating", "purl": "url"},
}
_TXXX = {"musicbrainz_albumreleasecountry": "releasecountry", "album artist": "albumartist", "itunpgap": "gapless"}
# fields whose values have a form: a value failing it is a rip site's stamp when another field has it too
TYPED = {
    "language": re.compile(r"[a-z]{2,3}(?:[-_][a-z]{2,4})?", re.I),
    "compilation": re.compile(r"[01]|true|false|yes|no", re.I),
    "releasecountry": re.compile(r"[a-z]{2}", re.I),
    "bpm": re.compile(r"\d{1,3}(?:[.,]\d+)?"),
    "releasestatus": re.compile(r"official|promotion|bootleg|pseudo-release|withdrawn|expunged|cancelled", re.I),
}
TYPED["musicbrainz_albumstatus"] = TYPED["releasestatus"]
_TLD = r"com|net|org|ru|info|biz|io|co|cc|xyz|club|top|pro|online|site|su|ws|pl|ua|fm|tv|uk|de|nl|fr|eu|cz|ro"
# what makes a word a link: "https://...", "www.site", "site.com", "t.me/..."
LINK_WORD = re.compile(rf"https?://|\bwww\.|[a-z0-9]{{2}}\.(?:{_TLD})\b(?!\.\w)|\bt\.me/", re.I)
FILLER = {  # the words around a rip site's link ("Downloaded from www.site.com")
    *("downloaded", "download", "from", "free", "visit", "at", "via", "by", "more", "music", "get", "on", "for"),
    *("ripped", "uploaded", "only", "follow", "us", "subscribe", "join", "telegram", "channel", "the", "best", "new"),
    *("and", "our", "site", "website", "mp3", "flac", "in", "high", "quality", "hq", "to", "go", "check", "out"),
    *("converted", "purchased", "ripped", "shared"),
}
_RATED = "energy|happiness|popularity|danceability|valence|acousticness|instrumentalness|liveness|speechiness|mood"
RATING = re.compile(rf"\d{{1,2}}\s*(?:{_RATED})|(?:{_RATED})\s*\d{{1,2}}", re.I)  # a DJ tool's: "04 Energy"
_NAMES = re.compile(r"\s*[,;/&]\s*|\s+(?:x|feat\.?|ft\.?|vs\.?)\s+", re.I)


def name(kind: str, key: str) -> str:
    """A field's name across formats (Vorbis comment names: TPE4 and ----:com.apple.iTunes:REMIXER are remixer)."""
    if kind == "vorbis":
        return {"metadata_block_picture": "picture", "unsyncedlyrics": "lyrics"}.get(key.lower(), key.lower())
    if kind == "mp4":
        if key.startswith("----:"):
            mean, _, field = key[5:].partition(":")
            if "serato" in mean.lower() or "traktor" in mean.lower():
                return f"{mean.lower()}:{field.lower()}"
            return _txxx(field)
        return MP4_NAMES.get(key, key.lower())
    frame, _, rest = key.partition(":")
    if frame == "TXXX":
        return _txxx(rest)
    if frame == "COMM":
        desc = rest.rpartition(":")[0].lower()
        return "comment" if desc in ("", "description", "comment", "id3v1 comment") else _txxx(desc)
    if frame in ("GEOB", "PRIV"):
        return f"{frame.lower()}:{rest.split(':')[0].lower()}"
    if frame.startswith("W") and frame not in ID3_NAMES:
        return "url"
    return ID3_NAMES.get(frame, frame.lower())


def _txxx(desc: str) -> str:
    d = desc.strip().lower()
    if d.startswith("musicbrainz "):
        d = "musicbrainz_" + d[12:].replace(" ", "")
    return _TXXX.get(d, d.replace(" ", "_"))


def is_dj(n: str) -> bool:
    return n in DJ_NAMES or any(w in n for w in DJ_WORDS)


def ours(n: str) -> bool:
    """Never taken, nor put back: Echolot's fields and how the file was made."""
    return n in OURS or n in TECH


# ---------------------------------------------------------------- the tags' fields, per format


@dataclass
class Field:
    key: str  # as the format has it (an ID3 HashKey)
    name: str  # name()
    texts: list[str] | None  # its values as text; None: not text (DJ tools' data, a rating)


def fields(t: Any, kind: str) -> list[Field]:
    out = []
    for key in list(t.keys()):
        texts = _texts(t[key] if kind != "vorbis" else t.get(key), kind)
        out.append(Field(key, name(kind, key), texts))
    return out


def _texts(v: Any, kind: str) -> list[str] | None:
    if kind == "id3":
        if hasattr(v, "people"):
            return [str(p[1]) for p in v.people]
        if hasattr(v, "text"):
            return [str(x) for x in v.text]
        return [v.url] if hasattr(v, "url") else None
    items = v if isinstance(v, list) else [v]
    if any(isinstance(x, tuple) for x in items):
        return None
    return [bytes(x).decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in items]


def _keep(t: Any, kind: str, f: Field, keep: list[bool]) -> None:
    """Keep the values of field `f` that `keep` marks (in order); none: the field goes."""
    if not any(keep):
        del t[f.key]
    elif kind in ("vorbis", "mp4"):
        t[f.key] = [v for v, k in zip(t[f.key], keep, strict=True) if k]
    else:
        frame = t[f.key]
        if hasattr(frame, "people"):
            frame.people = [p for p, k in zip(frame.people, keep, strict=True) if k]
        elif hasattr(frame, "text"):
            frame.text = [v for v, k in zip(frame.text, keep, strict=True) if k]


def state(t: Any, kind: str) -> list[tuple[str, str]]:
    """The tags' fields and values, to tell whether writing changed any (an ID3 text's encoding aside)."""
    out = []
    for key in t.keys():  # noqa: SIM118 (Vorbis comments iterate as pairs)
        v = t[key] if kind != "vorbis" else t.get(key)
        texts = _texts(v, kind)
        out.append((key, repr(texts) if texts is not None else repr(v)))
    return sorted(out)


def comment(t: Any, kind: str, text: str) -> None:
    """The comment, as players read it."""
    if kind == "id3":
        from mutagen.id3 import COMM

        for f in fields(t, kind):
            if f.name == "comment":
                del t[f.key]
        t.add(COMM(encoding=3, lang="eng", desc="", text=[text]))
    elif kind == "mp4":
        t["\xa9cmt"] = [text]
    else:
        t["comment"] = [text]


# ---------------------------------------------------------------- cleaning


def clean(t: Any, kind: str, tags: "Tags") -> set[str]:
    """Take from the tags `t` (in memory) what tags.mode takes (module doc), fill an empty comment with the song's
    page: what was taken, by reason (links, stamp, ratings, credits, album, release info; comment: filled)."""
    if tags.mode not in ("clean", "reset"):
        return set()
    found = [f for f in fields(t, kind) if not ours(f.name)]
    stamps = _stamps(found)
    own = {p.strip() for p in tags.sources}
    known = rules.words(" ".join([tags.title, *tags.artists]))
    why: set[str] = set()
    for f in found:
        if reason := _whole(f, tags, stamps):
            del t[f.key]
            why.add(reason)
            continue
        if f.texts is None:
            continue
        reasons = [_value(f, v, stamps, own, known) for v in f.texts]
        if any(reasons):
            _keep(t, kind, f, [not r for r in reasons])
            why |= {r for r in reasons if r}
    left = [f for f in fields(t, kind) if f.name in COMMENT and any(v.strip() for v in f.texts or [])]
    if tags.page and not left:
        comment(t, kind, tags.page)
        why.add("comment")
    return why


def _whole(f: Field, tags: "Tags", stamps: set[str]) -> str:
    """Why the whole field goes ('' if it doesn't)."""
    if f.name in stamps or f.key.lower() in stamps:
        return "stamp"
    if is_dj(f.name) or f.name in GAIN or f.name in COMMENT:
        return ""
    if f.name in ALBUM_GAIN:
        return "" if tags.album_facts else "album"
    if f.name in ALBUM:
        return "" if tags.album_facts and tags.mode == "clean" else "album"
    return "release info" if tags.mode == "reset" else ""


def _value(f: Field, v: str, stamps: set[str], own: set[str], known: str) -> str:
    """Why one value of the field goes ('' if it doesn't)."""
    s = v.strip()
    if s.casefold() in stamps:
        return "stamp"
    if is_dj(f.name) or f.name in GAIN:
        return ""
    if s not in own and _only_links(s):  # ("Q-dance Music B.V. / Q-dance.com" stays)
        return "links"
    if f.name in COMMENT:
        return ""
    if RATING.fullmatch(s):
        return "ratings"
    if f.name in CREDITS and not named(s, known):
        return "credits"
    return ""


def _stamps(found: list[Field]) -> set[str]:
    """Rip sites' stamps: values failing a typed field (TYPED) that two other fields have too ("PMEDIA" as the
    language, label and copyright; not "English" as the language), case aside, and fields named so."""
    typed = [(f.name, v.strip()) for f in found if f.name in TYPED for v in f.texts or []]
    bad = {v.casefold() for n, v in typed if len(v) >= 3 and not TYPED[n].fullmatch(v)}
    seen: dict[str, set[str]] = {}
    for f in found:
        for v in f.texts or []:
            seen.setdefault(v.strip().casefold(), set()).add(f.name)
    names = {f.name for f in found} | {f.key.lower() for f in found}
    return {v for v in bad if len(seen.get(v, ())) > 2 or v in names}


def _only_links(s: str) -> bool:
    """A value that is links and the words around one ("Downloaded from https://site.ru", "www.t.me/pmedia")."""
    if len(s) > 500:  # (a text: a description, an app's data)
        return False
    words = s.split()
    rest = [w for w in words if not LINK_WORD.search(w)]
    return len(rest) < len(words) and all(w in FILLER for w in re.findall(r"[^\W\d_]+", " ".join(rest).lower()))


def named(value: str, known: str) -> bool:
    """A credit the song has in its title or artists (`known`: rules.words of them), or each of its names."""
    parts = [p for p in _NAMES.split(value) if p.strip()]
    return bool(parts) and (rules.words(value) in known or all(rules.words(p) in known for p in parts))


# ---------------------------------------------------------------- putting back


def unfill(t: Any, kind: str, pages: list[str], had: Callable[[str], list[str]]) -> None:
    """The comment Echolot filled with the song's page goes (putting back brings the original's), unless the
    original had it (`had(key)`: the original's values of a field)."""
    own = {p.strip() for p in pages}
    for f in fields(t, kind):
        if f.name == "comment" and f.texts and all(v.strip() in own for v in f.texts) and f.texts != had(f.key):
            del t[f.key]
