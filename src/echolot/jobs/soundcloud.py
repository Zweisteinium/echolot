"""The New SoundCloud songs job: the followed lists that changed, and the download of their new songs and of followed
artists' uploads through yt-dlp."""

import contextlib
import datetime
import json
import logging
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.jobs import availability, bandcamp
from echolot.jobs.lists import last_read, name_of, playlists, store, store_song
from echolot.library import artists as followed
from echolot.library import audio, catalog, existing, filing, recordings, rules, tagging, takes
from echolot.library.arrivals import finish
from echolot.library.filing import Want
from echolot.library.titles import spotify_artists, track_names
from echolot.services import soundcloud as sc_api
from echolot.services import ytdlp
from echolot.settings import options, sources
from echolot.settings.sources import Source, sync_table

if TYPE_CHECKING:
    from echolot.jobs.worker import Run
    from echolot.settings.vault import Vault

log = logging.getLogger(__name__)
NOT_ON_SOUNDCLOUD = "not downloadable from SoundCloud"
# SoundCloud songs not to download: downloaded and still in the library (a file that left it, e.g.
# retired in review, is fetched again), or handed out to nobody
SC_HAVE = (
    "SELECT substr(key, 12) FROM songs WHERE service = 'soundcloud' "
    "AND (archived AND file IS NOT NULL OR unavailable IS NOT NULL)"
)

NO_FILE: dict[str, float] = {}  # track id -> when its download last gave no file (time.monotonic)
NO_FILE_WAIT = 3600  # s until a followed artist's upload in it is tried again (a playlist's song: _sc_changed)


def run(run: "Run") -> str:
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
        names = {s.key: name_of(con, s) for s in srcs}  # read while the database is open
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
                store(con, s, ids, row["title"], None, states.get(s.url), added=liked.get(s.key))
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
        artists_known = spotify_artists(con)  # (track_names: once per run, not per song)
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
                artist, title = track_names(con, *named, known)
                with con:
                    if store_song(con, f"soundcloud:{tid}", "soundcloud", artist=artist, title=title,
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
                store_song(con, key, "soundcloud", artist=artist, title=title, length=e.duration, url=page)
                con.execute("UPDATE songs SET archived = 1, unavailable = NULL WHERE key = ?", (key,))
            want = Want(artist, title, e.duration, key)
            recordings.link(con, run.paths, key, want, e, "its page in the file's source tag")
            run.note(f"SoundCloud: {artist} – {title}: in the library already ({e.path}), not downloaded")
            linked += 1
        if linked:
            catalog.match_songs(con)
        return left, linked


def _file_sc(run: "Run", d: dict[str, str], url: str, work: Path, known: set[str]) -> int:
    """File one SoundCloud download (its title often holds the artist: track_names, `known`: spotify_artists)."""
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
        artist, title = track_names(con, d["uploader"], d["artist"], d["title"], known)
        stored = con.execute("SELECT artist FROM songs WHERE key = ?", (key,)).fetchone()
        if stored and rules.artist_key(stored[0]) == rules.artist_key(artist):  # (as named: a followed artist's)
            artist = stored[0]
        want = Want(artist, title, length, key)
        with con:
            store_song(con, key, "soundcloud", artist=artist, title=title, length=length, url=url)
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
