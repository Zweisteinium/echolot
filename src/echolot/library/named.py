"""Artists nobody follows: their artist on Deezer by name, for the picture. Deezer lists namesakes apart, so a
candidate counts only with proof: shared songs, or credits on the library's recordings. A wrong face is worse
than none."""

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

from echolot import db
from echolot.library import artists, rules
from echolot.services import deezer

AGAIN, MISSED = 30, 1  # days until asked again: proven, not proven
ASKED = 5  # recordings asked about at most
MOST = 300  # artists the job identifies, those with the most songs


_FRESH = "checked >= CASE WHEN deezer_id IS NULL THEN ? ELSE ? END"


def _since() -> tuple[str, str]:
    return db.now(-timedelta(days=MISSED)), db.now(-timedelta(days=AGAIN))


def fresh(con: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    sql = f"SELECT deezer_id, picture FROM named_artists WHERE key = ? AND {_FRESH}"
    return con.execute(sql, (key, *_since())).fetchone()


def faces(con: sqlite3.Connection) -> dict[str, dict[str, str]]:
    rows = con.execute("SELECT key, deezer_id, picture FROM named_artists WHERE deezer_id IS NOT NULL")
    return {r[0]: {"id": r[1], "picture": r[2] or ""} for r in rows}


def _recorded(key: str, isrcs: Iterable[str]) -> str | None:
    """The artist of that name Deezer credits with the most recordings, None on none or a tie."""
    credited = Counter(
        a["id"] for isrc in list(isrcs)[:ASKED] for a in deezer.credits(isrc) if rules.artist_key(a["name"]) == key
    )
    ranked = credited.most_common(2)
    return ranked[0][0] if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]) else None


def identify(
    name: str, candidates: Iterable[Mapping[str, Any]], titles: Iterable[str], isrcs: Iterable[str] = ()
) -> dict[str, Any] | None:
    """The candidate whose top songs share `titles` and no other's do, else the one credited with `isrcs`. Of
    several matches only the best known (the others are doubles). Raises DeezerError."""
    titles, candidates = list(titles), [dict(c) for c in candidates]
    proven = [c for c in candidates if artists.same_profile(titles, (t["title"] for t in deezer.top(c["id"])))]
    if len(proven) == 1:
        return proven[0]
    aid = _recorded(rules.artist_key(name), isrcs)
    if aid is None or (proven and aid != max(proven, key=lambda c: c["fans"] or 0)["id"]):
        return None
    return next((c for c in candidates if c["id"] == aid), None) or deezer.artist(aid)


def remember(con: sqlite3.Connection, key: str, found: Mapping[str, Any] | None) -> None:
    aid, picture = (found["id"], found.get("picture")) if found else (None, None)
    with con:
        con.execute("INSERT OR REPLACE INTO named_artists VALUES (?, ?, ?, ?)", (key, aid, picture, db.now()))


def look_up(
    con: sqlite3.Connection,
    name: str,
    candidates: Iterable[Mapping[str, Any]],
    titles: Iterable[str],
    isrcs: Iterable[str] = (),
) -> dict[str, Any] | None:
    """identify and remember, nothing stored without titles."""
    titles = list(titles)
    if not titles:
        return None
    found = identify(name, candidates, titles, isrcs)
    remember(con, rules.artist_key(name), found)
    return found


def credited(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    spellings: defaultdict[str, Counter] = defaultdict(Counter)
    files: defaultdict[str, set[str]] = defaultdict(set)
    titles: defaultdict[str, set[str]] = defaultdict(set)
    isrcs: defaultdict[str, set[str]] = defaultdict(set)
    sql = "SELECT s.artist, s.artists, s.title, s.file, s.isrc FROM wanted s JOIN files f ON f.path = s.file"
    for r in con.execute(sql):
        for name in dict.fromkeys(json.loads(r["artists"] or "[]") or [r["artist"]]):
            if key := rules.artist_key(name or ""):
                spellings[key][name] += 1
                files[key].add(r["file"])
                titles[key].add(r["title"])
                isrcs[key] |= {r["isrc"]} - {None, ""}
    out = {k: {"name": names.most_common(1)[0][0], "songs": len(files[k])} for k, names in spellings.items()}
    return {k: a | {"titles": titles[k], "isrcs": sorted(isrcs[k])} for k, a in out.items()}


def known(con: sqlite3.Connection) -> set[str]:
    sql = (
        "SELECT name FROM artist_suggestions WHERE deezer_id IS NOT NULL UNION SELECT name FROM artist_settings "
        "UNION SELECT title FROM lists WHERE key LIKE ?"
    )
    return {rules.artist_key(n) for (n,) in con.execute(sql, (artists.KEY + "%",)) if n}


def due(con: sqlite3.Connection, most: int = MOST) -> list[dict[str, Any]]:
    found, skip = credited(con), known(con)
    asked = {r[0] for r in con.execute(f"SELECT key FROM named_artists WHERE {_FRESH}", _since())}
    ranked = sorted(found.items(), key=lambda kv: (-kv[1]["songs"], kv[0]))[:most]
    return [{"key": k} | a for k, a in ranked if k not in skip and k not in asked]


def forget(con: sqlite3.Connection) -> int:
    keys = json.dumps(list(credited(con)))
    with con:
        sql = "DELETE FROM named_artists WHERE key NOT IN (SELECT value FROM json_each(?))"
        return con.execute(sql, (keys,)).rowcount
