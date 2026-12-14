"""Followed artists: a list per artist (artist:deezer:<id>) of all their songs, new ones as they come out.

Deezer is the source of truth for releases. It needs no account, lists an artist's releases in one request and a
release's songs with their ISRC in another, and its count of releases tells whether anything changed. (Spotify's
API pages 10 releases a request, has the ISRC only song by song, and counts each item against the quota the lists'
sync needs.) The releases as last read are in artist_releases, each with the songs of it that are the artist's
(of_release): one by them, one crediting them in its title (feat., a remix of theirs), and every song of a single
or EP or other short release (shared with another main artist). A long release mostly of other artists' songs
(a label's compilation) gives only their songs of SEGMENT s or more. A cut from a DJ mix is no song, and a
release whose songs mostly share a title part naming no variant (a radio show's episode: "Song (ASOT 1307)")
gives none.

The list holds one song per recording (songs_of): the same ISRC at the same length, or the same title within
LENGTH s (a re-release). Its release is the earliest, its place by that release, the newest first. The list's rule
(list_rules.takes) decides what it takes (whys): own, the artist's songs one each (the original, else an edit such
as the radio edit); all, every recording, remixes and live versions too. What `own` leaves out is held ('skip'),
and a choice keeps it like any list's song.

The artists a user follows on Spotify are offered one by one (artist_suggestions), matched to Deezer by name.
Songs only followed artists have are searched after the lists' songs (only_artists)."""

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from echolot.library import recordings, rules

SERVICE = "artist"  # sources.service and lists.service of a followed artist
KEY = "artist:deezer:"  # + Deezer's id: a followed artist's list
TAKES = ("own", "all")  # list_rules.takes of an artist's list
DEFAULT = "own"
LENGTH = 3  # s: two releases' songs of one title this close are one recording
SEGMENT = 90  # s: the shortest song of the artist on a release mostly of others (radio shows have shout-outs)
SHORT = 6  # songs: a release this short is all the artist's (a single shared with another main artist)
KINDS = {"album": 0, "ep": 1, "single": 2, "compile": 3}  # of one day's releases, a song's release: the first
# a title part with one of these names a variant ("Pt. 2" names another song of the same name; "Avicii By Avicii":
# the artist's rework)
MARKERS = (rules.VERSION_WORDS - {"pt", "ii", "iii", "iv"}) | {"mix", "edit", "version", "by"}
# the words of an edit's title part: another cut of the same recording, not another version
EDITS = {"radio", "edit", "edited", "single", "album", "extended", "club", "mix", "version", "short", "long", "full"}
EDITS |= {"length", "original", "clean", "explicit", "mono", "stereo", "remaster", "remastered", "vocal", "main"}
EDITS |= {"uk", "us", "intro", "outro", "dj"}
EDIT_FIRST = {"radio", "single", "edit"}  # an edit standing for its song when there is no original


def key_of(artist_id: str) -> str:
    return f"{KEY}{artist_id}"


def artist_of(key: str) -> str | None:
    """The Deezer id of an artist's list key; None for another list."""
    return key.removeprefix(KEY) if key.startswith(KEY) else None


def only_artists(songs: str = "s") -> str:
    """SQL: the song (table alias `songs`) is on followed artists' lists only: searched after the lists' songs."""
    return f"NOT EXISTS (SELECT 1 FROM list_songs o WHERE o.song_key = {songs}.key AND o.list_key NOT LIKE '{KEY}%')"


# ---------------------------------------------------------------- a release's songs of the artist


def _credited(name: str, title: str) -> bool:
    """The artist named in a part of the title after the song's own name: "Song (feat. X)", "Song (X Remix)"."""
    who = rules.words(name)
    return who.strip() != "" and any(who in rules.words(part) for part in rules.segments(title)[1])


def _episode(songs: Sequence[Mapping[str, Any]]) -> bool:
    """Most of a long release's songs share a title part that names no variant nor a featured artist: a radio
    show's episode ("Song (ASOT 1307)") or a DJ's set, not a release of songs."""
    if len(songs) <= SHORT:
        return False
    counts: dict[str, int] = {}
    for s in songs:
        for part in {rules.words(p).strip() for p in rules.segments(s["title"])[1]}:
            words = set(part.split())
            if part and not words & (MARKERS | EDITS | VARIANTS) and part.split()[0] not in FEATURING:
                counts[part] = counts.get(part, 0) + 1
    return any(2 * n > len(songs) for n in counts.values())


VARIANTS = {"remaster", "remastered", "live", "deluxe", "bonus", "demo", "mono", "stereo"}  # (an album's own parts)
FEATURING = {"feat", "ft", "featuring", "with", "from"}  # a part naming who else, or where from


def of_release(artist_id: str, name: str, kind: str, songs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The songs of a release (deezer.release_songs) that are the artist's, as artist_releases keeps them."""
    if _episode(songs):
        return []
    theirs = [s for s in songs if s["artist_id"] == artist_id or _credited(name, s["title"])]
    if kind in ("single", "ep") or len(songs) <= SHORT:
        picked = list(songs)
    elif 2 * len(theirs) >= len(songs):
        picked = theirs
    else:  # mostly other artists' songs: a mix, a radio show, a label's compilation
        picked = [s for s in theirs if (s["length"] or 0) >= SEGMENT]
    fields = ("id", "title", "artist", "length", "isrc", "position", "disc")
    return [{f: s[f] for f in fields} for s in picked if not rules.mix_cut(s["title"])]


# ---------------------------------------------------------------- one song per recording


def songs_of(
    releases: Iterable[Mapping[str, Any]], known: Iterable[str] = (), isrcs: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """The artist's songs from their releases (artist_releases rows), one per recording, the newest first: each
    a release's song (of_release) with its release's album, released, kind, release id and tracks (its count).
    Of a recording's songs, one Echolot knows already stands for it (`known`: song keys), else one with an ISRC
    a library song has (`isrcs`: so the search takes them for one), else one of its plain title ("Wake Me Up",
    not the single's "Wake Me Up (Radio Edit)" of the same ISRC), else the earliest release's."""
    known, isrcs = set(known), {recordings.isrc_key(i) for i in isrcs} - {""}
    found = []
    for r in releases:
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else list(r["songs"])
        facts = {"album": r["title"], "released": r["released"], "kind": r["kind"], "release": r["release"]}
        found += [s | facts | {"tracks": len(songs)} for s in songs]
    found.sort(key=lambda s: (s["released"] or "9999", KINDS.get(s["kind"], 9), s["release"], *_place(s)))
    groups: list[list[dict[str, Any]]] = []
    by_isrc: dict[str, list[int]] = {}
    by_title: dict[str, list[int]] = {}
    for s in found:
        isrc, name = recordings.isrc_key(s["isrc"]), rules.title_key(rules.release_title(s["title"]))
        same_isrc = (n for n in by_isrc.get(isrc, []) if rules.same_length(groups[n][0]["length"], s["length"]))
        length = s["length"] or 0
        same_title = (n for n in by_title.get(name, []) if abs((groups[n][0]["length"] or 0) - length) <= LENGTH)
        n = next(same_isrc, None) if isrc else None
        n = next(same_title, None) if n is None else n
        if n is None:
            n = len(groups)
            groups.append([])
            by_title.setdefault(name, []).append(n)
        groups[n].append(s)
        if isrc and n not in by_isrc.setdefault(isrc, []):
            by_isrc[isrc].append(n)
    order = {id(s): n for n, s in enumerate(found)}

    def stands(s: dict[str, Any]) -> tuple:
        plain = kind_of(s["title"]) == "original"
        return f"deezer:{s['id']}" not in known, recordings.isrc_key(s["isrc"]) not in isrcs, not plain, order[id(s)]

    picked = [(g[0], min(g, key=stands)) for g in groups]  # (the earliest, the one standing for it)
    picked.sort(key=lambda p: (p[0]["released"] or "", p[0]["release"], *(-n for n in _place(p[0]))), reverse=True)
    return [s for _, s in picked]


def _place(s: Mapping[str, Any]) -> tuple[int, int]:
    return s.get("disc") or 1, s.get("position") or 0


# ---------------------------------------------------------------- the rule: own songs or all


def kind_of(title: str) -> str:
    """original; edit (another cut of it: "Radio Edit", "Extended Mix"); version (a remix, live, acoustic, ...)."""
    core, parts = rules.segments(title)
    if rules.title_key(title) == rules.title_key(core):  # (feat., Original Mix and remasters are noise)
        return "original"
    marked = [{w for w in rules.words(p).split() if not w.isdigit()} for p in parts]
    marked = [w for w in marked if w & MARKERS]
    if not marked:  # parts naming no variant: "(From the Movie)", a subtitle
        return "original"
    return "edit" if all(w <= EDITS for w in marked) else "version"


def core_of(title: str) -> str:
    """A song's name without its variant: what its originals, edits and versions share."""
    return rules.title_key(rules.segments(title)[0])


def whys(takes: str, songs: Sequence[Mapping[str, Any]], choices: Sequence[str | None]) -> list[str | None]:
    """Where each of an artist's songs (title, in the list's order) goes: None in, else why held (takes.place):
    `own` takes per song its originals, else one edit, and holds the rest ('skip'); a choice wins."""
    out: list[str | None] = [None] * len(songs)
    if takes != "all":
        kinds = [kind_of(s["title"]) for s in songs]
        cores: dict[str, list[int]] = {}
        for n, s in enumerate(songs):
            cores.setdefault(core_of(s["title"]), []).append(n)
        for members in cores.values():
            keep = [n for n in members if kinds[n] == "original"]
            edits = [n for n in members if kinds[n] == "edit"]
            if not keep and edits:
                keep = [min(edits, key=lambda n: (not set(rules.words(songs[n]["title"]).split()) & EDIT_FIRST, n))]
            for n in set(members) - set(keep):
                out[n] = "skip"
    for n, choice in enumerate(choices):
        if choice == "keep":
            out[n] = None
        elif choice == "out":
            out[n] = "out"
    return out


# ---------------------------------------------------------------- Spotify's follows, offered one by one


def match(name: str, candidates: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The Deezer artist (deezer.search_artists) of a name: the same name, the one with the most fans."""
    same = [dict(c) for c in candidates if rules.artist_key(c["name"]) == rules.artist_key(name)]
    return max(same, key=lambda c: c["fans"] or 0) if same else None


def remember_follows(
    con: sqlite3.Connection, user_id: int, followed: Sequence[Mapping[str, Any]], find: Callable[[str], str | None]
) -> int:
    """Keep the artists a user follows on Spotify (id, name, picture) as suggestions; a new one is looked up on
    Deezer (`find`: its id, None if Deezer lacks it, LookupError if Deezer did not answer: then it is new again
    next time). Those no longer followed there go. No commit; returns how many are new."""
    rows = con.execute("SELECT spotify_id, deezer_id FROM artist_suggestions WHERE user_id = ?", (user_id,))
    old = {r["spotify_id"]: r["deezer_id"] for r in rows}
    found = dict(old)
    for a in followed:  # (all lookups before the first write: no lock held while Deezer answers)
        if a["id"] not in found:
            try:
                found[a["id"]] = find(a["name"])
            except LookupError:
                continue
    now = datetime.now().isoformat(timespec="seconds")
    for a in followed:
        if a["id"] not in found:
            continue
        con.execute(
            "INSERT INTO artist_suggestions (user_id, spotify_id, name, picture, deezer_id, seen) VALUES (?, ?, ?, ?, "
            "?, ?) ON CONFLICT (user_id, spotify_id) DO UPDATE SET name = excluded.name, picture = excluded.picture, "
            "deezer_id = excluded.deezer_id, seen = excluded.seen",
            (user_id, a["id"], a["name"], a.get("picture"), found[a["id"]], now),
        )
    gone = [k for k in old if k not in {a["id"] for a in followed}]
    con.executemany("DELETE FROM artist_suggestions WHERE user_id = ? AND spotify_id = ?", [(user_id, k) for k in gone])
    return len(found.keys() - old.keys())


def suggestions(con: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """The artists a user follows on Spotify, not followed here yet nor turned down, that Deezer has."""
    followed = f"SELECT substr(key, {len(KEY) + 1}) FROM sources WHERE user_id = ? AND service = '{SERVICE}'"
    return con.execute(
        "SELECT * FROM artist_suggestions WHERE user_id = ? AND choice IS NULL AND deezer_id IS NOT NULL "
        f"AND deezer_id NOT IN ({followed}) ORDER BY name COLLATE NOCASE",
        (user_id, user_id),
    ).fetchall()


def unmatched(con: sqlite3.Connection, user_id: int) -> int:
    """How many of the artists a user follows on Spotify Deezer does not have."""
    sql = "SELECT count(*) FROM artist_suggestions WHERE user_id = ? AND deezer_id IS NULL AND choice IS NULL"
    return con.execute(sql, (user_id,)).fetchone()[0]


def decide(con: sqlite3.Connection, user_id: int, spotify_id: str, choice: str | None) -> None:
    """A suggestion followed or turned down (skip); None offers it again. No commit."""
    sql = "UPDATE artist_suggestions SET choice = ? WHERE user_id = ? AND spotify_id = ?"
    con.execute(sql, (choice, user_id, spotify_id))
