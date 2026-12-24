"""Which of a list's songs Echolot takes. YouTube and SoundCloud lists hold uploads, not only releases: memes, DJ
sets, talks. A list's rule (list_rules, else `default`) sorts them: the songs come in (list_songs), the rest waits
for a choice or stays out (list_held: never searched, in no playlist, no heart). A choice (list_choices: keep, out)
wins on any list and outlasts the song leaving it.

A song: a release (Deezer or Spotify has it) at any length; up to the rule's longest length, on YouTube an official
video, an upload whose title names a version (a remix, a bootleg, live, ...) or an "Artist - Title" upload by an
artist the library has, on SoundCloud any upload. The lists' jobs judge each upload once (song_uploads, `judge`).

A followed artist's list takes the songs they are the main artist of, all their own or all their recordings
(library/artists.whys).
"""

import json
import logging
import re
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass

from echolot import db
from echolot.library import artists as followed
from echolot.library import catalog, rules
from echolot.services import catalogs

log = logging.getLogger(__name__)
UPLOADS = ("youtube", "soundcloud")  # services whose lists hold uploads
TAKES = ("songs", "strict", "all")  # songs, asking about the rest; songs only; everything
LONGEST = 12  # minutes: the longest song, by default
ASKED = ("long", "unreleased", "doubt")  # list_held.why of the songs waiting for a choice (doubt: artists.checks)
LEFT_OUT = ("out", "skip", "namesake")  # left out by a choice, by the list's rule, as another artist's of the name
WAIT = "wait"  # not judged yet (Deezer did not answer): at the list's next read
KINDS = ("release", "official", "version", "known", "upload")  # song_uploads.kind; upload: none of the others
VERSIONS = re.compile(
    r"\b(?:remix|edit|bootleg|vip|rework|flip|extended|live|cover|remake|version|sped|slowed|nightcore|"
    r"reinterpretation|instrumental|mashup|(?:original|radio|club|dub) mix)\b",
    re.I,
)  # (not a bare "mix": a DJ mix)
SHAPE = re.compile(r"\s[-–—]\s")  # "Artist - Title"
PAUSE = 0.12  # s between two Deezer searches (it allows about 50 per 5 s)
SAME_WITHIN = 30  # s: a library song this much shorter or longer may be the upload (an intro, an outro)


@dataclass(frozen=True)
class Rule:
    takes: str  # TAKES
    longest: int | None  # minutes; None: no limit


def likes(key: str) -> bool:
    return key.startswith("youtube:likes") or (key.startswith("soundcloud:") and key.endswith("/likes"))


def sorted_by_rule(key: str) -> bool:
    """A list whose rule can be set: of uploads, or a followed artist's."""
    return key.split(":", 1)[0] in UPLOADS or followed.artist_of(key) is not None


def rules_of(key: str) -> tuple[str, ...]:
    """The rules a list may have (list_rules.takes)."""
    return followed.TAKES if followed.artist_of(key) is not None else TAKES


def default(key: str) -> Rule:
    """Likes ask about what seems no song; a playlist someone made takes everything; an artist their own songs."""
    if followed.artist_of(key) is not None:
        return Rule(followed.DEFAULT, None)
    return Rule("songs", LONGEST) if likes(key) and sorted_by_rule(key) else Rule("all", None)


def rule_of(con: sqlite3.Connection, key: str) -> Rule:
    row = con.execute("SELECT takes, longest FROM list_rules WHERE list_key = ?", (key,)).fetchone()
    return Rule(row["takes"], row["longest"]) if row else default(key)


def set_rule(con: sqlite3.Connection, key: str, takes: str, longest: int | None) -> None:
    sql = "INSERT INTO list_rules (list_key, takes, longest) VALUES (?, ?, ?) ON CONFLICT (list_key) DO UPDATE SET "
    with con:
        con.execute(sql + "takes = excluded.takes, longest = excluded.longest", (key, takes, longest))


def place(rule: Rule, service: str, upload: str | None, length: float, choice: str | None = None) -> str | None:
    """Where a song of a list goes: None in (list_songs), else why it is held (ASKED, LEFT_OUT, WAIT)."""
    if choice == "keep":
        return None
    if choice == "out":
        return "out"
    if service not in UPLOADS or upload == "release":
        return None
    long = rule.longest is not None and length > rule.longest * 60
    if not long and (rule.takes == "all" or service == "soundcloud"):
        return None
    if upload is None:
        return WAIT
    if not long and upload != "upload":
        return None
    return ("long" if long else "unreleased") if rule.takes == "songs" else "skip"


def split(con: sqlite3.Connection, key: str, songs: list[str], rule: Rule | None = None) -> list[str | None]:
    """Each of a list's songs (keys, in its order) as `place` puts it, by the list's rule or another one."""
    rule = rule or rule_of(con, key)
    choices = dict(con.execute("SELECT song_key, choice FROM list_choices WHERE list_key = ?", (key,)).fetchall())
    facts = {r["key"]: r for r in con.execute(FACTS, (json.dumps(songs),))}
    if (aid := followed.artist_of(key)) is not None:  # (their name: what is theirs)
        name, doubts = followed.name_of(con, aid), followed.checks(con, aid)
        credited = followed.guests(followed.rows_of(con, aid), name) if rule.takes == "main" else ()
        chosen = [choices.get(k) for k in songs]
        return followed.whys(rule.takes, [facts[k] for k in songs], chosen, name, doubts, credited)
    return [place(rule, facts[k]["service"], facts[k]["upload"], facts[k]["length"], choices.get(k)) for k in songs]


FACTS = (  # SQL: the songs (a JSON list of keys) with what `place` and `judge` need
    "SELECT s.key, s.service, s.artist, s.title, s.length, s.isrc, u.kind AS upload FROM songs s "
    "LEFT JOIN song_uploads u ON u.song_key = s.key WHERE s.key IN (SELECT value FROM json_each(?))"
)


def write(con: sqlite3.Connection, key: str, songs: list[tuple[int, str, str | None]], whys: list[str | None]) -> None:
    """A list's songs, (position, key, added) in its order, into list_songs and list_held (no commit)."""
    con.execute("DELETE FROM list_songs WHERE list_key = ?", (key,))
    con.execute("DELETE FROM list_held WHERE list_key = ?", (key,))
    taken = [(key, n, k, added) for (n, k, added), why in zip(songs, whys, strict=True) if why is None]
    held = [(key, n, k, added, why) for (n, k, added), why in zip(songs, whys, strict=True) if why is not None]
    con.executemany("INSERT INTO list_songs (list_key, position, song_key, added) VALUES (?, ?, ?, ?)", taken)
    con.executemany("INSERT INTO list_held (list_key, position, song_key, added, why) VALUES (?, ?, ?, ?, ?)", held)


EACH_SONG = (  # SQL: a list's songs, taken or held, in its order
    "SELECT position, song_key, added FROM list_songs WHERE list_key = ? UNION ALL "
    "SELECT position, song_key, added FROM list_held WHERE list_key = ? ORDER BY position"
)


def steps(con: sqlite3.Connection, key: str) -> dict[str, int]:
    """How many of its songs a followed artist's list takes by each rule (artists.TAKES)."""
    songs = [r[1] for r in con.execute(EACH_SONG, (key, key))]
    return {takes: split(con, key, songs, Rule(takes, None)).count(None) for takes in followed.TAKES}


def apply(con: sqlite3.Connection, key: str) -> tuple[set[str], set[str]]:
    """Sort a list's songs again after a choice or a new rule: (the songs now taken that were not, those now
    held that were taken)."""
    rows = [tuple(r) for r in con.execute(EACH_SONG, (key, key))]
    before = {r[0] for r in con.execute("SELECT song_key FROM list_songs WHERE list_key = ?", (key,))}
    whys = split(con, key, [k for _, k, _ in rows])
    with con:
        write(con, key, rows, whys)
    now = {k for (_, k, _), why in zip(rows, whys, strict=True) if why is None}
    return now - before, before - now


def choose(con: sqlite3.Connection, key: str, songs: Iterable[str], choice: str | None, uid: int | None) -> None:
    """Keep or leave out songs of a list; None forgets the choice (the list's rule decides again)."""
    songs = list(songs)
    with con:
        if choice is None:
            con.executemany("DELETE FROM list_choices WHERE list_key = ? AND song_key = ?", [(key, k) for k in songs])
            return
        now = db.now()
        sql = (
            "INSERT INTO list_choices (list_key, song_key, choice, user_id, at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (list_key, song_key) DO UPDATE SET choice = excluded.choice, user_id = excluded.user_id, "
            "at = excluded.at"
        )
        con.executemany(sql, [(key, k, choice, uid, now) for k in songs])


def same_song(con: sqlite3.Connection, key: str, song: str, target: str, uid: int | None) -> bool:
    """The upload is the library song `target` under other names: linked to its file (by the file's name and
    length, as a review decision links), kept, never searched. False if `target` has no file."""
    t = con.execute("SELECT file FROM songs WHERE key = ? AND file IS NOT NULL", (target,)).fetchone()
    if t is None or not catalog.link_file(con, song, t["file"]):
        return False
    catalog.match_songs(con)
    choose(con, key, [song], "keep", uid)
    return True


def asks(con: sqlite3.Connection, uid: int, artists: bool = False) -> int:
    """The songs of the user's lists (artists: of the artists they follow) that wait for their choice."""
    mine = f"SELECT key FROM sources WHERE user_id = ? AND enabled AND (service = ?) = {int(artists)}"
    sql = f"SELECT count(*) FROM list_held WHERE why IN {ASKED} AND list_key IN ({mine})"
    return con.execute(sql, (uid, followed.SERVICE)).fetchone()[0]


def held(con: sqlite3.Connection, key: str) -> list[sqlite3.Row]:
    """A list's held songs in its order, with what the page shows of each."""
    return con.execute(
        "SELECT h.position, h.why, s.key, s.service, s.artist, s.title, s.album, s.released, s.length, s.url, s.file, s.isrc, "
        "u.video_title, u.kind AS upload FROM list_held h JOIN songs s ON s.key = h.song_key "
        "LEFT JOIN song_uploads u ON u.song_key = s.key WHERE h.list_key = ? ORDER BY h.position",
        (key,),
    ).fetchall()


def title_index(con: sqlite3.Connection) -> dict[str, list[tuple[str, str, str, float]]]:
    """The library's songs by title (rules.title_key): (key, artist, title, length); short titles left out."""
    index: dict[str, list[tuple[str, str, str, float]]] = {}
    sql = "SELECT key, artist, title, length FROM songs WHERE file IS NOT NULL"
    for key, artist, title, length in con.execute(sql):
        if len(name := rules.title_key(rules.release_title(title))) >= 6:
            index.setdefault(name, []).append((key, artist, title, length))
    return index


def maybe_same(index: dict[str, list[tuple[str, str, str, float]]], song: sqlite3.Row) -> list[tuple]:
    """Library songs whose title the upload's title holds, about as long: maybe the same song under other
    names ("Thomas the Dank Engine - Lyrics - Chug Life - SFM" holds "Thomas the Dank Engine")."""
    words = rules.title_key(song["video_title"] or f"{song['artist']} {song['title']}").split()
    found: dict[str, tuple] = {}
    for i in range(len(words)):
        for j in range(i + 1, min(len(words), i + 8) + 1):
            for hit in index.get(" ".join(words[i:j]), []):
                if hit[0] != song["key"] and abs(hit[3] - song["length"]) <= SAME_WITHIN:
                    found.setdefault(hit[0], hit)
    return list(found.values())[:3]


# ---------------------------------------------------------------- judging (the lists' jobs)


def judge(con: sqlite3.Connection, key: str, songs: list[str], videos: dict[str, dict] | None = None) -> int:
    """Judge the songs of a list (keys) whose place waits on it (song_uploads.kind), by what YouTube Music said of
    each video (videos: song key -> its entry, with kind and title) where known. Deezer is asked only when a
    song's own signs leave it open; once it fails, the rest waits for the list's next read. Returns how many
    were judged."""
    rows = {r["key"]: r for r in con.execute(FACTS, (json.dumps(songs),))}
    songs = [k for k in songs if k in rows]  # (stored songs only)
    todo = [k for k, why in zip(songs, split(con, key, songs), strict=True) if why == WAIT]
    if not todo:
        return 0
    longest = rule_of(con, key).longest
    known: set[str] | None = None
    judged: list[tuple[str, str]] = []
    for k in dict.fromkeys(todo):
        s, video = rows[k], (videos or {}).get(k) or {}
        own = "release" if s["isrc"] else None
        if own is None and s["service"] == "youtube":
            raw = video.get("title") or s["title"]
            if video.get("kind") in ("atv", "omv"):
                own = "official"
            elif VERSIONS.search(raw):
                own = "version"
            elif SHAPE.search(raw):
                known = _library_artists(con) if known is None else known
                own = "known" if rules.artist_keys(s["artist"]) & known else None
        if own == "release" or (own and not (longest and s["length"] > longest * 60)):
            judged.append((own, k))
            continue
        try:
            found = released(s["artist"], s["title"], s["length"], 60 if own == "official" else 15)
        except catalogs.CatalogError as e:
            log.info("%s: release check stopped, the rest at the next read: %s", key, e)
            break
        judged.append(("release" if found else own or "upload", k))
        time.sleep(PAUSE)
    with con:
        mark(con, judged)
    return len(judged)


def download_limits(con: sqlite3.Connection, lists_of: dict[str, set[str]]) -> dict[str, float | None]:
    """How long a download of each upload (song key -> the keys of the lists it is on) may be, in seconds: None
    any length, 0 none (each of its lists holds it). A song not stored yet is judged by its lists' rules alone."""
    choices = {(r[0], r[1]): r[2] for r in con.execute("SELECT list_key, song_key, choice FROM list_choices")}
    facts = {r["key"]: r for r in con.execute(FACTS, (json.dumps(list(lists_of)),))}
    rule_by: dict[str, Rule] = {}
    out: dict[str, float | None] = {}
    for k, keys in lists_of.items():
        f, limit = facts.get(k), 0.0
        for key in keys:
            rule, choice = rule_by.setdefault(key, rule_of(con, key)), choices.get((key, k))
            if f is not None and f["length"]:  # stored: where its lists put it
                if place(rule, f["service"], f["upload"], f["length"], choice) is None:
                    limit = None
                    break
            elif choice == "keep" or rule.longest is None:
                limit = None
                break
            elif choice != "out":
                limit = max(limit, rule.longest * 60)
        out[k] = limit
    return out


def mark(con: sqlite3.Connection, kinds: list[tuple[str, str]]) -> None:
    """(kind, song key): what the songs are as uploads (no commit)."""
    sql = "INSERT INTO song_uploads (song_key, kind) VALUES (?, ?) ON CONFLICT (song_key) DO UPDATE SET kind = excluded.kind"
    con.executemany(sql, [(k, kind) for kind, k in kinds])


def released(artist: str, title: str, length: float, slack: float) -> bool:
    """Deezer has the song as a release: an artist and the title in common, its length within `slack` s."""
    hits = catalogs.deezer(f"{artist} {rules.search_title(title)}", 10)
    names, name = rules.artist_keys(artist), rules.title_key(rules.release_title(title))
    return any(
        rules.artist_keys(h.artist) & names
        and rules.title_key(rules.release_title(h.title)) == name
        and (not length or abs(h.seconds - length) <= slack)
        for h in hits
    )


def _library_artists(con: sqlite3.Connection) -> set[str]:
    """The artists of the library's songs from catalogues and SoundCloud (not its YouTube uploads)."""
    out: set[str] = set()
    sql = "SELECT artist, artists FROM songs WHERE file IS NOT NULL AND service != 'youtube'"
    for artist, artists in con.execute(sql):
        for name in [artist, *json.loads(artists or "[]")]:
            out |= rules.artist_keys(name)
    return out - {""}
