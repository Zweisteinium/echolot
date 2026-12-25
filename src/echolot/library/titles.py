"""The artist and title of an upload from the names its site shows."""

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
    return {w for w in rules.title_key(text).split() if w in rules.VERSION_WORDS or VERSION.fullmatch(w)}


def plain_title(text: str) -> str:
    feat = re.compile(r"\b(?:feat|ft)\b", re.I)

    def bracket(m: re.Match) -> str:
        return m.group(0) if m.group(1) and (feat.search(m.group(1)) or versions_in(m.group(1))) else ""

    text = DECORATION.sub(bracket, text)
    text = re.sub(r"\s+[|•]\s.*$", "", text)
    return re.sub(r"\s+", " ", tagging.clean_title(text, "")).strip(" -–—|")  # "[Genre] - A - T" becomes "A - T"


def track_names(
    con: sqlite3.Connection, uploader: str, artist: str, title: str, known: set[str] | None = None
) -> tuple[str, str]:
    """Without release decoration, swapped when the title is one of your Spotify artists and the artist is not."""
    a, t = ytdlp.artist_title(uploader, artist, title)
    t = tagging.clean_title(t, a)
    known = spotify_artists(con) if known is None else known
    if t.count("(") != t.count(")") or t.count("[") != t.count("]"):
        log.info("soundcloud: an odd title, as uploaded? %r -> %s - %s", title, a, t)
    if rules.artist_key(t) in known and rules.artist_key(a) not in known:
        return t, a
    return a, t


def spotify_artists(con: sqlite3.Connection) -> set[str]:
    rows = con.execute("SELECT artist, artists FROM songs WHERE service = 'spotify'")
    names = [n for r in rows for n in [r["artist"], *json.loads(r["artists"] or "[]")] if n]
    return {rules.artist_key(n) for n in names}
