"""Combined playlists: several of a user's playlists as one, each recording once ("Trance" of a Spotify playlist, a
SoundCloud set and their own). In sync, or a copy of the moment it was made.

Why they are no rows of lists and list_songs, but tables of their own worked out when read: a row in list_songs says
that a song is on a playlist at its source. The searches, Missing, "on 3 playlists", the statistics, the history, the
changes ("left the playlist"), the artists' rules, the hearts and Mitschnitt all go by those rows, some forty
queries. A combined playlist adds no song and wants none, so each of them would have to leave its rows out, and the
next one written would forget to. Here nothing counts it unless it asks for it (rows, get).

Worked out when read, nothing has to follow a sync either: a song that comes, goes, gets its file or a better one
shows with the next look, one that leaves a playlist stays while another has it. 20 playlists with 17,000
songs take 0.2 s, once for all the pages that show them (web/cache).

What is stored: the name and choices (combined), its playlists in order (combined_lists), and the songs of those that
no longer follow their source (combined_songs): each playlist of a copy, and one the user stopped syncing. Stopping
deletes nothing elsewhere either, so its songs stay as they were (settle) until the user takes it out, and follow
again once it is synced again. A playlist of their own the user deletes goes, songs and all. The configuration file
leaves combined playlists out, as it does the user's own.

Order (ARRANGE): by when a song came into its playlist, the earliest of a recording's places. Many share one time:
an album added at once, all songs a SoundCloud set or YouTube playlist had when Echolot first saw it. Those stay
together, playlist by playlist, each in its own order."""

import json
import secrets
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from echolot.library import catalog, rules

SERVICE = "combined"  # as the pages name its kind (lists.service of the others)
KEY = SERVICE + ":"  # a combined playlist's key: combined:<12 hex>, where another has its list key
ARRANGE = {"oldest": "Oldest added first", "newest": "Newest added first", "blocks": "One after another"}
LONGEST_NAME = 80  # characters
MOST = 100  # combined playlists of a user, and playlists in one
NOT_YOURS = "That is not one of your combined playlists any more."
_QUALITY = {name: -n for n, (name, _) in enumerate(catalog.QUALITY)}  # files.quality -> the better the higher


class Refused(ValueError):
    """What the user asked for can't be done (the message says why)."""


def is_one(key: str) -> bool:
    return key.startswith(KEY)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- reading

# one as a row of lists, for what shows a playlist (stats.get_list)
_AS_LIST = (
    f"SELECT key, '{SERVICE}' AS service, title, '' AS url, 0 AS position, playlist, 1 AS fetched, NULL AS cover_url, "
    "NULL AS cover_file, NULL AS snapshot, NULL AS fetched_at, NULL AS creator, user_id, arrange, copied FROM combined"
)
_FOLLOWED = (  # (c: combined, x: combined_lists) the user still syncs the playlist
    "EXISTS (SELECT 1 FROM sources src WHERE src.user_id = c.user_id AND src.key = x.list_key AND src.enabled)"
)


def get(con: sqlite3.Connection, key: str, user_id: int | None = None) -> sqlite3.Row | None:
    """A combined playlist as a row of lists, if it is the user's (or anyone's, for None)."""
    mine, args = ("", ()) if user_id is None else (" AND user_id = ?", (user_id,))
    return con.execute(f"{_AS_LIST} WHERE key = ?{mine}", (key, *args)).fetchone()


def of(con: sqlite3.Connection, user_id: int | None = None) -> list[sqlite3.Row]:
    """The user's combined playlists (everyone's for None) as rows of lists, the oldest first."""
    mine, args = ("", ()) if user_id is None else (" WHERE user_id = ?", (user_id,))
    return con.execute(f"{_AS_LIST}{mine} ORDER BY added, key", args).fetchall()


def parts(con: sqlite3.Connection, key: str) -> list[sqlite3.Row]:
    """The playlists in it, in order: name, kind, cover, how many songs, since when it is kept as it was (kept) and
    whether the user syncs it (followed)."""
    count = "(SELECT count(*) FROM {0} n WHERE {1}n.list_key = x.list_key)"
    stored, listed = count.format("combined_songs", "n.combined = x.combined AND "), count.format("list_songs", "")
    return con.execute(
        "SELECT x.list_key AS key, coalesce(l.title, x.title) AS title, coalesce(l.service, x.service) AS service, "
        f"l.cover_url, x.kept, {_FOLLOWED} AS followed, CASE WHEN x.kept IS NULL THEN {listed} ELSE {stored} END AS songs "
        "FROM combined_lists x JOIN combined c ON c.key = x.combined LEFT JOIN lists l ON l.key = x.list_key "
        "WHERE x.combined = ? ORDER BY x.position",
        (key,),
    ).fetchall()


def rows(con: sqlite3.Connection, key: str) -> tuple[str, str]:
    """(SQL of a table (position, song_key), its one argument): the songs of any playlist, a combined one's worked
    out now (songs)."""
    if is_one(key):
        return "(SELECT key AS position, value AS song_key FROM json_each(?))", json.dumps(songs(con, key))
    return "(SELECT position, song_key FROM list_songs WHERE list_key = ?)", key


_COLUMNS = (
    "x.position AS part, p.position, coalesce(p.added, '') AS added, s.key, s.service, s.artist, s.title, s.length, "
    "s.isrc, s.file, s.close_match, f.quality, f.kbps"
)
_PLACES = (  # every place of every song: of the playlists as they are now, and of those kept as they were
    f"SELECT {_COLUMNS} FROM combined_lists x JOIN combined c ON c.key = x.combined "
    "JOIN list_songs p ON p.list_key = x.list_key JOIN songs s ON s.key = p.song_key LEFT JOIN files f ON f.path = s.file "
    f"WHERE x.combined = :key AND x.kept IS NULL AND {_FOLLOWED} UNION ALL "
    f"SELECT {_COLUMNS} FROM combined_lists x "
    "JOIN combined_songs p ON p.combined = x.combined AND p.list_key = x.list_key "
    "JOIN songs s ON s.key = p.song_key LEFT JOIN files f ON f.path = s.file WHERE x.combined = :key "
    # (without a file and on no playlist any more, nothing looks for it)
    "AND x.kept IS NOT NULL AND (s.file IS NOT NULL OR EXISTS (SELECT 1 FROM list_songs w WHERE w.song_key = s.key))"
)


def songs(con: sqlite3.Connection, key: str) -> list[str]:
    """Its songs' keys in order, each recording once: as its song with the best file."""
    row = con.execute("SELECT arrange FROM combined WHERE key = ?", (key,)).fetchone()
    return _merged(con.execute(_PLACES, {"key": key}).fetchall(), row["arrange"]) if row else []


def _merged(places: list[sqlite3.Row], arrange: str) -> list[str]:
    known = {r["key"]: r for r in places}
    stands = _recordings(known.values())
    groups: dict[str, list[sqlite3.Row]] = {}
    for r in places:
        groups.setdefault(stands[r["key"]], []).append(r)
    if arrange == "blocks":
        order = sorted(groups.values(), key=lambda g: min((r["part"], r["position"]) for r in g))
    else:  # by its earliest time, the same times by their place
        first = [(min((r["added"], r["part"], r["position"]) for r in g), g) for g in groups.values()]
        first.sort(key=lambda f: f[0][1:])
        first.sort(key=lambda f: f[0][0], reverse=arrange == "newest")
        order = [g for _, g in first]
    return [max(g, key=_worth)["key"] for g in order]


def _worth(r: sqlite3.Row) -> tuple:
    """Which song stands for its recording: one with a file, of its own version, the best quality; then the one
    there first."""
    file = (r["file"] is not None, not r["close_match"], _QUALITY.get(r["quality"], -9), r["kbps"] or 0)
    return (*file, -r["part"], -r["position"])


def _recordings(found: Iterable[sqlite3.Row]) -> dict[str, str]:
    """song key -> the key standing for its recording. One recording: the same library file (what plays is the
    same), the same ISRC (at a like length and of the same version: Spotify gives a live take or an edit the
    song's own at times), and songs without a file by the names and length the library matches them to one file by
    (Catalog.find). An unreleased song is nobody's twin."""
    found = list(found)
    stands = {r["key"]: r["key"] for r in found}

    def root(key: str) -> str:
        while stands[key] != key:
            stands[key] = key = stands[stands[key]]
        return key

    files: dict[str, str] = {}
    isrcs: dict[str, list[sqlite3.Row]] = {}
    names: dict[str, list[sqlite3.Row]] = {}
    for r in found:
        if r["file"]:
            stands[root(r["key"])] = root(files.setdefault(r["file"], r["key"]))
        if isrc := (r["isrc"] or "").upper().replace("-", ""):
            isrcs.setdefault(isrc, []).append(r)
        if not r["file"] and r["service"] != catalog.LOCAL and (title := rules.title_key(r["title"])):
            names.setdefault(title, []).append(r)
    for same, group in [(_same_version, g) for g in isrcs.values()] + [(_same_names, g) for g in names.values()]:
        for n, a in enumerate(group):
            for b in group[n + 1 :]:
                if root(a["key"]) != root(b["key"]) and same(a, b):
                    stands[root(b["key"])] = root(a["key"])
    return {key: root(key) for key in stands}


def _same_version(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    same = rules.version_words(a["title"]) == rules.version_words(b["title"])
    return same and rules.same_length(a["length"], b["length"])


def _same_names(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    if rules.mix_cut(a["title"]) or rules.mix_cut(b["title"]) or not (a["length"] and b["length"]):
        return False
    named = rules.artist_keys(a["artist"]) & rules.artist_keys(b["artist"]) and rules.same_feat(a["title"], b["title"])
    return bool(named) and _same_version(a, b)


def changed(con: sqlite3.Connection, key: str) -> str:
    """When a song last came into one of its playlists, or it was made: what the pages order playlists by."""
    live = "SELECT max(p.added) FROM combined_lists x JOIN list_songs p ON p.list_key = x.list_key"
    kept = "SELECT max(added) FROM combined_songs WHERE combined = ?"
    made = "SELECT added FROM combined WHERE key = ?"
    sql = f"SELECT ({live} WHERE x.combined = ? AND x.kept IS NULL), ({kept}), ({made})"
    return max(when or "" for when in con.execute(sql, (key, key, key)).fetchone())


def kept_for(user_id: int, column: str = "s.key") -> tuple[str, tuple]:
    """(SQL condition, args): `column` is a song a combined playlist of the user's keeps. It plays for them though it
    may be on none of their playlists any more."""
    kept = "SELECT 1 FROM combined_songs ks JOIN combined kc ON kc.key = ks.combined"
    return f"EXISTS ({kept} WHERE ks.song_key = {column} AND kc.user_id = ?)", (user_id,)


# ---------------------------------------------------------------- changes


def choices(con: sqlite3.Connection, user_id: int, key: str = "") -> list[dict[str, Any]]:
    """The playlists the user can put into one: those in `key` first, in its order, then the others they sync,
    likes, artists and their own, in the Library's order of lists. picked: in `key`; kept, followed: parts."""
    inside = [dict(r) | {"picked": True} for r in parts(con, key)] if key else []
    there = {r["key"] for r in inside}
    sql = (
        "SELECT l.key, l.title, l.service, l.cover_url, (SELECT count(*) FROM list_songs WHERE list_key = l.key) AS songs "
        "FROM sources src JOIN lists l ON l.key = src.key WHERE src.user_id = ? AND src.enabled AND l.service != 'discover' "
        "ORDER BY l.position"
    )
    others = [dict(r) for r in con.execute(sql, (user_id,)) if r["key"] not in there]
    return inside + [r | {"picked": False, "kept": None, "followed": 1} for r in others]


def _name(con: sqlite3.Connection, user_id: int, name: str, key: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise Refused("A playlist needs a name.")
    if len(name) > LONGEST_NAME:
        raise Refused(f"A playlist's name has at most {LONGEST_NAME} characters.")
    taken = (
        "SELECT 1 FROM combined WHERE user_id = :uid AND key != :key AND lower(title) = lower(:name) UNION ALL "
        "SELECT 1 FROM sources WHERE user_id = :uid AND service = :own AND lower(title) = lower(:name)"
    )
    if con.execute(taken, {"uid": user_id, "key": key, "name": name, "own": catalog.LOCAL}).fetchone():
        raise Refused(f"You have a playlist named {name} already.")
    return name


def save(
    con: sqlite3.Connection, user_id: int, name: str, lists: list[str], arrange: str, copy: bool, key: str = ""
) -> str:
    """A new combined playlist of the user's, or `key` changed: its name, its playlists in this order (each one the
    user syncs, or in it already), its order and whether it is a copy. A copy put back in sync takes the songs its
    playlists have now. Returns its key."""
    if key and get(con, key, user_id) is None:
        raise Refused(NOT_YOURS)
    if not key and len(of(con, user_id)) >= MOST:
        raise Refused(f"You have {MOST} combined playlists already. Delete one to make another.")
    name, lists = _name(con, user_id, name, key), list(dict.fromkeys(lists))
    known = {r["key"]: r for r in choices(con, user_id, key)}
    if any(k not in known for k in lists):
        raise Refused("One of those is not your playlist any more. Pick them again.")
    if len(lists) < (1 if key else 2):  # (one is left where the user deleted the others)
        raise Refused("Pick at least two playlists." if not key else "Keep at least one playlist in it.")
    if len(lists) > MOST:
        raise Refused(f"A combined playlist takes at most {MOST} playlists.")
    if arrange not in ARRANGE:
        raise Refused("No such order.")
    new = key or f"{KEY}{secrets.token_hex(6)}"
    copied = "CASE WHEN ? THEN coalesce(copied, ?) END"  # (still a copy: of the day it was made)
    marks = ", ".join("?" * len(lists))
    with con:
        if not key:
            row = (new, user_id, name, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
            con.execute("INSERT INTO combined (key, user_id, title, added) VALUES (?, ?, ?, ?)", row)
        sql = f"UPDATE combined SET title = ?, arrange = ?, copied = {copied} WHERE key = ?"
        con.execute(sql, (name, arrange, int(copy), _now(), new))
        con.execute(f"DELETE FROM combined_lists WHERE combined = ? AND list_key NOT IN ({marks})", (new, *lists))
        con.executemany(
            "INSERT INTO combined_lists (combined, list_key, position, title, service) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (combined, list_key) DO UPDATE SET position = excluded.position",
            [(new, k, n, known[k]["title"], known[k]["service"]) for n, k in enumerate(lists)],
        )
        settle(con)
    return new


def show_playlist(con: sqlite3.Connection, user_id: int, key: str, on: bool) -> None:
    """Also a playlist in the music server, or not."""
    with con:
        done = con.execute("UPDATE combined SET playlist = ? WHERE key = ? AND user_id = ?", (int(on), key, user_id))
    if not done.rowcount:
        raise Refused(NOT_YOURS)


def delete(con: sqlite3.Connection, user_id: int, key: str) -> str:
    """The combined playlist goes, no song, file or other playlist with it. Returns its name."""
    if (row := get(con, key, user_id)) is None:
        raise Refused(NOT_YOURS)
    with con:
        con.execute("DELETE FROM list_plays WHERE list_key = ?", (key,))
        con.execute("DELETE FROM combined WHERE key = ?", (key,))
    return row["title"]


def settle(con: sqlite3.Connection) -> None:
    """Which playlists follow their source and which stay as they were (no commit): called when playlists come or go
    (jobs/lists.sync_table, before it drops their songs), after each reading of one, and by save.
    A copy keeps every playlist, one in sync those the user stopped syncing; one synced again (and read) follows
    again; a playlist of their own the user deleted is out."""
    joined = "FROM combined_lists x JOIN combined c ON c.key = x.combined"
    read = "EXISTS (SELECT 1 FROM lists l WHERE l.key = x.list_key AND l.fetched)"
    out = f"SELECT x.combined, x.list_key {joined} WHERE c.copied IS NULL AND NOT {_FOLLOWED} AND x.service = ?"
    con.execute(f"DELETE FROM combined_lists WHERE (combined, list_key) IN ({out})", (catalog.LOCAL,))
    again = f"SELECT x.combined, x.list_key {joined} WHERE x.kept IS NOT NULL AND c.copied IS NULL AND {_FOLLOWED} AND {read}"
    for ours in con.execute(again).fetchall():
        con.execute("DELETE FROM combined_songs WHERE combined = ? AND list_key = ?", tuple(ours))
        con.execute("UPDATE combined_lists SET kept = NULL WHERE combined = ? AND list_key = ?", tuple(ours))
    keep = f"SELECT x.combined, x.list_key {joined} WHERE x.kept IS NULL AND (c.copied IS NOT NULL OR NOT {_FOLLOWED})"
    for ours in con.execute(keep).fetchall():
        con.execute(
            "INSERT INTO combined_songs (combined, list_key, position, song_key, added) "
            "SELECT ?, list_key, position, song_key, added FROM list_songs WHERE list_key = ?",
            tuple(ours),
        )
        title = "coalesce((SELECT title FROM lists WHERE key = list_key), title)"
        sql = f"UPDATE combined_lists SET kept = ?, title = {title} WHERE combined = ? AND list_key = ?"
        con.execute(sql, (_now(), *ours))
