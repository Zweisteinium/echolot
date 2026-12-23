"""The followed lists as they are at their source: what the jobs that read them share (storing a list and its songs,
read_lists), and the Spotify playlists job (sync), through Spotify's API. The other services' are jobs of their own:
artists, deezer, soundcloud, youtube. A list that can't be read keeps its last state.

Songs are never forgotten (their links, attempts and downloads stay); list_songs holds what a list has now and
Echolot takes, list_held the rest (library/takes), list_history what it ever had; songs coming and going are
changes (availability.record_list).
"""

import contextlib
import datetime
import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs import acquire, availability
from echolot.library import artists as followed
from echolot.library import catalog, combined, rules, spotify_links, takes
from echolot.services import spotify
from echolot.settings import options, sources
from echolot.settings.sources import LIKES_TITLE, Source, sync_table

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)


def playlists(n: int) -> str:
    """A count of playlists in a run's message: "1 playlist", "3 playlists"."""
    return f"{n} playlist{'' if n == 1 else 's'}"


def store(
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


def unchanged(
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
            store_song(con, key, sources.WISHED, **names, url=d.get("url") or None, **meta)
    store(con, s, [key for key, _ in songs], sources.WISHED_TITLE, None, added={k: d.get("liked") for k, d in songs})
    catalog.match_songs(con)


def store_song(con: sqlite3.Connection, key: str, service: str, **meta: Any) -> bool:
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


def _new_songs(run: "Run", con: sqlite3.Connection, before: set[str]) -> str:
    """The end of a list job: songs never searched start search_new, those this run brought in (not `before`:
    unsearched as it began) are named in its message."""
    after = acquire.unsearched(con)
    if after:
        run.after.add("search_new")
    new = len(after - before)
    return f"; {new} new songs to search" if new else ""


def active_users(con: sqlite3.Connection) -> list[int]:
    """The users whose lists are read, the oldest first (not the lists nobody owns yet, nor those of an
    account gone from Navidrome: theirs keep the last listing)."""
    sql = "SELECT id FROM users WHERE NOT disabled AND id IN (SELECT user_id FROM sources) ORDER BY id"
    return [r[0] for r in con.execute(sql)]


ReadList = Callable[[sqlite3.Connection, spotify.Spotify | None, Source], bool]  # a list's reader: True if it changed


def read_lists(run: "Run", service: str, failure: type[Exception], read: ReadList) -> str:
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
            run.say(f"synchronizing: {name_of(con, s)}", n, len(srcs))
            try:
                if read(con, sp, s):
                    changed += 1
                    run.note(f"{label}: {name_of(con, s)} changed, read again")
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


def name_of(con: sqlite3.Connection, s: Source) -> str:
    """A list's name for the job's line: its own, else the one its source last gave (a Spotify list's sources
    carry none), else its address."""
    row = con.execute("SELECT title FROM lists WHERE key = ?", (s.key,)).fetchone()
    return s.title or (row["title"] if row and row["title"] else "") or s.url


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
        run.say(f"synchronizing: {name_of(con, s)}")
        try:
            if _fetch_spotify_list(con, sp, s, known, likes):
                read += 1
                run.note(f"Spotify: {name_of(con, s)} changed, read again")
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
    for uid in active_users(con):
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
            unchanged(con, s.key)
        return False
    items = sp.tracks(meta["tracks"])
    with con:
        for it in items:
            _spotify_song(con, it)
    store(con, s, [f"spotify:{it['id']}" for it in items], meta["name"], meta["image"], snapshot, meta["owner"])
    return True


def _spotify_song(con: sqlite3.Connection, it: dict[str, Any]) -> None:
    """A song as spotify.song_of_track gives it."""
    meta = {k: it.get(k) for k in FACTS} | {"album": it["album"], "length": it["length"], "isrc": it["isrc"]}
    names = {"artist": it["artist"], "title": it["title"], "artists": json.dumps(it["artists"])}
    store_song(con, f"spotify:{it['id']}", "spotify", **names, **meta)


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
            unchanged(con, s.key, title, creator=creator)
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
        store(con, s, ids, title, cover, snapshot, creator, _dates(liked))
        return True
    items = sp.items(pid)
    if not items and before:
        raise spotify.SpotifyError("no songs listed although it had some (Spotify may withhold others' playlists)")
    with con:
        for it in items:
            _spotify_song(con, it)
    store(con, s, [f"spotify:{it['id']}" for it in items], title, cover, snapshot, creator, _dates(items))
    return True
