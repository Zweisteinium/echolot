"""Artists nobody follows, by their name: their artist on Deezer, for their picture (named_artists). Deezer lists
namesakes apart (artists.namesakes finds them), so a candidate counts only with proof: its most played songs there
share songs with the library's songs credited to that name (artists.same_profile), and no other candidate's do. A
wrong face is worse than none. No proof is remembered too, and either is asked again after AGAIN days. The artist's
page asks when it opens (web/artists.named_follow), the job ahead of it for the artists with the most songs
(jobs/faces)."""

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from echolot.library import artists, rules
from echolot.services import deezer

AGAIN = 30  # days until an artist is asked about again
MOST = 300  # library artists the job (jobs/faces) identifies, those with the most songs


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _since() -> str:
    return (datetime.now() - timedelta(days=AGAIN)).isoformat(timespec="seconds")


def fresh(con: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """What Echolot knows of a name asked about within AGAIN days: deezer_id (None: no proof) and picture."""
    sql = "SELECT deezer_id, picture FROM named_artists WHERE key = ? AND checked >= ?"
    return con.execute(sql, (key, _since())).fetchone()


def faces(con: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """Artist key -> {id, picture} of each name whose artist on Deezer was proven, however long ago."""
    rows = con.execute("SELECT key, deezer_id, picture FROM named_artists WHERE deezer_id IS NOT NULL")
    return {r[0]: {"id": r[1], "picture": r[2] or ""} for r in rows}


def identify(candidates: Iterable[Mapping[str, Any]], titles: Iterable[str]) -> dict[str, Any] | None:
    """Of the artists of a name on Deezer (artists.namesakes), the one whose most played songs share songs with
    `titles` (the library's songs credited to that name), when no other's do; None otherwise. DeezerError when
    Deezer does not answer."""
    titles = list(titles)
    proven = [dict(c) for c in candidates if artists.same_profile(titles, (t["title"] for t in deezer.top(c["id"])))]
    return proven[0] if len(proven) == 1 else None


def remember(con: sqlite3.Connection, key: str, found: Mapping[str, Any] | None) -> None:
    """Store what identify found for a name (None: no proof)."""
    aid, picture = (found["id"], found.get("picture")) if found else (None, None)
    with con:
        con.execute("INSERT OR REPLACE INTO named_artists VALUES (?, ?, ?, ?)", (key, aid, picture, _now()))


def look_up(
    con: sqlite3.Connection, name: str, candidates: Iterable[Mapping[str, Any]], titles: Iterable[str]
) -> dict[str, Any] | None:
    """identify and remember: the artist proven, or None. Nothing is stored without titles to prove it by, or
    when Deezer does not answer (DeezerError)."""
    titles = list(titles)
    if not titles:
        return None
    found = identify(candidates, titles)
    remember(con, rules.artist_key(name), found)
    return found


def credited(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Artist key -> {name (as most songs spell it), songs (files), titles} for the library's songs that have a file,
    by the names the platform credits (as the search field counts them: web/stats.quick_index)."""
    spellings: defaultdict[str, Counter] = defaultdict(Counter)
    files: defaultdict[str, set[str]] = defaultdict(set)
    titles: defaultdict[str, set[str]] = defaultdict(set)
    for r in con.execute("SELECT s.artist, s.artists, s.title, s.file FROM wanted s JOIN files f ON f.path = s.file"):
        for name in dict.fromkeys(json.loads(r["artists"] or "[]") or [r["artist"]]):
            if key := rules.artist_key(name or ""):
                spellings[key][name] += 1
                files[key].add(r["file"])
                titles[key].add(r["title"])
    out = {k: {"name": names.most_common(1)[0][0], "songs": len(files[k])} for k, names in spellings.items()}
    return {k: a | {"titles": titles[k]} for k, a in out.items()}


def known(con: sqlite3.Connection) -> set[str]:
    """The keys of the artists Echolot has a Deezer id of already: followed, or followed by a user on Spotify (their
    pictures are their own: artists.pictures)."""
    sql = (
        "SELECT name FROM artist_suggestions WHERE deezer_id IS NOT NULL UNION SELECT name FROM artist_settings "
        "UNION SELECT title FROM lists WHERE key LIKE ?"
    )
    return {rules.artist_key(n) for (n,) in con.execute(sql, (artists.KEY + "%",)) if n}


def due(con: sqlite3.Connection, most: int = MOST) -> list[dict[str, Any]]:
    """Of the `most` library artists with the most songs, those Echolot knows no Deezer id of and has not asked
    about within AGAIN days, the most songs first: key, name, titles."""
    found, skip = credited(con), known(con)
    asked = {r[0] for r in con.execute("SELECT key FROM named_artists WHERE checked >= ?", (_since(),))}
    ranked = sorted(found.items(), key=lambda kv: (-kv[1]["songs"], kv[0]))[:most]
    return [{"key": k} | a for k, a in ranked if k not in skip and k not in asked]


def forget(con: sqlite3.Connection) -> int:
    """Drop what Echolot knows of names no library song credits any more; how many."""
    keys = json.dumps(list(credited(con)))
    with con:
        sql = "DELETE FROM named_artists WHERE key NOT IN (SELECT value FROM json_each(?))"
        return con.execute(sql, (keys,)).rowcount
