"""The only code that puts files into the library (<music>/tracks/<Artist>/<Artist> - <Title>.<ext>) or
takes them out, under one lock, keeping the files table current (catalog.scan picks up others' changes):
  - nothing in the library is overwritten: files are linked into place with an exclusive create
  - a download of a song the library has is discarded, unless it is genuine lossless and the copy lossy or
    fake: then it takes over and the old file goes to inbox/replaced/<date>/
  - another song whose file name is taken (same title, other length) gets its length appended
  - artist folders match case- and accent-insensitively: one folder per artist
  - search results must be the requested song (rules.identify); near misses (right artist, 2/3 to 1.5 times
    the length) are kept in inbox/review/<date>/, other rejects deleted
  - replaced/ and review/ are emptied after KEEP_DAYS (purge)
  - an unreleased song's file goes into tracks/Unreleased/ under the names it was given (place_unreleased)
  - every change is an event (events table)
  - a file's own tags are saved as it comes (library/originals), and follow it when it is renamed or retired
"""

import datetime
import filecmp
import glob
import json
import os
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from echolot import locks
from echolot.library import audio, catalog, identity, originals, rules, tagging
from echolot.library.identity import UNKNOWN, Evidence
from echolot.library.rules import artist_key, clean_name, first_artist, identify, mix_cut, norm_key, same_length
from echolot.settings import options

LOCK = locks.Lock("library")  # one filing at a time, of the web server or the worker
KEEP_DAYS = 30
FAKE_RULE = "2026-09-01"  # fakes count from here (rejected_before): a new spectrum rule restarts them
MUSIC = "/music/"  # how events name files outside the library (independent of the mount point)


@dataclass(frozen=True)
class Paths:
    music: Path

    @property
    def tracks(self) -> Path:
        return self.music / "tracks"

    @property
    def playlists(self) -> Path:
        return self.music / "playlists"

    def inbox(self, name: str) -> Path:
        return self.music / "inbox" / name

    def create(self) -> None:
        """The folders Echolot writes, made as its user (Docker makes a mount's folders as root), and an empty
        inbox/.ndignore: Navidrome skips the inbox."""
        for folder in (self.tracks, self.playlists, *(self.inbox(n) for n in INBOXES)):
            folder.mkdir(parents=True, exist_ok=True)
        if not (ignore := self.music / "inbox" / ".ndignore").exists():
            ignore.write_text("")


INBOXES = ("soulseek", "soundcloud", "fallback", "review", "replaced", "upload")  # inbox/<name>


@dataclass
class Want:
    """The song a file is meant to be."""

    artist: str
    title: str
    length: float = 0
    key: str = ""
    artists: list[str] = field(default_factory=list)
    isrc: str = ""  # the recording (Spotify), for the audio check
    alias: str = ""  # the artist's English name (Spotify's, for a name in another script)

    @property
    def aliases(self) -> list[str]:
        """Other names the artist check accepts: the English name and the co-artists ("Kissing Disease - Rausch"
        for para//e/ and Kissing Disease's "Rausch")."""
        return [a for a in [self.alias, *self.artists] if a and a != self.artist]

    def heard(self, con: sqlite3.Connection, path: Path) -> Evidence:
        """What the release's audio says of `path` as this song (identity.check; a DJ-mix cut: a match only)."""
        cut = bool(mix_cut(self.title))
        return identity.check(con, self.isrc, path, cut, self.length, (self.artist, self.title))

    @classmethod
    def of(cls, row: sqlite3.Row) -> "Want":
        cols = row.keys()
        isrc = row["isrc"] if "isrc" in cols else ""
        alias = row["artist_alias"] if "artist_alias" in cols else ""
        artists = json.loads(row["artists"] or "[]")
        return cls(row["artist"], row["title"], row["length"] or 0, row["key"], artists, isrc or "", alias or "")


def event_path(paths: Paths, p: Path) -> str:
    """Library files relative to tracks/, others as /music/<...>."""
    if p.is_relative_to(paths.tracks):
        return p.relative_to(paths.tracks).as_posix()
    if p.is_relative_to(paths.music):
        return MUSIC + p.relative_to(paths.music).as_posix()
    return str(p)


def event(con: sqlite3.Connection, paths: Paths, action: str, p: Path, **info: object) -> None:
    st = p.stat() if p.exists() else None
    dur, kbps = audio.probe(p) if st else (0.0, 0)
    row = {
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
        "action": action,
        "path": event_path(paths, p),
        "ext": p.suffix.lstrip(".").lower(),
        "bytes": st.st_size if st else 0,
        "kbps": kbps,
        "seconds": round(dur),
        **{k: v for k, v in info.items() if v not in (None, "")},
    }
    with con:
        con.execute(f"INSERT INTO events ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


def _place(src: Path, dest: Path) -> None:
    """Move src to dest without ever replacing an existing file (exclusive hard link, then unlink)."""
    audio.guard(src)
    audio.guard(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)  # FileExistsError instead of overwriting
    except FileExistsError:
        raise
    except OSError:  # another filesystem, or one without hard links
        spare = dest.with_name(f".{dest.name}.part")  # (no audio name: scans pass a copy cut off by it)
        try:
            shutil.copy2(src, spare)
            with open(dest, "xb"):  # the name is ours, or FileExistsError
                pass
            spare.replace(dest)
        finally:
            spare.unlink(missing_ok=True)
    os.unlink(src)


def _free_name(folder: Path, name: str, ext: str, length: float, label: str = "") -> Path:
    """First unused '<name>.<ext>' in folder (taken by any extension): else with the label ('(SoundCloud)'),
    else with the length appended."""

    def taken(n: str) -> bool:
        return any((folder / f"{n}.{e}").exists() for e in audio.AUDIO)

    if not taken(name):
        return folder / f"{name}.{ext}"
    if label and not taken(f"{name} ({label})"):
        return folder / f"{name} ({label}).{ext}"
    base = f"{name} ({int(length) // 60}m{int(length) % 60:02d}s)" if length else f"{name} (2)"
    cand, i = base, 2
    while taken(cand):
        cand, i = f"{base} ({i})", i + 1
    return folder / f"{cand}.{ext}"


def _add_file(con: sqlite3.Connection, paths: Paths, p: Path, fake: bool, source: str = "", new: bool = True) -> None:
    """Record a file just placed in the library (files; lossy_sourced with `source` if fake; its own tags, saved
    anew for a `new` one, else kept: renamed, put back)."""
    st = p.stat()
    dur, kbps = audio.probe(p)
    rel = p.relative_to(paths.tracks).as_posix()
    entry = catalog.Entry(rel, dur, kbps, fake, source)
    with con:
        con.execute(
            "INSERT OR REPLACE INTO files (path, size, mtime, duration, kbps, quality, tier) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rel, st.st_size, int(st.st_mtime), dur, kbps, entry.quality, entry.tier),
        )
        if fake:
            con.execute(
                "INSERT OR REPLACE INTO lossy_sourced (stem, source, detected) VALUES (?, ?, ?)",
                (entry.stem, source, datetime.date.today().isoformat()),
            )
        elif entry.ext in audio.LOSSLESS:  # (the mark of a fake that was there before, deleted by hand)
            con.execute("DELETE FROM lossy_sourced WHERE stem = ?", (entry.stem,))
    originals.save(con, rel, p, again=new)  # (a new one: never the tags of a file there before)


NAME_BYTES = 200  # an unreleased file's name before its extension, at most (file systems allow 255 bytes)


def _cut(text: str, size: int) -> str:
    """`text` cut to at most `size` bytes of UTF-8 (whole characters)."""
    data = text.encode()
    return text if len(data) <= size else data[: max(size, 0)].decode("utf-8", "ignore").rstrip()


def unreleased_name(artist: str, title: str) -> str:
    """An unreleased song's file name (without its extension): '<Artist> - <Title>' in tracks/Unreleased/, cut to
    NAME_BYTES (the artist to 80 bytes, the title to the rest)."""
    a = _cut(clean_name(artist), 80)
    return f"{a} - {_cut(clean_name(title), NAME_BYTES - len(a.encode()) - 3)}"


def unreleased_taken(paths: Paths, name: str) -> bool:
    """An unreleased song has that file name already (by any extension)."""
    return any((paths.tracks / catalog.UNRELEASED / f"{name}.{e}").exists() for e in audio.AUDIO)


def place_unreleased(
    con: sqlite3.Connection, paths: Paths, src: Path, name: str, fake: bool, fake_source: str, **info: object
) -> Path:
    """File an unreleased song's file as tracks/Unreleased/<name>.<ext> (library/unreleased), never in place
    of another: FileExistsError when the name is taken. Recorded (files, an event "new") like any filing."""
    dest = paths.tracks / catalog.UNRELEASED / f"{name}{src.suffix.lower()}"
    with LOCK:
        if unreleased_taken(paths, name):
            raise FileExistsError(f"{catalog.UNRELEASED}/{name} is taken")
        _place(src, dest)
        _add_file(con, paths, dest, fake, fake_source)
        event(con, paths, "new", dest, **{"fake": int(fake), **info})
    return dest


def rename_unreleased(con: sqlite3.Connection, paths: Paths, rel: str, name: str, reason: str) -> Path:
    """An unreleased song's file (rel: relative to tracks/) under a new name in tracks/Unreleased/, never in
    place of another: FileExistsError when the name is taken. Its song's stem follows."""
    src = paths.tracks / rel
    dest = src.with_name(f"{name}{src.suffix}")
    old_stem, new_stem = rel.rsplit(".", 1)[0], f"{catalog.UNRELEASED}/{name}"
    with LOCK:
        if unreleased_taken(paths, name):
            raise FileExistsError(f"{catalog.UNRELEASED}/{name} is taken")
        mark = con.execute("SELECT source FROM lossy_sourced WHERE stem = ?", (old_stem,)).fetchone()
        _place(src, dest)
        with con:
            con.execute("DELETE FROM files WHERE path = ?", (rel,))
            con.execute("DELETE FROM lossy_sourced WHERE stem = ?", (old_stem,))
            con.execute("UPDATE songs SET stem = ? WHERE stem = ?", (new_stem, old_stem))
            originals.move(con, rel, dest.relative_to(paths.tracks).as_posix())
        _add_file(con, paths, dest, mark is not None, mark[0] if mark else "", new=False)
        event(con, paths, "renamed", dest, reason=f"{reason} (was {rel})")
    return dest


def place_back(con: sqlite3.Connection, paths: Paths, src: Path, dest: Path) -> None:
    """A retired file back at its library place, fake again if the event that filed it said so."""
    rel = dest.relative_to(paths.tracks).as_posix()
    sql = "SELECT fake FROM events WHERE path = ? AND action IN ('new', 'upgrade') ORDER BY id DESC"
    filed = con.execute(sql, (rel,)).fetchone()
    with LOCK:
        _place(src, dest)
        with con:
            originals.move(con, event_path(paths, src), rel)
        _add_file(con, paths, dest, bool(filed and filed["fake"]), new=False)


def retire(con: sqlite3.Connection, paths: Paths, entry: catalog.Entry, reason: str) -> Path:
    """Take a library file out into inbox/replaced/<date>/ (kept KEEP_DAYS days); never while the lyrics or
    covers job writes it (their copy would put it back)."""
    src = paths.tracks / entry.path
    dest = paths.inbox("replaced") / datetime.date.today().isoformat() / entry.path
    n = 1
    while dest.exists():
        dest = dest.with_name(f"{src.stem} ({n}){src.suffix}")
        n += 1
    with LOCK:
        _place(src, dest)
        with con:
            con.execute("DELETE FROM files WHERE path = ?", (entry.path,))
            con.execute("DELETE FROM lossy_sourced WHERE stem = ?", (entry.stem,))
            con.execute("DELETE FROM lyrics WHERE path = ?", (entry.path,))  # (a new file there has its own)
            originals.move(con, entry.path, event_path(paths, dest))  # (put back, it has them again)
    event(con, paths, "retired", dest, reason=f"{reason} (was {entry.path})", fake=int(entry.fake))
    return dest


def rename(con: sqlite3.Connection, paths: Paths, entry: catalog.Entry, artist: str, title: str, reason: str) -> Path:
    """File a library file under what it is (<Artist>/<Artist> - <Title>), e.g. a close match filed under
    the wanted song's name; the tags follow."""
    src = paths.tracks / entry.path
    with LOCK:
        cat = catalog.Catalog.from_db(con)
        folder = artist_dir(paths, cat, artist)
        stem = f"{folder.name} - {rules.file_part(title)}"
        dest = src
        if (src.parent, src.stem) != (folder, stem):
            dest = _free_name(folder, stem, entry.ext, entry.duration)
            _place(src, dest)
            rel = dest.relative_to(paths.tracks)
            stem = rel.with_suffix("").as_posix()
            mark = con.execute("SELECT source FROM lossy_sourced WHERE stem = ?", (entry.stem,)).fetchone()
            with con:
                con.execute("DELETE FROM files WHERE path = ?", (entry.path,))
                con.execute("DELETE FROM lossy_sourced WHERE stem = ?", (entry.stem,))
                # a SoundCloud song finds its own download by the stem
                con.execute("UPDATE songs SET stem = ? WHERE stem = ?", (stem, entry.stem))
                con.execute("UPDATE lyrics SET path = ? WHERE path = ?", (rel.as_posix(), entry.path))
                originals.move(con, entry.path, rel.as_posix())
            _add_file(con, paths, dest, entry.fake, mark[0] if mark else "", new=False)
        audio.write_tags(dest, artist=artist, title=title)
        event(con, paths, "renamed", dest, artist=artist, title=title, reason=f"{reason} (was {entry.path})")
    return dest


def keep(paths: Paths, src: Path, artist: str, title: str, source: str) -> Path:
    """Move a rejected download to inbox/review/<date>/ (KEEP_DAYS, the review page). A file identical to one
    kept for the song is deleted instead (the returned path is gone)."""
    size = src.stat().st_size
    for other in _kept(paths, artist, title):
        if other.stat().st_size == size and filecmp.cmp(other, src, shallow=False):
            return drop(src)
    folder = paths.inbox("review") / datetime.date.today().isoformat()
    base = f"{rules.file_part(artist)} - {rules.file_part(title)} [{clean_name(source or 'download')}]"
    for n in range(1, 1000):
        dest = folder / (f"{base}{src.suffix.lower()}" if n == 1 else f"{base} ({n}){src.suffix.lower()}")
        if dest.exists():
            continue
        try:
            _place(src, dest)
            return dest
        except FileExistsError:
            continue
    src.unlink(missing_ok=True)
    return src


def _facts(src: Path, dur: float) -> dict[str, int]:
    """A download's length and size for its event, read before it is dropped (event() finds it gone)."""
    return {"seconds": round(dur), "bytes": src.stat().st_size}


def drop(src: Path) -> Path:
    """Delete a rejected download that is no near miss."""
    src.unlink(missing_ok=True)
    return src


def _kept(paths: Paths, artist: str, title: str) -> Iterator[Path]:
    """The song's downloads in inbox/review/, named as keep() names them."""
    return paths.inbox("review").glob(f"*/{glob.escape(f'{rules.file_part(artist)} - {rules.file_part(title)} [')}*")


def in_review(paths: Paths, artist: str, title: str) -> bool:
    """A kept download of this song waits on the review page."""
    return any(_kept(paths, artist, title))


def rejected_before(con: sqlite3.Connection, key: str, fakes: bool = False) -> list[tuple[str | None, int, int]]:
    """(name, seconds, peer bytes) of downloads rejected (or kept to confirm) for the song in the last
    KEEP_DAYS: they would fail again (after that a changed rule gets its chance). Plus bad Soulseek files of
    any song, told by name and exact size (peer bytes; 0 for the others, told by name and length): damaged
    FLACs, and with `fakes` (the FLAC upgrade) fake FLACs, for good."""
    since = (datetime.datetime.now() - datetime.timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    which = "action IN ('wrong-song', 'mismatch', 'confirm')"
    sql = f"SELECT file_name, seconds FROM events WHERE song = ? AND ts >= ? AND {which}"
    out = [(n.strip(), s or 0, 0) for n, s in con.execute(sql, (norm_key(key), since)) if n]
    # damaged: for KEEP_DAYS, for good once it came damaged twice (once may be the transfer's fault)
    bad = "SELECT file_name, peer_bytes FROM events WHERE action = 'damaged' AND peer_bytes > 0 AND file_name > '' "
    bad += "GROUP BY file_name, peer_bytes HAVING count(*) >= 2 OR max(ts) >= ?"
    rows = con.execute(bad, (since,)).fetchall()
    found: list[tuple[str | None, int, int]] = [*out, *((n.strip(), 0, b) for n, b in rows)]
    if fakes:  # a fake FLAC by its exact size alone (None: any name): the same file is shared under other names
        sql = "SELECT DISTINCT peer_bytes FROM events WHERE fake = 1 AND peer_bytes > 0 AND ts >= ?"
        found += [(None, 0, b) for (b,) in con.execute(sql, (FAKE_RULE,))]
    return found


def was_rejected(before: list[tuple[str | None, int, int]], name: str, seconds: float, size: int = 0) -> bool:
    """A search result rejected before: same name and size (a bad file; a fake FLAC by its size alone), else
    same name and, where both are known, length within 2 s."""
    name = name.strip()

    def alike(s: int) -> bool:
        return not s or not seconds or abs(s - seconds) <= 2

    return any((n is None or n == name) and (b == size if b else alike(s)) for n, s, b in before)


def is_blocked(con: sqlite3.Connection, key: str, names: list[str]) -> bool:
    names = [n for n in names if n]
    if not key or not names:
        return False
    sql = f"SELECT 1 FROM blocked WHERE song_key = ? AND name IN ({', '.join('?' * len(names))})"
    return con.execute(sql, (key, *names)).fetchone() is not None


def artist_dir(paths: Paths, cat: catalog.Catalog, artist: str) -> Path:
    """The artist's existing folder (any spelling; the fuller one), else a new one (an artist called Unreleased:
    "Unreleased (artist)", that name is the unreleased songs' folder)."""
    keys = [k for k in (artist_key(artist), artist_key(first_artist(artist))) if k]
    for k in keys:
        if folders := cat.folders.get(k):
            return paths.tracks / max(folders, key=lambda f: folders[f])
    for d in paths.tracks.iterdir():  # a folder without audio (only artist.jpg left); never the unreleased one
        if d.is_dir() and artist_key(d.name) in keys and d.name != catalog.UNRELEASED:
            return d
    name = rules.file_part(artist)
    return paths.tracks / (f"{name} (artist)" if artist_key(name) == artist_key(catalog.UNRELEASED) else name)


def song_link(con: sqlite3.Connection, key: str) -> list[str] | None:
    row = con.execute("SELECT link FROM songs WHERE key = ?", (key,)).fetchone() if key else None
    return json.loads(row[0]) if row and row[0] else None


def file_into(
    con: sqlite3.Connection,
    paths: Paths,
    src: Path,
    want: Want,
    source: str,
    *,
    strict: bool = False,
    file_name: str = "",
    folders: tuple[str, ...] = (),
    probable: bool = True,
    tries: int = 0,
    match: str | None = None,
    fake: bool = False,
    heard: Evidence = UNKNOWN,
    url: str = "",
    confirm: bool = False,
    same_audio: str = "",
    replaces: str = "",
    sure: bool = False,
    trusted: bool = False,
    peer_bytes: int = 0,
    peer: tuple[str, str, int] = ("", "", 0),
    replace: bool = False,
    fake_source: str = "",
) -> tuple[str, Path | None]:
    """Put a download into the library: (action, library path). Actions: 'new', 'upgrade' (replaced a lossy
    or fake copy), 'duplicate' (discarded: the library has it), and with strict 'mismatch' (another version's
    length), 'wrong-song' (tags and names are not the song) or 'confirm' (kept for review).
    strict (search results): identify, with file_name and folders, must find the song. An exact match is
    filed; a probable one filed for review (one by the core title as exact, rules.CORE_TITLE), or with
    probable=False (upgrades, SoundCloud uploader names) kept for review. A reject far off the length or
    hopeless (rules.hopeless) is deleted. `heard` (identity.check): the release's audio makes a probable or
    rejected match exact, other audio keeps even an exact one for review. `confirm`: a genuine lossless
    match is kept for review whatever the names (a SoundCloud song's FLAC: an uploader's names), a lossy or
    fake one deleted. `same_audio` (identity.same_master) with `replaces` (that library file): the same audio
    in another codec, so the names only tell exact (filed) from probable (filed for review); it takes over
    that file. `sure`: same audio from the song's own page, filed as exact whatever the names. `trusted`: the
    artist's own file from the song's page: names reject it only when they name neither the artist nor the
    title (named), a doubt waits in Review even lossy, and a reject is kept. `replace` (an upload by hand): takes over the song's copy whatever the ranks. `url`: the page
    it came from; `fake_source`: what a fake FLAC was made from. Not strict, `file_name` and `heard` say what
    the file is and what its audio says, for Review (with match 'probable')."""
    ext = src.suffix.lower().lstrip(".")
    dur, _ = audio.probe(src)
    key = norm_key(want.key)
    length = 0 if mix_cut(want.title) else float(want.length or 0)
    info: dict[str, object] = {"source": source, "song": key or None, "artist": want.artist, "title": want.title}
    info["url"] = url
    if strict:
        tag_artists, tag_title = audio.read_tags(src)
        info.update(found=tag_title or file_name, file_name=file_name, fake=int(fake), tries=tries, audio=heard.detail)
        info["peer_bytes"] = peer_bytes or None
        info["peer"], info["peer_path"], info["arrived"] = peer[0] or None, peer[1] or None, peer[2] or None
        tol = 3 if source == "soulseek" else 6  # videos have intros
        given = (tag_artists, tag_title, file_name, folders)
        match, why = identify(want.artist, want.title, *given, dur, length, tol, want.aliases)
        if match == "probable" and probable and rules.CORE_TITLE in why:  # reviews confirmed these (rules)
            match = "exact"
        credited = [want.artist, *want.artists, *want.aliases]
        if match == "exact" and tagging.conflict(tag_title, want.title, credited):  # named the song, tagged as another
            match, why = "probable", f"the file's tags name another song: '{tag_title}'"
        if match == "probable" and heard.verdict == "same":
            match = "exact"  # the audio confirms it
        if match is None and heard.verdict == "same" and rules.OTHER_VERSION not in why:  # reviews took all 14
            # the release's audio under other names, not under a remix's: its 30 s can be in the remix too
            match, why = "exact", f"the {heard.detail}, other names: {why}"
        if trusted and match is None and named(want, [*tag_artists, tag_title, file_name, *folders]):
            match, why = "probable", f"the artist's own file, other names: {why}"
        if same_audio:  # other names make it probable, not another song
            info["audio"] = same_audio
            if match != "exact" and sure:
                match, why = "exact", f"the same audio as your copy, from the song's own page; {why or 'other names'}"
            elif match != "exact":
                match, why = "probable", f"the same audio as your copy; {why or 'the names differ'}"
        ok = match == "exact" or (match == "probable" and (probable or confirm or bool(same_audio)))
        if match == "probable" and not probable and not confirm:
            why = f"{why} (not filed: {source} probable matches need a review)"
        if ok and is_blocked(con, key, [tag_title, file_name]):
            ok, why = False, "this download was marked wrong in review"
        if ok and heard.verdict == "other":
            ok, why = False, f"{why}, but the {heard.detail}"
        near = not (dur and length) or 2 / 3 <= dur / length <= 1.5  # else another song: nothing to review
        if not ok:
            names = [tag_title, file_name, *folders]
            unlike = heard.verdict == "other" or rules.UNLIKE_COPY in heard.detail  # (acquire._unlike_copy)
            hopeless = rules.hopeless(why, unlike, want.title, [want.artist, *want.artists], names)
            version = rules.OTHER_VERSION in why and options.get(con, options.Review).versions == "reject"
            lost = (why.startswith("artist ") or not near or hopeless or version) and not trusted
            facts = _facts(src, dur) if lost else {}
            kept = drop(src) if lost else keep(paths, src, want.artist, want.title, source)
            event(con, paths, "wrong-song", kept, reason=why, **facts, **info)
            return "wrong-song", None
        if dur and length and not same_length(dur, length) and not (trusted and near and confirm):
            facts = {} if near or trusted else _facts(src, dur)
            kept = keep(paths, src, want.artist, want.title, source) if near or trusted else drop(src)
            event(con, paths, "mismatch", kept, wanted_seconds=round(length), **facts, **info)
            return "mismatch", None
        info["reason"] = why
        if confirm:
            if (ext not in audio.LOSSLESS or fake) and not trusted:
                event(con, paths, "duplicate", src, **info)  # remembered: rejected_before
                src.unlink(missing_ok=True)
                return "duplicate", None  # no better than the copy the song has
            kept = keep(paths, src, want.artist, want.title, source)
            event(con, paths, "confirm", kept, matched=match, **info)
            return "confirm", None
    else:  # filed as it is: what the file is and what its audio says, for Review (upload.import_files)
        info.update(found=file_name, audio=heard.detail)
    if match:
        info["matched"] = match
    length = dur or length
    genuine = ext in audio.LOSSLESS and not fake
    with LOCK:
        cat = catalog.Catalog.from_db(con)
        given = [e for e in cat.entries if e.path == replaces]
        same = given or cat.song(want.artist, want.title, length, want.artists, song_link(con, key))
        other = False  # (a link may name another version's file: a search's download of another length keeps off it)
        if same and length and not (given or replace or match == "review"):
            same = [e for e in same if same_length(e.duration, dur)] or same[:1]
            other = not same_length(same[0].duration, dur)
        if same:
            best = same[0]
            if other or (not (genuine and not best.genuine) and not replace):
                src.unlink(missing_ok=True)
                event(con, paths, "duplicate", paths.tracks / best.path, **info)
                return "duplicate", paths.tracks / best.path
            # it takes over the existing name; the losers are retired
            losers = list(same) if replace else [e for e in same if not e.genuine]
            best_path = paths.tracks / best.path
            dest = best_path.with_suffix("." + ext)
            if dest.exists() and dest not in [paths.tracks / e.path for e in losers]:
                dest = _free_name(best_path.parent, best_path.stem, ext, length)
            why = "replaced by genuine lossless" if genuine and not replace else "replaced by hand"
            out = None
            for e in losers:
                if paths.tracks / e.path == dest and dest.exists():  # (gone by hand: nothing to retire)
                    out = retire(con, paths, e, why)
            try:
                _place(src, dest)
            except OSError:  # (a full disk) the song keeps the copy it had
                if out:
                    place_back(con, paths, out, dest)
                raise
            for e in losers:
                if paths.tracks / e.path != dest and (paths.tracks / e.path).exists():
                    retire(con, paths, e, why)
            # after the retires: retiring "A - Song.mp3" clears the lossy_sourced mark of "A - Song"
            _add_file(con, paths, dest, fake, fake_source)
            event(con, paths, "upgrade", dest, **{"fake": int(fake), **info})
            return "upgrade", dest
        folder = artist_dir(paths, cat, want.artist)
        label = "SoundCloud" if source == "soundcloud" else ""  # a SoundCloud like next to its Spotify version
        dest = _free_name(folder, f"{folder.name} - {rules.file_part(want.title)}", ext, length, label)
        _place(src, dest)
        _add_file(con, paths, dest, fake, fake_source)
        event(con, paths, "new", dest, **{"fake": int(fake), **info})
        return "new", dest


def named(want: Want, texts: list[str]) -> bool:
    """Whether a file's names mention the song at all: its artist, or half the words of its core title (a typo
    or a remixer's name in front still names it)."""
    seen = " ".join(rules.words(t) for t in texts if t)
    if any(f" {w} " in seen for w in rules.artist_words(want.artist, want.aliases)):
        return True
    core = rules.words(rules.segments(want.title)[0]).split()
    return bool(core) and sum(f" {w} " in seen for w in core) * 2 >= len(core)


def purge(paths: Paths, days: int = KEEP_DAYS) -> list[str]:
    """Delete the days of inbox/replaced/ and inbox/review/ older than `days`."""
    cutoff = datetime.date.today() - datetime.timedelta(days=days)
    gone = []
    for base in (paths.inbox("replaced"), paths.inbox("review")):
        for d in base.iterdir() if base.exists() else []:
            try:
                day = datetime.date.fromisoformat(d.name)
            except ValueError:
                continue
            if day < cutoff and d.is_dir():
                shutil.rmtree(d)
                gone.append(event_path(paths, d))
    return gone
