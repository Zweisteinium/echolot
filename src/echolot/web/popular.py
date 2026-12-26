"""An artist's library songs in two orders: the most popular first (Deezer's top songs), or the ones the user played
most (Navidrome's counts). Each order has them all, so its queue goes on after the first songs."""

import re
import sqlite3
from typing import Any

from fastapi import Request

from echolot.library import named, rules
from echolot.services import deezer
from echolot.web import discography, kept, listening, stats

Songs = list[dict[str, Any]]
POPULAR, PLAYED = "popular:", "played:"  # queue keys popular:<Deezer artist id or nothing>:<name>
ENOUGH = 3  # played songs that make an order of their own worth showing
WAIT = 1.5  # s for Deezer's first answer, which is then kept
# a length of the same song, not another version of it
_LENGTH = re.compile(r"(?: (?:original|extended|radio|short|single|album|full))+(?: (?:edit|mix|version))?$")


def _title(title: str) -> str:
    return _LENGTH.sub("", rules.title_key(title))


def _top(con: sqlite3.Connection, aid: str, name: str) -> list[str]:
    """Titles, the most popular first. Empty without an artist on Deezer or an answer."""
    aid = aid or named.faces(con).get(rules.artist_key(name), {}).get("id", "")
    if not aid:
        return []
    try:
        return kept.soon("top", aid, lambda: [t["title"] for t in deezer.top(aid)], WAIT) or []
    except deezer.DeezerError:
        return []


def ranked(songs: Songs, top: list[str], plays: dict[str, int]) -> tuple[Songs, int]:
    """The popular ones first (how many), each title once, then the rest: the user's most played, then as they came."""
    rest = sorted(songs, key=lambda s: -plays.get(s["file"], 0))
    by_title: dict[str, dict[str, Any]] = {}
    for s in rest:
        by_title.setdefault(_title(s["title"]), s)
    first = [by_title[t] for t in dict.fromkeys(map(_title, top)) if t in by_title]
    taken = {s["file"] for s in first}
    return first + [s for s in rest if s["file"] not in taken], len(first)


def shelf(request: Request, con: sqlite3.Connection, aid: str, name: str, songs: Songs, most: int) -> dict[str, Any]:
    """The first songs of both orders with their queues. `played` is empty when it would add nothing."""
    plays = listening.counts(request, con) if songs else {}
    popular, known = ranked(songs, _top(con, aid, name) if songs else [], plays)
    played = [s for s in most_played(popular, plays) if plays.get(s["file"])]
    if not known or len(played) < ENOUGH:
        played = []
    where = f"{aid}:{name}"
    return {"rows": popular[:most], "played": played[:most], "queue": POPULAR + where, "played_queue": PLAYED + where}


def most_played(songs: Songs, plays: dict[str, int]) -> Songs:
    return sorted(songs, key=lambda s: -plays.get(s["file"], 0))


def queue(request: Request, con: sqlite3.Connection, key: str) -> tuple[str, Songs]:
    """The artist's name and all their songs in the key's order."""
    order, aid, name = key.split(":", 2) if key.count(":") > 1 else (key, "", "")
    uid = stats.scope(request.state.user)
    songs = discography.library(con, uid, aid, name) if aid else stats.artist_songs(con, uid, name)
    plays = listening.counts(request, con)
    popular, _ = ranked(songs, _top(con, aid, name), plays)
    return name, most_played(popular, plays) if f"{order}:" == PLAYED else popular
