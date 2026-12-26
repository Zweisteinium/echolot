"""Queries behind the pages. A user id scopes to the songs, files and events of the lists they follow, None is
everyone's."""

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from sqlite3 import Connection, Row
from typing import Any
from urllib.parse import quote, urlsplit

from echolot import db
from echolot.jobs import acquire, bandcamp
from echolot.jobs.availability import GREYED_OUT, UNPLAYABLE
from echolot.jobs.soundcloud import NOT_ON_SOUNDCLOUD
from echolot.library import albums as grouped_albums
from echolot.library import artists as followed
from echolot.library import (
    audio,
    catalog,
    combined,
    discover,
    facts,
    identity,
    origin,
    recording,
    recordings,
    review,
    rules,
    unreleased,
)
from echolot.library import named as named_artists
from echolot.library.filing import Paths
from echolot.library.tagging import as_listed
from echolot.web import cache
from echolot.web.format import artist_url, credit_names, mmss, sentence
from echolot.web.pictures import thumb

TIERS = [*catalog.TIERS, ("missing", "Missing")]  # best first; a fake FLAC counts in its source's tier
_TIER = facts.TIER


def _limits(i: int) -> str:
    """catalog.LIMITS index: 0 high, 1 medium"""
    lim = catalog.LIMITS
    return f"MP3 {lim['mp3'][i]}, AAC and Vorbis {lim['aac'][i]}, Opus {lim['opus'][i]} kbps and up"


TIER_HINTS = {  # ring legend hover texts
    "lossless": "Genuine FLAC, not made from a lossy file.",
    "lossy-high": f"{_limits(0)}. As good as the original for nearly everyone.",
    "lossy-mid": f"{_limits(1)}. Good, not quite the original.",
    "lossy-low": "Below medium. Audibly lossy.",
    "missing": "Not in the library yet, still searched for.",
    "gone": "Gone from Spotify, and searched for everywhere in vain: Soulseek at its loosest, YouTube and SoundCloud.",
}


def scope(user: Any) -> int | None:
    """None for an admin who chose everyone's."""
    return None if user.everyone else user.id


def reach(user: Any) -> int | None:
    """None for an admin: whose songs and lists they may open."""
    return None if user.admin else user.id


def _mine(con: Connection, uid: int | None, column: str = "s.key") -> tuple[str, tuple]:
    """(SQL condition, args) for the user's songs."""
    return facts.mine(con, uid, column)


def _reachable(con: Connection, uid: int | None) -> tuple[str, tuple]:
    """Plus what their combined playlists keep."""
    if uid is None:
        return "1", ()
    (mine, args), (kept, more) = _mine(con, uid), combined.kept_for(uid)
    return f"({mine} OR {kept})", (*args, *more)


def _their_lists(uid: int | None) -> tuple[str, tuple]:
    """'' for everyone's"""
    return (f" AND ls.list_key IN ({_FOLLOWS})", (uid,)) if uid is not None else ("", ())


def _song_words(con: Connection, uid: int | None) -> list[tuple[str, str]]:
    """(folded artist and title words, key) per song, cached."""
    mine, args = _mine(con, uid)
    rows = con.execute(f"SELECT s.key, s.artist, s.artists, s.title, s.artist_alias FROM wanted s WHERE {mine}", args)
    out = []
    for r in rows:
        names = [r["artist"], *json.loads(r["artists"] or "[]"), r["artist_alias"] or "", r["title"]]
        out.append((rules.words(" ".join(names)), r["key"]))
    return out


def find(con: Connection, query: str, uid: int | None = None, limit: int = 8) -> list[dict[str, Any]]:
    """Songs holding every query word, those in the library first."""
    words = rules.words(query).split()
    if not words:
        return []
    keys = [key for text, key in cache.get(con, _song_words, uid) if all(f" {w}" in text for w in words)]
    if not keys:
        return []
    marks = ", ".join("?" * len(keys[:400]))
    theirs, list_args = _their_lists(uid)
    first_list = (
        "SELECT l.key || char(9) || coalesce(l.title, l.key) FROM list_songs ls JOIN lists l ON l.key = ls.list_key "
        f"WHERE ls.song_key = s.key{theirs} ORDER BY l.position LIMIT 1"
    )
    sql = (
        f"SELECT s.key, s.artist, s.title, s.length, s.file, f.quality, f.kbps, ({first_list}) AS place "
        f"FROM songs s LEFT JOIN files f ON f.path = s.file WHERE s.key IN ({marks}) "
        "ORDER BY s.file IS NULL, lower(s.artist), lower(s.title) LIMIT ?"
    )
    out = []
    for r in con.execute(sql, (*list_args, *keys[:400], limit)):
        list_key, _, list_title = (r["place"] or "").partition("\t")
        out.append(dict(r) | {"list_key": list_key, "list_title": list_title, "more": len(keys) > limit})
    return out


def quick_index(con: Connection, uid: int | None) -> dict[str, list[Any]]:
    """The search's index: every library song (the user's by its own key, others by FILE key), the user's songs without
    a file, their and followed artists (songs: the user's, here: all), and the user's lists, with folded words.
    In memory: matching takes 6 ms of 12,700 songs and 43 ms of 100,000 (2026-12), SQLite's FTS5 1 and 4 ms, but
    ranking what matched takes longer."""
    mine, args = _mine(con, uid)
    sql = (
        "SELECT s.key, s.artist, s.artists, s.artist_alias, s.title, s.length, s.file, f.size, f.mtime, f.quality, "
        f"f.kbps FROM wanted s JOIN files f ON f.path = s.file WHERE {mine} ORDER BY s.key"
    )
    songs, seen, spellings, counts, here = [], set(), defaultdict(Counter), Counter(), Counter()
    theirs = [s for s in cache.get(con, your_songs, uid) if s["key"].startswith(FILE)]
    rest = cache.get(con, other_songs, uid)
    others = {s["file"] for s in rest}
    for r in [*con.execute(sql, args), *(s | {"artist_alias": ""} for s in (*theirs, *rest))]:
        if r["file"] in seen:
            continue
        seen.add(r["file"])
        songs.append(song := _to_find(r))
        for name in dict.fromkeys(song["by"]):
            spellings[rules.artist_key(name)][name] += 1
            here[rules.artist_key(name)] += 1
            counts[rules.artist_key(name)] += r["file"] not in others
    mine_ids = _followed(con, uid)
    by_key = _by_key(con, mine_ids)
    for name in mine_ids.values():
        spellings[rules.artist_key(name)][name] += 0
    pictures, faces = followed.pictures(con, set(by_key.values())), named_artists.faces(con)
    found = []
    for key, names in spellings.items():
        name, aid = names.most_common(1)[0][0], by_key.get(key, "")
        picture = pictures.get(aid, "") if aid else faces.get(key, {}).get("picture", "")
        a = {"key": key, "name": name, "songs": counts[key], "here": here[key], "id": aid, "picture": picture}
        found.append(a | {"following": aid in mine_ids, "words": rules.words(name)})
    picked, following = _picked(con, uid), {a["key"] for a in found if a["following"]}
    for s in songs:
        keys = {rules.artist_key(name) for name in s["by"]}
        s["known"] = discover.known(max(here[k] for k in keys), bool(keys & following), picked.get(s["file"], 0))
    sql = "SELECT s.*, NULL AS size, NULL AS mtime, '' AS quality, NULL AS kbps FROM wanted s WHERE s.file IS NULL"
    missing = [_to_find(r) | {"known": 0.0} for r in con.execute(f"{sql} AND {mine} ORDER BY s.key", args)]
    where, user = (f" AND l.key IN ({_FOLLOWS})", (uid,)) if uid is not None else ("", ())
    lists = con.execute(
        f"SELECT l.key, l.title, {GROUP} AS grp, l.cover_url, count(ls.song_key) AS songs FROM lists l "
        f"LEFT JOIN list_songs ls ON ls.list_key = l.key WHERE l.service NOT IN (?, 'discover'){where} GROUP BY l.key ORDER BY l.position",
        (followed.SERVICE, *user),
    )
    playlists = [dict(r) | {"words": rules.words(r["title"])} for r in lists]
    for r in combined.of(con, uid):
        about = {"key": r["key"], "title": r["title"], "grp": "echolot", "cover_url": None}
        playlists.append(about | {"songs": len(cache.get(con, list_songs, r["key"])), "words": rules.words(r["title"])})
    texts = (x["words"] for x in (*songs, *missing, *found, *playlists))
    vocabulary = sorted({w for text in texts for w in text.split()})
    return {"songs": songs, "missing": missing, "artists": found, "playlists": playlists, "vocabulary": vocabulary}


def _to_find(r: Row | dict[str, Any]) -> dict[str, Any]:
    """A song of quick_index. Its words have each artist's name in one word too ("acdc" for AC/DC)."""
    names = json.loads(r["artists"] or "[]") or [r["artist"]]
    named = rules.words(" ".join([*names, r["artist_alias"] or "", r["title"]]))
    joined = [k for name in names if (k := rules.artist_key(name)) and f" {k} " not in named]
    song = {k: r[k] for k in ("key", "artist", "title", "length", "file", "size", "mtime", "quality", "kbps")}
    return song | {"by": names, "names": ", ".join(names), "words": named + "".join(f"{k} " for k in joined)}


def _picked(con: Connection, uid: int | None) -> dict[str, int]:
    """File -> how many of the user's playlists have it."""
    theirs, args = _their_lists(uid)
    sql = (
        "SELECT s.file, count(DISTINCT ls.list_key) FROM list_songs ls JOIN songs s ON s.key = ls.song_key "
        f"JOIN lists l ON l.key = ls.list_key WHERE s.file IS NOT NULL AND l.service NOT IN (?, 'discover'){theirs} "
        "GROUP BY s.file"
    )
    return dict(con.execute(sql, (followed.SERVICE, *args)).fetchall())


def _followed(con: Connection, uid: int | None = None) -> dict[str, str]:
    """Deezer id -> name of followed artists."""
    theirs, args = (" AND user_id = ?", (uid,)) if uid is not None else ("", ())
    sql = f"SELECT DISTINCT key FROM sources WHERE service = ? AND enabled{theirs}"
    rows = con.execute(sql, (followed.SERVICE, *args))
    aids = [aid for (key,) in rows if (aid := followed.artist_of(key))]
    names = dict(con.execute("SELECT artist, name FROM artist_settings WHERE name > ''"))
    titles = dict(con.execute("SELECT key, title FROM lists WHERE key LIKE ? AND title > ''", (followed.KEY + "%",)))
    return {aid: names.get(aid) or titles.get(followed.key_of(aid)) or "" for aid in aids}


def _by_key(con: Connection, following: dict[str, str]) -> dict[str, str]:
    """rules.artist_key -> Deezer id for artists Echolot knows."""
    ids = dict(con.execute("SELECT name, deezer_id FROM artist_suggestions WHERE deezer_id IS NOT NULL"))
    ids |= dict(con.execute("SELECT name, artist FROM artist_settings WHERE name IS NOT NULL"))
    ids |= {name: aid for aid, name in following.items()}
    return {rules.artist_key(name): aid for name, aid in ids.items() if name}


def artist_ids(con: Connection) -> dict[str, str]:
    return _by_key(con, _followed(con))


def artist_page(con: Connection, name: str) -> str:
    """Their page where known, else by name."""
    aid = cache.get(con, artist_ids).get(rules.artist_key(name))
    return f"/artists/{aid}" if aid else artist_url(name)


def library_artists(con: Connection, uid: int | None, user_id: int) -> list[dict[str, Any]]:
    """Artists of songs with a file, most songs first."""
    ids = cache.get(con, artist_ids)
    sql = "SELECT key FROM sources WHERE user_id = ? AND service = ? AND enabled"
    mine = {followed.artist_of(key) for (key,) in con.execute(sql, (user_id, followed.SERVICE))}
    found = [a for a in cache.get(con, quick_index, uid)["artists"] if a["here"]]
    pictures, faces = (
        followed.pictures(con, {ids[a["key"]] for a in found if a["key"] in ids}),
        named_artists.faces(con),
    )
    out = []
    for a in found:
        aid = ids.get(a["key"], "")
        href = f"/artists/{aid}" if aid else artist_url(a["name"])
        picture = pictures.get(aid, "") if aid else faces.get(a["key"], {}).get("picture", "")
        row = {"name": a["name"], "songs": a["here"], "words": a["words"]}
        out.append(row | {"href": href, "picture": picture, "following": bool(aid) and aid in mine})
    out.sort(key=lambda a: (-a["songs"], _order(a["name"])))
    return out


def library_artists_find(con: Connection, uid: int | None, user_id: int, query: str = "") -> list[dict[str, Any]]:
    found = cache.get(con, library_artists, uid, user_id)
    if not (words := rules.words(query).split()):
        return found
    return [a for a in found if all(f" {w}" in a["words"] for w in words)]


_LRC_STAMP = re.compile(r"^(?:\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\])+\s?")
LYRICS_STATES = {  # library/lyrics states
    "synced": "synced lyrics from LRCLIB",
    "plain": "lyrics from LRCLIB",
    "instrumental": "an instrumental, says LRCLIB",
    "own": "lyrics its file came with",
    "none": "none on LRCLIB yet, asked again monthly",
    "unreadable": "its file could not be read or written",
    "failed": "LRCLIB did not answer, asked again tomorrow",
}


FILE = "file:"  # the player's key of a library file


def file_song(con: Connection, key: str) -> str:
    """A song that has the file of a FILE key."""
    if not key.startswith(FILE):
        return key
    row = con.execute("SELECT min(key) FROM songs WHERE file = ?", (key.removeprefix(FILE),)).fetchone()
    return row[0] or key


def _a_file(con: Connection, path: str) -> dict[str, Any] | None:
    """The library files a song as "Artist/Artist - Title", your music folder's say it in tags."""
    sql = (
        "SELECT f.path AS file, f.size, f.mtime, f.quality, f.kbps, f.duration, s.artist, coalesce(s.artists, e.artists) AS "
        "artists, coalesce(s.title, e.title) AS title, e.artists IS NOT NULL AS yours, e.album FROM files f LEFT JOIN "
        "songs s ON s.key = (SELECT min(key) FROM songs WHERE file = f.path) LEFT JOIN existing e ON e.path = f.path "
        "WHERE f.path = ?"
    )
    row = con.execute(sql, (path,)).fetchone()
    if row is None:
        return None
    artist, title = catalog.named(path)
    if row["yours"]:
        artist = ", ".join(json.loads(row["artists"] or "[]")) or catalog.NO_ARTIST
    names = {"artist": row["artist"] or artist, "title": row["title"] or title, "length": row["duration"]}
    return {**dict(row), "key": FILE + path, **names}


def playable(con: Connection, key: str, uid: int | None = None) -> Row | dict[str, Any] | None:
    """A song with a library file, or any file by its FILE key: the music server plays them all."""
    if key.startswith(FILE):
        return _a_file(con, key.removeprefix(FILE))
    mine, args = _reachable(con, uid)
    sql = (
        "SELECT s.key, s.artist, s.artists, s.title, s.length, s.file, f.size, f.mtime, f.quality, f.kbps FROM songs s "
        "JOIN files f ON f.path = s.file "
        f"WHERE s.key = ? AND {mine}"
    )
    return con.execute(sql, (key, *args)).fetchone()


def playing_files(con: Connection, paths: Iterable[str], uid: int | None = None) -> dict[str, str]:
    """Every library file plays, so Search never offers a preview of one."""
    paths = list(dict.fromkeys(paths))
    if not paths:
        return {}
    marks, (mine, args) = ", ".join("?" * len(paths)), _mine(con, uid)
    sql = f"SELECT f.path, min(s.key) FROM songs s JOIN files f ON f.path = s.file WHERE f.path IN ({marks}) AND {mine}"
    theirs = dict(con.execute(sql + " GROUP BY f.path", (*paths, *args)).fetchall())
    known = con.execute(f"SELECT path FROM files WHERE path IN ({marks})", paths).fetchall()
    return {path: theirs.get(path) or FILE + path for (path,) in known}


def song(
    con: Connection, key: str, uid: int | None = None, paths: Paths | None = None, user_id: int | None = None
) -> dict[str, Any] | None:
    """Everything for the song panel: of any song in the library, a file's that has no song too, and of the user's
    missing ones. Else None."""
    mine, args = _reachable(con, uid)
    asked = con.execute(
        f"SELECT s.*, {db.play_url()} AS play, f.quality, f.kbps, f.size, f.mtime, f.duration AS file_length "
        f"FROM songs s LEFT JOIN files f ON f.path = s.file WHERE s.key = ? AND (f.path IS NOT NULL OR {mine})",
        (key, *args),
    )
    row = asked.fetchone()
    if row is None and key.startswith(FILE) and (found := _a_file(con, key.removeprefix(FILE))):
        row = dict.fromkeys(name for name, *_ in asked.description) | found | {"file_length": found["duration"]}
    if row is None:
        return None
    theirs, list_args = _their_lists(uid)
    lists = con.execute(
        "SELECT l.key, coalesce(l.title, l.key) AS title, l.service, ls.position FROM list_songs ls "
        f"JOIN lists l ON l.key = ls.list_key WHERE ls.song_key = ?{theirs} ORDER BY l.position, ls.position",
        (key, *list_args),
    ).fetchall()
    lyric = con.execute("SELECT * FROM lyrics WHERE path = ?", (row["file"],)).fetchone() if row["file"] else None
    text = ""
    if lyric and lyric["state"] in ("synced", "plain", "own") and paths is not None:
        raw = audio.read_lyrics(paths.tracks / row["file"]) or ""
        text = "\n".join(_LRC_STAMP.sub("", line) for line in raw.splitlines()).strip()
    avail = con.execute("SELECT state, since, detail, plays FROM availability WHERE song_key = ?", (key,)).fetchone()
    tried = None if row["file"] else next(iter(missing(con, None, paths, uid, song=key)), None)
    names = [r for r in lists if r["service"] == followed.SERVICE]
    lists = [r for r in lists if r["service"] != followed.SERVICE]
    out = dict(row) | {
        "lists": lists,
        "following": names,
        "lyrics": lyric,
        "lyrics_text": text,
        "availability": avail,
        "tried": tried,
    }
    out["same"] = _same_recording(con, row, uid)
    out["spotify"] = _on_spotify(con, row, avail, user_id)
    out["heard"] = con.execute("SELECT genre, second, bpm, bpm_sure FROM song_genres WHERE key = ?", (key,)).fetchone()
    return out | {"history": _history(con, key, uid)}


def _same_recording(con: Connection, row: Row, uid: int | None) -> list[Row]:
    """One file or one ISRC."""
    mine, args = _mine(con, uid)
    isrc = recordings.isrc_key(row["isrc"])
    same = "(s.file IS NOT NULL AND s.file = ?) OR (? != '' AND upper(replace(s.isrc, '-', '')) = ?)"
    sql = f"SELECT s.key, s.artist, s.title FROM wanted s WHERE s.key != ? AND ({same}) AND {mine} LIMIT 5"
    return con.execute(sql, (row["key"], row["file"], isrc, isrc, *args)).fetchall()


PLAYS = {  # availability state -> words after "Spotify"
    "taken_down": "No longer plays it (taken down).",
    "blocked": "Does not play it in this country.",
    "gone": "No longer has it.",
    "preview": "Plays a 30 s preview only.",
    "replaced": "Plays another release of it:",
}


LOSSLESS_ALREADY = "Lossless already. Nothing to record."


def _on_spotify(con: Connection, row: Row, avail: Row | None, user_id: int | None) -> dict[str, Any] | None:
    """plays, plays_as, how (a link was found), says and mark (Mitschnitt). None: a song from elsewhere not looked
    for on Spotify."""
    key, own = row["key"], row["key"].startswith("spotify:")
    link = None if own else con.execute("SELECT * FROM spotify_links WHERE song_key = ?", (key,)).fetchone()
    if not own and link is None:
        return None
    state, plays_as, how = avail["state"] if avail else None, None, ""
    if own:  # the availability check says more than greyed out
        greyed = row["unavailable"] == GREYED_OUT and state not in UNPLAYABLE
        plays = "No longer plays it (greyed out)." if greyed else PLAYS.get(state, "Plays it.")
        if state == "replaced" and avail["plays"]:
            plays_as = json.loads(avail["plays"])
    elif link["track_id"]:
        plays, plays_as = "Plays it as", json.loads(link["plays"] or "{}")
        how = recording.FOUND.get(link["how"], link["how"])
    else:
        plays = "No release of it plays here."
    linked = bool(own or link["track_id"])
    sid = (plays_as or {}).get("key", "").removeprefix("spotify:") if own else (link["track_id"] or "")
    plays_url = f"https://open.spotify.com/track/{sid}" if plays_as and sid else ""
    mark, compared = None, None
    if not linked:
        says = "Nothing to record."
    elif row["file"] and not row["close_match"] and row["quality"] == "lossless":
        says = LOSSLESS_ALREADY
    else:
        mark = recording.marks(con, user_id, [dict(row) | {"state": state}]).get(key) if user_id is not None else None
        if why := origin.marks(con, [key]).get(key):
            mark = recording.Mark("original", why)
        says = _says(con, key, mark, bool(row["file"]))
        if mark is not None and mark.kind == "best" and (b := recording.blocks(con).get(key)) is not None:
            compared = _compared(con, row["isrc"] or (plays_as or {}).get("isrc"), b["detail"])  # as web/recorders
    out = {"plays": plays, "plays_as": plays_as, "plays_url": plays_url, "how": how, "says": says, "mark": mark}
    plain = own and state in (None, "available") and not greyed and says == LOSSLESS_ALREADY  # nothing to tell
    return out | {"compared": compared, "plain": plain}


_AGAINST = re.compile(r"another recording than (the release's|your copy) \(([^)]+)\)")


def _compared(con: Connection, isrc: str | None, detail: str | None) -> dict[str, str] | None:
    """What a different-sounding recording was held against, with scores (from upload.different's words)."""
    if (m := _AGAINST.search(detail or "")) is None:
        return None
    url, store, by, isrc = "", "", "", identity.standard(isrc)
    heard = "SELECT {} FROM {} WHERE isrc = ? AND fingerprint IS NOT NULL"
    if m[1] == "the release's" and isrc:
        if ref := con.execute(heard.format("deezer_id", "refs"), (isrc,)).fetchone():
            url, store, by = f"https://www.deezer.com/track/{ref[0]}", "Deezer", "ISRC"
        elif ref := con.execute(heard.format("url", "apple_refs"), (isrc,)).fetchone():
            url, store, by = ref[0], "Apple Music", "names"
    shares = re.sub(r"\b[01]\.\d\d\b", lambda n: f"{round(float(n[0]) * 100)} %", m[2])  # "fingerprint 57 %"
    return {
        "against": "the release's preview" if m[1] == "the release's" else "your copy",
        "scores": shares,
        "url": url,
        "store": store,
        "by": by,
    }


def _says(con: Connection, key: str, mark: recording.Mark | None, have: bool) -> str:
    """Offered, or why not."""
    if mark is None:
        return "Offered for recording."
    if mark.kind == "gone":
        return "Cannot be recorded." + (" Your copy stays the best one for now." if have else "")
    if mark.kind == "best" and (b := recording.blocks(con).get(key)) is not None:
        return f"Not offered since {b['since'][:10]}. {sentence(recording.BEST.get(b['reason'], b['reason']))}."
    return f"{sentence(mark.why)}."


RECORDED = {  # recording_items.result -> (word, tone) for one that filed nothing
    "not_better": ("Not better", "recorded, no better than your copy"),
    "rejected": ("Rejected", "recorded, then rejected"),
    "wrong_song": ("Wrong song", "Spotify played another song"),
    "failed": ("Failed", "could not be recorded"),
    "found": ("Found meanwhile", "Echolot found it meanwhile"),
    "lossy_only": ("Lossy only", "Spotify plays it lossy only"),
    "skipped": ("Skipped", "skipped by you"),
}
FOUND_BY = {"tags": "matched by its tags", "file name": "matched by its file name"}
HISTORY = 10  # events and recordings in a panel


def _history(con: Connection, key: str, uid: int | None) -> list[dict[str, Any]]:
    """Events and the user's fruitless recordings, newest first."""
    sql = (
        "SELECT ts, action, source, reason, found, file_name, seconds, wanted_seconds FROM events WHERE song = ? "
        "ORDER BY id DESC LIMIT ?"
    )
    out = []
    for e in con.execute(sql, (key, HISTORY)):
        off = f"length {mmss(e['seconds'])}, wanted {mmss(e['wanted_seconds'])}" if e["seconds"] else ""
        full = catalog.unfoldered(e["reason"] or "") or off
        name = (e["found"] or e["file_name"] or "") if e["action"] in REJECTED else ""
        note = FOUND_BY.get(e["reason"]) or why(e["action"], e["reason"]) if e["reason"] else ""
        if not note and e["action"] in REJECTED:
            note = off
        word = e["action"].replace("-", " ").capitalize()
        if e["action"] in REJECTED and (e["reason"] or "").startswith("probable"):  # kept for review, not rejected
            word = "Very probably"
        out.append({"ts": e["ts"], "word": word, "source": e["source"], "name": name, "note": note, "full": full})
    theirs = "" if uid is None else " AND r.user_id = ?"
    sql = (
        "SELECT i.finished, i.result, i.detail FROM recording_items i JOIN recordings r ON r.id = i.recording_id "
        f"WHERE i.song_key = ? AND i.state = 'done' AND i.result IN ({', '.join('?' * len(RECORDED))}){theirs} "
        "ORDER BY i.finished DESC LIMIT ?"
    )
    for r in con.execute(sql, (key, *RECORDED, *([uid] if uid is not None else []), HISTORY)):
        word, note = RECORDED[r["result"]]
        if r["result"] == "rejected" and (r["detail"] or "").startswith(recording.DIFFERENT):
            word, note = "Sounds different", "another recording than the release's"
        said = {"name": "", "note": note, "full": r["detail"] or ""}
        out.append({"ts": r["finished"], "word": word, "source": "mitschnitt"} | said)
    return sorted(out, key=lambda h: h["ts"] or "", reverse=True)[:HISTORY]


def filter_songs(
    songs: list[dict[str, Any]], query: str, show: str = "", names: list[str] | None = None
) -> list[dict[str, Any]]:
    """`missing`: no file; `lossy`: not a genuine FLAC. `names`: song_words, if known."""
    words = rules.words(query).split()
    kept = []
    for n, s in enumerate(songs):
        if (show == "missing" and s["file"]) or (show == "lossy" and (not s["file"] or s["quality"] == "lossless")):
            continue
        if words and not all(f" {w}" in (names[n] if names else song_words(s)) for w in words):
            continue
        kept.append(s)
    return kept


def song_words(s: dict[str, Any]) -> str:
    return rules.words(f"{s['artist']} {s['title']}")


ADDED = ("new", "upgrade")
REJECTED = ("wrong-song", "mismatch", "damaged")


def overview(con: Connection, uid: int | None = None) -> dict[str, Any]:
    songs_of, _ = facts.tables(con)
    mine, args = _mine(con, uid, "f.key")
    library = con.execute(f"SELECT count(*), coalesce(sum(size), 0) FROM files f WHERE {catalog.COUNTED}").fetchone()
    files_of = catalog.COUNTED if uid is None else f"path IN (SELECT f.file FROM {songs_of} f WHERE {mine})"
    tiers_sql = f"SELECT {_TIER}, count(*), sum(f.quality = 'fake'), sum(size) FROM files f WHERE {files_of} GROUP BY 1"
    tiered = con.execute(tiers_sql, args).fetchall()
    files, size = sum(r[1] for r in tiered), sum(r[3] or 0 for r in tiered)
    found = "count(*), coalesce(sum(state IN ('synced', 'plain', 'own')), 0), coalesce(sum(state = 'synced'), 0)"
    on_file = f"path IN (SELECT path FROM files) AND {files_of}"  # rows of gone files go at the next Lyrics run
    looked, lyrics, synced = con.execute(f"SELECT {found} FROM lyrics WHERE {on_file}", args).fetchone()
    by_tier, file_fakes = {r[0]: r[1] for r in tiered}, sum(r[2] or 0 for r in tiered)
    since = db.now(-timedelta(hours=24))
    mine_events, events_args = _mine(con, uid, "song")
    sql = f"SELECT action, count(*), sum(bytes) FROM events WHERE ts >= ? AND {mine_events} GROUP BY action"
    day = {action: (n, b or 0) for action, n, b in con.execute(sql, (since, *events_args))}
    counts = "count(*) AS songs, count(f.file) AS have, count(DISTINCT f.file) AS in_lists, coalesce(sum(f.close), 0)"
    sums = f"{counts} AS close, {_TIER_SUMS}, coalesce(sum(f.fake), 0) AS fakes, {_GONE_SUM} AS gone"
    songs = con.execute(f"SELECT {sums} FROM {songs_of} f WHERE f.wanted AND {mine}", args).fetchone()
    theirs = "1" if uid is None else f"l.key IN ({_FOLLOWS})"
    missing = "count(DISTINCT CASE WHEN f.file IS NULL THEN f.recording END)"  # as the lists count them
    services = {
        r[0]: {"songs": r[1], "missing": r[2]}
        for r in con.execute(
            f"SELECT {GROUP} AS grp, count(DISTINCT f.key), {missing} FROM lists l JOIN list_songs ls "
            f"ON ls.list_key = l.key JOIN {songs_of} f ON f.key = ls.song_key WHERE {theirs} GROUP BY grp",
            (uid,) if uid is not None else (),
        )
    }
    wanted, have, in_lists, close = songs["songs"], songs["have"], songs["in_lists"], songs["close"]
    return {
        "scoped": uid is not None,
        "library_files": library[0],  # whole library
        "library_size": library[1],
        "services": services,  # distinct songs and missing per GROUP
        "song_tiers": _with_gone(tier_counts(songs), songs["gone"]),  # ring Songs, missing split in two
        "song_fakes": songs["fakes"],  # counted in their source's tier
        "files": files,
        "in_lists": in_lists,  # distinct files: one can be several songs
        "size": size,
        "tiers": [(key, label, by_tier.get(key, 0)) for key, label in catalog.TIERS],  # ring Files
        "file_fakes": file_fakes,
        "lossless": by_tier.get("lossless", 0),
        "wanted": wanted,
        "have": have,
        "close": close,  # of 'have'
        "added_24h": sum(day.get(a, (0, 0))[0] for a in ADDED),
        "added_bytes_24h": sum(day.get(a, (0, 0))[1] for a in ADDED),
        "rejected_24h": sum(day.get(a, (0, 0))[0] for a in REJECTED),
        "lyrics_looked": looked,  # files the Lyrics job looked at
        "lyrics": lyrics,  # from LRCLIB or their own
        "synced": synced,
    }


# sums over the song facts `f` (library/facts.py)
_TIER_SUMS = ", ".join(f"coalesce(sum(f.tier = '{k}'), 0) AS \"{k}\"" for k, _ in catalog.TIERS)
_GONE_SUM = "coalesce(sum(f.file IS NULL AND f.wiped), 0)"


def tier_counts(row: Row | dict) -> list[tuple[str, str, int]]:
    """(tier, label, songs) of a row with a column per tier."""
    counts = [(k, label, row[k] or 0) for k, label in catalog.TIERS]
    return [*counts, ("missing", "Missing", (row["songs"] or 0) - (row["have"] or 0))]


def _with_gone(tiers: list[tuple[str, str, int]], gone: int) -> list[tuple[str, str, int]]:
    """Missing split as BEST_TIERS."""
    *have, (_, _, missing) = tiers
    return [*have, (*BEST_TIERS[2][:2], missing - gone), (*BEST_TIERS[3][:2], gone)]


def tiers_of(songs: list[Row]) -> list[tuple[str, str, int]]:
    n: dict[str, int] = {}
    for r in songs:
        key = (r["tier"] or r["quality"] or "lossy-low") if r["file"] else "missing"
        n[key] = n.get(key, 0) + 1
    return [(k, label, n.get(k, 0)) for k, label in TIERS]


_WIPED = facts.WIPED  # as library/facts.py
_ORIGINAL = facts.ORIGINAL


BEST_TIERS = [  # (key, label, hover), best first
    ("best", "At their best", "Genuine FLAC, or the best copy there is."),
    ("better", "Could be better", "Lossy, a fake FLAC, or a close match."),
    ("missing", "Missing · still searching", TIER_HINTS["missing"]),
    ("gone", "Missing · seems wiped off the internet :(", TIER_HINTS["gone"]),
]


def best_tiers(con: Connection, uid: int | None = None) -> list[tuple[str, str, int]]:
    songs_of, _ = facts.tables(con)
    mine, args = _mine(con, uid, "f.key")
    sql = f"SELECT coalesce(sum(f.best), 0), {_GONE_SUM}, count(f.file), count(*) FROM {songs_of} f WHERE f.wanted"
    best, gone, have, songs = con.execute(f"{sql} AND {mine}", args).fetchone()
    counts = {"best": best, "better": have - best, "missing": songs - have - gone, "gone": gone}
    return [(k, label, counts[k]) for k, label, _ in BEST_TIERS]


def playlists(con: Connection, uid: int | None = None) -> list[Row]:
    """Followed lists but the artists', which are no playlists to a user."""
    return [r for r in cache.get(con, lists, uid) if r["service"] != followed.SERVICE]


def lists(con: Connection, uid: int | None = None) -> list[Row]:
    """Followed lists with tier counts. missing counts each song once (one ISRC is one song)."""
    owners = (
        "(SELECT group_concat(u.name, ', ') FROM sources src JOIN users u ON u.id = src.user_id "
        "WHERE src.key = l.key AND src.enabled) AS owners"
    )
    if uid is None:
        playlist, where, args = "l.playlist", "", ()
    else:
        mode = "(SELECT playlist FROM sources WHERE key = l.key AND user_id = ?)"
        playlist, where, args = f"{mode} AS playlist", f"WHERE l.key IN ({_FOLLOWS})", (uid, uid)
    songs_of, _ = facts.tables(con)
    figures = f"count(ls.song_key) AS songs, count(f.file) AS have, {_TIER_SUMS}, {_LIST_SUMS}"
    return con.execute(
        f"SELECT l.key, l.service, {GROUP} AS grp, l.title, l.url, {playlist}, l.fetched, {owners}, {figures} "
        f"FROM lists l LEFT JOIN list_songs ls ON ls.list_key = l.key LEFT JOIN {songs_of} f ON f.key = ls.song_key "
        f"{where} GROUP BY l.key ORDER BY l.position",
        args,
    ).fetchall()


_UNOBTAINABLE = "coalesce(sum(NOT (f.file IS NOT NULL AND NOT f.close) AND f.wiped), 0) AS unobtainable"
_MISSING = "count(DISTINCT CASE WHEN f.file IS NULL THEN f.recording END) AS missing"
_LIST_SUMS = f"coalesce(sum(f.best), 0) AS best, {_UNOBTAINABLE}, {_MISSING}"
_FOLLOWS = "SELECT key FROM sources WHERE user_id = ? AND enabled"
GROUP = "CASE WHEN l.service IN ('discover', 'local') THEN 'echolot' ELSE l.service END"


def offers(con: Connection) -> dict[str, Row]:
    """Song key -> Bandcamp offer."""
    sql = "SELECT * FROM bandcamp WHERE url > '' AND (price IS NOT NULL OR free)"
    return {r["song_key"]: r for r in con.execute(sql)}


def links(con: Connection) -> dict[str, Row]:
    """Song key -> free link outside Bandcamp."""
    return {r["song_key"]: r for r in con.execute("SELECT * FROM free_links WHERE url > ''")}


# only the songs Buy starts from
FROM = "CASE WHEN l.service = 'artist' THEN 'From following ' || l.title ELSE {} END"  # where a song comes from
_OFFERED = (
    "JOIN (SELECT song_key FROM bandcamp WHERE url > '' AND (price IS NOT NULL OR free) UNION SELECT song_key FROM "
    "free_links WHERE url > '') o ON o.song_key = s.key AND EXISTS (SELECT 1 FROM list_songs WHERE song_key = s.key)"
)


def buy(con: Connection, uid: int | None = None) -> list[Row]:
    """Songs without a genuine lossless copy that are sold or free, free first, then cheapest."""
    mine, args = _mine(con, uid)
    theirs, their_args = _their_lists(uid)
    return con.execute(
        "SELECT s.key, s.artist, s.title, s.length, s.file, f.quality, f.kbps, b.url AS offer, b.artist AS offer_artist, "
        "b.title AS offer_title, b.price, b.currency, b.free, b.result, b.checked, fl.url AS link, fl.site AS "
        "link_site, fl.label AS link_label, fl.fetch AS link_fetch, fl.result AS link_result, "
        f"(SELECT group_concat({FROM.format('l.title')}, ' · ') FROM list_songs ls JOIN lists l ON l.key = ls.list_key "
        f" WHERE ls.song_key = s.key{theirs}) AS in_lists "
        f"FROM songs s LEFT JOIN files f ON f.path = s.file {_OFFERED} "
        "LEFT JOIN bandcamp b ON b.song_key = s.key AND b.url > '' AND (b.price IS NOT NULL OR b.free) "
        "LEFT JOIN free_links fl ON fl.song_key = s.key AND fl.url > '' AND NOT EXISTS (SELECT 1 FROM origins o "
        f"WHERE o.song_key = s.key AND o.kind = 'free') AND NOT {_ORIGINAL} "  # the gate gave what it has
        "WHERE (b.song_key IS NOT NULL OR fl.song_key IS NOT NULL) AND (s.file IS NULL OR f.quality != 'lossless') "
        f"AND {mine} ORDER BY (coalesce(b.free, 0) OR fl.song_key IS NOT NULL) DESC, b.price IS NULL, b.price, "
        "s.artist COLLATE NOCASE",
        (*their_args, *args),
    ).fetchall()


OUTCOMES = {  # jobs/bandcamp.code -> (note, tone, meaning)
    "new": ("Filed", "ok-text", ""),
    "upgrade": ("Replaced", "ok-text", "It was better than your copy."),
    "confirm": ("In review", "", "It may be another version. Have a look in Review."),
    "duplicate": ("Not better", "muted", "It is no better than your copy."),
    "wrong-song": ("Not the song", "muted", "Its audio is another song or another version."),
    "mismatch": ("Another length", "muted", "It is much longer or shorter than the song."),
    "download failed": ("Download failed", "warn-text", "Echolot tries again next time."),
    "needs email": ("Needs an email", "warn-text", "Set one in Settings, Files."),
    "no file": ("No file", "warn-text", "Hypeddit gave no file. Open the page and do its steps by hand."),
    "no song": ("", "muted", ""),
    "by hand": ("", "warn-text", "Get it by hand and upload the song."),
    "elsewhere": ("", "", "The download page sends you there instead of giving a file."),
    "bad file": ("Bad file", "bad-text", ""),
}


def to_bandcamp(result: str | None) -> bool:
    """The free download only leads to Bandcamp: beside the song's Bandcamp offer it says nothing new."""
    return bool(result) and outcome(result)["text"] == "Leads to Bandcamp"


def outcome(result: str) -> dict[str, str]:
    """A gate that leads elsewhere links there."""
    code, _, said = result.partition(": ")
    text, tone, means = OUTCOMES.get(code, (sentence(result), "muted", ""))
    if code in ("no song", "by hand"):
        text = sentence(said)
    elif code == "elsewhere":
        host = (urlsplit(said).hostname or "").removeprefix("www.")
        text = "Leads to " + ("Bandcamp" if host.endswith("bandcamp.com") else host)
    elif said:
        means = " ".join([f"{sentence(said).rstrip('.')}.", means]).strip()
    href = said if code == "elsewhere" else "/review" if code == "confirm" else ""
    return {"text": text, "tone": tone, "means": means, "href": href}


def gate_songs(con: Connection, run: Any) -> list[dict[str, Any]]:
    """The run's Hypeddit songs: done, now or waiting."""
    keys, fetching, handled = list(run.queue), dict(run.fetching), set(run.handled)  # copies: the run's thread adds
    marks = ",".join("?" * len(keys))
    q = "SELECT s.key, s.artist, s.title, fl.result FROM songs s JOIN free_links fl ON fl.song_key = s.key"
    rows = {r["key"]: r for r in con.execute(f"{q} WHERE s.key IN ({marks})", keys)}
    out = []
    for key in (k for k in keys if k in rows):
        state = "done" if key in handled else "now" if key in fetching else "waiting"
        stage = fetching.get(key, {}).get("stage", "")
        out.append({**dict(rows[key]), "state": state, "stage": stage})
    return out


def gates_to_get(con: Connection) -> int:
    args = (bandcamp.GATE_SITE, *bandcamp.GATE_RETRY)
    return con.execute(f"SELECT COUNT(*) FROM ({bandcamp.GATES})", args).fetchone()[0]


def get_list(con: Connection, key: str, uid: int | None = None) -> Row | None:
    """A followed list or own combined one; None: anyone's."""
    if combined.is_one(key):
        return combined.get(con, key, uid)
    if uid is None:
        return con.execute("SELECT * FROM lists WHERE key = ?", (key,)).fetchone()
    return con.execute(f"SELECT * FROM lists WHERE key = ? AND key IN ({_FOLLOWS})", (key, uid)).fetchone()


LISTED_COVER = "coalesce(CASE WHEN r.listed = 'own' THEN r.listed_image END, r.image)"


def cover_sql(con: Connection) -> str:
    """SQL for a file's cover: the list's release's with covers as listed, else its own (tagging.release_of)."""
    return LISTED_COVER if as_listed(con) else "r.image"


def pictures(con: Connection, keys: list[str]) -> dict[str, str]:
    """The covers known of songs, with a file or without."""
    sql = (
        f"SELECT r.song_key, {cover_sql(con)} FROM song_releases r WHERE r.song_key IN (SELECT value FROM json_each(?))"
    )
    return {key: url for key, url in con.execute(sql, (json.dumps(keys),)) if url}


def list_songs(con: Connection, key: str) -> list[Row]:
    return _listed(con, *combined.rows(con, key))


def _listed(con: Connection, table: str, arg: str) -> list[Row]:
    return con.execute(
        "SELECT ls.position, s.key, s.service, s.artist, s.artists, s.title, s.length, s.unavailable, "
        f"{db.play_url()} AS url, s.isrc, "
        f"s.file, s.close_match, f.size, f.mtime, f.quality, f.tier, f.kbps, a.state, {cover_sql(con)} AS image FROM {table} ls "
        "JOIN songs s ON s.key = ls.song_key LEFT JOIN files f ON f.path = s.file "
        "LEFT JOIN availability a ON a.song_key = s.key LEFT JOIN song_releases r ON r.song_key = s.key "
        "ORDER BY ls.position",
        (arg,),
    ).fetchall()


def twins_in(con: Connection, key: str) -> dict[int, int]:
    """A combined playlist is deduplicated already."""
    return {} if combined.is_one(key) else same_as(cache.get(con, list_songs, key))


def same_as(songs: list[Row]) -> dict[int, int]:
    """position -> first position of the same recording (Spotify lists one per release)."""
    first: dict[str, int] = {}
    out = {}
    for s in songs:
        isrc = recordings.isrc_key(s["isrc"])
        marks = [m for m in (f"key:{s['key']}", s["file"] and f"file:{s['file']}", isrc and f"isrc:{isrc}") if m]
        if (seen := next((first[m] for m in marks if m in first), None)) is not None:
            out[s["position"]] = seen
        else:
            first.update(dict.fromkeys(marks, s["position"]))
    return out


LOCKED = "SoundCloud lets nobody download this upload. Other uploads are searched."
NOTES = {  # -> (text, style, hover, icon)
    "review": ("In review", "warn", "A download of another length waits in Review.", ""),
    "wiped": ("Seems wiped off the internet :(", "", TIER_HINTS["gone"], ""),
    "drm": ("DRM", "", "It fits, but SoundCloud only serves it encrypted.", "soundcloud"),
    "stalled": ("Stalls at peers", "warn", "Soulseek users have it, but no transfer started. It is tried again.", ""),
}
UNAVAILABLE = {  # songs.unavailable -> its note
    GREYED_OUT: ("Greyed out", "", "Spotify no longer plays it. It is searched first.", "spotify"),
    NOT_ON_SOUNDCLOUD: ("DRM", "", LOCKED, "soundcloud"),
    "not downloadable on SoundCloud (DRM)": ("DRM", "", LOCKED, "soundcloud"),  # older rows
    unreleased.UNAVAILABLE: ("File gone", "", "Nothing searches for unreleased songs. Upload it again.", ""),
}


def unavailable(reason: str) -> tuple[str, str, str, str]:
    return UNAVAILABLE.get(reason) or (sentence(reason), "", "", "")


def missing(
    con: Connection, list_key: str | None = None, paths: Paths | None = None, uid: int | None = None, song: str = ""
) -> list[dict[str, Any]]:
    """Missing songs with lists, searches and badges."""
    mine, mine_args = _mine(con, uid)
    theirs, their_args = _their_lists(uid)
    where, args = f"s.file IS NULL AND {mine}", [*their_args, *mine_args]
    if list_key:
        where += " AND EXISTS (SELECT 1 FROM list_songs WHERE song_key = s.key AND list_key = ?)"
        args.append(list_key)
    if song:
        where += " AND s.key = ?"
        args.append(song)
    place = FROM.format("l.title || ' #' || (ls.position + 1)")
    rows = con.execute(
        "SELECT s.key, s.service, s.artist, s.artists, s.title, s.length, s.unavailable, "
        f"{db.play_url()} AS url, s.isrc, s.file, s.close_match, NULL AS quality, av.state, a.tries, a.last_try, a.last_fallback, a.result, "
        f"a.fallback_result, {_WIPED} AS wiped, "
        f"(SELECT group_concat(place, ' · ') FROM (SELECT {place} AS place "
        f" FROM list_songs ls JOIN lists l ON l.key = ls.list_key WHERE ls.song_key = s.key{theirs} "
        " ORDER BY l.position, ls.position)) AS in_lists "
        "FROM wanted s LEFT JOIN attempts a ON a.song_key = s.key LEFT JOIN availability av ON av.song_key = s.key "
        f"WHERE {where} ORDER BY s.artist COLLATE NOCASE, s.title COLLATE NOCASE",
        args,
    ).fetchall()
    twins = recordings.twins(rows)  # one recording listed twice: one row
    places: dict[str, list[str]] = {}
    for r in rows:
        if r["in_lists"]:
            places.setdefault(twins.get(r["key"], r["key"]), []).append(r["in_lists"])
    rows = [r for r in rows if r["key"] not in twins]
    waits = cache.get(con, review.waiting, paths.music) if paths is not None else set()  # cached: reads the inbox
    return [_tried(r, waits) | {"in_lists": " · ".join(places.get(r["key"], []))} for r in rows]


def missing_count(con: Connection, uid: int | None = None) -> int:
    mine, args = _mine(con, uid)
    order = "ORDER BY s.artist COLLATE NOCASE, s.title COLLATE NOCASE"  # missing()'s order, in which twins group
    sql = f"SELECT s.key, s.isrc, s.length, NULL AS tries FROM wanted s WHERE s.file IS NULL AND {mine} {order}"
    rows = con.execute(sql, args).fetchall()
    return len(rows) - len(recordings.twins(rows))


def upload_songs(con: Connection, uid: int | None = None, key: str | None = None) -> list[Row]:
    """Songs an uploaded file can be, with their copy. Not the unreleased ones (their file is the song)."""
    mine, args = _mine(con, uid)
    one = " AND s.key = ?" if key is not None else ""
    return con.execute(
        "SELECT s.key, s.service, s.artist, s.artists, s.title, s.length, s.isrc, s.file, s.link, s.close_match, "
        "f.quality, f.kbps, coalesce(c.n, 1) - 1 AS shared, "
        "(SELECT source FROM lossy_sourced l WHERE s.file LIKE l.stem || '.%' AND length(s.file) - length(l.stem) <= 5) "
        "AS fake_source FROM wanted s LEFT JOIN files f ON f.path = s.file "
        "LEFT JOIN (SELECT file, count(*) AS n FROM songs WHERE file IS NOT NULL GROUP BY file) c ON c.file = s.file "
        f"WHERE {mine}{one} AND s.service != 'local' ORDER BY s.artist COLLATE NOCASE, s.title COLLATE NOCASE",
        (*args, key) if key is not None else args,
    ).fetchall()


def close_matches(con: Connection, uid: int | None = None) -> list[Row]:
    mine, args = _mine(con, uid)
    return con.execute(
        f"SELECT key, service, artist, title, length, {db.play_url()} AS url, file, f.duration FROM wanted s "
        f"JOIN files f ON f.path = s.file WHERE s.close_match AND {mine} "
        "ORDER BY artist COLLATE NOCASE, title COLLATE NOCASE",
        args,
    ).fetchall()


def _tried(r: Row, waits: set[str]) -> dict[str, Any]:
    """Searches and badges, most telling first. A download in Review means it is not wiped."""
    tries = r["tries"] or 0
    result = json.loads(r["result"]) if r["result"] else None
    fallback = json.loads(r["fallback_result"]) if r["fallback_result"] else None
    in_review, notes = r["key"] in waits, []
    wiped = bool(r["wiped"]) and not in_review
    if in_review:
        notes.append(NOTES["review"])
    if r["unavailable"] and not (wiped and r["unavailable"] == GREYED_OUT):
        notes.append(unavailable(r["unavailable"]))
    if wiped:
        notes.append(NOTES["wiped"])
    fetched = [t for site in ("youtube", "soundcloud") for t in ((fallback or {}).get(site) or {}).get("tried", [])]
    if any(t[2] == "DRM-protected" for t in fetched) and "DRM" not in [n[0] for n in notes]:
        notes.append(NOTES["drm"])
    stalled = [t for t in (result or {}).get("tried", []) if t[1] == "failed" and "no progress" in (t[2] or "")]
    if stalled and len(stalled) == len(result["tried"]):
        notes.append(NOTES["stalled"])
    return {
        **dict(r),
        "result": result,
        "fallback": fallback,
        "stage": acquire.stage(tries),
        "next_try": acquire.next_search(tries, r["last_try"]) if tries and r["service"] != "soundcloud" else None,
        "in_review": in_review,
        "wiped": wiped,
        "notes": notes,
    }


EVENT_FILTERS = {"added": ADDED, "rejected": REJECTED}


EVENTS = {  # action -> (label, pill style)
    "new": ("Added", "ok"),
    "upgrade": ("Upgraded", "ok"),
    "wrong-song": ("Rejected", "bad"),
    "mismatch": ("Rejected", "bad"),
    "damaged": ("Rejected", "bad"),
    "confirm": ("For review", "warn"),
    "duplicate": ("Already there", ""),
    "retired": ("Removed", "warn"),
    "renamed": ("Renamed", ""),
    "linked": ("Linked", ""),
    "recheck": ("Back in review", "warn"),
    "restored": ("Restored", ""),
    "retagged": ("Retagged", ""),
}
MATCHED = {"probable": ("probable match", "warn"), "review": ("from review", ""), "close": ("close match", "")}
# how a retired file's reason starts: upgrade or same audio
REPLACED = "replaced by genuine lossless"
UPGRADED = "replaced by "
SAME_AUDIO = "the same audio as "


def _words_like(columns: str, query: str) -> tuple[str, tuple]:
    """SQLite folds case for ASCII only, so "ä" is also tried as "Ä" (all, or first letter)."""
    where, args = "", ()
    for w in query.lower().split()[:20]:  # more make SQLite refuse
        big = re.sub(r"[^\x00-\x7f]+", lambda m: m[0].upper(), w)
        spelled = [re.sub(r"([\\%_])", r"\\\1", s) for s in dict.fromkeys((w, big, big[0] + w[1:]))]
        where += f" AND ({' OR '.join([f"{columns} LIKE ? ESCAPE '\\'"] * len(spelled))})"
        args += tuple(f"%{s}%" for s in spelled)
    return where, args


def activity(
    con: Connection, kind: str = "", limit: int = 300, uid: int | None = None, query: str = ""
) -> list[dict[str, Any]]:
    """Latest events; an upgrade or link and the file it replaced are one entry."""
    actions = (*EVENT_FILTERS[kind], "retired") if kind in EVENT_FILTERS else None
    where, args = _mine(con, uid, "e.song")
    if uid is not None:  # a replaced file's event has no song: fetched to pair it
        where = f"({where} OR (e.action = 'retired' AND e.song IS NULL))"
    if actions:
        where += f" AND e.action IN ({', '.join('?' * len(actions))})"
    named, named_args = _words_like("coalesce(e.artist, '') || ' ' || coalesce(e.title, '') || ' ' || e.path", query)
    sql = f"SELECT e.*, {db.play_url()} AS song_url FROM events e LEFT JOIN songs s ON s.key = e.song WHERE {where}"
    found = (*args, *(actions or ()), *named_args, 2 * limit)
    rows = con.execute(f"{sql}{named} ORDER BY e.id DESC LIMIT ?", found).fetchall()
    replaced = {r["id"]: r for r in rows if r["action"] == "retired" and (r["reason"] or "").startswith(UPGRADED)}
    partners = {e["id"]: was for e in rows if e["action"] == "upgrade" and (was := _replaced(e, replaced))}
    merged = {r["id"]: r for r in rows if r["action"] == "retired" and (r["reason"] or "").startswith(SAME_AUDIO)}
    gone = {e["id"]: was for e in rows if e["action"] == "linked" and (was := _merged(e, merged))}
    taken = {was["id"] for was in (*partners.values(), *gone.values())}
    out = []
    for e in rows:
        if e["action"] == "retired" and (kind or e["id"] in taken or (uid is not None and not e["song"])):
            continue  # paired, or fetched only for pairing
        entry = _entry(e)
        if was := partners.get(e["id"]):
            entry["was"], entry["was_bytes"] = _quality(was, was["reason"].startswith(REPLACED)), was["bytes"]
        if was := gone.get(e["id"]):
            entry["note"] = f"Same audio as {_stem(e['path'])} · its own file removed"
        out.append(entry)
    out = out[:limit]
    origins = _origins(con, list({a["key"] for a in out if a["key"]}), uid)
    for a in out:
        a["origin"] = origins.get(a["key"])
    return out


def _origins(con: Connection, keys: list[str], uid: int | None) -> dict[str, dict[str, str]]:
    """Each song's first list (the user's), with all its lists' titles."""
    if not keys:
        return {}
    still = "EXISTS (SELECT 1 FROM list_songs ls WHERE ls.list_key = h.list_key AND ls.song_key = h.song_key)"
    mine = " AND src.user_id = ?" if uid is not None else ""
    sql = (
        f"SELECT h.song_key, l.title, {GROUP} AS grp, group_concat(u.name, ', ') AS who, min(h.first_seen) AS seen, "
        f"max({still}) AS still FROM list_history h JOIN lists l ON l.key = h.list_key "
        "LEFT JOIN sources src ON src.key = h.list_key AND src.enabled LEFT JOIN users u ON u.id = src.user_id "
        f"WHERE h.song_key IN ({', '.join('?' * len(keys))}){mine} GROUP BY h.song_key, h.list_key "
        "ORDER BY h.song_key, seen, still DESC, l.position"
    )
    out: dict[str, dict[str, str]] = {}
    for r in con.execute(sql, (*keys, *((uid,) if uid is not None else ()))):
        title = r["title"].removeprefix("Echolot · ")
        if o := out.get(r["song_key"]):
            o["all"] += f", {title}"
        else:
            out[r["song_key"]] = {"title": title, "group": r["grp"], "who": r["who"] or "", "all": title}
    return out


def _replaced(upgrade: Row, replaced: dict[int, Row]) -> Row | None:
    """Retired within a few events, same name."""
    stem = _stem(upgrade["path"]).lower()
    for n in range(upgrade["id"] - 4, upgrade["id"] + 5):
        if (r := replaced.get(n)) and _stem(r["path"]).lower().startswith(stem):
            del replaced[n]
            return r
    return None


def _merged(link: Row, merged: dict[int, Row]) -> Row | None:
    """Retired within a few events, naming the linked file."""
    for n in range(link["id"] - 4, link["id"] + 5):
        if (r := merged.get(n)) and r["reason"].startswith(f"{SAME_AUDIO}{link['path']} "):
            del merged[n]
            return r
    return None


def _stem(path: str | None) -> str:
    return (path or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]


def _quality(e: Row, lossy_flac: bool = False) -> tuple[str, int] | None:
    """`lossy_flac`: a FLAC replaced by a lossless upgrade counts as fake (not so if replaced by hand)."""
    if not e["ext"]:
        return None
    fake = bool(e["fake"]) or (lossy_flac and e["ext"] in catalog.LOSSLESS)
    return catalog.Entry(f"-/-.{e['ext']}", 0, e["kbps"] or 0, fake).quality, e["kbps"] or 0


def _entry(e: Row) -> dict[str, Any]:
    action, reason = e["action"], (e["reason"] or "").strip()
    label, style = EVENTS.get(action, (action.capitalize(), ""))
    song = f"{e['artist']} – {e['title']}" if e["artist"] else _stem(reason.rpartition("(was ")[2] or e["path"])
    song = "Your library" if action == "retagged" else song
    entry: dict[str, Any] = {"ts": e["ts"], "label": label, "style": style, "key": e["song"], "url": e["song_url"]}
    entry |= {"song": song, "source": e["source"], "quality": _quality(e), "seconds": e["seconds"], "bytes": e["bytes"]}
    entry |= {
        "tag": None,
        "note": "",
        "title": catalog.unfoldered(reason),
        "diff": None,
        "was": None,
        "was_bytes": None,
    }
    if action in ("new", "upgrade", "duplicate"):
        entry["tag"] = MATCHED.get(e["matched"] or "")
    elif action in (*REJECTED, "confirm"):
        wanted = e["wanted_seconds"]
        entry["diff"] = e["seconds"] - wanted if action == "mismatch" and wanted and e["seconds"] else None
        entry["tag"] = None if action == "confirm" else (why(action, reason), "bad")
        entry["note"] = f"“{(e['found'] or e['file_name'] or '').strip()}”" if e["found"] or e["file_name"] else ""
    else:
        entry["quality"] = None if action in ("retired", "renamed", "linked") else entry["quality"]
        entry["note"] = _readable(action, reason)
    return entry


def why(action: str, reason: str) -> str:
    """A rejection's reason in short."""
    if action == "mismatch":
        return "another length"
    for test, why in (
        (reason.startswith("artist "), "another artist"),
        ("audio differs" in reason, "unlike the release"),
        ("marked wrong" in reason, "No match before"),
        ("another version" in reason or "lacks the version" in reason, "another version"),
        (reason.startswith("title ") or "reading of tag" in reason, "another title"),
        ("probable matches need a review" in reason, "kept for review"),
        (reason.startswith(("damaged FLAC", "cut-off FLAC")), "damaged file"),
    ):
        if test:
            return why
    return reason.split(" (", 1)[0][:50] or "not the song"


def _probably(reason: str) -> str:
    """Why a match is only probable."""
    if m := re.search(r"but adds '(.+?)'; ", reason):
        return f"it adds “{m[1]}”"
    if m := re.match(rf"probable: '(.+)' {rules.NAMED_ALIKE}", reason):
        return f"named alike: “{m[1]}”"
    if "credits the song's own artist" in reason:
        return "it credits the song's own artist"
    return "the title with extras" if rules.CORE_TITLE in reason else reason.removeprefix("probable: ")


def plainly(reason: str) -> str:
    """The reason in plain words, its score kept ("(0.62)")."""
    score = m[0] if (m := re.search(r"\(\d\.\d+\)", reason)) else ""
    probable = reason.startswith("probable: ")  # what differs: "'X (OM)' has the core title, but adds 'OM'"
    for test, said in (
        ("audio differs" in reason, f"the audio differs from the release {score}".strip()),
        ("marked wrong" in reason, "you answered No match to it before"),
        (probable, _probably(reason)),
        ("probable matches need a review" in reason, "very probably the song, for you to confirm"),
        (reason.startswith("artist "), "it does not name the song's artist"),
        (reason.startswith("title ") or "reading of tag" in reason, ""),
        ("another version" in reason or "lacks the version" in reason, "another version"),
        (reason.startswith(("damaged FLAC", "cut-off FLAC")), "a damaged file"),
    ):
        if test:
            return said
    return reason


def _readable(action: str, reason: str) -> str:
    text = reason.split(" (was ", 1)[0].removeprefix("back in review: ")
    for wrong in ("no match in review", "marked wrong in review"):
        text = text.replace(wrong, "No match in review")
    text = text.replace(REPLACED, "replaced by a genuine FLAC")
    if action == "linked" and text.startswith("same recording as "):
        text = "same recording as " + _stem(text.removeprefix("same recording as ").split(" (", 1)[0])
    if action == "renamed" and " (was " in reason:
        text = "close match" if text.startswith("close match") else text
        text = f"{text} · was “{_stem(reason.rpartition('(was ')[2].rstrip(')'))}”"
    return text[:1].upper() + text[1:]


# ---- Availability and Changes

CHANGES = {  # change -> (label, pill style)
    "added": ("Added", "ok"),
    "removed": ("Removed", "warn"),
    "replaced": ("Another release", ""),
    "re-uploaded": ("Re-uploaded", ""),
    "taken_down": ("Taken down", "bad"),
    "blocked": ("Blocked here", "bad"),
    "gone": ("Gone", "bad"),
    "preview": ("Preview only", "warn"),
    "available": ("Plays again", "ok"),
    "unreadable": ("Not readable", "bad"),
    "readable": ("Readable again", "ok"),
}
CHANGE_FILTERS = {
    "unavailable": ("taken_down", "blocked", "gone", "preview", "available", "replaced"),
    "lists": ("added", "removed", "re-uploaded", "unreadable", "readable"),
}


def unavailable_now(con: Connection, uid: int | None = None) -> tuple[list[Row], int]:
    """Also how many play as another release (Spotify relinks)."""
    mine, args = _mine(con, uid)
    rows = con.execute(
        "SELECT a.state, a.since, a.detail, s.key, s.service, s.artist, s.title, s.url, s.file FROM availability a "
        f"JOIN wanted s ON s.key = a.song_key WHERE a.state NOT IN ('available', 'replaced') AND {mine} "
        "ORDER BY a.state = 'preview', a.since DESC, s.artist COLLATE NOCASE",
        args,
    ).fetchall()
    relinked = "FROM availability a JOIN wanted s ON s.key = a.song_key WHERE a.state = 'replaced'"
    sql = f"SELECT count(*) {relinked} AND {mine}"
    return rows, con.execute(sql, args).fetchone()[0]


LYRICS_FOUND = ("synced", "plain", "own")


def with_lyrics(
    con: Connection, uid: int | None = None, kind: str = "", query: str = "", limit: int = 500
) -> tuple[list[Row], dict[str, int]]:
    """Files with lyrics by artist, and counts per kind."""
    mine, args = _mine(con, uid)
    files_of = "1" if uid is None else f"l.path IN (SELECT s.file FROM songs s WHERE {mine})"
    where = f"l.state IN {LYRICS_FOUND} AND l.path IN (SELECT path FROM files) AND {files_of}"
    theirs, theirs_args = _mine(con, uid, "o.key")  # the looked-up song may be someone else's
    first = "substr(min((o.key != l.song_key) || o.key), 2)"  # the looked-up song, else the first
    own = f"SELECT {first} FROM songs o WHERE o.file = l.path AND {theirs}"
    found = f"FROM lyrics l JOIN songs s ON s.key = ({own})"
    args = (*theirs_args, *args)  # the join's args come first
    counts = dict(con.execute(f"SELECT l.state, count(*) {found} WHERE {where} GROUP BY 1", args).fetchall())
    named, named_args = _words_like("s.artist || ' ' || s.title", query)
    where, args = where + named, (*args, *named_args)
    if kind in LYRICS_FOUND:
        where, args = f"{where} AND l.state = ?", (*args, kind)
    order = "s.artist COLLATE NOCASE, s.title COLLATE NOCASE"
    rows = con.execute(
        f"SELECT l.state, s.key, s.artist, s.title, s.length, {db.play_url()} AS url {found} "
        f"WHERE {where} ORDER BY {order} LIMIT ?",
        (*args, limit),
    ).fetchall()
    return rows, counts


def changes(con: Connection, uid: int | None = None, kind: str = "", limit: int = 500, query: str = "") -> list[Row]:
    """A user's: their songs or lists."""
    where, args = "1", ()
    if uid is not None:
        mine, mine_args = _mine(con, uid, "c.song_key")
        where, args = f"({mine} OR c.list_key IN ({_FOLLOWS}))", (*mine_args, uid)
    if kinds := CHANGE_FILTERS.get(kind):
        where += f" AND c.change IN ({', '.join('?' * len(kinds))})"
        args = (*args, *kinds)
    names = "coalesce(s.artist, '') || ' ' || coalesce(s.title, '') || ' ' || coalesce(l.title, '')"
    named, named_args = _words_like(names, query)
    where, args = where + named, (*args, *named_args)
    return con.execute(
        f"SELECT c.*, s.artist, s.title, s.service, {db.play_url()} AS url, s.file, {FROM.format('l.title')} AS list_title, "
        "r.artist AS new_artist, r.title AS new_title FROM changes c LEFT JOIN songs s ON s.key = c.song_key "
        "LEFT JOIN lists l ON l.key = c.list_key "
        "LEFT JOIN songs r ON r.key = c.detail AND c.change IN ('replaced', 're-uploaded') "
        f"WHERE {where} ORDER BY c.id DESC LIMIT ?",
        (*args, limit),
    ).fetchall()


# ---- Home and Library

LIBRARY = "library:"  # queue key library:<sort>[:<words>]
SORTS = {"newest": "Newest", "title": "Title", "artist": "Artist"}  # first is the default


def _arrivals(con: Connection) -> dict[str, str]:
    """File -> when it came in: the latest 'new' filing, else the first at its place."""
    by_place = "SELECT path, min(ts) FROM events WHERE action IN ('new', 'upgrade', 'linked') GROUP BY path"
    by_song = (
        "SELECT s.file, max(e.ts) FROM songs s JOIN events e ON e.song = s.key "
        "WHERE e.action = 'new' AND s.file IS NOT NULL GROUP BY s.file"
    )
    out = dict(con.execute(by_place).fetchall())
    out.update(con.execute(by_song).fetchall())
    return out


def library_songs(con: Connection, uid: int | None = None) -> list[dict[str, Any]]:
    """The whole library, a row per file, newest first: every song is for everyone. The user's go by their own key,
    others by FILE key. Without what was left out on purpose."""
    songs = cache.get(con, your_songs, uid)
    rest = _by_path(con, _left_out(con) | {s["file"] for s in songs})
    return sorted([*songs, *rest], key=lambda s: s["added"], reverse=True)


def your_songs(con: Connection, uid: int | None) -> list[dict[str, Any]]:
    """Those on the user's lists, newest first, with your music folder's and those on nobody's list."""
    songs = [*cache.get(con, _listed_files, uid), *cache.get(con, _on_no_list)]
    return sorted(songs, key=lambda s: s["added"], reverse=True)


def _listed_files(con: Connection, uid: int | None) -> list[dict[str, Any]]:
    """A shared file is named by its own song."""
    mine, args = _mine(con, uid, "f.key")
    arrived, seen, out = _arrivals(con), set(), []
    for r in _filed(con, f"f.wanted AND {mine}", args):
        if r["file"] not in seen:
            seen.add(r["file"])
            out.append(dict(r) | {"added": arrived.get(r["file"], "")})
    return out + _yours(con, seen)


def _on_no_list(con: Connection) -> list[dict[str, Any]]:
    """Files there before Echolot, put there by hand or of playlists nobody follows any more."""
    return _by_path(con, _left_out(con) | {s["file"] for s in cache.get(con, _listed_files, None)})


def _left_out(con: Connection) -> set[str]:
    """Files on no list on purpose (a namesake's song). Only the search finds them."""
    sql = (
        "SELECT s.file FROM songs s WHERE s.file IS NOT NULL AND s.key NOT IN (SELECT song_key FROM list_songs) "
        "AND (s.key IN (SELECT song_key FROM list_held) "
        "OR s.key IN (SELECT song_key FROM list_choices WHERE choice = 'out'))"
    )
    listed = {s["file"] for s in cache.get(con, _listed_files, None)}
    return {r[0] for r in con.execute(sql)} - listed


def _filed(con: Connection, where: str, args: tuple = ()) -> Iterable[Row]:
    """Songs (song_facts f) with their file, a file's own song first."""
    songs_of, _ = facts.tables(con)
    sql = (
        f"SELECT s.key, s.artist, s.artists, s.title, s.length, s.file, {cover_sql(con)} AS image, x.size, x.mtime, "
        f"x.quality, x.tier, x.kbps, {_ALBUM_FACTS} FROM {songs_of} f JOIN songs s ON s.key = f.key "
        "JOIN files x ON x.path = f.file LEFT JOIN song_releases r ON r.song_key = s.key "
        f"LEFT JOIN existing e ON e.path = f.file WHERE {where} "
        "ORDER BY s.close_match, r.image IS NULL, s.key"
    )
    return con.execute(sql, args)


def other_songs(con: Connection, uid: int | None) -> list[dict[str, Any]]:
    """What the search finds beside the user's songs: other users', unreleased ones too, and those left out."""
    return _by_path(con, {s["file"] for s in cache.get(con, your_songs, uid)})


def _by_path(con: Connection, without: set[str]) -> list[dict[str, Any]]:
    """The library's other files by FILE key, named by a song of theirs, else by their path."""
    seen, arrived, out = set(without), _arrivals(con), []
    found = [dict(r) for r in _filed(con, "f.file IS NOT NULL")]
    bare = f"SELECT path AS file, duration AS length, size, mtime, quality, tier, kbps FROM files WHERE {catalog.OWN}"
    for s in [*found, *map(dict, con.execute(bare))]:
        if s["file"] in seen:
            continue
        seen.add(s["file"])
        if "title" not in s:
            artist, title = catalog.named(s["file"])
            s |= dict.fromkeys(_ALBUM_NAMES) | {"image": None, "album": "", "title": title}
            s |= {"artist": artist, "artists": json.dumps([artist])}
        out.append(s | {"key": FILE + s["file"], "added": arrived.get(s["file"], "")})
    return out


# album per song: your folder's tags (e), else its release (r), else the list's
_ALBUM_NAMES = {  # -> the sources that know it
    "album": "ers",
    "album_artist": "e",
    "album_id": "r",
    "released": "ers",
    "track": "ers",
    "tracks": "rs",
    "disc": "ers",
}


def _album_fact(name: str, known: str) -> str:
    says = " ".join(f"WHEN {t}.album > '' THEN {f'{t}.{name}' if t in known else 'NULL'}" for t in "ers")
    return f"CASE {says}{" ELSE ''" if name == 'album' else ''} END AS {name}"


_ALBUM_FACTS = ", ".join(_album_fact(name, known) for name, known in _ALBUM_NAMES.items())


def albums(con: Connection, uid: int | None) -> list[dict[str, Any]]:
    """Newest first."""
    songs = cache.get(con, library_songs, uid)
    return grouped_albums.grouped(s | {"names": json.loads(s["artists"] or "[]")} for s in songs)


def _album_ids(con: Connection, uid: int | None) -> dict[str, str]:
    return {s["file"]: a["id"] for a in cache.get(con, albums, uid) for s in a["songs"]}


def album_id(con: Connection, uid: int | None, file: str) -> str:
    """'' for none."""
    return cache.get(con, _album_ids, uid).get(file, "")


def album_of(con: Connection, uid: int | None, key: str) -> dict[str, Any] | None:
    return next((a for a in cache.get(con, albums, uid) if a["id"] == key), None)


def albums_to_find(con: Connection, uid: int | None) -> list[dict[str, Any]]:
    """No singles."""
    return [a for a in cache.get(con, albums, uid) if a["album"]]


def _yours(con: Connection, shown: set[str]) -> list[dict[str, Any]]:
    """Your music folder's files not shown already."""
    sql = (
        "SELECT e.path AS file, e.artists, e.title, e.album, e.album_artist, e.released, e.track, e.disc, e.added, f.duration AS length, f.size, f.mtime, f.quality, "
        "f.tier, f.kbps, s.file AS best FROM existing e JOIN files f USING (path) LEFT JOIN songs s ON s.key = e.song "
        "WHERE f.duration > 0 ORDER BY e.path"
    )
    out = []
    for r in con.execute(sql):
        if r["file"] in shown or r["best"] in shown:
            continue
        artist = ", ".join(json.loads(r["artists"])) or catalog.NO_ARTIST
        about = {"key": FILE + r["file"], "artist": artist, "album": r["album"] or "", "image": None}
        about |= {"album_id": None, "tracks": None}
        out.append(dict(r) | about)
    return out


_LEADING = re.compile(r"^[\W_]+")  # name sorting skips leading punctuation


def _order(name: str) -> str:
    return _LEADING.sub("", rules.fold(name)) or rules.fold(name)


def library_view(con: Connection, uid: int | None, sort: str) -> list[dict[str, Any]]:
    songs = cache.get(con, library_songs, uid)
    if sort == "title":
        return sorted(songs, key=lambda s: (_order(s["title"]), _order(s["artist"])))
    if sort == "artist":
        return sorted(songs, key=lambda s: (_order(s["artist"]), _order(s["title"])))
    return songs


ALBUM_SORTS = {"newest": "Newest", "title": "Title", "artist": "Artist", "year": "Year", "size": "Songs"}


def albums_view(con: Connection, uid: int | None, sort: str) -> list[dict[str, Any]]:
    found = cache.get(con, albums, uid)
    if sort == "title":
        return sorted(found, key=lambda a: (_order(a["title"]), _order(a["artist"])))
    if sort == "artist":
        return sorted(found, key=lambda a: (_order(a["artist"]), a["released"], _order(a["title"])))
    if sort == "year":
        return sorted(found, key=lambda a: a["released"], reverse=True)
    return sorted(found, key=lambda a: -a["have"]) if sort == "size" else found


def albums_find(con: Connection, uid: int | None, sort: str, query: str, singles: bool) -> list[dict[str, Any]]:
    words = rules.words(query).split()
    found = cache.get(con, albums_view, uid, sort if sort in ALBUM_SORTS else "newest")
    return [a for a in found if (singles or a["album"]) and all(f" {w}" in a["words"] for w in words)]


def _library_words(con: Connection, uid: int | None) -> dict[str, str]:
    """File -> words of artist, title and album."""
    songs = cache.get(con, library_songs, uid)
    return {s["file"]: rules.words(f"{s['artist']} {s['title']} {s['album']}") for s in songs}


def library_find(con: Connection, uid: int | None, sort: str, query: str = "") -> list[dict[str, Any]]:
    songs = cache.get(con, library_view, uid, sort if sort in SORTS else "newest")
    if not (words := rules.words(query).split()):
        return songs
    text = cache.get(con, _library_words, uid)
    return [s for s in songs if all(f" {w}" in text[s["file"]] for w in words)]


def library_key(sort: str, query: str = "") -> str:
    return f"{LIBRARY}{sort}" + (f":{query.strip()}" if query.strip() else "")


def library_queue(con: Connection, uid: int | None, key: str) -> list[dict[str, Any]]:
    sort, _, query = key.removeprefix(LIBRARY).partition(":")
    return library_find(con, uid, sort, query)


BY = followed.BY  # queue key by:<artist name>
ALBUM = "album:"  # album:<album id>
RELEASE = "release:"  # release:<Deezer artist id>:<release id>


def _by_artist(con: Connection, uid: int | None) -> dict[str, list[dict[str, Any]]]:
    """Artist key -> library songs, by title."""
    mine, args = _mine(con, uid)
    credited: dict[str, set[str]] = defaultdict(set)
    for r in con.execute(f"SELECT s.file, s.artist, s.artists FROM wanted s WHERE s.file IS NOT NULL AND {mine}", args):
        names = [*credit_names(r["artist"], r["artists"]), r["artist"]]
        credited[r["file"]] |= {k for n in names if (k := rules.artist_key(n))}
    out = defaultdict(list)
    for s in cache.get(con, library_songs, uid):
        if s["key"].startswith(FILE):  # on none of their lists
            names = [*credit_names(s["artist"], s["artists"]), s["artist"]]
            credited[s["file"]] |= {k for n in names if (k := rules.artist_key(n))}
        for key in credited.get(s["file"], ()):
            out[key].append(s)
    for songs in out.values():
        songs.sort(key=lambda s: (_order(s["title"]), _order(s["artist"])))
    return dict(out)


def by_artist(con: Connection, uid: int | None, name: str) -> list[dict[str, Any]]:
    return cache.get(con, _by_artist, uid).get(rules.artist_key(name), [])


def artist_songs(con: Connection, uid: int | None, name: str) -> list[dict[str, Any]]:
    """A followed one's in their list's order (some do not credit them), then the rest."""
    songs = by_artist(con, uid, name)
    if not (aid := cache.get(con, artist_ids).get(rules.artist_key(name))):
        return songs
    sql = (
        "SELECT s.file, min(ls.position) FROM list_songs ls JOIN songs s ON s.key = ls.song_key WHERE ls.list_key = ? "
    )
    places = dict(con.execute(f"{sql} AND s.file IS NOT NULL GROUP BY s.file", (followed.key_of(aid),)).fetchall())
    known, library = {s["file"] for s in songs}, cache.get(con, _library_files, uid)
    songs = songs + [library[f] for f in places if f in library and f not in known]
    return sorted(songs, key=lambda s: places.get(s["file"], len(places) + 10**6))


def _missing_by_artist(con: Connection, uid: int | None) -> dict[str, list[dict[str, Any]]]:
    out = defaultdict(list)
    for s in missing(con, uid=uid):
        for key in {rules.artist_key(n) for n in (*credit_names(s["artist"], s["artists"]), s["artist"])}:
            out[key].append(s)
    return dict(out)


def artist_missing(con: Connection, uid: int | None, name: str) -> list[dict[str, Any]]:
    """Their songs on the user's lists without a file, each once."""
    return cache.get(con, _missing_by_artist, uid).get(rules.artist_key(name), [])


def artist_rows(con: Connection, songs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Library and missing songs as rows of a playlist, with their album."""
    known = {r["position"]: r for r in _listed(con, *combined.given([s["key"] for s in songs]))}
    bare = {"service": "", "url": "", "unavailable": None, "isrc": None, "close_match": 0, "state": None}
    return [{"album": "", **bare, **s, **dict(known.get(n, ())), "position": n} for n, s in enumerate(songs)]


def named_list(con: Connection, uid: int | None, key: str) -> dict[str, Any] | None:
    """All songs of an artist (by:<name>) as a list, None if the user has none."""
    name = key.removeprefix(BY)
    found = key.startswith(BY) and (artist_songs(con, uid, name) or artist_missing(con, uid, name))
    return {"key": key, "service": followed.SERVICE, "title": name} if found else None


def artist_lists(con: Connection, uid: int | None, files: list[str]) -> list[dict[str, Any]]:
    """Most of the files first."""
    theirs, args = _their_lists(uid)
    sql = (
        "SELECT ls.list_key, count(DISTINCT s.file) FROM list_songs ls JOIN songs s ON s.key = ls.song_key "
        f"WHERE s.file IN (SELECT value FROM json_each(?)){theirs} GROUP BY ls.list_key"
    )
    counts = dict(con.execute(sql, (json.dumps(files), *args)).fetchall())
    found = [p for p in cache.get(con, library_lists, uid) if p["key"] in counts]
    return sorted(found, key=lambda p: -counts[p["key"]])


def _library_files(con: Connection, uid: int | None) -> dict[str, dict[str, Any]]:
    return {s["file"]: s for s in cache.get(con, library_songs, uid)}


def library_files(con: Connection, uid: int | None, files: Iterable[str], query: str = "") -> list[dict[str, Any]]:
    """Files as library_songs rows, in order; unknown ones are left out."""
    songs, words, out = cache.get(con, _library_files, uid), rules.words(query).split(), []
    known = cache.get(con, _library_words, uid) if words else {}
    for file in dict.fromkeys(files):
        if not (s := songs.get(file) or ((row := _a_file(con, file)) and {"album": "", "image": None, **row})):
            continue
        text = (known.get(file) or rules.words(f"{s['artist']} {s['title']} {s['album']}")) if words else ""
        if all(f" {w}" in text for w in words):
            out.append(s)
    return out


GROUPS = {  # group -> Library filter
    "spotify": "Spotify",
    "soundcloud": "SoundCloud",
    "youtube": "YouTube",
    "echolot": "Your own",
}
MOSAIC = 4  # covers in a playlist's mosaic


def song_picture(service: str, key: str, file: str | None, image: str | None) -> str:
    """Own lists' songs without a release use the file's picture."""
    if image or service != unreleased.LOCAL or not file:
        return image or ""
    return f"/player/cover?song={quote(key, safe='')}"


def list_picture(own: str | None, pictures: Iterable[str]) -> tuple[str, list[str]]:
    """Its own picture, else a mosaic of MOSAIC covers, else one, else ("", [])."""
    if own:
        return own, []
    found: list[str] = []
    for picture in pictures:
        if picture and picture not in found:
            found.append(picture)
            if len(found) == MOSAIC:
                return "", found
    return (found[0] if found else ""), []


def library_lists(con: Connection, uid: int | None = None) -> list[dict[str, Any]]:
    """Playlists with picture and dates. Not Downloads: those are just library songs. Nor artists."""
    rows = [r for r in playlists(con, uid) if r["service"] != "discover"]
    more = "SELECT key, cover_url, fetched_at, (SELECT max(added) FROM list_songs WHERE list_key = l.key) FROM lists l"
    found = {key: rest for key, *rest in con.execute(more)}
    bare = {r["key"]: r["service"] for r in rows if not found.get(r["key"], [None])[0]}
    marks = ", ".join("?" * len(bare))
    covers: dict[str, list[str]] = defaultdict(list)
    pictures = (
        f"SELECT ls.list_key, s.key, s.file, {cover_sql(con)} FROM list_songs ls JOIN songs s ON s.key = ls.song_key "
        f"LEFT JOIN song_releases r ON r.song_key = s.key WHERE ls.list_key IN ({marks}) ORDER BY ls.list_key, ls.position"
    )
    for key, song, file, image in con.execute(pictures, list(bare)) if bare else ():
        covers[key].append(song_picture(bare[key], song, file, image))
    out = []
    for r in rows:
        cover, fetched_at, changed = found.get(r["key"], (None, None, None))
        picture, mosaic = list_picture(cover, covers.get(r["key"], ()))
        extra = {"cover": thumb(picture, "tile"), "mosaic": [thumb(m, "tile") for m in mosaic]}
        extra |= {"fetched_at": fetched_at, "changed": changed or "", "tiers": tier_counts(r)}
        out.append(dict(r) | extra)
    return recent_first(out + [_combined_card(con, r, uid) for r in combined.of(con, uid)])


def _combined_card(con: Connection, r: Row, uid: int | None) -> dict[str, Any]:
    songs, parts = cache.get(con, list_songs, r["key"]), combined.parts(con, r["key"])
    picture, mosaic = combined_picture(parts, songs)
    out = dict(r) | {"grp": "echolot", "songs": len(songs), "have": sum(1 for s in songs if s["file"])}
    out |= {"cover": thumb(picture, "tile"), "mosaic": [thumb(m, "tile") for m in mosaic], "tiers": tiers_of(songs)}
    if uid is None:
        out["owners"] = con.execute("SELECT name FROM users WHERE id = ?", (r["user_id"],)).fetchone()["name"]
    return out | {"changed": combined.changed(con, r["key"]), "parts": len(parts)}


def combined_picture(parts: list[Row], songs: list[Row]) -> tuple[str, list[str]]:
    theirs = (song_picture(s["service"], s["key"], s["file"], s["image"]) for s in songs)
    return list_picture(None, [*(p["cover_url"] for p in parts), *theirs])


def recent_first(playlists: list[dict[str, Any]], played: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Latest played, then changed, then synced."""
    last = played or {}
    return sorted(playlists, key=lambda r: (last.get(r["key"], ""), r["changed"], r["fetched_at"] or ""), reverse=True)


def played_lists(con: Connection, user_id: int) -> dict[str, str]:
    """list key -> last played"""
    return dict(con.execute("SELECT list_key, played FROM list_plays WHERE user_id = ?", (user_id,)).fetchall())


NEW_DAYS = 90  # a release this recent is new on Home
_RELEASE_SONG = (
    "SELECT s.key, x.path IS NOT NULL AS playable, {cover} AS image FROM list_songs ls JOIN songs s ON s.key = ls.song_key "
    "LEFT JOIN files x ON x.path = s.file LEFT JOIN song_releases r ON r.song_key = s.key "
    "WHERE ls.list_key = ? AND s.key IN ({marks}) ORDER BY x.path IS NULL, ls.position LIMIT 1"
)


def artist_news(con: Connection, uid: int | None = None, limit: int = 8) -> list[dict[str, Any]]:
    """New releases of followed artists with a song the list takes."""
    today = datetime.now().date()
    theirs, args = ("", ()) if uid is None else (f" AND l.key IN ({_FOLLOWS})", (uid,))
    sql = (
        "SELECT r.artist, r.release, r.title, r.kind, r.released, r.songs, l.key AS list_key, l.title AS name "
        f"FROM artist_releases r JOIN lists l ON l.key = '{followed.KEY}' || r.artist "
        f"WHERE r.released BETWEEN ? AND ?{theirs} ORDER BY r.released DESC, r.release"
    )
    out = []
    for r in con.execute(sql, (str(today - timedelta(days=NEW_DAYS)), str(today), *args)).fetchall():
        keys = [followed.song_key(s) for s in json.loads(r["songs"] or "[]")]
        query = _RELEASE_SONG.format(marks=", ".join("?" * len(keys)), cover=cover_sql(con))
        if not keys or (song := con.execute(query, (r["list_key"], *keys)).fetchone()) is None:
            continue
        cover = thumb(song["image"], "tile") or f"https://api.deezer.com/album/{r['release']}/image?size=big"
        out.append(dict(r) | {"song": song["key"], "playable": bool(song["playable"]), "cover": cover})
        if len(out) == limit:
            break
    return out
