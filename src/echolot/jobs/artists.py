"""The Followed artists job: each artist's songs from Deezer, checked on Spotify and MusicBrainz, with SoundCloud
uploads where those count, and the artists each user follows on Spotify, to offer."""

import contextlib
import datetime
import functools
import json
import logging
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs.lists import active_users, read_lists, store, store_song, unchanged
from echolot.library import artists as followed
from echolot.library import recordings, rules, takes
from echolot.library.titles import plain_title, spotify_artists, track_names
from echolot.services import deezer as deezer_api
from echolot.services import musicbrainz, spotify
from echolot.services import soundcloud as sc_api
from echolot.settings import sources
from echolot.settings.sources import Source, sync_table

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
FULL_READ = datetime.timedelta(days=7)  # releases are listed again this often, whatever their count


def run(run: "Run") -> str:
    """One request per artist (and per SoundCloud profile). A new release count, or FULL_READ, lists their releases
    again."""
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        with con:  # kept data of artists nobody follows any more
            followed_now = "SELECT substr(key, ?) FROM sources WHERE service = ?"
            for table in ("artist_releases", "artist_songs", "artist_settings", "artist_isrcs"):
                sql = f"DELETE FROM {table} WHERE artist NOT IN ({followed_now})"
                con.execute(sql, (len(followed.KEY) + 1, followed.SERVICE))
        keys = [s.key for s in sources.followed(con) if s.service == followed.SERVICE]
        for key in keys:  # also while Spotify rests: no question from before an update stays
            takes.sort_again(con, key)
    read = lambda con, sp, s: _fetch_artist(run, con, s)  # noqa: E731
    message = "no followed artists" if not keys else read_lists(run, followed.SERVICE, deezer_api.DeezerError, read)
    return message + _spotify_follows(run)


def waits(con: sqlite3.Connection) -> bool:
    """Songs wait for Spotify, and the pause it asked for ended since the last run."""
    until = spotify.resting_until(con)
    last = con.execute("SELECT started FROM jobs WHERE name = 'artists'").fetchone()
    if until > time.time() or not last or datetime.datetime.fromisoformat(last[0]).timestamp() >= until:
        return False
    sql = "SELECT 1 FROM list_held WHERE why = ? AND list_key LIKE ?"
    return con.execute(sql, (takes.WAIT, followed.KEY + "%")).fetchone() is not None


def _fetch_artist(run: "Run", con: sqlite3.Connection, s: Source) -> bool:
    """True if read. A full read lists releases and appearances, and new releases are kept as they come, so a
    stopped run
    goes on. The snapshot "<count> <day> [sc:<profile>:<uploads>] [sp:<artist>:<count>]" is stored once all were
    read."""
    aid = followed.artist_of(s.key) or ""
    facts = deezer_api.artist(aid)
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    parts = (row["snapshot"] or "" if row else "").split()
    count, day = [*parts, "", ""][:2]
    uploads, checked = (next((p for p in parts[2:] if p.startswith(k)), "") for k in ("sc", "sp"))
    today = datetime.date.today()
    since = (today - datetime.date.fromisoformat(day)) if day else FULL_READ
    known = followed.settings(con, aid)["name"] is not None  # else read by an older version
    upcs = not con.execute("SELECT 1 FROM artist_releases WHERE artist = ? AND upc IS NULL", (aid,)).fetchone()
    full = not (row and row["fetched"] and known and upcs and count == str(facts["releases"]) and since < FULL_READ)
    name, complete = facts["name"], True
    if full:  # after their releases, which it skips
        complete = _read_releases(run, con, aid, name) and _read_appearances(run, con, aid, name)
    sp, looked = _artist_spotify(run, con, aid, name, full)  # after their songs: which of them it vouches for
    sc, read = _artist_uploads(run, con, aid, name, full)  # after that: whose profile shares their songs
    if there := facts["picture"]:  # a chosen Deezer picture follows a new one there
        followed.seen_picture(con, aid, "deezer", deezer_api.sized(there, 600), deezer_api.sized(there, 1800))
    picture = followed.pictures(con, [aid]).get(aid) or facts["picture"]  # Deezer's may be a namesake's
    if not full and sc == uploads and sp == checked and not read and not looked:
        with con:
            unchanged(con, s.key, s.title or name, picture)
        return False
    chosen = _artist_songs(con, aid)
    with con:
        followed.save_settings(con, aid, name=name)  # takes.split needs whose versions are theirs
        for x in chosen:
            names = list(dict.fromkeys([x["artist"] or name, name]))  # a song by another main artist names both
            meta = {"album": x["album"], "length": x["length"], "isrc": x["isrc"], "released": x["released"]}
            meta |= {"track": x["position"], "tracks": x["tracks"], "disc": x["disc"], "artists": json.dumps(names)}
            url, service = x.get("url") or TRACK + x["id"], x.get("service") or "deezer"
            store_song(con, followed.song_key(x), service, artist=names[0], title=x["title"], url=url, **meta)
    snapshot = " ".join(filter(None, [str(facts["releases"]), today.isoformat() if full else day, sc, sp]))
    added = {followed.song_key(x): x["released"] for x in chosen}
    store(con, s, list(added), name, picture, snapshot if complete else None, added=added)
    if any(x.get("service") == "soundcloud" for x in chosen):
        run.after.add("soundcloud")
    return True


def _artist_songs(con: sqlite3.Connection, aid: str) -> list[dict[str, Any]]:
    """Releases plus appearances (uploads only if those count), preferring songs Echolot knows."""
    rows = followed.rows_of(con, aid, followed.sources_of(con, aid))
    songs = [x for r in rows for x in (json.loads(r["songs"]) if isinstance(r["songs"], str) else r["songs"])]
    keys = json.dumps([followed.song_key(x) for x in songs])
    isrcs = json.dumps([recordings.isrc_key(x["isrc"]) for x in songs if x["isrc"]])
    known = {r[0] for r in con.execute(f"SELECT key FROM songs WHERE key IN ({EACH})", (keys,))}
    had = {
        r[0] for r in con.execute(f"SELECT {recordings.ISRC} FROM songs WHERE {recordings.ISRC} IN ({EACH})", (isrcs,))
    }
    return followed.songs_of(rows, known, had)


def _read_appearances(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """Search by name plus top songs (some are on releases their release list lacks), each credited song into
    artist_songs.
    True if every one was looked at. A title that names them without Deezer's credit stays out: may be another's
    cover."""
    try:
        found = deezer_api.search_tracks(name) + deezer_api.top(aid)
    except deezer_api.DeezerError as e:
        log.info("artist %s, their songs on others' releases: %s", aid, e)
        return False
    return _keep_appearances(run, con, aid, name, found)[0]


def _keep_appearances(run: "Run", con: sqlite3.Connection, aid: str, name: str, hits: list[dict]) -> tuple[bool, bool]:
    """Returns whether every hit was looked at and whether one of theirs was new."""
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


NAMED = 25  # songs a search by name and title lists
NAMED_PER_RUN = 50


def _read_named(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """Search Deezer for songs Spotify credits them on that none of theirs carries. True if one of theirs was new."""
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


ISRCS_PER_RUN = 200
PROFILE_READ = datetime.timedelta(days=30)  # another profile's releases are counted again this often
MB_READ = datetime.timedelta(days=30)


def picture_chosen(con: sqlite3.Connection, aid: str, picture: str) -> None:
    """Show a chosen picture in their list at once, not only at the next read."""
    with con:
        con.execute("UPDATE lists SET cover_url = ? WHERE key = ?", (picture, followed.key_of(aid)))


def _artist_spotify(run: "Run", con: sqlite3.Connection, aid: str, name: str, full: bool) -> tuple[str, bool]:
    """Their artist on Spotify vouches for Deezer's releases: found, checked on MusicBrainz, and recordings no
    release
    vouches for looked up. Returns the snapshot part (sp:<artist>:<count>, sp: none found, '' without a Spotify
    app)
    and whether anything changed. When Spotify fails or rests, what was read stays."""
    cfg, today = followed.settings(con, aid), datetime.date.today()
    try:
        sp = spotify.Spotify(con, run.vault)
    except spotify.SpotifyError:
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
                with contextlib.suppress(spotify.SpotifyNotFound):  # a link MusicBrainz still has
                    found, how = sp.artist(linked), "musicbrainz"
            facts = {"sp_id": found["id"], "sp_name": found["name"], "sp_how": how} if found else {"sp_how": "none"}
            facts |= {"sp_picture": found["picture"] or ""} if found else {}
            if found is None and not followed.namesakes(name, sp.search_artists(name, limit=10)):
                facts["sp_how"] = "absent"  # nobody there to check them against
            with con:
                followed.save_settings(con, aid, **(dict.fromkeys(followed.SPOTIFY) | facts))
            changed |= cfg["sp_id"] != (found and found["id"]) or cfg["sp_how"] != facts["sp_how"]
            cfg = followed.settings(con, aid)
        if not cfg["sp_id"]:
            return "sp", changed
        stale = not cfg["sp_read"] or today - datetime.date.fromisoformat(cfg["sp_read"]) >= FULL_READ
        if not cfg["sp_name"] or cfg["sp_picture"] is None or stale:  # a link's name, their picture as it is now
            about = sp.artist(cfg["sp_id"])
            facts = {"sp_name": cfg["sp_name"] or about["name"], "sp_picture": about["picture"] or ""}
            with con:
                followed.save_settings(con, aid, **facts)
        changed |= _artist_musicbrainz(con, aid, cfg["sp_id"])  # before the look-ups: none while disputed
        count = sp.release_total(cfg["sp_id"])
        if cfg["sp_releases"] is None or full or stale or count != cfg["sp_count"]:
            listed = json.dumps(sp.artist_releases(cfg["sp_id"]))
            changed |= listed != cfg["sp_releases"]
            with con:
                followed.save_settings(con, aid, sp_releases=listed, sp_count=count, sp_read=today.isoformat())
            changed |= _read_named(run, con, aid, name)  # before the look-up: Spotify vouches for what it finds
        changed |= _look_up(run, con, sp, aid, name, cfg["sp_id"])
    except spotify.SpotifyError as e:
        log.info("artist %s, Spotify: %s", aid, e)
        return kept, changed
    return f"sp:{cfg['sp_id']}:{count}", changed


def _linked(aid: str) -> str | None:
    """The Spotify artist MusicBrainz links to their Deezer page, if unambiguous."""
    page = deezer_api.artist_url(aid)
    try:
        ids = musicbrainz.artists_of([page]).get(page, set())
        return followed.spotify_of(musicbrainz.pages_of(min(ids))) if len(ids) == 1 else None
    except musicbrainz.MusicBrainzError as e:
        log.info("artist %s, MusicBrainz: %s", aid, e)
        return None


def _artist_musicbrainz(con: sqlite3.Connection, aid: str, sp_id: str) -> bool:
    """MusicBrainz's view of their Deezer page and Spotify artist, asked again after MB_READ. True if it changed.
    On failure the old answer stays."""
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
    """Of the artists of their name, the one sharing the most releases with Deezer's."""
    releases = [
        dict(r) for r in con.execute("SELECT title, released, upc FROM artist_releases WHERE artist = ?", (aid,))
    ]
    candidates = followed.namesakes(name, sp.search_artists(name, limit=10))
    shared = [followed.shared(releases, sp.artist_releases(c["id"], upcs=False)) for c in candidates]
    return followed.best(candidates, shared)


def _look_up(run: "Run", con: sqlite3.Connection, sp: spotify.Spotify, aid: str, name: str, artist: str) -> bool:
    """Ask Spotify whether it credits `artist` on the unvouched recordings, ISRCS_PER_RUN at most, and count the
    other
    same-name profiles' releases. True if any was."""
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
        todo = left() if theirs else todo[1:]  # the rest of its release may count with it now (artists.doubts)
    others = followed.to_judge(con, aid, (today - PROFILE_READ).isoformat())
    for profile in others:
        own = sp.own_total(profile)
        with con:
            row = (profile, own, today.isoformat())
            con.execute("INSERT OR REPLACE INTO spotify_profiles (id, own, read) VALUES (?, ?, ?)", row)
    return asked > 0 or bool(others)


def _artist_uploads(run: "Run", con: sqlite3.Connection, aid: str, name: str, full: bool) -> tuple[str, bool]:
    """Returns the snapshot part (sc:<profile>:<uploads>, sc: none found, '' off) and whether uploads were read.
    Without a login or on failure, what was read stays."""
    cfg = followed.settings(con, aid)
    if not cfg["soundcloud"]:
        return "", False
    kept = f"sc:{cfg['sc_id']}:{cfg['sc_uploads']}" if cfg["sc_id"] else "sc"
    token = sc_api.any_token(con, run.vault)
    if not token or (not cfg["sc_id"] and cfg["sc_how"] == "none" and not full):  # none found: again when full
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
    """MusicBrainz's linked profile, else the most followed one of their name, else the one linked to their Deezer
    page.
    Its uploads must share `titles` (artists.same_profile). None if none."""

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
    """None when MusicBrainz disputes them or links none, the profile is gone, or MusicBrainz fails."""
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
    """(artist, title) per upload, the artist spelled as Deezer does when it is them, the title without non-version
    tags.
    "Song - Name Remix" is a version when `titles` has the song, not a song by an artist "Song"."""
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
    """Store uploads as theirs unless SoundCloud only previews them, drop those gone."""
    rows = []
    for t, named in zip(listed, upload_names(con, listed, name, followed.titles(con, aid)), strict=True):
        song = followed.upload(t, *named)
        rows.append((aid, "soundcloud", t["id"], song is not None, json.dumps(song) if song else None))
    with con:
        con.execute("DELETE FROM artist_songs WHERE artist = ? AND source = 'soundcloud'", (aid,))
        con.executemany("INSERT INTO artist_songs VALUES (?, ?, ?, ?, ?)", rows)


EACH = "SELECT value FROM json_each(?)"
TRACK = "https://www.deezer.com/track/"


def _read_releases(run: "Run", con: sqlite3.Connection, aid: str, name: str) -> bool:
    """Forget releases gone and read new ones into artist_releases. True if every release was read."""
    listed = deezer_api.releases(aid, name)
    have = dict(con.execute("SELECT release, upc FROM artist_releases WHERE artist = ?", (aid,)).fetchall())
    gone = have.keys() - {r["id"] for r in listed}
    with con:
        con.executemany("DELETE FROM artist_releases WHERE artist = ? AND release = ?", [(aid, r) for r in gone])
    new, failed = [r for r in listed if r["id"] not in have or have[r["id"]] is None], 0  # or read without its UPC
    for n, r in enumerate(new):
        if run.stop.is_set():
            return False
        if len(new) > 1:
            run.say(f"{name}: release {n + 1} of {len(new)}")
        try:
            facts = deezer_api.release(r["id"])  # its UPC, and its day where only search found it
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
FOLLOWS = "artist_follows:"  # meta + user id: when their Spotify follows were read, or NO_PERMISSION
NO_PERMISSION = "no permission"  # login predates the follow scope


def _spotify_follows(run: "Run") -> str:
    """Spotify follows kept as suggestions, matched to Deezer by name."""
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
            except spotify.SpotifyError as e:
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
    """The Deezer artist of their name sharing the most releases. LookupError when to be looked up again."""
    if run.stop.is_set():
        raise LookupError("stopped")
    try:
        candidates = followed.namesakes(artist["name"], deezer_api.search_artists(artist["name"]))
        theirs = sp.artist_releases(artist["id"], upcs=False) if candidates else []
        found = followed.best(candidates, [followed.shared(deezer_api.albums(c["id"]), theirs) for c in candidates])
    except (deezer_api.DeezerError, spotify.SpotifyError) as e:
        raise LookupError(str(e)) from e
    return found["id"] if found else None
