"""A song's lyrics from LRCLIB, only when they are surely its own. Anyone can add an entry there, and one song
may have several (each with its own length), so an entry counts only when
- it names the song: one of the names it credits is one of the song's artists (not just contains one: a
  "Radiohead Tribute Band" is not Radiohead), and the title is the same once both leave out their noise and
  what a release adds (" - Radio Edit", "(feat. X)"), with the same version words and featured artists;
  another version ("Live", "Remix", "Acoustic", "A Cappella") is another song here
- it is as long as the file, within LENGTH (an edit or an extended mix has its own lines and times)
- its synced lines all fall inside the file (lines past its end are another recording's).
Asked by the song's names (artist credit, title, album, the file's length), then by its first artist and the
title without what a release adds, then a search of those, the nearest fitting entry first. Synced lyrics
(LRC) are kept over plain ones; an instrumental entry is an answer too (nothing to write).

A file's lyrics (look_at) are embedded where Navidrome and other players read them (synced ones as LRC lines). A file
with lyrics of its own keeps them. One LRCLIB has none for is asked again after AGAIN (LRCLIB grows); a file changed in
the last QUIET seconds waits (it may be being filed or tagged); one that changes later is looked at again.

A file just filed is looked up right away (arrived, from arrivals.finish), by a thread of its own so filing doesn't
wait: one at a time, each question to LRCLIB given QUICK seconds. One LRCLIB fails on then, and one that waits in
Review (it may be another song), is left to the job (jobs/lyrics)."""

import contextlib
import datetime
import json
import logging
import queue
import re
import sqlite3
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from echolot import db
from echolot.library import audio, catalog, filing, rules
from echolot.services import lrclib
from echolot.settings import options

LENGTH = 2.0  # s: an entry further from the file's length is of another recording (LRCLIB's own tolerance)
LONGEST = 3600  # s: LRCLIB's limit (a longer file is a DJ set: no lyrics of its own)
_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_CREDIT = re.compile(r"\s*[,;/&]\s*|\s+(?:x|feat\.?|ft\.?|featuring|with|vs\.?|and|und|y|e|et)\s+", re.I)
_FEAT = re.compile(r"\s*[,;/]\s*|\s+(?:x|feat\.?|ft\.?|featuring|with|vs\.?)\s+", re.I)  # "&" kept: one name
_TOPIC = re.compile(r"\s+-\s+topic$", re.I)  # YouTube's channel of an artist: "Reinier Zonneveld - Topic"
_HEADER = re.compile(r"^(?:writers?\s*(?:\(s\))?|written by|composers?|lyrics by|songwriters?|miscellaneous)\b", re.I)
INSTRUMENTAL = {"instrumental", "inst"}  # a title's words for a version without words
_PLACEHOLDER = re.compile(r"^[\s\[\(]*(?:instrumental|instrumentale?|no lyrics|♪+)[\s\]\)]*$", re.I)
KINDS = ("flac", "mp3", "m4a", "opus", "ogg")  # the files lyrics are embedded in (audio.write_lyrics)
AGAIN = datetime.timedelta(days=30)
QUIET = 600  # s
WRITTEN = ("synced", "plain")  # states of lyrics Echolot wrote
ANSWERS = (*WRITTEN, "instrumental", "none")  # what LRCLIB answered
QUICK = 8  # s: LRCLIB's time for each question about a file just filed (arrived)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lyrics:
    kind: str  # synced, plain or instrumental
    text: str  # LRC lines, plain lines, or '' (instrumental)
    source: str  # "lrclib:<entry id>"


def find(song: Mapping[str, Any], length: float, album: str | None = None) -> Lyrics | None:
    """The song's lyrics for a file of `length` seconds (`song`: a songs row; `album`: its own release's, else
    the list's); None if LRCLIB has none that surely are (fits). Raises LrclibError when LRCLIB fails."""
    if not length or length > LONGEST or rules.mix_cut(song["title"]):  # a DJ set, or a cut from a DJ mix
        return None
    artists = json.loads(song["artists"] or "[]") or [song["artist"]]
    credit, title = ", ".join(artists), song["title"]
    loose = rules.search_title(title)
    tries = [(credit, title, album or song["album"])]
    if (song["artist"], loose) != (credit, title):
        tries.append((song["artist"], loose, None))
    for artist, name, on in tries:
        entry = lrclib.get(artist, name, on, length)
        if entry and fits(song, entry, length) is None and (found := _lyrics(song, entry)):
            return found
    entries = [e for e in lrclib.search(song["artist"], loose) if fits(song, e, length) is None]
    release = rules.title_key(album or song["album"] or "")

    def order(e: Mapping[str, Any]) -> tuple:  # the release's own album first, then synced, then the nearest
        elsewhere = bool(release) and rules.title_key(e.get("albumName") or "") != release
        return elsewhere, not (e.get("syncedLyrics") or "").strip(), abs(float(e["duration"]) - length)

    entries.sort(key=order)
    return next((found for e in entries if (found := _lyrics(song, e))), None)


def fits(song: Mapping[str, Any], entry: Mapping[str, Any], length: float) -> str | None:
    """Why an LRCLIB entry is not the song's lyrics for a file of `length` seconds; None if it is."""
    entry_length = float(entry.get("duration") or 0)
    if not entry_length or abs(entry_length - length) > LENGTH:
        return f"{entry_length:.0f} s long, the file {length:.0f} s"
    artist, name = entry.get("artistName") or "", entry.get("trackName") or ""
    if not credited(song, artist):
        return f"by '{artist}', not by the song's artists"
    if not same_title(song["title"], name):
        return f"'{name}' is not '{song['title']}'"
    stamps = [_seconds(m) for m in _STAMP.finditer(entry.get("syncedLyrics") or "")]
    if stamps and max(stamps) > length + LENGTH:
        return f"its synced lines run to {max(stamps):.0f} s, past the file's end ({length:.0f} s)"
    return None


def credited(song: Mapping[str, Any], credit: str) -> bool:
    """One of the names `credit` lists ("A, B", "A & B", "A feat. B") is one of the song's artists (or its
    English name), whole: "Above" is not "Above & Beyond". A song's name that is several ("A & B" as one
    string) counts when the credit lists all of them."""
    names = [n for n in (song["artist"], *json.loads(song["artists"] or "[]"), dict(song).get("artist_alias")) if n]
    credit = _TOPIC.sub("", credit)
    listed = {rules.artist_key(n) for n in [credit, *_CREDIT.split(credit), *_FEAT.split(credit)]} - {""}
    parts = [{rules.artist_key(p) for p in _CREDIT.split(n)} - {""} for n in names]
    return bool({rules.artist_key(n) for n in names} & listed) or any(len(p) > 1 and p <= listed for p in parts)


def same_title(a: str, b: str) -> bool:
    """The same title once both leave out their noise and what a release adds (" - Radio Edit", "(Single
    Version)", "(feat. X)"), with the same version words and featured artists."""
    versions = (set(rules.words(a).split()) ^ set(rules.words(b).split())) & rules.VERSION_WORDS
    return not versions and rules.title_key(_plain(a)) == rules.title_key(_plain(b)) and rules.same_feat(a, b)


def _plain(title: str) -> str:
    """The title without its segments of plain words only (rules.PLAIN_WORDS, years) and featured artists."""
    head, segs = rules.segments(rules.search_title(title))
    keep = [s for s in segs if not all(w in rules.PLAIN_WORDS or w.isdigit() for w in rules.words(s).split())]
    return " ".join([head, *keep])


def _lyrics(song: Mapping[str, Any], entry: Mapping[str, Any]) -> Lyrics | None:
    """An entry's lyrics; none for a song its title calls an instrumental (an entry "Instrumental" too may have
    the vocal version's words), nor synced lines of only their times."""
    source = f"lrclib:{entry['id']}"
    synced = _tidy(entry.get("syncedLyrics") or "")
    synced = synced if _STAMP.sub("", synced).strip() else ""
    plain = _headless(song, _tidy(entry.get("plainLyrics") or ""))
    silent = entry.get("instrumental") or (_PLACEHOLDER.match(plain) and not synced)
    if silent or INSTRUMENTAL & set(rules.words(song["title"]).split()):
        return Lyrics("instrumental", "", source)
    if synced and _STAMP.search(synced):
        return Lyrics("synced", synced, source)
    return Lyrics("plain", plain, source) if plain else None


def _headless(song: Mapping[str, Any], text: str) -> str:
    """Plain lyrics without a lyrics site's header ("Writer(s): …" or "Miscellaneous" in the first lines, with
    the artist's and the song's name around it) before the first line sung; other lyrics as they are (a song
    may start with its title)."""
    lines = text.split("\n")
    if not any(_HEADER.match(line.strip()) for line in lines[:4]):
        return text
    names = {rules.title_key(song["artist"]), rules.title_key(song["title"]), rules.title_key(song["album"] or "")}
    while lines and (_HEADER.match(lines[0].strip()) or rules.title_key(lines[0]) in names - {""} or not lines[0]):
        lines.pop(0)
    return "\n".join(lines).strip()


def _tidy(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()


def _seconds(m: re.Match) -> float:
    fraction = m.group(3) or "0"
    return int(m.group(1)) * 60 + int(m.group(2)) + int(fraction) / 10 ** len(fraction)


# ---- LRC, for the player's lyrics (web/player.lyrics)
_WORD_STAMP = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_HEAD = re.compile(r"\[(ar|al|ti|au|lr|length|by|offset|re|tool|ve|la|id|#)\s*:(.*)\]", re.I)
_OFFSET = re.compile(r"\s*([+-]?\d{1,7})\s*")
GAP = 5.0  # s without words from which the player shows a line of its own for them


def lines(raw: str) -> tuple[bool, list[tuple[float | None, str]]]:
    """An embedded text as the player shows it: whether its lines have times, and each line with its second (None
    in plain lyrics). Of LRC, a line with several stamps comes at each, [offset:] moves all, heads ([ar:]) and
    stamps of single words go. Lines of one time (a translation) are one, with a line break, as is one without a
    stamp with the line before it. An empty line is a pause of GAP or more. Few stamps among many lines are no
    synced lyrics: LRCLIB and others have some with one at the top."""
    offset, stamped, plain = 0.0, [], []
    for line in _tidy(raw.replace("\ufeff", "")).split("\n"):
        if head := _HEAD.fullmatch(line.strip()):
            if head[1].lower() == "offset" and (by := _OFFSET.fullmatch(head[2])):
                offset = int(by[1]) / 1000  # (ms, plus: earlier)
            continue
        times, rest = [], line.strip()
        while stamp := _STAMP.match(rest):
            times.append(_seconds(stamp))
            rest = rest[stamp.end() :].lstrip()
        text = " ".join(_STAMP.sub("", _WORD_STAMP.sub("", rest)).split())
        plain.append((bool(times), text))
        if times:
            stamped.append((times, [text] if text else []))
        elif text and stamped:
            stamped[-1][1].append(text)
    with_words = [bool(times) for times, text in plain if text]
    at: dict[float, list[str]] = {}
    for times, texts in stamped:
        for t in times:
            at.setdefault(round(max(t - offset, 0.0), 3), []).extend(texts)
    if sum(1 for texts in at.values() if texts) < 2 or 2 * sum(with_words) < len(with_words):
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(text for _, text in plain)).strip("\n")
        return False, [(None, line) for line in text.split("\n")] if text else []
    return True, _paused(sorted((t, "\n".join(texts)) for t, texts in at.items()))


def _paused(timed: list[tuple[float, str]]) -> list[tuple[float | None, str]]:
    """The lines with only those empty ones that are a pause of GAP or more until the next words."""
    out: list[tuple[float | None, str]] = []
    for n, (t, text) in enumerate(timed):
        words = next((later for later, words in timed[n + 1 :] if words), None)
        if text or (words is not None and words - t >= GAP and (not out or out[-1][1])):
            out.append((t, text))
    return out


# ---------------------------------------------------------------- a file's lyrics


def due(con: sqlite3.Connection, path: str = "") -> list[sqlite3.Row]:
    """The files to look at, the newest first: never looked at, changed since, or without lyrics on LRCLIB (or
    unreadable) a while ago. One song per file (a Spotify one first: its names and album are the release's),
    never one that took the file as a close match (another version: its names would find the wrong lyrics).
    `path`: only that file."""
    again = _again()
    kinds = " OR ".join(f"lower(f.path) LIKE '%.{k}'" for k in KINDS)
    one = " AND f.path = ?" if path else ""
    rows = con.execute(
        "SELECT f.path, f.size, f.mtime, f.duration, s.key, s.service, s.artist, s.artists, s.title, s.album, "
        "s.artist_alias, r.album AS own_album, l.state, l.size AS seen_size, l.mtime AS seen_mtime, "
        "l.song_key AS seen_key, l.checked "
        "FROM files f JOIN songs s ON s.file = f.path LEFT JOIN song_releases r ON r.song_key = s.key "
        "LEFT JOIN lyrics l ON l.path = f.path "
        f"WHERE ({kinds}) AND s.service != ? AND f.duration > 0 AND NOT s.close_match AND f.path NOT LIKE '../%' "
        "AND (l.path IS NULL "
        "OR l.size != f.size OR l.mtime != f.mtime OR (l.state IN ('none', 'unreadable') AND l.checked < ?) "
        f"OR (l.state = 'failed' AND l.checked < ?)){one} ORDER BY f.mtime DESC, s.service != 'spotify', s.key",
        (catalog.LOCAL, again, datetime.date.today().isoformat(), *([path] if path else [])),
    ).fetchall()
    seen: set[str] = set()
    return [r for r in rows if not (r["path"] in seen or seen.add(r["path"]))]


def look_at(tracks: Path, con: sqlite3.Connection, row: sqlite3.Row, arrived: bool = False) -> str:
    """Look at one file; what came of it (synced, plain, instrumental, none, own, kept, failed, or why it
    waits). `arrived`: just filed and tagged (arrived), so not waiting for it to settle; LRCLIB failing on it
    is not noted (the job asks the same day)."""
    path = tracks / row["path"]
    now = _size_mtime(path)
    if now is None:
        return "gone"
    if not arrived and (time.time() - now[1] < QUIET or now != (row["size"], row["mtime"])):
        return "waits"  # being filed or tagged, or changed since the library's last scan (Echolot's lyrics too)
    have = audio.read_lyrics(path)
    if have is None:
        _note(con, row, "unreadable", "", now)  # (not asked again each run; when it changes, or in a while)
        return "unreadable"
    if have:  # its own, or the ones Echolot wrote (a retag changed the file since)
        state = row["state"] if row["state"] in WRITTEN else "own"
        _note(con, row, state, None, now)
        return "kept" if state in WRITTEN else "own"
    if row["state"] in ("instrumental", "none") and row["seen_key"] == row["key"] and row["checked"] >= _again():
        with con:  # a retag of the same song, still without lyrics: LRCLIB answered lately (asked again in AGAIN)
            con.execute("UPDATE lyrics SET size = ?, mtime = ? WHERE path = ?", (*now, row["path"]))
        return "kept"
    try:
        found = find(row, row["duration"], row["own_album"])
    except lrclib.LrclibError:
        if not arrived:
            _note(con, row, "failed", "", now)  # asked again tomorrow (due)
        return "failed"
    if found is None or found.kind == "instrumental":
        _note(con, row, found.kind if found else "none", found.source if found else "", now)
        return found.kind if found else "none"
    with filing.LOCK:  # (filing may have put another file there since: its length was not the one asked for)
        if _size_mtime(path) != now:
            return "waits"
        written = audio.write_lyrics(path, found.text)
        after = _size_mtime(path)
    if not written or after is None:
        _note(con, row, "unreadable", "", now)
        return "unreadable"
    _note(con, row, found.kind, found.source, after)
    return found.kind


_arrivals: queue.Queue[tuple[Path, filing.Paths, str]] = queue.Queue()  # (database, paths, file) for _look_ups
_thread: list[threading.Thread] = []
_starting = threading.Lock()


def arrived(con: sqlite3.Connection, paths: filing.Paths, rel: str) -> None:
    """A file just filed and tagged (`rel`, in the library): its lyrics are looked up beside (_look_ups)."""
    if not options.get(con, options.Files).lyrics:
        return
    database = con.execute("PRAGMA database_list").fetchone()[2]
    if not database:  # (a database in memory: no other connection reaches it)
        return
    _arrivals.put((Path(database), paths, rel))
    with _starting:
        if not (_thread and _thread[0].is_alive()):
            _thread[:] = [threading.Thread(target=_look_ups, name="lyrics-arrived", daemon=True)]
            _thread[0].start()


def _look_ups() -> None:
    """The files that arrived, one at a time; what is left when Echolot stops waits for the job."""
    while True:
        database, paths, rel = _arrivals.get()
        try:
            with contextlib.closing(db.connect(database)) as con:
                outcome = look_up(con, paths, rel)
            log.info("lyrics of %s: %s", rel, outcome)
        except Exception:
            log.exception("lyrics of %s", rel)


def look_up(con: sqlite3.Connection, paths: filing.Paths, rel: str) -> str:
    """The lyrics of a file just filed (look_at), unless it waits in Review; what came of it."""
    row = next(iter(due(con, rel)), None)
    if row is None:
        return "nothing to do"  # no file for lyrics, a close match, or one looked at already
    if rel in in_review(con, paths):
        return "waits in Review"
    with lrclib.quick(QUICK):
        return look_at(paths.tracks, con, row, arrived=True)


def in_review(con: sqlite3.Connection, paths: filing.Paths) -> set[str]:
    from echolot.library import review  # (it files songs, whose lyrics are looked up here)

    return {i.event["path"] for i in review.items(con, paths.music)["filed"]}


def _again() -> str:
    """The day before which a file without lyrics on LRCLIB is asked about again."""
    return (datetime.date.today() - AGAIN).isoformat()


def _size_mtime(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, int(st.st_mtime)


def _note(con: sqlite3.Connection, row: sqlite3.Row, state: str, source: str | None, seen: tuple[int, int]) -> None:
    """Store what came of a file, with the size and mtime it had (`source` None: the one stored stays)."""
    today = datetime.date.today().isoformat()
    with con:
        con.execute(
            "INSERT INTO lyrics (path, song_key, state, source, size, mtime, checked) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (path) DO UPDATE SET song_key = excluded.song_key, state = excluded.state, "
            "source = coalesce(?, lyrics.source), size = excluded.size, mtime = excluded.mtime, "
            "checked = excluded.checked",
            (row["path"], row["key"], state, source or "", *seen, today, source),
        )
