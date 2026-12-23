"""Figures kept ready (library/facts.py): the same counts whether read from the stored rows, with songs waiting
to be folded laid over them, or worked out live; every input a song's facts read notes it."""

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire, availability
from echolot.library import facts
from echolot.web import stats

OWNER = 1  # conftest: the owner of the small collection


def figures(con) -> list:
    """Every figure that reads the facts, for everyone and for each user."""
    users = [None, *[r[0] for r in con.execute("SELECT id FROM users ORDER BY id")]]
    out = []
    for uid in users:
        overview = stats.overview(con, uid)
        out += [overview, stats.best_tiers(con, uid), [tuple(r) for r in stats.lists(con, uid)]]
        mine, args = stats._mine(con, uid)
        out.append([r[0] for r in con.execute(f"SELECT s.key FROM songs s WHERE {mine} ORDER BY s.key", args)])
    return out


def fold_all(con) -> int:
    """Fold until nothing waits: how many songs."""
    return sum(iter(lambda: facts.fold(con), 0))


def live(con) -> list:
    """The figures as worked out without the stored rows (as before check())."""
    kept = db.get_meta(con, facts.FACTS)
    with con:
        db.set_meta(con, facts.FACTS, "")
    try:
        assert facts.tables(con)[0].startswith("(SELECT s.key")
        return figures(con)
    finally:
        with con:
            db.set_meta(con, facts.FACTS, kept)


@pytest.fixture
def con(settings: Settings):
    con = db.connect(settings.db_path)
    facts.check(con)
    yield con
    con.close()


def test_the_stored_rows_count_as_the_live_figures(con) -> None:
    assert con.execute("SELECT count(*) FROM facts_dirty").fetchone()[0] > 0  # (check noted every song)
    assert facts.tables(con)[0].startswith("(SELECT * FROM song_facts")  # (laid over)
    overlaid = figures(con)
    assert fold_all(con) > 0 and facts.tables(con) == ("song_facts", "user_songs")
    stored = figures(con)
    assert stored == overlaid == live(con)
    assert stats.overview(con, None)["have"] > 0 and stats.overview(con, OWNER)["wanted"] > 0  # (not all zero)


OWN_SPOTIFY = "SELECT min(key) FROM songs WHERE key LIKE 'spotify:%' AND file IS NOT NULL AND NOT close_match"
CHANGES = [  # (what changes, SQL) for each input of a song's facts (facts.WATCH)
    ("a file goes", "UPDATE songs SET file = NULL WHERE key = (SELECT min(key) FROM songs WHERE file IS NOT NULL)"),
    (
        "a close match",
        "UPDATE songs SET close_match = 1 WHERE key = (SELECT max(key) FROM songs WHERE file IS NOT NULL)",
    ),
    ("a file's tier", "UPDATE files SET tier = CASE WHEN tier = 'lossless' THEN 'lossy-low' ELSE 'lossless' END"),
    ("a fake FLAC", "UPDATE files SET quality = 'fake' WHERE path = (SELECT min(path) FROM files)"),
    ("gone from Spotify", f"UPDATE songs SET unavailable = 'removed' WHERE key = ({OWN_SPOTIFY})"),
    (
        "taken down",
        f"INSERT INTO availability (song_key, state, since, checked) SELECT ({OWN_SPOTIFY}), 'taken_down', '', ''",
    ),
    (
        "searched out",
        "INSERT INTO availability (song_key, state, since, checked) SELECT key, 'gone', '', '' FROM songs WHERE "
        "file IS NULL; INSERT OR REPLACE INTO attempts (song_key, tries, last_fallback) SELECT key, 9, 1 FROM songs "
        "WHERE file IS NULL",
    ),
    (
        "a list loses a song",
        "DELETE FROM list_songs WHERE song_key = (SELECT min(song_key) FROM (SELECT song_key FROM list_songs "
        "GROUP BY song_key HAVING count(*) = 1))",
    ),
    ("a user stops following a list", "UPDATE sources SET enabled = 0 WHERE id = (SELECT min(id) FROM sources)"),
    (
        "bought on Bandcamp",
        "INSERT INTO origins (song_key, file, kind, site, since) SELECT key, file, 'bought', 'Bandcamp', '' "
        "FROM songs WHERE file IS NOT NULL AND NOT close_match",
    ),
    (
        "Spotify has nothing better",
        "INSERT INTO spotify_best (song_key, uri, reason, since) SELECT key, 'spotify:track:' || substr(key, 9), "
        f"'lossy', '' FROM songs WHERE key = ({OWN_SPOTIFY})",
    ),
    ("a song is gone", "DELETE FROM songs WHERE key NOT IN (SELECT song_key FROM list_songs) AND file IS NULL"),
]


def stored(con) -> list:
    return [
        tuple(r)
        for r in con.execute("SELECT * FROM song_facts UNION ALL SELECT *, 0, 0, 0, 0, 0, 0, 0 FROM user_songs")
    ]


@pytest.mark.parametrize(("what", "sql"), CHANGES, ids=[c[0] for c in CHANGES])
def test_each_input_notes_its_songs(con, what: str, sql: str) -> None:
    fold_all(con)
    before = stored(con)
    if what == "a song is gone":  # (one on no list: the small collection has none)
        with con:
            con.execute("INSERT INTO songs (key, service, artist, title) VALUES ('spotify:lone', 'spotify', 'A', 'B')")
        fold_all(con)
        before = stored(con)
    with con:
        con.executescript(f"BEGIN; {sql}; COMMIT;")
    assert con.execute("SELECT count(*) FROM facts_dirty").fetchone()[0] > 0, what
    overlaid = figures(con)
    fold_all(con)
    assert figures(con) == overlaid == live(con)
    assert stored(con) != before


def test_a_change_of_the_code_or_a_lost_trigger_works_everything_out_again(con) -> None:
    fold_all(con)
    con.execute("DROP TRIGGER facts_files_update")  # (as a migration that builds a table anew)
    facts.check(con)
    assert (
        len(
            con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'facts!_%' ESCAPE '!'"
            ).fetchall()
        )
        == 30
    )
    assert (
        con.execute("SELECT count(*) FROM facts_dirty").fetchone()[0]
        >= con.execute("SELECT count(*) FROM songs").fetchone()[0]
    )
    assert con.execute("SELECT count(*) FROM song_facts").fetchone()[0] == 0
    fold_all(con)
    with con:
        db.set_meta(con, facts.FACTS, "older")
    facts.check(con)
    assert db.get_meta(con, facts.FACTS) == facts.SIGNATURE and facts.tables(con)[0] != "song_facts"


def test_a_fold_takes_a_batch_at_a_time(con) -> None:
    waiting = con.execute("SELECT count(*) FROM facts_dirty").fetchone()[0]
    assert facts.fold(con, limit=3) == 3
    assert con.execute("SELECT count(*) FROM facts_dirty").fetchone()[0] == waiting - 3


def test_the_copied_constants_match_their_jobs() -> None:
    """facts.py copies two constants of jobs (a library module imports no job at its start)."""
    assert facts.UNPLAYABLE == availability.UNPLAYABLE and acquire.LOOSEN[0][0] == facts.LOOSEST
