"""Which releases of the lists' library songs Discogs lacks, with a submission suggestion from Beatport (Discogs
takes
no streaming-only release). Only with Discogs on, only for the lists the page's Check asks for. Nothing is
submitted."""

import contextlib
import functools
import json
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from echolot import db
from echolot.services import beatport, discogs, navidrome
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
REQUEST = "discogs_request"  # meta: JSON {"list": key, "again": bool}
SONGS = (
    "SELECT s.key, s.artist, s.artists, s.album, s.released, s.tracks, s.file, l.key AS list_key, "
    "l.title AS list_title FROM songs s JOIN list_songs ls ON ls.song_key = s.key JOIN lists l ON l.key = ls.list_key "
    "WHERE s.service = 'spotify' AND s.file IS NOT NULL AND s.album > ''"
)
VERSION = re.compile(  # what a store adds to a title and Discogs leaves out, or the reverse
    r"\s*[(\[](?:original|extended|radio|club)(?:\s+(?:mix|edit|version))?[)\]]"
    r"|\s+-\s+(?:original|extended)\s+mix$|\s+-?\s*\b(?:ep|single)$",
    re.I,
)


@dataclass
class Album:
    """An album Spotify names, by the songs' first artist."""

    key: str
    artist: str
    title: str
    released: str = ""
    tracks: int = 0
    artists: list[str] = field(default_factory=list)
    songs: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    lists: dict[str, str] = field(default_factory=dict)


def words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _core(text: str) -> str:
    return words(VERSION.sub("", text))


def same_title(a: str, b: str) -> str:
    """'exact' (case and punctuation aside), 'close' (only store additions differ) or ''."""
    if words(a) and words(a) == words(b):
        return "exact"
    return "close" if _core(a) and _core(a) == _core(b) else ""


@functools.lru_cache(maxsize=1 << 16)  # the sidebar count asks for every album of the lists
def album_key(artist: str, title: str) -> str:
    return f"{words(artist)}|{words(title)}"


def album_keys(con: sqlite3.Connection, uid: int | None = None) -> set[str]:
    sql = (
        "SELECT DISTINCT s.artist, s.album FROM songs s JOIN list_songs ls ON ls.song_key = s.key "
        "WHERE s.service = 'spotify' AND s.file IS NOT NULL AND s.album > ''"
    )
    if uid is not None:
        sql += " AND ls.list_key IN (SELECT key FROM sources WHERE user_id = ? AND enabled)"
    return {album_key(artist, album) for artist, album in con.execute(sql, () if uid is None else (uid,))}


def albums(con: sqlite3.Connection, list_key: str | None = None, uid: int | None = None) -> dict[str, Album]:
    sql, args = SONGS, []
    if list_key:
        sql, args = sql + " AND l.key = ?", [list_key]
    if uid is not None:
        sql += " AND l.key IN (SELECT key FROM sources WHERE user_id = ? AND enabled)"
        args.append(uid)
    out: dict[str, Album] = {}
    for r in con.execute(sql + " ORDER BY s.artist COLLATE NOCASE, s.album COLLATE NOCASE", args):
        key = album_key(r["artist"], r["album"])
        a = out.setdefault(key, Album(key, r["artist"], r["album"], r["released"] or "", r["tracks"] or 0))
        if r["key"] not in a.songs:
            a.songs.append(r["key"])
            a.files.append(r["file"])
            a.artists += [n for n in json.loads(r["artists"] or "[]") or [r["artist"]] if n not in a.artists]
        a.lists[r["list_key"]] = r["list_title"]
    return out


def _by(names: list[str], others: list[str]) -> bool:
    return bool({words(n) for n in names} & {words(n) for n in others} - {""})


def match(a: Album, releases: list[discogs.Release]) -> tuple[str, dict[str, Any] | None]:
    """(listed, the File release), (digital, one in other formats) or (missing, None)."""
    fits = []
    for r in releases:
        how = same_title(a.title, r.title)
        if how and (r.artists.lower() in ("various", "various artists") or _by(a.artists, discogs.names(r.artists))):
            fits.append((how != "exact", not r.digital, r))
    if not fits:
        return "missing", None
    close, physical, best = min(fits, key=lambda f: f[:2])
    found = {"id": best.id, "title": f"{best.artists} - {best.title}", "formats": list(best.formats)}
    found |= {"label": best.label, "catno": best.catno, "year": best.year, "url": best.url, "exact": not close}
    return ("digital" if physical else "listed"), found


def in_store(a: Album) -> dict[str, Any]:
    fits = []
    for h in beatport.search(f"{a.artist} {a.title}"):
        how = same_title(a.title, str(h.get("release_name") or ""))
        names = [str(x.get("artist_name") or "") for x in h.get("artists") or []]
        if how and _by(a.artists, names):
            date = str(h.get("release_date") or "")[:10]
            fits.append((how != "exact", h.get("track_count") != a.tracks, date != a.released, h["release_id"]))
    return beatport.release(min(fits)[-1]) if fits else {}


def genres(con: sqlite3.Connection, run: "Run") -> dict[str, str]:
    """Library file -> first Navidrome genre, {} without Navidrome."""
    svc = navidrome.service(con, run.vault)
    if svc is None:
        return {}
    tracks = f"/{run.paths.tracks.name}/"
    out = {}
    try:
        for s in svc.songs():
            path = "/" + (s.get("path") or "")
            if (at := path.find(tracks)) >= 0 and s.get("genre") and not s.get("missing"):
                out[path[at + len(tracks) :]] = str(s["genre"])
    except navidrome.NavidromeError as e:
        log.info("discogs: no genres from Navidrome: %s", e)
    return out


def run(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        if not options.get(con, options.Discogs).enabled:
            return "Discogs is off"
        token = run.vault.get(con, discogs.TOKEN)
        ask = json.loads(db.get_meta(con, REQUEST) or "{}")
        known = {r[0] for r in con.execute("SELECT album FROM discogs")}
        todo = [a for a in albums(con, ask.get("list")).values() if ask.get("again") or a.key not in known]
        todo = run.todo(todo, key=lambda a: a.key)
        genre_of = genres(con, run) if todo and token else {}
    if not token:
        return "no Discogs token"
    if not todo:
        return "nothing new"
    counts: Counter[str] = Counter()
    failed: list[str] = []
    store_ok = True
    for a in run.each(todo, lambda a: f"{a.artist} – {a.title}"):
        try:
            state, found = match(a, discogs.search(token, a.artist, a.title))
        except discogs.Refused as e:
            run.note(f"{e}: stopped")
            return f"stopped: {e} ({sum(counts.values())} releases before)"
        except discogs.DiscogsError as e:
            run.note(f"{a.artist} – {a.title}: {e}")
            failed.append(str(e))
            continue
        store = None
        if state != "listed" and store_ok:
            try:
                store = in_store(a)
            except beatport.Refused as e:
                store_ok = False
                run.note(f"{e}: Beatport is not asked again in this run")
            except beatport.BeatportError as e:
                run.note(f"{a.artist} – {a.title}: {e}")
        top = Counter(g for f in a.files if (g := genre_of.get(f))).most_common(1)
        with contextlib.closing(run.connect()) as con:
            _store(con, a, state, found, store, top[0][0] if top else "")
        run.handled.add(a.key)
        counts[state] += 1
    done = f"{sum(counts.values())} releases: {counts['listed']} on Discogs, "
    done += f"{counts['digital']} only in other formats, {counts['missing']} missing"
    done += f", {len(failed)} failed ({failed[-1]})" if failed else ""
    return done + run.gave_way()


def _store(con: sqlite3.Connection, a: Album, state: str, found: dict | None, store: dict | None, genre: str) -> None:
    now = db.now()
    store_json = json.dumps(store) if store is not None else None
    with con:
        con.execute(
            "INSERT INTO discogs (album, artist, title, state, found, store, genre, checked) VALUES (?, ?, ?, ?, ?, ?, "
            "?, ?) ON CONFLICT (album) DO UPDATE SET artist = excluded.artist, title = excluded.title, state = "
            "excluded.state, found = excluded.found, store = coalesce(excluded.store, discogs.store), genre = "
            "excluded.genre, checked = excluded.checked",
            (a.key, a.artist, a.title, state, json.dumps(found) if found else None, store_json, genre, now),
        )
