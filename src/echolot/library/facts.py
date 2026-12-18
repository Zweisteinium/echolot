"""What each song counts as on the pages, kept ready: song_facts (a narrow row per song) and user_songs (whose
lists hold it). The rings, the tiers and the lists' columns are sums over these rows instead of joins over songs,
files, availability and the searches (at 100k songs some 20-150 ms a page instead of 0.5-2.5 s).

Triggers note each song whose inputs change (facts_dirty). The worker folds the noted songs in (fold) within
seconds. Reads stay exact meanwhile: tables() lays the noted songs, worked out as they are now, over the stored
rows, and works everything out live where check() has not set the rows up for this code (a test, a tool)."""

import hashlib
import logging
import sqlite3

from echolot import db, locks
from echolot.library import catalog, origin, recording

log = logging.getLogger(__name__)
FACTS = "facts"  # meta: the signature of the code the stored rows and triggers follow (check)
FOLD = 5000  # songs folded in one transaction
# a song as recording._mark sees it (keep in step with recording.marks and origin.marks); s: songs, f: its
# file, av: its availability
TIER = "coalesce(f.tier, f.quality)"  # tier is set by the library job; until then the quality
OWN = "(s.file IS NOT NULL AND NOT s.close_match)"  # its own copy, not only a close match
UNPLAYABLE = ("taken_down", "blocked", "gone")  # availability states of a song that plays nowhere (jobs/availability)
GONE = f"(s.unavailable IS NOT NULL OR av.state IN {UNPLAYABLE})"  # Spotify no longer plays it
HELD = f"s.key IN ({recording.HELD})"  # Spotify has nothing better of it
ORIGINAL = f"s.key IN ({origin.BEST})"  # its file is the artist's own release
THE_ONLY = f"s.service = '{catalog.LOCAL}'"  # an unreleased song: its file is the only copy there is
# at the best quality there is: genuine lossless, held, gone from Spotify, the artist's own release, unreleased
_BETTER_NONE = f"f.quality = 'lossless' OR {HELD} OR {ORIGINAL} OR {THE_ONLY} OR (s.key LIKE 'spotify:%' AND {GONE})"
BEST = f"({OWN} AND ({_BETTER_NONE}))"
LOOSEST = 4  # tries after which Soulseek searches at its loosest (jobs/acquire.LOOSEN)
# searched everywhere in vain: Soulseek at its loosest, YouTube and SoundCloud too (not cut short)
SEARCHED_OUT = (
    f"s.key IN (SELECT song_key FROM attempts WHERE tries >= {LOOSEST} AND last_fallback > 0 "
    "AND coalesce(fallback_result, '') NOT LIKE '%\"failed\":%')"
)
# gone from Spotify (or Spotify has nothing better) and searched out: left out of the Best share (an unreleased
# song whose file is gone: nothing searches it, there is no other copy)
WIPED = f"((({GONE} OR {HELD}) AND {SEARCHED_OUT}) OR {THE_ONLY})"
RECORDING = "coalesce(nullif(upper(replace(s.isrc, '-', '')), ''), s.key)"  # one per ISRC, as recordings.twins
LIVE = (  # song_facts' columns, worked out from the songs `s` (and FROM, for a WHERE)
    "SELECT s.key, EXISTS (SELECT 1 FROM list_songs WHERE song_key = s.key) AS wanted, s.file, "
    f"{TIER} AS tier, coalesce(f.quality = 'fake', 0) AS fake, s.file IS NOT NULL AND s.close_match AS close, "
    f"coalesce({BEST}, 0) AS best, coalesce({WIPED}, 0) AS wiped, {RECORDING} AS recording "
    "FROM songs s LEFT JOIN files f ON f.path = s.file LEFT JOIN availability av ON av.song_key = s.key"
)
LIVE_USERS = (  # user_songs' rows, worked out from the lists the users follow (and FROM, for an AND)
    "SELECT DISTINCT src.user_id, ls.song_key FROM list_songs ls JOIN sources src ON src.key = ls.list_key "
    "WHERE src.enabled AND src.user_id IS NOT NULL"
)
NOTED = "SELECT key FROM facts_dirty"
_LISTED = "SELECT 1 FROM list_songs ls JOIN sources src ON src.key = ls.list_key WHERE src.enabled AND src.user_id = ?"
WATCH = {  # table -> (the columns a song's facts read, SQL of the songs (key) a row is about: {row} is NEW or OLD)
    "songs": ("key, file, close_match, unavailable, service, isrc", "SELECT {row}.key AS key"),
    "files": ("path, tier, quality", "SELECT key FROM songs WHERE file = {row}.path"),
    "availability": ("song_key, state, detail", "SELECT {row}.song_key AS key"),
    "attempts": ("song_key, tries, last_fallback, fallback_result", "SELECT {row}.song_key AS key"),
    "list_songs": ("list_key, song_key", "SELECT {row}.song_key AS key"),
    "sources": ("key, user_id, enabled", "SELECT song_key AS key FROM list_songs WHERE list_key = {row}.key"),
    "origins": ("song_key, file, kind, site", "SELECT {row}.song_key AS key"),
    "bandcamp": ("song_key, url, price, free", "SELECT {row}.song_key AS key"),
    "spotify_best": ("song_key, uri", "SELECT {row}.song_key AS key"),
    "spotify_links": ("song_key, track_id", "SELECT {row}.song_key AS key"),
}


def _triggers() -> list[str]:
    """No OR IGNORE: the statement that fires a trigger imposes its own conflict policy on the trigger's."""
    out = []
    for table, (columns, songs) in WATCH.items():
        new = "n.key IS NOT NULL AND NOT EXISTS (SELECT 1 FROM facts_dirty d WHERE d.key = n.key)"
        note = f"INSERT INTO facts_dirty SELECT DISTINCT n.key FROM ({songs}) n WHERE {new}"
        for event, rows in (("INSERT", ["NEW"]), (f"UPDATE OF {columns}", ["OLD", "NEW"]), ("DELETE", ["OLD"])):
            name = f"facts_{table}_{event.split()[0].lower()}"
            body = " ".join(f"{note.format(row=row)};" for row in rows)
            out.append(f"CREATE TRIGGER {name} AFTER {event} ON {table} BEGIN {body} END")
    return out


TRIGGERS = _triggers()
SIGNATURE = hashlib.sha256("\n".join([LIVE, LIVE_USERS, *TRIGGERS]).encode()).hexdigest()[:16]
_CHECKING = locks.Lock("facts")


def check(con: sqlite3.Connection) -> None:
    """Set the triggers up for this code and note every song once when they or the facts' SQL changed, or when
    a migration took a trigger away (both processes call it as they start)."""
    with _CHECKING:
        named = "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'facts!_%' ESCAPE '!'"
        have = [r[0] for r in con.execute(named)]
        if db.get_meta(con, FACTS) == SIGNATURE and len(have) == len(TRIGGERS):
            return
        with con:
            for name in have:
                con.execute(f"DROP TRIGGER {name}")
            for sql in TRIGGERS:
                con.execute(sql)
            con.execute("DELETE FROM song_facts")
            con.execute("DELETE FROM user_songs")
            con.execute("INSERT OR IGNORE INTO facts_dirty SELECT key FROM songs UNION SELECT song_key FROM list_songs")
            db.set_meta(con, FACTS, SIGNATURE)
        log.info("facts: every song is worked out again")


def fold(con: sqlite3.Connection, limit: int = FOLD) -> int:
    """Work out up to `limit` noted songs into the stored rows: how many (0: none waited)."""
    con.execute("BEGIN IMMEDIATE")  # (no song changes between working it out and taking its note away)
    try:
        keys = [r[0] for r in con.execute("SELECT key FROM facts_dirty LIMIT ?", (limit,))]
        if keys:
            con.execute("CREATE TEMP TABLE IF NOT EXISTS folding (key TEXT PRIMARY KEY) WITHOUT ROWID")
            con.execute("DELETE FROM temp.folding")
            con.executemany("INSERT INTO temp.folding VALUES (?)", [(k,) for k in keys])
            these = "IN (SELECT key FROM temp.folding)"
            con.execute(f"DELETE FROM song_facts WHERE key {these}")
            con.execute(f"INSERT INTO song_facts {LIVE} WHERE s.key {these}")
            con.execute(f"DELETE FROM user_songs WHERE song_key {these}")
            con.execute(f"INSERT INTO user_songs {LIVE_USERS} AND ls.song_key {these}")
            con.execute(f"DELETE FROM facts_dirty WHERE key {these}")
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return len(keys)


def fold_all(con: sqlite3.Connection) -> int:
    """Fold until nothing waits: how many songs."""
    n = 0
    while folded := fold(con):
        n += folded
    return n


def tables(con: sqlite3.Connection) -> tuple[str, str]:
    """FROM sources (song facts, user songs) that are exact now: the stored tables while no song waits to be
    folded; else those with the waiting songs worked out live laid over them; everything live where check() has
    not set the rows up for this code."""
    if db.get_meta(con, FACTS) != SIGNATURE:
        return f"({LIVE})", f"({LIVE_USERS})"
    if not con.execute("SELECT 1 FROM facts_dirty LIMIT 1").fetchone():
        return "song_facts", "user_songs"
    facts = f"(SELECT * FROM song_facts WHERE key NOT IN ({NOTED}) UNION ALL {LIVE} WHERE s.key IN ({NOTED}))"
    users = f"SELECT * FROM user_songs WHERE song_key NOT IN ({NOTED}) UNION ALL {LIVE_USERS}"
    return facts, f"({users} AND ls.song_key IN ({NOTED}))"


def mine(con: sqlite3.Connection, uid: int | None, column: str = "s.key") -> tuple[str, tuple]:
    """(SQL condition, args): `column` is a song on the lists the user follows; always true for None. A check
    per row on user_songs' key, quick for one song and for all."""
    if uid is None:
        return "1", ()
    live = f"EXISTS ({_LISTED} AND ls.song_key = {column})"
    stored = f"EXISTS (SELECT 1 FROM user_songs WHERE user_id = ? AND song_key = {column})"
    if db.get_meta(con, FACTS) != SIGNATURE:
        return live, (uid,)
    if not con.execute("SELECT 1 FROM facts_dirty LIMIT 1").fetchone():
        return stored, (uid,)
    return f"(CASE WHEN {column} IN ({NOTED}) THEN {live} ELSE {stored} END)", (uid, uid)
