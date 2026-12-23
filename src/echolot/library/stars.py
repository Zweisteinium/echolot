"""Hearts in Navidrome for the songs people like. A song in one of a user's likes lists (Spotify Liked Songs,
SoundCloud Likes, YouTube Likes: sources.likes), or that they gave a heart in a player before the library had it
(discover_likes.hearted, web/wishes), gets a heart in their Navidrome account on its file
(songs.file, the one their playlists play). Echolot notes each heart it gave (stars) and acts only on changes:
a song liked or unliked, or with another file now (an upgrade). It takes back only its own hearts, of songs
that left a list the user still follows: a heart the user gave first stays, one they took back in a player is
not given again, and an unfollowed list leaves its hearts. A file Navidrome has not read yet gets its heart at
a later upkeep. A heart the user took back in Echolot's player (taken_back, web/listening) stays off for
that like, on a better file too. One taken back in another app is noticed the same way, once a day (CHECK):
Navidrome tells only while it still has that file. Hearts go in the order the songs were liked (list_songs.added, across the
lists), so a player's recently hearted follows it (Navidrome stamps each heart when given); when that order changes
(ORDER), all are given again once, in the new order, as soon as all of the user's likes are timed."""

import sqlite3
import time
from collections import defaultdict
from typing import TYPE_CHECKING

from echolot import db

if TYPE_CHECKING:
    from echolot.services import navidrome

Key = tuple[str, str]  # (list key, song key)
FOLLOWED = (  # each user's likes lists, read at least once
    "SELECT so.user_id, so.key FROM sources so JOIN users u ON u.id = so.user_id AND NOT u.disabled "
    "JOIN lists l ON l.key = so.key AND l.fetched WHERE so.likes AND so.enabled"
)
LIKED = "SELECT 1 FROM discover_likes d WHERE d.user_id = x.user_id AND d.song_id = 'ex-' || substr(ls.song_key, 10)"
LIKED = f"(x.key NOT LIKE 'discover:%' OR EXISTS ({LIKED} AND d.hearted))"  # (of the downloads: those with a heart)
CHECK = (
    86400  # s until Navidrome is asked again which of Echolot's hearts are still there (meta stars_checked:<user id>)
)
FEW = 20  # hearts gone at once are always taken for the user's
UNTIMED = f"SELECT 1 FROM ({FOLLOWED}) x JOIN list_songs ls ON ls.list_key = x.key WHERE x.user_id = ?"
UNTIMED += " AND ls.added IS NULL"
ORDER = "liked"  # the hearts' order (meta stars_order:<user id>): when the songs were liked


def file_of(path: str, tracks: str, yours: str = "") -> str | None:
    """The library file of a path in Navidrome's library: relative to the library folder, named `tracks`, wherever
    that is in Navidrome's library; a file of your music folder in its folder `yours` as ../<yours>/..."""
    path = "/" + path
    if (at := path.find(f"/{tracks}/")) >= 0:
        return path[at + len(tracks) + 2 :]
    if yours == ".":  # (all of the music directory, Navidrome's library)
        return f"..{path}"
    if yours and (at := path.find(f"/{yours}/")) >= 0:
        return f"../{yours}/{path[at + len(yours) + 2 :]}"
    return None


def _index(svc: "navidrome.Service", tracks: str, yours: str = "") -> dict[str, str]:
    """Navidrome's song ids by file (file_of)."""
    out: dict[str, str] = {}
    for s in svc.songs():
        if not s.get("missing") and (file := file_of(s.get("path") or "", tracks, yours)):
            out.setdefault(file, s["id"])
    return out


def _taken(had: dict[Key, tuple[str, int, int]], index: dict[str, str], starred: set[str]) -> dict[Key, int]:
    """What changed of the hearts Echolot gave, where Navidrome has their file: 1 one the user took back since, 0 one
    they gave again. Nothing when most are gone at once: a new Navidrome, not the user."""
    now = {k: int(nid not in starred) for k, (f, ours, _) in had.items() if ours and (nid := index.get(f))}
    if sum(now.values()) > max(FEW, len(now) / 2):
        return {}
    return {k: gone for k, gone in now.items() if gone != had[k][2]}


def still_liked(con: sqlite3.Connection, uid: int, file: str) -> list[str]:
    """The services where the user likes the song of a library file (the ones whose likes they sync)."""
    sql = (
        f"SELECT DISTINCT l.service FROM ({FOLLOWED}) x JOIN lists l ON l.key = x.key JOIN list_songs ls ON ls.list_key = "
        "x.key JOIN songs s ON s.key = ls.song_key WHERE x.user_id = ? AND s.file = ? AND l.service != 'discover'"
    )
    return [service for (service,) in con.execute(sql, (uid, file))]


def unhearted(con: sqlite3.Connection, uid: int, list_key: str) -> set[str]:
    """The songs of a likes list whose heart the user took back: the service still lists them as liked."""
    sql = "SELECT song_key FROM stars WHERE user_id = ? AND list_key = ? AND taken_back"
    return {key for (key,) in con.execute(sql, (uid, list_key))}


def sync(con: sqlite3.Connection, svc: "navidrome.Service", tracks: str, yours: str = "") -> str:
    """Give and take back the hearts of what changed in the likes lists since; what it did."""
    followed: dict[int, set[str]] = defaultdict(set)
    for uid, key in con.execute(FOLLOWED):
        followed[uid].add(key)
    want: dict[int, dict[Key, str]] = defaultdict(dict)  # in the order they get their hearts: the oldest like first
    songs = con.execute(
        f"SELECT x.user_id, x.key, ls.song_key, s.file FROM ({FOLLOWED}) x JOIN list_songs ls ON ls.list_key = x.key "
        f"JOIN songs s ON s.key = ls.song_key WHERE s.file IS NOT NULL AND {LIKED} ORDER BY ls.added, ls.position DESC, x.key"
    )
    for uid, list_key, song_key, file in songs:
        want[uid][(list_key, song_key)] = file
    given: dict[int, dict[Key, tuple[str, int, int]]] = defaultdict(dict)  # -> (file, ours, taken_back)
    stored = con.execute("SELECT user_id, list_key, song_key, file, ours, taken_back FROM stars")
    for uid, list_key, song_key, *row in stored:
        given[uid][(list_key, song_key)] = tuple(row)
    index: dict[str, str] | None = None
    hearts = back_ = waiting = again = 0
    for uid, name in con.execute("SELECT id, name FROM users WHERE NOT disabled").fetchall():
        mine, had = want[uid], given[uid]
        new = {k: f for k, f in mine.items() if k not in had or had[k][0] != f}
        gone = [k for k in had if k not in mine]
        off = {had[k][0] for k in gone if had[k][1] and k[0] in followed[uid]}  # unliked (an unfollowed list's stay)
        ours = {f for f, o, _ in had.values() if o}  # files with Echolot's heart
        redo = uid in followed and db.get_meta(con, f"stars_order:{uid}") != ORDER
        redo = redo and not con.execute(UNTIMED, (uid,)).fetchone()
        on: list[str] = []  # in the order the songs were liked
        rows = []
        due = bool(had) and time.time() - float(db.get_meta(con, f"stars_checked:{uid}") or 0) >= CHECK
        if new or off or redo or due:
            index = _index(svc, tracks, yours) if index is None else index
            starred = svc.starred(name)
            taken = _taken(had, index, starred)
            had |= {k: (*had[k][:2], gone) for k, gone in taken.items()}
            for k, f in mine.items():
                nid = index.get(f)
                if k not in new:  # given before: once more, in the new order
                    if redo and had[k][1] and nid in starred and nid not in on:
                        on.append(nid)
                        again += 1
                    continue
                if nid is None:
                    waiting += 1
                    continue
                kept_off = k in had and had[k][2]  # (taken back in Echolot's player: not on its new file either)
                if nid not in starred and nid not in on and not kept_off:
                    on.append(nid)
                if k in had and had[k][1]:
                    off.add(had[k][0])  # its file before (the song has a better one now)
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
