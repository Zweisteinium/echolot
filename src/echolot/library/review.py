"""Review: songs filed on a probable match (rules.identify) or put up again (recheck), as 'Please confirm',
and rejected downloads kept in inbox/review/ (filing.keep), as 'Worth a look'. Both take the same three
answers, applied once UNDO_SECONDS old (until then Revert takes it back):
  Perfect match (ok, accept)    it is the song: a kept download is filed and tagged as the song
  Close match (close)           another version, taken for the song: the file is (or gets) named what it
                                is, 'Artist - Title', and the song linked to it (songs.close_match)
  No match (wrong, discard)     not the song: the file goes, that download is never taken for the song
                                again, and a song that had it is searched again
"""

import datetime
import json
import re
import sqlite3
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import audio, catalog, filing, identity, recording, recordings, rules, tagging
from echolot.library.filing import MUSIC, Want
from echolot.settings import options
from echolot.settings.sources import ConfigError

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

KEPT = MUSIC + "inbox/review/"
DECISIONS = {"filed": ("ok", "close", "wrong"), "kept": ("accept", "close", "discard")}
DEEZER = {"store": "Deezer", "by": "ISRC"}  # (Item.preview: where the release's preview is, what found it)
APPLE = {"store": "Apple Music", "by": "names"}
LABELS = {"ok": "Perfect match", "accept": "Perfect match", "close": "Close match", "wrong": "No match"}
LABELS["discard"] = LABELS["wrong"]
FILED = ("new", "upgrade", "recheck")  # events of files in the library
UNDO_SECONDS = 120


def decision_id(ts: str, path: str) -> str:
    return f"{ts} {path}"


def songs_of(con: sqlite3.Connection, uid: int) -> set[str]:
    """The keys of the songs on a user's followed lists."""
    sql = (
        "SELECT ls.song_key FROM list_songs ls JOIN sources src ON src.key = ls.list_key "
        "WHERE src.user_id = ? AND src.enabled"
    )
    return {r[0] for r in con.execute(sql, (uid,))}


def theirs(con: sqlite3.Connection, uid: int, event_id: int) -> bool:
    """The download is for one of the user's songs."""
    row = con.execute("SELECT song FROM events WHERE id = ?", (event_id,)).fetchone()
    return bool(row and row["song"]) and rules.norm_key(row["song"]) in songs_of(con, uid)


@dataclass
class Item:
    event: sqlite3.Row
    kind: str  # filed (a probable match in the library) or kept (a rejected download)
    file: Path  # Echolot's path of the audio
    length: float  # of the wanted song, 0 = unknown
    decision: str | None  # made but not applied yet
    name: str | None = None  # close: what the file is ('Artist - Title')

    @property
    def id(self) -> str:
        return decision_id(self.event["ts"], self.event["path"])

    @property
    def length_diff(self) -> float | None:
        seconds = self.event["seconds"]
        return seconds - self.length if seconds and self.length else None

    @property
    def artists(self) -> str:
        """All the wanted song's artists (a remixer can be the only difference), else the event's one."""
        return ", ".join(dict.fromkeys(n for n in self.song_artists if n))

    @property
    def song_artists(self) -> list[str]:
        return [self.event["artist"], *json.loads(self.event["song_artists"] or "[]")]

    @cached_property
    def download(self) -> tuple[str, str, bool]:
        """(artist, title, another artist) of the download by its tags; another artist when they name none of
        the song's artists (a video's artist tag is often its channel, its title then 'Artist - Title').
        Without tags, or with the song's own (Echolot tagged an accepted file): the name it came as."""
        e = self.event
        try:
            st = self.file.stat()
        except OSError:  # (taken or purged meanwhile)
            artist, title = "", ""
        else:
            artist, title = _credit(self.file, st.st_mtime_ns, st.st_size)
        if not title or (artist, title) == (e["artist"], e["title"]):
            return "", (e["found"] or e["file_name"] or "–").strip(), False
        credited = artist + (" / " + title.partition(" - ")[0] if " - " in title else "")
        return artist, title, bool(artist) and not names_one(credited, self.song_artists)

    @property
    def performance(self) -> bool:
        """Another performance of the piece: named as the song, but not the release's audio, and none of the
        song's performers named (the artists after the first that its title does not name: a composer's
        piece played by others)."""
        e = self.event
        if self.kind != "kept" or "differs" not in (e["audio"] or "") or (e["reason"] or "").startswith("title '"):
            return False
        performers = [a for a in list(dict.fromkeys(self.song_artists))[1:] if a and not names_one(e["title"], [a])]
        names = " ".join(n for n in (self.download[0], e["found"], e["file_name"], e["peer_path"]) if n)
        return bool(performers) and not names_one(names, performers)

    @property
    def quality(self) -> str:
        """The download's quality tier (catalog.QUALITY), for its chip."""
        e = self.event
        return catalog.Entry(f"-/-.{e['ext'] or ''}", 0, e["kbps"] or 0, bool(e["fake"])).quality

    @property
    def folder(self) -> str:
        """The folder a Soulseek download was in at its peer (often the album: "Total Bootlegs Volume 3")."""
        parts = re.split(r"[/\\]", self.event["peer_path"] or "")
        return parts[-2] if len(parts) > 1 else ""

    @property
    def copy_says(self) -> int:
        """What the comparison with your copy says (compare_open, else the download's own check): 0 the same
        audio, 1 nothing or a likeness, 2 another version (or unlike it)."""
        compared, heard = self.event["compared"] or "", self.event["audio"] or ""
        if compared.startswith(SAME_AUDIO) or "same audio as your copy" in heard:
            return 0
        return 2 if compared.startswith("another version") or (not compared and rules.UNLIKE_COPY in heard) else 1

    @property
    def copy_alike(self) -> bool:
        """The comparison with your copy finds the same recording (another master, or the same mix in parts)."""
        return (self.event["compared"] or "").startswith(("same recording", "same mix"))

    @property
    def heard_release(self) -> str:
        """What the release's preview said of the download's audio (without what your copy said)."""
        return " · ".join(x for x in (self.event["audio"] or "").split(" · ") if x and "your copy" not in x)

    @property
    def heard_copy(self) -> str:
        """How alike the download is to your copy by its check at download ("61 % alike"), '' without one."""
        m = re.search(rf"{rules.UNLIKE_COPY} \((\d\.\d+)\)", self.event["audio"] or "")
        return f"{round(float(m[1]) * 100)} % alike" if m else ""

    @cached_property
    def judged(self) -> tuple[str | None, str]:
        return judged(self.event, self.length)

    @property
    def version(self) -> str:
        """What makes the download another version of the song by its names ("Chuckie remix"), '' if nothing."""
        e = self.event
        return next((v for n in (e["found"], e["file_name"]) if n and (v := rules.version_named(e["title"], n))), "")

    @property
    def length_off(self) -> bool:
        """The download is another length than the song (as it is listed now: a video's length can change)."""
        seconds = self.event["seconds"]
        return bool(seconds and self.length) and not rules.same_length(seconds, self.length)

    @property
    def preview_says(self) -> int:
        """What the release's preview says (identity.check, e.audio): 0 its audio (or its ISRC tag), 1 unclear or
        not heard, 2 other audio."""
        audio_ = self.event["audio"] or ""
        return 0 if "of the release" in audio_ or audio_.startswith("ISRC") else 2 if "differs" in audio_ else 1

    @property
    def preview(self) -> dict | None:
        """The release's preview the download was held against (identity.check): the Deezer release under the
        song's ISRC (reference), else Apple Music's by its names (apple), when it is as long as the song. Its
        page, the store, what found it, and Apple's preview address; None when there is none."""
        e = self.event
        off = abs(e["ref_duration"] - self.length) if self.length and e["ref_duration"] else 0
        if e["ref_id"] and e["ref_heard"] and off <= identity.REF_LENGTH:
            return {"url": f"https://www.deezer.com/track/{e['ref_id']}", "isrc": e["song_isrc"]} | DEEZER
        off = abs(e["apple_duration"] - self.length) if self.length and e["apple_duration"] else 0
        if e["apple_url"] and e["apple_heard"] and off <= identity.REF_LENGTH:
            return {"url": e["apple_url"], "isrc": e["song_isrc"], "clip": e["apple_preview"]} | APPLE
        return None

    @property
    def verdict(self) -> tuple[str, str, str]:
        """(words, style, why) of the download's badge: what its evidence says, strongest first. The same audio
        as your copy, then the release's preview, then the names (a probable match the rules keep for you, a
        reject by its names or length). `why`: the matcher's words for a verdict by names ('' for one by audio,
        whose evidence the card shows beside it)."""
        e, (match, reason) = self.event, self.judged
        if self.copy_says == 0:
            words = "Same audio as your copy" if self.kind == "kept" else "Same audio as the copy it replaced"
            return words, "ok", ""  # (the evidence line says it: Your copy: same audio)
        if reason.startswith(recording.DIFFERENT):
            return "Sounds different", "bad", reason
        if rules.OTHER_VERSION in reason:  # its names: a remix, live, instrumental (Settings: other versions)
            return "Another version", "warn", self.version or reason
        if self.copy_alike and self.preview_says != 2:  # (the evidence line says how: another master, 12 s shorter)
            return "Same recording", "ok", ""
        if e["action"] == "mismatch" and self.length_off:  # (before the preview: its 30 s are in an extended mix too)
            return "Another length", "warn", reason or f"{round(e['seconds'] or 0)} s, wanted {round(self.length)} s"
        if self.preview_says == 0:  # (the evidence line has its score)
            return "The release's audio", "ok", ""
        if self.preview_says == 2:
            return "Unlike the release", "bad", ""
        if e["action"] == "confirm":
            soundcloud = (e["song"] or "").startswith("soundcloud:")
            return (
                "Only you can tell",
                "warn",
                "A FLAC for a SoundCloud song" if soundcloud else "A FLAC unlike your copy",
            )
        if e["action"] == "recheck":
            return "Back for a check", "warn", reason.removeprefix("back in review: ")
        if "only you can tell" in (e["audio"] or ""):  # (recording.DOUBT, recording.found)
            return "Only you can tell", "warn", e["audio"]
        if match or (self.kind == "filed" and not reason.startswith("title '")):  # (filed on names judged since)
            return "Very probably the song", "ok", reason or e["audio"] or ""
        return "Names differ", "warn", reason

    @property
    def likelihood(self) -> tuple:
        """Sort key, likeliest first: the comparison with your copy (the same audio first, then the same
        recording, another version last), the audio check (the release's audio, unclear or unchecked, other audio), the artist named, named
        as the song (only another length) before another title, the length within 3 s, how far off, genuine
        lossless, bitrate."""
        e, diff = self.event, abs(self.length_diff) if self.length_diff is not None else 10**6
        copy, heard = (self.copy_says, not self.copy_alike), self.preview_says
        lossless = (e["ext"] or "") in audio.LOSSLESS and not e["fake"]
        named = e["action"] != "wrong-song" or self.judged[0] is not None
        return *copy, heard, self.download[2], not named, diff > 3, diff, not lossless, -(e["kbps"] or 0)

    @property
    def choices(self) -> list[tuple[str, str]]:
        """(decision, label): the three answers of the item's group."""
        return [(d, LABELS[d]) for d in DECISIONS[self.kind]]

    @property
    def label(self) -> str:
        return LABELS.get(self.decision or "", self.decision or "")

    @property
    def close_name(self) -> str:
        """What the download says it is, as 'Artist - Title': the name a close match gets unless edited."""
        if self.name:
            return self.name
        e = self.event
        if e["source"] == "mitschnitt" and e["found"]:  # a recording, by the names Spotify plays it as
            return e["found"]
        found = re.split(r"[/\\]", (e["found"] or e["file_name"] or "").strip())[-1]
        stem, dot, ext = found.rpartition(".")
        if dot and ext.lower() in audio.AUDIO:
            found = stem
        return close_guess(found, self.song_artists) or f"{e['artist']} - {e['title']}"


@lru_cache(maxsize=4096)
def _credit(path: Path, mtime: int, size: int) -> tuple[str, str]:
    """audio.read_credit of a file as it is (its time and size): the page sorts every download by it, and the
    files are on a slow disk."""
    return audio.read_credit(path)


# video decorations in a download's name: "(Official Music Video)", "[4K Upgrade]", "• TopPop", "| JCC 2020";
# not a bracket that names a version ("[Official Remix]")
_VERSION = r"remix|mix|edit|version|live|remake|rework|bootleg|vip|cover|acoustic"
_DECOR = r"official|video|visuali[sz]er|lyrics?|4k|hd|hq"
_VIDEO = [rf"\s*[\(\[](?![^\)\]]*\b(?:{_VERSION})\b)[^\)\]]*\b(?:{_DECOR})\b[^\)\]]*[\)\]]", r"\s+[•|].*$"]


def close_guess(found: str, artists: list[str]) -> str:
    """'Artist - Title' from a download's name: 'Artist - Title' or 'Title - Artist' when a side names one of
    the song's artists, else the song's artist and the whole name."""
    for pat in _VIDEO:
        found = re.sub(pat, "", found, flags=re.I).strip()
    if not found:
        return ""
    head, _, tail = found.rpartition(" - ")
    if " - " in found and names_one(found.partition(" - ")[0], artists):
        return found
    if head and names_one(tail, artists):
        return f"{tail} - {head}"
    return f"{artists[0]} - {found}"


def names_one(text: str, artists: list[str]) -> bool:
    """The text names one of the artists (as a whole name, see rules.artist_words)."""
    names = {w for a in artists if a for w in rules.artist_words(a)}
    return any(f" {w} " in rules.words(text) for w in names)


def local_file(path: str, music_dir: Path) -> Path | None:
    """Echolot's path of an event file: library-relative, or under /music/inbox/review/; None outside them."""
    if path.startswith(KEPT):
        p, base = music_dir / path.removeprefix(MUSIC), music_dir / "inbox" / "review"
    elif not path.startswith("/"):
        p, base = music_dir / "tracks" / path, music_dir / "tracks"
    else:
        return None
    p = p.resolve()
    return p if p.is_relative_to(_resolved(base)) else None


@lru_cache(maxsize=8)
def _resolved(base: Path) -> Path:
    return base.resolve()


# reasons by a download's names (identify), judged again by the rules as they are now (judged)
BY_NAMES = ("title '", "file name '", "'", "probable")


@lru_cache(maxsize=4096)
def _judge(
    artist: str, title: str, tag_title: str, file_name: str, peer_path: str, seconds: float, length: float, tol: float
) -> tuple[str | None, str]:
    folders = [p for p in re.split(r"[\\/]+", peer_path) if p][:-1]
    return rules.identify(artist, title, [artist], tag_title, file_name, folders, seconds, length, tol)


def judged(e: sqlite3.Row, wanted: float) -> tuple[str | None, str]:
    """(match, reason) of a download by its names as the rules judge them now: what they learned since speaks
    for the downloads waiting in Review too. Its artist counts as found, as it was. A reason by the audio, a
    block or the artist stays as it was."""
    reason = e["reason"] or ""
    if not (reason.startswith(BY_NAMES) or (e["action"] == "mismatch" and not reason)):
        return e["matched"], reason
    found, name, tol = e["found"] or "", e["file_name"] or "", 3 if e["source"] == "soulseek" else 6
    names = (found if found != name else "", name, e["peer_path"] or "")
    return _judge(e["artist"] or "", e["title"] or "", *names, float(e["seconds"] or 0), float(wanted or 0), tol)


def settled(e: sqlite3.Row, wanted: float) -> bool:
    """A probable match a search filed that the rules now find exact (a search files those without review),
    and no audio against it: nothing to confirm."""
    match, why = judged(e, wanted)
    exact = match == "exact" or (match == "probable" and rules.CORE_TITLE in why)
    return e["action"] == "new" and exact and "differs" not in (e["audio"] or "")


def near_miss(e: sqlite3.Row, wanted: float, versions: str = "review") -> bool:
    """A rejected download worth a look: the artist matched, the length is not far off, it is not hopeless by
    the rules as they are now (rules.hopeless, with your copy's comparison), and not another version when
    those are rejected (`versions`: options.Review)."""
    if (e["reason"] or "").startswith("artist "):
        return False
    _, why = judged(e, wanted)
    if rules.OTHER_VERSION in why and versions == "reject":
        return False
    artists = [e["artist"], *json.loads(e["song_artists"] or "[]")]
    names = [e["found"], e["file_name"], e["peer_path"]]
    heard, compared = e["audio"] or "", e["compared"] or ""
    unlike = "differs" in heard or rules.UNLIKE_COPY in heard or compared.startswith("another version")
    if rules.hopeless(why, unlike, e["title"] or "", artists, names):
        return False
    return not (e["seconds"] and wanted) or 2 / 3 <= e["seconds"] / wanted <= 1.5


def upgrade(e: sqlite3.Row) -> bool:
    """A kept download that would replace the song's lossy library copy with genuine lossless."""
    lossless = (e["ext"] or "") in audio.LOSSLESS and not e["fake"]
    return lossless and e["song_quality"] not in ("lossless", None)


def items(
    con: sqlite3.Connection, music_dir: Path, uid: int | None = None, key: str | None = None
) -> dict[str, list[Item]]:
    """What to look at: probable matches in the library without an applied decision, and kept downloads of
    songs still missing, or genuine lossless ones of songs the library has lossy (accepting replaces the
    copy; a SoundCloud song's FLAC always waits here: 'confirm'). Newest first; `key`: that song's only."""
    decisions = {r["id"]: r for r in con.execute("SELECT * FROM review_decisions")}
    one, args = (" AND e.song = ?", (KEPT + "%", rules.norm_key(key))) if key else ("", (KEPT + "%",))
    rows = con.execute(
        "SELECT e.*, s.length AS wanted_length, s.file AS song_file, s.artists AS song_artists, "
        f"{db.play_url()} AS song_url, s.album AS song_album, s.isrc AS song_isrc, "
        "rf.deezer_id AS ref_id, rf.duration AS ref_duration, rf.fingerprint IS NOT NULL AS ref_heard, "
        "ar.url AS apple_url, ar.preview AS apple_preview, ar.duration AS apple_duration, "
        "ar.fingerprint IS NOT NULL AS apple_heard, "
        "f.quality AS song_quality, f.kbps AS song_kbps FROM events e LEFT JOIN songs s ON s.key = e.song "
        "LEFT JOIN files f ON f.path = s.file LEFT JOIN refs rf ON rf.isrc = upper(replace(s.isrc, '-', '')) "
        "LEFT JOIN apple_refs ar ON ar.isrc = upper(replace(s.isrc, '-', '')) "
        f"WHERE ((e.action IN {FILED} AND e.matched = 'probable') "
        f"OR (e.action IN ('wrong-song', 'mismatch', 'confirm') AND e.path LIKE ?)){one} ORDER BY e.id DESC",
        args,
    ).fetchall()
    out: dict[str, list[Item]] = {"filed": [], "kept": []}
    theirs = songs_of(con, uid) if uid is not None else None
    versions = options.get(con, options.Review).versions
    for e in rows:
        if theirs is not None and rules.norm_key(e["song"]) not in theirs:
            continue  # another user's song
        kind = "filed" if e["action"] in FILED else "kept"
        d = decisions.get(decision_id(e["ts"], e["path"]))
        if (d and d["applied"]) or (kind == "kept" and e["song_file"] and not upgrade(e)):
            continue  # decided, or the song was found meanwhile
        length = e["wanted_length"] or e["wanted_seconds"] or 0
        if (kind == "kept" and not near_miss(e, length, versions)) or (kind == "filed" and settled(e, length)):
            continue
        file = local_file(e["path"], music_dir)
        if file is None or not file.is_file():
            continue
        out[kind].append(Item(e, kind, file, float(length), d["decision"] if d else None, d["name"] if d else None))
    return out


def waiting(con: sqlite3.Connection, music_dir: Path, key: str | None = None) -> set[str]:
    """The songs with a kept download on the review page (`key`: only that one), by the page's rules (items),
    not by the files in inbox/review (a reject of another artist, or far off in length, is kept but not
    shown). The Missing page's badge and the searches go by it."""
    return {rules.norm_key(i.event["song"]) for i in items(con, music_dir, key=key)["kept"] if i.event["song"]}


def waiting_count(con: sqlite3.Connection, music_dir: Path, uid: int | None = None) -> int:
    """The songs on the review page with a download no decision was made on yet: the navigation's count.
    Grouped as groups() does, without its sorting (likelihood reads the files' tags)."""
    open_ = [(k, i.event) for k, rows in items(con, music_dir, uid).items() for i in rows if not i.decision]
    return len({(k, e["song"] or f"event {e['id']}") for k, e in open_})


TAKE = ("ok", "accept", "close")  # decisions that give the song a file


@dataclass
class Group:
    """One wanted song and its downloads up for review, the likeliest first. Taking one of its kept downloads
    (Perfect or Close match) discards the others when it is applied."""

    items: list[Item]

    @property
    def lead(self) -> Item:
        return self.items[0]

    @property
    def dom_id(self) -> str:
        return "song-" + re.sub(r"\W", "-", self.lead.event["song"] or f"event-{self.lead.event['id']}")

    @property
    def taken(self) -> Item | None:
        return next((i for i in self.items if i.decision in TAKE), None) if self.lead.kind == "kept" else None

    @property
    def undecided(self) -> list[Item]:
        return [i for i in self.items if not i.decision]

    @property
    def tries(self) -> int:
        return max(i.event["tries"] or 0 for i in self.items)


def groups(found: list[Item]) -> list[Group]:
    """The items by wanted song: those whose likeliest download is very probably it first (Item.verdict), each
    in the order of its newest item."""
    by_song: dict[str, list[Item]] = {}
    for i in found:
        by_song.setdefault(i.event["song"] or f"event {i.event['id']}", []).append(i)
    out = [Group(sorted(rows, key=lambda i: i.likelihood)) for rows in by_song.values()]
    return sorted(out, key=lambda g: g.lead.verdict[1] != "ok")  # the likely songs first (stable: newest first)


def partner(con: sqlite3.Connection, e: sqlite3.Row, music_dir: Path) -> Path | None:
    """The other file of the song a review item is compared with: for a kept download the song's library
    file (what accepting it would replace), for a filed upgrade the file it replaced (in replaced/)."""
    if e["path"].startswith(KEPT):
        return local_file(e["song_file"], music_dir) if e["song_file"] else None
    if e["action"] != "upgrade":
        return None
    stem = e["path"].rsplit(".", 1)[0].lower()
    for r in con.execute(
        "SELECT path FROM events WHERE action = 'retired' AND reason LIKE 'replaced by genuine lossless%' "
        "AND id BETWEEN ? AND ?",
        (e["id"] - 4, e["id"] + 4),
    ):
        was = r["path"].removeprefix(MUSIC + "inbox/replaced/").partition("/")[2]  # <date>/<library path>
        if was.rsplit(".", 1)[0].lower() == stem and (p := music_dir / r["path"].removeprefix(MUSIC)).is_file():
            return p
    return None


def compare_open(con: sqlite3.Connection, music_dir: Path, limit: int = 4) -> int:
    """Compare up to `limit` open items with their partner file (identity.compare, about 1 s each) and keep
    the result with the event ('' when there is nothing to compare). Returns how many."""
    todo = [i for rows in items(con, music_dir).values() for i in rows if i.event["compared"] is None][:limit]
    for i in todo:
        other = partner(con, i.event, music_dir)
        hint = identity.compare(i.file, other) if other else ""
        with con:
            con.execute("UPDATE events SET compared = ? WHERE id = ?", (hint, i.event["id"]))
    return len(todo)


SAME_AUDIO = "same audio"  # identity.compare's words for a download that is your copy's audio


def file_same_audio(run: "Run", con: sqlite3.Connection) -> list[str]:
    """Kept downloads that are genuine lossless and, by their comparison (compare_open), the same audio as the
    song's lossy copy and as long: your song in better quality, whatever their names. Filed as the upgrade they
    are, on a probable match (Please confirm), the copy kept 30 days in inbox/replaced (as acquire does at
    download)."""
    from echolot.jobs.acquire import finish

    done = []
    for i in items(con, run.paths.music)["kept"]:
        e = i.event
        if i.decision or not (e["compared"] or "").startswith(SAME_AUDIO) or not e["song_file"] or not upgrade(e):
            continue
        have = con.execute("SELECT duration FROM files WHERE path = ?", (e["song_file"],)).fetchone()
        if have is None or not rules.same_length(e["seconds"], have[0]):  # (an edit fading out early: "60 s shorter")
            continue
        song = con.execute("SELECT * FROM songs WHERE key = ?", (rules.norm_key(e["song"]),)).fetchone()
        if song is None:
            continue
        want, heard = Want.of(song), identity.Evidence("", "the same audio as your copy")
        info = {"match": "probable", "heard": heard, "url": e["url"] or "", "replaces": e["song_file"]}
        name = e["found"] or e["file_name"] or ""
        action, dest = filing.file_into(con, run.paths, i.file, want, e["source"] or "", file_name=name, **info)
        if dest and action in ("new", "upgrade"):
            finish(run, con, dest, want)
            done.append(f"{song['artist']} - {song['title']}: the same audio as your copy, {action}")
    return done


def find_group(con: sqlite3.Connection, music_dir: Path, event_id: int) -> Group | None:
    """The group of a download, from its song's items only."""
    row = con.execute("SELECT song FROM events WHERE id = ?", (event_id,)).fetchone()
    for rows in items(con, music_dir, key=row["song"] if row else None).values():
        for g in groups(rows):
            if any(i.event["id"] == event_id for i in g.items):
                return g
    return None


def discard_all(con: sqlite3.Connection, music_dir: Path, event_id: int) -> Group:
    """No match for every kept download of the song that has no decision yet."""
    g = find_group(con, music_dir, event_id)
    if g is None or g.lead.kind != "kept":
        raise ConfigError("These downloads are no longer up for review.")
    for i in g.undecided:
        decide(con, music_dir, i.event["id"], "discard")
    return g


def find(con: sqlite3.Connection, music_dir: Path, event_id: int) -> Item | None:
    g = find_group(con, music_dir, event_id)
    return next((i for i in g.items if i.event["id"] == event_id), None) if g else None


def confirm_all(con: sqlite3.Connection, music_dir: Path, uid: int | None, user_id: int | None) -> int:
    """Perfect match for every probable match without a decision (Please confirm) of `uid`'s songs (None:
    everyone's), applied as decide's are; how many."""
    todo = [(i.id, i.event["id"], _now(), user_id) for i in items(con, music_dir, uid)["filed"] if not i.decision]
    sql = "INSERT OR IGNORE INTO review_decisions (id, event_id, decision, decided, user_id) VALUES (?, ?, 'ok', ?, ?)"
    with con:
        con.executemany(sql, todo)
    return len(todo)


def split_name(name: str) -> tuple[str, str]:
    artist, _, title = (name or "").partition(" - ")
    return artist.strip(), title.strip()


def decide(
    con: sqlite3.Connection, music_dir: Path, event_id: int, decision: str, name: str = "", user_id: int | None = None
) -> Item:
    """Record a decision (applied when its undo time is over: apply_due) and who made it."""
    g = find_group(con, music_dir, event_id)
    item = next((i for i in g.items if i.event["id"] == event_id), None) if g else None
    if item is None:
        raise ConfigError("This download is no longer up for review.")
    if decision not in dict(item.choices):
        raise ConfigError(f"'{decision}' is not a decision for this download.")
    taken = g.taken
    if decision in TAKE and taken and taken.event["id"] != event_id:
        raise ConfigError("Another download of this song is taken already: revert that one first.")
    if decision == "close":
        name = "{} - {}".format(*close_target(con, music_dir, name, item.event["artist"], item.file))
    given = (item.id, event_id, decision, name if decision == "close" else None, _now(), user_id)
    with con:  # (the library job may have claimed the one before since: then that one is being applied)
        sql = (
            "INSERT INTO review_decisions (id, event_id, decision, name, decided, user_id) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET decision = excluded.decision, name = excluded.name, "
            "decided = excluded.decided, user_id = excluded.user_id WHERE applied IS NULL"
        )
        stored = con.execute(sql, given).rowcount
    if not stored:
        raise ConfigError("This decision is being applied already.")
    return item


def close_target(con: sqlite3.Connection, music_dir: Path, name: str, artist: str, own: Path) -> tuple[str, str]:
    """(artist, title) a close match is filed under: any name, 'Artist - Title' (a title alone takes `artist`,
    the song's). ConfigError without a title, or when another library file has that name (`own`: the file)."""
    artist, title = split_name(name) if " - " in name else (artist, name.strip())
    if not artist or not title:
        raise ConfigError("A close match needs a name for its file.")
    if taken_by := _name_taken(con, music_dir, artist, title, own):
        raise ConfigError(f"“{taken_by}” is already a file in your library: give this one another name.")
    return artist, title


def _name_taken(con: sqlite3.Connection, music_dir: Path, artist: str, title: str, own: Path) -> str:
    """The library file with the name a close match would get ('' if none): filing would append the length,
    and the name is to be the one given."""
    paths = filing.Paths(music_dir)
    folder = filing.artist_dir(paths, catalog.Catalog.from_db(con), artist)
    stem = f"{folder.name} - {rules.file_part(title)}"
    taken = [folder / f"{stem}.{ext}" for ext in audio.AUDIO if (folder / f"{stem}.{ext}").exists()]
    return next((p.name for p in taken if p.resolve() != own.resolve()), "")


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def revert(con: sqlite3.Connection, music_dir: Path, event_id: int) -> Item:
    """Take back a decision that is not applied yet."""
    item = find(con, music_dir, event_id)
    if item is None or not item.decision:
        raise ConfigError("There is no pending decision for this download (or it is applied already).")
    with con:  # (the library job may have claimed it since find: then it is being applied)
        taken_back = con.execute("DELETE FROM review_decisions WHERE id = ? AND applied IS NULL", (item.id,)).rowcount
    if not taken_back:
        raise ConfigError("This decision is being applied already.")
    return item


# ---------------------------------------------------------------- decisions of users who are no admins


OVERRIDE_DAYS = 30  # as long as replaced/ keeps a file (filing.KEEP_DAYS): an override can undo it all


def by_others(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Non-admins' decisions of the last OVERRIDE_DAYS, newest first: for an admin to look at (a song is often
    on several users' lists) and take back (override)."""
    since = (datetime.datetime.now() - datetime.timedelta(days=OVERRIDE_DAYS)).isoformat(timespec="seconds")
    return con.execute(
        "SELECT r.*, u.name AS user, e.artist, e.title, e.song, e.path FROM review_decisions r "
        "JOIN users u ON u.id = r.user_id JOIN events e ON e.id = r.event_id "
        "WHERE r.decided >= ? AND NOT (u.admin OR u.navidrome_admin) ORDER BY r.decided DESC",
        (since,),
    ).fetchall()


def override(con: sqlite3.Connection, paths: filing.Paths, event_id: int, admin: str) -> str:
    """An admin takes back a user's decision: one not applied yet is dropped; a taken download (Perfect or
    Close match) goes back to Please confirm; No match is lifted: the file it retired comes back from
    replaced/ while it is there, else the song is searched again."""
    d = con.execute(
        "SELECT r.*, e.song, e.path, e.found, e.file_name FROM review_decisions r JOIN events e ON e.id = r.event_id "
        "WHERE r.event_id = ? AND r.overridden IS NULL",
        (event_id,),
    ).fetchone()
    if d is None:
        raise ConfigError("No decision to take back for this download (or it was taken back already).")
    key, note = rules.norm_key(d["song"]), f"{admin} {_now()}"
    if d["applied"] is None:
        result = "dropped before it was applied"
        with con:
            sql = "DELETE FROM review_decisions WHERE id = ? AND applied IS NULL"
            if not con.execute(sql, (d["id"],)).rowcount:
                raise ConfigError("This decision is being applied right now: take it back in a minute.")
        return result
    if d["decision"] in TAKE:
        again = bool(key) and recheck(con, paths, key, f"taken by a user, {admin} looks again")
        result = "back in review" if again else "nothing to look at"
    else:
        names = [n for n in (d["found"], d["file_name"]) if n]
        with con:
            con.executemany("DELETE FROM blocked WHERE song_key = ? AND name = ?", [(key, n) for n in names])
        result = _restore(con, paths, d) if d["decision"] == "wrong" else ""
        if not result and key:
            _search_again(con, key, 0)
            result = "searched again"
    with con:
        con.execute("UPDATE review_decisions SET overridden = ? WHERE id = ?", (note, d["id"]))
    return result


def _replaced_file(path: str, paths: filing.Paths) -> Path | None:
    """Echolot's path of a retired file the events name as /music/inbox/replaced/<...> (None for another)."""
    base = paths.inbox("replaced").resolve()
    p = (paths.music / path.removeprefix(MUSIC)).resolve() if path.startswith(MUSIC) else None
    return p if p is not None and p.is_relative_to(base) else None


def _restore(con: sqlite3.Connection, paths: filing.Paths, d: sqlite3.Row) -> str:
    """The library file a No match retired, back at its place ('' if it is no longer in replaced/, or its
    place is taken)."""
    retired = con.execute(
        "SELECT * FROM events WHERE action = 'retired' AND reason = ? AND ts >= ? ORDER BY id DESC",
        (f"no match in review (was {d['path']})", d["decided"]),
    ).fetchone()
    src = _replaced_file(retired["path"], paths) if retired else None
    dest = paths.tracks / d["path"]
    if retired is None or src is None or not src.is_file() or dest.exists():
        return ""
    with filing.LOCK:
        filing.place_back(con, paths, src, dest)
    song = rules.norm_key(d["song"]) or None
    names = con.execute("SELECT artist, title FROM songs WHERE key = ?", (song,)).fetchone() if song else None
    who = {"artist": names[0], "title": names[1]} if names else {}  # (Activity names the song)
    filing.event(con, paths, "restored", dest, song=song, reason="No match taken back by an admin", **who)
    catalog.match_songs(con)
    has = con.execute("SELECT file FROM songs WHERE key = ?", (song,)).fetchone() if song else None
    if names and has and not has[0]:  # No match undid its link: of another length, it is the song's by hand again
        named = catalog.Catalog.from_db(con).find(names[0], names[1])  # (not a close match: named otherwise)
        if any(e.path == d["path"] for e in named) and catalog.link_file(con, song, d["path"]):
            catalog.match_song(con, song)
    return "file back"


# ---------------------------------------------------------------- applying


def apply_due(run: "Run", con: sqlite3.Connection) -> list[str]:
    """Apply the decisions older than UNDO_SECONDS; returns what happened."""
    cutoff = (datetime.datetime.now() - datetime.timedelta(seconds=UNDO_SECONDS)).isoformat(timespec="seconds")
    done = []
    for d in con.execute(
        "SELECT r.id AS decision_id, r.decision, r.name AS close_name, r.decided, e.* FROM review_decisions r "
        "JOIN events e ON e.id = r.event_id "
        "WHERE r.applied IS NULL AND r.decided <= ?",
        (cutoff,),
    ).fetchall():
        # claimed before it is applied: one taken back or changed since the list was read is left alone
        # (revert then finds it gone; a changed one is applied as it is now, by a later run)
        claim = "UPDATE review_decisions SET applied = ? WHERE id = ? AND applied IS NULL AND decided = ?"
        with con:
            claimed = con.execute(claim, (_now(), d["decision_id"], d["decided"])).rowcount
        if not claimed:
            continue
        try:
            result = _apply(run, con, d)
        except Exception as e:  # keep the others going; the result says what went wrong
            result = f"failed: {e}"
        with con:
            con.execute("UPDATE review_decisions SET result = ? WHERE id = ?", (result, d["decision_id"]))
        done.append(f"{LABELS.get(d['decision'], d['decision'])} {d['artist']} - {d['title']}: {result}")
    return done


def _search_again(con: sqlite3.Connection, key: str, tries: int) -> None:
    """The song is due for a search now, loosened (as after 2 failed searches)."""
    with con:
        con.execute(
            "INSERT INTO attempts (song_key, tries, last_try) VALUES (?, ?, 0) ON CONFLICT (song_key) "
            "DO UPDATE SET tries = max(tries, excluded.tries), last_try = 0",
            (key, max(tries, 2)),
        )


def _link(con: sqlite3.Connection, key: str, artist: str, title: str, close: bool, seconds: float = 0) -> None:
    """The song is the library song <artist> - <title> whatever its length; close: another version, linked
    with that version's length (its title can reduce to the song's: catalog.Catalog.song)."""
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        link = json.dumps([artist, title, round(seconds)] if close and seconds else [artist, title])
        con.execute("UPDATE songs SET link = ?, close_match = ? WHERE key = ?", (link, int(close), key))


def search_again(con: sqlite3.Connection, key: str) -> None:
    """Drop the song's link (a close match) and search for the song itself again."""
    _unlink(con, key)
    _search_again(con, key, 0)


def remove_close(con: sqlite3.Connection, paths: filing.Paths, key: str) -> str:
    """Remove the close match a song is covered by: its file goes to inbox/replaced, and the song is searched
    again. ConfigError while another song has that file."""
    song = con.execute("SELECT * FROM songs WHERE key = ? AND close_match AND file IS NOT NULL", (key,)).fetchone()
    if song is None:
        raise ConfigError("That song is not covered by a close match.")
    others = con.execute("SELECT count(*) FROM songs WHERE file = ? AND key != ?", (song["file"], key)).fetchone()[0]
    if others:
        songs = f"{others} other song{'s' if others != 1 else ''}"
        raise ConfigError(f"{song['file']} is also the file of {songs}: it stays.")
    entry = catalog.entry(con, song["file"])
    if entry is not None and (paths.tracks / entry.path).is_file():
        filing.retire(con, paths, entry, "close match removed by hand")
    search_again(con, key)
    return song["file"]


def _unlink(con: sqlite3.Connection, key: str) -> None:
    with con:
        con.execute("UPDATE songs SET link = NULL, close_match = 0 WHERE key = ?", (key,))


def _block(con: sqlite3.Connection, key: str, d: sqlite3.Row) -> None:
    """Never take this download for the song again (its found and file names)."""
    names = [n for n in (d["found"], d["file_name"]) if n]
    if key and names:
        with con:
            con.executemany("INSERT OR IGNORE INTO blocked (song_key, name) VALUES (?, ?)", [(key, n) for n in names])


def _apply(run: "Run", con: sqlite3.Connection, d: sqlite3.Row) -> str:
    paths, key = run.paths, rules.norm_key(d["song"])
    decision = d["decision"]
    if decision == "ok":
        return _confirm(run, con, d)
    if decision == "wrong":
        _block(con, key, d)
        if d["source"] == "mitschnitt" and key.startswith("spotify:"):  # what Spotify plays is another recording
            recording.block(con, key, None, "other", f"No match in Review: {d['found'] or 'the recording'}")
        with filing.LOCK:
            entry = catalog.entry(con, d["path"])
            result = "already gone"
            if entry and _another_songs(con, key, d):
                result = "no longer linked, the file stays: it is another song's"
            elif entry and (paths.tracks / entry.path).is_file():
                filing.retire(con, paths, entry, "no match in review")
                result = "retired"
        if key:
            _unlink(con, key)
            _search_again(con, key, d["tries"] or 0)
        return result
    if decision == "close" and not d["path"].startswith(KEPT):
        return _close_filed(run, con, d, key)
    p = local_file(d["path"], paths.music)
    if p is None or not p.is_file() or not d["path"].startswith(KEPT):
        return "file gone"
    if decision == "discard":
        p.unlink()
        _block(con, key, d)  # the search fallback would keep it again
        return "deleted"
    taken = _close_kept(run, con, d, key, p) if decision == "close" else _accept_kept(run, con, d, key, p)
    if decision == "accept" and d["source"] == "mitschnitt" and key:  # a recording kept as sounding different
        recording.unblock(con, key)  # is the song: what Spotify plays is no other recording
    if gone := _discard_rest(run, con, d, key):
        taken += f"; {gone} other download{'s' if gone != 1 else ''} of the song discarded"
    return taken


def _another_songs(con: sqlite3.Connection, key: str, d: sqlite3.Row) -> bool:
    """Whether a library file is named as another song that has it, and is this song's by its link alone: an answer
    about this song says nothing about that one's file (but an upgrade is this song's download: it took its place)."""
    if d["action"] == "upgrade":
        return False
    path = d["path"]
    cat, has = catalog.Catalog.from_db(con, theirs=True), "SELECT * FROM songs WHERE file = ? OR key = ?"
    named = set()
    for song in con.execute(has, (path, key)):
        if any(e.path == path for e in catalog.copies(cat, {**dict(song), "link": None, "length": 0})):
            named.add(song["key"])
    return bool(key and named) and key not in named


def _confirm(run: "Run", con: sqlite3.Connection, d: sqlite3.Row) -> str:
    """Perfect match for a library file: it stays and gets the song's tags (the uploader's may name another
    song: why it was in review)."""
    p = run.paths.tracks / d["path"]
    if not p.is_file():
        return "file gone"
    with filing.LOCK:  # (the lyrics and covers jobs write the library's files too)
        if (tags := tagging.for_file(con, d["path"], p)) and tagging.differs(p, tags):
            tagging.write(p, tags)
            return "kept, tagged as the song"
    return "kept"


def _accept_kept(run: "Run", con: sqlite3.Connection, d: sqlite3.Row, key: str, p: Path) -> str:
    """File a kept download as the song (Perfect match); one kept as another edit of a library song
    (recordings.EDIT_REASON) links the song to that file instead."""
    paths = run.paths
    want = Want(d["artist"] or "", d["title"] or "", 0, key)
    song = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone() if key else None
    if song:
        want = Want.of(song)
    if key and (m := recordings.EDIT_RE.fullmatch(d["reason"] or "")):  # another edit of a library song
        e = catalog.entry(con, m["path"])
        if e is not None:  # the song is that file: nothing filed twice
            p.unlink()
            recordings.link(con, paths, key, want, e, "confirmed in review: another edit")
            return f"linked {e.path}"
    tag_artists, _ = audio.read_tags(p)
    own = rules.artist_words(want.artist)
    dur, _ = audio.probe(p)
    cat = catalog.Catalog.from_db(con)
    # tagged with another artist whose song the library has: one recording under two names (Spotify lists it
    # twice), so the song is linked to that file
    for other in tag_artists:
        if any(f" {w} " in rules.words(other) for w in own):
            continue
        if hits := cat.find(other, want.title, dur):
            if key:
                catalog.link_file(con, key, hits[0].path)  # (by its length: the library may have two of that name)
            p.unlink()
            credit = {"song": key or None, "artist": want.artist, "title": want.title, "source": d["source"]}
            reason = f"same recording as {hits[0].path} ({other})"
            filing.event(con, paths, "linked", paths.tracks / hits[0].path, matched="review", reason=reason, **credit)
            return f"linked {hits[0].path}"
    # it is the song whatever its length: the song's own lossy copy is replaced, under its name (not a file of
    # another song named alike: no link without a length before it is filed)
    own = song["file"] if song and song["file"] and not song["close_match"] else ""
    origin = {"fake": bool(d["fake"]), "url": d["url"] or "", "replaces": own}
    action, dest = filing.file_into(con, paths, p, want, d["source"] or "", match="review", **origin)
    if dest and action in ("new", "upgrade"):
        from echolot.jobs.acquire import finish

        finish(run, con, dest, want)  # tagged as this song
    if key and dest and action in ("new", "upgrade", "duplicate"):  # this file whatever its length (another edit)
        catalog.link_file(con, key, dest.relative_to(paths.tracks).as_posix())
    return f"{action} {dest.relative_to(paths.tracks) if dest else ''}".strip()


def _discard_rest(run: "Run", con: sqlite3.Connection, d: sqlite3.Row, key: str) -> int:
    """The song took one of its kept downloads: the others without a decision of their own go (No match)."""
    decided = {r[0] for r in con.execute("SELECT event_id FROM review_decisions")}
    rows = con.execute(
        "SELECT * FROM events WHERE song = ? AND id != ? AND action IN ('wrong-song', 'mismatch', 'confirm') AND path LIKE ?",
        (d["song"], d["id"], KEPT + "%"),
    ).fetchall()
    gone = 0
    for e in rows:
        p = local_file(e["path"], run.paths.music)
        if e["id"] not in decided and p is not None and p.is_file():
            p.unlink()
            _block(con, key, e)
            gone += 1
    return gone


def _close_kept(run: "Run", con: sqlite3.Connection, d: sqlite3.Row, key: str, p: Path) -> str:
    """File a kept download under what it is (the decision's name) and link the song to it."""
    from echolot.jobs.acquire import finish

    artist, title = split_name(d["close_name"])
    if key:
        _unlink(con, key)  # filing compares with the song's link: not the old one
    want, origin = Want(artist, title, 0, key), {"fake": bool(d["fake"]), "url": d["url"] or ""}
    action, dest = filing.file_into(con, run.paths, p, want, d["source"] or "", match="close", **origin)
    if key and dest:  # first: the tags are the name given here (tagging reads the link)
        _link(con, key, artist, title, close=True, seconds=audio.probe(dest)[0])
    if dest and action in ("new", "upgrade"):
        song = con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone() if key else None
        finish(run, con, dest, Want.of(song) if song else want)  # the cover of the wanted song
    return f"{action} {dest.relative_to(run.paths.tracks) if dest else ''}".strip()


def _close_filed(run: "Run", con: sqlite3.Connection, d: sqlite3.Row, key: str) -> str:
    """A library file filed under the wanted song's name is another version: rename it to what it is (or,
    if the library has that version already, retire it) and link the song to it."""
    paths = run.paths
    artist, title = split_name(d["close_name"])
    with filing.LOCK:
        cat = catalog.Catalog.from_db(con)
        entry = next((e for e in cat.entries if e.path == d["path"]), None)
        if entry is None or not (paths.tracks / entry.path).is_file():
            return "file gone"
        if _another_songs(con, key, d):  # (it keeps the name of its own song)
            folder = entry.path.partition("/")[0]
            _link(con, key, folder, entry.title, close=True, seconds=entry.duration)
            return f"linked {entry.path}"
        dest = None
        if other := [e for e in cat.find(artist, title, entry.duration) if e.path != entry.path]:
            filing.retire(con, paths, entry, f"close match {artist} - {title} is in the library")
            result = f"linked {other[0].path}"
        else:
            dest = filing.rename(con, paths, entry, artist, title, f"close match for {d['artist']} - {d['title']}")
            result = f"renamed {dest.relative_to(paths.tracks)}"
    if key:
        _link(con, key, artist, title, close=True, seconds=entry.duration)
    with filing.LOCK:
        if dest and (tags := tagging.for_file(con, dest.relative_to(paths.tracks).as_posix(), dest, key)):
            tagging.write(dest, tags)  # the name given, the songs' pages, where it was downloaded
    return result


# ---------------------------------------------------------------- again


# where a library file came from: the event that placed it, else (a review accept names no download) the
# accepted download, else the song's latest
PLACED = "SELECT * FROM events WHERE path = ? AND action IN ('new', 'upgrade') ORDER BY id DESC"
ACCEPTED = (
    "SELECT e.* FROM review_decisions r JOIN events e ON e.id = r.event_id "
    "WHERE e.song = ? AND r.decision = 'accept' AND r.applied IS NOT NULL ORDER BY r.applied DESC"
)
LATEST = "SELECT * FROM events WHERE song = ? AND found IS NOT NULL ORDER BY id DESC"


def recheck(con: sqlite3.Connection, paths: filing.Paths, key: str, reason: str) -> bool:
    """Put a library song up for review again (Please confirm), e.g. one that may be another version. The
    event names the download the file came from, so No match blocks it. False if the song has no file or is
    up for review already."""
    song = con.execute("SELECT * FROM songs WHERE key = ? AND file IS NOT NULL", (key,)).fetchone()
    if song is None or any(i.event["path"] == song["file"] for g in items(con, paths.music).values() for i in g):
        return False
    placed = con.execute(PLACED, (song["file"],)).fetchone()
    origin = placed if placed and placed["found"] else con.execute(ACCEPTED, (key,)).fetchone()
    origin = origin or con.execute(LATEST, (key,)).fetchone()
    info = {k: origin[k] for k in ("source", "found", "file_name")} if origin else {}
    info |= {"song": key, "artist": song["artist"], "title": song["title"], "matched": "probable"}
    filing.event(con, paths, "recheck", paths.tracks / song["file"], reason=f"back in review: {reason}", **info)
    return True
