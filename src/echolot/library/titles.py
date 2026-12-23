"""The artist and title of an upload, from the names its site shows: a video title without its decoration
(plain_title), a SoundCloud track's (track_names)."""

import json
import logging
import re
import sqlite3

from echolot.library import rules, tagging
from echolot.services import ytdlp

log = logging.getLogger(__name__)
VERSION = re.compile(
    r"\b(?:remix|mix|edit|bootleg|vip|rework|flip|extended|live|cover|remake|version|sped|slowed|nightcore)\b", re.I
)
DECORATION = re.compile(r"\s*[\(\[\{]([^\)\]\}]*)[\)\]\}]|\s+official\s+(?:music\s+)?(?:video|audio)\b", re.I)


def versions_in(text: str) -> set[str]:
    """The words of text that name another recording (rules.VERSION_WORDS, VERSION's): an instrumental, a live
    take, Pt. 2."""
    return {w for w in rules.title_key(text).split() if w in rules.VERSION_WORDS or VERSION.fullmatch(w)}


def plain_title(text: str) -> str:
    """A video title without decoration: brackets that name no version or featured artist ("[HQ Full]",
    "(THER-108)"), "Official Video" (tagging.clean_title's too), what follows a bar ("| Label")."""
    feat = re.compile(r"\b(?:feat|ft)\b", re.I)

    def bracket(m: re.Match) -> str:
        return m.group(0) if m.group(1) and (feat.search(m.group(1)) or versions_in(m.group(1))) else ""

    text = DECORATION.sub(bracket, text)
    text = re.sub(r"\s+[|•]\s.*$", "", text)  # "Title | Label"
    return re.sub(r"\s+", " ", tagging.clean_title(text, "")).strip(" -–—|")  # ("[Genre] - A - T": "A - T")


def track_names(
    con: sqlite3.Connection, uploader: str, artist: str, title: str, known: set[str] | None = None
) -> tuple[str, str]:
    """A SoundCloud track's artist and title (ytdlp.artist_title) without release decoration
    (tagging.clean_title: "[Free DL]", "( deleting soon save it on spotify )"), turned round when the title
    is an artist of your Spotify songs (`known`, if read already: spotify_artists) and the artist is not:
    "Outside (Hardstyle) - crypvolk", uploaded by neither."""
    a, t = ytdlp.artist_title(uploader, artist, title)
    t = tagging.clean_title(t, a)
    known = spotify_artists(con) if known is None else known
    if t.count("(") != t.count(")") or t.count("[") != t.count("]"):
        log.info("soundcloud: an odd title, as uploaded? %r -> %s - %s", title, a, t)
    if rules.artist_key(t) in known and rules.artist_key(a) not in known:
        return t, a
    return a, t


def spotify_artists(con: sqlite3.Connection) -> set[str]:
    """The artist keys of your Spotify songs (track_names)."""
    rows = con.execute("SELECT artist, artists FROM songs WHERE service = 'spotify'")
    names = [n for r in rows for n in [r["artist"], *json.loads(r["artists"] or "[]")] if n]
    return {rules.artist_key(n) for n in names}
