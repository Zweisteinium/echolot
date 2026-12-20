"""Unreleased songs and the user's own playlists. Unreleased songs: files that exist nowhere else (a friend's own
music, customs deleted everywhere), uploaded by hand (web/unreleased) into one of the user's own playlists. Each
one is its own song (service local, key local:<12 hex>, the names it was given) and its own file,
tracks/Unreleased/<Artist> - <Title>.<ext> (filing.place_unreleased): kept as uploaded (a WAV or AIFF as FLAC,
hi-res kept), its tags written once (tagging.write_unreleased). From then on Echolot leaves it alone: nothing
searches, upgrades, retags, covers, merges or links another song to it (catalog.LOCAL and catalog.unreleased are
left out wherever those pick songs or files); if its file is gone, Missing says so and nothing looks for it
(UNAVAILABLE).

The user's own playlists (lists of service local, made in the upload dialog, the Library or a song's menu:
web/songmenu) hold unreleased songs and any library song (add_to). An unreleased song stays on one of its owner's
playlists at least, a library song need not.

Before an upload becomes one, the release check (upload.release) asks whether it is released after all; a
released song goes into Echolot · Wished as any released song (web/unreleased)."""

import json
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime

from echolot.library import audio, catalog, filing, identity, recordings, rules, tagging, upload
from echolot.library.filing import Paths
from echolot.library.upload import File

LOCAL = catalog.LOCAL
UNAVAILABLE = "unreleased: there is no other copy"  # (songs.unavailable: nothing better can be had, nothing searches)
LONGEST_NAME = 80  # characters of a list's name
MAX_LISTS = 100  # playlists of their own a user can have


class Refused(ValueError):
    """What the user asked for can't be done (the message says why)."""


NOT_YOURS = "That is not one of your playlists any more."


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def lists(con: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """The user's own playlists (key, title, songs), the oldest first."""
    return con.execute(
        "SELECT s.key, s.title, (SELECT count(*) FROM list_songs ls WHERE ls.list_key = s.key) AS songs "
        "FROM sources s WHERE s.user_id = ? AND s.service = ? ORDER BY s.position, s.added, s.key",
        (user_id, LOCAL),
    ).fetchall()


def owns(con: sqlite3.Connection, user_id: int, key: str) -> bool:
    sql = "SELECT 1 FROM sources WHERE user_id = ? AND key = ? AND service = ?"
    return con.execute(sql, (user_id, key, LOCAL)).fetchone() is not None


def _name(con: sqlite3.Connection, user_id: int, name: str, key: str = "") -> str:
    name = " ".join(name.split())
    if not name:
        raise Refused("A playlist needs a name.")
    if len(name) > LONGEST_NAME:
        raise Refused(f"A playlist's name has at most {LONGEST_NAME} characters.")
    sql = "SELECT 1 FROM sources WHERE user_id = ? AND service = ? AND key != ? AND lower(title) = lower(?)"
    if con.execute(sql, (user_id, LOCAL, key, name)).fetchone():
        raise Refused(f"You have a playlist named {name} already.")
    return name


def _sync(con: sqlite3.Connection) -> None:
    from echolot.jobs import lists as list_jobs

    list_jobs.sync_table(con)


def create(con: sqlite3.Connection, user_id: int, name: str) -> str:
    """A new playlist of the user's own (at most MAX_LISTS); its key."""
    if len(lists(con, user_id)) >= MAX_LISTS:
        raise Refused(f"You have {MAX_LISTS} playlists of your own already. Delete one to make another.")
    name = _name(con, user_id, name)
    key = f"{LOCAL}:list:{secrets.token_hex(6)}"
    position = 2_000_000 + len(lists(con, user_id))  # (after the configured lists and Wished)
    with con:
        con.execute(
            "INSERT INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, added) "
            "VALUES (?, ?, ?, 0, ?, ?, 1, 1, ?, ?)",
            (user_id, key, LOCAL, f"/lists/{key}", name, position, _now()),
        )
    _sync(con)
    with con:  # (no source to fetch it from: listed from the start)
        con.execute("UPDATE lists SET fetched = 1, fetched_at = ? WHERE key = ?", (_now(), key))
    return key


def rename(con: sqlite3.Connection, user_id: int, key: str, name: str) -> None:
    """The list's new name (its playlist follows: playlists.sync_owners)."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    name = _name(con, user_id, name, key)
    with con:
        con.execute("UPDATE sources SET title = ? WHERE user_id = ? AND key = ?", (name, user_id, key))
    _sync(con)


def show_playlist(con: sqlite3.Connection, user_id: int, key: str, on: bool) -> None:
    """The list as a playlist in the music server, or not (its songs stay either way)."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    with con:
        con.execute("UPDATE sources SET playlist = ? WHERE user_id = ? AND key = ?", (int(on), user_id, key))
    _sync(con)


DROP = "delete"  # delete's choice for the songs on no other list: deleted with it


def only_here(con: sqlite3.Connection, user_id: int, key: str) -> list[str]:
    """The unreleased songs of the list on none of the user's other playlists."""
    sql = (
        "SELECT ls.song_key FROM list_songs ls WHERE ls.list_key = ? AND ls.song_key LIKE 'local:%' "
        "AND NOT EXISTS (SELECT 1 FROM list_songs o "
        "JOIN sources s ON s.key = o.list_key AND s.user_id = ? AND s.service = ? "
        "WHERE o.song_key = ls.song_key AND o.list_key != ls.list_key) ORDER BY ls.position"
    )
    return [r[0] for r in con.execute(sql, (key, user_id, LOCAL))]


def delete(con: sqlite3.Connection, paths: Paths, user_id: int, key: str, songs_to: str) -> int:
    """The list and its playlist go. Its songs on no other list of the user's go into the list `songs_to`, or
    (DROP) are deleted with it (delete_song: their files kept KEEP_DAYS in inbox/replaced/). Returns how many
    songs were moved or deleted."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    alone = only_here(con, user_id, key)
    if alone and songs_to != DROP and (songs_to == key or not owns(con, user_id, songs_to)):
        raise Refused("Choose the playlist its songs go into, or delete them with it.")
    for song in alone:
        if songs_to == DROP:
            delete_song(con, paths, user_id, song)
        else:
            add_to(con, user_id, songs_to, song)
    with con:
        con.execute("DELETE FROM sources WHERE user_id = ? AND key = ?", (user_id, key))
    _sync(con)  # (the list's row goes, and with it its songs: list_songs cascades)
    return len(alone)


def _songs_of(con: sqlite3.Connection, key: str) -> list[tuple[str, str | None]]:
    rows = con.execute("SELECT song_key, added FROM list_songs WHERE list_key = ? ORDER BY position", (key,))
    return [(k, added) for k, added in rows]


def in_lists(con: sqlite3.Connection, user_id: int, song: str) -> list[str]:
    """The keys of the user's own playlists the song is on."""
    sql = "SELECT ls.list_key FROM list_songs ls JOIN sources s ON s.key = ls.list_key WHERE ls.song_key = ? "
    return [r[0] for r in con.execute(sql + "AND s.user_id = ? AND s.service = ?", (song, user_id, LOCAL))]


def user_songs(con: sqlite3.Connection, user_id: int) -> list[str]:
    """The keys of the unreleased songs on the user's playlists."""
    sql = "SELECT DISTINCT ls.song_key FROM list_songs ls JOIN sources s ON s.key = ls.list_key "
    where = "WHERE s.user_id = ? AND s.service = ? AND ls.song_key LIKE 'local:%'"
    return [r[0] for r in con.execute(sql + where, (user_id, LOCAL))]


def _added() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


_SEEN = (  # a song in a list's history: seen first, or again, today
    "INSERT INTO list_history (list_key, song_key, first_seen, last_seen) VALUES (?, ?, ?, ?) "
    "ON CONFLICT (list_key, song_key) DO UPDATE SET last_seen = excluded.last_seen"
)


def add_to(con: sqlite3.Connection, user_id: int, key: str, song: str) -> None:
    """The song at the end of the user's playlist `key` (whether the user may have it there: the caller's). An
    unreleased song only for a user who has it on a playlist already: the rules for its last playlist and its
    deletion take its owner as the one whose playlists have it."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    if con.execute("SELECT 1 FROM songs WHERE key = ?", (song,)).fetchone() is None:
        raise Refused("That song is not in the library.")
    if song.startswith(f"{LOCAL}:") and not in_lists(con, user_id, song):  # (its owner's playlists rule it)
        raise Refused("That unreleased song belongs to someone else.")
    if con.execute("SELECT 1 FROM list_songs WHERE list_key = ? AND song_key = ?", (key, song)).fetchone():
        raise Refused("It is on that playlist already.")
    today, last = date.today().isoformat(), "SELECT coalesce(max(position), -1) + 1 FROM list_songs WHERE list_key = ?"
    put = "INSERT INTO list_songs (list_key, position, song_key, added) VALUES (?, ?, ?, ?)"
    with con:  # (at the end: the others stay as they are, a long playlist is not written again)
        con.execute(put, (key, con.execute(last, (key,)).fetchone()[0], song, _added()))
        con.execute(_SEEN, (key, song, today, today))


def move(con: sqlite3.Connection, user_id: int, key: str, song: str, to: str) -> None:
    """The song out of the list `key` into the list `to` (both the user's)."""
    if to == key:
        return
    if to not in in_lists(con, user_id, song):  # (on it already: only out of this one)
        add_to(con, user_id, to, song)
    remove(con, user_id, key, song, moved=True)


def remove(con: sqlite3.Connection, user_id: int, key: str, song: str, moved: bool = False) -> None:
    """A song out of the list (the others keep their order); an unreleased song not out of its last one: it is on
    at least one of its owner's playlists (else move or delete it)."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    if not moved and song.startswith(f"{LOCAL}:") and in_lists(con, user_id, song) == [key]:
        raise Refused("It is on none of your other playlists. Move it into one, or delete the song.")
    _take_out(con, key, song)


def _take_out(con: sqlite3.Connection, key: str, song: str) -> None:
    """The song's row out of the list, the rows after it one up (a long playlist is not written again). Two steps
    through negative positions: the key (list, position) never holds twice."""
    row = con.execute("SELECT position FROM list_songs WHERE list_key = ? AND song_key = ?", (key, song)).fetchone()
    if row is None:
        return
    after = "UPDATE list_songs SET position = -position WHERE list_key = ? AND position > ?"
    with con:
        con.execute("DELETE FROM list_songs WHERE list_key = ? AND position = ?", (key, row[0]))
        con.execute(after, (key, row[0]))
        con.execute("UPDATE list_songs SET position = -position - 1 WHERE list_key = ? AND position < 0", (key,))


def delete_song(con: sqlite3.Connection, paths: Paths, user_id: int, song: str) -> str:
    """The unreleased song (on one of the user's playlists) goes: out of their lists, its file into
    inbox/replaced/<date>/ (kept KEEP_DAYS days, then deleted). Returns its names."""
    row = con.execute("SELECT * FROM songs WHERE key = ? AND service = ?", (song, LOCAL)).fetchone()
    lists_in = in_lists(con, user_id, song)
    if row is None or not lists_in:
        raise Refused("That song is on none of your playlists.")
    stem = row["stem"] or ""
    on_disk = [p for e in audio.AUDIO if stem and (p := paths.tracks / f"{stem}.{e}").is_file()]
    known = {e.path: e for e in catalog.Catalog.from_db(con).entries}
    with filing.LOCK:  # (its file, and one of its name the files table does not know yet)
        for p in on_disk:
            rel = p.relative_to(paths.tracks).as_posix()
            e = known.get(rel) or catalog.Entry(rel, 0, 0, False)
            filing.retire(con, paths, e, f"unreleased song deleted by hand: {row['artist']} – {row['title']}")
    for key in lists_in:
        _take_out(con, key, song)
    with con:
        con.execute("DELETE FROM list_songs WHERE song_key = ?", (song,))
        con.execute("DELETE FROM songs WHERE key = ?", (song,))
    return f"{row['artist']} – {row['title']}"


def _store(con: sqlite3.Connection, key: str, songs: list[tuple[str, str | None]]) -> None:
    today = date.today().isoformat()
    with con:
        con.execute("DELETE FROM list_songs WHERE list_key = ?", (key,))
        con.executemany(
            "INSERT INTO list_songs (list_key, position, song_key, added) VALUES (?, ?, ?, ?)",
            [(key, n, k, added) for n, (k, added) in enumerate(songs)],
        )
        con.executemany(
            "INSERT INTO list_history (list_key, song_key, first_seen, last_seen) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (list_key, song_key) DO UPDATE SET last_seen = excluded.last_seen",
            [(key, k, today, today) for k, _ in songs],
        )


@dataclass(frozen=True)
class Names:
    """What an unreleased song is called, as the user gave it: artist and title (both needed), album (empty: the
    title, as a single's)."""

    artist: str
    title: str
    album: str = ""

    def clean(self) -> "Names":
        return Names(*(" ".join(v.split()) for v in (self.artist, self.title, self.album)))


def _taken(con: sqlite3.Connection, paths: Paths, name: str, but: str = "") -> bool:
    """A file of that name is in tracks/Unreleased/, or an unreleased song (but `but`) has it as its stem (its
    file gone: it is that song's to get back, by replace)."""
    sql = "SELECT 1 FROM songs WHERE service = ? AND stem = ? AND key != ?"
    stem = f"{catalog.UNRELEASED}/{name}"
    return filing.unreleased_taken(paths, name) or con.execute(sql, (LOCAL, stem, but)).fetchone() is not None


def file_name(names: Names) -> str:
    """The file name (without its extension) an unreleased song of these names gets."""
    n = names.clean()
    return filing.unreleased_name(n.artist, n.title)


def taken(con: sqlite3.Connection, paths: Paths, names: Names) -> bool:
    """An unreleased song has these names already (two must differ in their names: "(Custom Edit)")."""
    return _taken(con, paths, file_name(names))


def gone(con: sqlite3.Connection, user_id: int, names: Names) -> list[sqlite3.Row]:
    """The user's unreleased songs with these names whose file is gone (an upload of it replaces it)."""
    n = names.clean()
    stem = f"{catalog.UNRELEASED}/{filing.unreleased_name(n.artist, n.title)}" if n.artist and n.title else ""
    sql = "SELECT * FROM songs WHERE service = ? AND file IS NULL AND stem = ?"
    return [r for r in con.execute(sql, (LOCAL, stem)) if in_lists(con, user_id, r["key"])] if stem else []


def add(
    con: sqlite3.Connection, paths: Paths, f: File, names: Names, key: str, note: str = "", cover: bytes | None = None
) -> tuple[str, str | None]:
    """File an uploaded file as a new unreleased song at the end of the list `key` (the user's: checked by the
    caller): its tags (the names, "Unreleased · <note>", the `cover` if it has none), its file in
    tracks/Unreleased/, its song. Returns a line for the dialog and the song's key (None: not filed)."""
    n = names.clean()
    label = f"{n.artist or '?'} – {n.title or '?'}"
    if not n.artist or not n.title:
        return f"{f.name}: not imported (it needs an artist and a title)", None
    if any(len(v) > LONGEST_FIELD for v in (n.artist, n.title, n.album, note)):
        return f"{f.name}: not imported (names have at most {LONGEST_FIELD} characters each)", None
    if f.path is None or not f.path.is_file() or f.error:
        return f"{f.name}: not imported (gone)", None
    name = filing.unreleased_name(n.artist, n.title)
    if _taken(con, paths, name):
        return f"{label}: not imported ({catalog.UNRELEASED}/{name} is another song's: give it another title)", None
    try:
        tagging.write_unreleased(f.path, n.artist, n.title, n.album, note)
    except Exception as e:  # (a format the tagger can't write: the file keeps its own tags)
        tag_note = f" (tags not written: {e})"
    else:
        tag_note = ""
    if cover:  # (a JPEG, for a file without a picture of its own)
        audio.embed_cover(f.path, cover)
    song = f"{LOCAL}:{secrets.token_hex(6)}"
    info = {"source": "manual", "matched": "by hand", "song": song, "artist": n.artist, "title": n.title}
    try:
        dest = filing.place_unreleased(con, paths, f.path, name, f.tier == "fake", f.source, reason=note, **info)
    except FileExistsError:  # (filed meanwhile)
        return f"{label}: not imported ({catalog.UNRELEASED}/{name} is another song's: give it another title)", None
    stem = dest.relative_to(paths.tracks).as_posix().rsplit(".", 1)[0]
    with con:
        con.execute(
            "INSERT INTO songs (key, service, artist, title, album, length, artists, stem, unavailable) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (song, LOCAL, n.artist, n.title, n.album, float(f.seconds or 0), json.dumps([n.artist]), stem, UNAVAILABLE),
        )
    _store(con, key, [*_songs_of(con, key), (song, _added())])
    return f"{label}: filed as {dest.relative_to(paths.tracks).as_posix()}{tag_note}", song


TWINS = 3  # library files named like an upload whose audio is held against it


@dataclass(frozen=True)
class Twin:
    """A library file an upload sounds like (twins): its path, its quality, the upload's audio against it
    (identity.against, on the preview's scales), what that says (verdict: 'same' the same master and mix,
    'version' the recording in another master, mix or edit, 'resembles' unclear), the unreleased song whose file
    it is (local: its key, else '') and whether the upload is the better copy."""

    path: str
    quality: str
    kbps: int
    fingerprint: float
    waveform: float | None
    verdict: str
    local: str
    better: bool


def _artists(e: catalog.Entry) -> set[str]:
    """An entry's artist keys: its folder's, an unreleased file's by its name ("<Artist> - <Title>")."""
    if catalog.unreleased(e.path):
        return rules.artist_keys(e.path.rpartition("/")[2].partition(" - ")[0])
    return e.akeys


def twins(con: sqlite3.Connection, paths: Paths, f: File, names: Names) -> list[Twin]:
    """The library files (unreleased ones too) the upload may be: named alike (the title's core, or the artist
    at a length within 3 s), the TWINS likeliest held against it by their audio; those it sounds like (a
    fingerprint above identity.OTHER), the likeliest first."""
    n = names.clean()
    if f.error or f.path is None or not (n.artist or n.title):
        return []
    core, artists = recordings.core(n.title), rules.artist_keys(n.artist) if n.artist else set()
    picks = []
    for e in catalog.Catalog.from_db(con).entries:
        named = len(core) >= 2 and recordings.core(e.title) == core
        near = bool(f.seconds) and abs(e.duration - f.seconds) <= 3
        if named or (near and artists & _artists(e)):
            picks.append((not (named and artists & _artists(e)), not near, abs(e.duration - f.seconds), e))
    owners = dict(con.execute("SELECT file, key FROM songs WHERE service = ? AND file IS NOT NULL", (LOCAL,)))
    mine = upload.worth(f.tier, f.kbps, f.source)
    out = []
    for *_, e in sorted(picks, key=lambda p: p[:3])[:TWINS]:
        lib = paths.tracks / e.path
        if not lib.is_file():
            continue
        # the shorter one's pieces held against the longer one (an edit is in its extended mix)
        fp, wave = identity.against(f.path, lib) if e.duration <= f.seconds + 3 else identity.against(lib, f.path)
        if fp is None or fp <= identity.OTHER:
            continue
        verdict = "version" if fp >= identity.SAME else "resembles"
        if verdict == "version" and wave is not None and wave >= identity.WAVE_SAME:
            verdict = "same"
        better = mine > upload.worth(e.quality, e.kbps, e.source)
        out.append(
            Twin(
                e.path,
                e.quality,
                e.kbps,
                round(fp, 2),
                wave and round(wave, 2),
                verdict,
                owners.get(e.path, ""),
                better,
            )
        )
    return sorted(out, key=lambda t: ("same", "version", "resembles").index(t.verdict))


def _note(con: sqlite3.Connection, song: str) -> str:
    """The note an unreleased song's latest file was uploaded with (its event "new")."""
    sql = "SELECT reason FROM events WHERE song = ? AND action = 'new' ORDER BY id DESC"
    row = con.execute(sql, (song,)).fetchone()
    return (row[0] or "") if row else ""


def replace(
    con: sqlite3.Connection, paths: Paths, f: File, user_id: int, song: str, note: str = "", cover: bytes | None = None
) -> tuple[str, str | None]:
    """An uploaded file in place of the file of the unreleased song `song` (on one of the user's lists): a better
    copy (a friend's WAV of the MP3), or the file again after it was gone. It takes what the song has: its names,
    artists, album, year, genre, note (or `note`) and cover (or `cover`); the old file goes into
    inbox/replaced/<date>/ (kept KEEP_DAYS days), back in place if the new one can't be filed. A line for the
    dialog and the song's key (None: not)."""
    row = con.execute("SELECT * FROM songs WHERE key = ? AND service = ?", (song, LOCAL)).fetchone()
    if row is None or not in_lists(con, user_id, song):
        return f"{f.name}: not imported (that unreleased song is gone)", None
    if f.path is None or not f.path.is_file() or f.error:
        return f"{f.name}: not imported (gone)", None
    label = f"{row['artist']} – {row['title']}"
    before = paths.tracks / row["file"] if row["file"] else None
    there = before is not None and before.is_file()
    extras = tagging.unreleased_extras(before) if there and before else {"year": None, "genre": None, "note": ""}
    picture = audio.picture(before) if there and before else None
    artists = json.loads(row["artists"] or "[]") or [row["artist"]]
    note = note or extras["note"] or _note(con, song)
    try:
        tagging.write_unreleased(
            f.path, row["artist"], row["title"], row["album"] or "", note, artists, extras["year"], extras["genre"]
        )
    except Exception as e:  # (a format the tagger can't write: the file keeps its own tags)
        tag_note = f" (tags not written: {e})"
    else:
        tag_note = ""
    if cover or picture:  # (the new picture, else the old file's, into a file without one)
        audio.embed_cover(f.path, cover or picture or b"", replace=bool(cover))
    name = row["stem"].removeprefix(catalog.UNRELEASED + "/")
    info = {"source": "manual", "matched": "by hand", "song": song, "artist": row["artist"], "title": row["title"]}
    with filing.LOCK:
        entries = {e.path: e for e in catalog.Catalog.from_db(con).entries}
        old = entries.get(row["file"] or "")
        retired = (
            filing.retire(con, paths, old, f"replaced by a better copy of {label} uploaded by hand") if old else None
        )
        try:
            dest = filing.place_unreleased(con, paths, f.path, name, f.tier == "fake", f.source, reason=note, **info)
        except Exception as e:  # (taken meanwhile, or the disk said no: the old file goes back)
            if retired and old:
                filing.place_back(con, paths, retired, paths.tracks / old.path)
            return f"{label}: not imported ({catalog.UNRELEASED}/{name}: {e})", None
    with con:
        con.execute("UPDATE songs SET length = ? WHERE key = ?", (float(f.seconds or 0), song))
    was = f" (was {old.path.rpartition('/')[2]})" if old else ""
    return f"{label}: replaced by {dest.relative_to(paths.tracks).as_posix()}{was}{tag_note}", song


def reorder(con: sqlite3.Connection, user_id: int, key: str, order: list[str]) -> None:
    """The user's list `key` in the order `order` (its songs' keys, each once)."""
    if not owns(con, user_id, key):
        raise Refused(NOT_YOURS)
    here = dict(_songs_of(con, key))
    if len(order) != len(set(order)) or set(order) != set(here):
        raise Refused("The playlist changed meanwhile: reload the page.")
    _store(con, key, [(k, here[k]) for k in order])


LONGEST_FIELD = 200  # characters of a name, the album, the genre or the note


@dataclass(frozen=True)
class Edit:
    """What the edit dialog sets of an unreleased song: its artists (each one), title, album, year, genre and
    the note where it is from."""

    artists: tuple[str, ...]
    title: str
    album: str = ""
    year: str = ""
    genre: str = ""
    note: str = ""


def _song(con: sqlite3.Connection, user_id: int, song: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM songs WHERE key = ? AND service = ?", (song, LOCAL)).fetchone()
    if row is None or not in_lists(con, user_id, song):
        raise Refused("That song is on none of your playlists.")
    return row


def details(con: sqlite3.Connection, paths: Paths, user_id: int, song: str) -> dict:
    """What the edit dialog shows of an unreleased song of the user's: its names (as Edit), its lists, its file
    (path, format, length, bitrate, sample rate, bits, channels, size, when it was uploaded) and the file's tags."""
    row = _song(con, user_id, song)
    path = paths.tracks / row["file"] if row["file"] else None
    there = path is not None and path.is_file()
    extras = tagging.unreleased_extras(path) if there else {"year": "", "genre": "", "note": ""}
    artists = tuple(json.loads(row["artists"] or "[]") or [row["artist"]])
    edit = Edit(artists, row["title"], row["album"] or "", extras["year"], extras["genre"], extras["note"])
    info: dict = {}
    if there and path is not None:
        from mutagen import File as Mutagen

        try:
            m = Mutagen(path)
        except Exception:
            m = None
        a = getattr(m, "info", None)
        info = {
            "format": path.suffix.lstrip(".").upper(),
            "seconds": float(getattr(a, "length", 0) or row["length"] or 0),
            "kbps": round((getattr(a, "bitrate", 0) or 0) / 1000),
            "rate": getattr(a, "sample_rate", 0) or 0,
            "bits": getattr(a, "bits_per_sample", 0) or 0,
            "channels": getattr(a, "channels", 0) or 0,
            "bytes": path.stat().st_size,
            "cover": audio.picture(path) is not None,
        }
    first = con.execute(
        "SELECT ts FROM events WHERE song = ? AND action = 'new' ORDER BY id LIMIT 1", (song,)
    ).fetchone()
    return {
        "song": row,
        "edit": edit,
        "lists": in_lists(con, user_id, song),
        "file": row["file"] if there else "",
        "info": info,
        "uploaded": first[0] if first else "",
        "tags": tagging.all_tags(path) if there and path is not None else [],
    }


def edit(
    con: sqlite3.Connection,
    paths: Paths,
    user_id: int,
    song: str,
    e: Edit,
    lists_in: list[str],
    cover: bytes | None = None,
) -> str:
    """Set an unreleased song's names, album, year, genre and note (its file renamed to its new names in
    tracks/Unreleased/, its tags written), its cover (`cover`: a JPEG in place of its picture) and the user's
    lists it is on (`lists_in`: one at least). Returns what was done; Refused says what can't be."""
    row = _song(con, user_id, song)
    artists = [a for a in dict.fromkeys(" ".join(a.split()) for a in e.artists) if a]
    title, album, genre, note = (" ".join(v.split()) for v in (e.title, e.album, e.genre, e.note))
    year = e.year.strip()
    if not artists or not title:
        raise Refused("A song needs an artist and a title.")
    if any(len(v) > LONGEST_FIELD for v in (*artists, title, album, genre, note)):
        raise Refused(f"Names, album, genre and note have at most {LONGEST_FIELD} characters each.")
    if year and not re.fullmatch(r"\d{4}", year):
        raise Refused("The year is four digits, e.g. 2026.")
    wanted = list(dict.fromkeys(lists_in))
    if not wanted:
        raise Refused("Keep it on one of your playlists at least, or delete the song.")
    if any(not owns(con, user_id, k) for k in wanted):
        raise Refused(NOT_YOURS)
    rel = row["file"]
    path = paths.tracks / rel if rel else None
    if path is None or not path.is_file():
        raise Refused("Its file is gone from the library: upload it again.")
    shown = ", ".join(artists)
    name, old = filing.unreleased_name(shown, title), row["stem"].removeprefix(catalog.UNRELEASED + "/")
    if name != old and _taken(con, paths, name, but=song):
        raise Refused(f"An unreleased song is named {name} already: put what differs into the title.")
    if name != old:  # (first: a name taken meanwhile changes nothing)
        try:
            path = filing.rename_unreleased(con, paths, rel, name, f"names edited by hand: {shown} – {title}")
        except FileExistsError as exc:
            raise Refused(f"An unreleased song is named {name} already: put what differs into the title.") from exc
    tagging.write_unreleased(path, shown, title, album, note, artists, year, genre)
    if cover:
        audio.embed_cover(path, cover, replace=True)
    st, now_rel = path.stat(), path.relative_to(paths.tracks).as_posix()
    with con:
        con.execute("UPDATE files SET size = ?, mtime = ? WHERE path = ?", (st.st_size, int(st.st_mtime), now_rel))
    with con:
        con.execute(
            "UPDATE songs SET artist = ?, title = ?, album = ?, artists = ? WHERE key = ?",
            (shown, title, album, json.dumps(artists), song),
        )
    now = in_lists(con, user_id, song)
    for key in wanted:
        if key not in now:
            _store(con, key, [*_songs_of(con, key), (song, _added())])
    for key in now:
        if key not in wanted:
            _store(con, key, [(k, added) for k, added in _songs_of(con, key) if k != song])
    catalog.match_songs(con)
    return f"{shown} – {title} saved" + (f", its file is now {path.name}" if name != old else "")
