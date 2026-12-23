"""Reading the lists at their source (jobs/lists, jobs/soundcloud) and writing the playlists (playlists.py)."""

import datetime
import json
import os
import threading
import time
import wave
from pathlib import Path
from typing import ClassVar

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import lists, soundcloud
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import audio, catalog, playlists
from echolot.library.titles import track_names
from echolot.services import soundcloud as sc_api
from echolot.services import spotify, ytdlp
from echolot.settings.vault import Vault


def song(sid: str, artist: str, title: str, length: int = 200) -> dict:
    return {"id": sid, "artist": artist, "artists": [artist], "title": title, "album": "", "length": length,
            "isrc": f"ISRC{sid}"}  # fmt: skip


class FakeSpotify:
    calls: ClassVar[list[str]] = []
    liked: ClassVar[list[dict]] = [
        song("s1", "Artist A", "First Song"),
        song("s9", "New Artist", "New Song"),
        {**song("s3", "", ""), "artists": []},
    ]  # s3: Spotify blanked its name

    def __init__(self, con, vault, user_id=None) -> None:
        pass

    def items(self, pid: str | None) -> list[dict]:
        FakeSpotify.calls.append(f"items {pid}")
        return FakeSpotify.liked if pid is None else [song("s1", "Artist A", "First Song")]

    def liked_since(self, known: set[str], count: int) -> list[dict] | None:
        FakeSpotify.calls.append("liked since")
        new = []
        for s in FakeSpotify.liked:
            if s["id"] in known:
                return new if len(FakeSpotify.liked) == count + len(new) else None
            new.append(s)
        return None

    def playlist(self, pid: str) -> dict:
        FakeSpotify.calls.append(f"playlist {pid}")
        return {"name": f"Name {pid}", "image": f"https://img/{pid}", "snapshot": "snap1", "owner": "Timon"}

    name = "Name AAA111"  # as the account's library has it

    def me(self) -> dict:  # (cached an hour)
        return {"id": "account"}

    def snapshots(self) -> dict[str, dict]:  # BBB222 is not in the account's library: asked on its own
        return {"AAA111": {"snapshot": "snap1", "name": FakeSpotify.name}}

    def likes_state(self) -> str:
        return f"{len(FakeSpotify.liked)}:{FakeSpotify.liked[0]['id'] if FakeSpotify.liked else ''}"

    def unplayable_liked(self) -> set[str]:
        return {"s9"}

    english: ClassVar[dict[str, str]] = {}  # track id -> its first artist in English (else the same name)

    def track(self, track_id: str, lang: str = "") -> dict:
        FakeSpotify.calls.append(f"track {track_id} {lang}")
        name = next(s["artist"] for s in FakeSpotify.liked if s["id"] == track_id)
        return {"artists": [{"name": FakeSpotify.english.get(track_id, name) if lang == "en" else name}]}


@pytest.fixture
def run(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Run:
    FakeSpotify.calls = []
    monkeypatch.setattr(spotify, "Spotify", FakeSpotify)
    monkeypatch.setattr(soundcloud, "NO_FILE", {})
    r = Run(BY_NAME["sync"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return r


def test_two_users_lists_are_read_once(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A list two users follow is read once, by a connected follower; a playlist only unconnected users follow
    is read with Echolot's own app."""
    from echolot.settings import auth, sources

    logins: list[int | None] = []

    class Unconnected(FakeSpotify):
        def __init__(self, con, vault, user_id=None) -> None:
            if user_id == 2:
                raise spotify.SpotifyError("Spotify is not connected.")
            logins.append(user_id)

    monkeypatch.setattr(spotify, "Spotify", Unconnected)
    con = run.connect()
    timon = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, timon, "https://open.spotify.com/playlist/AAA111")
    sources.add_list(con, timon, "https://open.spotify.com/playlist/ONLY2")
    con.close()
    message = lists.fetch_spotify(run)
    assert FakeSpotify.calls.count("items AAA111") == 1 and FakeSpotify.calls.count("items ONLY2") == 1
    assert message == "4 playlists, 4 changed" and logins[-1] is None  # ONLY2: the app's
    assert FakeSpotify.calls.count("playlist ONLY2") == 1  # (its details: one request)


def test_a_spotify_account_is_asked_once_a_run(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two users on one Spotify account: its playlists' snapshots are asked once; the state of the likes only
    for a user who follows them."""
    from echolot.settings import auth, sources

    asked: list[str] = []

    class Counted(FakeSpotify):
        def snapshots(self) -> dict[str, dict]:
            asked.append("snapshots")
            return super().snapshots()

        def likes_state(self) -> str:
            asked.append("likes")
            return super().likes_state()

    monkeypatch.setattr(spotify, "Spotify", Counted)
    con = run.connect()
    timon = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, timon, "https://open.spotify.com/playlist/ONLY2")
    con.close()
    lists.fetch_spotify(run)
    assert asked == ["snapshots", "likes"]  # the owner's; timon follows no likes


def test_fetch_spotify(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    assert lists.fetch_spotify(run) == "3 playlists, 3 changed"
    con = run.connect()
    sql = "SELECT song_key FROM list_songs WHERE list_key = 'spotify:likes:1' ORDER BY position"
    likes = [r[0] for r in con.execute(sql)]
    assert likes == ["spotify:s1", "spotify:s9", "spotify:s3"]  # s3 keeps its known name
    s3 = con.execute("SELECT artist, title, unavailable FROM songs WHERE key = 'spotify:s3'").fetchone()
    assert tuple(s3) == ("Artist C", "Gone Song", "greyed out on Spotify")  # the availability check's to change
    s9 = con.execute("SELECT unavailable, isrc FROM songs WHERE key = 'spotify:s9'").fetchone()
    assert tuple(s9) == (None, "ISRCs9")  # new: whether it plays, the availability check tells
    assert con.execute("SELECT count(*) FROM wanted WHERE key = 'spotify:s2'").fetchone()[0] == 0  # left
    assert con.execute("SELECT count(*) FROM songs WHERE key = 'spotify:s2'").fetchone()[0] == 1  # kept
    row = con.execute("SELECT title, cover_url, snapshot FROM lists WHERE key = 'spotify:playlist:BBB222'").fetchone()
    assert tuple(row) == ("Renamed", "https://img/BBB222", "snap1")  # the name override wins
    creator = "SELECT creator FROM lists WHERE key = 'spotify:playlist:BBB222'"
    assert con.execute(creator).fetchone()[0] == "Timon"  # who made it, for its playlist's comment
    con.close()
    FakeSpotify.calls = []
    assert lists.fetch_spotify(run) == "3 playlists, 0 changed"  # nothing changed: nothing read
    assert FakeSpotify.calls == ["playlist BBB222"]  # only its snapshot (not in the account's library)
    monkeypatch.setattr(FakeSpotify, "name", "GENRE - Name AAA111")  # renamed: its snapshot stays
    con = run.connect()
    with con:  # the likes' old name
        con.execute("UPDATE lists SET title = 'Liked Songs' WHERE key = 'spotify:likes:1'")
    con.close()
    assert lists.fetch_spotify(run) == "3 playlists, 0 changed"
    con = run.connect()
    titles = dict(con.execute("SELECT key, title FROM lists WHERE key LIKE 'spotify:%'"))
    renamed = {"spotify:playlist:AAA111": "GENRE - Name AAA111", "spotify:playlist:BBB222": "Renamed"}
    assert titles == renamed | {"spotify:likes:1": "Spotify Likes"}
    con.close()
    FakeSpotify.calls = []
    monkeypatch.setattr(FakeSpotify, "liked", [song("s10", "Artist N", "Newest Song"), *FakeSpotify.liked])  # a like
    assert lists.fetch_spotify(run) == "3 playlists, 1 changed"
    assert FakeSpotify.calls == ["liked since", "playlist BBB222"]  # only the new like read, not all


def test_a_song_left_out_of_the_likes_counts_for_their_quick_read(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A song left out of the likes (list_held) is part of their last reading: an unlike and a like since read all
    of them again, and the unliked song leaves the list (its heart, its place in the playlist)."""
    from echolot.library import takes

    lists.fetch_spotify(run)
    con = run.connect()
    takes.choose(con, "spotify:likes:1", ["spotify:s3"], "out", 1)
    takes.apply(con, "spotify:likes:1")
    con.close()
    FakeSpotify.calls = []
    monkeypatch.setattr(FakeSpotify, "liked", [song("s10", "Artist N", "Newest Song"), *FakeSpotify.liked[1:]])
    lists.fetch_spotify(run)
    assert "items None" in FakeSpotify.calls  # (more than additions: all read)
    con = run.connect()
    taken = "SELECT song_key FROM list_songs WHERE list_key = 'spotify:likes:1' ORDER BY position"
    held = "SELECT song_key FROM list_held WHERE list_key = 'spotify:likes:1'"
    assert [r[0] for r in con.execute(taken)] == ["spotify:s10", "spotify:s9"]
    assert [r[0] for r in con.execute(held)] == ["spotify:s3"]
    con.close()


def test_a_playlist_the_api_withholds_is_read_embedded(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spotify's own playlists (404 in the API) are read through their embed, at most every EMBED_EVERY;
    the API is not asked for them again."""
    embeds: list[str] = []

    class Withheld(FakeSpotify):
        def playlist(self, pid: str) -> dict:
            if pid == "BBB222":
                FakeSpotify.calls.append(f"playlist {pid}")
                raise spotify.SpotifyNotFound("not found")
            return super().playlist(pid)

        def tracks(self, ids: list[str]) -> list[dict]:
            FakeSpotify.calls.append(f"tracks {','.join(ids)}")
            return [song(i, "Artist A", "First Song") if i == "s1" else song(i, "Artist E", f"Song {i}") for i in ids]

    def embedded(pid: str) -> dict:
        embeds.append(pid)
        return {"name": "This Is Artist E", "image": "https://img/e", "owner": "Spotify", "tracks": ["s1", "e2"]}

    monkeypatch.setattr(spotify, "Spotify", Withheld)
    monkeypatch.setattr(spotify, "embedded", embedded)
    assert lists.fetch_spotify(run) == "3 playlists, 3 changed"
    con = run.connect()
    sql = "SELECT song_key FROM list_songs WHERE list_key = 'spotify:playlist:BBB222' ORDER BY position"
    assert [r[0] for r in con.execute(sql)] == ["spotify:s1", "spotify:e2"]
    row = con.execute("SELECT title, creator, snapshot FROM lists WHERE key = 'spotify:playlist:BBB222'").fetchone()
    assert row["title"] == "Renamed" and row["creator"] == "Spotify" and row["snapshot"].startswith(lists.EMBEDDED)
    FakeSpotify.calls = []
    assert lists.fetch_spotify(run) == "3 playlists, 0 changed" and embeds == ["BBB222"]  # read a moment ago
    assert not any("BBB222" in c for c in FakeSpotify.calls)
    with con:
        con.execute("UPDATE lists SET fetched_at = '2000-01-01T00:00:00' WHERE key = 'spotify:playlist:BBB222'")
    assert lists.fetch_spotify(run) == "3 playlists, 0 changed" and len(embeds) == 2  # the same songs: no tracks asked
    assert not any("BBB222" in c or c.startswith("tracks") for c in FakeSpotify.calls)
    con.close()


def test_a_playlist_gone_from_spotify_is_asked_again_hourly(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleted or made private: neither the API nor the embed has it. It keeps its last listing, says why, and
    is asked again an hour later, not every run; once readable again, it is read as before."""
    embeds: list[str] = []

    class Gone(FakeSpotify):
        def playlist(self, pid: str) -> dict:
            if pid == "BBB222" and gone:
                FakeSpotify.calls.append(f"playlist {pid}")
                raise spotify.SpotifyNotFound("not found")
            return super().playlist(pid)

    def embedded(pid: str) -> dict:
        embeds.append(pid)
        raise spotify.SpotifyNotFound(spotify.GONE)

    monkeypatch.setattr(spotify, "Spotify", Gone)
    monkeypatch.setattr(spotify, "embedded", embedded)
    gone = False
    lists.fetch_spotify(run)
    con = run.connect()
    listed = "SELECT song_key FROM list_songs WHERE list_key = 'spotify:playlist:BBB222'"
    before = [r[0] for r in con.execute(listed)]
    gone = True
    with con:
        con.execute("UPDATE lists SET snapshot = 'snap0' WHERE key = 'spotify:playlist:BBB222'")  # changed: read
    message = lists.fetch_spotify(run)
    assert message == f"2 playlists, 0 changed, failed: Renamed: {spotify.GONE}" and embeds == ["BBB222"]
    assert [r[0] for r in con.execute(listed)] == before  # the last listing stays
    FakeSpotify.calls = []
    assert lists.fetch_spotify(run) == "2 playlists, 0 changed, 1 gone from Spotify"
    assert embeds == ["BBB222"] and "playlist BBB222" not in FakeSpotify.calls
    an_hour_ago = (datetime.datetime.now() - lists.GONE_AGAIN).isoformat(timespec="seconds")
    with con:
        db.set_meta(con, "gone:spotify:playlist:BBB222", an_hour_ago)
    assert lists.fetch_spotify(run).endswith(f"failed: Renamed: {spotify.GONE}") and len(embeds) == 2
    with con:
        db.set_meta(con, "gone:spotify:playlist:BBB222", an_hour_ago)
    gone = False
    assert lists.fetch_spotify(run) == "3 playlists, 1 changed" and not db.get_meta(con, "gone:spotify:playlist:BBB222")
    con.close()


def test_a_lists_songs_keep_when_they_came(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Songs keep their added time (UTC); a new like is read alone, a list with an untimed song in full."""
    timed = [{**s, "added": f"2026-0{n + 1}-01T10:00:00Z"} for n, s in enumerate(FakeSpotify.liked)]
    monkeypatch.setattr(FakeSpotify, "liked", timed)
    lists.fetch_spotify(run)
    con = run.connect()
    sql = "SELECT song_key, added FROM list_songs WHERE list_key = 'spotify:likes:1' ORDER BY position"
    times = [(f"spotify:{sid}", f"2026-0{n}-01T10:00:00Z") for n, sid in enumerate(("s1", "s9", "s3"), 1)]
    assert [tuple(r) for r in con.execute(sql)] == times
    newest = {**song("s10", "Artist N", "Newest Song"), "added": "2026-10-21T12:00:00+02:00"}
    monkeypatch.setattr(FakeSpotify, "liked", [newest, *timed])
    FakeSpotify.calls = []
    lists.fetch_spotify(run)
    assert "liked since" in FakeSpotify.calls and "items None" not in FakeSpotify.calls
    assert [tuple(r) for r in con.execute(sql)] == [("spotify:s10", "2026-10-21T10:00:00Z"), *times]
    with con:
        con.execute("UPDATE list_songs SET added = NULL WHERE song_key = 'spotify:s3'")
    monkeypatch.setattr(FakeSpotify, "liked", [{**song("s11", "Artist O", "Song O"), "added": None}, newest, *timed])
    FakeSpotify.calls = []
    lists.fetch_spotify(run)
    assert "items None" in FakeSpotify.calls  # all read again, for s3's time
    rows = [tuple(r) for r in con.execute(sql)]
    assert rows[0][1] > "2026-10-21T10:00:00Z" and rows[1:] == [("spotify:s10", "2026-10-21T10:00:00Z"), *times]
    con.close()


def test_times_in_utc() -> None:
    assert lists._utc("2026-10-21T10:44:34Z") == lists._utc("2026-10-21T12:44:34+02:00") == "2026-10-21T10:44:34Z"
    assert lists._utc("1970-01-01T00:00:00Z") is None and lists._utc(None) is None and lists._utc("x") is None


def test_a_wish_is_timed_when_it_was_made(run: Run) -> None:
    con = run.connect()
    lists.store_wished(con, 1, [("discover:w1", {"artist": "A", "title": "T", "liked": "2026-10-01T12:00:00+00:00"})])
    sql = "SELECT added FROM list_songs WHERE list_key = 'discover:wished:1'"
    assert con.execute(sql).fetchone()[0] == "2026-10-01T12:00:00Z"
    con.close()


def test_an_artist_in_another_script_gets_its_english_name(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-Latin artist's English name is asked once per artist ("" if none), never for Latin names, and
    again after a rename."""
    soken, other, more = (
        song("k1", "祖堅 正慶", "Dynamis"),
        song("k2", "川子", "Song K"),
        song("k3", "祖堅 正慶", "Endwalker"),
    )
    monkeypatch.setattr(FakeSpotify, "liked", [*FakeSpotify.liked[:2], soken, other, more])
    monkeypatch.setattr(FakeSpotify, "english", {"k1": "Masayoshi Soken"})
    lists.fetch_spotify(run)
    con = run.connect()
    aliases = dict(con.execute("SELECT key, artist_alias FROM songs WHERE key LIKE 'spotify:%'").fetchall())
    assert [aliases[k] for k in ("spotify:k1", "spotify:k3", "spotify:k2", "spotify:s9")] == [
        "Masayoshi Soken",
        "Masayoshi Soken",
        "",
        None,
    ]
    asked = [c for c in FakeSpotify.calls if c.startswith("track")]
    assert sorted(asked) == ["track k1 en", "track k2 en"]
    with con:
        lists.store_song(con, "spotify:k1", "spotify", artist="Masayoshi Soken", title="Dynamis")
        lists.store_song(con, "spotify:k2", "spotify", artist="川子", title="Song K")
    assert con.execute("SELECT artist_alias FROM songs WHERE key = 'spotify:k1'").fetchone()[0] is None  # renamed
    assert con.execute("SELECT artist_alias FROM songs WHERE key = 'spotify:k2'").fetchone()[0] == ""  # the same
    con.close()


def test_a_name_spotify_blanks_is_kept_or_asked_in_english(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """An artist Spotify names "." gets the English name, kept when a later read gives "." again."""
    timati = {**song("t1", ".", "Groove On"), "artists": [".", "Snoop Dogg"]}
    monkeypatch.setattr(FakeSpotify, "liked", [*FakeSpotify.liked[:2], timati])
    monkeypatch.setattr(FakeSpotify, "english", {"t1": "Timati"})

    def track(self, tid: str, lang: str = "") -> dict:
        return {"artists": [{"name": "Timati" if lang == "en" else "."}, {"name": "Snoop Dogg"}]}

    monkeypatch.setattr(FakeSpotify, "track", track)
    lists.fetch_spotify(run)
    con = run.connect()
    row = con.execute("SELECT artist, artists FROM songs WHERE key = 'spotify:t1'").fetchone()
    assert (row[0], json.loads(row[1])) == ("Timati", ["Timati", "Snoop Dogg"])
    with con:
        lists.store_song(
            con, "spotify:t1", "spotify", artist=".", artists=json.dumps([".", "Snoop Dogg"]), title="Groove On"
        )
    assert con.execute("SELECT artist FROM songs WHERE key = 'spotify:t1'").fetchone()[0] == "Timati"
    con.close()


def test_empty_listing_keeps_the_last(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    lists.fetch_spotify(run)
    monkeypatch.setattr(FakeSpotify, "liked", [])  # e.g. a playlist Spotify no longer hands out
    assert "failed: spotify:likes:1: no songs listed" in lists.fetch_spotify(run)
    con = run.connect()
    n = con.execute("SELECT count(*) FROM list_songs WHERE list_key = 'spotify:likes:1'").fetchone()[0]
    assert n == 3
    con.close()


def test_playlists(run: Run) -> None:
    lists.fetch_spotify(run)
    folder = run.paths.playlists
    folder.mkdir()
    (folder / "spotify-GONE.m3u").write_text("#EXTM3U\n")  # looks like ours, but Echolot did not write it
    con = run.connect()
    playlists.write(con, folder)
    mine = folder / "owner"  # the owner's folder
    likes = (mine / "Spotify Liked Songs.m3u").read_text().splitlines()
    assert likes == ["#EXTM3U", "#PLAYLIST:Spotify Likes", "../../tracks/Artist A/Artist A - First Song.mp3"]
    assert not (mine / "spotify-BBB222.m3u").exists()  # playlist: false
    # unfollowed: its file goes, a file Echolot did not write stays
    from echolot.settings import sources

    sources.remove_list(con, 1, "spotify:playlist:AAA111")
    sources.sync_table(con)
    assert (mine / "spotify-AAA111.m3u").exists()
    playlists.write(con, folder)
    assert not (mine / "spotify-AAA111.m3u").exists() and (folder / "spotify-GONE.m3u").exists()
    # no list at all: nothing deleted
    for s in sources.lists(con):
        if s.name in sources.LIKES:
            sources.set_likes(con, 1, s.service, False)
        else:
            sources.remove_list(con, 1, s.key)
    sources.sync_table(con)
    playlists.write(con, folder)
    assert (mine / "Spotify Liked Songs.m3u").exists()
    con.close()


def test_the_files_of_every_services_lists_are_ours() -> None:
    """An unfollowed list's playlist file and cover go, whichever service the list is on (playlists.OURS)."""
    followed = ("youtube-PLa_b-C1.m3u", "deezer-908622995.jpg", "artist-7243602.m3u", "artist-7243602.jpg")
    for name in (*followed, "YouTube Likes.m3u", "SoundCloud Likes.m3u"):
        assert playlists.OURS.match(name), name
    assert not playlists.OURS.match("My own.m3u")


def test_a_cover_of_echolots_own_is_copied(run: Run) -> None:
    """A cover Echolot ships (/static/..., as the SoundCloud likes') comes from its folder, not the web."""
    lists.fetch_spotify(run)
    con = run.connect()
    with con:
        con.execute("UPDATE lists SET cover_url = ? WHERE key = 'spotify:likes:1'", (sc_api.LIKES_IMAGE,))
    folder = run.paths.playlists
    folder.mkdir()
    playlists.write(con, folder)
    con.close()
    shipped = (playlists.STATIC / "soundcloud-likes.png").read_bytes()
    assert shipped.startswith(b"\x89PNG") and (folder / "owner" / "Spotify Liked Songs.png").read_bytes() == shipped


class FakeYtDlp:
    asked: ClassVar[list[str]] = []  # meta() calls
    fetched: ClassVar[list[str]] = []  # the tracks download() was given

    def __init__(self, private: Path, token: str | None = None) -> None:
        pass

    def listing(self, url: str, stop, empty: bool = False) -> tuple:
        if url.endswith("/likes"):  # 1001 by API address, as a set lists all but its first tracks
            tracks = [("1001", "https://api-v2.soundcloud.com/tracks/1001"), ("2002", "https://sc/2002")]
            return [*tracks, ("3003", "https://sc/3003")], {}
        return [("2002", "https://sc/2002")], {"title": "Trance", "thumbnails": [{"url": "https://i/x-large.jpg"}]}

    def download(self, tracks: list, folder: Path, stop, longest: float | None = None) -> list[dict]:
        out = []
        FakeYtDlp.fetched += [tid for tid, _ in tracks]
        for tid, _ in tracks:
            if tid == "2002":
                path = folder / "2002.wav"
                folder.mkdir(parents=True, exist_ok=True)
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(1), w.setsampwidth(1), w.setframerate(100)
                    w.writeframes(b"\x80" * 100 * 250)
                out.append({"id": "2002", "uploader": "someone", "artist": "NA", "title": "DJ Nobody - Night Drive",
                            "duration": "250.0", "path": str(path)})  # fmt: skip
        return out

    def meta(self, url: str, stop) -> dict:
        FakeYtDlp.asked.append(url)
        page = "https://soundcloud.com/uploader/" + url.rsplit("/", 1)[-1]
        locked = {"formats": [], "uploader": "Label", "title": "Big Label - Locked Two", "duration": 222}
        return {**locked, "webpage_url": page}


def test_soundcloud(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    message = soundcloud.run(run)
    assert message == "2 playlists, 2 changed; 1 new songs"
    con = run.connect()
    new = con.execute("SELECT artist, title, archived, stem FROM songs WHERE key = 'soundcloud:2002'").fetchone()
    assert tuple(new) == ("DJ Nobody", "Night Drive", 1, "DJ Nobody/DJ Nobody - Night Drive")
    locked = con.execute("SELECT artist, unavailable FROM songs WHERE key = 'soundcloud:3003'").fetchone()
    assert tuple(locked) == ("Big Label", "not downloadable from SoundCloud")  # left to the fallback
    order = [r[0] for r in con.execute("SELECT song_key FROM list_songs WHERE list_key = 'soundcloud:someone/likes' "
                                       "ORDER BY position")]  # fmt: skip
    assert order == ["soundcloud:1001", "soundcloud:2002", "soundcloud:3003"]
    old = con.execute("SELECT url FROM songs WHERE key = 'soundcloud:1001'").fetchone()[0]
    assert old == "https://soundcloud.com/uploader/1001"  # the page of a song downloaded before, asked for once
    assert (
        con.execute("SELECT cover_url FROM lists WHERE key = 'soundcloud:someone/sets/trance'").fetchone()[0]
        == "https://i/x-t500x500.jpg"
    )
    likes = con.execute("SELECT cover_url FROM lists WHERE key = 'soundcloud:someone/likes'").fetchone()[0]
    assert likes == sc_api.LIKES_IMAGE  # (SoundCloud has no likes cover)
    con.close()
    library(run)
    assert soundcloud.run(run) == "2 playlists, 2 changed; 0 new songs"  # nothing downloaded twice
    library(run)
    asked = len(FakeYtDlp.asked)  # the pages of the songs stored in the first run
    soundcloud.run(run)
    assert len(FakeYtDlp.asked) == asked  # no page asked for twice
    con = run.connect()  # a download that left the library is fetched again
    (run.paths.tracks / con.execute("SELECT file FROM songs WHERE key = 'soundcloud:2002'").fetchone()[0]).unlink()
    con.close()
    library(run)
    assert soundcloud.run(run) == "2 playlists, 2 changed; 1 new songs"


def test_an_empty_soundcloud_set_is_read_at_once(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """SoundCloud answers a burst with an empty page too, so an empty one is asked again after a wait. A set the
    account's library counts 0 songs in is empty: no wait, stored, and not read again until it changes."""
    asked: list[str] = []

    class Page:
        returncode, stderr = 0, ""
        stdout = '{"title": "Trance", "entries": []}'

    class Stop(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            pytest.fail("waited for a set that is empty")

    monkeypatch.setattr(ytdlp.YtDlp, "run", lambda self, args, *a, **k: asked.append(args[-1]) or Page())
    monkeypatch.setattr(soundcloud, "_sc_token", lambda con, vault, key: "token")
    trance = "https://soundcloud.com/someone/sets/trance"
    likes = "https://soundcloud.com/someone/likes"
    monkeypatch.setattr(sc_api, "states", lambda token: {trance: "0:2026-12-23", likes: "0:None:"})
    monkeypatch.setattr(sc_api, "liked", lambda token, page: {})
    run.stop = Stop()
    assert soundcloud.run(run) == "2 playlists, 2 changed; 0 new songs" and len(asked) == 2
    assert soundcloud.run(run) == "2 playlists, 0 changed" and len(asked) == 2


def test_soundcloud_starts_the_next_jobs_only_for_work(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run that read lists starts upkeep, a song SoundCloud hands out to nobody the search, a song without a look
    at Bandcamp that job. A run that found nothing new, only followed artists' uploads as before, starts nothing."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    soundcloud.run(run)
    assert run.after == {"library", "bandcamp", "fallback"}
    run.after.clear()
    library(run)
    con = run.connect()
    with con:
        for table in ("bandcamp", "free_links"):
            con.execute(f"INSERT INTO {table} (song_key, url, checked) SELECT key, '', '' FROM songs")
        con.execute(
            "INSERT INTO attempts (song_key, tries, last_fallback) VALUES ('soundcloud:3003', 0, ?)", (time.time(),)
        )
    con.close()
    monkeypatch.setattr(soundcloud, "_sc_changed", lambda *a: False)
    monkeypatch.setattr(soundcloud, "ARTIST_UPLOADS", "SELECT '2002', 'https://soundcloud.com/a/2002'")
    assert soundcloud.run(run) == "2 playlists, 0 changed; 0 new songs" and run.after == set()


def test_one_bad_soundcloud_download_stops_nothing(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A download that fails to file (any error) is skipped: the lists are still stored, so the next run
    doesn't read them again and fail on the same file."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))

    def broken(*a, **k):
        raise OSError("disk trouble")

    monkeypatch.setattr(soundcloud, "_file_sc", broken)
    assert soundcloud.run(run) == "2 playlists, 2 changed; 0 new songs"
    con = run.connect()
    assert con.execute("SELECT count(*) FROM list_songs WHERE list_key = 'soundcloud:someone/likes'").fetchone()[0] == 3
    con.close()


def test_an_artist_unfollowed_during_the_run_downloads_nothing(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Their uploads are read before the lists are, whose reading takes minutes: no list has them any more."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(soundcloud, "_sc_changed", lambda *a: False)
    monkeypatch.setattr(soundcloud, "ARTIST_UPLOADS", "SELECT '2002', 'https://soundcloud.com/a/2002'")
    monkeypatch.setattr(FakeYtDlp, "fetched", [])
    assert soundcloud.run(run) == "2 playlists, 0 changed; 0 new songs" and FakeYtDlp.fetched == []


def test_an_upload_that_gives_no_file_is_tried_hourly(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A followed artist's upload whose download is no usable audio: not downloaded again at every run (each makes a
    running fallback give way), but hourly, as a playlist's song is."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(soundcloud, "_sc_changed", lambda *a: False)
    monkeypatch.setattr(soundcloud, "ARTIST_UPLOADS", "SELECT '2002', 'https://soundcloud.com/a/2002'")
    monkeypatch.setattr(soundcloud, "ARTIST_LISTS", "SELECT 'soundcloud:2002', 'artist:1'")
    monkeypatch.setattr(FakeYtDlp, "fetched", [])
    monkeypatch.setattr(FakeYtDlp, "meta", lambda self, url, stop: {"formats": [{}], "duration": 250})

    def rejected(p: Path, keep_hires: bool = False) -> None:
        raise audio.Rejected("codec 'none' in a .m4a file")

    monkeypatch.setattr(audio, "prepare", rejected)
    for _ in range(3):
        assert soundcloud.run(run).startswith("2 playlists, 0 changed")
    assert FakeYtDlp.fetched == ["2002"]
    soundcloud.NO_FILE["2002"] -= 3600
    soundcloud.run(run)
    assert FakeYtDlp.fetched == ["2002", "2002"]


def test_soundcloud_likes_keep_when_they_were_liked(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Like times come from SoundCloud's API, asked while a like is untimed; a set's songs get first-seen time."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    monkeypatch.setattr(sc_api, "any_token", lambda con, vault: "token")
    asked = []

    def liked(token: str, page: str) -> dict[str, str]:
        asked.append(page)
        return {"1001": "2026-01-02T03:04:05Z", "2002": "2025-05-05T05:05:05Z"}

    monkeypatch.setattr(sc_api, "liked", liked)
    soundcloud.run(run)
    con = run.connect()
    added = {(r[0], r[1]): r[2] for r in con.execute("SELECT list_key, song_key, added FROM list_songs")}
    likes, trance = "soundcloud:someone/likes", "soundcloud:someone/sets/trance"
    assert added[likes, "soundcloud:1001"] == "2026-01-02T03:04:05Z" and asked == [
        "https://soundcloud.com/someone/likes"
    ]
    assert added[likes, "soundcloud:2002"] == "2025-05-05T05:05:05Z"
    assert added[likes, "soundcloud:3003"] > "2026-10" and added[trance, "soundcloud:2002"] > "2026-10"
    con.close()
    soundcloud.run(run)
    assert len(asked) == 1  # all timed


def test_a_soundcloud_song_the_library_has_by_its_page_is_not_downloaded(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library file whose source tag is exactly the track's page is linked, not downloaded."""
    from mutagen.flac import FLAC

    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(FakeYtDlp, "fetched", [])
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    copy = run.paths.tracks / "DJ Nobody" / "DJ Nobody - Night Drive.flac"
    copy.parent.mkdir(parents=True)
    copy.write_bytes((Path(__file__).parent / "fixtures" / "audio" / "silence.flac").read_bytes())
    tags = FLAC(copy)
    tags.update({"artist": "DJ Nobody", "title": "Night Drive", "source": "https://sc/2002/"})
    tags.save()
    second = run.paths.tracks / "Uploader" / "Uploader - Set Track.flac"  # a set lists it by API address
    second.parent.mkdir(parents=True, exist_ok=True)
    second.write_bytes(copy.read_bytes())
    tags = FLAC(second)
    tags.update({"artist": "Uploader", "title": "Set Track", "source": "https://soundcloud.com/uploader/4004"})
    tags.save()
    listing = FakeYtDlp.listing

    def with_set_track(self, url: str, stop, empty: bool = False) -> tuple:
        tracks, info = listing(self, url, stop)
        return [*tracks, ("4004", "https://api-v2.soundcloud.com/tracks/4004")], info

    monkeypatch.setattr(FakeYtDlp, "listing", with_set_track)
    library(run)
    message = soundcloud.run(run)
    assert message.endswith("; 0 new songs, 2 linked to the library's file of their page")
    assert "2002" not in FakeYtDlp.fetched and "4004" not in FakeYtDlp.fetched
    library(run)
    con = run.connect()
    song = con.execute("SELECT artist, title, file, archived FROM songs WHERE key = 'soundcloud:2002'").fetchone()
    con.close()
    assert tuple(song) == ("DJ Nobody", "Night Drive", "DJ Nobody/DJ Nobody - Night Drive.flac", 1)
    assert soundcloud.run(run).endswith("; 0 new songs")  # known now: nothing linked or downloaded again


def test_the_pages_in_the_files_tags_are_read_once(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Source tags are cached in files.pages (reading all took minutes); only a changed file is read again."""
    from mutagen.flac import FLAC

    copy = run.paths.tracks / "DJ Nobody" / "DJ Nobody - Night Drive.flac"
    copy.parent.mkdir(parents=True)
    copy.write_bytes((Path(__file__).parent / "fixtures" / "audio" / "silence.flac").read_bytes())
    tags = FLAC(copy)
    tags.update({"source": "https://soundcloud.com/dj-nobody/night-drive"})
    tags.save()
    library(run)
    read = []
    real = soundcloud.tagging.read
    monkeypatch.setattr(soundcloud.tagging, "read", lambda path: read.append(path.name) or real(path))
    con = run.connect()
    try:
        first = soundcloud._file_pages(con, run.paths.tracks)
        assert first["DJ Nobody/DJ Nobody - Night Drive.flac"] == [
            soundcloud._page_key("https://soundcloud.com/dj-nobody/night-drive")
        ]
        assert read.count("DJ Nobody - Night Drive.flac") == 1
        read.clear()
        assert soundcloud._file_pages(con, run.paths.tracks) == first and not read  # kept: nothing read again
        tags = FLAC(copy)
        tags["source"] = "https://soundcloud.com/dj-nobody/night-drive-2"
        tags.save()
        os.utime(copy, (time.time() + 5, time.time() + 5))
        changed = soundcloud._file_pages(con, run.paths.tracks)  # changed since the scan: read, not kept
        assert read == ["DJ Nobody - Night Drive.flac"] and changed != first
        library(run)  # the scan notes the change: read once more, then kept
        read.clear()
        soundcloud._file_pages(con, run.paths.tracks)
        soundcloud._file_pages(con, run.paths.tracks)
        assert read == ["DJ Nobody - Night Drive.flac"]
    finally:
        con.close()


def library(run: Run) -> None:
    """Rescan, as the library job does after each SoundCloud run."""
    con = run.connect()
    catalog.refresh(con, run.paths.tracks)
    con.close()


def test_a_soundcloud_title_naming_a_known_artist_is_turned_round(run: Run) -> None:
    """'Song - Artist' by a third uploader: the side that is a known Spotify artist is the artist."""
    con = run.connect()
    assert track_names(con, "user-1", "NA", "First Song (Hardstyle) - Artist A") == (
        "Artist A",
        "First Song (Hardstyle)",
    )
    assert track_names(con, "user-1", "NA", "Artist A - First Song") == ("Artist A", "First Song")
    assert track_names(con, "someone", "NA", "DJ Nobody - Night Drive") == ("DJ Nobody", "Night Drive")
    con.close()


@pytest.mark.parametrize(
    ("uploader", "title", "names"),
    [  # titles of the library's SoundCloud songs
        ("Ephy Pinkman", "everything falls apart :(", ("Ephy Pinkman", "everything falls apart :(")),
        ("Ephy Pinkman", "our safe castle <3", ("Ephy Pinkman", "our safe castle <3")),
        (
            "EPHY PINKMAN",
            "Tokyo Ghoul: Unravel (Ephy Pinkman Edit)",
            ("EPHY PINKMAN", "Tokyo Ghoul: Unravel (Ephy Pinkman Edit)"),
        ),
        ("Subsonic Shadows", 'The Unwritten "Rework"', ("Subsonic Shadows", 'The Unwritten "Rework"')),
        (
            "DJ AG",
            "STAR WARS - THE FORCE THEME / BINARY SUNSET (DJ AG REMIX)",
            ("STAR WARS", "THE FORCE THEME / BINARY SUNSET (DJ AG REMIX)"),
        ),
        ("Katana Cologne", "Premiere: LUKA - Drivin' Me Insane [KTA022]", ("LUKA", "Drivin' Me Insane")),
        ("BCCO", "BCCO Premiere: Funk Tribu X ANDATA - New Wave", ("Funk Tribu", "New Wave")),
        (
            "Techgnosis",
            "PREMIERE: Phoïbos - Slippery Lines (Original Mix)",
            ("Phoïbos", "Slippery Lines (Original Mix)"),
        ),
        ("Kø:lab", "Kø:lab X Funk Tribu - Phonkalicious (HNTR Mashup)", ("Kø:lab", "Phonkalicious (HNTR Mashup)")),
        ("KI/KI", "KI/KI - What's a Girl to Do (KI/KI Remix)", ("KI/KI", "What's a Girl to Do (KI/KI Remix)")),
        ("A", "A / B - Song", ("A", "Song")),
        (
            "SUNSHINE LIVE",
            "Day 2 | Mix Mission 2023 | PRADA2000",
            ("SUNSHINE LIVE", "Day 2 | Mix Mission 2023 | PRADA2000"),
        ),
        ("Someone", "Night Drive | Free Download", ("Someone", "Night Drive")),
    ],
)
def test_a_soundcloud_title_keeps_its_characters(run: Run, uploader: str, title: str, names: tuple) -> None:
    """Names as written (file names are made safe when the file is filed); a channel's "Premiere:" is no artist."""
    con = run.connect()
    assert track_names(con, uploader, "NA", title) == names
    con.close()


def test_a_soundcloud_download_the_library_has_is_linked(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """A download that sounds the same as a library file (other artist name) is linked to it, not filed."""
    monkeypatch.setattr(ytdlp, "YtDlp", FakeYtDlp)
    monkeypatch.setattr(audio, "prepare", lambda p, keep_hires=False: audio.Prepared(p, False, None))
    monkeypatch.setattr("echolot.library.arrivals.pictures", lambda *a, **k: None)
    monkeypatch.setattr("echolot.library.identity.same_master", lambda a, b: 0.995)
    there = run.paths.tracks / "Night Rider" / "Night Rider - Night Drive (Original Mix).wav"
    there.parent.mkdir(parents=True)
    with wave.open(str(there), "wb") as w:
        w.setnchannels(1), w.setsampwidth(1), w.setframerate(100)
        w.writeframes(b"\x80" * 100 * 251)
    library(run)
    assert soundcloud.run(run) == "2 playlists, 2 changed; 0 new songs"
    library(run)
    con = run.connect()
    assert con.execute("SELECT file FROM songs WHERE key = 'soundcloud:2002'").fetchone()[0] == (
        "Night Rider/Night Rider - Night Drive (Original Mix).wav"
    )
    assert not (run.paths.tracks / "DJ Nobody").exists()
    con.close()


def test_a_soundcloud_list_is_read_when_it_changed_or_hourly(run: Run) -> None:
    from datetime import datetime, timedelta

    from echolot.settings import sources

    con = run.connect()
    likes = next(s for s in sources.lists(con) if s.key == "soundcloud:someone/likes")
    states = {likes.url: "218:2026-10-01T20:32:39Z:42"}
    assert soundcloud._sc_changed(con, likes, states)  # never read with this state
    recently = (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds")
    with con:
        con.execute(
            "UPDATE lists SET snapshot = ?, fetched = 1, fetched_at = ? WHERE key = ?",
            (states[likes.url], recently, likes.key),
        )
    assert not soundcloud._sc_changed(con, likes, states)  # unchanged, read 10 min ago
    assert soundcloud._sc_changed(con, likes, {likes.url: "219:2026-10-02T09:00:00Z:43"})  # a new like
    assert soundcloud._sc_changed(con, likes, {})  # the state could not be asked (no token)
    assert not soundcloud._sc_changed(con, likes, {}, refused=True)  # the token refused: waits for the hour
    with con:
        con.execute(
            "UPDATE lists SET fetched_at = ? WHERE key = ?",
            ((datetime.now() - timedelta(hours=2)).isoformat(), likes.key),
        )
    assert soundcloud._sc_changed(con, likes, states)  # read again at least hourly
    assert soundcloud._sc_changed(con, likes, {}, refused=True)
    con.close()


def test_each_users_playlists(run: Run) -> None:
    """One file per following user's folder; old top-level files go (remembered for Navidrome), foreign
    files stay."""
    from echolot import db
    from echolot.settings import auth, sources

    lists.fetch_spotify(run)
    folder = run.paths.playlists
    folder.mkdir()
    con = run.connect()
    for old in ("Spotify Liked Songs.m3u", "spotify-AAA111.m3u", "spotify-AAA111.jpg"):  # before: one folder
        (folder / old).write_text("old")
    (folder / "My own.m3u").write_text("#EXTM3U\n")
    with con:
        db.set_meta(con, "playlist_files", '["Spotify Liked Songs.m3u", "spotify-AAA111.m3u", "spotify-AAA111.jpg"]')
    timon = auth.logged_in(con, "timon", "nd-timon", False).id
    sources.add_list(con, timon, "https://open.spotify.com/playlist/AAA111")
    sources.sync_table(con)
    playlists.write(con, folder)
    ours, theirs = (folder / "owner" / "spotify-AAA111.m3u", folder / "timon" / "spotify-AAA111.m3u")
    assert ours.read_text() == theirs.read_text()
    assert not (folder / "Spotify Liked Songs.m3u").exists() and not (folder / "spotify-AAA111.jpg").exists()
    assert (folder / "My own.m3u").exists()
    gone = db.get_meta(con, "playlists_gone")
    assert gone == '["Spotify Liked Songs.m3u", "spotify-AAA111.m3u"]'
    con.close()


def test_navidrome_gets_each_playlist_to_its_user(run: Run) -> None:
    """Imported playlists go to their user and get renamed and commented; a removed file's playlist is
    deleted; ones made in Navidrome or not Echolot's are never touched."""
    from echolot import db

    lists.fetch_spotify(run)
    folder = run.paths.playlists
    con = run.connect()
    playlists.write(con, folder)
    with con:
        db.set_meta(con, "playlists_gone", '["Spotify Liked Songs.m3u"]')  # moved into the owner's folder
    written = json.loads(db.get_meta(con, "playlist_files"))
    listed = ("owner/Spotify Liked Songs.m3u", "owner/spotify-AAA111.m3u")
    others = [r for r in written if r.endswith(".m3u") and r not in listed]
    titles = {rel: row["title"] for rel, (row, _) in playlists._files(con).items()}

    class Navidrome:
        calls: ClassVar[list[tuple]] = []
        comments: ClassVar[dict[str, str]] = {}

        def playlists(self) -> list[dict]:
            p, likes = "/music/playlists/", "Spotify Liked Songs.m3u"
            imported = [
                {"id": f"i{n}", "path": p + r, "ownerId": "nd-owner", "name": titles[r]} for n, r in enumerate(others)
            ]
            return [
                {"id": "a", "path": p + "owner/" + likes, "ownerId": "nd-admin", "name": "Spotify Likes"},
                {"id": "b", "path": p + "owner/spotify-AAA111.m3u", "ownerId": "nd-owner", "name": "Old name"},
                {"id": "c", "path": p + "Spotify Liked Songs.m3u", "ownerId": "nd-owner"},  # the old file's
                {"id": "d", "path": "", "ownerId": "nd-admin"},  # made in Navidrome
                {"id": "e", "path": "/music/tracks/x/spotify-AAA111.m3u", "ownerId": "nd-admin"},  # not Echolot's
                *imported,  # the owner's other playlists, theirs already
            ]

        def update_playlist(self, pid: str, fields: dict) -> None:
            if "ownerId" in fields:
                Navidrome.calls.append(("owner", pid, fields["ownerId"]))
            if "comment" in fields:
                Navidrome.comments[pid] = fields["comment"]
            if "name" in fields:
                Navidrome.calls.append(("name", pid, fields["name"]))

        def delete_playlist(self, pid: str) -> None:
            Navidrome.calls.append(("delete", pid))

    message = playlists.sync_owners(con, Navidrome(), folder)
    # a: new, the admin's; b: theirs already, renamed in Spotify (Navidrome keeps a file's first name)
    assert Navidrome.calls == [("owner", "a", "nd-owner"), ("name", "b", "Name AAA111"), ("delete", "c")]
    n = len(Navidrome.comments)
    assert message == (
        f"1 playlists given to their users, {n} playlist comments set, 1 playlists renamed, 1 old playlists deleted"
    )
    # the comment replaces Navidrome's "Auto-imported from '<file>'"
    liked = con.execute("SELECT COUNT(*) FROM list_songs WHERE list_key LIKE 'spotify:likes%'").fetchone()[0]
    found = len((folder / "owner/Spotify Liked Songs.m3u").read_text().splitlines()) - 2
    assert liked - found == 2
    assert Navidrome.comments["a"] == "Spotify likes · owner · 2 songs missing"
    assert Navidrome.comments["b"].startswith("Spotify playlist · ")
    assert Navidrome.comments["b"].endswith(" · https://open.spotify.com/playlist/AAA111")
    assert db.get_meta(con, "playlists_gone") == "[]"
    con.close()


def test_old_playlists_stay_until_the_new_ones_are_imported(run: Run) -> None:
    """Old playlists are deleted only once Navidrome has imported the moved files."""
    from echolot import db

    lists.fetch_spotify(run)
    folder = run.paths.playlists
    con = run.connect()
    playlists.write(con, folder)
    with con:
        db.set_meta(con, "playlists_gone", '["Spotify Liked Songs.m3u"]')
    deleted, scans = [], []

    class Navidrome:  # the new files not imported yet: only the old playlist
        def playlists(self) -> list[dict]:
            return [{"id": "c", "path": "/music/playlists/Spotify Liked Songs.m3u", "ownerId": "nd-owner"}]

        def delete_playlist(self, pid: str) -> None:
            deleted.append(pid)

        def scan(self) -> None:
            scans.append(1)

    assert "not in Navidrome yet: asked it to scan" in playlists.sync_owners(con, Navidrome(), folder)
    assert deleted == [] and scans == [1]  # its watcher can miss a file: Navidrome is asked to look
    assert db.get_meta(con, "playlists_gone") == '["Spotify Liked Songs.m3u"]'  # still to do
    con.close()


def test_playlist_comments() -> None:
    def row(key: str, service: str, url: str | None, creator: str | None = None) -> dict:
        return {"key": key, "service": service, "url": url, "creator": creator}

    sc = "https://soundcloud.com/dj/likes"
    assert (
        playlists.comment(row("soundcloud:dj/likes", "soundcloud", sc), missing=1)
        == f"SoundCloud likes · dj · 1 song missing · {sc}"
    )
    assert playlists.comment(row("spotify:playlist:X", "spotify", "https://open.spotify.com/playlist/X", "Phil")) == (
        "Spotify playlist · Phil · https://open.spotify.com/playlist/X"
    )


def test_a_lists_name_on_the_jobs_line(settings) -> None:
    """The jobs line names a list by its stored title, else its URL."""
    from echolot.jobs.lists import name_of
    from echolot.settings.sources import Source

    con = db.connect(settings.db_path)
    try:
        with con:
            con.execute("UPDATE lists SET title = 'Techno Bunker' WHERE key = 'spotify:playlist:AAA111'")
        s = Source("spotify:playlist:AAA111", "x", "spotify", "https://open.spotify.com/playlist/AAA111", None, True)
        assert name_of(con, s) == "Techno Bunker"
        assert (
            name_of(con, Source("spotify:playlist:none", "x", "spotify", "https://x/none", None, True))
            == "https://x/none"
        )
    finally:
        con.close()


def test_a_login_that_fails_is_named_in_the_message(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not read because the login was refused is not "nobody is connected"."""

    def refused(self) -> dict:
        raise spotify.SpotifyError("Spotify refused: Refresh token revoked")

    monkeypatch.setattr(FakeSpotify, "me", refused)
    message = lists.fetch_spotify(run)
    assert message.endswith("1 not read (Spotify refused: Refresh token revoked)")  # (the likes: only by their owner)


def test_soundcloud_says_that_a_token_was_refused(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(token: str) -> dict:
        raise sc_api.SoundCloudError("SoundCloud refused the token (expired or copied wrong).")

    monkeypatch.setattr(soundcloud, "_sc_token", lambda con, vault, key: "token")
    monkeypatch.setattr(sc_api, "states", refused)
    monkeypatch.setattr(soundcloud, "_sc_changed", lambda *a: False)
    said = "2 playlists, 0 changed. Not every change is known: SoundCloud refused the token (expired or copied wrong)."
    assert soundcloud.run(run) == said
