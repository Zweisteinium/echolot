"""The Followed artists job: each artist's songs as Deezer lists them, checked on Spotify and MusicBrainz, with their
SoundCloud uploads where those count (library/artists), and the artists each user follows on Spotify, to offer."""

import contextlib
import datetime
import functools
import json
import logging
import re
import sqlite3
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs.lists import active_users, read_lists, store, store_song, unchanged
from echolot.library import artists as followed
from echolot.library import recordings, rules
from echolot.library.titles import plain_title, spotify_artists, track_names
from echolot.services import deezer as deezer_api
from echolot.services import musicbrainz, spotify
from echolot.services import soundcloud as sc_api
from echolot.settings import sources
from echolot.settings.sources import Source, sync_table

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
FULL_READ = datetime.timedelta(days=7)  # an artist's releases are listed again this often, whatever their count


def run(run: "Run") -> str:
    """The followed artists (library/artists): each one's count of releases on Deezer, one request (and of
    uploads on SoundCloud, if theirs count); a new count, or FULL_READ since their releases were last listed,
    lists them again, reads the songs of each release not read before and looks for their songs on others'
    releases. Then the artists each user follows on Spotify, offered one by one."""
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        with con:  # (what is kept of artists nobody follows any more)
            followed_now = "SELECT substr(key, ?) FROM sources WHERE service = ?"
            for table in ("artist_releases", "artist_songs", "artist_settings", "artist_isrcs"):
                sql = f"DELETE FROM {table} WHERE artist NOT IN ({followed_now})"
                con.execute(sql, (len(followed.KEY) + 1, followed.SERVICE))
        none = not any(s.service == followed.SERVICE for s in sources.followed(con))
    read = lambda con, sp, s: _fetch_artist(run, con, s)  # noqa: E731
    message = "no followed artists" if none else read_lists(run, followed.SERVICE, deezer_api.DeezerError, read)
    return message + _spotify_follows(run)


def _fetch_artist(run: "Run", con: sqlite3.Connection, s: Source) -> bool:
    """One artist's songs, if anything changed (their count of releases, FULL_READ passed, their artist on
    Spotify or what was checked there, their SoundCloud uploads or whether those count, a read by an older
    version, a release without its UPC): True if read. A full read lists their releases (each new one's songs
    kept as they come: a run that stops goes on from there) and their songs on others' releases; its snapshot
    ("<count> <day> [sc:<profile>:<uploads>] [sp:<artist>:<count>]") is stored once all were read."""
    aid = followed.artist_of(s.key) or ""
    facts = deezer_api.artist(aid)
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    parts = (row["snapshot"] or "" if row else "").split()
    count, day = [*parts, "", ""][:2]
    uploads, checked = (next((p for p in parts[2:] if p.startswith(k)), "") for k in ("sc", "sp"))
    today = datetime.date.today()
    since = (today - datetime.date.fromisoformat(day)) if day else FULL_READ
    known = followed.settings(con, aid)["name"] is not None  # (else read by an older version: not beyond releases)
    upcs = not con.execute("SELECT 1 FROM artist_releases WHERE artist = ? AND upc IS NULL", (aid,)).fetchone()
    full = not (row and row["fetched"] and known and upcs and count == str(facts["releases"]) and since < FULL_READ)
    name, complete = facts["name"], True
    if full:  # (their songs on others' releases after their releases: those it skips)
        complete = _read_releases(run, con, aid, name) and _read_appearances(run, con, aid, name)
    sp, looked = _artist_spotify(run, con, aid, name, full)  # (after their songs: which of them it vouches for)
    sc, read = _artist_uploads(run, con, aid, name, full)  # (after that: whose profile shares their songs)
    if there := facts["picture"]:  # (a chosen Deezer picture follows a new one there)
        followed.seen_picture(con, aid, "deezer", deezer_api.sized(there, 600), deezer_api.sized(there, 1800))
    picture = followed.pictures(con, [aid]).get(aid) or facts["picture"]  # (Deezer's may be a namesake's)
    if not full and sc == uploads and sp == checked and not read and not looked:
        with con:
            unchanged(con, s.key, s.title or name, picture)
        return False
    chosen = _artist_songs(con, aid)
    with con:
        followed.save_settings(con, aid, name=name)  # (whose versions are theirs: takes.split)
        for x in chosen:
            names = list(dict.fromkeys([x["artist"] or name, name]))  # (a song by another main artist names both)
            meta = {"album": x["album"], "length": x["length"], "isrc": x["isrc"], "released": x["released"]}
            meta |= {"track": x["position"], "tracks": x["tracks"], "disc": x["disc"], "artists": json.dumps(names)}
            url, service = x.get("url") or TRACK + x["id"], x.get("service") or "deezer"
            store_song(con, followed.song_key(x), service, artist=names[0], title=x["title"], url=url, **meta)
    snapshot = " ".join(filter(None, [str(facts["releases"]), today.isoformat() if full else day, sc, sp]))
    added = {followed.song_key(x): x["released"] for x in chosen}
    store(con, s, list(added), name, picture, snapshot if complete else None, added=added)
    if any(x.get("service") == "soundcloud" for x in chosen):
        run.after.add("soundcloud")  # (an upload comes from SoundCloud itself)
    return True


def _artist_songs(con: sqlite3.Connection, aid: str) -> list[dict[str, Any]]:
    """An artist's songs (artists.songs_of) from their releases as read and their songs beyond them (their
    uploads only if those count), preferring songs Echolot knows."""
    rows = followed.rows_of(con, aid, followed.sources_of(con, aid))
    songs = [x for r in rows for x in (json.loads(r["songs"]) if isinstance(r["songs"], str) else r["songs"])]
    keys = json.dumps([followed.song_key(x) for x in songs])
    isrcs = json.dumps([recordings.isrc_key(x["isrc"]) for x in songs if x["isrc"]])
    known = {r[0] for r in con.execute(f"SELECT key FROM songs WHERE key IN ({EACH})", (keys,))}
    had = {r[0] for r in con.execute(f"SELECT {ISRC} FROM songs WHERE {ISRC} IN ({EACH})", (isrcs,))}
    return followed.songs_of(rows, known, had)


def _read_appearances(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """Their songs on others' releases: Deezer's search by their name (deezer.SEARCHED songs at most; a very
    known artist's fill it with covers) and their top songs (some on releases their list of releases lacks),
    each song not on a release of theirs looked at once (artists.appearance: one Deezer credits them on) into
    artist_songs. True if every one was. (A song whose title alone names them, "Song (<Artist> Remix)" without
    Deezer's credit, stays out: it may be another's cover of it.)"""
    try:
        found = deezer_api.search_tracks(name) + deezer_api.top(aid)
    except deezer_api.DeezerError as e:
        log.info("artist %s, their songs on others' releases: %s", aid, e)
        return False
    return _keep_appearances(run, con, aid, name, found)[0]


def _keep_appearances(run: "Run", con: sqlite3.Connection, aid: str, name: str, hits: list[dict]) -> tuple[bool, bool]:
    """Look at each song found (deezer.search_tracks) not on a release of theirs once (artists.appearance) and
    keep it in artist_songs. Returns whether every one was looked at and whether one of theirs was new."""
    mine = {r[0] for r in con.execute("SELECT release FROM artist_releases WHERE artist = ?", (aid,))}
    seen = {r[0] for r in con.execute("SELECT id FROM artist_songs WHERE artist = ? AND source = 'deezer'", (aid,))}
    new = [h for h in {h["id"]: h for h in hits}.values() if h["release"] not in mine and h["id"] not in seen]
    failed, theirs = 0, False
    for n, hit in enumerate(new):
        if run.stop.is_set():
            return False, theirs
        if len(new) > 1:
            run.say(f"{name}: songs on others' releases, {n + 1} of {len(new)}")
        try:
            song = followed.appearance(aid, deezer_api.track(hit["id"]))
        except deezer_api.DeezerError as e:
            log.info("artist %s, track %s: %s", aid, hit["id"], e)
            failed += 1
            continue
        theirs |= song is not None
        row = (aid, "deezer", hit["id"], song is not None, json.dumps(song) if song else None)
        with con:
            con.execute("INSERT OR REPLACE INTO artist_songs VALUES (?, ?, ?, ?, ?)", row)
    return not failed, theirs


NAMED = 25  # songs a search by name and title lists (the song itself, its other releases, namesakes' songs)
NAMED_PER_RUN = 50  # songs of their artist on Spotify looked for on Deezer per run at most


def _read_named(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """Look for the songs their artist on Spotify is credited on that no song of theirs from Deezer carries
    (artists.unknown) on Deezer by name and title, NAMED_PER_RUN at most (a search by a name that is also a
    phrase, "Mixed Feelings", lists others' songs of that title). Each found is looked at like their songs on
    others' releases (_keep_appearances). True if one of theirs was new."""
    theirs = False
    for title in followed.unknown(con, aid)[:NAMED_PER_RUN]:
        if run.stop.is_set():
            break
        try:
            hits = deezer_api.search_tracks(f"{name} {title}", NAMED)
        except deezer_api.DeezerError as e:
            log.info("artist %s, %r on Deezer: %s", aid, title, e)
            continue
        theirs |= _keep_appearances(run, con, aid, name, hits)[1]
    return theirs


ISRCS_PER_RUN = 200  # recordings of an artist looked up on Spotify per run at most (the rest wait for the next)
PROFILE_READ = datetime.timedelta(days=30)  # another profile's releases are counted again this often
MB_READ = datetime.timedelta(days=30)  # what MusicBrainz says of a followed artist is asked again this often


def picture_chosen(con: sqlite3.Connection, aid: str, picture: str) -> None:
    """A followed artist's list shows the picture chosen of them at once (else at their next read)."""
    with con:
        con.execute("UPDATE lists SET cover_url = ? WHERE key = ?", (picture, followed.key_of(aid)))


def _artist_spotify(run: "Run", con: sqlite3.Connection, aid: str, name: str, full: bool) -> tuple[str, bool]:
    """Their artist on Spotify, whose releases vouch for Deezer's (artists.checks): the one known, else looked for
    (_find_artist, else the one MusicBrainz links: _linked; again at a full read if none was found), checked on
    MusicBrainz (_artist_musicbrainz). Their releases there are read again when Spotify's
    count changed, at a full read or after FULL_READ (and their songs there Deezer's search missed looked for:
    _read_named), and then the recordings no release vouches for are looked up (artists.to_look_up). Their
    picture there is theirs here (sp_picture), asked again after FULL_READ. Returns the
    snapshot's part (sp:<artist>:<count>; sp: none found; '' without a Spotify app) and whether anything changed.
    When Spotify fails or rests, what was read stays."""
    cfg, today = followed.settings(con, aid), datetime.date.today()
    try:
        sp = spotify.Spotify(con, run.vault)
    except spotify.SpotifyError:  # (no Spotify app: nothing is checked)
        with con:
            followed.save_settings(con, aid, sp_how="off")
        return "", cfg["sp_how"] != "off"
    kept = "sp" if cfg["sp_how"] in ("none", "absent") else ""
    kept = f"sp:{cfg['sp_id']}:{cfg['sp_count']}" if cfg["sp_id"] else kept
    changed = cfg["sp_how"] == "off"
    try:
        if not cfg["sp_id"] and (cfg["sp_how"] in (None, "off") or full):
            found, how = _find_artist(con, sp, aid, name), "found"
            if found is None and (linked := _linked(aid)):
                with contextlib.suppress(spotify.SpotifyNotFound):  # (a link MusicBrainz still has)
                    found, how = sp.artist(linked), "musicbrainz"
            facts = {"sp_id": found["id"], "sp_name": found["name"], "sp_how": how} if found else {"sp_how": "none"}
            facts |= {"sp_picture": found["picture"] or ""} if found else {}
            if found is None and not followed.namesakes(name, sp.search_artists(name, limit=10)):
                facts["sp_how"] = "absent"  # (nobody there to check them against)
            with con:
                followed.save_settings(con, aid, **(dict.fromkeys(followed.SPOTIFY) | facts))
            changed |= cfg["sp_id"] != (found and found["id"]) or cfg["sp_how"] != facts["sp_how"]
            cfg = followed.settings(con, aid)
        if not cfg["sp_id"]:
            return "sp", changed
        stale = not cfg["sp_read"] or today - datetime.date.fromisoformat(cfg["sp_read"]) >= FULL_READ
        if not cfg["sp_name"] or cfg["sp_picture"] is None or stale:  # (a link's name, their picture as it is now)
            about = sp.artist(cfg["sp_id"])
            facts = {"sp_name": cfg["sp_name"] or about["name"], "sp_picture": about["picture"] or ""}
            with con:
                followed.save_settings(con, aid, **facts)
        changed |= _artist_musicbrainz(con, aid, cfg["sp_id"])  # (before the look-ups: none while disputed)
        count = sp.release_total(cfg["sp_id"])
        if cfg["sp_releases"] is None or full or stale or count != cfg["sp_count"]:
            listed = json.dumps(sp.artist_releases(cfg["sp_id"]))
            changed |= listed != cfg["sp_releases"]
            with con:
                followed.save_settings(con, aid, sp_releases=listed, sp_count=count, sp_read=today.isoformat())
            changed |= _read_named(run, con, aid, name)  # (before the look-up: Spotify vouches for what it finds)
        changed |= _look_up(run, con, sp, aid, name, cfg["sp_id"])
    except spotify.SpotifyError as e:
        log.info("artist %s, Spotify: %s", aid, e)
        return kept, changed
    return f"sp:{cfg['sp_id']}:{count}", changed


def _linked(aid: str) -> str | None:
    """The Spotify artist MusicBrainz links to their Deezer page, when it knows that page as one artist with one
    Spotify artist (artists.spotify_of); None otherwise, or when MusicBrainz fails."""
    page = deezer_api.artist_url(aid)
    try:
        ids = musicbrainz.artists_of([page]).get(page, set())
        return followed.spotify_of(musicbrainz.pages_of(min(ids))) if len(ids) == 1 else None
    except musicbrainz.MusicBrainzError as e:
        log.info("artist %s, MusicBrainz: %s", aid, e)
        return None


def _artist_musicbrainz(con: sqlite3.Connection, aid: str, sp_id: str) -> bool:
    """What MusicBrainz says of their Deezer page and their artist on Spotify (artists.musicbrainz), asked again
    after MB_READ (and when their artist on Spotify changes: its settings are forgotten then); and where the two
    are not one, the Spotify artist it links to Deezer's (mb_spotify). True if what it says changed. When
    MusicBrainz fails, what it said stays, and it is asked with the next run."""
    cfg, today = followed.settings(con, aid), datetime.date.today()
    if cfg["mb_read"] and today - datetime.date.fromisoformat(cfg["mb_read"]) < MB_READ:
        return False
    deezer_page, spotify_page = deezer_api.artist_url(aid), f"https://open.spotify.com/artist/{sp_id}"
    try:
        linked = musicbrainz.artists_of([deezer_page, spotify_page])
        theirs, other = linked.get(deezer_page, set()), linked.get(spotify_page, set())
        how = followed.musicbrainz(theirs, other)
        pages = musicbrainz.pages_of(min(theirs)) if len(theirs) == 1 and how != "same" else []
    except musicbrainz.MusicBrainzError as e:
        log.info("artist %s, MusicBrainz: %s", aid, e)
        return False
    mb_id = min(theirs) if len(theirs) == 1 else min(other) if len(other) == 1 else None
    offered = followed.spotify_of(pages)
    facts = {"mb_id": mb_id, "mb_how": how, "mb_spotify": offered if offered != sp_id else None}
    with con:
        followed.save_settings(con, aid, **facts, mb_read=today.isoformat())
    return (cfg["mb_how"], cfg["mb_spotify"]) != (how, facts["mb_spotify"])


def _find_artist(con: sqlite3.Connection, sp: spotify.Spotify, aid: str, name: str) -> dict[str, Any] | None:
    """Their artist on Spotify: of those of their name, the one sharing the most releases with Deezer's
    (artists.best)."""
    releases = [
        dict(r) for r in con.execute("SELECT title, released, upc FROM artist_releases WHERE artist = ?", (aid,))
    ]
    candidates = followed.namesakes(name, sp.search_artists(name, limit=10))
    shared = [followed.shared(releases, sp.artist_releases(c["id"], upcs=False)) for c in candidates]
    return followed.best(candidates, shared)


def _look_up(run: "Run", con: sqlite3.Connection, sp: spotify.Spotify, aid: str, name: str, artist: str) -> bool:
    """Look up on Spotify whether it credits their `artist` on the recordings no release vouches for, ISRCS_PER_RUN
    at most (artist_isrcs; one found not theirs again after FULL_READ), and how many releases of their own the
    other profiles of their name have that it credits instead (spotify_profiles). True if any was."""
    today = datetime.date.today()
    left = lambda: followed.to_look_up(con, aid, (today - FULL_READ).isoformat())  # noqa: E731
    todo, asked = left(), 0
    while todo and asked < ISRCS_PER_RUN and not run.stop.is_set():
        asked += 1
        if asked > 1 or len(todo) > 1:
            run.say(f"{name}: songs checked on Spotify, {asked} of {asked + len(todo) - 1}")
        credits = sp.credited(todo[0])
        theirs = artist in credits
        with con:
            row = (aid, todo[0], int(theirs), today.isoformat(), json.dumps(credits, ensure_ascii=False))
            sql = "INSERT OR REPLACE INTO artist_isrcs (artist, isrc, theirs, checked, credits) VALUES (?, ?, ?, ?, ?)"
            con.execute(sql, row)
        todo = left() if theirs else todo[1:]  # (the rest of its release may count with it now: artists.doubts)
    others = followed.to_judge(con, aid, (today - PROFILE_READ).isoformat())
    for profile in others:
        own = sp.own_total(profile)
        with con:
            row = (profile, own, today.isoformat())
            con.execute("INSERT OR REPLACE INTO spotify_profiles (id, own, read) VALUES (?, ?, ?)", row)
    return asked > 0 or bool(others)


def _artist_uploads(run: "Run", con: sqlite3.Connection, aid: str, name: str, full: bool) -> tuple[str, bool]:
    """Their SoundCloud uploads, if those count (artist_settings): the profile found (artists.profiles and
    same_profile) unless known, and its uploads read again when their count changed, at a full read or after
    FULL_READ (one request otherwise). Returns the snapshot's part (sc:<profile>:<uploads>; sc: none found;
    '' off) and whether the uploads were read. Without a SoundCloud login, or when SoundCloud fails, what was
    read stays."""
    cfg = followed.settings(con, aid)
    if not cfg["soundcloud"]:
        return "", False
    kept = f"sc:{cfg['sc_id']}:{cfg['sc_uploads']}" if cfg["sc_id"] else "sc"
    token = sc_api.any_token(con, run.vault)
    if not token or (not cfg["sc_id"] and cfg["sc_how"] == "none" and not full):  # (none found: again when full)
        return kept, False
    try:
        listed = None
        if not cfg["sc_id"]:
            found = find_profile(con, token, aid, name, followed.titles(con, aid))
            with con:
                if found is None:
                    followed.save_settings(con, aid, sc_how="none")
                    return "sc", False
                profile, listed = found
                page = {"sc_page": profile["page"], "sc_name": profile["name"], "sc_how": "found"}
                followed.save_settings(con, aid, sc_id=profile["id"], **page)
            cfg = followed.settings(con, aid)
        now = sc_api.user(token, cfg["sc_id"])
        stale = not cfg["sc_read"] or datetime.date.today() - datetime.date.fromisoformat(cfg["sc_read"]) >= FULL_READ
        if listed is None and (full or stale or now["uploads"] != cfg["sc_uploads"]):
            listed = sc_api.uploads(token, cfg["sc_id"])
    except sc_api.SoundCloudError as e:
        log.info("artist %s, SoundCloud: %s", aid, e)
        return kept, False
    if listed is not None:
        _keep_uploads(con, aid, name, listed)
        with con:
            followed.save_settings(con, aid, sc_uploads=now["uploads"], sc_read=datetime.date.today().isoformat())
    return f"sc:{cfg['sc_id']}:{now['uploads']}", listed is not None


def find_profile(
    con: sqlite3.Connection, token: str, aid: str, name: str, titles: list[str]
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Their SoundCloud profile and its uploads: the one MusicBrainz is known to link them to, else of those named as
    them the most followed one, else the one MusicBrainz links to their Deezer page. Its uploads share songs with
    theirs (`titles`; artists.same_profile). None if there is none."""

    def named() -> Iterator[dict[str, Any]]:
        yield from followed.profiles(name, sc_api.find_users(token, name))

    def linked() -> Iterator[dict[str, Any]]:
        if profile := _linked_profile(con, token, aid):
            yield profile

    if not titles:
        return None
    seen: set[str] = set()
    for source in (linked, named) if followed.settings(con, aid)["mb_id"] else (named, linked):
        for profile in source():
            if profile["id"] in seen and source is named:
                continue
            seen.add(profile["id"])
            listed = sc_api.uploads(token, profile["id"])
            theirs = [title for _, title in upload_names(con, listed, name, titles)]
            if followed.same_profile(titles, theirs, source is linked):
                return profile, listed
    return None


def _linked_profile(con: sqlite3.Connection, token: str, aid: str) -> dict[str, Any] | None:
    """The SoundCloud profile MusicBrainz links an artist to: the artist it knows them as (artists.musicbrainz), or
    not asked yet the one it links to their Deezer page. None when it disputes them or links none, when the profile
    is gone or MusicBrainz fails."""
    cfg, page = followed.settings(con, aid), deezer_api.artist_url(aid)
    if cfg["mb_how"] not in (None, "same"):
        return None
    try:
        ids = {cfg["mb_id"]} if cfg["mb_id"] else musicbrainz.artists_of([page]).get(page, set())
        link = followed.soundcloud_of(musicbrainz.pages_of(min(ids))) if len(ids) == 1 else None
        return sc_api.profile(token, link) if link else None
    except (musicbrainz.MusicBrainzError, sc_api.SoundCloudError) as e:
        log.info("artist %s, SoundCloud by MusicBrainz: %s", aid, e)
        return None


def upload_names(
    con: sqlite3.Connection, tracks: list[dict[str, Any]], name: str, titles: Iterable[str]
) -> list[tuple[str, str]]:
    """The uploads of an artist's profile named as other SoundCloud songs are (track_names): artist and title, the
    artist as Deezer names them when it is them ("DURDENHAUER" -> "Durdenhauer"), the title without what names
    no version (plain_title: "Great Spirit [A State Of Trance 793] **TOTW**" is their song "Great Spirit"). "Song - Name
    Remix" is a version of their song when it is one of `titles`, not a song by an artist "Song"."""
    known, out = spotify_artists(con), []
    songs = {followed.core_of(t) for t in titles} - {"", followed.core_of(name)}
    for t in tracks:
        artist, title = track_names(con, t["uploader"], t["artist"], t["title"], known)
        title = plain_title(STARRED.sub("", title)) or title
        if (
            followed.core_of(artist) in songs
            and set(rules.words(title).split()) & followed.MARKERS
            and "(" not in title
        ):
            artist, title = name, f"{artist} ({title})"
        out.append(((name if rules.artist_key(artist) == rules.artist_key(name) else artist), title))
    return out


STARRED = re.compile(r"\s*\*\*[^*]+\*\*")  # "**TOTW**"


def _keep_uploads(con: sqlite3.Connection, aid: str, name: str, listed: list[dict[str, Any]]) -> None:
    """A profile's uploads as read into artist_songs (theirs unless SoundCloud only previews it); those gone
    from it go."""
    rows = []
    for t, named in zip(listed, upload_names(con, listed, name, followed.titles(con, aid)), strict=True):
        song = followed.upload(t, *named)
        rows.append((aid, "soundcloud", t["id"], song is not None, json.dumps(song) if song else None))
    with con:
        con.execute("DELETE FROM artist_songs WHERE artist = ? AND source = 'soundcloud'", (aid,))
        con.executemany("INSERT INTO artist_songs VALUES (?, ?, ?, ?, ?)", rows)


EACH = "SELECT value FROM json_each(?)"
ISRC = "upper(replace(isrc, '-', ''))"  # (as recordings.isrc_key, and indexed: songs_isrc)
TRACK = "https://www.deezer.com/track/"


def _read_releases(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """List an artist's releases, forget those gone, read each new one's songs of theirs into artist_releases.
    True if every release was read."""
    listed = deezer_api.releases(aid, name)
    have = dict(con.execute("SELECT release, upc FROM artist_releases WHERE artist = ?", (aid,)).fetchall())
    gone = have.keys() - {r["id"] for r in listed}
    with con:
        con.executemany("DELETE FROM artist_releases WHERE artist = ? AND release = ?", [(aid, r) for r in gone])
    new, failed = [r for r in listed if r["id"] not in have or have[r["id"]] is None], 0  # (or read without its UPC)
    for n, r in enumerate(new):
        if run.stop.is_set():
            return False
        if len(new) > 1:
            run.say(f"{name}: release {n + 1} of {len(new)}")
        try:
            facts = deezer_api.release(r["id"])  # (its UPC, and its day where only the search found it)
            r = r | {"upc": facts["upc"]} | ({"released": facts["released"]} if r["released"] is None else {})
            if r["id"] in have:
                with con:
                    con.execute(UPC, (r["upc"], aid, r["id"]))
                continue
            songs = followed.of_release(aid, name, r["kind"], deezer_api.release_songs(r["id"]))
        except deezer_api.DeezerError as e:
            log.info("artist %s, release %s: %s", aid, r["id"], e)
            failed += 1
            continue
        row = (aid, r["id"], r["title"], r["kind"], r["released"], json.dumps(songs), r["upc"])
        with con:
            sql = "INSERT OR REPLACE INTO artist_releases (artist, release, title, kind, released, songs, upc) VALUES "
            con.execute(sql + "(?, ?, ?, ?, ?, ?, ?)", row)
    return not failed


UPC = "UPDATE artist_releases SET upc = ? WHERE artist = ? AND release = ?"
FOLLOWS = "artist_follows:"  # meta + user id: when the artists they follow on Spotify were read, or NO_PERMISSION
NO_PERMISSION = "no permission"  # their Spotify login is from before Echolot asked for their follows


def _spotify_follows(run: "Run") -> str:
    """The artists each user follows on Spotify, kept as suggestions (artists.remember_follows): those Spotify
    lists, matched to Deezer by name. A login from before Echolot asked for them is noted (FOLLOWS)."""
    con = run.connect()
    new = 0
    try:
        for uid in active_users(con):
            if run.stop.is_set():
                break
            try:
                sp = spotify.Spotify(con, run.vault, uid)
                follows = sp.followed_artists()
            except spotify.SpotifyResting:
                break
            except spotify.SpotifyScope:
                with con:
                    db.set_meta(con, f"{FOLLOWS}{uid}", NO_PERMISSION)
                continue
            except spotify.SpotifyError as e:  # (not connected)
                log.info("spotify follows of user %s: %s", uid, e)
                continue
            find = functools.partial(_deezer_artist, run, sp)
            with con:
                new += followed.remember_follows(con, uid, follows, find)
                db.set_meta(con, f"{FOLLOWS}{uid}", db.now())
    finally:
        con.close()
    return f"; {new} artists followed on Spotify to look at" if new else ""


def _deezer_artist(run: "Run", sp: spotify.Spotify, artist: dict[str, Any]) -> str | None:
    """The Deezer id of an artist followed on Spotify (id, name): of Deezer's artists of their name, the one
    sharing the most releases with them (artists.best); LookupError when Deezer or Spotify did not answer, or
    the run stops (looked up next time)."""
    if run.stop.is_set():
        raise LookupError("stopped")
    try:
        candidates = followed.namesakes(artist["name"], deezer_api.search_artists(artist["name"]))
        theirs = sp.artist_releases(artist["id"], upcs=False) if candidates else []
        found = followed.best(candidates, [followed.shared(deezer_api.albums(c["id"]), theirs) for c in candidates])
    except (deezer_api.DeezerError, spotify.SpotifyError) as e:
        raise LookupError(str(e)) from e
    return found["id"] if found else None
