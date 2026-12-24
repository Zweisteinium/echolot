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

Beyond their releases (artist_songs): songs Deezer credits them on in others' releases (their remix on another's
single, a label's compilation), found by Deezer's search by their name and each checked once by its credits; a
title naming them alone is not enough (a cover of their edit names them too). And, if the artist's settings say
so (artist_settings, shared like the rule), the uploads of their SoundCloud profile that no release has: edits
and remixes no store sells. Their profile is found by their name and the songs it shares with their releases,
or pasted.

The list holds one song per recording (songs_of): the same ISRC at the same length, or the same title within
LENGTH s (a re-release); an upload of a release's title is that release's song. Its release is the earliest, its
place by that release, the newest first. The list's rule (list_rules.takes) decides what it takes (whys), in three
steps, each with the one before: main, the songs they are the main artist of (guests: the others); own, also those
that feature or credit them and their own remixes of others', one of each song (the original, else their own
version of another's song: their remix or edit, else an edit such as the radio edit); all, every recording,
others' remixes and live versions too. An upload longer than LONG_UPLOAD (a DJ set) is held either way. What the
rule leaves out is held ('skip'), and a choice keeps it like any list's song.

Deezer files artists of one name as one (its "Mixed Feelings" holds a 1976 soul band, an indie band, an Italian
singer and two dance acts, 2026-12), so the same artist on Spotify vouches for its songs (checks): a release of
theirs Spotify lists for them (the same barcode), or a recording Spotify credits them on (its ISRC, the only way
for others' releases, whose names repeat). Of a release of theirs in another edition than Spotify's, the bonus
songs count too once it vouches for half of it (_same_release). Of the rest Spotify mostly credits another profile
of their name, so what is asked is who that profile is, not whose each song is (verdicts): a small one sharing
other artists with theirs is a second profile of theirs and its songs count; one with releases of its own is
someone else and its songs stay out ('namesake'); only one that could be either waits for the user's choice
('doubt'), which then holds for all its songs. Measured 2026-12 on 11 followed artists: of 94 songs that waited 4
still do, one for each profile. Their songs on Spotify that Deezer's search by their name missed are looked for by title (unknown). Their artist on Spotify is the one a
user follows there, one pasted, or the one of their name sharing the most releases with Deezer's (best). Spotify
keeps namesakes apart where Deezer and Apple Music do not. Without a Spotify app nothing is checked. MusicBrainz,
whose editors link each artist to their pages elsewhere, checks one found by their name (musicbrainz): when it
knows that one and Deezer's as two artists, nothing is vouched for until the user picks theirs (disputed); when
none of their name shares their releases, the one it links to Deezer's is theirs.

The artists a user follows on Spotify are offered one by one (artist_suggestions), each matched to the Deezer
artist of their name sharing the most releases with them. Songs only followed artists have are searched after
the lists' songs (only_artists)."""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from echolot import db
from echolot.library import recordings, rules

SERVICE = "artist"  # sources.service and lists.service of a followed artist
KEY = "artist:deezer:"  # + Deezer's id: a followed artist's list
TAKES = ("main", "own", "all")  # list_rules.takes of an artist's list, each step with the ones before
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
COVERS = {"cover", "tribute", "karaoke"}  # a version by others, whoever its title names
LONG_UPLOAD = 12 * 60  # s: an upload this long is a DJ set or a live recording (takes.LONGEST)
EPISODE = re.compile(r"\bepisode\s+\d+", re.I)  # a radio show's release ("A State of Trance Episode 1179")
SNIPPETS = {"preview", "snippet", "teaser", "trailer"}  # an upload of a part of a song (Avicii's "PREVIEW #2 ...")
SOURCES = ("deezer", "soundcloud")  # artist_songs.source
PROFILE_NAMES = ("", "official", "music")  # a SoundCloud profile named "<artist>", "<artist> Official", ...
PROFILES = 5  # SoundCloud profiles named so that are looked at, the most followed first
NAMESAKES = 5  # artists of their name on Spotify (or Deezer) whose releases are compared, the best found first
SAME_DAYS = 365  # days: releases of one title out this far apart at most are the same (where one lacks a barcode)


def key_of(artist_id: str) -> str:
    return f"{KEY}{artist_id}"


def artist_of(key: str) -> str | None:
    """The Deezer id of an artist's list key; None for another list."""
    return key.removeprefix(KEY) if key.startswith(KEY) else None


def song_key(s: Mapping[str, Any]) -> str:
    """The songs.key of an artist's song: a Deezer track's, or an upload's (service soundcloud)."""
    return f"{s.get('service') or 'deezer'}:{s['id']}"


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


def recordings_of(releases: Iterable[Mapping[str, Any]]) -> list[list[dict[str, Any]]]:
    """The recordings of the artist's releases (artist_releases rows), each as its songs on them, the earliest first:
    a release's song (of_release) with its release's album, released, kind, release id and tracks (its count)."""
    found = []
    for r in releases:
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else list(r["songs"])
        facts = {"album": r["title"], "released": r["released"], "kind": r["kind"], "release": r["release"]}
        found += [s | facts | {"tracks": len(songs)} for s in songs]
    found.sort(key=_found_order)  # (uploads last: an upload of a release's title is that song, at any length)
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
    """The artist's songs from their releases, one per recording (recordings_of), the newest first. Of a
    recording's songs, one Echolot knows already stands for it (`known`: song keys), else one with an ISRC a
    library song has (`isrcs`: so the search takes them for one), else one of its plain title ("Wake Me Up", not
    the single's "Wake Me Up (Radio Edit)" of the same ISRC), else the earliest release's."""
    known, isrcs = set(known), {recordings.isrc_key(i) for i in isrcs} - {""}

    def stands(s: dict[str, Any]) -> tuple:  # (of two alike the earlier one: min takes the first)
        plain, isrc = kind_of(s["title"]) == "original", recordings.isrc_key(s["isrc"])
        return _uploaded(s), song_key(s) not in known, isrc not in isrcs, not plain

    picked = [(g[0], min(g, key=stands)) for g in recordings_of(releases)]  # (the earliest, the one standing for it)
    picked.sort(key=lambda p: (p[0]["released"] or "", p[0]["release"], *(-n for n in _place(p[0]))), reverse=True)
    return [s for _, s in picked]


def _close(a: float | None, b: float | None) -> bool:
    return abs((a or 0) - (b or 0)) <= LENGTH


def _found_order(s: Mapping[str, Any]) -> tuple:
    return _uploaded(s), s["released"] or "9999", KINDS.get(s["kind"], 9), s["release"], *_place(s)


def _place(s: Mapping[str, Any]) -> tuple[int, int]:
    return s.get("disc") or 1, s.get("position") or 0


def _uploaded(s: Mapping[str, Any]) -> bool:
    """An upload (SoundCloud), not a release's song; s: an artist's song or a songs row."""
    try:
        return s["service"] == "soundcloud"
    except (KeyError, IndexError):  # (a song without its service: a release's)
        return False


# ---------------------------------------------------------------- the rule: main, own songs or all


def guests(releases: Iterable[Mapping[str, Any]], name: str) -> set[str]:
    """The songs (song keys) of the artist `name`, from their releases and those of others (artist_releases rows,
    releases_of), that they are not the main artist of on any release: songs that feature or credit them, their
    remixes of others' songs. Deezer names one main artist per song, so a song by the one artist a release of
    theirs is shared with is theirs too ("X & Y": both main), unless its title says how they are on it ("Song (feat.
    Y)", "Song (Y Remix)"). On a release with several others (a label's sampler) only the songs by them are."""
    rows, who = [dict(r) for r in releases], rules.artist_key(name)
    shared = set()  # their releases with one other main artist
    for r in rows:
        songs = json.loads(r["songs"]) if isinstance(r["songs"], str) else r["songs"]
        if r["kind"] in KINDS and len({rules.artist_key(s["artist"]) for s in songs} - {who}) == 1:
            shared.add(r["release"])

    def main(s: Mapping[str, Any]) -> bool:
        by_them = rules.artist_key(s["artist"]) == who
        return by_them or (s["release"] in shared and not _credited(name, s["title"]))

    return {song_key(s) for g in recordings_of(rows) if not any(map(main, g)) for s in g}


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


def maker(title: str, name: str) -> str:
    """Who made a song's version, by the title part naming it: them (the artist `name`: "Song (Durdenhauer
    Edit)", "Wake Me Up (Avicii By Avicii)"), other (someone else: "(Franck Remix)", "(Live at AB)", a cover of
    theirs), or '' (nobody named: "(Remix)", "(Extended Mix)"; no version)."""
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
    """Where each of an artist's songs (title, length, service; in the list's order) goes: None in, else why held
    (takes.place). One their artist on Spotify does not vouch for is held as `doubts` says (song key -> doubt, wait:
    checks) unless kept. Of the rest, `own` takes per song (core_of) what the artist `name` made: its originals,
    else their own version of it (another's song: their remix, edit or rework, one; one naming nobody counts as
    theirs), else one edit; the rest is held ('skip'). `main` takes of these the songs they are the main artist of
    (not `guests`, song keys). A long upload (a DJ set) is held either way; a choice wins."""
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
    """The song key of an artist's song or a songs row."""
    try:
        return s["key"]
    except (KeyError, IndexError):
        return song_key(s)


def _extended(s: Mapping[str, Any]) -> bool:
    return " extended " in rules.words(s["title"])


# ---------------------------------------------------------------- songs beyond their releases


def appearance(artist_id: str, track: Mapping[str, Any]) -> dict[str, Any] | None:
    """A song on a release their list of releases lacks (deezer.track: mostly another's) as an artist song with
    its release (artist_songs.song; main: theirs as its main artist): one Deezer credits the artist on; None for
    another's (a title naming them is not enough: a cover of their edit names them too), a DJ mix's cut and a
    radio show's ("In And Out Of Love (ASOT 1179)" on "A State of Trance Episode 1179")."""
    if artist_id not in track["credits"] or rules.mix_cut(track["title"]) or EPISODE.search(track["album"] or ""):
        return None
    fields = ("id", "title", "artist", "length", "isrc", "position", "disc")
    song = {f: track[f] for f in fields} | {"main": track.get("artist_id") == artist_id}
    return song | {"release": track["release"], "album": track["album"], "released": track["released"]}


def upload(track: Mapping[str, Any], artist: str, title: str) -> dict[str, Any] | None:
    """An upload of the artist's SoundCloud profile (soundcloud.uploads) as an artist song (artist_songs.song),
    named `artist` and `title` (as jobs/artists.upload_names reads them); None for one SoundCloud only previews (SNIP: a
    label's release, which a store sells; BLOCK) and for a snippet ("PREVIEW: Song", "Song (Teaser)")."""
    if track["policy"] in ("SNIP", "BLOCK") or set(rules.words(track["title"]).split()) & SNIPPETS:
        return None
    song = {"id": track["id"], "service": "soundcloud", "url": track["url"], "title": title, "artist": artist}
    song |= {"length": track["length"], "isrc": track["isrc"], "position": 1, "disc": 1}
    return song | {"release": f"sc:{track['id']}", "album": "", "released": track["released"]}


def releases_of(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """artist_songs rows of theirs as releases for songs_of (as artist_releases rows): the songs on others'
    releases by release (kind appears; found: one of theirs their list of releases lacks), each upload a release
    of its own (kind upload)."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        song = json.loads(r["song"])
        kind = "upload" if r["source"] == "soundcloud" else "found" if song.get("main") else "appears"
        rel = out.setdefault(song["release"], {"release": song["release"], "title": song["album"], "kind": kind})
        rel["released"] = song["released"]
        rel.setdefault("songs", []).append({k: v for k, v in song.items() if k not in ("release", "album", "released")})
    return list(out.values())


def profiles(name: str, users: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The SoundCloud profiles (soundcloud.find_users) named as the artist ("<artist>", "<artist> Official"), the
    most followed first, PROFILES at most: whose uploads to compare with their songs (same_profile)."""
    names = {rules.artist_key(name) + w for w in PROFILE_NAMES} - {""}
    named = [dict(u) for u in users if names & {rules.artist_key(u["name"]), rules.artist_key(u["page_name"])}]
    return sorted(named, key=lambda u: -(u["followers"] or 0))[:PROFILES]


def same_profile(titles: Iterable[str], uploads: Iterable[str], linked: bool = False) -> bool:
    """Whether a profile's uploads (their titles as named) are the artist's: two of them are songs of theirs
    (`titles`: their songs' titles; any version: their profile has the extended mix, a store the radio edit), or
    the one song they have. One is enough on the profile MusicBrainz links them to (`linked`)."""
    have = {core_of(t) for t in titles} - {""}
    shared = have & {core_of(t) for t in uploads}
    return bool(have) and len(shared) >= min(1 if linked else 2, len(have))


def settings(con: sqlite3.Connection, artist_id: str) -> dict[str, Any]:
    """A followed artist's settings (artist_settings), the defaults if none: SoundCloud off, no profile."""
    row = con.execute("SELECT * FROM artist_settings WHERE artist = ?", (artist_id,)).fetchone()
    return dict(row) if row else {"artist": artist_id, "soundcloud": 0} | dict.fromkeys(SETTINGS)


SETTINGS = ("name", "sc_id", "sc_page", "sc_name", "sc_how", "sc_uploads", "sc_read")  # artist_settings' columns
# their artist on Spotify, and what MusicBrainz says of it (asked again when it changes)
SPOTIFY = ("sp_id", "sp_name", "sp_how", "sp_releases", "sp_count", "sp_read", "sp_picture")
SPOTIFY += ("mb_id", "mb_how", "mb_spotify", "mb_read")
SETTINGS += SPOTIFY


def save_settings(con: sqlite3.Connection, artist_id: str, **changes: Any) -> None:
    """Change a followed artist's settings (soundcloud, the SETTINGS: their name too); no commit."""
    con.execute("INSERT INTO artist_settings (artist) VALUES (?) ON CONFLICT (artist) DO NOTHING", (artist_id,))
    for column, value in changes.items():
        if column != "soundcloud" and column not in SETTINGS:
            raise ValueError(column)
        con.execute(f"UPDATE artist_settings SET {column} = ? WHERE artist = ?", (value, artist_id))


def pictures(con: sqlite3.Connection, ids: Iterable[str]) -> dict[str, str]:
    """The pictures of Deezer's artists (their ids) Echolot shows in place of Deezer's: the platform's a user chose
    (artist_pictures), else Spotify's where Echolot knows them there: their artist on Spotify if followed
    (artist_settings), else the one a user follows there (artist_suggestions). Deezer's picture of an artist
    holding namesakes may be another's."""
    wanted = json.dumps(list(ids))
    within = "IN (SELECT value FROM json_each(?))"
    offered = f"SELECT deezer_id, picture, 0 FROM artist_suggestions WHERE deezer_id {within}"
    checked = f"SELECT artist, sp_picture, 1 FROM artist_settings WHERE artist {within}"
    chosen = f"SELECT artist, picture, 2 FROM artist_pictures WHERE artist {within}"
    rows = con.execute(f"{offered} UNION ALL {checked} UNION ALL {chosen} ORDER BY 3", (wanted,) * 3).fetchall()
    return {r[0]: r[1] for r in rows if r[1]}  # (the chosen last, then their artist: it wins)


def automatic(con: sqlite3.Connection, aid: str) -> str:
    """The platform whose picture an artist shows when nobody chose one: spotify where Echolot knows their artist
    there with a picture (pictures), else deezer."""
    sql = "SELECT 1 FROM artist_settings WHERE artist = ? AND sp_picture <> '' UNION ALL SELECT 1 FROM "
    sql += "artist_suggestions WHERE deezer_id = ? AND picture <> ''"
    return "spotify" if con.execute(sql, (aid, aid)).fetchone() else "deezer"


def chosen_picture(con: sqlite3.Connection, aid: str) -> str | None:
    """The platform a user chose an artist's picture from (artist_pictures); None: automatic."""
    row = con.execute("SELECT source FROM artist_pictures WHERE artist = ?", (aid,)).fetchone()
    return row[0] if row else None


def choose_picture(con: sqlite3.Connection, aid: str, found: Mapping[str, Any] | None) -> None:
    """Shows a platform's picture of an artist (found: {source, picture, full}), or Spotify's, else Deezer's again
    (None)."""
    with con:
        if found is None:
            con.execute("DELETE FROM artist_pictures WHERE artist = ?", (aid,))
            return
        now = db.now()
        sql = "INSERT OR REPLACE INTO artist_pictures VALUES (?, ?, ?, ?, ?)"
        con.execute(sql, (aid, found["source"], found["picture"], found["full"], now))


def seen_picture(con: sqlite3.Connection, aid: str, source: str, picture: str, full: str) -> None:
    """A platform's picture of an artist as it is now: the chosen one follows when they change it there."""
    with con:
        sql = "UPDATE artist_pictures SET picture = ?, full = ? WHERE artist = ? AND source = ? AND picture <> ?"
        con.execute(sql, (picture, full, aid, source, picture))


def name_of(con: sqlite3.Connection, artist_id: str) -> str:
    """A followed artist's name as Deezer gives it (stored by their read), else their list's title."""
    named = con.execute("SELECT name FROM artist_settings WHERE artist = ?", (artist_id,)).fetchone()
    titled = con.execute("SELECT title FROM lists WHERE key = ?", (key_of(artist_id),)).fetchone()
    return (named and named[0]) or (titled and titled[0]) or ""


def rows_of(con: sqlite3.Connection, artist_id: str, sources: Sequence[str] = SOURCES) -> list[dict[str, Any]]:
    """A followed artist's releases as read, then their songs beyond them as releases (releases_of), from `sources`."""
    rows = [dict(r) for r in con.execute("SELECT * FROM artist_releases WHERE artist = ?", (artist_id,))]
    sql = "SELECT source, song FROM artist_songs WHERE artist = ? AND theirs AND source IN (SELECT value FROM json_each(?))"
    return rows + releases_of(con.execute(sql, (artist_id, json.dumps(sources))))


def sources_of(con: sqlite3.Connection, artist_id: str) -> tuple[str, ...]:
    """Where a followed artist's songs come from (artist_songs.source): SoundCloud only if its uploads count."""
    return SOURCES if settings(con, artist_id)["soundcloud"] else ("deezer",)


def counts(
    con: sqlite3.Connection, artist_id: str, takes: str, name: str, uploads: Sequence[Mapping] | None = None
) -> dict[str, int]:
    """How many of a followed artist's songs their list takes by the rule `takes` (whys, without choices), by
    where they come from: own (their releases), appears (others' releases), only_sc (uploads no release has: those
    read, or `uploads` as upload gives them), and how many the rule holds."""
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
    """The titles of a followed artist's songs from Deezer (their releases, others' with them on) that their
    artist on Spotify vouches for (checks)."""
    releases, appearances = _deezer_songs(con, artist_id)
    doubted = checks(con, artist_id)
    songs = [x for r in releases for x in json.loads(r["songs"])] + appearances
    return [x["title"] for x in songs if song_key(x) not in doubted]


# ---------------------------------------------------------------- their artist on Spotify vouches for Deezer's


def _deezer_songs(con: sqlite3.Connection, artist_id: str) -> tuple[list[sqlite3.Row], list[dict[str, Any]]]:
    """A followed artist's releases on Deezer (artist_releases rows) and their songs on others' (artist_songs)."""
    releases = con.execute("SELECT * FROM artist_releases WHERE artist = ?", (artist_id,)).fetchall()
    sql = "SELECT song FROM artist_songs WHERE artist = ? AND source = 'deezer' AND theirs"
    return releases, [json.loads(r[0]) for r in con.execute(sql, (artist_id,))]


def musicbrainz(deezer: set[str], spotify: set[str]) -> str:
    """What MusicBrainz says of a followed artist, by the ids of its artists their page on Deezer and the one of
    their artist on Spotify are linked to: same (one artist), apart (two), several (a page holds namesakes), one
    (it knows one page), none."""
    if len(deezer) > 1 or len(spotify) > 1:
        return "several"
    if deezer and spotify:
        return "same" if deezer == spotify else "apart"
    return "one" if deezer or spotify else "none"


def disputed(cfg: Mapping[str, Any]) -> bool:
    """Whether MusicBrainz knows their artist on Spotify, found by their name, as another artist than Deezer's:
    then Spotify vouches for none of their songs (one followed there or pasted stays theirs)."""
    return cfg["sp_how"] == "found" and cfg["mb_how"] == "apart"


SPOTIFY_PAGE = re.compile(r"https://open\.spotify\.com/artist/([0-9A-Za-z]{22})$")


def spotify_of(pages: Iterable[str]) -> str | None:
    """The Spotify artist among an artist's pages (musicbrainz.pages_of), when there is one only."""
    ids = {m.group(1) for p in pages if (m := SPOTIFY_PAGE.match(p))}
    return ids.pop() if len(ids) == 1 else None


SOUNDCLOUD_PAGE = re.compile(r"https?://(?:www\.|m\.)?soundcloud\.com/([\w-]+)/?$")


def soundcloud_of(pages: Iterable[str]) -> str | None:
    """The SoundCloud profile among an artist's pages (musicbrainz.pages_of), when there is one only."""
    names = {m.group(1).lower() for p in pages if (m := SOUNDCLOUD_PAGE.match(p))}
    return f"https://soundcloud.com/{names.pop()}" if len(names) == 1 else None


def upc_key(upc: str | None) -> str:
    """A barcode as compared: without leading zeros (a release's UPC-A is its EAN-13 without the first 0)."""
    return (upc or "").strip().lstrip("0")


def listed(release: Mapping[str, Any], theirs: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a release on Deezer (title, released, upc) is one of `theirs` (spotify.artist_releases): the same
    barcode, or where either lacks one the same title (core_of) out at most SAME_DAYS apart."""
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
    """Days between two release dates (YYYY-MM-DD, or YYYY-MM or YYYY: from its first day); inf if one is unknown."""
    try:
        first, second = (datetime.strptime((d + "-01-01")[:10], "%Y-%m-%d") for d in (a or "", b or ""))
    except ValueError:
        return float("inf")
    return abs((first - second).days)


def shared(releases: Iterable[Mapping[str, Any]], theirs: Sequence[Mapping[str, Any]]) -> int:
    """How many of the releases (title, released, upc) `theirs` lists too (listed)."""
    return sum(listed(r, theirs) for r in releases)


def namesakes(name: str, candidates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The artists a search found (spotify or deezer.search_artists) of the same name, NAMESAKES at most."""
    return [dict(c) for c in candidates if rules.artist_key(c["name"]) == rules.artist_key(name)][:NAMESAKES]


def best(candidates: Sequence[Mapping[str, Any]], counts: Sequence[int]) -> dict[str, Any] | None:
    """Of the artists of a name, the one sharing the most releases (`counts`, in order), when it shares one and
    no other as many; None otherwise (none of theirs, or namesakes Echolot can't tell apart)."""
    top = max(counts, default=0)
    picked = [c for c, n in zip(candidates, counts, strict=True) if n == top]
    return dict(picked[0]) if top and len(picked) == 1 else None


def _same_release(songs: Sequence[Mapping[str, Any]], sure: Collection[str]) -> list[Mapping[str, Any]]:
    """The songs that count as theirs with a release of theirs that Spotify has in another edition ("5 Years of
    mau5": 21 songs there, 25 on Deezer): all by an artist of the vouched ones, once Spotify vouches for two of
    its recordings and for half of them (`sure`: ISRCs). None of a release mostly of others' songs: of_release
    kept fewer than half of its places then."""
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
    """The songs on Deezer of a followed artist that their artist on Spotify does not vouch for, by song key:
    doubt (Spotify could not confirm it: maybe a namesake's), or wait (its recording not looked up there yet). It
    vouches for the songs of a release of theirs (artist_releases rows) that `theirs` lists (their releases there;
    None: no artist there, all doubted), for those of a recording Spotify credits them on (`isrcs`: ISRC ->
    whether, as looked up) and for those of the same ISRC as a song it vouches for. A release it vouches for half
    of is theirs as a whole (_same_release), by these alone: what counts with one release vouches for no other.
    `judged` says of a recording not theirs why it is held (verdicts), `clean` that a song without an ISRC counts."""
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
    # (others' releases have names like "Techno 2026": their songs by ISRC only)
    for x in [*appearances, *(x for songs in unlisted for x in songs)]:
        isrc = recordings.isrc_key(x["isrc"])
        if isrc in clear or song_key(x) in keys or (clean and not isrc):
            continue
        unasked = theirs is not None and isrc and isrc not in isrcs
        out[song_key(x)] = "wait" if unasked else (judged or {}).get(isrc, "doubt")
    return out


def checks(con: sqlite3.Connection, artist_id: str) -> dict[str, str]:
    """A followed artist's songs on Deezer their artist on Spotify does not vouch for (doubts), by song key: all
    wait before it was looked for (or its releases read); none without a Spotify app, or when Spotify has no
    artist of their name."""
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
    clean = clean and not waits and 2 * len(left) <= len(set(map(song_key, songs)))  # (else it may be another's page)
    for isrc in [i for i, why in judged.items() if why == LOOSE]:  # (told by the page, once all of it was looked at)
        judged[isrc], asked[isrc] = "wait" if waits else "doubt", clean
    return doubts(releases, appearances, theirs, asked, judged, clean)


def _asked(con: sqlite3.Connection, artist_id: str) -> list[sqlite3.Row]:
    return con.execute("SELECT isrc, theirs, credits FROM artist_isrcs WHERE artist = ?", (artist_id,)).fetchall()


VARIOUS = "0LyfQWJT6nXafLPZqxe9Of"  # Spotify's "Various Artists": sharing it says nothing
OWN = 2  # releases of its own: a profile with as many is an artist of its own, not a stray second one
LOOSE = "loose"  # a recording Spotify lacks, or credits nobody of their name on


def spelled(name: str) -> str:
    """A name as written but for its case: "Sköne" is not "Skone"."""
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def verdict(same_spelling: bool, linked: bool, own: int, guest: bool) -> str:
    """Who another profile of a followed artist's name on Spotify is: '' (theirs too), namesake (someone else) or
    doubt (either). `linked`: an artist credited with it is also credited with theirs; `own`: its own releases;
    `guest`: its songs here are others' that feature it."""
    if linked:
        return "" if own < OWN else "doubt"
    stray = own == 0 or (guest and own < OWN)
    return "doubt" if same_spelling and stray else "namesake"


def namesakes_of(cfg: Mapping[str, Any], credits: str | None) -> dict[str, str]:
    """The profiles (id: name) of a followed artist's name but not theirs among those credited on a recording
    (artist_isrcs.credits)."""
    who = rules.artist_key(cfg["sp_name"] or cfg["name"])
    found = json.loads(credits or "{}")
    return {i: n for i, n in found.items() if i != cfg["sp_id"] and rules.artist_key(n) == who}


def _judged(
    con: sqlite3.Connection, artist_id: str, cfg: Mapping[str, Any], songs: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, str], bool]:
    """Why each recording Spotify does not credit a followed artist on is held, by ISRC ('': it counts, LOOSE:
    nobody of their name is credited), and whether their page on Deezer is theirs alone, as far as Spotify and
    MusicBrainz tell. Each profile of their name is judged once for all its songs here (verdict), or by the
    choices made for them when these agree."""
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
        if whys:  # (two profiles of the name on one recording: the better one counts)
            out[isrc] = next(w for w in ("", "wait", "doubt", "namesake") if w in whys)
        elif credits.keys() & known:
            out[isrc] = ""
        elif credits.keys() & apart:  # (someone else's company)
            out[isrc] = "namesake"
        else:  # (credited to others only: theirs at most as a guest Spotify leaves out)
            by_them = credits and any(rules.artist_key(x["artist"]) == who for x in here[isrc])
            out[isrc] = "wait" if "wait" in said.values() else "doubt" if by_them else LOOSE
    return out, clean


def to_judge(con: sqlite3.Connection, artist_id: str, stale: str) -> list[str]:
    """The other profiles of a followed artist's name on Spotify whose count of own releases was never read, or
    not since `stale` (a date)."""
    cfg = settings(con, artist_id)
    found = {i for r in _asked(con, artist_id) if not r["theirs"] for i in namesakes_of(cfg, r["credits"])}
    read = {r[0] for r in con.execute("SELECT id FROM spotify_profiles WHERE read >= ?", (stale,))}
    return sorted(found - read)


def other_profiles(con: sqlite3.Connection, artist_id: str) -> dict[str, tuple[str, str]]:
    """The other profile of a followed artist's name (id, name) Spotify credits on each of their recordings that
    is not theirs, by ISRC."""
    cfg = settings(con, artist_id)
    named = {r["isrc"]: namesakes_of(cfg, r["credits"]) for r in _asked(con, artist_id) if not r["theirs"]}
    return {isrc: next(iter(found.items())) for isrc, found in named.items() if found}


def to_look_up(con: sqlite3.Connection, artist_id: str, stale: str) -> list[str]:
    """The ISRCs of a followed artist's songs to look up on Spotify (Spotify.credited): those no release of
    theirs there vouches for, never looked up, or found not theirs before `stale` (a date: Spotify may have
    them now). None of a release once half of it is vouched for (doubts): ask again after each one found theirs."""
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
    """The titles of the songs their artist on Spotify is credited on (spotify.artist_releases) that no song of
    theirs from Deezer carries (rules.title_key): to look for on Deezer. None while it is disputed."""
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
    """Keep the artists a user follows on Spotify (id, name, picture) as suggestions; a new one is looked up on
    Deezer (`find`: its id, None if Deezer lacks it, LookupError if Deezer or Spotify did not answer: then it is
    new again next time). Those no longer followed there go. No commit; returns how many are new."""
    rows = con.execute("SELECT spotify_id, deezer_id FROM artist_suggestions WHERE user_id = ?", (user_id,))
    old = {r["spotify_id"]: r["deezer_id"] for r in rows}
    found = dict(old)
    for a in followed:  # (all lookups before the first write: no lock held while Deezer answers)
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
