"""Free downloads outside Bandcamp linked from a song's SoundCloud page (buy link, description): a gate
(Hypeddit, ToneDen, ...) wants a follow, repost or email, so it is listed (Hypeddit's Echolot gets on request:
services/hypeddit); a Dropbox file Echolot fetches itself (curl as Echolot, https only). A download that is a zip
gives the song in it (unpack); one without the song says what it holds (NoTrack)."""

import collections
import re
import shutil
import subprocess
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path

from echolot.library import audio, rules
from echolot.services.bandcamp import USER_AGENT as USER_AGENT  # (re-exported)
from echolot.services.bandcamp import curl

GATES = {
    "hypeddit.com": "Hypeddit",
    "toneden.io": "ToneDen",
    "droploud.com": "DropLoud",
    "gaterush.me": "Gaterush",
    "theartistunion.com": "Artist Union",
    "downloadgater.com": "DownloadGater",
}
URL = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.I)
DROPBOX = re.compile(r"https://(?:www\.)?dropbox\.com/(?:scl/f[io]|s|sh)/", re.I)  # a shared file or folder
DROPBOX_FILE = re.compile(r"https://(?:www\.)?dropbox\.com/(?:scl/fi|s)/", re.I)  # a file (a folder: by hand)
FILES = {"wav", "flac", "aiff", "aif", "mp3", "m4a", "zip"}  # what a Dropbox link names that is fetched
MAX_BYTES = 1 << 30  # a 24-bit WAV of a long mix is some 300 MB


class LinkError(RuntimeError):
    """A file that did not come (message for the log)."""


class NoTrack(Exception):
    """A download without a file of the song; the message says what it is: "20 Serum presets, no audio"."""

    def __init__(self, what: str, by_hand: bool = False) -> None:
        super().__init__(what)
        self.by_hand = by_hand  # it may hold the song, in a form Echolot can't open


KINDS = {  # extension -> what files of it are (one, several); others go by their extension
    **dict.fromkeys(("fxp", "fxb", "h2p", "nmsv"), ("a plugin preset", "plugin presets")),
    "vital": ("a Vital preset", "Vital presets"),
    "serumpreset": ("a Serum preset", "Serum presets"),
    **dict.fromkeys(("mid", "midi"), ("a MIDI file", "MIDI files")),
    **dict.fromkeys(("flp", "als", "logicx", "cpr", "rpp", "ptx"), ("a project file", "project files")),
    **dict.fromkeys(("txt", "rtf", "pdf", "nfo", "url", "html", "doc", "docx"), ("a text file", "text files")),
    **dict.fromkeys(("jpg", "jpeg", "png", "gif", "webp"), ("a picture", "pictures")),
    **dict.fromkeys(("zip", "rar", "7z"), ("an archive", "archives")),
}
EXTRAS = ("a text file", "a picture")  # beside other files, not named: a read-me, the cover
PLUGINS = {b"XfsX": "Serum"}  # an .fxp preset's plugin, by the ID in its header (bytes 16 to 20)
CANDIDATES = 4  # a zip's songs whose length is compared with the song's
SAMPLES = 12  # more audio files than this, none named like the song: a sample pack


@dataclass(frozen=True)
class Link:
    url: str
    site: str  # its proper name: Hypeddit, Dropbox, ...
    label: str  # what the uploader calls it on the buy button ("Free Download"), else ''
    fetch: bool  # a file Echolot downloads itself (else: by hand)
    paste: bool = False  # a short link Echolot can't follow: someone pastes where it leads (services/short_links)


def links(purchase_url: str | None, purchase_title: str | None, description: str | None) -> list[Link]:
    """The free downloads named in a SoundCloud track's buy link and description, files Echolot fetches first."""
    found: dict[str, Link] = {}
    for text in (purchase_url, description):
        for m in URL.finditer(text or ""):
            url = m.group().rstrip(".,;:!?").replace("http://", "https://", 1)
            if link := _link(url, purchase_title if text == purchase_url else ""):
                found.setdefault(link.url, link)
    return sorted(found.values(), key=lambda link: not link.fetch)


def _link(url: str, label: str | None) -> Link | None:
    host = (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
    if host in GATES:
        return Link(url, GATES[host], label or "", False)
    if DROPBOX.match(url):
        ext = Path(urllib.parse.urlsplit(url).path).suffix.lower().lstrip(".")
        return Link(url, "Dropbox", label or "", bool(DROPBOX_FILE.match(url)) and ext in FILES)
    return None


def fetch(link: Link, folder: Path) -> Path:
    """Download a Dropbox file into `folder` under its own name; its path. LinkError if it does not come."""
    if not (link.fetch and DROPBOX_FILE.match(link.url)):
        raise LinkError(f"not a file to fetch: {link.url[:80]}")
    parts = urllib.parse.urlsplit(link.url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k != "dl"] + [("dl", "1")]
    url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
    name = urllib.parse.unquote(Path(parts.path).name)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / re.sub(r"[^\w\-. ()&',!]+", "_", name)[-150:]
    try:
        returncode, code, err, _ = curl(url, 900, dest, MAX_BYTES)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LinkError(f"Dropbox did not give the file ({e})") from e
    if returncode or code != 200 or not dest.is_file():
        dest.unlink(missing_ok=True)
        raise LinkError(f"Dropbox did not give the file ({err[:200] or 'HTTP ' + str(code)})")
    return dest


def unpack(path: Path, title: str, seconds: float = 0) -> Path:
    """The audio file a download is: itself, or a zip's song (the one nearest `seconds` long, else named most
    like `title`, lossless first), unpacked beside it and the zip removed. NoTrack if it holds none."""
    ext = _ext(path.name)
    if ext in audio.CODECS:
        return path
    try:
        if not zipfile.is_zipfile(path):
            with path.open("rb") as f:
                head = f.read(20)
            if ext in ("rar", "7z"):
                raise NoTrack(f"A .{ext} archive. Echolot opens only zips.", by_hand=True)
            raise NoTrack(f"{_kind(ext, head)[0]}, no audio")
        with zipfile.ZipFile(path) as zf:
            return _song(zf, path.parent, title, seconds)
    except (RuntimeError, NotImplementedError, zipfile.BadZipFile, EOFError) as e:  # a password, a broken zip
        raise NoTrack("A zip Echolot can't open", by_hand=True) from e
    finally:
        path.unlink(missing_ok=True)


def _song(zf: zipfile.ZipFile, folder: Path, title: str, seconds: float) -> Path:
    files = [i for i in zf.infolist() if not i.is_dir() and not _hidden(i.filename)]
    tracks = [i for i in files if _ext(i.filename) in audio.CODECS and 0 < i.file_size <= MAX_BYTES]
    if not tracks:
        raise NoTrack(f"{_contents(zf, files)}, no audio" if files else "An empty zip")
    best: dict[str, zipfile.ZipInfo] = {}  # per name, its best format
    for i in sorted(tracks, key=lambda i: _order(_ext(i.filename))):
        best.setdefault(Path(_name(i)).stem.lower(), i)
    said = set(rules.words(title).split())

    def likeness(i: zipfile.ZipInfo) -> tuple[int, int]:
        named = set(rules.words(Path(_name(i)).stem).split())
        return len(said & named), -len(named - said)

    ranked = sorted(best.values(), key=likeness, reverse=True)
    if len(ranked) > SAMPLES and not likeness(ranked[0])[0]:
        raise NoTrack(f"{len(tracks)} audio files, none named like the song")
    out = [_extract(zf, i, folder) for i in ranked[: CANDIDATES if seconds else 1]]
    pick = min(out, key=lambda p: abs(audio.probe(p)[0] - seconds)) if seconds else out[0]  # (ties: by name)
    for p in out:
        if p != pick:
            p.unlink(missing_ok=True)
    return pick


def _extract(zf: zipfile.ZipFile, i: zipfile.ZipInfo, folder: Path) -> Path:
    dest = folder / (re.sub(r"[^\w\-. ()&',!]+", "_", _name(i))[-150:].lstrip(". ") or "download")
    with zf.open(i) as src, dest.open("wb") as out:
        shutil.copyfileobj(src, out, 1 << 20)
    return dest


def _contents(zf: zipfile.ZipFile, files: list[zipfile.ZipInfo]) -> str:
    """What a zip holds, its main kinds: "20 Serum presets", "3 MIDI files and a project file"."""
    kinds = collections.Counter(_kind(_ext(i.filename), _head(zf, i)) for i in files)
    main = [k for k in kinds if k[0] not in EXTRAS] or list(kinds)
    shown = sorted(main, key=lambda k: -kinds[k])[:2]
    said = " and ".join(one if kinds[(one, many)] == 1 else f"{kinds[(one, many)]} {many}" for one, many in shown)
    return said[0].upper() + said[1:]


def _kind(ext: str, head: bytes) -> tuple[str, str]:
    if ext == "fxp" and (plugin := PLUGINS.get(head[16:20])):
        return f"a {plugin} preset", f"{plugin} presets"
    return KINDS.get(ext) or ((f"a .{ext} file", f".{ext} files") if ext else ("a file", "files"))


def _head(zf: zipfile.ZipFile, i: zipfile.ZipInfo) -> bytes:
    if _ext(i.filename) != "fxp":
        return b""
    try:
        with zf.open(i) as f:
            return f.read(20)
    except (RuntimeError, NotImplementedError, zipfile.BadZipFile, EOFError):
        return b""


def _name(i: zipfile.ZipInfo) -> str:
    """A zipped file's name; one zipped without the UTF-8 flag (on a Mac) is UTF-8 all the same, not cp437."""
    name = Path(i.filename).name
    if i.flag_bits & 0x800:
        return name
    try:
        return name.encode("cp437").decode("utf-8")
    except UnicodeError:
        return name


def _order(ext: str) -> int:
    return audio.AUDIO.index(ext) if ext in audio.AUDIO else len(audio.AUDIO)


def _ext(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def _hidden(name: str) -> bool:
    return name.startswith("__MACOSX/") or Path(name).name.startswith(".")
