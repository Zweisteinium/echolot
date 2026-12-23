"""An artist's releases with their songs, and where each song is: its library file, or its place on their list. Of a
followed artist from what the job read (artist_releases, artist_songs), without a request; of another from Deezer's
answer for one release (matched). A recording is on several releases (artists.recordings_of) while one of its songs
stands for it on the list, so each release that has the recording shows it as that song: in the library, missing or
held."""

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from echolot.library import artists, catalog, recordings, rules

ALBUMS, SINGLES, APPEARS = "albums", "singles", "appears"  # a release's group, by its kind
GROUP = {"album": ALBUMS, "compile": ALBUMS, "ep": SINGLES, "single": SINGLES, "appears": APPEARS, "found": APPEARS}
IN, NEW = "in", "new"  # a song's place besides list_held.why: on the list, not sorted yet (the job's next run)
EACH = "SELECT value FROM json_each(?)"


def followed(con: sqlite3.Connection, artist_id: str) -> dict[str, Any]:
    """The releases of a followed artist, the newest first: {releases, uploads}. A release: id, title, kind, group,
    released, songs (those of it that are the artist's, in its order), have (how many are in the library), by (whose
    it is, when another's). A song: as artist_releases keeps it, with its key, file (None: not in the library), place
    (IN, NEW or list_held.why) and at (the song standing for its recording on their list). uploads: the songs only
    their SoundCloud profile has, if those count."""
    rows = artists.rows_of(con, artist_id, artists.sources_of(con, artist_id))
    name, key = rules.artist_key(artists.name_of(con, artist_id)), artists.key_of(artist_id)
    places = dict(con.execute("SELECT song_key, why FROM list_held WHERE list_key = ?", (key,)).fetchall())
    places |= {r[0]: IN for r in con.execute("SELECT song_key FROM list_songs WHERE list_key = ?", (key,))}
    found = artists.recordings_of(rows)
    files = _files(con, [s for g in found for s in g])
    songs: dict[str, list[dict[str, Any]]] = {}
    uploads = []
    for g in found:
        keys = [artists.song_key(s) for s in g]
        at = next((k for k in keys if places.get(k) == IN), None) or next((k for k in keys if k in places), None)
        file = files.get(at) or next((files[k] for k in keys if k in files), None)
        where = {"at": at, "place": places.get(at, NEW), "file": file}
        shown = [s | {"key": k} | where for s, k in zip(g, keys, strict=True)]
        released = [s for s in shown if s["kind"] != "upload"]
        uploads += [] if released else shown[:1]
        for s in released:
            songs.setdefault(s["release"], []).append(s)
    releases = []
    for r in rows:
        if not (theirs := songs.get(r["release"])) or r["kind"] == "upload":  # (a radio show's episode has none)
            continue
        theirs.sort(key=lambda s: (s.get("disc") or 1, s.get("position") or 0))
        by = list(dict.fromkeys(s["artist"] for s in theirs if rules.artist_key(s["artist"]) != name))
        out = {"id": r["release"], "title": r["title"], "kind": r["kind"], "group": GROUP.get(r["kind"], ALBUMS)}
        out |= {"released": r["released"], "songs": theirs, "have": sum(s["file"] is not None for s in theirs)}
        releases.append(out | {"by": by[0] if len(by) == 1 and len({s["artist"] for s in theirs}) == 1 else ""})
    newest = lambda x: x["released"] or ""  # noqa: E731
    return {
        "releases": sorted(releases, key=newest, reverse=True),
        "uploads": sorted(uploads, key=newest, reverse=True),
    }


def _files(con: sqlite3.Connection, songs: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Song key -> the library file of the song: its own (songs.file), else one of a song of its ISRC that is as long
    and of the same name and version (a live take may carry the studio recording's ISRC)."""
    keys = json.dumps([_key(s) for s in songs])
    out = dict(con.execute(f"SELECT key, file FROM songs WHERE file IS NOT NULL AND key IN ({EACH})", (keys,)))
    isrcs = json.dumps(list({isrc for s in songs if (isrc := recordings.isrc_key(s["isrc"]))}))
    by_isrc: dict[str, list[sqlite3.Row]] = {}
    sql = "SELECT isrc, title, length, file FROM songs WHERE file IS NOT NULL AND NOT close_match AND "
    for r in con.execute(f"{sql} upper(replace(isrc, '-', '')) IN ({EACH})", (isrcs,)):
        by_isrc.setdefault(recordings.isrc_key(r["isrc"]), []).append(r)
    for s in songs:
        same = (r["file"] for r in by_isrc.get(recordings.isrc_key(s["isrc"]), ()) if _same(s, r))
        if _key(s) not in out and (file := next(same, None)):
            out[_key(s)] = file
    return out


def _key(s: Mapping[str, Any]) -> str:
    return s.get("key") or artists.song_key(s)


def _same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    versions = rules.version_words(a["title"]) == rules.version_words(b["title"])
    named = recordings.core(a["title"]) == recordings.core(b["title"])
    return versions and named and rules.same_length(a["length"], b["length"])


def matched(con: sqlite3.Connection, songs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The songs of a release of an artist nobody follows (deezer.release_songs) with their library file, by their
    ISRC, else by their names and length (as Search finds them); place: None, no list has them."""
    songs = [dict(s) | {"key": artists.song_key(s), "at": None, "place": None} for s in songs]
    files, named = _files(con, songs), None
    for s in songs:
        if (file := files.get(s["key"])) is None:
            named = named or catalog.Catalog.from_db(con, theirs=True)
            file = next((e.path for e in named.song(s["artist"], s["title"], s["length"])), None)
        s["file"] = file
    return songs
