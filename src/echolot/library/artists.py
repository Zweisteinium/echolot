"""Followed artists: a list per artist (artist:deezer:<id>) of all their songs, new ones as they come out.

Deezer is the source of truth for releases: no account, few requests, and its release count tells whether anything
changed (Spotify pages 10 releases a request, gives ISRCs only song by song and counts against the quota the
lists need). Songs Deezer credits them on elsewhere and, if set, their SoundCloud uploads add to that. The list
holds one song per recording, and its rule (main, own, all) takes songs from that, the rest is held.

Deezer files artists of one name as one (its "Mixed Feelings" holds a 1976 soul band, an indie band, an Italian
singer and two dance acts, 2026-12), so their artist on Spotify, which keeps namesakes apart, vouches for the
songs. MusicBrainz checks an artist on Spotify found by name. Without a Spotify app nothing is checked.
"""

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from echolot import db
from echolot.library import recordings, rules

SERVICE = "artist"
BY = "by:"  # by:<name>: all songs of an artist in the library (queue, zip, recording)
KEY = "artist:deezer:"
TAKES = ("main", "own", "all")  # each step includes the ones before
DEFAULT = "own"
LENGTH = 3  # two releases' songs of one title this close are one recording
SEGMENT = 90  # shortest song of theirs on a release mostly of others (radio shows have shout-outs)
SHORT = 6  # songs: a release this short is all theirs (a single shared with another main artist)
KINDS = {"album": 0, "ep": 1, "single": 2, "compile": 3}  # of one day's releases, a song's release is the first
# a title part with one of these names a variant ("by": "Avicii By Avicii", the artist's rework)
MARKERS = (rules.VERSION_WORDS - {"pt", "ii", "iii", "iv"}) | {"mix", "edit", "version", "by"}
# an edit is another cut of the same recording, not another version
EDITS = {"radio", "edit", "edited", "single", "album", "extended", "club", "mix", "version", "short", "long", "full"}
EDITS |= {"length", "original", "clean", "explicit", "mono", "stereo", "remaster", "remastered", "vocal", "main"}
EDITS |= {"uk", "us", "intro", "outro", "dj"}
EDIT_FIRST = {"radio", "single", "edit"}  # stands for its song when there is no original
COVERS = {"cover", "tribute", "karaoke"}  # a version by others, whoever its title names
LONG_UPLOAD = 12 * 60  # s: a DJ set or live recording (takes.LONGEST)
EPISODE = re.compile(r"\bepisode\s+\d+", re.I)  # a radio show's release
SNIPPETS = {"preview", "snippet", "teaser", "trailer"}  # an upload of a part of a song
SOURCES = ("deezer", "soundcloud")
PROFILE_NAMES = ("", "official", "music")
PROFILES = 5  # looked at, the most followed first
NAMESAKES = 5  # of a name, whose releases are compared
SAME_DAYS = 365  # releases of one title this far apart at most are the same (when one lacks a barcode)


def key_of(artist_id: str) -> str:
    return f"{KEY}{artist_id}"


def artist_of(key: str) -> str | None:
    return key.removeprefix(KEY) if key.startswith(KEY) else None


def song_key(s: Mapping[str, Any]) -> str:
    """songs.key: a Deezer track, or a SoundCloud upload."""
    return f"{s.get('service') or 'deezer'}:{s['id']}"


def only_artists(songs: str = "s") -> str:
    """SQL: the song is on followed artists' lists only, searched after the other lists' songs."""
    return f"NOT EXISTS (SELECT 1 FROM list_songs o WHERE o.song_key = {songs}.key AND o.list_key NOT LIKE '{KEY}%')"


# ---------------------------------------------------------------- a release's songs of the artist


def _credited(name: str, title: str) -> bool:
    who = rules.words(name)
    return who.strip() != "" and any(who in rules.words(part) for part in rules.segments(title)[1])


def _episode(songs: Sequence[Mapping[str, Any]]) -> bool:
    """Most of a long release's songs share a title part naming no variant: a radio show's episode or a DJ's set."""
    if len(songs) <= SHORT:
        return False
    counts: dict[str, int] = {}
    for s in songs:
        for part in {rules.words(p).strip() for p in rules.segments(s["title"])[1]}:
            words = set(part.split())
            if part and not words & (MARKERS | EDITS | VARIANTS) and part.split()[0] not in FEATURING:
                counts[part] = counts.get(part, 0) + 1
    return any(2 * n > len(songs) for n in counts.values())


VARIANTS = {"remaster", "remastered", "live", "deluxe", "bonus", "demo", "mono", "stereo"}
FEATURING = {"feat", "ft", "featuring", "with", "from"}  # who else, or where from


def of_release(artist_id: str, name: str, kind: str, songs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The songs of a release that are the artist's."""
    if _episode(songs):
        return []
    theirs = [s for s in songs if s["artist_id"] == artist_id or _credited(name, s["title"])]
    if kind in ("single", "ep") or len(songs) <= SHORT:
        picked = list(songs)
    elif 2 * len(theirs) >= len(songs):
        picked = theirs
    else:  # a mix, radio show or label compilation
        picked = [s for s in theirs if (s["length"] or 0) >= SEGMENT]
    fields = ("id", "title", "artist", "length", "isrc", "position", "disc")
    return [{f: s[f] for f in fields} for s in picked if not rules.mix_cut(s["title"])]


# ---------------------------------------------------------------- one song per recording


def recordings_of(releases: Iterable[Mapping[str, Any]]) -> list[list[dict[str, Any]]]:
    """The recordings of artist_releases rows, each as its songs on them, the earliest first."""
    found = []
    for r in releases:
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else list(r["songs"])
        facts = {"album": r["title"], "released": r["released"], "kind": r["kind"], "release": r["release"]}
        found += [s | facts | {"tracks": len(songs)} for s in songs]
    found.sort(key=_found_order)  # uploads last: an upload of a release's title is that song, at any length
    groups: list[list[dict[str, Any]]] = []
    by_isrc: dict[str, list[int]] = {}
    by_title: dict[str, list[int]] = {}
    for s in found:
        isrc, name = recordings.isrc_key(s["isrc"]), rules.title_key(rules.release_title(s["title"]))
        same_isrc = (n for n in by_isrc.get(isrc, []) if rules.same_length(groups[n][0]["length"], s["length"]))
        up = _uploaded(s)
        same_title = (n for n in by_title.get(name, []) if up or _close(groups[n][0]["length"], s["length"]))
        n = next(same_isrc, None) if isrc else None
        n = next(same_title, None) if n is None else n
        if n is None:
            n = len(groups)
            groups.append([])
            by_title.setdefault(name, []).append(n)
        groups[n].append(s)
        if isrc and n not in by_isrc.setdefault(isrc, []):
            by_isrc[isrc].append(n)
    return groups


def songs_of(
    releases: Iterable[Mapping[str, Any]], known: Iterable[str] = (), isrcs: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """One song per recording, newest first. It stands as: one Echolot knows (`known`: song keys), else one whose
    ISRC a library song has (`isrcs`), else the plain title over "(Radio Edit)", else the earliest."""
    known, isrcs = set(known), {recordings.isrc_key(i) for i in isrcs} - {""}

    def stands(s: dict[str, Any]) -> tuple:  # of two alike min takes the earlier
        plain, isrc = kind_of(s["title"]) == "original", recordings.isrc_key(s["isrc"])
        return _uploaded(s), song_key(s) not in known, isrc not in isrcs, not plain

    picked = [(g[0], min(g, key=stands)) for g in recordings_of(releases)]  # (earliest, standing)
    picked.sort(key=lambda p: (p[0]["released"] or "", p[0]["release"], *(-n for n in _place(p[0]))), reverse=True)
    return [s for _, s in picked]


def _close(a: float | None, b: float | None) -> bool:
    return abs((a or 0) - (b or 0)) <= LENGTH


def _found_order(s: Mapping[str, Any]) -> tuple:
    return _uploaded(s), s["released"] or "9999", KINDS.get(s["kind"], 9), s["release"], *_place(s)


def _place(s: Mapping[str, Any]) -> tuple[int, int]:
    return s.get("disc") or 1, s.get("position") or 0


def _uploaded(s: Mapping[str, Any]) -> bool:
    try:
        return s["service"] == "soundcloud"
    except (KeyError, IndexError):
        return False


# ---------------------------------------------------------------- the rule: main, own songs or all


def guests(releases: Iterable[Mapping[str, Any]], name: str) -> set[str]:
    """Song keys the artist is not the main artist of on any release. Deezer names one main artist per song, so on a
    release shared with just one other ("X & Y") their songs are the artist's too, unless the title says how they
    are on it (feat., remix)."""
    rows, who = [dict(r) for r in releases], rules.artist_key(name)
    shared = set()
    for r in rows:
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else r["songs"]
        if r["kind"] in KINDS and len({rules.artist_key(s["artist"]) for s in songs} - {who}) == 1:
            shared.add(r["release"])

    def main(s: Mapping[str, Any]) -> bool:
        by_them = rules.artist_key(s["artist"]) == who
        return by_them or (s["release"] in shared and not _credited(name, s["title"]))

    return {song_key(s) for g in recordings_of(rows) if not any(map(main, g)) for s in g}


def kind_of(title: str) -> str:
    """original, edit (another cut: "Radio Edit") or version (remix, live, ...)."""
    core, parts = rules.segments(title)
    if rules.title_key(title) == rules.title_key(core):  # feat., Original Mix and remasters are noise
        return "original"
    marked = [{w for w in rules.words(p).split() if not w.isdigit()} for p in parts]
    marked = [w for w in marked if w & MARKERS]
    if not marked:  # e.g. "(From the Movie)", a subtitle
        return "original"
    return "edit" if all(w <= EDITS for w in marked) else "version"


def core_of(title: str) -> str:
    return rules.title_key(rules.segments(title)[0])


def maker(title: str, name: str) -> str:
    """Who made the version, by its title: 'them' (the artist), 'other', or '' when nobody is named."""
    who, found, parts = rules.words(name), "", rules.segments(title)[1]
    if any(set(rules.words(p).split()) & COVERS for p in parts):
        return "other"
    for part in parts:
        said = rules.words(part)
        named = set(said.split())
        if not named & MARKERS:
            continue
        if who.strip() and who in said:
            return "them"
        if {w for w in named - MARKERS - EDITS if not w.isdigit()}:
            found = "other"
    return found


def whys(
    takes: str,
    songs: Sequence[Mapping[str, Any]],
    choices: Sequence[str | None],
    name: str = "",
    doubts: Mapping[str, str] | None = None,
    guests: Collection[str] = (),
) -> list[str | None]:
    """Per song None (the list takes it) or why it is held (takes.place). `doubts`: song key -> why its artist on
    Spotify does not vouch for it. A choice "keep" or "out" wins over everything."""
    out = [None if c == "keep" else doubts.get(_key(s)) for s, c in zip(songs, choices, strict=True)] if doubts else []
    out = out or [None] * len(songs)
    if takes != "all":
        kinds = [kind_of(s["title"]) for s in songs]
        makers = [maker(s["title"], name) for s in songs]
        cores: dict[str, list[int]] = {}
        for n, s in enumerate(songs):
            if out[n] is None:
                cores.setdefault(core_of(s["title"]), []).append(n)
        for members in cores.values():
            keep = [n for n in members if kinds[n] == "original"]
            theirs = [n for n in members if kinds[n] != "original" and makers[n] == "them"]
            theirs = theirs or [n for n in members if kinds[n] == "version" and makers[n] == ""]
            if not keep and theirs:
                keep = [min(theirs, key=lambda n: (_uploaded(songs[n]), _extended(songs[n]), n))]
            edits = [n for n in members if kinds[n] == "edit"]
            if not keep and edits:
                keep = [min(edits, key=lambda n: (not set(rules.words(songs[n]["title"]).split()) & EDIT_FIRST, n))]
            for n in set(members) - set(keep):
                out[n] = "skip"
    if takes == "main":
        out = [why or ("skip" if _key(s) in guests else None) for s, why in zip(songs, out, strict=True)]
    for n, s in enumerate(songs):
        if _uploaded(s) and (s["length"] or 0) > LONG_UPLOAD:
            out[n] = "skip"
    for n, choice in enumerate(choices):
        if choice == "keep":
            out[n] = None
        elif choice == "out":
            out[n] = "out"
    return out


def _key(s: Mapping[str, Any]) -> str:
    try:
        return s["key"]
    except (KeyError, IndexError):
        return song_key(s)


def _extended(s: Mapping[str, Any]) -> bool:
    return " extended " in rules.words(s["title"])


# ---------------------------------------------------------------- songs beyond their releases


def appearance(artist_id: str, track: Mapping[str, Any]) -> dict[str, Any] | None:
    """A deezer.track on others' releases as an artist_songs.song. None unless Deezer credits them: a title naming
    them is not enough (a cover of their edit does too). None for mix cuts and radio shows."""
    if artist_id not in track["credits"] or rules.mix_cut(track["title"]) or EPISODE.search(track["album"] or ""):
        return None
    fields = ("id", "title", "artist", "length", "isrc", "position", "disc")
    song = {f: track[f] for f in fields} | {"main": track.get("artist_id") == artist_id}
    return song | {"release": track["release"], "album": track["album"], "released": track["released"]}


def upload(track: Mapping[str, Any], artist: str, title: str) -> dict[str, Any] | None:
    """A SoundCloud upload as an artist_songs.song. None for a preview (SNIP, BLOCK: a label's release, which a
    store sells) or a snippet."""
    if track["policy"] in ("SNIP", "BLOCK") or set(rules.words(track["title"]).split()) & SNIPPETS:
        return None
    song = {"id": track["id"], "service": "soundcloud", "url": track["url"], "title": title, "artist": artist}
    song |= {"length": track["length"], "isrc": track["isrc"], "position": 1, "disc": 1}
    return song | {"release": f"sc:{track['id']}", "album": "", "released": track["released"]}


def releases_of(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """artist_songs rows as releases for songs_of, each upload a release of its own."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        song = json.loads(r["song"])
        kind = "upload" if r["source"] == "soundcloud" else "found" if song.get("main") else "appears"
        rel = out.setdefault(song["release"], {"release": song["release"], "title": song["album"], "kind": kind})
        rel["released"] = song["released"]
        rel.setdefault("songs", []).append({k: v for k, v in song.items() if k not in ("release", "album", "released")})
    return list(out.values())


def profiles(name: str, users: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """SoundCloud profiles named as the artist, the most followed first: candidates for same_profile."""
    names = {rules.artist_key(name) + w for w in PROFILE_NAMES} - {""}
    named = [dict(u) for u in users if names & {rules.artist_key(u["name"]), rules.artist_key(u["page_name"])}]
    return sorted(named, key=lambda u: -(u["followers"] or 0))[:PROFILES]


def same_profile(titles: Iterable[str], uploads: Iterable[str], linked: bool = False) -> bool:
    """Two upload titles are songs of theirs (any version), or their only one. One is enough on the profile
    MusicBrainz links (`linked`)."""
    have = {core_of(t) for t in titles} - {""}
    shared = have & {core_of(t) for t in uploads}
    return bool(have) and len(shared) >= min(1 if linked else 2, len(have))


def settings(con: sqlite3.Connection, artist_id: str) -> dict[str, Any]:
    row = con.execute("SELECT * FROM artist_settings WHERE artist = ?", (artist_id,)).fetchone()
    return dict(row) if row else {"artist": artist_id, "soundcloud": 0} | dict.fromkeys(SETTINGS)


SETTINGS = ("name", "sc_id", "sc_page", "sc_name", "sc_how", "sc_uploads", "sc_read")  # columns of artist_settings
# their artist on Spotify, and what MusicBrainz says of it
SPOTIFY = ("sp_id", "sp_name", "sp_how", "sp_releases", "sp_count", "sp_read", "sp_picture")
SPOTIFY += ("mb_id", "mb_how", "mb_spotify", "mb_read")
SETTINGS += SPOTIFY


def save_settings(con: sqlite3.Connection, artist_id: str, **changes: Any) -> None:
    """Change a followed artist's settings. No commit."""
    con.execute("INSERT INTO artist_settings (artist) VALUES (?) ON CONFLICT (artist) DO NOTHING", (artist_id,))
    for column, value in changes.items():
        if column != "soundcloud" and column not in SETTINGS:
            raise ValueError(column)
        con.execute(f"UPDATE artist_settings SET {column} = ? WHERE artist = ?", (value, artist_id))


def pictures(con: sqlite3.Connection, ids: Iterable[str]) -> dict[str, str]:
    """Pictures shown in place of Deezer's (which may be a namesake's): the user's choice, else Spotify's."""
    wanted = json.dumps(list(ids))
    within = "IN (SELECT value FROM json_each(?))"
    offered = f"SELECT deezer_id, picture, 0 FROM artist_suggestions WHERE deezer_id {within}"
    checked = f"SELECT artist, sp_picture, 1 FROM artist_settings WHERE artist {within}"
    chosen = f"SELECT artist, picture, 2 FROM artist_pictures WHERE artist {within}"
    rows = con.execute(f"{offered} UNION ALL {checked} UNION ALL {chosen} ORDER BY 3", (wanted,) * 3).fetchall()
    return {r[0]: r[1] for r in rows if r[1]}  # later rows win


def automatic(con: sqlite3.Connection, aid: str) -> str:
    """The platform of the picture when nobody chose one."""
    sql = "SELECT 1 FROM artist_settings WHERE artist = ? AND sp_picture <> '' UNION ALL SELECT 1 FROM "
    sql += "artist_suggestions WHERE deezer_id = ? AND picture <> ''"
    return "spotify" if con.execute(sql, (aid, aid)).fetchone() else "deezer"


def chosen_picture(con: sqlite3.Connection, aid: str) -> str | None:
    row = con.execute("SELECT source FROM artist_pictures WHERE artist = ?", (aid,)).fetchone()
    return row[0] if row else None


def choose_picture(con: sqlite3.Connection, aid: str, found: Mapping[str, Any] | None) -> None:
    """Show the chosen picture ({source, picture, full}), None: back to automatic."""
    with con:
        if found is None:
            con.execute("DELETE FROM artist_pictures WHERE artist = ?", (aid,))
            return
        now = db.now()
        sql = "INSERT OR REPLACE INTO artist_pictures VALUES (?, ?, ?, ?, ?)"
        con.execute(sql, (aid, found["source"], found["picture"], found["full"], now))


def seen_picture(con: sqlite3.Connection, aid: str, source: str, picture: str, full: str) -> None:
    """The chosen picture follows when they change it on that platform."""
    with con:
        sql = "UPDATE artist_pictures SET picture = ?, full = ? WHERE artist = ? AND source = ? AND picture <> ?"
        con.execute(sql, (picture, full, aid, source, picture))


def name_of(con: sqlite3.Connection, artist_id: str) -> str:
    """As Deezer gives it, else the list's title."""
    named = con.execute("SELECT name FROM artist_settings WHERE artist = ?", (artist_id,)).fetchone()
    titled = con.execute("SELECT title FROM lists WHERE key = ?", (key_of(artist_id),)).fetchone()
    return (named and named[0]) or (titled and titled[0]) or ""


def rows_of(con: sqlite3.Connection, artist_id: str, sources: Sequence[str] = SOURCES) -> list[dict[str, Any]]:
    """Their releases, then their songs beyond them as releases, from `sources`."""
    rows = [dict(r) for r in con.execute("SELECT * FROM artist_releases WHERE artist = ?", (artist_id,))]
    sql = "SELECT source, song FROM artist_songs WHERE artist = ? AND theirs AND source IN (SELECT value FROM json_each(?))"
    return rows + releases_of(con.execute(sql, (artist_id, json.dumps(sources))))


def sources_of(con: sqlite3.Connection, artist_id: str) -> tuple[str, ...]:
    return SOURCES if settings(con, artist_id)["soundcloud"] else ("deezer",)


def counts(
    con: sqlite3.Connection, artist_id: str, takes: str, name: str, uploads: Sequence[Mapping] | None = None
) -> dict[str, int]:
    """How many songs the rule `takes` (without choices) gets, by origin, and how many it holds. `uploads`: instead
    of those read."""
    rows = rows_of(con, artist_id, SOURCES if uploads is None else ("deezer",))
    rows += releases_of({"source": "soundcloud", "song": json.dumps(u)} for u in uploads or ())
    found, credited = songs_of(rows), guests(rows, name) if takes == "main" else ()
    out, origin = {"own": 0, "appears": 0, "only_sc": 0, "held": 0}, {"appears": "appears", "upload": "only_sc"}
    out["doubt"] = 0
    placed = whys(takes, found, [None] * len(found), name, checks(con, artist_id), credited)
    for s, why in zip(found, placed, strict=True):
        out["doubt" if why in ("doubt", "wait") else "held" if why else origin.get(s["kind"], "own")] += 1
    return out


def titles(con: sqlite3.Connection, artist_id: str) -> list[str]:
    """Titles of their Deezer songs that their artist on Spotify vouches for."""
    releases, appearances = _deezer_songs(con, artist_id)
    doubted = checks(con, artist_id)
    songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
    return [x["title"] for x in songs if song_key(x) not in doubted]


# ---------------------------------------------------------------- their artist on Spotify vouches for Deezer's


def _deezer_songs(con: sqlite3.Connection, artist_id: str) -> tuple[list[sqlite3.Row], list[dict[str, Any]]]:
    releases = con.execute("SELECT * FROM artist_releases WHERE artist = ?", (artist_id,)).fetchall()
    sql = "SELECT song FROM artist_songs WHERE artist = ? AND source = 'deezer' AND theirs"
    return releases, [json.loads(r[0]) for r in con.execute(sql, (artist_id,))]


def musicbrainz(deezer: set[str], spotify: set[str]) -> str:
    """By the artists MusicBrainz links their Deezer and Spotify pages to: same, apart (two artists), several (a
    page holds namesakes), one, none."""
    if len(deezer) > 1 or len(spotify) > 1:
        return "several"
    if deezer and spotify:
        return "same" if deezer == spotify else "apart"
    return "one" if deezer or spotify else "none"


def disputed(cfg: Mapping[str, Any]) -> bool:
    """An artist on Spotify found by name that MusicBrainz knows apart from Deezer's vouches for nothing (one
    followed or pasted stays)."""
    return cfg["sp_how"] == "found" and cfg["mb_how"] == "apart"


SPOTIFY_PAGE = re.compile(r"https://open\.spotify\.com/artist/([0-9A-Za-z]{22})$")


def spotify_of(pages: Iterable[str]) -> str | None:
    ids = {m.group(1) for p in pages if (m := SPOTIFY_PAGE.match(p))}
    return ids.pop() if len(ids) == 1 else None


SOUNDCLOUD_PAGE = re.compile(r"https?://(?:www\.|m\.)?soundcloud\.com/([\w-]+)/?$")


def soundcloud_of(pages: Iterable[str]) -> str | None:
    names = {m.group(1).lower() for p in pages if (m := SOUNDCLOUD_PAGE.match(p))}
    return f"https://soundcloud.com/{names.pop()}" if len(names) == 1 else None


def upc_key(upc: str | None) -> str:
    """Without leading zeros: a UPC-A is its EAN-13 without the first 0."""
    return (upc or "").strip().lstrip("0")


def listed(release: Mapping[str, Any], theirs: Iterable[Mapping[str, Any]]) -> bool:
    """Whether `theirs` has the release: same barcode, or where one lacks it same title at most SAME_DAYS apart."""
    upc = upc_key(release.get("upc"))
    for r in theirs:
        if upc and (other := upc_key(r.get("upc"))):
            if upc == other:
                return True
        elif _same_title(release, r):
            return True
    return False


def _same_title(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    title, apart = core_of(a["title"]), _days_apart(a.get("released"), b.get("released"))
    return bool(title) and core_of(b["title"]) == title and apart <= SAME_DAYS


def _days_apart(a: str | None, b: str | None) -> float:
    """Dates may be YYYY or YYYY-MM. inf if one is unknown."""
    try:
        first, second = (datetime.strptime((d + "-01-01")[:10], "%Y-%m-%d") for d in (a or "", b or ""))
    except ValueError:
        return float("inf")
    return abs((first - second).days)


def shared(releases: Iterable[Mapping[str, Any]], theirs: Sequence[Mapping[str, Any]]) -> int:
    return sum(listed(r, theirs) for r in releases)


def namesakes(name: str, candidates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(c) for c in candidates if rules.artist_key(c["name"]) == rules.artist_key(name)][:NAMESAKES]


def best(candidates: Sequence[Mapping[str, Any]], counts: Sequence[int]) -> dict[str, Any] | None:
    """The one sharing the most releases, None for a tie or none shared."""
    top = max(counts, default=0)
    picked = [c for c, n in zip(candidates, counts, strict=True) if n == top]
    return dict(picked[0]) if top and len(picked) == 1 else None


def _same_release(songs: Sequence[Mapping[str, Any]], sure: Collection[str]) -> list[Mapping[str, Any]]:
    """For a release Spotify has in another edition (bonus songs): all songs by vouched artists, once two
    recordings and half of them are vouched for (`sure`: ISRCs) and the release is not mostly others' songs."""
    found = {recordings.isrc_key(x["isrc"]) or song_key(x): x for x in songs}
    vouched = {rules.artist_key(x["artist"]) for key, x in found.items() if key in sure}
    n, places = sum(key in sure for key in found), {}
    for x in songs:
        disc, position = _place(x)
        places[disc] = max(places.get(disc, 0), position)
    if n < 2 or 2 * n < len(found) or 2 * len(songs) < sum(places.values()):
        return []
    return [x for x in songs if rules.artist_key(x["artist"]) in vouched]


def doubts(
    releases: Iterable[Mapping[str, Any]],
    appearances: Iterable[Mapping[str, Any]],
    theirs: Sequence[Mapping[str, Any]] | None,
    isrcs: Mapping[str, bool],
    judged: Mapping[str, str] | None = None,
    clean: bool = False,
) -> dict[str, str]:
    """Songs their artist on Spotify does not vouch for, by song key: 'doubt' (or `judged`'s reason), 'wait' (ISRC
    not looked up yet). Vouched: releases `theirs` lists, recordings crediting them (`isrcs`), the same ISRCs and
    _same_release, which vouches for no further release. `clean`: songs without an ISRC count."""
    if theirs is None:
        isrcs = {}
    sure = {isrc for isrc, credited in isrcs.items() if credited}
    unlisted = []
    for r in map(dict, releases):
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else r["songs"]
        if theirs is not None and listed(r, theirs):
            sure |= {recordings.isrc_key(x["isrc"]) for x in songs}
        else:
            unlisted.append(songs)
    sure -= {""}
    with_release = [x for songs in unlisted for x in _same_release(songs, sure)]
    clear = sure | {recordings.isrc_key(x["isrc"]) for x in with_release} - {""}
    keys, out = {song_key(x) for x in with_release}, {}
    # others' releases have names like "Techno 2026": their songs by ISRC only
    for x in [*appearances, *(x for songs in unlisted for x in songs)]:
        isrc = recordings.isrc_key(x["isrc"])
        if isrc in clear or song_key(x) in keys or (clean and not isrc):
            continue
        unasked = theirs is not None and isrc and isrc not in isrcs
        out[song_key(x)] = "wait" if unasked else (judged or {}).get(isrc, "doubt")
    return out


def checks(con: sqlite3.Connection, artist_id: str) -> dict[str, str]:
    """doubts() from the database. All wait before they were looked for, none without a Spotify app or when Spotify
    has no artist of the name."""
    cfg = settings(con, artist_id)
    if cfg["sp_how"] in ("off", "absent"):
        return {}
    releases, appearances = _deezer_songs(con, artist_id)
    if cfg["sp_how"] is None or (cfg["sp_id"] and cfg["sp_releases"] is None):
        songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
        return dict.fromkeys(map(song_key, songs), "wait")
    theirs = json.loads(cfg["sp_releases"]) if cfg["sp_id"] and not disputed(cfg) else None
    if theirs is None:
        return doubts(releases, appearances, None, {})
    asked = {r["isrc"]: bool(r["theirs"]) for r in _asked(con, artist_id)}
    songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
    judged, clean = _judged(con, artist_id, cfg, songs)
    asked |= {isrc: True for isrc, why in judged.items() if not why}
    left = doubts(releases, appearances, theirs, asked, judged)
    waits = "wait" in left.values()
    clean = clean and not waits and 2 * len(left) <= len(set(map(song_key, songs)))  # else it may be another's page
    for isrc in [i for i, why in judged.items() if why == LOOSE]:  # told by the page, once all of it was looked at
        judged[isrc], asked[isrc] = "wait" if waits else "doubt", clean
    return _worth_asking(con, artist_id, songs, doubts(releases, appearances, theirs, asked, judged, clean))


def _worth_asking(
    con: sqlite3.Connection, artist_id: str, songs: Sequence[Mapping[str, Any]], left: dict[str, str]
) -> dict[str, str]:
    """A 'doubt' is asked when Spotify vouches for no song at all (it may be the wrong artist there) or ASK of them
    are one other profile's. Else it is 'unsure': left out, to be taken by hand."""
    isrcs = {song_key(x): recordings.isrc_key(x["isrc"]) for x in songs}
    if "doubt" not in left.values() or left.keys() >= isrcs.keys():
        return left
    others = other_profiles(con, artist_id)
    whose = {k: others[isrcs[k]][0] for k, why in left.items() if why == "doubt" and isrcs[k] in others}
    many = {i for i, n in Counter(whose.values()).items() if n >= ASK}
    return {k: "unsure" if why == "doubt" and whose.get(k) not in many else why for k, why in left.items()}


def _asked(con: sqlite3.Connection, artist_id: str) -> list[sqlite3.Row]:
    return con.execute("SELECT isrc, theirs, credits FROM artist_isrcs WHERE artist = ?", (artist_id,)).fetchall()


VARIOUS = "0LyfQWJT6nXafLPZqxe9Of"  # Spotify's "Various Artists": sharing it says nothing
ASK = 3  # unclear songs of one other profile that are worth a question
OWN = 2  # releases of its own: with as many, a profile is an artist of its own
LOOSE = "loose"  # a recording Spotify lacks, or credits nobody of their name on


def spelled(name: str) -> str:
    """As written but for case: "Sköne" is not "Skone"."""
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def verdict(same_spelling: bool, linked: bool, own: int, guest: bool) -> str:
    """Who another profile of their name is: '' (theirs too), 'namesake' or 'doubt'. `linked`: shares a credited
    artist with theirs, `own`: its own releases, `guest`: its songs here only feature it."""
    if linked:
        return "" if own < OWN else "doubt"
    stray = own == 0 or (guest and own < OWN)
    return "doubt" if same_spelling and stray else "namesake"


def namesakes_of(cfg: Mapping[str, Any], credits: str | None) -> dict[str, str]:
    """{id: name} of profiles with their name, not theirs, credited on a recording."""
    who = rules.artist_key(cfg["sp_name"] or cfg["name"])
    found = json.loads(credits or "{}")
    return {i: n for i, n in found.items() if i != cfg["sp_id"] and rules.artist_key(n) == who}


def _judged(
    con: sqlite3.Connection, artist_id: str, cfg: Mapping[str, Any], songs: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, str], bool]:
    """(why per ISRC Spotify does not credit them on: '' counts, LOOSE nobody of their name, clean: their Deezer
    page is theirs alone). Each profile of the name is judged once for all its songs, or by the user's choices."""
    rows = _asked(con, artist_id)
    who, known = rules.artist_key(cfg["sp_name"] or cfg["name"]), {VARIOUS, cfg["sp_id"]}
    known = {i for r in json.loads(cfg["sp_releases"] or "[]") for i in r.get("with") or []} - known
    known |= {i for r in rows if r["theirs"] for i in json.loads(r["credits"] or "{}")} - {VARIOUS, cfg["sp_id"]}
    chosen = dict(con.execute("SELECT song_key, choice FROM list_choices WHERE list_key = ?", (key_of(artist_id),)))
    own = dict(con.execute("SELECT id, own FROM spotify_profiles").fetchall())
    here: dict[str, list[Mapping[str, Any]]] = {}
    for x in songs:
        here.setdefault(recordings.isrc_key(x["isrc"]), []).append(x)
    others = {r["isrc"]: json.loads(r["credits"] or "{}") for r in rows if not r["theirs"] and r["isrc"] in here}
    profiles: dict[str, dict[str, Any]] = {}
    for r in rows:
        for i, name in namesakes_of(cfg, r["credits"]).items() if r["isrc"] in others else ():
            p = profiles.setdefault(i, {"name": name, "with": set(), "songs": []})
            p["with"] |= others[r["isrc"]].keys()
            p["songs"] += here[r["isrc"]]
    said = {}
    for i, p in profiles.items():
        choices = {chosen[k] for x in p["songs"] if (k := song_key(x)) in chosen}
        guest = all(rules.artist_key(x["artist"]) != who for x in p["songs"])
        same = spelled(p["name"]) == spelled(cfg["sp_name"] or cfg["name"])
        said[i] = verdict(same, bool(p["with"] & known), own[i], guest) if i in own else "wait"
        if choices == {"keep"}:
            said[i] = ""
        elif choices == {"out"} and said[i] == "doubt":
            said[i] = "namesake"
    clean = "namesake" not in said.values() and cfg["mb_how"] != "several"
    apart = {i for p, why in said.items() if why == "namesake" for i in profiles[p]["with"]} - known - {VARIOUS}
    out = {}
    for isrc, credits in others.items():
        whys = {said[i] for i in credits if i in said}
        if whys:  # two profiles of the name on one recording: the better counts
            out[isrc] = next(w for w in ("", "wait", "doubt", "namesake") if w in whys)
        elif credits.keys() & known:
            out[isrc] = ""
        elif credits.keys() & apart:  # someone else's company
            out[isrc] = "namesake"
        else:  # credited to others only: theirs at most as a guest Spotify leaves out
            by_them = credits and any(rules.artist_key(x["artist"]) == who for x in here[isrc])
            out[isrc] = "wait" if "wait" in said.values() else "doubt" if by_them else LOOSE
    return out, clean


def to_judge(con: sqlite3.Connection, artist_id: str, stale: str) -> list[str]:
    """Profiles of their name whose own releases were not read since `stale` (a date)."""
    cfg = settings(con, artist_id)
    found = {i for r in _asked(con, artist_id) if not r["theirs"] for i in namesakes_of(cfg, r["credits"])}
    read = {r[0] for r in con.execute("SELECT id FROM spotify_profiles WHERE read >= ?", (stale,))}
    return sorted(found - read)


def other_profiles(con: sqlite3.Connection, artist_id: str) -> dict[str, tuple[str, str]]:
    """{ISRC: (id, name)} of the other profile credited on recordings that are not theirs."""
    cfg = settings(con, artist_id)
    named = {r["isrc"]: namesakes_of(cfg, r["credits"]) for r in _asked(con, artist_id) if not r["theirs"]}
    return {isrc: next(iter(found.items())) for isrc, found in named.items() if found}


def to_look_up(con: sqlite3.Connection, artist_id: str, stale: str) -> list[str]:
    """ISRCs to look up on Spotify: not vouched for by a release, never asked or not theirs before `stale` (Spotify
    may have them now)."""
    cfg = settings(con, artist_id)
    if not cfg["sp_id"] or cfg["sp_releases"] is None or disputed(cfg):
        return []
    releases, appearances = _deezer_songs(con, artist_id)
    sql = "SELECT isrc, theirs FROM artist_isrcs WHERE artist = ? AND (theirs OR checked >= ?)"
    isrcs = {r[0]: bool(r[1]) for r in con.execute(sql, (artist_id, stale))}
    waiting = doubts(releases, appearances, json.loads(cfg["sp_releases"]), isrcs)
    songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
    return list(dict.fromkeys(recordings.isrc_key(x["isrc"]) for x in songs if waiting.get(song_key(x)) == "wait"))


def unknown(con: sqlite3.Connection, artist_id: str) -> list[str]:
    """Titles Spotify credits them on that no Deezer song of theirs has, to look for there."""
    cfg = settings(con, artist_id)
    if disputed(cfg):
        return []
    releases, appearances = _deezer_songs(con, artist_id)
    songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
    known = {rules.title_key(x["title"]) for x in songs}
    named = [t for r in json.loads(cfg["sp_releases"] or "[]") for t in r.get("songs") or []]
    return list(dict.fromkeys(t for t in named if rules.title_key(t) not in known))


# ---------------------------------------------------------------- Spotify's follows, offered one by one


def remember_follows(
    con: sqlite3.Connection,
    user_id: int,
    followed: Sequence[Mapping[str, Any]],
    find: Callable[[Mapping[str, Any]], str | None],
) -> int:
    """Keep a user's Spotify follows as suggestions and drop unfollowed ones, returning how many are new. `find`
    gives the Deezer id (None: not there, LookupError: no answer, try again next time). No commit."""
    rows = con.execute("SELECT spotify_id, deezer_id FROM artist_suggestions WHERE user_id = ?", (user_id,))
    old = {r["spotify_id"]: r["deezer_id"] for r in rows}
    found = dict(old)
    for a in followed:  # all lookups before the first write: no lock held while Deezer answers
        if a["id"] not in found:
            try:
                found[a["id"]] = find(a)
            except LookupError:
                continue
    now = db.now()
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
    followed = f"SELECT substr(key, {len(KEY) + 1}) FROM sources WHERE user_id = ? AND service = '{SERVICE}'"
    return con.execute(
        "SELECT * FROM artist_suggestions WHERE user_id = ? AND choice IS NULL AND deezer_id IS NOT NULL "
        f"AND deezer_id NOT IN ({followed}) ORDER BY name COLLATE NOCASE",
        (user_id, user_id),
    ).fetchall()


def unmatched(con: sqlite3.Connection, user_id: int) -> int:
    sql = "SELECT count(*) FROM artist_suggestions WHERE user_id = ? AND deezer_id IS NULL AND choice IS NULL"
    return con.execute(sql, (user_id,)).fetchone()[0]


def decide(con: sqlite3.Connection, user_id: int, spotify_id: str, choice: str | None) -> None:
    """Follow or skip a suggestion, None offers it again. No commit."""
    sql = "UPDATE artist_suggestions SET choice = ? WHERE user_id = ? AND spotify_id = ?"
    con.execute(sql, (choice, user_id, spotify_id))
