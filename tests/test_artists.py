"""Followed artists (library/artists, jobs/artists): a release's songs of the artist, one song per recording,
their own songs or all, Deezer's answers, the job reading only what changed, the artists followed on Spotify
offered one by one, the search order, and the pages: Search, Artists, an artist's page, the list's rule."""

import json
import threading
import time
from collections.abc import Callable
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from test_deezer import answers

from echolot import db
from echolot.config import Settings
from echolot.jobs import acquire
from echolot.jobs import artists as job
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.soundcloud import ARTIST_UPLOADS
from echolot.jobs.worker import Run
from echolot.library import artists, spotify_links, takes
from echolot.services import catalogs, deezer, musicbrainz, spotify
from echolot.settings import sources
from echolot.settings.sources import ConfigError
from echolot.settings.vault import Vault
from echolot.web import artists as artist_page
from echolot.web import create_app, held, kept
from echolot.web import discover as discover_page

AID = "293585"
URL = f"https://www.deezer.com/artist/{AID}"
KEY = f"artist:deezer:{AID}"


def song(sid: str, title: str, length: int = 200, isrc: str | None = None, aid: str = AID, **more) -> dict:
    """A release's song as deezer.release_songs gives it."""
    out = {"id": sid, "title": title, "artist": "Avicii" if aid == AID else "Other", "artist_id": aid}
    return out | {"length": length, "isrc": isrc, "position": more.get("position", 1), "disc": 1, "readable": True}


# ---------------------------------------------------------------- library/artists


def test_a_release_gives_the_artists_songs() -> None:
    """An album gives the artist's songs and those crediting them; a single or a short release all its songs
    (shared with another main artist); a long one mostly of others only theirs of SEGMENT s or more; a cut from a
    DJ mix none, nor a radio show's episode (its songs share a title part naming no variant)."""
    album = [song("1", "Mine"), song("2", "Theirs", aid="9"), song("3", "Other Song (feat. Avicii)", aid="9")]
    album += [song(str(n), f"Filler {n}") for n in range(4, 8)]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "album", album)] == ["1", "3", "4", "5", "6", "7"]
    single = [song("1", "Duet", aid="9"), song("2", "Duet (Instrumental)", aid="9")]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "single", single)] == ["1", "2"]
    show = [song(str(n), f"Track {n}", aid="9") for n in range(10)] + [song("a", "Shout Out", 20), song("b", "Hit")]
    assert [s["id"] for s in artists.of_release(AID, "Avicii", "compile", show)] == ["b"]
    mix = [song(str(n), f"Track {n} (Mixed)") for n in range(8)]
    assert artists.of_release(AID, "Avicii", "album", mix) == []
    episode = [song(str(n), f"Track {n} (ASOT 1307)") for n in range(8)]
    assert artists.of_release(AID, "Avicii", "album", episode) == []  # (a radio show's)
    for part in ("Remastered 2011", "feat. Aloe Blacc", "Avicii By Avicii", "Live at Wembley"):
        album = [song(str(n), f"Track {n} ({part})") for n in range(8)]
        assert len(artists.of_release(AID, "Avicii", "album", album)) == 8, part
    kept = {"id", "title", "artist", "length", "isrc", "position", "disc"}  # (as artist_releases keeps them)
    assert set(artists.of_release(AID, "Avicii", "single", single)[0]) == kept


def release(rid: str, title: str, kind: str, released: str | None, songs: list[dict]) -> dict:
    """An artist_releases row."""
    return {"release": rid, "title": title, "kind": kind, "released": released, "songs": json.dumps(songs)}


def test_one_song_per_recording() -> None:
    """The same ISRC at the same length, or the same title within LENGTH s, is one song; its place is its earliest
    release's, the newest first; a known song, then one of an ISRC the library has, then the plain title stands
    for it."""
    picked = lambda s: {k: s[k] for k in ("id", "album", "released")}  # noqa: E731
    single = release("10", "Wake Me Up", "single", "2013-06-17", [song("1", "Wake Me Up (Radio Edit)", 247, "SE1")])
    album = release("11", "True", "album", "2013-09-13", [song("2", "Wake Me Up", 247, "SE1"), song("3", "Hey", 255)])
    again = release("12", "Best Of", "compile", "2017-01-01", [song("4", "Hey", 256), song("5", "Hey", 300)])
    got = artists.songs_of([album, again, single])
    assert [picked(s) for s in got] == [
        {"id": "5", "album": "Best Of", "released": "2017-01-01"},  # (Hey, 45 s longer: another recording)
        {"id": "3", "album": "True", "released": "2013-09-13"},  # (and its re-release a second longer)
        {"id": "2", "album": "True", "released": "2013-09-13"},  # (the single's ISRC: the plain title stands)
    ]
    assert got[0]["tracks"] == 2 and got[0]["release"] == "12" and got[0]["kind"] == "compile"
    assert [s["id"] for s in artists.songs_of([album, again, single], known={"deezer:4"})] == ["5", "4", "2"]
    first = release("20", "Hey", "single", "2013-01-01", [song("6", "Hey", 255, "SE7")])
    later = release("21", "True", "album", "2013-09-13", [song("7", "Hey", 256, "SE8")])
    assert [s["id"] for s in artists.songs_of([first, later])] == ["6"]  # (one title, one recording)
    assert [s["id"] for s in artists.songs_of([first, later], isrcs={"se-8"})] == ["7"]  # (the library's ISRC)


def test_their_own_songs_or_all() -> None:
    """own takes a song's originals, else one edit (the radio edit first), and holds remixes and other edits;
    all takes everything; a choice wins either way."""
    kinds = {"Levels": "original", "Levels (Radio Edit)": "edit", "Levels - Skrillex Remix": "version"}
    kinds |= {"Song (Pt. 2)": "original", "Song (feat. X)": "original", "Song - Live": "version"}
    kinds |= {"Song (Extended Mix)": "edit", "Song (From the Movie)": "original", "Song (Acoustic)": "version"}
    kinds |= {"Wake Me Up (Avicii By Avicii)": "version"}
    assert {title: artists.kind_of(title) for title in kinds} == kinds
    titles = ["Levels", "Levels (Radio Edit)", "Levels (Skrillex Remix)", "Fade (Extended Mix)", "Fade (Radio Edit)"]
    songs = [{"title": t} for t in titles]
    none = [None] * len(songs)
    assert artists.whys("own", songs, none) == [None, "skip", "skip", "skip", None]
    assert artists.whys("all", songs, none) == none
    assert artists.whys("own", songs, [None, None, "keep", None, "out"]) == [None, "skip", None, "skip", "out"]


def test_the_songs_they_are_the_main_artist_of() -> None:
    """main takes of their own songs those they are the main artist of: by them, or by the one artist a release of
    theirs is shared with. Not a song that features them, their remix of another's, a label sampler's songs by
    others. A recording theirs on one of its releases is theirs, whichever stands for it. Each step has the songs
    of the one before."""
    mine = release(
        "10", "Levels", "single", "2011-10-28", [song("1", "Levels", 199, "SE1"), song("2", "Levels (Edit)")]
    )
    shared = release("11", "Duet", "single", "2012-01-01", [song("3", "Duet", 210, "SE3", aid="9")])
    guest = release("12", "Hey", "single", "2012-02-01", [song("4", "Hey (feat. Avicii)", 220, aid="9")])
    sampler = release("13", "Sampler", "ep", "2012-03-01", [song("5", "Mine", 230), song("6", "Hers", 240, aid="9")])
    sampler["songs"] = json.dumps([*json.loads(sampler["songs"]), song("7", "His", 250) | {"artist": "Third"}])
    remix = song("8", "Song (Avicii Remix)", 260, aid="9") | {"release": "90", "album": "Song", "released": "2014"}
    again = song("9", "Duet", 210, "SE3", aid="9") | {"release": "91", "album": "Hits 2015", "released": "2015"}
    others = [{"source": "deezer", "song": json.dumps(s | {"main": False})} for s in (remix, again)]
    rows = [mine, shared, guest, sampler, *artists.releases_of(others)]
    credited = artists.guests(rows, "Avicii")
    assert credited == {f"deezer:{n}" for n in (4, 6, 7, 8)}
    songs = artists.songs_of(rows, known={"deezer:9"})  # (the sampler's Duet stands for the single's)
    none = [None] * len(songs)
    placed = {t: artists.whys(t, songs, none, "Avicii", guests=credited) for t in artists.TAKES}
    taken = {t: {s["id"] for s, why in zip(songs, placed[t], strict=True) if why is None} for t in artists.TAKES}
    assert taken["main"] == {"1", "5", "9"} and taken["own"] == taken["main"] | {"4", "6", "7", "8"}
    assert taken["all"] == taken["own"] | {"2"}
    keep = ["keep" if s["id"] == "8" else None for s in songs]
    assert artists.whys("main", songs, keep, "Avicii", guests=credited).count(None) == 4  # (a choice wins)


def test_what_they_made_stands_for_anothers_song() -> None:
    """A title part naming them is their version, one naming someone else or a cover another's. own takes, for a
    song they have no original of, their own version (the catalogue's before an upload, the shorter first), else
    one naming nobody, else an edit; another's remix of it stays out. A long upload (a set) is held either way."""
    name = "Durdenhauer"
    makers = {"Walk It (DURDENHAUER Edit)": "them", "Praise (Durdenhauer Edit) [Extended Mix]": "them"}
    makers |= {"Dive (Franck Remix)": "other", "Dive (Durdenhauer Remix) [Cover]": "other", "Dive (Remix)": ""}
    makers |= {"Dive": "", "Song (Odymel Vs. Durdenhauer Remix)": "them", "Song (Durdenhauerr Remix)": "other"}
    assert {title: artists.maker(title, name) for title in makers} == makers
    songs = [{"title": "Free (Franck Remix)"}, {"title": "Free (Durdenhauer Remix)"}]  # (another's song)
    songs += [{"title": "Walk It (Durdenhauer Edit)", "service": "soundcloud", "length": 200}]
    songs += [{"title": "Walk It (Durdenhauer Edit) [Extended Mix]", "length": 300}]
    songs += [{"title": "Rework (Remix)"}, {"title": "Set (Live)", "service": "soundcloud", "length": 3600}]
    songs = [{"service": "deezer", "length": 200} | s for s in songs]
    none = [None] * len(songs)
    assert artists.whys("own", songs, none, name) == ["skip", None, "skip", None, None, "skip"]
    assert artists.whys("all", songs, none, name) == [None] * 5 + ["skip"]
    assert artists.whys("all", songs, [*none[:5], "keep"], name)[5] is None  # (a choice wins)
    assert artists.whys("own", songs[:1], none[:1], name) == ["skip"]  # (another's remix alone: not theirs)


def test_their_songs_beyond_their_releases() -> None:
    """A song on another's release is theirs only if Deezer credits them; an upload SoundCloud only previews is
    not; an upload of a release's title is that song (at any length), others come after the releases'."""
    track = {"id": "7", "title": "Free (Durdenhauer Remix)", "artist": "Other", "credits": ["9", AID], "length": 200}
    track |= {"isrc": "X1", "position": 2, "disc": 1, "release": "70", "album": "Free", "released": "2025-01-01"}
    got = artists.appearance(AID, track)
    assert got["release"] == "70" and got["album"] == "Free" and got["artist"] == "Other"
    assert artists.appearance(AID, track | {"credits": ["9"]}) is None  # (the title alone: maybe a cover)
    assert artists.appearance(AID, track | {"album": "ASOT 1179 - A State of Trance Episode 1179"}) is None
    assert got["main"] is False and artists.appearance(AID, track | {"artist_id": AID})["main"] is True
    up = {"id": "5", "title": "Levels", "url": "https://soundcloud.com/a/b", "length": 300.5, "isrc": None}
    up["released"] = "2026-01-01"
    assert artists.upload(up | {"policy": "SNIP"}, "Avicii", "Levels") is None
    mine = artists.upload(up | {"policy": "ALLOW"}, "Avicii", "Levels")
    other = artists.upload(up | {"id": "6", "policy": "ALLOW"}, "Avicii", "Only Here")
    rows = [{"source": "soundcloud", "song": json.dumps(s)} for s in (mine, other)]
    rows.append({"source": "deezer", "song": json.dumps(got)})
    single = release("10", "Levels", "single", "2011-10-28", [song("1", "Levels", 199, "SE1")])
    found = artists.songs_of([single, *artists.releases_of(rows)])
    picked = [(artists.song_key(s), s["kind"]) for s in found]  # (the newest first)
    assert picked == [("soundcloud:6", "upload"), ("deezer:7", "appears"), ("deezer:1", "single")]
    assert found[2]["id"] == "1"  # (the upload of Levels, 100 s longer, is that song: the release's stands)


def test_their_soundcloud_profile() -> None:
    """Of the profiles named as them, the most followed come first; one is theirs if two of its uploads are songs
    of theirs (or the one song they have)."""
    users = [{"id": "1", "name": "Avicii Fan", "page_name": "aviciifan", "followers": 900}]
    users += [{"id": "2", "name": "AVICII", "page_name": "avicii", "followers": 50}]
    users += [{"id": "3", "name": "Avicii Official", "page_name": "avicii-official", "followers": 70}]
    assert [u["id"] for u in artists.profiles("Avicii", users)] == ["3", "2"]
    assert artists.same_profile(["Levels", "Wake Me Up (Radio Edit)"], ["Wake Me Up", "Levels", "New"])
    assert not artists.same_profile(["Levels", "Wake Me Up"], ["Levels", "Other"])
    assert artists.same_profile(["Levels"], ["Levels (Original Mix)"]) and not artists.same_profile([], ["Levels"])


def test_an_artist_found_by_name_and_releases() -> None:
    """Of the artists of a name, the one sharing the most releases is theirs; none if none shares one, or two share
    as many (namesakes Echolot can't tell apart)."""
    found = [{"id": "1", "name": "Avicii Tribute", "fans": 9}, {"id": "2", "name": "AVICII", "fans": 5}]
    same = artists.namesakes("Avicii", [*found, {"id": "3", "name": "avicii", "fans": 50}])
    assert [a["id"] for a in same] == ["2", "3"] and artists.namesakes("Tiësto", found) == []
    assert artists.best(same, [1, 4])["id"] == "3" and artists.best(same, [2, 2]) is None
    assert artists.best(same, [0, 0]) is None and artists.best([], []) is None


def test_spotify_vouches_for_deezers_releases() -> None:
    """A release on Deezer is theirs on Spotify by its barcode, else (one lacks it) by its title out at most a
    year apart. A song of a release Spotify does not list for them waits for its recording's check (ISRC), then
    is theirs if Spotify credits them on it, or of the ISRC of a song it vouches for; else it is doubted. Without
    an artist on Spotify every song is. A song on others' releases waits for its check even when Spotify lists a
    release of that name: those names repeat ("Techno 2026")."""
    theirs = [
        {"title": "Levels", "released": "2011-10-28", "upc": "0602527000001"},
        {"title": "True", "released": "2013"},
        {"title": "Hers", "released": "2022-07-22", "upc": "77"},  # (others' releases count by ISRC only)
    ]
    assert artists.listed({"title": "Levels (Remixes)", "released": "2019-01-01", "upc": "602527000001"}, theirs)
    assert not artists.listed({"title": "Levels", "released": "2011-10-28", "upc": "5000"}, theirs)  # (another's)
    assert artists.listed({"title": "True (Bonus Edition)", "released": "2013-09-13", "upc": None}, theirs)
    assert not artists.listed({"title": "True", "released": "2016-01-01", "upc": None}, theirs)
    assert not artists.listed({"title": "True", "released": None, "upc": ""}, theirs)
    assert (
        artists.shared([{"title": "True", "released": "2013-09-13"}, {"title": "Hide", "released": None}], theirs) == 1
    )
    levels = release("10", "Levels", "single", "2011-10-28", [song("1", "Levels", 199, "SE1")])
    levels["upc"] = "602527000001"
    sha = release("11", "Sha-La-La", "ep", "1976-06-05", [song("2", "Sha-La-La", 208, "US1"), song("3", "Love", 250)])
    sha["upc"] = "894232917928"
    hit = release("12", "Hits", "compile", "2020-01-01", [song("4", "Levels", 199, "SE1"), song("5", "Hey", 1, "SE5")])
    hit["upc"] = "1"
    appears = [{"id": "6", "title": "Remix", "length": 200, "isrc": "SE6", "album": "Hers", "released": "2022-07-22"}]
    got = artists.doubts([levels, sha, hit], appears, theirs, {"US1": False})
    assert got == {"deezer:2": "doubt", "deezer:3": "doubt", "deezer:5": "wait", "deezer:6": "wait"}
    checked, doubted = {"US1": False, "SE5": True, "SE6": False}, {"deezer:2": "doubt", "deezer:3": "doubt"}
    assert artists.doubts([levels, sha, hit], appears, theirs, checked) == doubted | {"deezer:6": "doubt"}
    assert set(artists.doubts([levels], [], None, {}).values()) == {"doubt"}  # (no artist on Spotify)
    songs = [
        {"key": "deezer:1", "title": "Hide", "length": 200},
        {"key": "deezer:2", "title": "Hide (Radio Edit)", "length": 180},
    ]
    assert artists.whys("own", songs, [None, None], "Avicii", {"deezer:1": "doubt"}) == ["doubt", None]
    assert artists.whys("own", songs, ["keep", None], "Avicii", {"deezer:1": "doubt"}) == [None, "skip"]


def test_another_edition_of_a_release_of_theirs() -> None:
    """Of a release Spotify has in another edition, the bonus songs count once it vouches for two of its recordings
    and half of them. Not with one or with fewer than half, not the songs by an artist it vouches for none of, not
    of a release mostly of others' songs. What counts that way vouches for no other release."""
    songs = [song(str(n), f"Song {n}", 200 + n, f"SE{n}", position=n) for n in range(1, 5)]
    extra = song("5", "Bonus", 300, position=5)  # (without an ISRC)
    edition = release("10", "Five Years", "album", "2014-11-24", [*songs, extra])
    known = {"SE1": True, "SE2": True, "SE3": True}
    assert artists.doubts([edition], [], [], known) == {}
    assert artists.doubts([edition], [], [], {"SE1": True, "SE2": True, "SE3": False}) == {
        "deezer:3": "doubt",
        "deezer:4": "wait",
        "deezer:5": "doubt",
    }
    pair = release("11", "Pair", "single", "2015-01-01", [songs[0], song("6", "Other", 200, "SE6", position=2)])
    assert artists.doubts([pair], [], [], {"SE1": True, "SE6": False}) == {"deezer:6": "doubt"}  # (one is not enough)
    split = release("12", "Split", "ep", "2015-01-01", [*songs[:2], song("7", "Hers", 200, "SE7", aid="9", position=3)])
    assert artists.doubts([split], [], [], {"SE1": True, "SE2": True, "SE7": False}) == {"deezer:7": "doubt"}
    label = [s | {"position": 10 * n} for n, s in enumerate(songs[:3], 1)]  # (three of its thirty songs)
    label = release("13", "Label Hits", "compile", "2015-01-01", label)
    assert artists.doubts([label], [], [], {"SE1": True, "SE2": True, "SE3": False}) == {"deezer:3": "doubt"}
    bonus = song("8", "Song 4", 204, "SE4")  # (the same recording is theirs, the song beside it is not by that)
    later = release("14", "Later", "ep", "2016-01-01", [bonus, song("9", "New", 200, "SE9", position=2)])
    checked = known | {"SE4": False, "SE9": False}
    assert artists.doubts([edition, later], [], [], checked) == {"deezer:9": "doubt"}


def test_a_release_is_looked_up_until_half_of_it_is_theirs(settings: Settings) -> None:
    """The recordings of a release are looked up on Spotify only until half of it is vouched for."""
    con = db.connect(settings.db_path)
    songs = [song(str(n), f"Song {n}", 200 + n, f"SE{n}", position=n) for n in range(1, 7)]
    with con:
        sql = "INSERT INTO artist_releases (artist, release, title, kind, released, songs, upc) VALUES (?, ?, ?, ?, ?, ?, ?)"
        con.execute(sql, (AID, "10", "Six", "album", "2014-11-24", json.dumps(songs), "1"))
        artists.save_settings(con, AID, sp_id=SPOTIFY_ID, sp_how="found", sp_releases="[]")
    asked: list[str] = []

    class Catalog:
        def credited(self, isrc: str) -> dict[str, str]:
            asked.append(isrc)
            return {} if isrc == "SE2" else {SPOTIFY_ID: "AVICII"}

    run = Run(BY_NAME["artists"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    assert job._look_up(run, con, Catalog(), AID, "Avicii", SPOTIFY_ID) is True
    assert asked == ["SE1", "SE2", "SE3", "SE4"] and artists.checks(con, AID) == {}
    assert job._look_up(run, con, Catalog(), AID, "Avicii", SPOTIFY_ID) is False  # (nothing left to ask)
    con.close()


def test_spotify_follows_are_offered_one_by_one(settings: Settings) -> None:
    """Each artist a user follows on Spotify is looked up on Deezer once (again if Deezer did not answer); one
    turned down or followed is not offered again; one no longer followed there goes."""
    con = db.connect(settings.db_path)
    asked: list[str] = []

    def find(artist: dict) -> str | None:
        name = artist["name"]
        asked.append(name)
        if name == "Busy":
            raise LookupError("no answer")
        return {"Avicii": AID, "Kygo": "4768753"}.get(name)

    follows = [{"id": "s1", "name": "Avicii", "picture": "p"}, {"id": "s2", "name": "Kygo"}]
    follows += [{"id": "s3", "name": "Unknown"}, {"id": "s4", "name": "Busy"}]
    with con:
        assert artists.remember_follows(con, 1, follows, find) == 3
    assert [r["name"] for r in artists.suggestions(con, 1)] == ["Avicii", "Kygo"] and artists.unmatched(con, 1) == 1
    with con:
        assert artists.remember_follows(con, 1, follows, find) == 0
        artists.decide(con, 1, "s2", "skip")
    assert asked == ["Avicii", "Kygo", "Unknown", "Busy", "Busy"]
    sources.add_list(con, 1, URL, playlist=False)
    assert artists.suggestions(con, 1) == []  # (Avicii followed here, Kygo turned down)
    with con:
        artists.remember_follows(con, 1, follows[1:2], find)
    assert [r[0] for r in con.execute("SELECT spotify_id FROM artist_suggestions WHERE user_id = 1")] == ["s2"]
    con.close()


# ---------------------------------------------------------------- Deezer and the configuration


def test_deezers_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """An artist; their releases (the album search adds older ones of theirs, without a date); a release's songs
    with their version in the title."""
    api, page = deezer.API, f"limit={deezer.PAGE}"
    track = {"id": 5, "title": "Levels", "title_version": "(Radio Edit)", "duration": 199, "isrc": "SE1"}
    track |= {"artist": {"id": int(AID), "name": "Avicii"}, "track_position": 2, "disk_number": 1}
    facts = {"id": int(AID), "name": "Avicii", "nb_fan": 7, "nb_album": 2, "picture_medium": "p"}
    single = {"id": 11, "title": "Levels", "record_type": "single", "release_date": "2011-10-28"}
    found = [{"id": 11, "artist": {"id": int(AID)}}, {"id": 12, "title": "Old", "record_type": "ep", "artist": facts}]
    found.append({"id": 13, "title": "Other", "artist": {"id": 9}})  # (another artist of the name)
    tracks = [track, track | {"id": 6, "title": "Levels (Radio Edit)"}, track | {"readable": False}]
    pages = {f"{api}/artist/{AID}": [facts], f"{api}/artist/{AID}/albums?{page}": [{"data": [single]}]}
    pages[f"{api}/search/album?q=artist%3A%22Avicii%22&{page}"] = [{"data": found}]
    answers(monkeypatch, pages | {f"{api}/album/11/tracks?{page}": [{"data": tracks}]})
    assert deezer.artist(AID) == {"id": AID, "name": "Avicii", "picture": "p", "fans": 7, "releases": 2, "url": URL}
    old = {"id": "12", "title": "Old", "kind": "ep", "released": None, "upc": None}
    levels = {"id": "11", "title": "Levels", "kind": "single", "released": "2011-10-28", "upc": None}
    assert deezer.releases(AID, "Avicii") == [levels, old]
    got = deezer.release_songs("11")
    first = {"id": "5", "title": "Levels (Radio Edit)", "artist": "Avicii", "artist_id": AID, "length": 199}
    assert got[0] == first | {"isrc": "SE1", "position": 2, "disc": 1, "readable": True}
    assert got[1]["title"] == "Levels (Radio Edit)" and got[2]["readable"] is False


def test_an_artist_in_the_configuration() -> None:
    """A Deezer artist link is an artist to follow, never a Navidrome playlist, though an old file asks for one."""
    assert sources.parse_url(f"https://www.deezer.com/de/artist/{AID}?app_id=1") == ("artist", URL)
    got = sources.check({"artists": [URL, {"url": URL.replace(AID, "1"), "playlist": True}]})
    other = ("artist:deezer:1", "artist", False)
    assert [(s.key, s.service, s.playlist) for s in got] == [(KEY, "artist", False), other]
    with pytest.raises(ConfigError, match="needs an artist's Deezer link"):
        sources.check({"artists": ["https://www.deezer.com/playlist/1"]})


# ---------------------------------------------------------------- the job


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Avicii on Deezer: their releases and each one's songs; `read` lists the releases whose songs were asked."""
    levels = {"id": "10", "title": "Levels", "kind": "single", "released": "2011-10-28"}
    true = {"id": "11", "title": "True", "kind": "album", "released": "2013-09-13"}
    early = {"id": "12", "title": "Early", "kind": "ep", "released": None}  # (only the search found it)
    songs = {"10": [song("1", "Levels", 199, "SE1"), song("2", "Levels (Skrillex Remix)", 280, "SE2")]}
    songs["11"] = [song("3", "Wake Me Up", 247, "SE3"), song("4", "Hey Brother", 255, "SE4", position=2)]
    songs["12"] = [song("5", "First", 300)]
    state: dict = {"read": [], "listed": 0, "releases": [levels, true, early], "songs": songs}
    state |= {"found": [], "top": [], "tracks": {}, "asked": [], "named": {}}  # search by name, top, credits, ...

    def track(tid: str) -> dict:
        state["asked"].append(tid)
        return state["tracks"][tid]

    def artist(aid: str) -> dict:
        n = len(state["releases"])
        return {"id": aid, "name": "Avicii", "picture": "https://img/avicii", "fans": 9, "releases": n, "url": URL}

    def releases(aid: str, name: str) -> list[dict]:
        state["listed"] += 1
        return list(state["releases"])

    def release_songs(rid: str) -> list[dict]:
        state["read"].append(rid)
        return state["songs"][rid]

    monkeypatch.setattr(deezer, "artist", artist)
    monkeypatch.setattr(deezer, "releases", releases)
    monkeypatch.setattr(deezer, "release", lambda rid: {"released": "2008-05-01", "upc": f"U{rid}"})
    monkeypatch.setattr(deezer, "release_songs", release_songs)
    search = lambda q, most=deezer.SEARCHED: list(state["named"].get(q, state["found"]))  # noqa: E731
    monkeypatch.setattr(deezer, "search_tracks", search)
    monkeypatch.setattr(deezer, "top", lambda aid: list(state["top"]))
    monkeypatch.setattr(deezer, "track", track)
    monkeypatch.setattr(job.spotify, "Spotify", NoSpotify)
    monkeypatch.setattr(job.sc_api, "any_token", lambda con, vault: None)
    return state


class NoSpotify:
    def __init__(self, *args) -> None:
        raise spotify.SpotifyError("Spotify is not connected.")


def run_artists(settings: Settings) -> tuple[str, Run]:
    r = Run(BY_NAME["artists"], settings, Vault.from_env(settings.data_dir, {}), "manual")
    r.stop = threading.Event()
    return job.run(r), r


def test_an_artists_songs_and_what_changed(settings: Settings, api: dict) -> None:
    """The first read takes every release's songs: one per recording, the newest release first, the remix held by
    the default rule. Then the same count of releases reads nothing for a week; a new one is read alone; the rule
    all takes the remix; an artist nobody follows any more leaves nothing behind."""
    con = db.connect(settings.db_path)
    assert run_artists(settings)[0] == "no followed artists"
    sources.add_list(con, 1, URL, playlist=False)
    sources.sync_table(con)
    message, run = run_artists(settings)
    assert message == "1 artist, 1 changed; 4 new songs to search" and "search_new" in run.after
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, (KEY,))] == ["deezer:3", "deezer:4", "deezer:1", "deezer:5"]
    held = "SELECT song_key, why FROM list_held WHERE list_key = ?"
    assert [tuple(r) for r in con.execute(held, (KEY,))] == [("deezer:2", "skip")]
    row = con.execute("SELECT artist, artists, album, released, track, tracks, url FROM songs WHERE key = 'deezer:4'")
    assert tuple(row.fetchone()) == ("Avicii", '["Avicii"]', "True", "2013-09-13", 2, 2, f"{job.TRACK}4")
    assert con.execute("SELECT released FROM songs WHERE key = 'deezer:5'").fetchone()[0] == "2008-05-01"
    title, snapshot = con.execute("SELECT title, snapshot FROM lists WHERE key = ?", (KEY,)).fetchone()
    assert title == "Avicii" and snapshot.startswith("3 ")
    assert sorted(api["read"]) == ["10", "11", "12"] and api["listed"] == 1
    assert run_artists(settings)[0] == "1 artist, 0 changed" and api["listed"] == 1  # (the same count)
    api["releases"].insert(0, {"id": "13", "title": "New", "kind": "single", "released": "2026-12-01"})
    api["songs"]["13"] = [song("6", "New Song", 180, "SE6")]
    assert run_artists(settings)[0] == "1 artist, 1 changed; 1 new songs to search"
    assert api["read"][3:] == ["13"] and con.execute(listed, (KEY,)).fetchone()[0] == "deezer:6"
    with con:  # (a week on: listed again whatever the count)
        con.execute("UPDATE lists SET snapshot = '4 2026-01-01' WHERE key = ?", (KEY,))
    run_artists(settings)
    assert api["listed"] == 3 and api["read"][4:] == []  # (no release read twice)
    takes.set_rule(con, KEY, "all", None)
    assert takes.apply(con, KEY) == ({"deezer:2"}, set())
    sources.remove_list(con, 1, KEY)
    sources.sync_table(con)
    run_artists(settings)
    assert con.execute("SELECT count(*) FROM artist_releases").fetchone()[0] == 0
    con.close()


def upload(tid: str, title: str, length: float = 200, policy: str = "ALLOW") -> dict:
    """A track of a SoundCloud profile, as soundcloud.uploads gives it."""
    out = {"id": tid, "title": title, "artist": "", "uploader": "Avicii", "length": length, "isrc": None}
    return out | {"url": f"https://soundcloud.com/avicii/{tid}", "released": "2026-11-01", "policy": policy}


def test_their_songs_on_others_releases_and_on_soundcloud(
    settings: Settings, api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full read looks once at each song Deezer's search finds by their name, not on a release of theirs: one
    crediting them comes in (their remix of another's song), one only naming them stays out. Their SoundCloud
    uploads, once on: their profile found by its name and the songs it shares, an upload of a release's song is
    that song, one only there comes in (for the soundcloud job), a set is held, a preview left; off, they go."""
    api["found"] = [{"id": "1", "title": "Levels", "artist_id": AID, "release": "10"}]  # (their own release's)
    api["found"] += [{"id": n, "title": "X (Avicii Remix)", "artist_id": "9", "release": f"{n}0"} for n in "78"]
    base = {"artist": "Other", "length": 210, "isrc": None, "position": 1, "disc": 1, "released": "2025-01-01"}
    api["tracks"]["7"] = base | {"id": "7", "title": "Free (Avicii Remix)", "credits": ["9", AID], "release": "70"}
    api["tracks"]["8"] = base | {"id": "8", "title": "Hey (Avicii Remix)", "credits": ["9"], "release": "80"}
    for n in "78":
        api["tracks"][n]["album"] = api["tracks"][n]["title"].split(" (")[0]
    con = db.connect(settings.db_path)
    sources.add_list(con, 1, URL, playlist=False)
    sources.sync_table(con)
    run_artists(settings)
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, (KEY,))][:2] == ["deezer:7", "deezer:3"] and api["asked"] == ["7", "8"]
    theirs = "SELECT id, theirs FROM artist_songs WHERE artist = ? ORDER BY id"
    assert [tuple(r) for r in con.execute(theirs, (AID,))] == [("7", 1), ("8", 0)]
    with con:  # (a week on: a full read, nothing asked twice)
        con.execute("UPDATE lists SET snapshot = '3 2026-01-01' WHERE key = ?", (KEY,))
    run_artists(settings)
    assert api["asked"] == ["7", "8"]
    api["found"].append({"id": "9", "title": "Y (Avicii Remix)", "artist_id": "9", "release": "90"})
    api["tracks"]["9"] = base | {
        "id": "9",
        "title": "Y (Avicii Remix)",
        "credits": ["9"],
        "release": "90",
        "album": "Y",
    }
    with con:  # (read today by an older version, which kept no settings: a full read all the same)
        con.execute("DELETE FROM artist_settings WHERE artist = ?", (AID,))
    run_artists(settings)
    assert api["asked"] == ["7", "8", "9"]
    profile = {"id": "50", "name": "AVICII", "page_name": "avicii", "page": "https://soundcloud.com/avicii"}
    profile |= {"followers": 9, "uploads": 4}
    tracks = [upload("60", "Levels", 300), upload("61", "Only Here"), upload("62", "Set", 4000)]
    tracks += [upload("63", "Wake Me Up (Extended Mix)"), upload("64", "Hey", policy="SNIP")]
    tracks.append(upload("65", "PREVIEW #2 Avicii - New Song", 90))  # (a snippet)
    fan = profile | {"id": "48", "name": "Avicii Fan", "page_name": "aviciifan", "followers": 900}
    namesake = profile | {"id": "49", "page_name": "avicii-music", "followers": 90}  # (another Avicii: other songs)
    monkeypatch.setattr(job.sc_api, "any_token", lambda con, vault: "token")
    monkeypatch.setattr(job.sc_api, "find_users", lambda token, q: [fan, namesake, profile])
    monkeypatch.setattr(job.sc_api, "user", lambda token, uid: profile)
    monkeypatch.setattr(job.sc_api, "uploads", lambda token, uid: tracks if uid == "50" else [upload("90", "Ha")])
    assert run_artists(settings)[0] == "1 artist, 0 changed"  # (off: SoundCloud is not asked)
    with con:
        artists.save_settings(con, AID, soundcloud=1)
    _, run = run_artists(settings)
    keys = [r[0] for r in con.execute(listed, (KEY,))]
    left = {"soundcloud:60", "soundcloud:62", "soundcloud:64", "soundcloud:65"}  # (a release's, a set, previews)
    assert "soundcloud:61" in keys and not left & set(keys)
    held_now = dict(con.execute("SELECT song_key, why FROM list_held WHERE list_key = ?", (KEY,)).fetchall())
    assert held_now["soundcloud:62"] == "skip" and held_now["soundcloud:63"] == "skip"  # (a set; another cut)
    assert "soundcloud" in run.after and [tuple(r) for r in con.execute(ARTIST_UPLOADS)] == [
        ("61", "https://soundcloud.com/avicii/61")
    ]
    cfg = artists.settings(con, AID)
    assert (cfg["sc_id"], cfg["sc_how"], cfg["sc_uploads"]) == ("50", "found", 4)
    assert con.execute("SELECT snapshot FROM lists WHERE key = ?", (KEY,)).fetchone()[0].endswith(" sc:50:4")
    assert run_artists(settings)[0] == "1 artist, 0 changed"  # (the same uploads)
    tracks[1] = upload("66", "Brand New")  # (a week on: one gone, another come, the same count)
    with con:
        artists.save_settings(con, AID, sc_read="2026-01-01")
    assert run_artists(settings)[0].startswith("1 artist, 1 changed")
    keys = {r[0] for r in con.execute(listed, (KEY,))}
    assert "soundcloud:66" in keys and "soundcloud:61" not in keys
    assert artists.counts(con, AID, "own", "Avicii") == {"own": 4, "appears": 1, "only_sc": 1, "held": 3, "doubt": 0}
    with con:
        artists.save_settings(con, AID, soundcloud=0)
    run_artists(settings)
    assert not [k for k in (r[0] for r in con.execute(listed, (KEY,))) if k.startswith("soundcloud:")]
    con.close()


def test_the_search_takes_the_lists_songs_first(settings: Settings, api: dict) -> None:
    """Songs only followed artists have come after the lists' songs, ARTIST_BATCH a run; a song a list has too is
    a list's song. Spotify is asked about one of theirs only once Soulseek did not find it."""
    con = db.connect(settings.db_path)
    sources.add_list(con, 1, URL, playlist=False)
    sources.sync_table(con)
    run_artists(settings)
    missing = acquire._missing(con)
    flags = [r["artist_only"] for r in missing]
    assert flags == sorted(flags) and flags[-1] == 1 and flags[0] == 0  # (the collection's lists first)
    only = [r for r in missing if r["artist_only"]]
    assert {r["key"] for r in only} == {"deezer:1", "deezer:3", "deezer:4", "deezer:5"}
    room = [2]
    assert acquire._admit(missing, room) == [r for r in missing if not r["artist_only"]] + only[:2] and room == [0]
    pick = f"SELECT s.key FROM songs s WHERE {spotify_links.SEARCHED_FIRST} AND s.key LIKE 'deezer:%'"
    assert [r[0] for r in con.execute(pick)] == []
    with con:
        con.execute("INSERT INTO attempts (song_key, tries, last_try) VALUES ('deezer:3', 1, 1)")
    assert [r[0] for r in con.execute(pick)] == ["deezer:3"]
    con.close()


def test_artists_followed_on_spotify(settings: Settings, api: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job keeps each connected user's Spotify follows as suggestions, found on Deezer by their name and
    releases (not the namesake with more fans); a login without the permission is noted for the page."""
    follows = [{"id": "s1", "name": "Avicii", "picture": None}]
    state = {"scope": False}

    class Fake:
        def __init__(self, con, vault, uid) -> None:
            pass

        def artist_releases(self, artist_id: str, upcs: bool = True) -> list[dict]:
            return [{"title": "Levels", "released": "2011-10-28", "kind": "single", "upc": ""}]

        def followed_artists(self) -> list[dict]:
            if state["scope"]:
                raise spotify.SpotifyScope("Connect Spotify again to see the artists you follow there.")
            return follows

    monkeypatch.setattr(job.spotify, "Spotify", Fake)
    found = [{"id": AID, "name": "Avicii", "fans": 9}, {"id": "2", "name": "AVICII", "fans": 90}]
    monkeypatch.setattr(deezer, "search_artists", lambda q: found)
    monkeypatch.setattr(
        deezer, "albums", lambda aid: [{"title": "Levels", "released": "2011-10-28"}] if aid == AID else []
    )
    con = db.connect(settings.db_path)
    assert run_artists(settings)[0] == "no followed artists; 1 artists followed on Spotify to look at"
    assert [r["deezer_id"] for r in artists.suggestions(con, 1)] == [AID]
    state["scope"] = True
    run_artists(settings)
    assert db.get_meta(con, f"{job.FOLLOWS}1") == job.NO_PERMISSION
    con.close()


def test_their_artist_on_spotify_vouches_for_their_songs(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An artist followed from Spotify is checked against the artist followed there: a release of the same
    barcode is theirs, a song Spotify credits them on too; the rest stays out without a question. A song
    Spotify credits them on that Deezer's search by their name missed is looked for by its title (a namesake's
    of that title stays out). A recording found not theirs is looked up again a week on; nothing is looked up
    twice before."""
    theirs = {SPOTIFY_ID: "AVICII"}
    credits: dict[str, dict[str, str]] = {"SE3": theirs, "SE4": {"someone": "Someone"}, "SE20": theirs}
    asked: list[str] = []

    class Catalog(AppSpotify):
        def artist_releases(self, artist_id: str, upcs: bool = True) -> list[dict]:
            levels = {"title": "Levels", "released": "2011-10-28", "kind": "single", "upc": "U10", "songs": ["Levels"]}
            true = {"title": "True", "released": "2013-09-13", "kind": "album", "upc": "999", "songs": ["Hey Brother"]}
            club = {"title": "Club Night 2026", "released": "2026-01-09", "kind": "appears_on", "upc": "88"}
            return [levels, true, club | {"songs": ["Nights (Avicii Edit)", "Lonely"]}]

        def credited(self, isrc: str) -> dict[str, str]:
            asked.append(isrc)
            return credits.get(isrc, {})

    monkeypatch.setattr(job.spotify, "Spotify", Catalog)
    base = {"artist": "Avicii", "length": 210, "position": 1, "disc": 1, "album": "Club Night 2026"}
    api["named"]["Avicii Nights (Avicii Edit)"] = [{"id": "20", "title": "Nights", "artist_id": AID, "release": "200"}]
    api["tracks"]["20"] = base | {"id": "20", "title": "Nights (Avicii Edit)", "isrc": "SE20", "credits": [AID]}
    api["named"]["Avicii Lonely"] = [{"id": "21", "title": "Lonely", "artist_id": "9", "release": "210"}]
    api["tracks"]["21"] = base | {"id": "21", "title": "Lonely", "isrc": "SE21", "credits": ["9"]}
    for n in ("20", "21"):
        api["tracks"][n] |= {"release": f"{n}0", "released": "2026-01-09"}
    con = db.connect(settings.db_path)
    with con:
        artists.remember_follows(con, 1, [{"id": SPOTIFY_ID, "name": "AVICII", "picture": None}], lambda a: AID)
    client = login(create_app(settings))
    data = {"key": KEY, "service": "artist", "url": URL, "mode": "songs", "spotify_id": SPOTIFY_ID}
    client.post("/sources/follow", data=data)
    cfg = artists.settings(con, AID)
    assert (cfg["sp_id"], cfg["sp_name"], cfg["sp_how"]) == (SPOTIFY_ID, "AVICII", "follow")
    assert run_artists(settings)[0].startswith("1 artist, 1 changed")
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    assert [r[0] for r in con.execute(listed, (KEY,))] == ["deezer:20", "deezer:3", "deezer:1", "deezer:5"]
    held_now = dict(con.execute("SELECT song_key, why FROM list_held WHERE list_key = ?", (KEY,)).fetchall())
    assert held_now == {"deezer:2": "skip", "deezer:4": "unsure"}  # (5: no namesake about)
    assert sorted(asked) == ["SE20", "SE3", "SE4"] and sorted(api["asked"]) == ["20", "21"]
    assert takes.asks(con, 1, artists=True) == 0 and "sp:" + SPOTIFY_ID in lists_snapshot(con)
    cover = con.execute("SELECT cover_url FROM lists WHERE key = ?", (KEY,)).fetchone()[0]
    assert cover == artists.settings(con, AID)["sp_picture"] == f"https://i.scdn.co/image/{SPOTIFY_ID}"
    page = client.get(f"/artists/{AID}").text
    assert "Spotify could not confirm that this song is theirs, so it stays out until you take it." in page
    assert "waits for you" not in page and "1 not sure · 1 left out" in page
    assert run_artists(settings)[0] == "1 artist, 0 changed" and len(asked) == 3 and len(api["asked"]) == 2
    credits["SE4"] = theirs  # (Spotify credits them now)
    with con:
        con.execute("UPDATE artist_isrcs SET checked = '2020-01-01' WHERE NOT theirs")
    assert run_artists(settings)[0].startswith("1 artist, 1 changed") and asked[3:] == ["SE4"]
    assert "deezer:4" in [r[0] for r in con.execute(listed, (KEY,))]
    con.close()


@pytest.mark.parametrize(
    ("same_spelling", "linked", "own", "guest", "why"),
    [
        (True, True, 0, True, ""),  # a stray second profile of theirs: it shares others with them
        (False, True, 1, False, ""),
        (True, True, 9, False, "doubt"),  # one with releases of its own that shares others: either
        (True, False, 0, False, "doubt"),
        (True, False, 1, True, "doubt"),
        (True, False, 1, False, "namesake"),
        (False, False, 0, True, "namesake"),  # "Skone" is not "Sköne"
        (True, False, 40, True, "namesake"),
    ],
)
def test_who_another_profile_of_the_name_is(same_spelling: bool, linked: bool, own: int, guest: bool, why: str) -> None:
    assert artists.verdict(same_spelling, linked, own, guest) == why


def test_songs_of_other_profiles_are_decided_by_profile(
    settings: Settings, api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Songs Spotify credits to another profile of their name: a namesake's stay out without a question, a second
    profile's of theirs come in, and an answer for one song of a profile holds for its others."""
    con = db.connect(settings.db_path)
    song = {"artist": "Avicii", "length": 200, "position": 1, "disc": 1}
    rows = {"1": ("Own", "A1"), "2": ("Rap", "B1"), "3": ("Rap 2", "B2"), "4": ("Second", "C1")}
    rows |= {"5": ("Open", "D1"), "6": ("Open 2", "D2"), "7": ("Their crew", "E1"), "8": ("Unknown", "F1")}
    with con:
        for n, (title, isrc) in rows.items():
            songs = json.dumps([song | {"id": n, "title": title, "isrc": isrc}])
            row = (AID, f"r{n}", title, "single", "2020-01-01", songs, f"u{n}")
            sql = "INSERT INTO artist_releases (artist, release, title, kind, released, songs, upc) VALUES "
            con.execute(sql + "(?, ?, ?, ?, ?, ?, ?)", row)
        listed = [{"title": "Own", "released": "2020-01-01", "kind": "single", "upc": "u1", "with": ["friend"]}]
        artists.save_settings(con, AID, sp_id="me", sp_name="Avicii", sp_how="found", sp_releases=json.dumps(listed))
        credits = {"B1": {"rap": "Avicii", "crew": "Crew"}, "B2": {"rap": "Avicii"}, "E1": {"crew": "Crew"}}
        credits |= {"C1": {"second": "Avicii", "friend": "Friend"}, "F1": {}}
        credits |= {"D1": {"open": "Avicii"}, "D2": {"open": "Avicii"}}
        sql = "INSERT INTO artist_isrcs (artist, isrc, theirs, checked, credits) VALUES (?, ?, 0, '2026-01-01', ?)"
        con.executemany(sql, [(AID, isrc, json.dumps(c)) for isrc, c in credits.items()])
    assert artists.to_judge(con, AID, "2026-01-01") == ["open", "rap", "second"]
    assert set(artists.checks(con, AID).values()) == {"wait"}  # (until those profiles were looked at)
    with con:
        own = [("rap", 40), ("second", 1), ("open", 0)]
        con.executemany("INSERT INTO spotify_profiles VALUES (?, ?, '2026-01-01')", own)
    assert artists.to_judge(con, AID, "2026-01-01") == []
    found = {"deezer:2": "namesake", "deezer:3": "namesake", "deezer:7": "namesake"}
    unclear = dict.fromkeys(
        ["deezer:5", "deezer:6", "deezer:8"], "unsure"
    )  # (8: Spotify lacks it, and namesakes exist)
    assert artists.checks(con, AID) == found | unclear
    monkeypatch.setattr(artists, "ASK", 2)  # (enough songs of one profile are worth a question)
    asks = {"deezer:5": "doubt", "deezer:6": "doubt", "deezer:8": "unsure"}
    assert artists.checks(con, AID) == found | asks
    assert artists.other_profiles(con, AID)["D1"] == ("open", "Avicii")
    choose = "INSERT OR REPLACE INTO list_choices (list_key, song_key, choice, at) VALUES (?, 'deezer:5', ?, 't')"
    with con:
        con.execute(choose, (KEY, "keep"))
    assert artists.checks(con, AID) == found | {"deezer:8": "unsure"}
    with con:
        con.execute(choose, (KEY, "out"))
    assert artists.checks(con, AID)["deezer:6"] == "namesake"
    with con:  # (nobody else of the name about: what Spotify lacks is theirs)
        con.execute("DELETE FROM artist_isrcs WHERE isrc NOT IN ('C1', 'F1')")
        con.execute("DELETE FROM artist_releases WHERE release IN ('r2', 'r3', 'r5', 'r6', 'r7')")
    assert artists.checks(con, AID) == {}
    con.close()


def test_no_question_stays_while_spotify_rests(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an update cleared Spotify's answers its questions are gone and the page says what the songs wait for,
    songs that came in stay, and the job is due once when Spotify's pause is over."""
    client = login(create_app(settings))
    client.post("/sources/follow", data={"key": KEY, "service": "artist", "url": URL, "mode": "songs"})
    run_artists(settings)
    # (their page holds no article: a form that aims at one sends nothing)
    assert 'hx-post="/sources/follow" hx-target="this"' in client.get(f"/artists/{AID}").text
    con = db.connect(settings.db_path)
    listed = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    held = "SELECT song_key, why FROM list_held WHERE list_key = ?"
    came = [r[0] for r in con.execute(listed, (KEY,))]
    first = con.execute(held, (KEY,)).fetchone()[0]
    with con:
        con.execute("UPDATE list_held SET why = 'doubt' WHERE list_key = ?", (KEY,))
    until = time.time() + 600
    monkeypatch.setitem(spotify._rest, "until", 0.0)  # (restored afterwards)
    spotify.rest(con, 600)
    monkeypatch.setattr(artists, "checks", lambda con, aid: dict.fromkeys([first, came[0]], "wait"))
    takes.sort_again(con, KEY)
    assert dict(con.execute(held, (KEY,)).fetchall())[first] == "wait"
    assert [r[0] for r in con.execute(listed, (KEY,))] == came
    page = client.get(f"/artists/{AID}").text
    assert "1 song waits for Spotify. It lets Echolot ask again at" in page and "for you" not in page
    assert not job.waits(con)
    monkeypatch.setattr(job.spotify, "resting_until", lambda con: until - 602)  # (db.now() has whole seconds)
    with con:
        con.execute("UPDATE jobs SET started = ?", (db.now(),))
        con.execute("INSERT OR IGNORE INTO jobs (name, started) VALUES ('artists', ?)", (db.now(),))
    assert not job.waits(con)  # (it ran since)
    with con:
        con.execute("UPDATE jobs SET started = '2026-01-01T00:00:00' WHERE name = 'artists'")
    assert job.waits(con)
    con.close()


def lists_snapshot(con) -> str:
    return con.execute("SELECT snapshot FROM lists WHERE key = ?", (KEY,)).fetchone()[0]


# ---------------------------------------------------------------- the pages


def test_follow_an_artist_from_search(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search shows the artists it names, each leading to their page; following one sets the rule for everyone,
    starts the job, and the card says so (and asks the Artists page to show them); a link to them on Deezer,
    Spotify or Apple Music shows their card."""
    found = [{"id": AID, "name": "Avicii", "picture": "p", "fans": 9, "releases": 3, "url": URL}]
    found += [{"id": "2", "name": "Avicii Tribute Band", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    found += [{"id": "3", "name": "Someone Else", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    found += [{"id": "4", "name": "Avicii & Someone", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: found)
    monkeypatch.setattr(discover_page, "search", lambda *a, **k: discover_page.Found([], {}, [], 0.0, set()))
    discover_page._artist_cache.clear()
    discover_page._artists_asked.clear()
    client = login(create_app(settings))
    page = client.get("/discover/results", params={"q": "avicii", "more": 1, "only": "artists"}).text
    assert "Avicii Tribute Band" in page and "Someone" not in page and f'href="/artists/{AID}"' in page  # (no duet)
    assert page.index(">Avicii<") < page.index("Avicii Tribute Band") and "No artists found" not in page
    data = {"key": KEY, "service": "artist", "url": URL, "mode": "songs", "at": "artist", "takes": "all"}
    answer = client.post("/sources/follow", data=data, headers={"HX-Request": "true"})
    card = answer.text
    assert "Following" in card and 'value="all" checked' in card and "as-playlist" not in card
    assert answer.headers["HX-Trigger"] == "artists-changed"
    assert takes.rule_of(db.connect(settings.db_path), KEY).takes == "all"
    assert "artists" in client.app.state.worker.requested
    again = client.post("/sources/follow", data=data | {"mode": "songs"}, headers={"HX-Request": "true"}).text
    assert "Following" in again  # (followed already: nothing changes, no error)
    page = client.get("/discover/results", params={"q": f"https://www.deezer.com/en/artist/{AID}"}).text
    assert "Deezer" not in page and "Following" in page and 'Manage them under <a href="/artists">' in page
    levels = [{"title": "Levels", "released": "2011-10-28", "kind": "single", "own": True, "upc": ""}]
    monkeypatch.setattr(catalogs, "apple_releases", lambda aid: ("Avicii", levels) if aid == "298496035" else ("", []))
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: found if q.casefold() == "avicii" else [])
    monkeypatch.setattr(deezer, "albums", lambda aid: levels if aid == AID else [])
    page = client.get("/discover/results", params={"q": "https://music.apple.com/se/artist/avicii/298496035"}).text
    assert f'href="/artists/{AID}"' in page and "Following" in page
    page = client.get("/discover/results", params={"q": "music.apple.com/us/artist/nobody/1"}).text
    assert "Echolot finds no releases of that artist, so it can&#39;t follow them." in page
    monkeypatch.setattr(discover_page.spotify, "Spotify", AppSpotify)
    page = client.get("/discover/results", params={"q": f"https://open.spotify.com/artist/{SPOTIFY_ID}"}).text
    assert f'href="/artists/{AID}"' in page and f'name="spotify_id" value="{SPOTIFY_ID}"' in page
    con = db.connect(settings.db_path)
    assert [s.key for s in sources.user_lists(con, 1) if s.service == "artist"] == [KEY]
    con.close()


def test_the_artists_page(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Artists page, in the menu: those followed as cards, those followed on Spotify offered with Follow and
    No thanks (one turned down can be offered again), and the field: it finds the artists a name or a link leads
    to, those followed not again. A pasted artist link on Playlists follows them; Playlists lists no artists."""
    client = login(app := create_app(settings))
    page = client.get("/artists").text
    assert 'href="/artists" aria-current="page"' in page and "Artists you follow show up here" in page
    assert 'id="artists"' not in client.get("/sync").text
    assert login(app, "timon", admin=False).get("/artists").status_code == 200  # (every user's)
    con = db.connect(settings.db_path)
    with con:
        follows = [{"id": "s1", "name": "Kygo", "picture": None}, {"id": "s2", "name": "Nobody"}]
        artists.remember_follows(con, 1, follows, lambda a: "4768753" if a["name"] == "Kygo" else None)
    page = client.get("/artists").text
    assert "Followed on Spotify" in page and "Kygo" in page and 'value="skip"' in page
    assert "Echolot can't find 1 of them." in page
    htmx = {"HX-Request": "true"}
    section = client.post("/artists/offer", data={"choice": "skip", "spotify_id": "s1"}, headers=htmx).text
    assert "Kygo" not in section and "You turned down 1." in section
    section = client.post("/artists/offer", data={"choice": "again"}, headers=htmx).text
    assert "Kygo" in section
    r = client.post("/sources/add", data={"url": f"https://www.deezer.com/fr/artist/{AID}"}, follow_redirects=False)
    assert r.headers["location"].startswith("/artists?ok=Following+Avicii")
    assert takes.rule_of(con, KEY).takes == "own"
    page = client.get("/artists").text
    assert f'href="/artists/{AID}"' in page and 'value="own" checked' in page and 'id="artist-count">1<' in page
    assert 'id="artist-count" hx-swap-oob="true">1<' in client.get("/artists/cards").text
    found = [{"id": AID, "name": "Avicii", "picture": None, "fans": 9, "releases": 3, "url": URL}]
    found += [{"id": "2", "name": "Avicii Tribute Band", "picture": None, "fans": 1, "releases": 1, "url": "u"}]
    monkeypatch.setattr(deezer, "search_artists", lambda q, limit=10: found)
    discover_page._artist_cache.clear()
    answer = client.get("/artists/find", params={"q": "avicii"}).text
    assert "Avicii Tribute Band" in answer and f'href="/artists/{AID}"' not in answer  # (followed: not again)
    assert "You follow them already." in client.get("/artists/find", params={"q": URL}).text
    assert "Avicii Tribute Band" in client.get("/artists", params={"q": "tribute"}).text  # (without script)
    answer = client.get("/artists/find", params={"q": "https://www.deezer.com/playlist/1"}).text
    assert artist_page.NO_ARTIST in answer and client.get("/artists/find", params={"q": "a"}).text.count("<p") == 0
    con.close()


def test_an_artist_gets_no_navidrome_playlist(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Following an artist makes no Navidrome playlist, whatever is sent."""
    client = login(create_app(settings))
    htmx, data = {"HX-Request": "true"}, {"key": KEY, "service": "artist", "url": URL, "mode": "playlist"}
    client.post("/sources/follow", data=data, headers=htmx)
    con = db.connect(settings.db_path)
    mine = "SELECT user_id, playlist FROM sources WHERE key = ? ORDER BY user_id"
    assert [tuple(r) for r in con.execute(mine, (KEY,))] == [(1, 0)]
    assert "Navidrome playlist" not in client.get(f"/artists/{AID}").text
    client.post("/sources/follow", data=data, headers=htmx)  # (followed already)
    assert [tuple(r) for r in con.execute(mine, (KEY,))] == [(1, 0)]
    assert client.post(f"/artists/{AID}/settings", data={"set": "playlist", "on": "1"}).status_code == 400
    con.close()


def test_whoever_follows_first_chooses(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first to follow an artist chooses which songs come in, one who joins them shares it, and once nobody
    follows them the choice is open again."""
    monkeypatch.setattr(deezer, "albums", lambda aid: [])
    kept.clear()
    client = login(app := create_app(settings))
    other = login(app, "timon", admin=False)
    con = db.connect(settings.db_path)
    data = {"key": KEY, "service": "artist", "url": URL, "mode": "songs"}
    client.post("/sources/follow", data=data | {"takes": "main"})
    assert 'value="main" form="follow" checked disabled' not in client.get(f"/artists/{AID}").text
    assert 'value="main" checked disabled' in other.get(f"/artists/{AID}").text
    other.post("/sources/follow", data=data | {"takes": "all"})
    assert takes.rule_of(con, KEY).takes == "main"
    for who in (client, other):
        who.post("/sources/follow", data=data | {"mode": "off"})
    assert 'value="own" form="follow" checked>' in client.get(f"/artists/{AID}").text
    client.post("/sources/follow", data=data | {"takes": "all"})
    assert takes.rule_of(con, KEY).takes == "all"
    con.close()


def test_an_artists_rule_on_their_list(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving the rule sorts the list again. Of many songs left out their page lists the first LEFT_SHOWN, all on
    request, folded until then."""
    con = db.connect(settings.db_path)
    sources.add_list(con, 1, URL, playlist=False)
    sources.sync_table(con)
    run_artists(settings)
    client = login(create_app(settings))
    page = client.get(f"/artists/{AID}").text
    assert (
        'id="rule-dialog"' not in page
        and "left out by the choice of songs" in page
        and '<details class="held-left">' in page
    )
    assert 'data-remember="lists-artist"' not in client.get("/quality").text  # (no playlist)
    monkeypatch.setattr(held, "LEFT_SHOWN", 0)
    assert f'href="/artists/{AID}?left=all#held">Show all 1</a>' in client.get(f"/artists/{AID}").text
    assert "Skrillex Remix" in (page := client.get(f"/artists/{AID}?left=all").text) and 'held-left" open' in page
    assert client.post("/held/rule", data={"key": KEY, "takes": "songs"}).status_code == 400
    r = client.post("/held/rule", data={"key": KEY, "takes": "all"}, follow_redirects=False)
    assert r.status_code == 303 and takes.rule_of(con, KEY).takes == "all"
    assert con.execute("SELECT count(*) FROM list_held WHERE list_key = ?", (KEY,)).fetchone()[0] == 0
    con.close()


SPOTIFY_ID = "1vCWHaC5f2uS3yhpwWbIA6"  # Avicii's on Spotify


class AppSpotify:
    """Spotify with the app's access: two artists of the name, Avicii's with 1 album, 2 singles and 3 releases of
    others, a namesake's with one release Deezer has not (a user's: no follows)."""

    named: ClassVar[dict[str, str]] = {SPOTIFY_ID: "AVICII", "s2": "Avicii"}

    def __init__(self, con, vault, uid=None) -> None:
        pass

    def followed_artists(self) -> list[dict]:
        return []

    def search_artists(self, name: str, limit: int = 5) -> list[dict]:
        return [self.artist(aid) for aid in self.named]

    def artist(self, artist_id: str) -> dict:
        if artist_id not in self.named:
            raise spotify.SpotifyNotFound("not found")
        url = f"https://open.spotify.com/artist/{artist_id}"
        return {
            "id": artist_id,
            "name": self.named[artist_id],
            "followers": 5,
            "genres": ["edm"],
            "popularity": 1,
            "url": url,
            "picture": f"https://i.scdn.co/image/{artist_id}",
            "largest": {"url": f"https://i.scdn.co/image/large-{artist_id}", "width": 640, "height": 640},
        }

    def artist_releases(self, artist_id: str, upcs: bool = True) -> list[dict]:
        if artist_id != SPOTIFY_ID:
            return [{"title": "Sha-La-La", "released": "1976-06-05", "kind": "single", "upc": ""}]
        out = [{"title": "Levels", "released": "2011-10-28", "kind": "single", "upc": "U10" if upcs else ""}]
        out += [{"title": "True", "released": "2013-09-13", "kind": "album", "upc": "U11" if upcs else ""}]
        out += [{"title": "Hey", "released": "2014-01-01", "kind": "single", "upc": ""}]
        return out + [{"title": f"Theirs {n}", "released": "2015", "kind": "appears_on", "upc": ""} for n in range(3)]

    def release_total(self, artist_id: str) -> int:
        return len(self.artist_releases(artist_id))

    def credited(self, isrc: str) -> dict[str, str]:
        return {}

    def own_total(self, artist_id: str) -> int:
        return 0


APPLE = [("True", "2013-09-13", "album"), ("Levels", "2011-10-28", "single"), ("Hey", "2014-01-01", "single")]
OTHER_ID = "0000000000000000000002"  # another Avicii on Spotify


def test_musicbrainz_checks_their_artist_on_spotify(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MusicBrainz checks the artist on Spotify found by their name. When it knows them as another artist than
    Deezer's, every song waits for the user, who may take the one it links to Deezer's; when it knows the two as
    one, the page says so. When MusicBrainz fails, what it said stays. With no Spotify artist of their name the
    one MusicBrainz links is theirs."""
    monkeypatch.setattr(AppSpotify, "named", {SPOTIFY_ID: "AVICII", OTHER_ID: "Avicii"})
    monkeypatch.setattr(job.spotify, "Spotify", AppSpotify)
    other = f"https://open.spotify.com/artist/{OTHER_ID}"
    mb = {"pages": {URL: {"mb1"}, f"https://open.spotify.com/artist/{SPOTIFY_ID}": {"mb2"}}, "fail": False}

    def artists_of(pages: list[str]) -> dict[str, set[str]]:
        if mb["fail"]:
            raise musicbrainz.MusicBrainzError("MusicBrainz is busy")
        return {p: mb["pages"][p] for p in pages if p in mb["pages"]}

    monkeypatch.setattr(musicbrainz, "artists_of", artists_of)
    monkeypatch.setattr(musicbrainz, "pages_of", lambda mbid: [other, URL] if mbid == "mb1" else [])
    monkeypatch.setattr(deezer, "albums", lambda aid: [])
    kept.clear()
    client = login(create_app(settings))
    client.post("/sources/follow", data={"key": KEY, "service": "artist", "url": URL, "mode": "songs"})
    run_artists(settings)
    con = db.connect(settings.db_path)
    cfg = artists.settings(con, AID)
    assert (cfg["sp_id"], cfg["sp_how"], cfg["mb_how"], cfg["mb_id"], cfg["mb_spotify"]) == (
        SPOTIFY_ID,
        "found",
        "apart",
        "mb1",
        OTHER_ID,
    )
    assert con.execute("SELECT count(*) FROM list_songs WHERE list_key = ?", (KEY,)).fetchone()[0] == 0
    page = client.get(f"/artists/{AID}").text
    assert 'rel="noopener">MusicBrainz</a> knows <a href="https://open.spotify.com/artist/' in page
    assert "on Spotify as another artist, so each release waits for you." in page
    assert f'name="link" value="{other}"' in page and 'name="via" value="musicbrainz"' in page
    data = {"set": "spotify", "via": "musicbrainz", "link": other}
    client.post(f"/artists/{AID}/settings", data=data)
    cfg = artists.settings(con, AID)
    assert (cfg["sp_id"], cfg["sp_how"], cfg["mb_how"]) == (OTHER_ID, "musicbrainz", None)  # (asked again)
    mb["pages"][other] = {"mb1"}
    run_artists(settings)
    assert artists.settings(con, AID)["mb_how"] == "same"
    page = client.get(f"/artists/{AID}").text
    assert ", as MusicBrainz links them. <a" in page
    assert "MusicBrainz</a> confirms it. Songs of others with this name stay out." in page
    mb["fail"] = True
    with con:
        con.execute("UPDATE artist_settings SET mb_read = '2020-01-01'")
    run_artists(settings)
    assert artists.settings(con, AID)["mb_how"] == "same"  # (kept: asked again with the next run)
    mb["fail"] = False
    monkeypatch.setattr(AppSpotify, "search_artists", lambda self, name, limit=5: [])  # (none of their name)
    client.post(f"/artists/{AID}/settings", data={"set": "spotify"})  # (looked for again)
    run_artists(settings)
    cfg = artists.settings(con, AID)
    assert (cfg["sp_id"], cfg["sp_how"], cfg["mb_how"]) == (OTHER_ID, "musicbrainz", "same")
    con.close()
    assert artists.musicbrainz({"a", "b"}, {"a"}) == "several" and artists.musicbrainz(set(), {"a"}) == "one"
    assert artists.musicbrainz(set(), set()) == "none" and artists.spotify_of([other, other.replace("2", "3")]) is None


def test_an_artists_picture_is_chosen(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picture dialog shows each platform's picture of the artist with its size: Automatic on Spotify's (a
    user follows them there), a release cover marked, a platform without one as such. A choice shows that
    platform's picture on the page and in Search, Deezer's if it fails to load; Back to automatic shows Spotify's
    again. One who neither follows them nor is an admin may not choose."""
    from echolot.services import images

    dz = "https://cdn-images.dzcdn.net/images"
    deezers = f"{dz}/artist/abc123/250x250-000000-80-0-0.jpg"
    newest = [{"id": "10", "title": "Levels", "kind": "single", "released": "2011-10-28", "url": "d"}]
    newest[0]["cover"] = f"{dz}/cover/abc123/250x250-000000-80-0-0.jpg"  # (Deezer shows a release cover)
    monkeypatch.setattr(deezer, "albums", lambda aid: newest)
    monkeypatch.setattr(deezer, "artist", lambda aid: {"id": aid, "name": "Avicii", "picture": deezers, "fans": 9})
    monkeypatch.setattr(artist_page.spotify, "Spotify", AppSpotify)
    monkeypatch.setattr(artist_page.sc_api, "any_token", lambda con, vault: None)
    apple = [{"id": "1", "name": "Avicii", "url": "https://music.apple.com/us/artist/avicii/1"}]
    theirs = [{"title": t, "released": d, "kind": k, "own": True} for t, d, k in APPLE]
    monkeypatch.setattr(catalogs, "apple_namesakes", lambda name, country: apple)
    monkeypatch.setattr(catalogs, "apple_releases", lambda aid, country: ("Avicii", theirs))
    photo = "https://is1-ssl.mzstatic.com/image/thumb/AMCArtistImages1/v4/a/b.jpg/486x486bb.jpg"
    monkeypatch.setattr(catalogs, "apple_picture", lambda page: photo)
    monkeypatch.setattr(images, "size", lambda url: (3000, 3000) if "mzstatic" in url else (1200, 1200))
    con = db.connect(settings.db_path)
    with con:
        sql = "INSERT INTO artist_suggestions (user_id, spotify_id, name, picture, deezer_id, seen) VALUES (?, ?, ?, ?, ?, ?)"
        con.execute(sql, (1, SPOTIFY_ID, "Avicii", f"https://i.scdn.co/image/{SPOTIFY_ID}", AID, "2026-12-19"))
    kept.clear()
    client = login(app := create_app(settings))
    assert 'data-dialog="picture-dialog"' in client.get(f"/artists/{AID}").text
    dialog = client.get(f"/artists/{AID}/pictures").text
    assert "640 × 640 px" in dialog and "1200 × 1200 px" in dialog and "3000 × 3000 px" in dialog
    assert dialog.count("A release cover") == 1 and "No picture found" in dialog and "Back to automatic" not in dialog
    assert dialog.count('aria-pressed="true"') == 1 and dialog.index("Automatic") < dialog.index("Deezer")
    htmx = {"HX-Request": "true"}
    shown = client.post(f"/artists/{AID}/picture", data={"source": "deezer"}, headers=htmx).text
    chosen = f"{dz}/artist/abc123/600x600-000000-80-0-0.jpg"
    assert f'<img src="{chosen}"' in shown and 'hx-swap-oob="true"' in shown
    assert artists.pictures(con, [AID]) == {AID: chosen}
    assert "Back to automatic" in client.get(f"/artists/{AID}/pictures").text
    client.post(f"/artists/{AID}/picture", data={"source": "apple"}, headers=htmx)
    assert artists.pictures(con, [AID]) == {AID: photo.replace("486x486bb", "600x600bb")}
    assert f'data-fallback="{deezers}"' in client.get(f"/artists/{AID}").text
    other = login(app, "timon", admin=False)
    assert other.post(f"/artists/{AID}/picture", data={"source": "deezer"}).status_code == 403
    assert 'data-dialog="picture-dialog"' not in other.get(f"/artists/{AID}").text
    assert client.post(f"/artists/{AID}/picture", data={"source": "soundcloud"}).status_code == 404  # (none)
    client.post(f"/artists/{AID}/picture", data={"source": "automatic"}, headers=htmx)
    assert artists.pictures(con, [AID]) == {AID: f"https://i.scdn.co/image/{SPOTIFY_ID}"}
    con.close()


def test_an_artists_page(
    settings: Settings, login: Callable[..., TestClient], api: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An artist's page: Follow with which songs come in, their releases, then Spotify and SoundCloud (which needs a
    login). Followed: the same choice with what each step brings, and the settings everyone who follows them shares,
    changed by a follower or an admin only. Another step sorts their songs at once, from the page or a card;
    SoundCloud-only songs asks the job; a pasted profile is theirs from then on."""
    newest = [{"id": "10", "title": "Levels", "kind": "single", "released": "2011-10-28", "cover": None, "url": "d"}]
    monkeypatch.setattr(deezer, "albums", lambda aid: newest)
    monkeypatch.setattr(artist_page.spotify, "Spotify", AppSpotify)
    monkeypatch.setattr(artist_page.sc_api, "any_token", lambda con, vault: None)
    apple = [{"id": "1", "name": "Avicii", "url": "https://music.apple.com/us/artist/avicii/1"}]
    apple += [{"id": "2", "name": "AVICII", "url": "https://music.apple.com/us/artist/avicii/2"}]  # (a namesake)
    theirs = [{"title": t, "released": d, "kind": k, "own": True} for t, d, k in APPLE]
    theirs += [{"title": "Duet", "released": "2015-01-01", "kind": "single", "own": False}] * 2
    monkeypatch.setattr(catalogs, "apple_namesakes", lambda name, country: apple)
    monkeypatch.setattr(catalogs, "apple_releases", lambda aid, country: ("Avicii", theirs if aid == "1" else []))
    kept.clear()
    client = login(app := create_app(settings))
    page = client.get(f"/artists/{AID}").text
    assert "<h1>Avicii</h1>" in page and "No songs in your library yet" in page and ">Levels</span>" in page
    assert 'value="own" form="follow" checked' in page and f'href="/artists/{AID}/releases/10"' in page
    assert 'class="crumb" href="/artists"' in page and "Open on Deezer" not in page  # (the panel has every link)
    assert 'name="mode" value="songs"' in page and 'id="artist-settings"' not in page
    assert client.get("/artists/x1").status_code == 404
    panel = client.get(f"/artists/{AID}/platforms").text
    spotify_picture = f'<img src="https://i.scdn.co/image/{SPOTIFY_ID}"'
    assert spotify_picture in panel and 'id="artist-photo" hx-swap-oob="true"' in panel
    assert "https://img/avicii" in page  # (Deezer's until Spotify's is known)
    assert "1 album · 2 singles" in panel and "On 3 releases of others" in panel and "needs a login" in panel
    assert "Open on Deezer" in panel and "Open on Apple Music" in panel and "On 2 releases of others" in panel
    assert f"https://open.spotify.com/artist/{SPOTIFY_ID}" in panel and "music.apple.com/us/artist/avicii/1" in panel
    htmx = {"HX-Request": "true"}
    data = {"key": KEY, "service": "artist", "url": URL, "mode": "songs", "at": "page"}
    assert client.post("/sources/follow", data=data, headers=htmx).headers["HX-Redirect"] == f"/artists/{AID}"
    run_artists(settings)
    page = client.get(f"/artists/{AID}").text
    assert f'<img src="https://i.scdn.co/image/{SPOTIFY_ID}"' in page
    assert "Only you follow them" in page and "Guest" in page and 'id="settings-dialog"' in page
    assert "waits for you" not in page  # (First, on Early, which Spotify does not list: nobody else has the name)
    assert (
        f'Spotify lists for <a href="https://open.spotify.com/artist/{SPOTIFY_ID}"' in page
        and "AVICII</a> come in." in page
    )
    other = login(app, "timon", admin=False)
    assert other.post(f"/artists/{AID}/settings", data={"set": "takes", "takes": "all"}).status_code == 403
    assert 'value="own" checked disabled' in other.get(f"/artists/{AID}").text  # (theirs to see)
    r = client.post(f"/artists/{AID}/settings", data={"set": "takes", "takes": "all"}, headers=htmx)
    assert r.headers["HX-Trigger"] == "songs-changed"  # (the discography comes again)
    answer = r.text
    con = db.connect(settings.db_path)
    assert 'id="artist-steps"' in answer and 'value="all" checked' in answer and '<span class="n">4</span>' in answer
    assert takes.rule_of(con, KEY).takes == "all"
    card = client.post(
        f"/artists/{AID}/settings", data={"set": "takes", "takes": "main", "at": "card"}, headers=htmx
    ).text
    assert '<article class="pl on"' in card
    assert takes.rule_of(con, KEY).takes == "main" and 'value="main" checked' in card
    assert client.post(f"/artists/{AID}/settings", data={"set": "takes", "takes": "songs"}).status_code == 400
    r = client.post(f"/artists/{AID}/settings", data={"set": "soundcloud", "on": "1"}, follow_redirects=False)
    assert r.headers["location"] == f"/artists/{AID}?ok=Saved." and artists.settings(con, AID)["soundcloud"] == 1
    assert "artists" in app.state.worker.requested
    page = client.get(f"/artists/{AID}").text
    assert "Their profile is looked for with the next run." in page
    answer = client.post(f"/artists/{AID}/settings", data={"set": "profile", "link": "x"}, headers=htmx).text
    assert "SoundCloud needs a login first." in answer
    monkeypatch.setattr(artist_page.sc_api, "any_token", lambda con, vault: "token")
    found = {"id": "50", "name": "AVICII", "page_name": "avicii", "page": "https://soundcloud.com/avicii"}
    monkeypatch.setattr(artist_page.sc_api, "profile", lambda token, link: found | {"followers": 1, "uploads": 2})
    answer = client.post(f"/artists/{AID}/settings", data={"set": "profile", "link": "soundcloud.com/avicii"})
    cfg = artists.settings(con, AID)
    assert (cfg["sc_id"], cfg["sc_how"], cfg["sc_page"]) == ("50", "link", "https://soundcloud.com/avicii")
    assert ", as pasted" in client.get(f"/artists/{AID}").text
    client.post(f"/artists/{AID}/settings", data={"set": "profile"})
    assert artists.settings(con, AID)["sc_id"] is None  # (looked for again)
    answer = client.post(f"/artists/{AID}/settings", data={"set": "spotify", "link": "x"}, headers=htmx).text
    assert "That is no link to an artist on Spotify." in answer and artists.settings(con, AID)["sp_id"] == SPOTIFY_ID
    link = {"set": "spotify", "link": "https://open.spotify.com/artist/s2"}
    answer = client.post(f"/artists/{AID}/settings", data=link, headers=htmx).text
    assert (
        ", as pasted. Songs of others with this name stay out." in answer
        and (artists.settings(con, AID)["sp_how"]) == "link"
    )
    assert (
        "artists" in app.state.worker.requested
        and not con.execute("SELECT 1 FROM list_songs WHERE list_key = ?", (KEY,)).fetchone()
    )
    run_artists(settings)  # (s2 lists none of Deezer's releases: all wait for the user)
    assert "5 wait for you" in client.get(f"/artists/{AID}").text
    client.post(f"/artists/{AID}/settings", data={"set": "spotify"})
    run_artists(settings)  # (looked for again: Avicii's)
    assert (
        artists.settings(con, AID)["sp_id"] == SPOTIFY_ID and "waits for you" not in client.get(f"/artists/{AID}").text
    )
    assert client.post(f"/artists/{AID}/settings", data={"set": "x"}).status_code == 400
    con.close()


def test_finding_their_soundcloud_profile(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Their profile by its songs: a namesake's is none, one named otherwise is found by MusicBrainz's link, first
    where MusicBrainz is known to mean them, and a dead link leaves the name to find it. "Song - Name Remix" is a
    version of their song."""
    con = db.connect(settings.db_path)
    page = {"followers": 9, "uploads": 2, "page": "https://soundcloud.com/x"}
    other, theirs = ({"id": i, "name": n, "page_name": n.lower()} | page for i, n in (("1", "Avicii"), ("2", "Tim287")))
    songs = {"1": [upload("60", "Hum"), upload("61", "Ha")], "2": [upload("62", "Levels - Skrillex Remix")]}
    links = ["https://soundcloud.com/tim287", "https://www.deezer.com/artist/7"]
    asked: list[str] = []
    monkeypatch.setattr(job.sc_api, "find_users", lambda token, q: asked.append("name") or [other])
    monkeypatch.setattr(job.sc_api, "profile", lambda token, link: asked.append(link) or theirs)
    monkeypatch.setattr(job.sc_api, "uploads", lambda token, uid: songs[uid])
    monkeypatch.setattr(musicbrainz, "artists_of", lambda pages: {pages[0]: {"mb1"}})
    monkeypatch.setattr(musicbrainz, "pages_of", lambda mbid: links)
    find = lambda titles: job.find_profile(con, "token", AID, "Avicii", titles)  # noqa: E731
    assert find([]) is None and asked == []  # (nothing to tell it by)
    assert find(["Levels", "Hey Brother"])[0]["id"] == "2" and asked == ["name", links[0]]
    assert find(["Hey Brother", "Silhouettes"]) is None  # (linked, but not one song of theirs)
    names = job.upload_names(con, songs["2"], "Avicii", ["Levels"])
    assert names == [("Avicii", "Levels (Skrillex Remix)")]
    assert job.upload_names(con, songs["2"], "Avicii", ["True"]) == [("Levels", "Skrillex Remix")]
    with con:
        artists.save_settings(con, AID, mb_id="mb1", mb_how="same")
    asked.clear()
    assert find(["Levels"])[0]["id"] == "2" and asked == [links[0]]
    songs["1"].append(upload("63", "Levels"))

    def gone(token: str, link: str) -> dict:
        raise job.sc_api.SoundCloudError("SoundCloud: HTTP 404")

    monkeypatch.setattr(job.sc_api, "profile", gone)
    assert find(["Levels"])[0]["id"] == "1"
    with con:
        artists.save_settings(con, AID, mb_how="other")
    assert artists.soundcloud_of([*links, "https://soundcloud.com/another"]) is None
    con.close()


def test_a_miss_is_asked_again_soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a service has is kept an hour, a "not there" for minutes: it may have been asked too early."""
    kept.clear()
    now, asked = [1000.0], []
    monkeypatch.setattr(kept.time, "time", lambda: now[0])
    for answer in (None, {"state": "none"}, {"state": "found"}):
        kept.get("soundcloud", "7", lambda answer=answer: asked.append(answer) or answer)
        now[0] += kept.MISSED + 1
    kept.get("soundcloud", "7", lambda: asked.append("again"))
    assert asked == [None, {"state": "none"}, {"state": "found"}]
    kept.clear()
