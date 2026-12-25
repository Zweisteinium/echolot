"""Hearts in Navidrome for liked songs, on the file their playlists play. Echolot notes each heart it gave (stars)
and acts only on changes. It takes back only its own, of songs that left a followed list: a heart the user gave
first stays, one they took back is not given again. Hearts are given oldest like first, as Navidrome stamps them
when given."""

import sqlite3
import time
from collections import defaultdict
from typing import TYPE_CHECKING

from echolot import db

if TYPE_CHECKING:
    from echolot.services import navidrome

Key = tuple[str, str]  # (list key, song key)
FOLLOWED = (  # likes lists read at least once
    "SELECT so.user_id, so.key FROM sources so JOIN users u ON u.id = so.user_id AND NOT u.disabled "
    "JOIN lists l ON l.key = so.key AND l.fetched WHERE so.likes AND so.enabled"
)
LIKED = "SELECT 1 FROM discover_likes d WHERE d.user_id = x.user_id AND d.song_id = 'ex-' || substr(ls.song_key, 10)"
LIKED = f"(x.key NOT LIKE 'discover:%' OR EXISTS ({LIKED} AND d.hearted))"  # of the downloads, only those with a heart
CHECK = 86400  # s until Navidrome is asked again which of Echolot's hearts are still there
FEW = 20  # hearts gone at once that are still taken for the user's
UNTIMED = f"SELECT 1 FROM ({FOLLOWED}) x JOIN list_songs ls ON ls.list_key = x.key WHERE x.user_id = ?"
UNTIMED += " AND ls.added IS NULL"
ORDER = "liked"  # meta stars_order:<user id>, a new value gives all hearts again


def file_of(path: str, tracks: str, yours: str = "") -> str | None:
    """The path relative to the library folder `tracks`, or ../<yours>/... for your music folder."""
    path = "/" + path
    if (at := path.find(f"/{tracks}/")) >= 0:
        return path[at + len(tracks) + 2 :]
    if yours == ".":  # all of the music directory
        return f"..{path}"
    if yours and (at := path.find(f"/{yours}/")) >= 0:
        return f"../{yours}/{path[at + len(yours) + 2 :]}"
    return None


def _index(svc: "navidrome.Service", tracks: str, yours: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for s in svc.songs():
        if not s.get("missing") and (file := file_of(s.get("path") or "", tracks, yours)):
            out.setdefault(file, s["id"])
    return out


def _taken(had: dict[Key, tuple[str, int, int]], index: dict[str, str], starred: set[str]) -> dict[Key, int]:
    """1: a heart the user took back, 0: given again. Nothing when most are gone at once: a new Navidrome."""
    now = {k: int(nid not in starred) for k, (f, ours, _) in had.items() if ours and (nid := index.get(f))}
    if sum(now.values()) > max(FEW, len(now) / 2):
        return {}
    return {k: gone for k, gone in now.items() if gone != had[k][2]}


def still_liked(con: sqlite3.Connection, uid: int, file: str) -> list[str]:
    sql = (
        f"SELECT DISTINCT l.service FROM ({FOLLOWED}) x JOIN lists l ON l.key = x.key JOIN list_songs ls ON ls.list_key = "
        "x.key JOIN songs s ON s.key = ls.song_key WHERE x.user_id = ? AND s.file = ? AND l.service != 'discover'"
    )
    return [service for (service,) in con.execute(sql, (uid, file))]


def unhearted(con: sqlite3.Connection, uid: int, list_key: str) -> set[str]:
    sql = "SELECT song_key FROM stars WHERE user_id = ? AND list_key = ? AND taken_back"
    return {key for (key,) in con.execute(sql, (uid, list_key))}


def sync(con: sqlite3.Connection, svc: "navidrome.Service", tracks: str, yours: str = "") -> str:
    followed: dict[int, set[str]] = defaultdict(set)
    for uid, key in con.execute(FOLLOWED):
        followed[uid].add(key)
    want: dict[int, dict[Key, str]] = defaultdict(dict)  # oldest like first
    songs = con.execute(
        f"SELECT x.user_id, x.key, ls.song_key, s.file FROM ({FOLLOWED}) x JOIN list_songs ls ON ls.list_key = x.key "
        f"JOIN songs s ON s.key = ls.song_key WHERE s.file IS NOT NULL AND {LIKED} ORDER BY ls.added, ls.position DESC, x.key"
    )
    for uid, list_key, song_key, file in songs:
        want[uid][(list_key, song_key)] = file
    given: dict[int, dict[Key, tuple[str, int, int]]] = defaultdict(dict)
    stored = con.execute("SELECT user_id, list_key, song_key, file, ours, taken_back FROM stars")
    for uid, list_key, song_key, *row in stored:
        given[uid][(list_key, song_key)] = tuple(row)
    index: dict[str, str] | None = None
    hearts = back_ = waiting = again = 0
    for uid, name in con.execute("SELECT id, name FROM users WHERE NOT disabled").fetchall():
        mine, had = want[uid], given[uid]
        new = {k: f for k, f in mine.items() if k not in had or had[k][0] != f}
        gone = [k for k in had if k not in mine]
        off = {had[k][0] for k in gone if had[k][1] and k[0] in followed[uid]}  # an unfollowed list's hearts stay
        ours = {f for f, o, _ in had.values() if o}
        redo = uid in followed and db.get_meta(con, f"stars_order:{uid}") != ORDER
        redo = redo and not con.execute(UNTIMED, (uid,)).fetchone()
        on: list[str] = []
        rows = []
        due = bool(had) and time.time() - float(db.get_meta(con, f"stars_checked:{uid}") or 0) >= CHECK
        if new or off or redo or due:
            index = _index(svc, tracks, yours) if index is None else index
            starred = svc.starred(name)
            taken = _taken(had, index, starred)
            had |= {k: (*had[k][:2], gone) for k, gone in taken.items()}
            for k, f in mine.items():
                nid = index.get(f)
                if k not in new:  # given before: again, in the new order
                    if redo and had[k][1] and nid in starred and nid not in on:
                        on.append(nid)
                        again += 1
                    continue
                if nid is None:
                    waiting += 1
                    continue
                kept_off = k in had and had[k][2]  # taken back in Echolot: not on the new file either
                if nid not in starred and nid not in on and not kept_off:
                    on.append(nid)
                if k in had and had[k][1]:
                    off.add(had[k][0])  # the song's earlier file
                echolots = had[k][1] if k in had else int(nid not in starred or f in ours)
                rows.append((uid, *k, f, echolots, int(kept_off)))
            back = [nid for f in off - set(mine.values()) if (nid := index.get(f)) and nid in starred]
            svc.star(name, on)
            svc.star(name, back, on=False)
            hearts, back_ = hearts + len(on), back_ + len(back)
            with con:
                sql = "UPDATE stars SET taken_back = ? WHERE user_id = ? AND list_key = ? AND song_key = ?"
                con.executemany(sql, [(gone, uid, *k) for k, gone in taken.items()])
                db.set_meta(con, f"stars_checked:{uid}", str(int(time.time())))
        with con:
            if redo:
                db.set_meta(con, f"stars_order:{uid}", ORDER)
            unstarred = "DELETE FROM stars WHERE user_id = ? AND list_key = ? AND song_key = ?"
            con.executemany(unstarred, [(uid, *k) for k in gone])
            con.executemany("INSERT OR REPLACE INTO stars VALUES (?, ?, ?, ?, ?, ?)", rows)
    hearts -= again
    done = [f"{hearts} hearts given in Navidrome"] if hearts else []
    done += [f"{again} given again in the order they were liked"] if again else []
    done += [f"{back_} taken back"] if back_ else []
    return ", ".join(done + ([f"{waiting} wait for Navidrome to read their file"] if waiting else []))
