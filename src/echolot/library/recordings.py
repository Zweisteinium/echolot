"""The same recording under other names. Spotify lists one recording twice (single and album, another main
artist, "Edit" and "Radio Edit", a re-release), a SoundCloud upload names it its own way; matched by name
(catalog.Catalog.song), each would get its own file. So the library is asked first:

  link_isrc   a missing song whose ISRC another song has a file of is linked to that file
  twins       of missing songs sharing an ISRC, one is searched and shown; the others follow it (link_isrc)
  in_library  before a missing song is searched: a file with the same core title and length (±3 s) that
              sounds like the release (identity.check) is the song
  already     before a SoundCloud or YouTube download is filed: a file with the same core title and length
              that is the same audio (identity.same_master) is the song; a genuine FLAC still replaces a lossy
              copy
  merge_same  files of different songs that are the same audio (named alike, or with artist and title
              swapped): the better one is kept for all of them
  another_edit / merge_edits  a YouTube song (often a shorter edit) named as a library song of another
              length: the same recording by its audio (SAME_EDIT) is linked to that file, a probable one
              (ALIKE) goes to review

Either way the song is linked to the file (songs.link, as a review link) and an event says why."""

import json
import re
import sqlite3
from pathlib import Path

from echolot.library import audio, catalog, filing, identity, rules
from echolot.library.filing import Paths, Want

ALIKE = 0.85  # identity.alike from here on: the same recording
# not part of a title's core: versions, edits, features, genres a title is often labelled with
_VERSION = (
    r"\b(?:remix|rmx|edit|mix|extended|original|radio|video|version|vip|rework|bootleg|flip|remaster(?:ed)?|"
    r"unmixed|single|album|live|feat|ft|featuring|with|hardstyle|techno|hardtekk|tekk)\b"
)


def core(title: str) -> str:
    """A title reduced to its core: no brackets, nothing after ' - ', no version words."""
    t = re.sub(r"[\(\[].*?[\)\]]", " ", rules.fold(title)).split(" - ")[0]
    return " ".join(re.findall(r"\w+", re.sub(_VERSION, " ", t)))


class Index:
    """The library's files by core title (not the unreleased songs' files: no other song is linked to one)."""

    def __init__(self, cat: catalog.Catalog) -> None:
        self.by_core: dict[str, list[catalog.Entry]] = {}
        for e in cat.entries:
            if not catalog.unreleased(e.path):
                self.by_core.setdefault(core(e.title), []).append(e)

    def candidates(self, title: str, length: float) -> list[catalog.Entry]:
        """Files with the title's core and a length within 3 s, best first."""
        c = core(title)
        if len(c) < 2 or not length:
            return []
        hits = [e for e in self.by_core.get(c, []) if abs(e.duration - length) <= 3]
        return sorted(hits, key=catalog.Entry.rank, reverse=True)


def link(con: sqlite3.Connection, paths: Paths, key: str, want: Want, e: catalog.Entry, why: str) -> None:
    """The song is file `e` from now on, found by its name and length as a review link (the length tells
    "I Remember" 3:21 from "I Remember (9m54s)")."""
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        con.execute("UPDATE songs SET link = json_array(?, ?, ?), close_match = 0 WHERE key = ?",
                    (e.path.partition("/")[0], e.title, round(e.duration), key))  # fmt: skip
    filing.event(con, paths, "linked", paths.tracks / e.path, song=key, artist=want.artist, title=want.title,
                 reason=f"same recording as {e.path} ({why})")  # fmt: skip


def link_isrc(con: sqlite3.Connection, paths: Paths) -> int:
    """Missing songs whose ISRC a song with a file has: linked to that file, if it is as long and has the core of
    the title (Spotify gives an edit and the album version one ISRC, a compilation even another track's). Returns
    how many."""
    rows = con.execute(
        "SELECT s.*, o.file AS other FROM wanted s JOIN songs o ON o.key != s.key AND o.file IS NOT NULL "
        "AND NOT o.close_match AND upper(replace(o.isrc, '-', '')) = upper(replace(s.isrc, '-', '')) "
        "WHERE s.file IS NULL AND s.link IS NULL AND coalesce(s.isrc, '') != '' ORDER BY s.key, o.file"
    ).fetchall()
    if not rows:
        return 0
    entries = {e.path: e for e in catalog.Catalog.from_db(con).entries}
    linked: set[str] = set()
    for r in rows:
        e = entries.get(r["other"])
        if r["key"] not in linked and e and _fits(r, e):
            link(con, paths, r["key"], Want.of(r), e, f"ISRC {r['isrc']}")
            linked.add(r["key"])
    return len(linked)


def _fits(song: sqlite3.Row, e: catalog.Entry) -> bool:
    """The file can be the song's recording: as long, with the core of its title, of the same version (a live take
    may carry the studio recording's ISRC)."""
    title, versions = song["title"], rules.version_words(song["title"])
    same_name = core(e.title) == core(title) and rules.version_words(e.title) == versions
    return rules.same_length(song["length"], e.duration) and same_name


VERSION_LINKS = "version_links"  # meta: the links to another version are undone (unlink_versions)
WEAK = ("(the release's audio)", "(ISRC ")  # a link's reason when a preview or an ISRC alone made it


def unlink_versions(con: sqlite3.Connection) -> list[str]:
    """Once (meta VERSION_LINKS): the songs a preview or an ISRC alone linked to a file of another version (before
    in_library and link_isrc compared the version words: "Despacito" to "Despacito - Remix") are missing again,
    searched for themselves. Links made by hand or by the same audio stay. Returns their names."""
    from echolot import db

    if db.get_meta(con, VERSION_LINKS):
        return []
    sql = (
        "SELECT s.key, s.artist, s.title, s.link, e.path, e.reason FROM songs s JOIN events e ON e.id = (SELECT "
        "max(x.id) FROM events x WHERE x.song = s.key AND x.action = 'linked') WHERE s.link IS NOT NULL AND NOT "
        "s.close_match"
    )
    gone = []
    for r in con.execute(sql).fetchall():
        folder, title = json.loads(r["link"])[:2]
        made = folder == (r["path"] or "").partition("/")[0] and any(w in (r["reason"] or "") for w in WEAK)
        if made and rules.version_words(title) != rules.version_words(r["title"]):
            gone.append(r)
    with con:
        con.executemany("UPDATE songs SET link = NULL, file = NULL WHERE key = ?", [(r["key"],) for r in gone])
        db.set_meta(con, VERSION_LINKS, "1")
    return [f"{r['artist']} - {r['title']}" for r in gone]


def isrc_key(isrc: str | None) -> str:
    """An ISRC as compared ('' for none): services write it with or without dashes, in either case."""
    return (isrc or "").replace("-", "").upper()


def twins(rows: list[sqlite3.Row]) -> dict[str, str]:
    """{twin's key: the key standing for it} of missing songs (key, isrc, length, tries) sharing an ISRC and
    their length (Spotify lists a release twice): the one searched most, then the first key, stands for them and
    alone is searched and shown; once it has a file, link_isrc links the twins to it."""
    groups: dict[str, list[list[sqlite3.Row]]] = {}
    for r in rows:
        if isrc := isrc_key(r["isrc"]):
            near = groups.setdefault(isrc, [])
            if group := next((g for g in near if rules.same_length(g[0]["length"], r["length"])), None):
                group.append(r)
            else:
                near.append([r])
    out = {}
    for group in (g for near in groups.values() for g in near):
        stands = min(group, key=lambda r: (-(r["tries"] or 0), r["key"]))
        out |= {r["key"]: stands["key"] for r in group if r is not stands}
    return out


def in_library(con: sqlite3.Connection, paths: Paths, want: Want, index: Index) -> catalog.Entry | None:
    """A library file that is this song by its release's audio (a like title of the same version, and length), or
    None. (A preview does not tell a remix, an instrumental or a live take from the song: their names must.)"""
    if not want.isrc or rules.mix_cut(want.title):
        return None
    versions = rules.version_words(want.title)
    for e in index.candidates(want.title, want.length):
        if rules.version_words(e.title) == versions and want.heard(con, paths.tracks / e.path).verdict == "same":
            return e
    return None


def already(paths: Paths, src: Path, title: str, length: float, index: Index) -> catalog.Entry | None:
    """A library file that is the same audio as `src` (a like title and length), or None. Not by fingerprint:
    that takes a remix keeping the vocals for the song."""
    for e in index.candidates(title, length):
        if identity.same_master(src, paths.tracks / e.path) >= identity.SAME_MASTER:
            return e
    return None


SAME_CHECKED = "same_checked"  # meta: {"<file>:<size>|<file>:<size>": same_master}, each pair compared once


def merge_same(con: sqlite3.Connection, paths: Paths) -> list[str]:
    """Library files of different songs that are the same audio (a like title and length, same_master): the
    better is kept, the other's songs are linked to it and the other retired. Close matches, DJ-mix cuts and
    unreleased songs' files (there is no other copy) are left alone."""
    from echolot import db

    checked = json.loads(db.get_meta(con, SAME_CHECKED, "{}"))
    entries = {e.path: e for e in catalog.Catalog.from_db(con).entries}
    sizes = dict(con.execute("SELECT path, size FROM files").fetchall())
    owners: dict[str, list[sqlite3.Row]] = {}
    for r in con.execute("SELECT * FROM songs WHERE file IS NOT NULL ORDER BY key"):
        owners.setdefault(r["file"], []).append(r)
    files = {
        p: rows
        for p, rows in owners.items()
        if p in entries
        and not catalog.unreleased(p)
        and not any(r["close_match"] or rules.mix_cut(r["title"]) or r["service"] == catalog.LOCAL for r in rows)
    }
    lost = {r[0] for r in con.execute(f"SELECT song_key FROM availability WHERE state IN {GONE}")}
    done = []
    for a, b in _pairs(files, entries):
        if a not in files or b not in files:
            continue
        pair = f"{a}:{sizes[a]}|{b}:{sizes[b]}"
        if pair not in checked:
            checked[pair] = round(identity.same_master(paths.tracks / a, paths.tracks / b), 4)
        if (share := checked[pair]) < identity.SAME_MASTER:
            continue
        better, worse = sorted((entries[a], entries[b]), key=lambda e: _keep(e, files[e.path], lost), reverse=True)
        path = paths.tracks / worse.path
        if not path.is_file() or path.stat().st_size != sizes[worse.path]:
            continue
        for r in files[worse.path]:
            link(con, paths, r["key"], Want.of(r), better, f"the same audio, {share:.3f}")
        filing.retire(con, paths, worse, f"the same audio as {better.path}")
        files[better.path] += files.pop(worse.path)
        done.append(f"{worse.path} -> {better.path}")
    with con:
        db.set_meta(con, SAME_CHECKED, json.dumps(checked))
    return done


GONE = "('taken_down', 'blocked', 'gone', 'replaced')"  # availability states: the song plays no more as itself


def _keep(e: catalog.Entry, rows: list[sqlite3.Row], lost: set[str]) -> tuple:
    """Which of two files of the same audio is kept: the better one; of equals, the one of a song that still
    plays as itself, then of the latest release (the label's re-release, not the self-release it took down)."""
    return (e.rank(), not all(r["key"] in lost for r in rows), max(r["released"] or "" for r in rows))


def _pairs(files: dict[str, list[sqlite3.Row]], entries: dict[str, catalog.Entry]) -> list[tuple[str, str]]:
    """Pairs of the files whose names or songs share a core title, or a song's artist and title either way
    round (a self-release naming the song as the artist), within 3 s of each other's length."""
    by_core: dict[str, set[str]] = {}
    by_names: dict[frozenset[str], set[str]] = {}
    for p, rows in files.items():
        for t in {entries[p].title, *(r["title"] for r in rows)}:
            if len(c := core(t)) >= 2:
                by_core.setdefault(c, set()).add(p)
        for r in rows:
            if len(a := core(r["artist"])) >= 2 and len(t := core(r["title"])) >= 2 and a != t:
                by_names.setdefault(frozenset((a, t)), set()).add(p)
    near = {
        (a, b)
        for group in [*by_core.values(), *by_names.values()]
        for a in group
        for b in group
        if a < b and abs(entries[a].duration - entries[b].duration) <= 3
    }
    return sorted(near)


# ---------------------------------------------------------------- another edit of a library song (YouTube)

SAME_EDIT = 0.9  # identity.alike from here on: the same recording for sure, whatever the lengths (linked)
EDIT_REASON = "probably the same recording as {path} in another edit (audio {share:.2f})"
EDIT_RE = re.compile(r"probably the same recording as (?P<path>.+) in another edit \(audio [\d.]+\)")


Named = dict[str, list[tuple[str, set[str], catalog.Entry]]]  # title key -> (song key, artist keys, its file)


def named(con: sqlite3.Connection, cat: catalog.Catalog, titles: set[str] | None = None) -> Named:
    """The songs with a library file (not unreleased ones) by their title's key (one of `titles`), for
    other_edits: built once for many songs (merge_edits), not a pass over all songs for each."""
    entries = {e.path: e for e in cat.entries}
    out: Named = {}
    sql = "SELECT key, artist, artists, title, file FROM songs WHERE file IS NOT NULL AND service != ?"
    for r in con.execute(sql, (catalog.LOCAL,)):
        if titles is not None and rules.title_key(r["title"]) not in titles:
            continue
        if (e := entries.get(r["file"])) is not None:
            keys = {k for a in [r["artist"], *json.loads(r["artists"] or "[]")] for k in rules.artist_keys(a)}
            out.setdefault(rules.title_key(r["title"]), []).append((r["key"], keys, e))
    return out


def other_edits(
    cat: catalog.Catalog, want: Want, seconds: float, own: str = "", songs: Named | None = None
) -> list[catalog.Entry]:
    """Library files named as the song (any of its artists, its title), or of songs so named (a collaboration
    filed under its other artist; `songs`: named), more than 3 s off `seconds`: maybe another edit; not
    `own`."""
    if rules.mix_cut(want.title):
        return []
    found = [e for a in dict.fromkeys([want.artist, *want.artists]) for e in cat.find(a, want.title, 0)]
    if songs is not None:
        ours = {k for a in [want.artist, *want.artists] for k in rules.artist_keys(a)}
        found += [e for key, keys, e in songs.get(rules.title_key(want.title), []) if key != want.key and ours & keys]
    hits = {e.path: e for e in found if e.path != own and abs(e.duration - seconds) > 3}
    return sorted(hits.values(), key=catalog.Entry.rank, reverse=True)


def another_edit(
    paths: Paths, src: Path, want: Want, cat: catalog.Catalog, own: str = "", con: sqlite3.Connection | None = None
) -> tuple[catalog.Entry, float] | None:
    """The library file that sounds most like `src` among the song's other edits (other_edits), with how
    alike they are (identity.alike); None when none is the same recording (ALIKE)."""
    seconds = audio.probe(src)[0]
    best = None
    for e in other_edits(cat, want, seconds, own, named(con, cat) if con is not None else None):
        share = identity.alike(src, paths.tracks / e.path)
        if share >= ALIKE and (best is None or share > best[1]):
            best = (e, share)
    return best


def merge_edits(con: sqlite3.Connection, paths: Paths) -> list[str]:
    """YouTube songs whose own file is another edit of a library file under their names: from SAME_EDIT linked
    to it and their own retired; from ALIKE up for review again. Each pair is compared once (meta
    edits_checked)."""
    from echolot import db
    from echolot.library import review

    checked = json.loads(db.get_meta(con, "edits_checked", "{}"))
    rows = con.execute(
        "SELECT * FROM wanted s WHERE service = 'youtube' AND file IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM songs o WHERE o.file = s.file AND o.service != 'youtube')"
    ).fetchall()
    if not rows:
        return []
    cat = catalog.Catalog.from_db(con)
    entries = {e.path: e for e in cat.entries}
    songs = named(con, cat, {rules.title_key(r["title"]) for r in rows})
    done = []
    for row in rows:
        own = entries.get(row["file"])
        if own is None:
            continue
        want = Want.of(row)
        for e in other_edits(cat, want, own.duration, own.path, songs=songs):
            pair = f"{own.path}|{e.path}"
            if pair not in checked:
                checked[pair] = round(identity.alike(paths.tracks / own.path, paths.tracks / e.path), 3)
            share = checked[pair]
            if share >= SAME_EDIT:
                link(con, paths, row["key"], want, e, f"another edit, audio {share:.2f}")
                others = con.execute(
                    "SELECT 1 FROM songs WHERE file = ? AND key != ?", (own.path, row["key"])
                ).fetchone()
                if not others and (paths.tracks / own.path).is_file():
                    filing.retire(con, paths, own, f"another edit of {e.path}, which the song has now")
                done.append(f"{want.artist} - {want.title} -> {e.path}")
                break
            if share >= ALIKE and review.recheck(con, paths, row["key"], EDIT_REASON.format(path=e.path, share=share)):
                done.append(f"{want.artist} - {want.title}: in review ({share:.2f})")
                break
    with con:
        db.set_meta(con, "edits_checked", json.dumps(checked))
    return done
