"""The database schema (db.py): created at the current version, older ones migrated step by step."""

import os
import sqlite3
import time
from pathlib import Path

import pytest

from echolot import db
from echolot.library import history
from echolot.settings import auth, options


def columns(con, table: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}


V12_USERS = (
    "id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, password TEXT NOT NULL, "
    "created TEXT NOT NULL, last_login TEXT"
)


V22_SONGS = "".join(
    f"ALTER TABLE songs DROP COLUMN {c}; " for c in ("released", "track", "tracks", "disc")
)  # schema 22
V80 = ""  # schema 80
V79 = V80  # schema 79
V78 = V79 + (  # schema 78
    "ALTER TABLE artist_isrcs DROP COLUMN credits; DROP TABLE spotify_profiles; "
    "ALTER TABLE users DROP COLUMN scheme; ALTER TABLE users DROP COLUMN accent; "
)
V77 = V78 + (  # schema 77
    "ALTER TABLE lossy_sourced ADD COLUMN master INTEGER NOT NULL DEFAULT 0; ALTER TABLE snapshots RENAME TO s77; "
    "CREATE TABLE snapshots (ts TEXT NOT NULL, metric TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', value REAL NOT NULL, "
    "PRIMARY KEY (ts, metric, key)) WITHOUT ROWID; INSERT INTO snapshots SELECT * FROM s77; DROP TABLE s77; "
    "CREATE INDEX snapshots_metric ON snapshots(metric, ts); "
)
V76 = V77 + "DROP TABLE loudness; ALTER TABLE jobs DROP COLUMN fails; "  # schema 76
V75 = V76 + (  # schema 75
    "DROP TABLE existing; CREATE TABLE existing (path TEXT PRIMARY KEY, artists TEXT NOT NULL, title TEXT NOT NULL, "
    "isrc TEXT NOT NULL DEFAULT '') WITHOUT ROWID; "
)
V74 = V75 + "ALTER TABLE discover_likes DROP COLUMN hearted; "  # schema 74
V73 = V74 + "DROP TABLE combined_songs; DROP TABLE combined_lists; DROP TABLE combined; "  # schema 73
V72 = V73 + "ALTER TABLE song_releases DROP COLUMN listed_image; "  # schema 72
V71 = V72 + "DROP TABLE named_artists; "  # schema 71
V70 = V71 + "DROP TABLE list_plays; ALTER TABLE stars DROP COLUMN taken_back; "  # schema 70
V69 = V70 + "DROP TABLE artist_pictures; "  # schema 69
V68 = V69  # schema 68 (69 changed data only)
V67 = V68 + "DROP TABLE existing; "  # schema 67
V66 = V67 + (  # schema 66
    "DROP TABLE song_facts; DROP TABLE user_songs; DROP TABLE facts_dirty; ALTER TABLE snapshots RENAME TO s66; "
    "CREATE TABLE snapshots (ts TEXT NOT NULL, metric TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', value REAL "
    "NOT NULL, PRIMARY KEY (ts, metric, key)); INSERT INTO snapshots SELECT * FROM s66; DROP TABLE s66; "
    "CREATE INDEX snapshots_metric ON snapshots(metric, ts); "
)
V65 = V66 + "DROP TABLE worker_requests; DROP TABLE worker_runs; DROP TABLE worker_log; "  # schema 65
V64 = V65 + "DROP TABLE song_genres; DROP TABLE genre_labels; DROP TABLE genre_refs; "  # schema 64
V63 = V64 + "".join(
    f"ALTER TABLE artist_settings DROP COLUMN {c}; " for c in ("mb_id", "mb_how", "mb_spotify", "mb_read")
)
V62 = V63 + "ALTER TABLE artist_settings DROP COLUMN sp_picture; "  # schema 62
V61 = (
    V62
    + "DROP TABLE artist_isrcs; ALTER TABLE artist_releases DROP COLUMN upc; "
    + "".join(
        f"ALTER TABLE artist_settings DROP COLUMN {c}; "
        for c in ("sp_id", "sp_name", "sp_how", "sp_releases", "sp_count", "sp_read")
    )
)  # schema 61
V60 = V61 + "DROP TABLE artist_songs; DROP TABLE artist_settings; "  # schema 60
V59 = V60 + "DROP TABLE artist_releases; DROP TABLE artist_suggestions; "  # schema 59
V58 = V59 + "DROP TABLE apple_refs; "  # schema 58
V57 = V58  # schema 57 (58 changed data only)
V56 = V57 + "DROP TABLE short_links; "  # schema 56
V55 = V56 + "ALTER TABLE recordings DROP COLUMN everyone; "  # schema 55
V53 = V55 + "DROP TABLE tag_originals; "  # schema 53 (55 changed data only)
V52 = V53 + "DROP TABLE exports; "  # schema 52
V51 = (
    V52 + "DROP TABLE list_held; DROP TABLE list_rules; DROP TABLE list_choices; DROP TABLE song_uploads; "
)  # schema 51
V46 = V51 + "DROP TABLE song_releases; "  # schema 46
V45 = V46 + "ALTER TABLE recording_items DROP COLUMN offered_again; "  # schema 45
V44 = V45 + "DROP INDEX events_path; DROP INDEX events_song; "  # schema 44
V43 = V44 + "DROP TABLE origins; "  # schema 43
V42 = V43 + "ALTER TABLE files DROP COLUMN tier; "  # schema 42
V41 = V42 + "DROP TABLE free_links; "  # schema 41
V40 = V41 + "ALTER TABLE files DROP COLUMN pages; "  # schema 40
V37 = V40 + "ALTER TABLE list_songs DROP COLUMN added; "  # schema 37
V36 = V37 + "DROP TABLE stars; "  # schema 36
V35 = V36 + "ALTER TABLE availability DROP COLUMN plays; "  # schema 35
V32 = V35 + "ALTER TABLE lossy_sourced DROP COLUMN master; DROP TABLE lossy_checks; "  # schema 32
V31 = V32 + "".join(f"ALTER TABLE events DROP COLUMN {c}; " for c in ("peer", "peer_path", "arrived"))  # schema 31
V30 = V31 + "ALTER TABLE recording_items DROP COLUMN uri; DROP TABLE spotify_best; "  # schema 30
V28 = "ALTER TABLE availability DROP COLUMN searched; " + V30  # schema 28
V26_SONGS = "ALTER TABLE songs DROP COLUMN artist_alias; " + V28  # schema 26
V22_SONGS += "ALTER TABLE lists DROP COLUMN creator; " + V26_SONGS  # schema 23


def test_version_12_is_migrated(tmp_path: Path) -> None:
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(
        f"ALTER TABLE songs DROP COLUMN close_match; {V22_SONGS} ALTER TABLE review_decisions DROP COLUMN name; "
        "ALTER TABLE review_decisions DROP COLUMN user_id; ALTER TABLE review_decisions DROP COLUMN overridden; "
        "ALTER TABLE events DROP COLUMN url; "
        "ALTER TABLE events DROP COLUMN compared; ALTER TABLE events DROP COLUMN peer_bytes; DROP TABLE users; "
        f"CREATE TABLE users ({V12_USERS}); DROP TABLE availability; DROP TABLE changes; DROP TABLE lyrics; "
        "PRAGMA user_version = 12;"
    )
    con.close()
    db.init(path)
    con = db.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == db.VERSION
    assert {"close_match", "released", "track", "tracks", "disc", "artist_alias"} <= columns(con, "songs")
    assert {"name", "user_id"} <= columns(con, "review_decisions")
    assert "searched" in columns(con, "availability")
    assert "uri" in columns(con, "recording_items") and "song_key" in columns(con, "spotify_best")
    assert {"url", "compared", "peer_bytes", "peer", "peer_path", "arrived"} <= columns(con, "events")
    assert "master" not in columns(con, "lossy_sourced") and "verdict" in columns(con, "lossy_checks")
    assert {"pages", "tier"} <= columns(con, "files") and "site" in columns(con, "free_links")
    assert "kind" in columns(con, "origins")
    assert {"path", "song_key", "state", "source", "size", "mtime", "checked"} <= columns(con, "lyrics")
    assert {"events_path", "events_song"} <= {r[1] for r in con.execute("PRAGMA index_list(events)")}
    assert {"songs_file", "songs_stem", "songs_isrc"} <= {r[1] for r in con.execute("PRAGMA index_list(songs)")}
    plan = " ".join(
        str(r[-1]) for r in con.execute("EXPLAIN QUERY PLAN SELECT * FROM songs WHERE file = ? OR stem = ?", ("a", "b"))
    )
    assert "songs_file" in plan and "songs_stem" in plan  # the songs of a file without reading all songs
    assert "password" not in columns(con, "users")  # Navidrome's accounts
    assert {"navidrome_id", "navidrome_admin", "permissions", "view", "disabled"} <= columns(con, "users")
    con.close()


def test_who_could_upload_with_review_still_can(tmp_path: Path) -> None:
    """25 -> 26: upload becomes its own permission; whoever had review gets it."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    for n, (name, perms) in enumerate([("a", "review,run"), ("b", "review"), ("c", "run"), ("d", "")], 1):
        con.execute("INSERT INTO users (id, name, created, permissions) VALUES (?, ?, 'now', ?)", (n, name, perms))
    con.commit()
    con.executescript(f"{V26_SONGS} PRAGMA user_version = 25;")
    con.close()
    db.init(path)
    con = db.connect(path)
    rows = dict(con.execute("SELECT name, permissions FROM users").fetchall())
    con.close()
    assert rows == {"a": "review,run,upload", "b": "review,upload", "c": "run", "d": ""}


def test_the_local_accounts_go(tmp_path: Path) -> None:
    """17 -> 18: local accounts go with their sessions; Navidrome accounts stay, admins kept."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(
        "DROP TABLE users; "
        f"CREATE TABLE users ({V12_USERS}, source TEXT NOT NULL DEFAULT 'local', admin INTEGER NOT NULL DEFAULT 1, "
        "scheme TEXT, accent TEXT); "  # (for V78 to drop)
        "INSERT INTO users (id, name, password, created) VALUES (1, 'admin', 'scrypt$x', '2026-09-29'); "
        "INSERT INTO users (id, name, password, created, source, admin) VALUES (2, 'david', '', '2026-10-02', 'navidrome', 1); "
        "INSERT INTO sessions VALUES ('s1', 1, 'c', 'now', '2099-01-01', 'now'), ('s2', 2, 'c', 'now', '2099-01-01', 'now'); "
        "ALTER TABLE review_decisions DROP COLUMN user_id; ALTER TABLE review_decisions DROP COLUMN overridden; "
        f"{V22_SONGS} DROP TABLE availability; DROP TABLE changes; PRAGMA user_version = 17;"
    )
    con.close()
    db.init(path)
    con = db.connect(path)
    rows = [tuple(r) for r in con.execute("SELECT name, admin, navidrome_admin, disabled FROM users")]
    assert rows == [("david", 1, 1, 0)]
    assert [r[0] for r in con.execute("SELECT user_id FROM sessions")] == [2]
    timon = auth.logged_in(con, "timon", "nd-timon", False)  # the column's old DEFAULT 1 must not make an admin
    assert not timon.admin and not auth.get_user(con, "timon").admin
    con.close()


def test_an_unknown_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute(f"PRAGMA user_version = {db.VERSION + 1}")
    con.close()
    with pytest.raises(RuntimeError, match="database schema"):
        db.init(path)


def test_the_history_becomes_the_owners(tmp_path: Path) -> None:
    """19 -> 20: the history so far becomes the single list owner's."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(
        "INSERT INTO users (id, name, created) VALUES (7, 'david', 'x'); "
        "INSERT INTO sources (user_id, key, service, url, position, added) VALUES (7, 'k', 'spotify', 'u', 0, 'x'); "
        "INSERT INTO snapshots VALUES ('t1', 'songs_wanted', 'spotify', 10), ('t1', 'songs_wanted', 'soundcloud', 5), "
        "('t1', 'songs_by_quality', 'lossless', 8); "
        f"ALTER TABLE review_decisions DROP COLUMN overridden; {V22_SONGS} DROP TABLE availability; "
        "DROP TABLE changes; PRAGMA user_version = 19;"
    )
    con.close()
    db.init(path)
    con = db.connect(path)
    rows = {(m, k): v for m, k, v in con.execute("SELECT metric, key, value FROM snapshots WHERE metric LIKE 'user_%'")}
    con.close()
    assert rows == {("user_songs_wanted", "7"): 15, ("user_songs_by_quality", "7:lossless"): 8}


def test_snapshot_times_become_utc(tmp_path: Path) -> None:
    """24 -> 25: local snapshot times become UTC (server time zone); ones already in UTC stay."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(
        "INSERT INTO snapshots VALUES ('2026-07-01T12:00:00', 'library_files', '', 3), "
        f"('2026-07-01T13:00:00Z', 'library_files', '', 4); {V26_SONGS} PRAGMA user_version = 24;"
    )
    con.close()
    db.init(path)
    con = db.connect(path)
    got = [r[0] for r in con.execute("SELECT ts FROM snapshots ORDER BY value")]
    con.close()
    assert got == [history.utc("2026-07-01T12:00:00"), "2026-07-01T13:00:00Z"]


def test_a_removed_fake_flac_is_marked_on_its_event(tmp_path: Path) -> None:
    """34 -> 35: a retired FLAC the lossy check judged lossy gets the fake mark on its event."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    with con:
        con.execute("INSERT INTO lossy_checks VALUES ('A/A - Song.flac', 500, 0, '', NULL, NULL, 'lossy', '')")
        con.execute("INSERT INTO lossy_checks VALUES ('A/A - Other.flac', 600, 0, '', NULL, NULL, 'ok', '')")
        for name, size in (("Song", 500), ("Other", 600), ("Song", 501)):
            con.execute(
                "INSERT INTO events (ts, action, path, ext, bytes, reason) VALUES ('', 'retired', ?, 'flac', ?, ?)",
                (
                    f"/music/inbox/replaced/2026-10-19/A/A - {name}.flac",
                    size,
                    f"replaced by hand (was A/A - {name}.flac)",
                ),
            )
    con.executescript(f"{V35} PRAGMA user_version = 34;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [r[0] for r in con.execute("SELECT fake FROM events ORDER BY id")] == [1, None, None]
    con.close()


def test_a_relinked_songs_wrong_song_no_longer_skips_it(tmp_path: Path) -> None:
    """35 -> 36: a wrong_song verdict on a relinked track (checked by the list's names) is cleared so it is
    retried; one on the song's own track stays."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute("PRAGMA foreign_keys = OFF")  # items without their recording
    with con:
        for n, (key, uri) in enumerate((("spotify:a", "spotify:track:b"), ("spotify:c", "spotify:track:c"))):
            con.execute(
                "INSERT INTO recording_items (recording_id, position, song_key, state, result, finished, uri) "
                "VALUES (1, ?, ?, 'done', 'wrong_song', '2026-10-19T16:04:56', ?)",
                (n, key, uri),
            )
    con.executescript(f"{V35} PRAGMA user_version = 35;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [r[0] for r in con.execute("SELECT finished FROM recording_items ORDER BY id")] == [
        None,
        "2026-10-19T16:04:56",
    ]
    assert "plays" in [r[1] for r in con.execute("PRAGMA table_info(availability)")]
    con.close()


def test_the_list_songs_get_their_times(tmp_path: Path) -> None:
    """37 -> 38: list songs get added times from list_history, wishes from their like; likes and Spotify
    lists are re-read for the source's times."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute("PRAGMA foreign_keys = OFF")  # rows without their songs
    with con:
        for key in ("spotify:playlist:P", "spotify:likes:1", "soundcloud:me/likes", "discover:wished:1"):
            sql = "INSERT INTO lists (key, service, title, position, snapshot) VALUES (?, ?, '', 0, 'x')"
            con.execute(sql, (key, key.split(":")[0]))
        rows = [
            ("spotify:playlist:P", "spotify:a"),
            ("spotify:likes:1", "spotify:a"),
            ("soundcloud:me/likes", "soundcloud:1"),
        ]
        for key, song in rows:
            con.execute("INSERT INTO list_songs (list_key, position, song_key) VALUES (?, 0, ?)", (key, song))
            con.execute("INSERT INTO list_history VALUES (?, ?, '2026-09-24', '2026-10-21')", (key, song))
        con.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES ('discover:wished:1', 0, 'discover:w')"
        )
        con.execute("INSERT INTO discover_likes VALUES (1, 'ex-w', '2026-10-01T12:00:00', 1)")
    con.executescript(f"{V37} PRAGMA user_version = 37;")
    con.close()
    db.init(path)
    con = db.connect(path)
    added = dict(con.execute("SELECT list_key, added FROM list_songs"))
    assert added["spotify:playlist:P"] == "2026-09-24T00:00:00Z"
    assert added["spotify:likes:1"] is None and added["soundcloud:me/likes"] is None  # read again
    assert added["discover:wished:1"].startswith("2026-10-01T")  # (this machine's time, in UTC)
    snapshots = dict(con.execute("SELECT key, snapshot FROM lists"))
    assert snapshots["spotify:playlist:P"] is None and snapshots["soundcloud:me/likes"] == "x"
    con.close()


def test_connections_and_the_isrc_lookup(tmp_path: Path) -> None:
    """Every connection: WAL without an fsync per commit, temporary tables in memory, reads memory-mapped. A
    song's other releases by ISRC (recordings.link_isrc) are a lookup, not a pass over all songs."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    pragmas = [con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("journal_mode", "synchronous", "temp_store")]
    assert pragmas == ["wal", 1, 2] and con.execute("PRAGMA mmap_size").fetchone()[0] > 0
    sql = "EXPLAIN QUERY PLAN SELECT key FROM songs WHERE upper(replace(isrc, '-', '')) = ?"
    assert "songs_isrc" in " ".join(str(r[-1]) for r in con.execute(sql, ("GBAYE0601498",)))
    con.close()


def _undo_last_step(con: sqlite3.Connection) -> None:
    con.executescript(f"{V80} PRAGMA user_version = {db.VERSION - 1};")


def test_the_worker_bus(tmp_path: Path) -> None:
    """Schema 66: the web server's asks to the worker and its published runs (jobs/bus.py)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V65} PRAGMA user_version = 65;")
    con.close()
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO worker_requests (action, job, user_id, at) VALUES ('start', 'sync', NULL, 1.0)")
    con.execute("INSERT INTO worker_runs VALUES ('sync', 1, '{}')")
    con.execute("INSERT INTO worker_log VALUES ('sync', 1, '12:00:00', 'a line')")
    assert con.execute("SELECT count(*) FROM worker_log").fetchone()[0] == 1
    con.close()


def test_figures_kept_ready_and_snapshots_without_rowid(tmp_path: Path) -> None:
    """Schema 67: song_facts, user_songs and facts_dirty (library/facts.py); the snapshots keep their rows."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    with con:
        con.execute("INSERT INTO snapshots VALUES ('2026-12-01T10:00:00Z', 'songs', '', 3)")
    con.executescript(f"{V66} PRAGMA user_version = 66;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [tuple(r) for r in con.execute("SELECT * FROM snapshots")] == [("2026-12-01T10:00:00Z", "songs", "", 3.0)]
    assert "WITHOUT ROWID" in con.execute("SELECT sql FROM sqlite_master WHERE name = 'snapshots'").fetchone()[0]
    assert con.execute("SELECT count(*) FROM song_facts").fetchone()[0] == 0
    con.close()


def test_your_own_library(tmp_path: Path) -> None:
    """Schema 68: the names of your own library's files (library/existing.py)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V67} PRAGMA user_version = 67;")
    con.close()
    db.init(path)
    con = db.connect(path)
    with con:
        con.execute("INSERT INTO existing (path, artists, title) VALUES ('../music/a.flac', '[\"A\"]', 'B')")
    assert con.execute("SELECT isrc FROM existing").fetchone()[0] == ""
    con.close()


def test_a_free_download_that_was_a_zip_is_tried_again(tmp_path: Path) -> None:
    """Schema 58: a zip came as a bad file before; now its song comes out of it (services/free_links.unpack)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    for key, result in (("a", "bad file: codec 'none' in a .zip file"), ("b", "bad file: unreadable FLAC")):
        con.execute("INSERT INTO free_links (song_key, url, result, checked) VALUES (?, 'u', ?, '')", (key, result))
    con.commit()
    con.executescript(f"{V57} PRAGMA user_version = 57;")
    con.close()
    db.init(path)
    con = db.connect(path)
    got = dict(con.execute("SELECT song_key, result FROM free_links").fetchall())
    assert got == {"a": "download failed", "b": "bad file: unreadable FLAC"}
    con.close()


def test_a_hypeddit_gate_without_a_file_is_tried_again(tmp_path: Path) -> None:
    """Schema 69: a gate that gave no file may have had a Spotify step with a Skip link (services/hypeddit)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    rows = (("a", "Hypeddit", "no file"), ("b", "Hypeddit", "new"), ("c", "Bandcamp", "no file"))
    con.executemany("INSERT INTO free_links (song_key, url, site, result, checked) VALUES (?, 'u', ?, ?, '')", rows)
    con.commit()
    con.executescript(f"{V68} PRAGMA user_version = 68;")
    con.close()
    db.init(path)
    con = db.connect(path)
    got = dict(con.execute("SELECT song_key, result FROM free_links").fetchall())
    assert got == {"a": "", "b": "new", "c": "no file"}
    con.close()


def test_an_artist_picture_can_be_chosen(tmp_path: Path) -> None:
    """Schema 70: the platform whose picture an artist shows, as a user chose it (artist_pictures)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V69} PRAGMA user_version = 69;")
    con.close()
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO artist_pictures VALUES ('7', 'deezer', 'p', 'f', '2026-12-19')")
    assert [r[0] for r in con.execute("SELECT source FROM artist_pictures")] == ["deezer"]
    con.close()


def test_hearts_taken_back_and_playlists_played(tmp_path: Path) -> None:
    """Schema 71: the hearts Echolot gave keep theirs, none taken back (stars.taken_back); when each user last
    played from a playlist (list_plays)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V70} PRAGMA user_version = 70;")
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (1, 'luca', '2026-12-20')")
        con.execute("INSERT INTO stars VALUES (1, 'spotify:likes:1', 'spotify:s1', 'A/A - B.flac', 1)")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [tuple(r) for r in con.execute("SELECT file, ours, taken_back FROM stars")] == [("A/A - B.flac", 1, 0)]
    con.execute("INSERT INTO list_plays VALUES (1, 'spotify:likes:1', '2026-12-20T10:00:00')")
    con.execute("DELETE FROM users")
    assert con.execute("SELECT count(*) FROM list_plays").fetchone()[0] == 0  # (with the user)
    con.close()


def test_named_artists_are_remembered(tmp_path: Path) -> None:
    """Schema 72: the artist on Deezer of a name nobody follows, or no proof (named_artists)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V71} PRAGMA user_version = 71;")
    con.close()
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO named_artists VALUES ('artist a', '7', 'p', '2026-12-22T10:00:00')")
    con.execute("INSERT INTO named_artists (key, checked) VALUES ('artist b', '2026-12-22T10:00:00')")
    assert [r[0] for r in con.execute("SELECT deezer_id FROM named_artists ORDER BY key")] == ["7", None]
    con.close()


def test_releases_keep_the_cover_of_the_lists_release(tmp_path: Path) -> None:
    """Schema 73: the list's release's cover beside the own release's (song_releases.listed_image)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V72} PRAGMA user_version = 72;")
    con.close()
    db.init(path)
    con = db.connect(path)
    row = ("spotify:a", "x", "Single", "p", "isrc", "2026-12-22", "own", "q")
    cols = "song_key, album_id, album, image, how, checked, listed, listed_image"
    con.execute(f"INSERT INTO song_releases ({cols}) VALUES ({', '.join('?' * len(row))})", row)
    assert con.execute("SELECT listed_image FROM song_releases").fetchone()[0] == "q"
    con.close()


def test_combined_playlists_get_their_tables(tmp_path: Path) -> None:
    """Schema 74: combined playlists, their playlists and the songs they keep; the columns are a new database's, a
    deleted one takes its rows along, and a deleted song leaves it."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    tables = ("combined", "combined_lists", "combined_songs")
    new = [[tuple(r) for r in con.execute(f"PRAGMA table_info({t})")] for t in tables]
    con.executescript(f"{V73} PRAGMA user_version = 73;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [[tuple(r) for r in con.execute(f"PRAGMA table_info({t})")] for t in tables] == new
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (1, 'rick', 't')")
        song = "INSERT INTO songs (key, service, artist, title) VALUES (?, 'spotify', 'A', 'T')"
        con.executemany(song, [("s:1",), ("s:2",)])
        con.execute("INSERT INTO combined (key, user_id, title, added) VALUES ('combined:1', 1, 'Trance', 't')")
        con.execute("INSERT INTO combined_lists VALUES ('combined:1', 'l', 0, 'L', 'spotify', 't')")
        kept = "INSERT INTO combined_songs VALUES ('combined:1', 'l', ?, ?, 't')"
        con.executemany(kept, [(0, "s:1"), (1, "s:2")])
    assert tuple(con.execute("SELECT arrange, copied, playlist FROM combined").fetchone()) == ("oldest", None, 1)
    with con:
        con.execute("DELETE FROM songs WHERE key = 's:1'")
    assert [r[0] for r in con.execute("SELECT song_key FROM combined_songs")] == ["s:2"]
    with con:
        con.execute("DELETE FROM users WHERE id = 1")
    assert not con.execute("SELECT 1 FROM combined_songs UNION SELECT 1 FROM combined_lists").fetchall()
    con.close()


def test_isrcs_asked_as_written_are_asked_again(tmp_path: Path) -> None:
    """Schema 59: Apple Music's previews (apple_refs); an ISRC Deezer was asked with dashes or in lower case,
    so did not know, goes from refs: it is asked again in the standard form (identity.standard)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    for isrc in ("USUM71703861", "US-UM7-17-03862", "usum71703863"):
        con.execute("INSERT INTO refs (isrc, checked) VALUES (?, 1)", (isrc,))
    con.commit()
    con.executescript(f"{V58} PRAGMA user_version = 58;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [r[0] for r in con.execute("SELECT isrc FROM refs")] == ["USUM71703861"]
    assert {"isrc", "url", "preview", "duration", "fingerprint", "checked"} == columns(con, "apple_refs")
    con.close()


def test_followed_artists_get_their_tables(tmp_path: Path) -> None:
    """Schema 60: the followed artists' releases and the artists a user follows on Spotify (library/artists)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V59} PRAGMA user_version = 59;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert {"artist", "release", "title", "kind", "released", "songs"} <= columns(con, "artist_releases")
    assert {"user_id", "spotify_id", "name", "picture", "deezer_id", "choice", "seen"} == columns(
        con, "artist_suggestions"
    )
    con.close()


def test_followed_artists_get_their_other_songs_and_settings(tmp_path: Path) -> None:
    """Schema 61: songs on others' releases and SoundCloud uploads, and each artist's SoundCloud profile."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V60} PRAGMA user_version = 60;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert {"artist", "source", "id", "theirs", "song"} == columns(con, "artist_songs")
    settings = {"artist", "name", "soundcloud", "sc_id", "sc_page", "sc_name", "sc_how", "sc_uploads", "sc_read"}
    assert settings <= columns(con, "artist_settings")
    con.close()


def test_followed_artists_get_their_artist_on_spotify(tmp_path: Path) -> None:
    """Schema 62: each followed artist's artist on Spotify (theirs as followed there, where a user did), their
    releases there, the recordings Spotify credits them on, and each Deezer release's barcode."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO users (id, name, created) VALUES (1, 'a', 'd')")
    con.execute("INSERT INTO artist_settings (artist, name) VALUES ('7', 'Mixed Feelings'), ('8', 'Odymel')")
    suggest = "INSERT INTO artist_suggestions (user_id, spotify_id, name, deezer_id, choice, seen) VALUES (1, ?, ?, ?, ?, 'd')"
    con.execute(suggest, ("sp7", "MIXED FEELINGS", "7", "follow"))
    con.execute(suggest, ("sp8", "Odymel", "8", None))
    con.commit()
    con.executescript(f"{V61} PRAGMA user_version = 61;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert {"upc"} <= columns(con, "artist_releases")
    assert {"artist", "isrc", "theirs", "checked", "credits"} == columns(con, "artist_isrcs")
    got = {r[0]: tuple(r[1:]) for r in con.execute("SELECT artist, sp_id, sp_name, sp_how FROM artist_settings")}
    assert got == {"7": ("sp7", "MIXED FEELINGS", "follow"), "8": (None, None, None)}
    con.close()


def test_followed_artists_get_their_picture_on_spotify(tmp_path: Path) -> None:
    """Schema 63: a followed artist's picture is their artist's on Spotify, asked with the next run."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO artist_settings (artist, name, sp_id) VALUES ('7', 'Odymel', 'sp7')")
    con.commit()
    con.executescript(f"{V62} PRAGMA user_version = 62;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert tuple(con.execute("SELECT sp_id, sp_picture FROM artist_settings").fetchone()) == ("sp7", None)
    con.close()


def test_musicbrainz_checks_followed_artists(tmp_path: Path) -> None:
    """Schema 64: what MusicBrainz says of a followed artist's artist on Spotify, asked with the next run."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO artist_settings (artist, name, sp_id) VALUES ('7', 'Odymel', 'sp7')")
    con.commit()
    con.executescript(f"{V63} PRAGMA user_version = 63;")
    con.close()
    db.init(path)
    con = db.connect(path)
    row = con.execute("SELECT sp_id, mb_id, mb_how, mb_spotify, mb_read FROM artist_settings").fetchone()
    assert tuple(row) == ("sp7", None, None, None, None)
    con.close()


def test_genres_and_tempo_get_their_tables(tmp_path: Path) -> None:
    """Schema 65: what Echolot judged of a song, your own word on it and the catalogues' (library/sense)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    _undo_last_step(con)
    con.close()
    db.init(path)
    con = db.connect(path)
    con.execute("INSERT INTO song_genres (key, genre, bpm, decided) VALUES ('k', 'Trance', 138.0, 't')")
    con.execute("INSERT INTO genre_labels (key, label, at) VALUES ('k', '{}', 't')")
    con.execute("INSERT INTO genre_refs (key, at) VALUES ('k', 't')")
    assert tuple(con.execute("SELECT via, bpm_sure, model, second FROM song_genres").fetchone()) == ("", 0, "", None)
    assert con.execute("PRAGMA user_version").fetchone()[0] == db.VERSION
    con.close()


def test_a_library_from_before_keeps_its_file_tags(tmp_path: Path) -> None:
    """Schema 54: a new library cleans what players show; one from before keeps its tags as they are (its other
    file settings stay), until someone switches."""
    from echolot.settings import options

    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    assert options.get(con, options.Files).tags == "clean"
    options.put(con, options.Files(keep_hires=True))
    con.commit()
    con.executescript(f"{V53} PRAGMA user_version = 53;")
    con.close()
    db.init(path)
    con = db.connect(path)
    files = options.get(con, options.Files)
    assert files.tags == "keep" and files.keep_hires and "mode" in columns(con, "tag_originals")
    con.close()


def test_a_schema_change_backs_the_database_up_first(tmp_path) -> None:
    """Before its schema changes the database is copied into backups/ (an update by `docker compose pull`
    gets one too), once per version within an hour; the newest ten of these are kept, other files stay."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    _undo_last_step(con)
    con.close()
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "echolot-hand-made.db").write_text("kept")
    for n in range(12):
        old = backups / f"echolot-202601{n + 10:02d}-120000-v40.db"
        old.write_text("old")
        os.utime(old, (time.time() - 86400 * (20 - n), time.time() - 86400 * (20 - n)))
    db.init(path)
    made = sorted(p.name for p in backups.glob(f"echolot-*-v{db.VERSION - 1}.db"))
    assert (
        len(made) == 1
        and sqlite3.connect(backups / made[0]).execute("PRAGMA user_version").fetchone()[0] == db.VERSION - 1
    )
    assert (backups / "echolot-hand-made.db").exists() and len(list(backups.glob("echolot-2026*-v40.db"))) == 9
    con = db.connect(path)
    _undo_last_step(con)
    con.close()
    db.init(path)
    assert len(list(backups.glob(f"echolot-*-v{db.VERSION - 1}.db"))) == 1  # one this hour already


def test_a_failed_backup_leaves_nothing_that_passes_as_one(tmp_path, monkeypatch) -> None:
    """A copy that fails (a full disk) leaves no file of the backups' name: the next start, finding none this
    hour, tries again instead of migrating with half a copy."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = sqlite3.connect(path)

    class Full(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("VACUUM INTO"):
                Path(args[0][0]).write_bytes(b"half")
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)

    full = sqlite3.connect(path, factory=Full)
    with pytest.raises(sqlite3.OperationalError):
        db.backup(full, path, 47)
    assert not list((tmp_path / "backups").iterdir())
    assert db.backup(con, path, 47) is not None


def _aged(folder: Path, name: str, days: int) -> Path:
    file = folder / name
    file.write_text("old")
    os.utime(file, (time.time() - 86400 * days, time.time() - 86400 * days))
    return file


def test_a_daily_backup_keeps_a_week_and_touches_nothing_else(tmp_path: Path) -> None:
    """One sound copy a day, the newest seven kept. The copies from before a schema change and any other file stay,
    and a daily copy counts neither as one of those here nor in deploy.sh, which keeps the newest ten echolot-*.db."""
    path = tmp_path / "echolot.db"
    db.init(path)
    folder = tmp_path / "backups"
    folder.mkdir()
    others = [_aged(folder, f"echolot-202601{n + 10:02d}-120000-v40.db", 300 - n) for n in range(10)]
    others += [_aged(folder, name, 300) for name in ("daily-notes.db", "daily-20260101.db.bak", "my daily-20260101.db")]
    dailies = [_aged(folder, f"daily-202601{n + 10:02d}.db", 200 - n) for n in range(9)]
    cut_off = _aged(folder, "daily-20260130.db.partial", 100)
    con = db.connect(path)
    with con:
        db.set_meta(con, "hello", "there")
    assert db.last_backup(con, path)["made"] < time.time() - 86400 * 100
    assert db.daily_backup(con, path) == "database backed up"
    assert db.daily_backup(con, path) == ""  # (once a day)
    made = folder / f"daily-{time.strftime('%Y%m%d')}.db"
    copy = sqlite3.connect(made)
    assert copy.execute("SELECT value FROM meta WHERE key = 'hello'").fetchone()[0] == "there"
    assert copy.execute("PRAGMA user_version").fetchone()[0] == db.VERSION
    copy.close()
    assert [p.exists() for p in dailies] == [False] * 3 + [True] * 6 and not cut_off.exists()
    assert all(p.exists() for p in others)
    last = db.last_backup(con, path)
    assert last["folder"] == folder and time.time() - last["made"] < 60 and last["error"] == ""
    assert not made.match("echolot-*.db") and not db._BACKUP.fullmatch(made.name)
    assert db.backup(con, path, db.VERSION) is not None and len(list(folder.glob("daily-20??????.db"))) == 7
    con.close()


def test_a_daily_backup_that_fails_says_why_and_keeps_the_others(tmp_path: Path, monkeypatch) -> None:
    """Too little space, a damaged copy or a folder in the way: nothing raises, the older copies stay, no half copy
    is left, and it is tried again an hour later."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    folder = tmp_path / "backups"
    folder.write_text("a file in the way")
    assert db.daily_backup(con, path).startswith("no daily backup: ")
    assert db.last_backup(con, path)["made"] is None and db.last_backup(con, path)["error"]
    folder.unlink()
    assert db.daily_backup(con, path) == ""  # (not at once again)

    def an_hour_later() -> None:
        with con:
            db.set_meta(con, db.DAILY_ERROR, f"{time.time() - db.DAILY_RETRY - 1:.0f} it failed")

    folder.mkdir()
    dailies = [_aged(folder, f"daily-202601{n + 10:02d}.db", 200 - n) for n in range(9)]
    an_hour_later()
    usage = type("Usage", (), {"free": path.stat().st_size})
    with monkeypatch.context() as low:
        low.setattr(db.shutil, "disk_usage", lambda folder: usage)
        assert db.daily_backup(con, path) == "no daily backup: too little free space"
    assert db.last_backup(con, path)["error"] == "too little free space"
    an_hour_later()
    with monkeypatch.context() as damaged:
        damaged.setattr(db, "_sound", lambda copy, version: False)
        assert db.daily_backup(con, path) == "no daily backup: the copy is damaged"
    assert sorted(folder.iterdir()) == dailies
    an_hour_later()
    assert db.daily_backup(con, path) == "database backed up" and db.last_backup(con, path)["error"] == ""
    con.close()


def test_a_damaged_copy_is_not_sound(tmp_path: Path) -> None:
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    with con:
        con.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", [(f"k{n}", "x" * 500) for n in range(500)])
    copy = tmp_path / "copy.db"
    con.execute("VACUUM INTO ?", (str(copy),))
    con.close()
    assert db._sound(copy, db.VERSION) and not db._sound(copy, db.VERSION + 1)
    whole = copy.read_bytes()
    copy.write_bytes(whole[: len(whole) // 2])
    assert not db._sound(copy, db.VERSION)
    copy.write_bytes(b"no database at all" * 500)
    assert not db._sound(copy, db.VERSION)
    assert not db._sound(tmp_path / "nothing.db", db.VERSION)


def test_songs_an_isrc_linked_to_another_edit_are_missing_again(tmp_path: Path) -> None:
    """Schema 55: an ISRC link to a file of another length goes (Lamb's 9:00 edit on the 6:46 one), one as long
    stays, as does a song linked again since (a decision in Review)."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    with con:
        rel = "L/L - Edit.flac"
        con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES (?, 1, 1, 406, 900)", (rel,))
        cols = "key, service, artist, title, length, file, link"
        song = f"INSERT INTO songs ({cols}) VALUES (?, 'spotify', 'L', 'Edit', ?, ?, '[\"L\", \"Edit\", 406]')"
        for key, length in (("long", 540), ("same", 410), ("again", 540)):
            con.execute(song, (key, length, rel))
        event = "INSERT INTO events (ts, action, path, seconds, song, reason) VALUES ('t', 'linked', ?, 406, ?, ?)"
        for key in ("long", "same", "again"):
            con.execute(event, (rel, key, f"same recording as {rel} (ISRC X)"))
        con.execute("UPDATE songs SET link = '[\"L\", \"Edit\"]' WHERE key = 'again'")
    con.executescript(f"{V55} PRAGMA user_version = 54;")
    con.close()
    db.init(path)
    con = db.connect(path)
    rows = {r[0]: (r[1], r[2]) for r in con.execute("SELECT key, file, link IS NOT NULL FROM songs")}
    assert rows == {"long": (None, 0), "same": ("L/L - Edit.flac", 1), "again": ("L/L - Edit.flac", 1)}
    con.close()


def test_wished_songs_keep_their_hearts_and_leave_the_playlists(tmp_path: Path) -> None:
    """Schema 75: Echolot · Wished is no playlist any more. The songs stay wanted, with the hearts they had."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (1, 'owner', 't')")
        con.execute("INSERT INTO discover_songs VALUES ('ex-a', '{}', 't')")
        con.execute("INSERT INTO discover_likes (user_id, song_id, liked) VALUES (1, 'ex-a', 't')")
        con.execute(
            "INSERT INTO lists (key, service, title, position, playlist) VALUES "
            "('discover:wished:1', 'discover', 'Echolot · Wished', 0, 1)"
        )
    con.executescript(f"{V74} PRAGMA user_version = 74;")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert con.execute("SELECT hearted FROM discover_likes").fetchone()[0] == 2
    assert tuple(con.execute("SELECT title, playlist FROM lists").fetchone()) == ("Downloads", 0)
    con.close()


def test_a_music_folder_read_before_is_read_again_for_its_albums(tmp_path: Path) -> None:
    """Schema 76: a file knows its album and song. One indexed before has neither yet, and is no news."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V75} PRAGMA user_version = 75;")
    with con:
        con.execute("INSERT INTO files (path, size, mtime, duration, kbps) VALUES ('../m/a.mp3', 1, 1, 1, 1)")
        con.execute("INSERT INTO existing (path, artists, title, isrc) VALUES ('../m/a.mp3', '[\"A\"]', 'T', '')")
    con.close()
    db.init(path)
    con = db.connect(path)
    row = con.execute("SELECT album, song, near, picked, added FROM existing").fetchone()
    assert tuple(row) == (None, None, None, None, "")
    con.close()


@pytest.mark.parametrize("used", [True, False])
def test_only_a_new_install_gets_the_setup_guide_and_its_own_country(tmp_path: Path, used: bool) -> None:
    """Schema 77: Germany was the default country. Whoever has run so keeps it."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V76} PRAGMA user_version = 76;")
    if used:
        with con:
            con.execute("INSERT INTO users (name, created) VALUES ('me', 't')")
            con.execute("INSERT INTO settings VALUES ('spotify', '{\"client_id\": \"x\"}', 't')")
    con.close()
    db.init(path)
    con = db.connect(path)
    spotify = options.get(con, options.Spotify)
    assert (db.get_meta(con, "setup"), spotify.market) == (("done", "DE") if used else ("", "US"))
    assert spotify.client_id == ("x" if used else "")
    assert con.execute("SELECT count(*) FROM loudness").fetchone()[0] == 0
    con.close()


@pytest.mark.parametrize(("stored", "lyrics"), [('{"lyrics": null}', False), ('{"lyrics": 60}', True), ("", True)])
def test_lyrics_switched_off_on_the_schedule_stay_off(tmp_path: Path, stored: str, lyrics: bool) -> None:
    """Schema 78: Lyrics is a setting of its files. The snapshots are kept once, without a second index."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V77} PRAGMA user_version = 77;")
    with con:
        con.execute("INSERT INTO snapshots VALUES ('2026-12-01T10:00:00Z', 'songs', 'a', 3)")
        con.execute("INSERT INTO settings VALUES ('files', '{\"keep_hires\": true}', 't')")
        con.execute("INSERT INTO jobs (name, message) VALUES ('covers_release', ''), ('covers', '')")
        if stored:
            con.execute("INSERT INTO settings VALUES ('schedule', ?, 't')", (stored,))
    con.close()
    db.init(path)
    con = db.connect(path)
    files = options.get(con, options.Files)
    assert (files.lyrics, files.keep_hires) == (lyrics, True)
    assert [tuple(r) for r in con.execute("SELECT ts, metric, key, value FROM snapshots")] == [
        ("2026-12-01T10:00:00Z", "songs", "a", 3.0)
    ]
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'snapshots_metric'").fetchone()
    assert [r[0] for r in con.execute("SELECT name FROM jobs")] == ["covers"]
    con.close()


def test_songs_credited_to_others_are_looked_up_again(tmp_path: Path) -> None:
    """Schema 79: a recording found not theirs before Echolot kept whom Spotify credits is asked again, and who is
    on their own releases. Pages stay as the device is, in blue."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V78} PRAGMA user_version = 78;")
    with con:
        con.execute("INSERT INTO users (name, created) VALUES ('nova', 't')")
        con.execute("INSERT INTO artist_isrcs VALUES ('1', 'A', 1, '2026-12-01'), ('1', 'B', 0, '2026-12-01')")
        con.execute("INSERT INTO artist_settings (artist, sp_read) VALUES ('1', '2026-12-01')")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [tuple(r) for r in con.execute("SELECT isrc, credits FROM artist_isrcs")] == [("A", None)]
    assert con.execute("SELECT sp_read FROM artist_settings").fetchone()[0] is None
    assert tuple(con.execute("SELECT scheme, accent FROM users").fetchone()) == ("", "")
    con.close()


def test_an_artist_is_no_navidrome_playlist_any_more(tmp_path: Path) -> None:
    """Schema 80: an artist's switch is off for whoever had it on, a playlist's stays."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V79} PRAGMA user_version = 79;")
    with con:
        for n, (key, service) in enumerate([("artist:deezer:1", "artist"), ("spotify:playlist:A", "spotify")]):
            con.execute("INSERT INTO lists (key, service, title, position) VALUES (?, ?, 'x', ?)", (key, service, n))
            sql = "INSERT INTO sources (key, service, url, position, added) VALUES (?, ?, 'u', ?, 't')"
            con.execute(sql, (key, service, n))
    con.close()
    db.init(path)
    con = db.connect(path)
    for table in ("sources", "lists"):
        assert dict(con.execute(f"SELECT service, playlist FROM {table}").fetchall()) == {"artist": 0, "spotify": 1}
    con.close()


def test_followed_artists_are_sorted_again_at_once(tmp_path: Path) -> None:
    """Schema 81: the artists job is due, the others keep their times."""
    path = tmp_path / "echolot.db"
    db.init(path)
    con = db.connect(path)
    con.executescript(f"{V80} PRAGMA user_version = 80;")
    with con:
        con.execute("INSERT INTO jobs (name, started) VALUES ('artists', 't'), ('sync', 't')")
    con.close()
    db.init(path)
    con = db.connect(path)
    assert [r[0] for r in con.execute("SELECT name FROM jobs")] == ["sync"]
    con.close()
