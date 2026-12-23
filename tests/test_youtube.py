"""YouTube playlists as a source (jobs/youtube): links, reading a list (names from Spotify where it
has them, dead videos kept) and searching a YouTube song (its own video first)."""

import logging
import shutil
import threading
import time
from pathlib import Path

import pytest

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire
from echolot.jobs import youtube as job
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import catalog, spotify_links
from echolot.library.filing import Want
from echolot.library.titles import plain_title
from echolot.services import spotify, ytdlp
from echolot.services import youtube as youtube_api
from echolot.settings import sources
from echolot.settings.sources import ConfigError
from echolot.settings.vault import Vault

PID = "PLaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
URL = f"https://www.youtube.com/playlist?list={PID}"


def test_links() -> None:
    for link in (
        URL,
        f"https://www.youtube.com/watch?v=abc&list={PID}",
        f"https://music.youtube.com/playlist?list={PID}",
        f"https://youtu.be/abc?list={PID}",
    ):
        assert sources.parse_url(link) == ("youtube", URL)
    for link, why in (
        ("https://www.youtube.com/playlist?list=LL", "your liked videos"),
        ("https://music.youtube.com/playlist?list=LM", "That is your Liked Music. Sync it on the Sync page"),
        ("https://www.youtube.com/watch?v=abc&list=RDabc", "Mix"),
        ("https://www.youtube.com/watch?v=abc", "playlist link"),
    ):
        with pytest.raises(ConfigError, match=why):
            sources.parse_url(link)
    config = {"youtube": {"playlists": [{"url": URL, "title": "Mine", "playlist": False}]}}
    assert [(s.key, s.name, s.title, s.playlist) for s in sources.check(config)] == [
        (f"youtube:playlist:{PID}", f"youtube-{PID}", "Mine", False)
    ]
    likes = sources.check({"youtube": {"likes": {"title": "Loved"}}})  # (a user's Liked Music: theirs alone)
    assert [(s.key, s.name, s.title, s.url) for s in likes] == [
        ("youtube:likes", "YouTube Likes", "Loved", "https://music.youtube.com/playlist?list=LM")
    ]


SONG_A = {"id": "sA", "name": "Song A", "artists": [{"name": "Artist A"}], "duration_ms": 201000}
TUNE = {"id": "sT", "name": "Tune", "artists": [{"name": "Artist B"}], "duration_ms": 300500}
ON_SPOTIFY = {"track:Song A artist:Artist A": SONG_A, "Label 003 Artist B Tune": TUNE}  # search -> track


class FakeSpotify:
    """Spotify has Song A (by its names) and Tune (by the upload's words), each with its ISRC; Tune's track does
    not play here, another release of its ISRC does (by_isrc)."""

    def __init__(self, con, vault, user_id=None) -> None:
        pass

    def search(self, q: str, limit: int = 5) -> list[dict]:
        hit = ON_SPOTIFY.get(q)
        return [hit | {"album": {"name": "Album"}, "external_ids": {"isrc": f"ISRC-{hit['name']}"}}] if hit else []

    def get(self, url: str) -> dict:
        ids = url.split("ids=")[1].split("&")[0].split(",")
        by_id = {t["id"]: t | {"album": {"name": "Album"}} for t in ON_SPOTIFY.values()}
        return {"tracks": [by_id[i] | {"is_playable": i != "sT"} for i in ids]}

    def by_isrc(self, isrc: str, market: str) -> dict | None:
        found = {"id": "sT2", "name": "Tune", "artists": [{"name": "Artist B"}], "album": {"name": "Hits"}}
        return found | {"duration_ms": 300500, "external_ids": {"isrc": isrc}} if isrc.upper() == "ISRC-TUNE" else None


@pytest.fixture
def youtube(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> dict:
    """The list: `order` (yt-dlp, every video), `playing` (YouTube Music's songs), `asked` (state lookups)."""
    yt: dict = {"order": [], "playing": [], "asked": []}
    song = {
        "v1": {"id": "v1", "title": "Song A", "artists": ["Artist A"], "album": "", "length": 200, "kind": "atv"},
        "v2": {
            "id": "v2",
            "title": "Label 003 - Artist B - Tune (HQ)",
            "artists": ["Label"],
            "album": "",
            "length": 301,
            "kind": "ugc",
        },
        "v3": {"id": "v3", "title": "Other", "artists": ["Artist C"], "album": "", "length": 250, "kind": "omv"},
    }
    monkeypatch.setattr(spotify, "Spotify", FakeSpotify)
    monkeypatch.setattr(job.time, "sleep", lambda s: None)
    monkeypatch.setattr(ytdlp.YtDlp, "video_ids", lambda self, url, stop: list(yt["order"]))
    playlist = {"title": "Tunes", "image": "https://img/tunes"}
    monkeypatch.setattr(youtube_api, "playlist", lambda pid: playlist | {"songs": [song[v] for v in yt["playing"]]})
    monkeypatch.setattr(youtube_api, "state", lambda vid: yt["asked"].append(vid) or ("gone", "Video unavailable"))
    return yt


def read(settings: Settings) -> tuple[str, Run]:
    r = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return job.run(r), r


def test_a_youtube_list(settings: Settings, youtube: dict) -> None:
    con = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual").connect()
    sources.add_list(con, 1, URL)
    assert sources.as_config(con, 1)["youtube"] == {"playlists": [URL]}  # (the configuration file)
    youtube["order"], youtube["playing"] = ["v1", "v2", "v3", "v4"], ["v1", "v2", "v3"]  # v4: never seen playing
    message, run = read(settings)
    assert message == "1 playlist, 1 changed, 2 found on Spotify for recording; 3 new songs to search"
    assert "search_new" in run.after
    # the tracks that play them here, for Mitschnitt: Song A's as found, Tune's another release of its ISRC
    links = "SELECT song_key, track_id, how, checked IS NOT NULL FROM spotify_links ORDER BY song_key"
    assert [tuple(r) for r in con.execute(links)] == [
        ("youtube:v1", "sA", "names", 1),
        ("youtube:v2", "sT2", "names", 1),
    ]
    assert spotify_links.get(con, "youtube:v2")["album"] == "Hits"
    names = "SELECT key, artist, title, album, length, isrc, url FROM songs WHERE service = 'youtube' ORDER BY key"
    assert [tuple(r) for r in con.execute(names)] == [
        ("youtube:v1", "Artist A", "Song A", "Album", 201.0, "ISRC-Song A", "https://www.youtube.com/watch?v=v1"),
        ("youtube:v2", "Artist B", "Tune", "Album", 300.5, "ISRC-Tune", "https://www.youtube.com/watch?v=v2"),
        ("youtube:v3", "Artist C", "Other", "", 250.0, None, "https://www.youtube.com/watch?v=v3"),  # not on Spotify
    ]
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, (f"youtube:playlist:{PID}",))] == [
        "youtube:v1",
        "youtube:v2",
        "youtube:v3",
    ]
    assert con.execute("SELECT title, cover_url FROM lists WHERE service = 'youtube'").fetchone()[:] == (
        "Tunes",
        "https://img/tunes",
    )
    assert youtube["asked"] == [] and not con.execute("SELECT 1 FROM changes").fetchone()  # the first reading
    assert {r[0] for r in acquire._missing(con)} >= {"youtube:v1", "youtube:v2", "youtube:v3"}  # searched

    youtube["order"], youtube["playing"] = ["v1", "v2", "v4"], ["v1"]  # v2 deleted (it stays), v3 taken out
    assert read(settings)[0] == "1 playlist, 0 changed"  # a song gone: once the next read agrees
    assert [r[0] for r in con.execute(listed, (f"youtube:playlist:{PID}",))] == [f"youtube:v{n}" for n in (1, 2, 3)]
    assert read(settings)[0].startswith("1 playlist, 1 changed")
    assert [r[0] for r in con.execute(listed, (f"youtube:playlist:{PID}",))] == ["youtube:v1", "youtube:v2"]
    changes = "SELECT song_key, change, detail FROM changes ORDER BY id"
    assert [tuple(r) for r in con.execute(changes)] == [
        ("youtube:v3", "removed", None),
        ("youtube:v2", "gone", "Video unavailable"),
    ]
    assert youtube["asked"] == ["v2"]  # v4 has no names: nothing to tell
    assert read(settings)[0] == "1 playlist, 0 changed" and youtube["asked"] == ["v2"]  # known gone; none new
    con.close()


def test_a_youtube_song_is_searched_with_its_own_video_first(settings: Settings, monkeypatch) -> None:
    """Its own video is downloaded from the metadata asked for it (YouTube is not asked again), then the
    search's results without it."""
    info = {"title": "Artist A - Song A", "uploader": "Artist A", "duration": 201, "formats": [{}]}

    class Ydl:
        def __init__(self) -> None:
            self.fetched: list[str] = []
            self.infos: list[dict | None] = []

        def meta(self, url: str, stop) -> dict:
            return info

        def search(self, query: str, site: str, stop) -> list[dict]:
            other = {
                "url": "https://www.youtube.com/watch?v=x",
                "title": "Artist A - Song A",
                "uploader": "Fan",
                "duration": 201,
            }
            again = {
                "url": "https://www.youtube.com/watch?v=v1",
                "title": "Artist A - Song A",
                "uploader": "Artist A",
                "duration": 201,
            }
            return [other, again] if site == "youtube" else []

        def fetch(self, url: str, dest: Path, stop, info: dict | None = None) -> tuple[None, str]:
            self.fetched.append(url)
            self.infos.append(info)
            return None, "failed"

    run = Run(BY_NAME["fallback"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    run.stop = threading.Event()
    con = run.connect()
    want = Want("Artist A", "Song A", 201, "youtube:v1")
    listed = "https://www.youtube.com/watch?v=v1"
    ydl = Ydl()
    action, report = acquire._fallback_song(run, con, ydl, want, 1, True, listed)  # type: ignore[arg-type]
    con.close()
    assert action == "not found" and ydl.fetched[0] == listed and ydl.infos == [info, None]
    assert report["listed"] == ["Artist A - Song A", "download failed", "failed"]
    assert report["youtube"]["results"] == 1  # not its own video again, however the search writes it


def test_an_uploads_names() -> None:
    """Artists and title from a video's title, as uploaders write them."""
    cases = {
        ("Scantraxx", "Squaretraxx 003 - Frontliner & Ruthless - One Bananaz (HQ)"): (
            ["Frontliner", "Ruthless"],
            "One Bananaz",
        ),
        ("Hardstylealbums", "D-Block & S-Te-Fan - Supernova"): (["D-Block", "S-Te-Fan"], "Supernova"),
        ("Headhunterz", "WozNotWoz [Full - HD HQ]"): (["Headhunterz"], "WozNotWoz"),
        ("Dj Thera", "Degos & Re-Done - This Mind (THER-108) Official Video"): (["Degos", "Re-Done"], "This Mind"),
        ("Adaro", "Adaro ft MC Renegade - The House Of Wax (bootleg)"): (
            ["Adaro", "MC Renegade"],
            "The House Of Wax (bootleg)",
        ),
        ("Label", "Artist - Title - Extended Mix"): (["Artist"], "Title - Extended Mix"),
        ("Label", "Artist - Title | Label Records"): (["Artist"], "Title"),
        ("Channel", "Artist - Fire II : Dragon Return"): (["Artist"], "Fire II : Dragon Return"),
        ("Monstercat", "[Electro] - Rogue - Ultimatum [Monstercat Release]"): (["Rogue"], "Ultimatum"),
    }
    for (channel, title), names in cases.items():
        assert job._upload_names(channel, title) == names


def test_follow_a_youtube_list_by_its_link(settings: Settings, login, monkeypatch: pytest.MonkeyPatch) -> None:
    from echolot.web import create_app
    from echolot.web import sources as sources_page

    monkeypatch.setattr(sources_page, "_preview", lambda con, request, service, url: ("Tunes", None))
    app = create_app(settings)
    client = login(app)
    r = client.post(
        "/sources/add", data={"url": f"https://music.youtube.com/playlist?list={PID}"}, follow_redirects=False
    )
    assert r.status_code == 303 and "Syncing+Tunes" in r.headers["location"]
    assert app.state.worker.requested == {"youtube": None}  # read now
    assert "YouTube" in client.get("/sources/other").text


def test_a_refused_stream_is_asked_for_once_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A refused stream (HTTP 403) is tried once more, its metadata asked anew; other errors not."""
    answers = [(None, "unable to download video data: HTTP Error 403: Forbidden"), (tmp_path / "a.opus", "")]
    tries = []

    def fetch(self, url: str, dest: Path, stop, info: dict | None = None) -> tuple[Path | None, str]:
        tries.append((url, info))
        return answers.pop(0)

    monkeypatch.setattr(ytdlp.YtDlp, "_fetch", fetch)
    ydl, url, info = ytdlp.YtDlp(tmp_path), "https://www.youtube.com/watch?v=x", {"formats": [{}]}
    assert ydl.fetch(url, tmp_path / "a", threading.Event(), info) == (tmp_path / "a.opus", "")
    assert tries == [(url, info), (url, None)]
    answers[:] = [(None, "DRM-protected")]
    assert ydl.fetch("u", tmp_path / "b", threading.Event()) == (None, "DRM-protected") and len(tries) == 3


def test_unsolved_challenges_are_logged(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """yt-dlp's warnings stay out of the error text, but unsolved JavaScript challenges are logged, once."""
    solve = '[youtube] [jsc] Error solving 2 challenge requests using "quickjs" provider: TypeError: not a function'
    err = (
        f"WARNING: {solve}\n"
        "    at bD (<input>:20655:8)\n"
        "WARNING: [youtube] x: n challenge solving failed: Some formats may be missing.\n"
        "WARNING: [youtube] Some tv client https formats have been skipped as they are DRM protected.\n"
        "ERROR: [youtube] x: Requested format is not available\n"
    )
    monkeypatch.setattr(ytdlp, "_unsolved_logged", threading.Event())
    for _ in range(2):
        assert ytdlp._without_warnings(err) == "ERROR: [youtube] x: Requested format is not available"
    logged = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert logged == [f"youtube: JavaScript challenges not solved, fewer formats: {solve}"]


def test_an_official_video_cut_from_the_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """NCS's official videos are often cut from the release: one up to a minute shorter (or longer) is the
    release of its names; an upload must be within 5 s; a sped-up video is not the release."""

    class Spotify:
        def search(self, q: str, limit: int = 5) -> list[dict]:
            return [{"id": "x", "name": "Shine", "artists": [{"name": "Spektrem"}], "duration_ms": 316000}]

    monkeypatch.setattr(job.time, "sleep", lambda s: None)
    video = {"id": "v", "title": "Shine", "artists": ["Spektrem"], "album": "", "length": 260, "kind": "omv"}
    assert (job._on_spotify(Spotify(), video, ["Spektrem"], "Shine") or {}).get("id") == "x"  # 56 s cut
    assert job._on_spotify(Spotify(), video | {"length": 250}, ["Spektrem"], "Shine") is None  # 66 s
    assert job._on_spotify(Spotify(), video | {"kind": "ugc"}, ["Spektrem"], "Shine") is None
    sped = video | {"title": "Shine (Sped Up)", "length": 270}
    assert job._on_spotify(Spotify(), sped, ["Spektrem"], plain_title(sped["title"])) is None


def test_an_instrumental_video_is_no_original(monkeypatch: pytest.MonkeyPatch) -> None:
    """A video of another recording keeps the words naming it ("(Instrumental)", "[Karaoke]", "(Pt. 2)", as the
    library's rules know them), and Spotify's original is not that song (nor is it for a band named Piano)."""

    class Spotify:
        def search(self, q: str, limit: int = 5) -> list[dict]:
            return [{"id": "x", "name": "Shine", "artists": [{"name": "Spektrem"}], "duration_ms": 260000}]

    monkeypatch.setattr(job.time, "sleep", lambda s: None)
    for title in ("Shine (Instrumental)", "Shine [Karaoke]", "Shine (Pt. 2)", "Shine (Acoustic)"):
        assert plain_title(title) == title
        video = {"id": "v", "title": title, "artists": ["Spektrem"], "album": "", "length": 260, "kind": "atv"}
        assert job._on_spotify(Spotify(), video, ["Spektrem"], plain_title(title)) is None
    assert plain_title("Shine [HQ Full] (Official Video)") == "Shine"
    piano = {"id": "v", "title": "Shine", "artists": ["Spektrem Piano"], "album": "", "length": 260, "kind": "atv"}
    assert (job._on_spotify(Spotify(), piano, ["Spektrem"], "Shine") or {}).get("id") == "x"


def test_a_video_found_on_spotify_later_keeps_its_copy(
    settings: Settings, youtube: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A song found on Spotify only once the lookup changed (LOOKUP) takes the release's names and length. Its
    copy, the official video cut from the release, stays its own (a link to it, as Review makes) until a better
    one comes, and the release can be recorded."""
    con = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual").connect()
    sources.add_list(con, 1, URL)
    youtube["order"] = youtube["playing"] = ["v3"]
    read(settings)
    path = "Artist C/Artist C - Other.flac"
    (settings.library_dir / path).parent.mkdir()
    shutil.copy(Path(__file__).parent / "fixtures/audio/silence.flac", settings.library_dir / path)
    catalog.scan(con, settings.library_dir)
    with con:
        con.execute("UPDATE files SET duration = 250 WHERE path = ?", (path,))  # the video's length
    catalog.match_songs(con)
    other = {"id": "sO", "name": "Other", "artists": [{"name": "Artist C"}], "duration_ms": 290000}  # 40 s longer
    monkeypatch.setitem(ON_SPOTIFY, "track:Other artist:Artist C", other)
    with con:
        db.set_meta(con, f"youtube_lookup:youtube:playlist:{PID}", "2")  # (the lookup before)
    assert "1 found on Spotify for recording" in read(settings)[0]
    song = con.execute("SELECT length, isrc, link, file FROM songs WHERE key = 'youtube:v3'").fetchone()
    assert tuple(song) == (290.0, "ISRC-Other", '["Artist C", "Other", 250.0]', path)
    catalog.match_songs(con)
    assert con.execute("SELECT file FROM songs WHERE key = 'youtube:v3'").fetchone()[0] == path
    assert spotify_links.get(con, "youtube:v3")["track_id"] == "sO"
    con.close()


def test_lookups_spotify_cuts_short_are_made_at_the_next_read(
    settings: Settings, youtube: dict, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """While Spotify asks to wait, the list's songs keep YouTube's names (one log line, not one per song); the
    next read looks them up."""
    con = Run(BY_NAME["youtube"], settings, Vault.from_env(settings.data_dir, {}), "manual").connect()
    sources.add_list(con, 1, URL)
    youtube["order"] = youtube["playing"] = ["v1", "v2"]
    asked: list[str] = []
    found = FakeSpotify.search

    def resting(self, q: str, limit: int = 5) -> list[dict]:
        asked.append(q)
        raise spotify.SpotifyResting(time.time() + 3600)

    monkeypatch.setattr(FakeSpotify, "search", resting)
    caplog.set_level(logging.INFO)
    read(settings)
    assert len(asked) == 1 and len([r for r in caplog.records if "spotify lookup" in r.getMessage()]) == 1
    names = "SELECT key, artist, isrc FROM songs WHERE service = 'youtube' ORDER BY key"
    assert [tuple(r) for r in con.execute(names)] == [
        ("youtube:v1", "Artist A", None),
        ("youtube:v2", "Artist B", None),
    ]
    monkeypatch.setattr(FakeSpotify, "search", found)  # (the wait is over)
    read(settings)
    assert [r[2] for r in con.execute(names)] == ["ISRC-Song A", "ISRC-Tune"]
    con.close()
