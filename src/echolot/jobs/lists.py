"""What the jobs reading followed lists share (store a list, read_lists) and the Spotify playlists job. An
unreadable
list keeps its last state and songs are never forgotten: list_songs holds what is taken, list_held the rest,
list_history all it ever had."""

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
    """Store a list's songs (unknown ones left out) with history and changes. `added`: when each came, per the
    source."""
    today = datetime.date.today().isoformat()
    known = {r[0] for r in con.execute(f"SELECT key FROM songs WHERE key IN ({', '.join('?' * len(ids))})", ids)}
    ids = [k for k in ids if k in known]
    rows = last_read(con, s.key)
    before, since = [r[0] for r in rows if r[2]], {r[0]: r[1] for r in rows if r[1]}
    now, added = _utc(datetime.datetime.now(datetime.UTC).isoformat()), added or {}
    state = con.execute("SELECT fetched FROM lists WHERE key = ?", (s.key,)).fetchone()
    if state is None:  # unfollowed while being read
        return
    first = not state["fetched"]  # its songs predate Echolot knowing the list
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
        combined.settle(con)  # one synced again rejoins its combined playlists


def last_read(con: sqlite3.Connection, key: str) -> list[sqlite3.Row]:
    """With when added and whether taken (1) or held (0)."""
    listed = "SELECT song_key, added, 1 FROM list_songs WHERE list_key = ?"
    held = "SELECT song_key, added, 0 FROM list_held WHERE list_key = ?"
    return con.execute(f"{listed} UNION ALL {held}", (key, key)).fetchall()


def unchanged(
    con: sqlite3.Connection, key: str, title: str | None = None, cover: str | None = None, creator: str | None = None
) -> None:
    """Same songs: update when, title, cover and maker. No commit."""
    con.execute(
        "UPDATE lists SET fetched_at = ?, title = coalesce(?, title), cover_url = coalesce(?, cover_url), "
        "creator = coalesce(?, creator) WHERE key = ?",
        (db.now(), title, cover, creator, key),
    )


def _utc(when: str | None) -> str | None:
    """ISO 8601 (no zone: local) to UTC, None for none and Spotify's 1970 of very old playlists."""
    try:
        t = datetime.datetime.fromisoformat(when or "").astimezone(datetime.UTC)
    except ValueError:
        return None
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t.year > 2000 else None


def _dates(items: list[dict[str, Any]]) -> dict[str, str | None]:
    """first place"""
    out: dict[str, str | None] = {}
    for it in items:
        out.setdefault(f"spotify:{it['id']}", it.get("added"))
    return out


def store_wished(con: sqlite3.Connection, user_id: int, songs: list[tuple[str, dict[str, Any]]]) -> None:
    """Store a user's downloads (web/wishes), newest first. Searched like Spotify songs, library ones linked at
    once."""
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
    """A blanked value keeps the known one (Spotify blanks names of removed songs). False without any name."""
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
        "artist_alias = CASE WHEN excluded.artist = songs.artist THEN songs.artist_alias END",
        (key, service, cur["artist"], cur["title"], cur["album"] or "", float(cur["length"] or 0),
         cur["artists"], cur["isrc"], cur["url"], *(cur[k] for k in FACTS)),
    )  # fmt: skip
    return True


FACTS = ("released", "track", "tracks", "disc")


def _new_songs(run: "Run", con: sqlite3.Connection, before: set[str]) -> str:
    """Start search_new for never-searched songs, naming those this run brought in (not in `before`)."""
    after = acquire.unsearched(con)
    if after:
        run.after.add("search_new")
    new = len(after - before)
    return f"; {new} new songs to search" if new else ""


def active_users(con: sqlite3.Connection) -> list[int]:
    """Oldest first, without unowned lists and accounts gone from Navidrome."""
    sql = "SELECT id FROM users WHERE NOT disabled AND id IN (SELECT user_id FROM sources) ORDER BY id"
    return [r[0] for r in con.execute(sql)]


ReadList = Callable[[sqlite3.Connection, spotify.Spotify | None, Source], bool]


def read_lists(run: "Run", service: str, failure: type[Exception], read: ReadList) -> str:
    """Read followed lists with `read`, a failing one keeps its last listing, and link and search new songs."""
    label = SERVICE_NAMES[service]
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        srcs = [s for s in sources.followed(con) if s.service == service]
        if not srcs:
            return f"no {label} playlists"
        before = acquire.unsearched(con)
        try:
            sp: spotify.Spotify | None = spotify.Spotify(con, run.vault)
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
                    break
                log.warning("%s %s: %s (keeping the last listing)", service, s.key, e)
                failed.append(f"{s.title or s.key}: {e}")
                availability.list_readable(con, s.key, False, str(e))
        new = _new_songs(run, con, before)
        linked = _link(run, con, sp)
    read = playlists(done) if service != followed.SERVICE else f"{done} artist{'' if done == 1 else 's'}"
    message = f"{read}, {changed} changed" + (f", failed: {'; '.join(failed)}" if failed else "")
    return message + (f", {linked} found on Spotify for recording" if linked else "") + new


SERVICE_NAMES = {"youtube": "YouTube", "deezer": "Deezer", followed.SERVICE: "Artists"}


def _link(run: "Run", con: sqlite3.Connection, sp: spotify.Spotify | None) -> int:
    """Link new songs to their Spotify tracks, so they can be recorded at once."""
    if sp is None or run.stop.is_set():
        return 0
    try:
        return spotify_links.refresh(con, sp, options.get(con, options.Spotify).market, run.stop)
    except spotify.SpotifyError as e:
        log.info("spotify links: %s", e)
        return 0


def name_of(con: sqlite3.Connection, s: Source) -> str:
    """Spotify sources carry no title of their own."""
    row = con.execute("SELECT title FROM lists WHERE key = ?", (s.key,)).fetchone()
    return s.title or (row["title"] if row and row["title"] else "") or s.url


# ---------------------------------------------------------------- Spotify


def sync(run: "Run") -> str:
    """Read the lists, then check availability of new songs. Only never-searched songs start search_new, so
    Soulseek jobs
    give way only for real work."""
    with contextlib.closing(run.connect()) as con:
        before = acquire.unsearched(con)
    message = fetch_spotify(run)
    with contextlib.closing(run.connect()) as con:
        try:
            availability.check_new(con, run)
        except spotify.SpotifyResting:
            pass
        except spotify.SpotifyError as e:
            log.warning("availability of new songs: %s", e)
        return message + _new_songs(run, con, before)


def fetch_spotify(run: "Run") -> str:
    """Read the changed Spotify lists with each user's login, asking the snapshots first so no change costs few
    requests.
    A shared list is read once. While Spotify rests none counts as unreadable."""
    with contextlib.closing(run.connect()) as con:
        sync_table(con)
        if (until := spotify.resting_until(con)) > time.time():
            return str(spotify.SpotifyResting(until))
        try:
            return _fetch_spotify(run, con)
        except spotify.SpotifyResting as e:
            return str(e)


GONE_AGAIN = datetime.timedelta(hours=1)  # a list gone (spotify.GONE) is asked again after this


def _gone_lately(con: sqlite3.Connection, key: str) -> bool:
    since = db.get_meta(con, f"gone:{key}")
    return bool(since) and datetime.datetime.fromisoformat(since) > datetime.datetime.now() - GONE_AGAIN


def _fetch_spotify(run: "Run", con: sqlite3.Connection) -> str:
    """A gone list keeps its last listing and is asked hourly."""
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

    accounts: dict[str, dict[str, Any]] = {}  # an account's snapshots and likes, once a run
    for uid in active_users(con):
        mine = [s for s in sources.user_lists(con, uid) if s.service == "spotify" and s.key not in seen]
        if not mine:
            continue
        try:
            sp = spotify.Spotify(con, run.vault, uid)
        except spotify.SpotifyError:
            continue  # another follower or the app reads them
        try:
            account = accounts.setdefault(sp.me().get("id") or f"user {uid}", {})  # two users may share an account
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
    if public:  # no connected follower: the app reads public playlists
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


ALIASES_PER_RUN = 50  # per run (one per artist, per song for blanked names)


def _blanked(artist: str, artists: str | list | None) -> bool:
    """Spotify's "." for a withheld artist name (Timati in English), or empty."""
    names = json.loads(artists) if isinstance(artists, str) else artists or []
    return any(not re.search(r"\w", n or "") for n in [artist, *names])


def _aliases(con: sqlite3.Connection, sp: spotify.Spotify) -> int:
    """English names for other-script artists (songs.artist_alias, '' asked and none), once per artist, and per
    song
    for blanked names. Returns how many got one."""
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


EMBEDDED = "embed:"  # snapshot prefix of playlists read through Spotify's embed
EMBED_EVERY = datetime.timedelta(minutes=30)  # the embed reports no changes


def _fetch_spotify_list(
    con: sqlite3.Connection, sp: spotify.Spotify, s: Source, known: dict[str, dict], likes: str | None
) -> bool:
    """Playlists the API withholds are read through the embed. True if read."""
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
    """Read through the embed at most every EMBED_EVERY, song details from the API. True if changed."""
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
    meta = {k: it.get(k) for k in FACTS} | {"album": it["album"], "length": it["length"], "isrc": it["isrc"]}
    names = {"artist": it["artist"], "title": it["title"], "artists": json.dumps(it["artists"])}
    store_song(con, f"spotify:{it['id']}", "spotify", **names, **meta)


def _read_spotify_list(
    con: sqlite3.Connection, sp: spotify.Spotify, s: Source, known: dict[str, dict], likes: str | None, pid: str | None
) -> bool:
    listed = known.get(pid) or {} if pid else {}
    if pid and not listed.get("snapshot"):
        listed = sp.playlist(pid)
    details = lambda: listed if "owner" in listed else sp.playlist(pid or "")  # noqa: E731
    snapshot = likes if pid is None else listed["snapshot"]
    row = con.execute("SELECT snapshot, fetched, creator FROM lists WHERE key = ?", (s.key,)).fetchone()
    if row and row["fetched"] and snapshot and row["snapshot"] == snapshot:
        creator = details().get("owner") if pid and not row["creator"] else None
        title = s.title or listed.get("name") or (LIKES_TITLE if pid is None else None)  # renamed, same snapshot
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
    rows = con.execute(sql, (s.key, s.key)).fetchall()  # the whole last reading
    before, undated = [r[0] for r in rows], any(r[1] is None for r in rows)
    if (
        pid is None
        and before
        and not undated
        and (liked := sp.liked_since({k.removeprefix("spotify:") for k in before}, len(before)))
    ):
        with con:  # only new likes: read up to the first known (saves 120 requests for 6000 likes)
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
