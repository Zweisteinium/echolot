"""The artists of a song got through Search: those a platform credits one by one, never a name split."""

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from echolot import db
from echolot.library import catalog, credits, discover, tagging
from echolot.library.discover import Hit
from echolot.library.filing import Paths
from echolot.services import catalogs, deezer, musicbrainz
from echolot.settings import auth
from echolot.web import wishes

AUDIO = Path(__file__).parent / "fixtures" / "audio"
JOINED = Hit("apple", 0, "Nova Lark & Quill", "Glass Tide", 300, url="https://music.apple.com/song/1")
MAIN = Hit("deezer", 1, "Nova Lark", "Glass Tide", 301, url="https://www.deezer.com/track/77")
TRACK = {"artist": {"name": "Nova Lark"}, "contributors": [{"id": 2, "name": "Quill"}, {"id": 1, "name": "Nova Lark"}]}


@pytest.fixture
def con(tmp_path: Path):
    db.init(tmp_path / "echolot.db")
    con = db.connect(tmp_path / "echolot.db")
    with con:
        con.execute("INSERT INTO users (id, name, created) VALUES (1, 'owner', '2026-12-01T10:00:00')")
    yield con
    con.close()


def _song(con: sqlite3.Connection, key: str) -> tuple[str, list[str] | None]:
    artist, artists = con.execute("SELECT artist, artists FROM songs WHERE key = ?", (key,)).fetchone()
    return artist, json.loads(artists) if artists else None


def _wish(con: sqlite3.Connection, hits: list[Hit]) -> str:
    (result,) = discover.merge(hits)
    sid, song = wishes.keep(con, result, "2026-12-22T10:00:00")
    wishes.like(con, auth.User(1, "owner"), sid, song, True)
    wishes.store(con, auth.User(1, "owner"))
    return wishes.song_key(sid)


def test_search_names_a_song_by_deezers_main_artist_and_keeps_its_id() -> None:
    """Apple Music's joined name gives way to Deezer's main artist; the id stays as before (the best hit's names)."""
    (result,) = discover.merge([JOINED, MAIN])
    assert result.best is JOINED and result.artist == "Nova Lark"
    seed = f"deezer|{MAIN.url}|Nova Lark & Quill|Glass Tide"  # (the seed before Deezer's artist was preferred)
    assert wishes.sid_of(result) == wishes.PREFIX + hashlib.sha256(seed.encode()).hexdigest()[:20]
    (alone,) = discover.merge([JOINED])
    assert alone.artist == "Nova Lark & Quill"  # without Deezer the name stays whole


def test_deezer_credits_each_artist_and_a_duo_stays_one() -> None:
    assert deezer.credited(TRACK) == ["Nova Lark", "Quill"]  # the main artist first
    duo = {"artist": {"name": "Above & Beyond"}, "contributors": [{"id": 3, "name": "Above & Beyond"}]}
    assert deezer.credited(duo) == ["Above & Beyond"]
    assert deezer.credited({"artist": {"name": "Solo"}}) == ["Solo"] and deezer.credited({}) == []


def test_a_wish_takes_the_artists_deezer_credits(con, monkeypatch: pytest.MonkeyPatch) -> None:
    """The joined name with a Deezer hit gives two artists, named as a Spotify song is; Search's later answer keeps
    them (and the ISRC)."""
    asked = []
    monkeypatch.setattr(catalogs, "track", lambda tid: asked.append(tid) or TRACK | {"isrc": "QZAA12600001"})
    key = _wish(con, [JOINED, MAIN])
    assert asked == ["77"] and _song(con, key) == ("Nova Lark", ["Nova Lark", "Quill"])
    (result,) = discover.merge([JOINED, MAIN])
    sid, song = wishes.keep(con, result, "2026-12-23T10:00:00")
    assert song["credits"] == ["Nova Lark", "Quill"] and song["isrc"] == "QZAA12600001"
    wishes.like(con, auth.User(1, "owner"), sid, song, True)
    assert asked == ["77"]  # (asked once)


def test_a_band_name_stays_whole_and_no_source_leaves_it(con, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    duo = {"artist": {"name": "Above & Beyond"}, "contributors": [{"id": 3, "name": "Above & Beyond"}]}
    monkeypatch.setattr(catalogs, "track", lambda tid: duo)
    deezer_hit = Hit("deezer", 0, "Above & Beyond", "Sun Song", 200, url="https://www.deezer.com/track/5")
    assert _song(con, _wish(con, [deezer_hit])) == ("Above & Beyond", ["Above & Beyond"])
    apple_only = Hit("apple", 0, "Mira Vale & Tomo", "Night Ferry", 250, url="https://music.apple.com/song/2")
    key = _wish(con, [apple_only])
    assert _song(con, key) == ("Mira Vale & Tomo", None)
    assert credits.fill(con, tmp_path / "tracks", tmp_path / "backups") == ""  # no ISRC, no link: as it is
    assert _song(con, key) == ("Mira Vale & Tomo", None)


def _old_song(con: sqlite3.Connection, n: int, hits: list[Hit], isrc: str = "", file: str | None = None) -> str:
    """A Search song from before: its record kept without the artists, its songs row with the joined name."""
    (result,) = discover.merge(hits)
    sid, song = wishes.keep(con, result, "2026-12-01T10:00:00")
    song |= {"isrc": isrc}
    with con:
        con.execute("UPDATE discover_songs SET data = ? WHERE id = ?", (json.dumps(song), sid))
        con.execute("INSERT INTO discover_likes (user_id, song_id, liked) VALUES (1, ?, ?)", (sid, f"2026-12-0{n}"))
        columns = "key, service, artist, title, length, isrc, file"
        sql = f"INSERT INTO songs ({columns}) VALUES (?, 'discover', ?, ?, ?, ?, ?)"
        length = 0 if file else result.seconds  # (the file: a second of silence)
        con.execute(sql, (wishes.song_key(sid), result.best.artist, result.title, length, isrc or None, file))
    return wishes.song_key(sid)


def test_the_backfill_asks_each_source_once_in_order(con, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deezer first, then Spotify's track (no request), then MusicBrainz by ISRC; each asked once per song, the
    file retagged under the File tags setting and kept where it is."""
    paths = Paths(tmp_path / "music")
    rel = "Nova Lark & Quill/Nova Lark & Quill - Glass Tide.flac"
    (paths.tracks / rel).parent.mkdir(parents=True)
    shutil.copy(AUDIO / "silence.flac", paths.tracks / rel)
    by_deezer = _old_song(con, 1, [JOINED, MAIN], file=rel)
    catalog.refresh(con, paths.tracks)
    apple = Hit("apple", 0, "Ivo Brandt & Selle", "Paper Moon", 210, url="https://music.apple.com/song/3")
    by_spotify = _old_song(con, 2, [apple], isrc="QZAA12600002")
    plays = {"artist": "Ivo Brandt", "artists": ["Ivo Brandt", "Selle"], "title": "Paper Moon", "length": 210}
    with con:
        con.execute(
            "INSERT INTO spotify_links (song_key, track_id, plays, how, found) VALUES (?, 'sp1', ?, 'isrc', 'now')",
            (by_spotify, json.dumps(plays)),
        )
    other = Hit("apple", 0, "Kael Moss & Ren", "Lowlands", 220, url="https://music.apple.com/song/4")
    by_mb = _old_song(con, 3, [other], isrc="QZAA12600003")
    asked: list[str] = []
    monkeypatch.setattr(deezer, "track", lambda tid: asked.append(tid) or {"names": deezer.credited(TRACK)})
    monkeypatch.setattr(musicbrainz, "credits_of", lambda isrc: asked.append(isrc) or ["Kael Moss", "Ren"])
    monkeypatch.setattr(credits, "MUSICBRAINZ", 0)  # (none this run: it waits)
    assert credits.fill(con, paths.tracks, tmp_path / "backups") == "2 Search songs named as credited, 1 file retagged"
    assert asked == ["77"]
    assert _song(con, by_deezer) == ("Nova Lark", ["Nova Lark", "Quill"])
    assert _song(con, by_spotify) == ("Ivo Brandt", ["Ivo Brandt", "Selle"])
    assert _song(con, by_mb) == ("Kael Moss & Ren", None)
    assert tagging.read(paths.tracks / rel)["artists"] == ["Nova Lark", "Quill"]
    assert (paths.tracks / rel).is_file() and (tmp_path / "backups" / "credits.jsonl").is_file()
    catalog.match_songs(con)
    assert con.execute("SELECT file FROM songs WHERE key = ?", (by_deezer,)).fetchone()[0] == rel  # still found
    monkeypatch.setattr(credits, "MUSICBRAINZ", 3)
    assert credits.fill(con, paths.tracks, tmp_path / "backups") == "1 Search song named as credited"
    assert asked == ["77", "QZAA12600003"] and _song(con, by_mb) == ("Kael Moss", ["Kael Moss", "Ren"])
    assert credits.fill(con, paths.tracks, tmp_path / "backups") == "" and len(asked) == 2  # nothing asked again
    wishes.store(con, auth.User(1, "owner"))  # (the Wished list stored again keeps them)
    assert _song(con, by_spotify) == ("Ivo Brandt", ["Ivo Brandt", "Selle"])


def test_a_song_keeps_its_names_when_they_would_lose_its_file(con, tmp_path: Path, monkeypatch) -> None:
    """Credits naming nobody of the file's name: the song stays as it is (else it would be searched again)."""
    paths = Paths(tmp_path / "music")
    rel = "Nova Lark & Quill/Nova Lark & Quill - Glass Tide.flac"
    (paths.tracks / rel).parent.mkdir(parents=True)
    shutil.copy(AUDIO / "silence.flac", paths.tracks / rel)
    key = _old_song(con, 1, [JOINED, MAIN], file=rel)
    catalog.refresh(con, paths.tracks)
    monkeypatch.setattr(deezer, "track", lambda tid: {"names": ["Someone Else"]})
    assert credits.fill(con, paths.tracks, tmp_path / "backups") == ""
    assert _song(con, key) == ("Nova Lark & Quill", None)
    wishes.store(con, auth.User(1, "owner"))
    assert _song(con, key) == ("Nova Lark & Quill", None)


def test_deezer_down_leaves_the_rest_for_the_next_run(con, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Deezer song waits for Deezer: Spotify's names do not jump ahead of it."""
    key = _old_song(con, 1, [JOINED, MAIN])
    plays = {"artist": "Nova Lark", "artists": ["Nova Lark", "Quill", "Extra"]}
    with con:
        con.execute(
            "INSERT INTO spotify_links (song_key, track_id, plays, how, found) VALUES (?, 'sp1', ?, 'isrc', 'now')",
            (key, json.dumps(plays)),
        )

    def down(tid: str) -> dict:
        raise deezer.DeezerError("Deezer did not answer")

    monkeypatch.setattr(deezer, "track", down)
    assert credits.fill(con, tmp_path / "tracks", tmp_path / "backups") == ""
    assert _song(con, key) == ("Nova Lark & Quill", None)
    monkeypatch.setattr(deezer, "track", lambda tid: {"names": []})  # (Deezer's page gone: Spotify's then)
    credits.fill(con, tmp_path / "tracks", tmp_path / "backups")
    assert _song(con, key) == ("Nova Lark", ["Nova Lark", "Quill", "Extra"])
