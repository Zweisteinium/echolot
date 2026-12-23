"""The followed lists as they are at their source: Spotify through the API, SoundCloud (and its downloads)
through yt-dlp, YouTube through YouTube Music (a private list and Liked Music with a follower's login) and
yt-dlp, Deezer through its API, followed artists through Deezer's (library/artists). A list that can't be read
keeps its last state.

Songs are never forgotten (their links, attempts and downloads stay); list_songs holds what a list has now and
Echolot takes, list_held the rest (library/takes), list_history what it ever had; songs coming and going are
changes (availability.record_list).
"""

import contextlib
import datetime
import functools
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs import acquire, availability, bandcamp
from echolot.jobs.acquire import finish
from echolot.library import artists as followed
from echolot.library import audio, catalog, combined, existing, filing, recordings, rules, spotify_links, tagging, takes
from echolot.library.filing import Want
from echolot.services import deezer as deezer_api
from echolot.services import musicbrainz, spotify, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.services import youtube as youtube_api
from echolot.settings import options, sources
from echolot.settings.sources import Source

if TYPE_CHECKING:
    from echolot.jobs.worker import Run
    from echolot.settings.vault import Vault

log = logging.getLogger(__name__)
GREYED_OUT = availability.GREYED_OUT
NOT_ON_SOUNDCLOUD = "not downloadable from SoundCloud"
LIKES_TITLE = "Spotify Likes"  # the Spotify likes list's name (SoundCloud's: SoundCloud Likes)


def playlists(n: int) -> str:
    """A count of playlists in a run's message: "1 playlist", "3 playlists"."""
    return f"{n} playlist{'' if n == 1 else 's'}"


def sync_table(con: sqlite3.Connection) -> None:
    """The lists table follows the sources: a new source gets a row ('waiting for the first listing'),
    a removed one loses its row and current songs (its history stays), names and flags follow."""
    srcs = sources.followed(con)  # once each, as its oldest follower has it
    keys = [s.key for s in srcs]
    with con:
        combined.settle(con)  # (a playlist nobody syncs any more: its songs are still there to keep)
        for n, s in enumerate(srcs):
            con.execute(
                "INSERT INTO lists (key, service, title, url, position, playlist, fetched) "
                "VALUES (?, ?, ?, ?, ?, ?, 0) ON CONFLICT (key) DO UPDATE SET position = excluded.position, "
                "playlist = excluded.playlist, url = excluded.url",
                (s.key, s.service, s.title or _default_title(s), s.url, n, int(s.playlist)),
            )
            if s.title:
                con.execute("UPDATE lists SET title = ? WHERE key = ?", (s.title, s.key))
        marks = ", ".join("?" * len(keys))
        con.execute(f"DELETE FROM lists WHERE key NOT IN ({marks})", keys)


def _default_title(s: Source) -> str:
    if s.name == "Spotify Liked Songs":
        return LIKES_TITLE
    return s.name if s.name in sources.LIKES else s.url


def _store(
    con: sqlite3.Connection,
    s: Source,
    ids: list[str],
    title: str,
    cover: str | None,
    snapshot: str | None = None,
    creator: str | None = None,
    added: dict[str, str | None] | None = None,
) -> None:
    """A list's current songs (keys in order; songs not yet known are left out) into list_songs and list_held
    (library/takes), its history, and what changed since its last reading (availability.record_list: of the
    songs it takes). `added`: when the source says each song came into the list; one it says nothing of keeps
    its time, a new one gets now."""
    today = datetime.date.today().isoformat()
    known = {r[0] for r in con.execute(f"SELECT key FROM songs WHERE key IN ({', '.join('?' * len(ids))})", ids)}
    ids = [k for k in ids if k in known]
    rows = last_read(con, s.key)
    before, since = [r[0] for r in rows if r[2]], {r[0]: r[1] for r in rows if r[1]}
    now, added = _utc(datetime.datetime.now(datetime.UTC).isoformat()), added or {}
    state = con.execute("SELECT fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    if state is None:  # unfollowed while the job read it (sources.sync_table dropped it): nothing to keep
        return
    first = not state["fetched"]  # its songs were there before Echolot knew the list
    whys = takes.split(con, s.key, ids)
    with con:
        taken = [k for k, why in zip(ids, whys, strict=True) if why is None]
        availability.record_list(con, s.key, before, taken, first)
        songs = [(n, k, _utc(added.get(k)) or since.get(k) or now) for n, k in enumerate(ids)]
        takes.write(con, s.key, songs, whys)
        con.executemany(
            "INSERT INTO list_history (list_key, song_key, first_seen, last_seen) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (list_key, song_key) DO UPDATE SET last_seen = excluded.last_seen",
            [(s.key, k, today, today) for k in ids],
        )
        con.execute(
            "UPDATE lists SET title = ?, cover_url = coalesce(?, cover_url), snapshot = coalesce(?, snapshot), "
            "fetched = 1, fetched_at = ?, creator = coalesce(?, creator) WHERE key = ?",
            (s.title or title, cover, snapshot, db.now(), creator, s.key),
        )
        combined.settle(con)  # (one synced again follows again in the combined playlists it is in)


def last_read(con: sqlite3.Connection, key: str) -> list[sqlite3.Row]:
    """A list's songs as last read: each with when it was added and whether the list takes it (1, 0: held)."""
    listed = "SELECT song_key, added, 1 FROM list_songs WHERE list_key = ?"
    held = "SELECT song_key, added, 0 FROM list_held WHERE list_key = ?"
    return con.execute(f"{listed} UNION ALL {held}", (key, key)).fetchall()


def _unchanged(
    con: sqlite3.Connection, key: str, title: str | None = None, cover: str | None = None, creator: str | None = None
) -> None:
    """A list was read and its songs are the same: when, and its title, cover and maker where given. No commit."""
    con.execute(
        "UPDATE lists SET fetched_at = ?, title = coalesce(?, title), cover_url = coalesce(?, cover_url), "
        "creator = coalesce(?, creator) WHERE key = ?",
        (db.now(), title, cover, creator, key),
    )


def _utc(when: str | None) -> str | None:
    """A source's time (ISO 8601; one without a zone is this machine's) in UTC, as 2026-10-21T10:44:34Z; None
    for none (or Spotify's 1970 of the songs of very old playlists)."""
    try:
        t = datetime.datetime.fromisoformat(when or "").astimezone(datetime.UTC)
    except ValueError:
        return None
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t.year > 2000 else None


def _dates(items: list[dict[str, Any]]) -> dict[str, str | None]:
    """When each Spotify song came into its list (its first place)."""
    out: dict[str, str | None] = {}
    for it in items:
        out.setdefault(f"spotify:{it['id']}", it.get("added"))
    return out


def store_wished(con: sqlite3.Connection, user_id: int, songs: list[tuple[str, dict[str, Any]]]) -> None:
    """A user's downloads (web/wishes) as they are now: (song key, its names (artists: those credited, as
    JSON), length, page, ISRC, when liked), the newest first. Searched like a Spotify song (acquire.SEARCHED); the
    library's songs are linked at once."""
    s = sources.add_wished(con, user_id)
    con.commit()
    sync_table(con)
    with con:
        for key, d in songs:
            meta = {"album": d.get("album") or "", "length": d.get("seconds") or 0, "isrc": d.get("isrc") or None}
            names = {"artist": d["artist"], "artists": d.get("artists"), "title": d["title"]}
            _song(con, key, sources.WISHED, **names, url=d.get("url") or None, **meta)
    _store(con, s, [key for key, _ in songs], sources.WISHED_TITLE, None, added={k: d.get("liked") for k, d in songs})
    catalog.match_songs(con)


def _song(con: sqlite3.Connection, key: str, service: str, **meta: Any) -> bool:
    """Insert or update a song; a value the source blanked keeps the known one (Spotify can blank the
    name of a song it removed while it stays in your list). False if it has no name at all."""
    old = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
    if old and _blanked(meta.get("artist") or "", meta.get("artists")):
        meta = {k: v for k, v in meta.items() if k not in ("artist", "artists")}
    fields = ("artist", "title", "album", "length", "artists", "isrc", "url", *FACTS)
    cur = {k: meta.get(k) or (old[k] if old else None) for k in fields}
    if not cur["artist"] or not cur["title"]:
        return False
    con.execute(
        "INSERT INTO songs (key, service, artist, title, album, length, artists, isrc, url, released, track, "
        "tracks, disc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (key) DO UPDATE SET "
        "artist = excluded.artist, title = excluded.title, album = excluded.album, length = excluded.length, "
        "artists = excluded.artists, isrc = excluded.isrc, url = excluded.url, released = excluded.released, "
        "track = excluded.track, tracks = excluded.tracks, disc = excluded.disc, "
        "artist_alias = CASE WHEN excluded.artist = songs.artist THEN songs.artist_alias END",  # renamed: asked again
        (key, service, cur["artist"], cur["title"], cur["album"] or "", float(cur["length"] or 0),
         cur["artists"], cur["isrc"], cur["url"], *(cur[k] for k in FACTS)),
    )  # fmt: skip
    return True


FACTS = ("released", "track", "tracks", "disc")  # spotify.release_facts


# ---------------------------------------------------------------- Spotify


def sync(run: "Run") -> str:
    """The Spotify playlists job: the lists (fetch_spotify), then the availability of the songs it brought in
    (availability.check_new). Only songs never searched start search_new, so the Soulseek jobs give way only for
    real work; the message names those this run brought in."""
    with contextlib.closing(run.connect()) as con:
        before = acquire.unsearched(con)
    message = fetch_spotify(run)
    with contextlib.closing(run.connect()) as con:
        try:
            availability.check_new(con, run)
        except spotify.SpotifyResting:
            pass  # the lists' message says Spotify asks to wait
        except spotify.SpotifyError as e:
            log.warning("availability of new songs: %s", e)
        return message + _new_songs(run, con, before)


def _new_songs(run: "Run", con: sqlite3.Connection, before: set[str]) -> str:
    """The end of a list job: songs never searched start search_new, those this run brought in (not `before`:
    unsearched as it began) are named in its message."""
    after = acquire.unsearched(con)
    if after:
        run.after.add("search_new")
    new = len(after - before)
    return f"; {new} new songs to search" if new else ""


def fetch_spotify(run: "Run") -> str:
    """Read the followed Spotify lists that changed, each user's with their own login. What changed is asked
    first (the snapshots of the playlists in their library, the state of their likes), so a run without
    changes costs a few requests. A list two users follow is read once, with another follower's login if
    one fails; a public playlist no connected user follows with Echolot's own app. While Spotify asks
    Echolot to wait (spotify.rest) no list is read, and none counts as unreadable."""
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        if (until := spotify.resting_until(con)) > time.time():
            return str(spotify.SpotifyResting(until))
        try:
            return _fetch_spotify(run, con)
        except spotify.SpotifyResting as e:  # raised by one list: the others wait too
            return str(e)


GONE_AGAIN = datetime.timedelta(hours=1)  # a list Spotify no longer shows (spotify.GONE) is asked again after this


def _gone_lately(con: sqlite3.Connection, key: str) -> bool:
    """Spotify said less than GONE_AGAIN ago that the list is gone (meta "gone:<list>": when)."""
    since = db.get_meta(con, f"gone:{key}")
    return bool(since) and datetime.datetime.fromisoformat(since) > datetime.datetime.now() - GONE_AGAIN


def _fetch_spotify(run: "Run", con: sqlite3.Connection) -> str:
    """fetch_spotify's work, with Spotify not resting. A list Spotify no longer shows keeps its last listing
    and is asked again hourly (GONE_AGAIN), not every run."""
    done, read, failed, seen, tried, gone = 0, 0, [], set(), set(), set()
    logins: list[str] = []  # why a connected user's login read nothing

    def read_list(sp: spotify.Spotify, s: sources.Source, known: dict[str, dict], likes: str | None) -> None:
        nonlocal done, read
        tried.add(s.key)
        if _gone_lately(con, s.key):
            gone.add(s.key)
            return
        run.say(f"synchronizing: {_name(con, s)}")
        try:
            if _fetch_spotify_list(con, sp, s, known, likes):
                read += 1
                run.note(f"Spotify: {_name(con, s)} changed, read again")
            done += 1
            seen.add(s.key)
            availability.list_readable(con, s.key, True)
            if db.get_meta(con, f"gone:{s.key}"):
                with con:
                    con.execute("DELETE FROM meta WHERE key = ?", (f"gone:{s.key}",))
        except spotify.SpotifyResting:
            raise
        except spotify.SpotifyError as e:
            if isinstance(e, spotify.SpotifyNotFound):
                with con:
                    db.set_meta(con, f"gone:{s.key}", db.now())
            log.warning("spotify %s: %s (keeping the last listing)", s.key, e)
            failed.append(f"{s.title or s.key}: {e}")
            availability.list_readable(con, s.key, False, str(e))

    accounts: dict[str, dict[str, Any]] = {}  # a Spotify account's snapshots and likes, asked once a run
    for uid in _active(con):
        mine = [s for s in sources.user_lists(con, uid) if s.service == "spotify" and s.key not in seen]
        if not mine:
            continue
        try:
            sp = spotify.Spotify(con, run.vault, uid)
        except spotify.SpotifyError:
            continue  # not connected: another follower or the app reads their lists
        try:
            account = accounts.setdefault(sp.me().get("id") or f"user {uid}", {})  # (two users may share one)
            if "known" not in account:
                account["known"] = sp.snapshots()
            if "likes" not in account and any(s.name == "Spotify Liked Songs" for s in mine):
                account["likes"] = sp.likes_state()
            known, likes = account["known"], account.get("likes")
        except spotify.SpotifyResting:
            raise
        except spotify.SpotifyError as e:
            log.info("spotify lists of user %s: %s", uid, e)
            logins.append(str(e))
            continue  # another follower may have a login
        for s in mine:
            read_list(sp, s, known, likes)
        try:
            if aliased := _aliases(con, sp):
                run.note(f"Spotify: {aliased} artists' English names (searched as well)")
        except spotify.SpotifyResting:
            raise
        except spotify.SpotifyError as e:
            log.info("spotify: English names: %s", e)
    public = [s for s in sources.followed(con) if s.service == "spotify" and s.key not in tried]
    public = [s for s in public if s.name != "Spotify Liked Songs" and spotify.playlist_id(s.url)]
    if public:  # no connected follower: Echolot's app reads public playlists without a login
        try:
            app = spotify.Spotify(con, run.vault, None)
        except spotify.SpotifyError as e:
            log.info("spotify app: %s", e)
        else:
            for s in public:
                read_list(app, s, {}, None)
    message = f"{playlists(done)}, {read} changed" + (f", failed: {'; '.join(failed)}" if failed else "")
    message += f", {len(gone)} gone from Spotify" if gone else ""
    unread = sum(1 for s in sources.followed(con) if s.service == "spotify" and s.key not in tried)
    why = "; ".join(dict.fromkeys(logins)) or "nobody who syncs them is connected to Spotify"
    return message + (f", {unread} not read ({why})" if unread else "")


ALIASES_PER_RUN = 50  # requests per run for English names (one per artist; per song for blanked names)


def _blanked(artist: str, artists: str | list | None) -> bool:
    """A name without a letter or digit: Spotify's "." for an artist whose name it withholds (Timati, in
    English; Тимати in Russian), or an empty one."""
    names = json.loads(artists) if isinstance(artists, str) else artists or []
    return any(not re.search(r"\w", n or "") for n in [artist, *names])


def _aliases(con: sqlite3.Connection, sp: spotify.Spotify) -> int:
    """The English name of a Spotify artist in another script (祖堅 正慶: Masayoshi Soken) as
    songs.artist_alias, searched and matched too ('': asked, none). Asked once per artist, for all its
    songs. A song whose names Spotify blanked (".") gets the English ones instead, asked per song. Returns
    how many got a name."""
    rows = con.execute(
        "SELECT key, artist, artists FROM songs WHERE service = 'spotify' AND artist_alias IS NULL ORDER BY key"
    ).fetchall()
    blanked = [r for r in rows if _blanked(r["artist"], r["artists"])]
    by_artist: dict[str, sqlite3.Row] = {}  # each artist with its first song
    for r in rows:
        if rules.non_latin(r["artist"]) and r not in blanked:
            by_artist.setdefault(r["artist"], r)
    found = 0
    for r in blanked[:ALIASES_PER_RUN]:
        names = _english_names(sp, r["key"])
        with con:
            if names and not _blanked(names[0], names):
                con.execute(
                    "UPDATE songs SET artist = ?, artists = ?, artist_alias = '' WHERE key = ?",
                    (names[0], json.dumps(names), r["key"]),
                )
                found += 1
            else:
                con.execute("UPDATE songs SET artist_alias = '' WHERE key = ?", (r["key"],))
    for artist, r in list(by_artist.items())[: max(0, ALIASES_PER_RUN - len(blanked))]:
        names = _english_names(sp, r["key"])
        alias = names[0] if names and names[0] and names[0] != artist and not _blanked(names[0], []) else ""
        with con:
            n = con.execute(
                "UPDATE songs SET artist_alias = ? WHERE service = 'spotify' AND artist = ? AND artist_alias IS NULL",
                (alias, artist),
            ).rowcount
        found += n if alias else 0
    return found


def _english_names(sp: spotify.Spotify, key: str) -> list[str]:
    track = sp.track(key.removeprefix("spotify:"), lang="en")
    return [(a.get("name") or "").strip() for a in track.get("artists") or []]


def _active(con: sqlite3.Connection) -> list[int]:
    """The users whose lists are read, the oldest first (not the lists nobody owns yet, nor those of an
    account gone from Navidrome: theirs keep the last listing)."""
    sql = "SELECT id FROM users WHERE NOT disabled AND id IN (SELECT user_id FROM sources) ORDER BY id"
    return [r[0] for r in con.execute(sql)]


EMBEDDED = "embed:"  # the snapshot of a playlist read through Spotify's embed (spotify.embedded)
EMBED_EVERY = datetime.timedelta(minutes=30)  # how often such a playlist is read (it reports no changes)


def _fetch_spotify_list(
    con: sqlite3.Connection, sp: spotify.Spotify, s: Source, known: dict[str, dict], likes: str | None
) -> bool:
    """Read one list if it changed; one the API withholds (Spotify's own) through its embed. True if read."""
    pid = spotify.playlist_id(s.url) if s.name != "Spotify Liked Songs" else None
    row = con.execute("SELECT snapshot FROM lists WHERE key = ?", (s.key,)).fetchone()
    if pid and row and (row["snapshot"] or "").startswith(EMBEDDED):
        return _fetch_embedded(con, sp, s, pid)
    try:
        return _read_spotify_list(con, sp, s, known, likes, pid)
    except spotify.SpotifyNotFound:
        if pid is None:
            raise
        return _fetch_embedded(con, sp, s, pid)


def _fetch_embedded(con: sqlite3.Connection, sp: spotify.Spotify, s: Source, pid: str) -> bool:
    """A playlist the API withholds, read through its embed at most every EMBED_EVERY; its songs' details
    from the API (a request per 50). True if it changed."""
    row = con.execute("SELECT snapshot, fetched, fetched_at FROM lists WHERE key = ?", (s.key,)).fetchone()
    read = row["fetched_at"] if row and (row["snapshot"] or "").startswith(EMBEDDED) else None
    if read and datetime.datetime.fromisoformat(read) > datetime.datetime.now() - EMBED_EVERY:
        return False
    meta = spotify.embedded(pid)
    if not meta["tracks"]:
        raise spotify.SpotifyError("not found, and its embed lists no songs")
    snapshot = EMBEDDED + hashlib.sha256(",".join(meta["tracks"]).encode()).hexdigest()[:16]
    if row and row["fetched"] and row["snapshot"] == snapshot:
        with con:
            _unchanged(con, s.key)
        return False
    items = sp.tracks(meta["tracks"])
    with con:
        for it in items:
            _spotify_song(con, it)
    _store(con, s, [f"spotify:{it['id']}" for it in items], meta["name"], meta["image"], snapshot, meta["owner"])
    return True


def _spotify_song(con: sqlite3.Connection, it: dict[str, Any]) -> None:
    """A song as spotify.song_of_track gives it."""
    meta = {k: it.get(k) for k in FACTS} | {"album": it["album"], "length": it["length"], "isrc": it["isrc"]}
    names = {"artist": it["artist"], "title": it["title"], "artists": json.dumps(it["artists"])}
    _song(con, f"spotify:{it['id']}", "spotify", **names, **meta)


def _read_spotify_list(
    con: sqlite3.Connection, sp: spotify.Spotify, s: Source, known: dict[str, dict], likes: str | None, pid: str | None
) -> bool:
    """Read one list through the API if it changed (its snapshot, or the likes' state); True if it was read."""
    listed = known.get(pid) or {} if pid else {}
    if pid and not listed.get("snapshot"):
        listed = sp.playlist(pid)  # not in the library
    details = lambda: listed if "owner" in listed else sp.playlist(pid or "")  # noqa: E731 (asked once at most)
    snapshot = likes if pid is None else listed["snapshot"]
    row = con.execute("SELECT snapshot, fetched, creator FROM lists WHERE key = ?", (s.key,)).fetchone()
    if row and row["fetched"] and snapshot and row["snapshot"] == snapshot:  # unchanged
        creator = details().get("owner") if pid and not row["creator"] else None  # (once: who made it)
        title = s.title or listed.get("name") or (LIKES_TITLE if pid is None else None)  # renamed: same snapshot
        with con:
            _unchanged(con, s.key, title, creator=creator)
        return False
    creator = None
    if pid is None:
        title, cover = LIKES_TITLE, spotify.LIKED_SONGS_IMAGE
    else:
        meta = details()
        title, cover, creator = meta["name"], meta["image"], meta.get("owner")
    reading = "SELECT song_key, added, position FROM {} WHERE list_key = ?"
    sql = f"{reading.format('list_songs')} UNION ALL {reading.format('list_held')} ORDER BY position"
    rows = con.execute(sql, (s.key, s.key)).fetchall()  # the whole last reading: the songs it takes and the rest
    before, undated = [r[0] for r in rows], any(r[1] is None for r in rows)
    if (
        pid is None
        and before
        and not undated  # (their times not read yet: all are read)
        and (liked := sp.liked_since({k.removeprefix("spotify:") for k in before}, len(before)))
    ):
        with con:  # only songs liked since: read up to the first known one (120 requests less for 6000 likes)
            for it in liked:
                _spotify_song(con, it)
        ids = [f"spotify:{it['id']}" for it in liked] + before
        _store(con, s, ids, title, cover, snapshot, creator, _dates(liked))
        return True
    items = sp.items(pid)
    if not items and before:
        raise spotify.SpotifyError("no songs listed although it had some (Spotify may withhold others' playlists)")
    with con:
        for it in items:
            _spotify_song(con, it)
    _store(con, s, [f"spotify:{it['id']}" for it in items], title, cover, snapshot, creator, _dates(items))
    return True


# ---------------------------------------------------------------- followed artists

FULL_READ = datetime.timedelta(days=7)  # an artist's releases are listed again this often, whatever their count


def artists(run: "Run") -> str:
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
    message = "no followed artists" if none else _read_lists(run, followed.SERVICE, deezer_api.DeezerError, read)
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
            _unchanged(con, s.key, s.title or name, picture)
        return False
    chosen = _artist_songs(con, aid)
    with con:
        followed.save_settings(con, aid, name=name)  # (whose versions are theirs: takes.split)
        for x in chosen:
            names = list(dict.fromkeys([x["artist"] or name, name]))  # (a song by another main artist names both)
            meta = {"album": x["album"], "length": x["length"], "isrc": x["isrc"], "released": x["released"]}
            meta |= {"track": x["position"], "tracks": x["tracks"], "disc": x["disc"], "artists": json.dumps(names)}
            url, service = x.get("url") or TRACK + x["id"], x.get("service") or "deezer"
            _song(con, followed.song_key(x), service, artist=names[0], title=x["title"], url=url, **meta)
    snapshot = " ".join(filter(None, [str(facts["releases"]), today.isoformat() if full else day, sc, sp]))
    added = {followed.song_key(x): x["released"] for x in chosen}
    _store(con, s, list(added), name, picture, snapshot if complete else None, added=added)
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
    kept = f"sp:{cfg['sp_id']}:{cfg['sp_count']}" if cfg["sp_id"] else "sp" if cfg["sp_how"] == "none" else ""
    changed = cfg["sp_how"] == "off"
    try:
        if not cfg["sp_id"] and (cfg["sp_how"] in (None, "off") or full):
            found, how = _find_artist(con, sp, aid, name), "found"
            if found is None and (linked := _linked(aid)):
                with contextlib.suppress(spotify.SpotifyNotFound):  # (a link MusicBrainz still has)
                    found, how = sp.artist(linked), "musicbrainz"
            facts = {"sp_id": found["id"], "sp_name": found["name"], "sp_how": how} if found else {"sp_how": "none"}
            facts |= {"sp_picture": found["picture"] or ""} if found else {}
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
    at most (artist_isrcs; one found not theirs again after FULL_READ). True if any was."""
    today = datetime.date.today()
    left = lambda: followed.to_look_up(con, aid, (today - FULL_READ).isoformat())  # noqa: E731
    todo, asked = left(), 0
    while todo and asked < ISRCS_PER_RUN and not run.stop.is_set():
        asked += 1
        if asked > 1 or len(todo) > 1:
            run.say(f"{name}: songs checked on Spotify, {asked} of {asked + len(todo) - 1}")
        theirs = artist in sp.credited(todo[0])
        with con:
            row = (aid, todo[0], int(theirs), today.isoformat())
            con.execute("INSERT OR REPLACE INTO artist_isrcs (artist, isrc, theirs, checked) VALUES (?, ?, ?, ?)", row)
        todo = left() if theirs else todo[1:]  # (the rest of its release may count with it now: artists.doubts)
    return asked > 0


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
    """The uploads of an artist's profile named as other SoundCloud songs are (_names): artist and title, the
    artist as Deezer names them when it is them ("DURDENHAUER" -> "Durdenhauer"), the title without what names
    no version (_plain: "Great Spirit [A State Of Trance 793] **TOTW**" is their song "Great Spirit"). "Song - Name
    Remix" is a version of their song when it is one of `titles`, not a song by an artist "Song"."""
    known, out = _spotify_artists(con), []
    songs = {followed.core_of(t) for t in titles} - {"", followed.core_of(name)}
    for t in tracks:
        artist, title = _names(con, t["uploader"], t["artist"], t["title"], known)
        title = _plain(STARRED.sub("", title)) or title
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
        for uid in _active(con):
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


# ---------------------------------------------------------------- YouTube


def youtube(run: "Run") -> str:
    """Read the followed YouTube playlists: public ones as nobody, a private one and Liked Music with a
    follower's login (_youtube_read). YouTube reports no changes, so every list is read (_fetch_youtube_list)."""
    ydl = ytdlp.YtDlp(run.data / "ytdlp")

    def read(con: sqlite3.Connection, sp: spotify.Spotify | None, s: Source) -> bool:
        return _fetch_youtube_list(run, con, ydl, sp, s)

    return _read_lists(run, "youtube", youtube_api.YouTubeError, read)


ReadList = Callable[[sqlite3.Connection, spotify.Spotify | None, Source], bool]  # a list's reader: True if it changed


def _read_lists(run: "Run", service: str, failure: type[Exception], read: ReadList) -> str:
    """Read a service's followed lists (YouTube, Deezer) with `read` (True: it changed); a list that fails
    keeps its last listing. Their songs that play on Spotify are linked for recording (_link); songs
    never searched start search_new, the message names those this run brought in."""
    label = SERVICE_NAMES[service]
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        srcs = [s for s in sources.followed(con) if s.service == service]
        if not srcs:
            return f"no {label} playlists"
        before = acquire.unsearched(con)
        try:
            sp: spotify.Spotify | None = spotify.Spotify(con, run.vault)  # the app's own access
        except spotify.SpotifyError:
            sp = None  # the songs keep the service's names
        done, changed, failed = 0, 0, []
        for n, s in enumerate(srcs):
            if run.stop.is_set():
                break
            run.say(f"synchronizing: {_name(con, s)}", n, len(srcs))
            try:
                if read(con, sp, s):
                    changed += 1
                    run.note(f"{label}: {_name(con, s)} changed, read again")
                done += 1
                availability.list_readable(con, s.key, True)
            except failure as e:
                if run.stop.is_set():
                    break  # paused while reading: not the list's fault
                log.warning("%s %s: %s (keeping the last listing)", service, s.key, e)
                failed.append(f"{s.title or s.key}: {e}")
                availability.list_readable(con, s.key, False, str(e))
        new = _new_songs(run, con, before)
        linked = _link(run, con, sp)
    message = f"{playlists(done)}, {changed} changed" + (f", failed: {'; '.join(failed)}" if failed else "")
    return message + (f", {linked} found on Spotify for recording" if linked else "") + new


SERVICE_NAMES = {"youtube": "YouTube", "deezer": "Deezer", followed.SERVICE: "Artists"}


def _link(run: "Run", con: sqlite3.Connection, sp: spotify.Spotify | None) -> int:
    """The tracks that play the lists' new songs from elsewhere here (spotify_links.refresh), so they can be
    recorded at once."""
    if sp is None or run.stop.is_set():
        return 0
    try:
        return spotify_links.refresh(con, sp, options.get(con, options.Spotify).market, run.stop)
    except spotify.SpotifyError as e:
        log.info("spotify links: %s", e)
        return 0


def _fetch_youtube_list(
    run: "Run", con: sqlite3.Connection, ydl: ytdlp.YtDlp, sp: spotify.Spotify | None, s: Source
) -> bool:
    """Read one list: its videos in order through yt-dlp (also those that no longer play; a list only a login
    reads: as YouTube Music lists them), their names through YouTube Music. True if its songs or their states
    changed. A video that no longer plays stays in the list, its state asked until it is known unplayable. Songs
    that leave it go once two reads agree (_gone_twice); the uploads are judged (takes.judge) before it is stored."""
    data, login = _youtube_read(run, con, s)
    order = ydl.video_ids(s.url, run.stop) if not login else None  # (yt-dlp has no login)
    if order is None and not login:
        raise youtube_api.YouTubeError("yt-dlp could not list it")
    order = data["listed"] if order is None else order
    playing = {t["id"]: t for t in data["songs"]}
    ids = list(dict.fromkeys(order + list(playing)))  # (YouTube Music's own songs, should yt-dlp miss one)
    stored = {r[0] for r in last_read(con, s.key)}
    if not ids and stored:
        raise youtube_api.YouTubeError("no songs listed although it had some")
    snapshot = hashlib.sha1(f"{' '.join(ids)}|{' '.join(sorted(playing))}".encode()).hexdigest()[:16]
    likes = s.name in sources.LIKES
    title, cover = (_default_title(s), youtube_api.LIKES_IMAGE) if likes else (data["title"], data["image"])
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    retry = set()  # songs without Spotify's names, looked up again once the lookup changed (LOOKUP)
    if db.get_meta(con, f"youtube_lookup:{s.key}") != LOOKUP:
        sql = "SELECT key FROM songs WHERE key IN (SELECT value FROM json_each(?)) AND isrc IS NULL"
        retry = {r[0] for r in con.execute(sql, (json.dumps(sorted(stored)),))}
    waiting = con.execute("SELECT 1 FROM list_held WHERE list_key = ? AND why = ?", (s.key, takes.WAIT)).fetchone()
    if row and row["fetched"] and row["snapshot"] == snapshot and not retry and not waiting:  # the same songs
        with con:
            con.execute("DELETE FROM meta WHERE key = ?", (GONE + s.key,))  # (the songs a read lacked are back)
            _unchanged(con, s.key, s.title or title, cover, data.get("author"))
        return False
    known = {r[0] for r in con.execute("SELECT key FROM songs WHERE service = 'youtube'")}
    resting = False  # Spotify asked to wait: the rest keep YouTube's names, looked up at the next read
    named = False  # a song stored with new names
    for vid, t in playing.items():
        key = f"youtube:{vid}"
        if (key not in known or key in retry) and not run.stop.is_set():
            try:
                meta = _youtube_song(None if resting else sp, t)
            except spotify.SpotifyResting as e:
                log.info("spotify lookups of %s: %s", s.key, e)
                resting, meta = True, _youtube_song(None, t)
            if key in retry and not meta.get("isrc"):
                continue  # still not on Spotify: as it was
            old = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
            with con:
                if _song(con, key, "youtube", **meta):
                    known.add(key)
                    named = True
                if meta.get("isrc"):
                    takes.mark(con, [("release", key)])  # (Spotify has it: a song, whatever else it is)
            if key in known and (meta.get("spotify") or {}).get("id"):
                spotify_links.keep(con, key, meta["spotify"], "names")  # (refresh asks whether it plays here)
            if old is not None and old["file"]:
                _rename_file(con, run, old, meta)
    if run.stop.is_set():
        raise youtube_api.YouTubeError("stopped while reading")
    with con:
        if not resting:
            db.set_meta(con, f"youtube_lookup:{s.key}", LOOKUP)
        sql = (
            "INSERT INTO song_uploads (song_key, video_title) VALUES (?, ?) "
            "ON CONFLICT (song_key) DO UPDATE SET video_title = excluded.video_title"
        )
        titles = [(f"youtube:{vid}", t["title"]) for vid, t in playing.items()]
        con.executemany(sql, [(k, title) for k, title in titles if k in known])
    keys = [f"youtube:{vid}" for vid in ids]
    if not _gone_twice(con, s.key, stored - set(keys), len(stored)):
        return False
    takes.judge(con, s.key, [k for k in keys if k in known], {f"youtube:{vid}": t for vid, t in playing.items()})
    sql = "SELECT song_key, state FROM availability WHERE song_key LIKE 'youtube:%'"
    unplayable = {k for k, state in con.execute(sql) if state in availability.UNPLAYABLE}
    states: dict[str, tuple[str, str | None]] = {}
    for vid in ids:
        key = f"youtube:{vid}"
        if vid in playing:
            states[key] = ("available", None)
        elif key in known and key not in unplayable and (found := youtube_api.state(vid)):
            states[key] = found  # (a song never seen playing has no names: left out)
    taken = "SELECT song_key FROM list_songs WHERE list_key = ? ORDER BY position"
    before = con.execute(taken, (s.key,)).fetchall()
    _store(con, s, keys, title, cover, snapshot, data.get("author"))
    availability.apply(con, states)
    after = con.execute(taken, (s.key,)).fetchall()
    return named or before != after or not (row and row["fetched"] and row["snapshot"] == snapshot)


GONE = "youtube_gone:"  # meta GONE<list key>: the songs the list's last read lacked (a hash), until a read agrees
DROP = "list_drop:"  # meta DROP<list key>: JSON [songs before, after, when] of the list's last big drop
BIG_DROP = 10, 0.2  # songs and share of the list: a drop the list's card tells of


def _gone_twice(con: sqlite3.Connection, key: str, gone: set[str], had: int) -> bool:
    """Songs a list lost go once two reads in a row lack them: YouTube Music sometimes hands out part of a list
    (300 of 413), or drops a song for an hour. The first read that lacks them is only noted. A big drop that goes
    is kept for the list's card (a user who turned off their YouTube likes in YouTube Music)."""
    mark = hashlib.sha1(" ".join(sorted(gone)).encode()).hexdigest()[:16]
    with con:
        if gone and db.get_meta(con, GONE + key) != mark:
            db.set_meta(con, GONE + key, mark)
            log.info("%s: %d songs gone, kept until the next read agrees", key, len(gone))
            return False
        con.execute("DELETE FROM meta WHERE key = ?", (GONE + key,))
        if len(gone) >= BIG_DROP[0] and len(gone) >= BIG_DROP[1] * had:
            when = db.now()
            db.set_meta(con, DROP + key, json.dumps([had, had - len(gone), when]))
    return True


def _youtube_read(run: "Run", con: sqlite3.Connection, s: Source) -> tuple[dict[str, Any], bool]:
    """A list as YouTube Music hands it out, and whether that took a login: as nobody if it can, else with the
    login of its oldest follower who has one that reads it (Liked Music: only its user's)."""
    pid = youtube_api.playlist_id(s.url) or ""
    likes = s.name in sources.LIKES
    if not likes:
        try:
            return youtube_api.playlist(pid), False
        except youtube_api.YouTubeError:
            pass  # private, or YouTube did not answer: a login may read it
    users = [s.user_id] if likes else sources.followers(con, s.key)
    logins = [login for uid in users if uid is not None and (login := youtube_api.login_of(con, run.vault, uid))]
    if not logins:
        why = "" if likes else "not readable as nobody (private, deleted or no answer) and "
        raise youtube_api.YouTubeError(f"{why}no YouTube Music login of who syncs it")
    for login in logins[:-1]:
        try:
            return youtube_api.playlist(pid, login), True
        except youtube_api.YouTubeError:
            continue
    return youtube_api.playlist(pid, logins[-1]), True


LOOKUP = "4"  # version of _on_spotify: a new one looks up again the songs it did not find


def _rename_file(con: sqlite3.Connection, run: "Run", old: sqlite3.Row, meta: dict[str, Any]) -> None:
    """A YouTube song found on Spotify now: its file (its own) takes the song's new names, so the song keeps it;
    one whose length no longer fits (a video cut from the release) by a link to it, as a Review decision makes
    (until a better copy comes)."""
    if con.execute("SELECT 1 FROM songs WHERE file = ? AND key != ?", (old["file"], old["key"])).fetchone():
        return
    entry = catalog.entry(con, old["file"])
    if entry is not None and (run.paths.tracks / entry.path).is_file():
        dest = filing.rename(con, run.paths, entry, meta["artist"], meta["title"], "named as on Spotify")
        rel = dest.relative_to(run.paths.tracks).as_posix()
        cut = not rules.same_length(entry.duration, meta["length"])
        link = json.dumps([meta["artist"], meta["title"], entry.duration]) if cut else None
        with con:
            con.execute("UPDATE songs SET file = ?, link = coalesce(?, link) WHERE key = ?", (rel, link, old["key"]))
        try:
            with filing.LOCK:
                if tags := tagging.for_file(con, rel, dest, old["key"]):
                    tagging.write(dest, tags)  # all of Spotify's names and facts
        except Exception as e:  # (a file mutagen can't read: renamed all the same)
            log.warning("tags of %s not written: %s", dest, e)


def _youtube_song(sp: spotify.Spotify | None, t: dict[str, Any]) -> dict[str, Any]:
    """A YouTube song's names: YouTube Music's (without a video's decoration: _plain; an upload's from its
    video title: _upload_names), then Spotify's where it has the song (_on_spotify), with its ISRC, album
    and the release's length and place on it (spotify.release_facts)."""
    if t["kind"] == "ugc":
        artists, title = _upload_names((t["artists"] or [""])[0], t["title"])
    else:
        artists, title = t["artists"], _plain(t["title"])
        head, *rest = PARTS.split(title)
        if rest and rules.artist_keys(head) & {rules.artist_key(a) for a in artists}:
            title = " - ".join(rest)  # a video's "Artist - Title (Official Video)"
    artist = artists[0] if artists else ""
    meta = {"artist": artist, "title": title, "album": t["album"], "length": t["length"], "isrc": None}
    meta |= {"artists": json.dumps(artists), "url": youtube_api.watch_url(t["id"])}
    if sp is None or not artist or not title:
        return meta
    try:
        hit = _on_spotify(sp, t, artists, title)
    except spotify.SpotifyResting:
        raise
    except spotify.SpotifyError as e:
        log.info("spotify lookup of %s - %s: %s", artist, title, e)
        return meta
    if hit is None:
        return meta
    names = [a["name"] for a in hit.get("artists") or [] if a.get("name")]
    album = (hit.get("album") or {}).get("name") or t["album"]
    found = {"artist": names[0], "title": hit["name"], "album": album, "length": hit["duration_ms"] / 1000}
    found |= {"artists": json.dumps(names), "isrc": (hit.get("external_ids") or {}).get("isrc")}
    return meta | found | spotify.release_facts(hit) | {"spotify": hit}  # (the track: spotify_links)


# ---------------------------------------------------------------- Deezer


def deezer(run: "Run") -> str:
    """Read the followed Deezer playlists (public, no account): one whose checksum changed is read again
    (_fetch_deezer_list). Its songs come with their ISRC: searched like Spotify's, and recorded through the
    release that plays on Spotify."""
    return _read_lists(run, "deezer", deezer_api.DeezerError, lambda con, sp, s: _fetch_deezer_list(con, s))


def _fetch_deezer_list(con: sqlite3.Connection, s: Source) -> bool:
    """Read one list if it changed (its checksum): its songs in order, with when each came into it. True if
    it was read."""
    pid = deezer_api.playlist_id(s.url) or ""
    meta = deezer_api.playlist(pid)
    profile = sources.deezer_profile(con, s.user_id) if s.user_id is not None else None
    title = deezer_api.title(meta, profile["id"] if profile else None)
    row = con.execute("SELECT snapshot, fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    if row and row["fetched"] and meta["checksum"] and row["snapshot"] == meta["checksum"]:  # unchanged
        with con:
            _unchanged(con, s.key, s.title or title, meta["image"])
        return False
    songs = deezer_api.tracks(pid)
    if not songs and meta["songs"]:
        raise deezer_api.DeezerError("no songs listed although it has some")
    with con:
        for t in songs:
            names = {k: t[k] for k in ("artist", "title", "album", "length", "isrc", "url")}
            _song(con, f"deezer:{t['id']}", "deezer", **names, artists=json.dumps([t["artist"]]))
    added = {f"deezer:{t['id']}": _epoch(t["added"]) for t in songs}
    keys = list(dict.fromkeys(f"deezer:{t['id']}" for t in songs))
    _store(con, s, keys, title, meta["image"], meta["checksum"], meta["owner"] or None, added)
    return True


def _epoch(when: int | None) -> str | None:
    """A Unix time as the ISO 8601 _utc reads."""
    return datetime.datetime.fromtimestamp(when, datetime.UTC).isoformat() if when else None


PARTS = re.compile(r"\s+[-–—|]\s+(?![^\(\[]*[\)\]])")  # "Artist - Title": a dash between spaces, not in brackets
VERSION = re.compile(
    r"\b(?:remix|mix|edit|bootleg|vip|rework|flip|extended|live|cover|remake|version|sped|slowed|nightcore)\b", re.I
)
DECORATION = re.compile(r"\s*[\(\[\{]([^\)\]\}]*)[\)\]\}]|\s+official\s+(?:music\s+)?(?:video|audio)\b", re.I)


def _versions(text: str) -> set[str]:
    """The words of text that name another recording (rules.VERSION_WORDS, VERSION's): an instrumental, a live
    take, Pt. 2."""
    return {w for w in rules.title_key(text).split() if w in rules.VERSION_WORDS or VERSION.fullmatch(w)}


def _plain(text: str) -> str:
    """A video title without decoration: brackets that name no version or featured artist ("[HQ Full]",
    "(THER-108)"), "Official Video" (tagging.clean_title's too), what follows a bar ("| Label")."""
    feat = re.compile(r"\b(?:feat|ft)\b", re.I)

    def bracket(m: re.Match) -> str:
        return m.group(0) if m.group(1) and (feat.search(m.group(1)) or _versions(m.group(1))) else ""

    text = DECORATION.sub(bracket, text)
    text = re.sub(r"\s+[|•]\s.*$", "", text)  # "Title | Label"
    return re.sub(r"\s+", " ", tagging.clean_title(text, "")).strip(" -–—|")  # ("[Genre] - A - T": "A - T")


def _upload_names(channel: str, video_title: str) -> tuple[list[str], str]:
    """An upload's artists and title from its video title: "Artist - Title", also with names that have a
    hyphen ("D-Block & S-Te-Fan - Supernova") and a label's "Label 003 - Artist - Title" (the last two
    parts, unless the last is a version: "Artist - Title - Extended Mix"); else the channel's."""
    parts = PARTS.split(_plain(video_title))
    if len(parts) > 2 and not VERSION.search(rules.fold(parts[-1])):
        parts = parts[-2:]
    if len(parts) < 2:
        parts = [channel.removesuffix(" - Topic"), parts[0]]
    artists = [a for a in ytdlp.ARTISTS.split(parts[0]) if a] or [channel]
    title = " - ".join(parts[1:])
    return [rules.tidy_name(a) for a in artists], rules.tidy_name(title)


def _on_spotify(sp: spotify.Spotify, t: dict[str, Any], artists: list[str], title: str) -> dict[str, Any] | None:
    """Spotify's track of a YouTube song: by its artist and title, then by the words of the video (and of
    its last two parts: a label's upload), then both without featured artists ("Channel - Artist - Title
    (feat. X)" finds "Artist - Title"); one that is the song (_same_song) whose length fits the video's:
    the same for the release's audio, within 5 s for an upload, an official video up to a minute longer (an
    intro, a scene at the end) or shorter (a cut: NCS's videos are often edits of the release)."""
    queries = [f"track:{_plain(title)} artist:{artists[0]}", _words(t["title"])]
    if len(parts := PARTS.split(_plain(t["title"]))) > 2:
        queries.append(_words(" ".join(parts[-2:])))
    # without "(feat. X)": Spotify's search then finds podcasts ("Warriyo Mortals feat Laura Brehm")
    queries += [f"{artists[0]} {rules.search_title(title)}", _words(rules.search_title(_plain(t["title"])))]
    words = rules.title_key(" ".join([*t["artists"], t["title"]]))
    for q in dict.fromkeys(q for q in queries if q):
        time.sleep(0.25)  # gently: a new list asks for each song
        for hit in sp.search(q):
            longer = t["length"] - (hit.get("duration_ms") or 0) / 1000
            limit = {"atv": (-3, 3), "omv": (-60, 60)}.get(t["kind"], (-5, 5))
            fits = not t["length"] or limit[0] <= longer <= limit[1]
            if hit.get("artists") and hit.get("name") and fits and _same_song(hit, artists, title, words):
                return hit
    return None


def _words(text: str) -> str:
    """A search for a video's title: its words without decoration (_plain)."""
    return " ".join(re.findall(r"[\w']+", _plain(text)))


def _same_song(track: dict[str, Any], artists: list[str], title: str, words: str) -> bool:
    """A Spotify track is the YouTube song: an artist and the title in common (rules.title_key: without
    "Original Mix", a mix-cut marker), or its first artist and its title are both in the video's words
    (`words`, title_key'd: an upload's "Label 003 - A & B - Song (HQ)"); a version the video names (a remix,
    an extended mix, an instrumental of the title) the track's title names too."""
    theirs = [a.get("name") or "" for a in track["artists"]]
    name = rules.title_key(rules.release_title(track["name"]))
    if any(v not in name.split() for v in VERSION.findall(words)) or _versions(title) - set(name.split()):
        return False
    ours = {rules.artist_key(a) for a in artists} - {""}
    if name == rules.title_key(rules.release_title(title)) and {rules.artist_key(a) for a in theirs} & ours:
        return True
    first = rules.title_key(theirs[0])
    return bool(name and first) and f" {first} " in f" {words} " and f" {name} " in f" {words} "


# ---------------------------------------------------------------- SoundCloud


# SoundCloud songs not to download: downloaded and still in the library (a file that left it, e.g.
# retired in review, is fetched again), or handed out to nobody
SC_HAVE = (
    "SELECT substr(key, 12) FROM songs WHERE service = 'soundcloud' "
    "AND (archived AND file IS NOT NULL OR unavailable IS NOT NULL)"
)

NO_FILE: dict[str, float] = {}  # track id -> when its download last gave no file (time.monotonic)
NO_FILE_WAIT = 3600  # s until a followed artist's upload in it is tried again (a playlist's song: _sc_changed)


def soundcloud(run: "Run") -> str:
    """Read the followed SoundCloud lists that changed (sc_api.states, three requests; each list at least
    hourly), download their new songs (originals kept lossless, streams as they are) and file them. A track
    SoundCloud hands out to nobody (label releases) is marked and left to the search fallback."""
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        srcs = [s for s in sources.followed(con) if s.service == "soundcloud"]
        uploads = {tid: url for tid, url in con.execute(ARTIST_UPLOADS)}  # followed artists' (library/artists)
        waiting = {tid for tid, at in NO_FILE.items() if time.monotonic() - at < NO_FILE_WAIT}
        uploads = {tid: url for tid, url in uploads.items() if tid not in waiting}
        if not srcs and not uploads and not waiting:
            return "no SoundCloud playlists"
        tokens = {s.key: _sc_token(con, run.vault, s.key) for s in srcs}  # a follower's own (a private set)
        states: dict[str, str] = {}
        refused: dict[str, str] = {}  # token -> why its account's changes are not known
        for token in dict.fromkeys(t for t in tokens.values() if t):
            try:
                states |= sc_api.states(token)
            except sc_api.SoundCloudError as e:
                refused[token] = str(e)
                log.info("soundcloud states: %s (reading that account's lists hourly)", e)
        total = len(srcs)
        srcs = [s for s in srcs if _sc_changed(con, s, states, tokens[s.key] in refused)]
        names = {s.key: _name(con, s) for s in srcs}  # read while the database is open
        any_token = sc_api.any_token(con, run.vault)
    unknown = f". Not every change is known: {'; '.join(dict.fromkeys(refused.values()))}" if refused else ""
    if not srcs and not uploads:
        return f"{playlists(total)}, 0 changed{unknown}"
    work = run.paths.inbox("soundcloud")
    shutil.rmtree(work, ignore_errors=True)  # what an interrupted run left
    ydls: dict[str | None, ytdlp.YtDlp] = {}

    def ydl_of(token: str | None) -> ytdlp.YtDlp:
        if token not in ydls:  # (one client per account: each writes its netrc once)
            ydls[token] = ytdlp.YtDlp(run.data / "ytdlp", token)
        return ydls[token]

    ydl = ydl_of(any_token)  # downloads: SoundCloud hands a song to any account
    listed: dict[str, list[tuple[str, str]]] = {}
    liked: dict[str, dict[str, str]] = {}  # per likes list: when each track was liked
    for s in srcs:
        run.say(f"synchronizing: {names[s.key]}")
        empty = states.get(s.url, "").startswith("0:")
        tracks, info = ydl_of(tokens[s.key] or any_token).listing(s.url, run.stop, empty)
        if tracks is None:
            if not run.stop.is_set():
                _readable(run, s.key, False, "SoundCloud did not list it")
            continue  # keep the last listing
        _readable(run, s.key, True)
        listed[s.key] = tracks
        _forget_meta(run, READ_AGAIN + s.key)
        run.note(f"SoundCloud: {names[s.key]} read, {len(tracks)} songs")
        with contextlib.closing(run.connect()) as con:
            if (token := tokens[s.key] or any_token) and _undated(con, s, tracks):
                try:
                    liked[s.key] = {f"soundcloud:{tid}": when for tid, when in sc_api.liked(token, s.url).items()}
                except sc_api.SoundCloudError as e:
                    log.info("soundcloud %s: when liked: %s", s.key, e)
            title, cover = _sc_meta(s, info)
            with con:
                con.execute("UPDATE lists SET title = ?, cover_url = coalesce(?, cover_url) WHERE key = ?",
                            (s.title or title, cover, s.key))  # fmt: skip
    urls = {tid: url for tracks in listed.values() for tid, url in tracks}
    _sc_pages(run, ydl, urls)
    with contextlib.closing(run.connect()) as con:
        new, limits = _sc_new(con, listed, uploads | urls)
    if new:
        run.say(f"looking for {len(new)} new song{'s' if len(new) != 1 else ''} in the library")
    new, known = _filed_before(run, ydl, any_token, new) if new else (new, 0)
    added = _sc_download(run, ydl, new, uploads | urls, limits, work) if new and not run.stop.is_set() else 0
    with contextlib.closing(run.connect()) as con:
        for s in srcs:
            if s.key in listed:
                row = con.execute("SELECT title FROM lists WHERE key = ?", (s.key,)).fetchone()
                ids = [f"soundcloud:{tid}" for tid, _ in listed[s.key]]
                takes.judge(con, s.key, ids)  # (its long uploads: releases?)
                _store(con, s, ids, row["title"], None, states.get(s.url), added=liked.get(s.key))
    shutil.rmtree(work, ignore_errors=True)
    if listed or added or known:
        run.after.add("library")
    with contextlib.closing(run.connect()) as con:
        if bandcamp.waits(con):  # offers of the songs never looked at
            run.after.add("bandcamp")
    unread = f", {len(srcs) - len(listed)} not read" if len(listed) < len(srcs) else ""
    known_part = f", {known} linked to the library's file of their page" if known else ""
    return f"{playlists(total)}, {len(srcs)} changed{unread}; {added} new songs{known_part}{unknown}"


def _sc_new(
    con: sqlite3.Connection, listed: dict[str, list[tuple[str, str]]], urls: dict[str, str]
) -> tuple[list[tuple[str, str]], dict[str, float | None]]:
    """The songs to download of `urls` (track id -> page): those a list takes that Echolot has not got, and the
    longest each may be by its lists' rules (takes.download_limits). `listed`: the lists as just read."""
    have = {r[0] for r in con.execute(SC_HAVE)}
    lists_of: dict[str, set[str]] = {}
    stored = f"SELECT song_key, list_key FROM list_songs WHERE list_key LIKE 'soundcloud:%' UNION ALL {HELD_ALL}"
    for k, key in con.execute(stored):
        lists_of.setdefault(k, set()).add(key)
    for key, tracks in listed.items():
        for tid, _ in tracks:
            lists_of.setdefault(f"soundcloud:{tid}", set()).add(key)
    for k, key in con.execute(ARTIST_LISTS):
        lists_of.setdefault(k, set()).add(key)
    urls = {tid: url for tid, url in urls.items() if f"soundcloud:{tid}" in lists_of}  # (unfollowed meanwhile)
    limits = takes.download_limits(con, {f"soundcloud:{tid}": lists_of[f"soundcloud:{tid}"] for tid in urls})
    new = [(tid, url) for tid, url in urls.items() if tid not in have and url and limits[f"soundcloud:{tid}"] != 0]
    return new, limits


def _sc_download(
    run: "Run",
    ydl: ytdlp.YtDlp,
    new: list[tuple[str, str]],
    urls: dict[str, str],
    limits: dict[str, float | None],
    work: Path,
) -> int:
    """Download the songs `new` and file them: how many were. The rest is looked at (_sc_left)."""
    added = 0
    run.claim()  # a running fallback gives way now
    run.say(f"downloading {len(new)} new songs")
    with contextlib.closing(run.connect()) as con:
        artists_known = _spotify_artists(con)  # (_names: once per run, not per song)
    batches: dict[float | None, list[tuple[str, str]]] = {}  # by the longest a song of it may be (takes)
    for tid, url in new:
        batches.setdefault(limits[f"soundcloud:{tid}"], []).append((tid, url))
    for d in (d for limit, batch in batches.items() for d in ydl.download(batch, work, run.stop, limit)):
        try:
            filed = _file_sc(run, d, urls[d["id"]], work, artists_known)
        except Exception:  # one song's trouble never stops the others, nor the lists' store after them
            log.exception("soundcloud: filing %s", d["id"])
            filed = 0
        added += filed
        run.note(
            f"SoundCloud: {d.get('uploader') or ''} – {d.get('title') or d['id']}: {'new' if filed else 'not filed'}"
        )
    _sc_left(run, ydl, new, limits, artists_known)
    return added


def _sc_left(
    run: "Run", ydl: ytdlp.YtDlp, new: list[tuple[str, str]], limits: dict[str, float | None], known: set[str]
) -> None:
    """The songs of a run that did not come: SoundCloud's protected releases (left to the fallback), too long ones
    (held), or a hiccup (next run)."""
    with contextlib.closing(run.connect()) as con:
        for tid, url in new:
            if con.execute("SELECT 1 FROM songs WHERE key = ? AND archived = 1", (f"soundcloud:{tid}",)).fetchone():
                NO_FILE.pop(tid, None)
                continue
            NO_FILE[tid] = time.monotonic()
            meta = ydl.meta(url, run.stop)
            locked = meta is not None and not meta.get("formats")
            limit = limits[f"soundcloud:{tid}"]
            if meta and (locked or (limit and (meta.get("duration") or 0) > limit)):  # (a long one: held)
                named = (meta.get(k) or "" for k in ("uploader", "artist", "title"))
                artist, title = _names(con, *named, known)
                with con:
                    if _song(con, f"soundcloud:{tid}", "soundcloud", artist=artist, title=title,
                             length=meta.get("duration") or 0, url=url) and locked:  # fmt: skip
                        con.execute("UPDATE songs SET unavailable = ? WHERE key = ?",
                                    (NOT_ON_SOUNDCLOUD, f"soundcloud:{tid}"))  # fmt: skip
                        run.after.add("fallback")


def _readable(run: "Run", key: str, readable: bool, why: str = "") -> None:
    with contextlib.closing(run.connect()) as con:
        availability.list_readable(con, key, readable, why)


def _undated(con: sqlite3.Connection, s: Source, tracks: list[tuple[str, str]]) -> bool:
    """A likes list with songs whose like is not timed yet (new ones; all, before Echolot kept the times)."""
    if not s.url.rstrip("/").endswith("/likes"):
        return False  # (a set tells no times)
    timed = {r["song_key"] for r in last_read(con, s.key) if r["added"] is not None}
    return any(f"soundcloud:{tid}" not in timed for tid, _ in tracks)


def _name(con: sqlite3.Connection, s: Source) -> str:
    """A list's name for the job's line: its own, else the one its source last gave (a Spotify list's sources
    carry none), else its address."""
    row = con.execute("SELECT title FROM lists WHERE key = ?", (s.key,)).fetchone()
    return s.title or (row["title"] if row and row["title"] else "") or s.url


def _sc_token(con: sqlite3.Connection, vault: "Vault", key: str) -> str | None:
    """The SoundCloud token of a list's oldest follower who has one (who may read it if it is private)."""
    return next((t for uid in sources.followers(con, key) if (t := sc_api.token_of(con, vault, uid))), None)


def _sc_changed(con: sqlite3.Connection, s: Source, states: dict[str, str], refused: bool = False) -> bool:
    """A SoundCloud list to read: its state changed or is unknown, or it was last read an hour ago (a
    download that failed is tried again; it leaves no trace in the list's state). Unknown because its
    follower's token was refused: only hourly, not every list read again every few minutes."""
    row = con.execute("SELECT snapshot, fetched, fetched_at FROM lists WHERE key = ?", (s.key,)).fetchone()
    state = states.get(s.url)
    if not (row and row["fetched"] and row["fetched_at"]) or (row["snapshot"] != state if state else not refused):
        return True
    if db.get_meta(con, READ_AGAIN + s.key):  # (a song kept by hand, to download)
        return True
    return datetime.datetime.fromisoformat(row["fetched_at"]) < datetime.datetime.now() - datetime.timedelta(hours=1)


READ_AGAIN = "read_again:"  # meta READ_AGAIN<list key>: read the list at the next run (web/takes: a song kept)
HELD_ALL = "SELECT song_key, list_key FROM list_held WHERE list_key LIKE 'soundcloud:%'"
# the uploads followed artists' lists take (library/artists): downloaded as the SoundCloud lists' songs are
ARTIST_SC = (
    f"FROM list_songs l JOIN songs s ON s.key = l.song_key WHERE l.list_key LIKE '{followed.KEY}%' "
    "AND s.service = 'soundcloud' AND s.url LIKE 'https://soundcloud.com/%'"
)
ARTIST_LISTS = f"SELECT l.song_key, l.list_key {ARTIST_SC}"
ARTIST_UPLOADS = f"SELECT DISTINCT substr(s.key, 12), s.url {ARTIST_SC}"


def _forget_meta(run: "Run", key: str) -> None:
    with contextlib.closing(run.connect()) as con, con:
        con.execute("DELETE FROM meta WHERE key = ?", (key,))


SC_PAGE = "https://soundcloud.com/"


def _sc_pages(run: "Run", ydl: ytdlp.YtDlp, urls: dict[str, str]) -> None:
    """Store the track pages of the listed songs (songs.url; the web pages link to them). A set lists only
    its first tracks in full, the others by API address: their page is asked for once."""
    with contextlib.closing(run.connect()) as con:
        known = dict(con.execute("SELECT substr(key, 12), coalesce(url, '') FROM songs WHERE service = 'soundcloud'"))
        pages = {tid: url for tid, url in urls.items() if url.startswith(SC_PAGE)}
        for tid, url in urls.items():
            if tid in pages or known.get(tid, SC_PAGE).startswith(SC_PAGE) or run.stop.is_set():
                continue  # a page, a page known already, or a song not stored yet (its download stores it)
            if (page := (ydl.meta(url, run.stop) or {}).get("webpage_url") or "").startswith(SC_PAGE):
                pages[tid] = page
        with con:
            rows = [(page, f"soundcloud:{tid}", page) for tid, page in pages.items()]
            con.executemany("UPDATE songs SET url = ? WHERE key = ? AND url IS NOT ?", rows)


def _names(
    con: sqlite3.Connection, uploader: str, artist: str, title: str, known: set[str] | None = None
) -> tuple[str, str]:
    """A SoundCloud track's artist and title (ytdlp.artist_title) without release decoration
    (tagging.clean_title: "[Free DL]", "( deleting soon save it on spotify )"), turned round when the title
    is an artist of your Spotify songs (`known`, if read already: _spotify_artists) and the artist is not:
    "Outside (Hardstyle) - crypvolk", uploaded by neither."""
    a, t = ytdlp.artist_title(uploader, artist, title)
    t = tagging.clean_title(t, a)
    known = _spotify_artists(con) if known is None else known
    if t.count("(") != t.count(")") or t.count("[") != t.count("]"):
        log.info("soundcloud: an odd title, as uploaded? %r -> %s - %s", title, a, t)
    if rules.artist_key(t) in known and rules.artist_key(a) not in known:
        return t, a
    return a, t


def _spotify_artists(con: sqlite3.Connection) -> set[str]:
    """The artist keys of your Spotify songs (_names)."""
    rows = con.execute("SELECT artist, artists FROM songs WHERE service = 'spotify'")
    names = [n for r in rows for n in [r["artist"], *json.loads(r["artists"] or "[]")] if n]
    return {rules.artist_key(n) for n in names}


def _file_pages(con: sqlite3.Connection, tracks: Path) -> dict[str, list[str]]:
    """Library file -> the track pages in its source tags (_page_key). They are kept in files.pages and read
    again only from a file that changed since (a restart reads nothing again); a file changed after the last
    library scan is read, not kept (the scan notes the change first)."""
    out, keep = {}, []
    for path, mtime, pages in con.execute(f"SELECT path, mtime, pages FROM files WHERE {existing.OWN}").fetchall():
        try:
            now = int((tracks / path).stat().st_mtime)
        except OSError:
            continue
        if pages is not None and now == mtime:
            out[path] = json.loads(pages)
            continue
        out[path] = [_page_key(u) for u in tagging.read(tracks / path)["sources"] if u.startswith("http")]
        if now == mtime:
            keep.append((json.dumps(out[path]), path, mtime))
    with con:
        con.executemany("UPDATE files SET pages = ? WHERE path = ? AND mtime = ?", keep)
    return out


def _page_key(url: str) -> str:
    return url.split("?", 1)[0].rstrip("/").casefold()


def _filed_before(
    run: "Run", ydl: ytdlp.YtDlp, token: str | None, new: list[tuple[str, str]]
) -> tuple[list[tuple[str, str]], int]:
    """New SoundCloud songs a library file already is, by its source tag holding exactly the track's page
    (Echolot wrote it when it filed the file as this song, or another Echolot did): linked, not downloaded.
    Anything less certain is downloaded and checked by its audio (recordings.already). A track listed by its
    API address gets its page first (with a login 50 per request, else one by one). Returns the songs left
    to download and how many were linked."""
    with contextlib.closing(run.connect()) as con:
        cat = catalog.Catalog.from_db(con)
        tagged = _file_pages(con, run.paths.tracks)
        pages: dict[str, catalog.Entry] = {}
        for e in cat.entries:
            for page in tagged.get(e.path, []):
                pages.setdefault(page, e)
        resolved: dict[str, str] = {}
        api = [tid for tid, url in new if "://api" in url] if pages else []  # (api-v2.soundcloud.com/tracks/<id>)
        for i in range(0, len(api) if token else 0, 50):
            try:
                found = sc_api.tracks(token, api[i : i + 50])
            except sc_api.SoundCloudError as e:
                log.info("soundcloud pages: %s", e)
                break
            resolved |= {str(t.get("id")): t.get("permalink_url") or "" for t in found}
        for tid in api if not token else []:
            resolved[tid] = (ydl.meta(dict(new)[tid], run.stop) or {}).get("webpage_url") or ""
        left, linked = [], 0
        for tid, url in new:
            page = resolved.get(tid) or url
            e = pages.get(_page_key(page)) if "://api" not in page else None
            if e is None:
                left.append((tid, url))
                continue
            tags = tagging.read(run.paths.tracks / e.path)  # the file's names are the song's (Echolot wrote them)
            artist, title = (tags["artists"] or [e.path.partition("/")[0]])[0], tags["title"] or e.title
            key = f"soundcloud:{tid}"
            with con:
                _song(con, key, "soundcloud", artist=artist, title=title, length=e.duration, url=page)
                con.execute("UPDATE songs SET archived = 1, unavailable = NULL WHERE key = ?", (key,))
            want = Want(artist, title, e.duration, key)
            recordings.link(con, run.paths, key, want, e, "its page in the file's source tag")
            run.note(f"SoundCloud: {artist} – {title}: in the library already ({e.path}), not downloaded")
            linked += 1
        if linked:
            catalog.match_songs(con)
        return left, linked


def _file_sc(run: "Run", d: dict[str, str], url: str, work: Path, known: set[str]) -> int:
    """File one SoundCloud download (its title often holds the artist: _names, `known`: _spotify_artists)."""
    key = f"soundcloud:{d['id']}"
    with contextlib.closing(run.connect()) as con:
        keep_hires = options.get(con, options.Files).keep_hires
    try:
        prepared = audio.prepare(Path(d["path"]), keep_hires)
    except audio.Rejected as e:
        log.warning("soundcloud %s: %s", key, e)
        return 0
    length = float(d["duration"] or 0) if d["duration"] not in ("NA", "") else 0
    with contextlib.closing(run.connect()) as con:
        artist, title = _names(con, d["uploader"], d["artist"], d["title"], known)
        stored = con.execute("SELECT artist FROM songs WHERE key = ?", (key,)).fetchone()
        if stored and rules.artist_key(stored[0]) == rules.artist_key(artist):  # (as named: a followed artist's)
            artist = stored[0]
        want = Want(artist, title, length, key)
        with con:
            _song(con, key, "soundcloud", artist=artist, title=title, length=length, url=url)
        index = recordings.Index(catalog.Catalog.from_db(con))
        if same := recordings.already(run.paths, prepared.path, title, length or audio.probe(prepared.path)[0], index):
            genuine = prepared.path.suffix.lower().lstrip(".") in audio.LOSSLESS and not prepared.fake
            if not genuine or same.genuine:  # the library has it under other names: linked, not filed twice
                prepared.path.unlink(missing_ok=True)
                with con:
                    con.execute("UPDATE songs SET archived = 1, unavailable = NULL WHERE key = ?", (key,))
                recordings.link(con, run.paths, key, want, same, "the same audio")
                return 0
            want = Want(same.path.partition("/")[0], same.title, same.duration, key)  # a FLAC takes over its name
        page = url if url.startswith("https://soundcloud.com/") else ""  # a set lists some tracks by API address
        action, dest = filing.file_into(con, run.paths, prepared.path, want, "soundcloud", fake=prepared.fake, url=page)
        if dest is None:
            return 0
        stem = dest.relative_to(run.paths.tracks).with_suffix("").as_posix()
        with con:
            con.execute("UPDATE songs SET stem = ?, archived = 1, unavailable = NULL WHERE key = ?", (stem, key))
        if action == "duplicate":
            return 0
        finish(run, con, dest, want, cover=work / f"{d['id']}.jpg")
        return 1


def _sc_meta(s: Source, info: dict[str, Any]) -> tuple[str, str | None]:
    """Name and cover of a SoundCloud list: a set keeps its own title and artwork; likes get
    'SoundCloud Likes' and Echolot's likes cover (SoundCloud has none)."""
    if s.url.rstrip("/").endswith("/likes"):
        user = s.url.rstrip("/").rsplit("/", 2)[-2]
        return "SoundCloud Likes" if s.name == "SoundCloud Likes" else f"{user} – SoundCloud Likes", sc_api.LIKES_IMAGE
    thumbs = [t.get("url") for t in info.get("thumbnails") or [] if t.get("url")]
    cover = None
    if thumbs:
        cover = re.sub(r"-(?:mini|tiny|small|badge|t67x67|large|t300x300|crop|t500x500|original)\.(jpg|png)$",
                       "-t500x500.jpg", thumbs[-1])  # fmt: skip
    return info.get("title") or info.get("album") or s.url, cover
