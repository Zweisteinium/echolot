"""Getting songs: Soulseek (search_new, sweep, upgrade) and the fallback search on YouTube and SoundCloud.
SoundCloud
songs come from SoundCloud itself (jobs/soundcloud): their artist names are too unreliable to file results by."""

import collections
import contextlib
import dataclasses
import json
import logging
import re
import shutil
import sqlite3
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from echolot.library import artists as followed
from echolot.library import audio, catalog, existing, filing, identity, origin, recordings, review, rules, tagging
from echolot.library.arrivals import finish
from echolot.library.filing import Want
from echolot.services import slskd, soulseek, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)

# Looser after every search that found nothing:
# 0-1: as listed, the artist must be in the Soulseek path (rules.prejudge)
# 2-3: title without feat. credits, 'From "Film"' and suffixes, first artist only. desperate: title and artist
# alone too
# 4+: the artist need not be in the path (tags are still checked after the download)
LOOSEN = [(4, {"desperate": True, "strict_artist": False}), (2, {"desperate": True})]
MAX_RESULTS = 5  # downloads tried per song and attempt
SEARCH_SECONDS = 300  # including the wait behind the rate limit
TRANSFER_SECONDS = 45 * 60
SLOW_AFTER = 120  # s of transfer before its speed is judged
POLL_SECONDS = 2
REFILL_SECONDS = 15  # s
ARTIST_BATCH = 50  # followed artists' songs per run of new songs: the lists' never wait long
EDIT_REVIEW = "another edit, in review"
FOUND = {"new", "upgrade", "duplicate", "linked", EDIT_REVIEW}  # linked: the library had it under other names
RULED_OUT = {"duplicate", "wrong-song", "mismatch"}  # by the file's content, not a failed or damaged transfer
# songs being searched by any run: one started beside a run giving way skips them
SEARCHING: set[str] = set()
SEARCHING_LOCK = threading.Lock()


def stage(tries: int) -> int:
    """How far a search is loosened after `tries` misses: 0, 1 or 2 (see LOOSEN)."""
    return sum(tries >= n for n, _ in LOOSEN)


def kind(why: str) -> str:
    for start, name in (
        ("length", "another length"),
        ("artist not", "artist missing"),
        ("neither", "another song"),
        ("the file name lacks", "lacks the version"),
        ("marked wrong", "marked wrong"),
        ("the artist only", "artist in another name"),
        ("title not in", "title missing, no length"),
    ):
        if why.startswith(start):
            return name
    return "another version" if why.endswith(rules.OTHER_VERSION) else why


def level(tries: int) -> tuple[bool, dict[str, bool]]:
    for n, opts in LOOSEN:
        if tries >= n:
            return True, opts
    return False, {}


# a song found nowhere is searched daily, weekly after WEEKLY_AFTER misses
DAILY, WEEKLY, WEEKLY_AFTER = 20 * 3600, int(6.5 * 86400), 7
# a lossy song's FLAC search: (from this many tries, s until the next). A 5th search finds one in 5 % of cases, a 12th in
# 1.5 %, from the 31st on 2 in 2,120 did
UPGRADE_WAITS = ((25, 28 * 86400), (12, 7 * 86400), (4, 3 * 86400), (3, 2 * 86400), (2, 86400), (1, 12 * 3600))


def next_search(tries: int, last: int) -> float:
    return (last or 0) + (DAILY if tries < WEEKLY_AFTER else WEEKLY)


def upgrade_due(tries: int, last: int, now: float) -> bool:
    """Half an hour early, to make that time's run."""
    return not tries or now >= (last or 0) + next(s for n, s in UPGRADE_WAITS if tries >= n) - 1800


# ---- one song


@dataclass
class Outcome:
    action: str
    detail: str = ""
    report: dict | None = None  # {stage, results, fits, rejected: {kind: n}, tried}
    held: "Held | None" = None


class Pace:
    """Spreads a long run's searches evenly over the time Soulseek allows them in (the daemon waits once they are used
    up): else 34 songs went by in two minutes and none in the next two. Shared by all runs."""

    GAP = slskd.SEARCH_LIMIT[1] / slskd.SEARCH_LIMIT[0]  # s

    def __init__(self) -> None:
        self.lock, self.free = threading.Lock(), 0.0  # free: when the next search may start

    def wait(self, run: "Run") -> None:
        with self.lock:
            at = max(self.free, time.monotonic())
            self.free = at + self.GAP
        while (left := at - time.monotonic()) > 0 and not (run.stop.is_set() or run.give_way.is_set()):
            run.stop.wait(min(left, 1))


@dataclass
class Held:
    """A checked download. One whose sound is a little unclear is filed when no better one comes along."""

    prepared: audio.Prepared
    heard: identity.Evidence
    c: soulseek.Candidate
    size: int  # bytes at the peer
    folder: Path


PACE = Pace()
HELD_TRIES = 2  # more results tried while one is held
LONG_RUN = 12  # songs: fewer are searched at once


class Fetcher:
    """Searches and downloads through the daemon, one per job run, shared by its threads."""

    def __init__(self, run: "Run", purpose: str, songs: int = 0) -> None:
        self.run, self.purpose, self.paced = run, purpose, songs >= LONG_RUN
        with contextlib.closing(run.connect()) as con:
            self.opts = options.get(con, options.Soulseek)
            self.keep_hires = options.get(con, options.Files).keep_hires
            # a missing song with only other versions gets one for Review
            self.versions = purpose == "search" and options.get(con, options.Review).versions == "review"
            if self.opts.backend == "slskd":
                self.daemon: soulseek.Daemon | slskd.Slskd = slskd.connect(con, run.vault, self.opts)
                self.local_inbox, self.daemon_inbox = Path(self.opts.slskd_downloads) / "echolot", "echolot"
            else:  # the daemon downloads to <music>/inbox/soulseek/<name>, by its own view of the music folder
                self.daemon = soulseek.Daemon(self.opts.url)
                self.local_inbox = run.paths.inbox("soulseek")
                self.daemon_inbox = self.opts.daemon_music.rstrip("/") + "/inbox/soulseek"

    def local(self, daemon_path: str) -> Path:
        """The daemon's path of a download, as Echolot sees it."""
        if self.opts.backend == "slskd":
            return Path(daemon_path)
        rel = Path(daemon_path).relative_to(self.opts.daemon_music)
        return self.run.paths.music / rel

    def song(self, want: Want, tries: int) -> Outcome:
        """With nothing under the artist's name, once more under the English one (peers name folders either way)."""
        outcome = self._song(want, tries, want.artist)
        if want.alias and outcome.action == "not found" and not (outcome.report or {}).get("fits"):
            again = self._song(want, tries, want.alias)
            if again.action != "not found" or (again.report or {}).get("fits"):
                return again
        return outcome

    def _song(self, want: Want, tries: int, artist_name: str) -> Outcome:
        loosen, opts = level(tries) if self.purpose == "search" else (False, {})
        settings = soulseek.search_settings(desperate=opts.get("desperate", False), flac_only=self.purpose == "upgrade")
        artist, title, length = rules.search_terms(artist_name, want.title, want.length, loosen)
        if self.paced:
            PACE.wait(self.run)
        if self.run.stop.is_set() or (self.paced and self.run.give_way.is_set()):
            raise soulseek.Cancelled
        job = self.daemon.search(artist, title, length, settings)
        held, more = None, HELD_TRIES
        try:
            self.daemon.wait(job, self.run.stop, time.monotonic() + SEARCH_SECONDS)
            found = self.daemon.results(job)
            with contextlib.closing(self.run.connect()) as con:
                blocked = [r[0] for r in con.execute("SELECT name FROM blocked WHERE song_key = ?", (want.key,))]
                before = filing.rejected_before(con, want.key, fakes=self.purpose == "upgrade")
            wanted = 0 if rules.mix_cut(want.title) else want.length
            terms = (wanted, opts.get("strict_artist", True), blocked, loosen)
            judged, rejected = [], collections.Counter()
            versions = []
            for c in found:
                if filing.was_rejected(before, c.name, c.length, c.size):
                    rejected["rejected before"] += 1
                    continue
                verdict, rank, why = rules.prejudge(want.artist, want.title, c.path, c.length, *terms, want.aliases)
                if verdict != rules.REJECT:
                    judged.append((rank, c.rank, c))
                    continue
                rejected[kind(why)] += 1
                if kind(why) in ("another version", "lacks the version"):
                    versions.append((c.rank, c))
            depth = stage(tries) if self.purpose == "search" else 0
            counted = {"results": len(found), "fits": len(judged), "rejected": dict(rejected)}
            report = {"stage": depth, **counted, "tried": []}
            if not judged and not (versions and self.versions):
                return Outcome("not found", f"{len(found)} results, none fits" if found else "no results", report)
            tried, seen = [], set()  # seen: sizes of files ruled out by content (an identical copy is too)
            for _, _, c in sorted(judged, key=lambda j: j[:2])[:MAX_RESULTS]:
                if self.run.stop.is_set() or (held and more == 0):
                    break
                if c.size and c.size in seen:
                    continue
                more -= bool(held)
                outcome = self.attempt(job, c, want, tries, settings, hold=self.purpose == "search")
                if outcome.held:  # filed unless one of the next results is better
                    seen.add(c.size)
                    held = self.better(held, outcome.held)
                    continue
                if outcome.action in ("upgrade", "confirm") or (outcome.action in FOUND and self.purpose == "search"):
                    return outcome
                if outcome.action in RULED_OUT:
                    seen.add(c.size)
                tried.append(f"{c.name}: {outcome.detail or outcome.action}")
                report["tried"].append([c.name, outcome.action, outcome.detail])
            if held:
                outcome = self.file(want, held, tries)
                if outcome.action in FOUND:
                    return outcome
                tried.append(f"{held.c.name}: {outcome.detail or outcome.action}")
                report["tried"].append([held.c.name, outcome.action, outcome.detail])
            if versions and self.versions and not self.run.stop.is_set() and (other := self.version(want, versions)):
                outcome = self.attempt(job, other, want, tries, settings)
                report["version"] = [other.name, outcome.action, outcome.detail]
                tried.append(f"{other.name}: {outcome.detail or outcome.action}")
            return Outcome("not found", f"{len(found)} results; tried " + "; ".join(tried), report)
        finally:
            if held:
                shutil.rmtree(held.folder, ignore_errors=True)
            self.done(job)

    @staticmethod
    def better(old: Held | None, new: Held) -> Held:
        if old is None:
            return new
        best, other = (new, old) if new.heard.share > old.heard.share else (old, new)
        shutil.rmtree(other.folder, ignore_errors=True)
        return best

    def version(self, want: Want, versions: list) -> soulseek.Candidate | None:
        """The other version to download for Review. None while one of the song waits there."""
        with contextlib.closing(self.run.connect()) as con:
            waits = review.waiting(con, self.run.paths.music, want.key)
        return None if waits else min(versions, key=lambda v: v[0])[1]

    def done(self, search_job: str) -> None:
        """slskd needs it deleted, Sockseek forgets by itself"""
        if close := getattr(self.daemon, "close", None):
            close(search_job)

    def attempt(
        self, search_job: str, c: soulseek.Candidate, want: Want, tries: int, settings: dict, hold: bool = False
    ) -> Outcome:
        name = uuid.uuid4().hex[:12]
        local_dir, own_dir = self.local_inbox / name, self.local_inbox / f".{name}"
        held = None
        try:
            job = self.daemon.download(search_job, c, f"{self.daemon_inbox}/{name}", settings)
            t = self.watch(job, want.key)
            if t.state != "done" or not t.path:
                track(self.run, want.key, "searching")
                return Outcome("failed", t.reason)
            track(self.run, want.key, "checking")
            got = self.local(t.path)
            # our own copy (new inode): a late daemon write must reach neither the check nor the library (it
            # damaged files)
            own = own_dir / got.name
            own.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(got, own)
            size = own.stat().st_size
            try:
                prepared = audio.prepare(own, self.keep_hires)
            except audio.Damaged as e:  # filing.rejected_before skips this file from now on
                with contextlib.closing(self.run.connect()) as con:
                    info = {"song": rules.norm_key(want.key), "artist": want.artist, "title": want.title}
                    info |= {"source": "soulseek", "file_name": c.name, "peer_bytes": c.size, "reason": str(e)}
                    info |= {"peer": c.user, "peer_path": c.path, "arrived": size}
                    filing.event(con, self.run.paths, "damaged", own, **info)
                return Outcome("bad file", str(e))
            except audio.Rejected as e:
                return Outcome("bad file", str(e))
            with contextlib.closing(self.run.connect()) as con:
                heard = want.heard(con, prepared.path)
            this = Held(prepared, heard, c, size, own_dir)
            if hold and heard.fit is not None and not heard.doubtful:
                held = this
                return Outcome("held", heard.detail, held=held)
            return self.file(want, this, tries)
        finally:
            shutil.rmtree(local_dir, ignore_errors=True)
            if not held:
                shutil.rmtree(own_dir, ignore_errors=True)

    def file(self, want: Want, got: Held, tries: int) -> Outcome:
        prepared, heard, c, size = got.prepared, got.heard, got.c, got.size
        with contextlib.closing(self.run.connect()) as con:
            confirm = self.purpose == "upgrade" and want.key.startswith("soundcloud:")
            same = same_audio(self.run, con, want, prepared) if self.purpose == "upgrade" else None
            upgrading = self.purpose == "upgrade" and not confirm
            unlike = upgrading and not same and _unlike_copy(self.run, con, want, prepared, heard)
            if unlike:  # names match but the audio differs: you tell
                heard = identity.Evidence(heard.verdict, " · ".join(x for x in (heard.detail, unlike) if x))
            elif upgrading:  # sounds like the copy you have
                heard = dataclasses.replace(heard, fit=None)
            action, dest = filing.file_into(
                con, self.run.paths, prepared.path, want, "soulseek", strict=True,
                file_name=c.name, folders=c.folders, probable=self.purpose == "search",
                tries=tries, fake=prepared.fake, heard=heard, confirm=(confirm and not same) or bool(unlike),
                same_audio=same[1] if same else "", replaces=same[0] if same else "", peer_bytes=c.size,
                peer=(c.user, c.path, size),
            )  # fmt: skip
            if dest and action in ("new", "upgrade"):
                filed(self.run, con, dest, want)
        return Outcome(action, str(dest.relative_to(self.run.paths.tracks)) if dest else "")

    def watch(self, job: str, key: str = "") -> soulseek.Transfer:
        """Given up after stall_minutes without progress (a queued transfer, which Sockseek keeps alive)
        or when too slow to end within TRANSFER_SECONDS."""
        start = last_change = time.monotonic()
        last_bytes, moving = -1, None  # moving: (when, bytes) of the first bytes seen
        while True:
            t = self.daemon.transfer(job)
            if t.state != "running":
                return t
            now = time.monotonic()
            if key:
                track(self.run, key, "downloading", t.done_bytes, t.total_bytes)
            if t.done_bytes != last_bytes:
                last_bytes, last_change = t.done_bytes, now
            if moving is None and t.done_bytes:
                moving = (now, t.done_bytes)
            stalled = now - last_change > self.opts.stall_minutes * 60
            slow = False
            if moving and now - moving[0] >= SLOW_AFTER and t.total_bytes > t.done_bytes:
                speed = max((t.done_bytes - moving[1]) / (now - moving[0]), 1)
                slow = now - start + (t.total_bytes - t.done_bytes) / speed > TRANSFER_SECONDS
            if stalled or slow or now - start > TRANSFER_SECONDS or self.run.stop.is_set():
                self.daemon.cancel(job)
                why = "no progress (queued at the peer)" if stalled else "too slow" if slow else "stopped"
                return soulseek.Transfer("cancelled", None, t.done_bytes, t.total_bytes, why)
            self.run.stop.wait(POLL_SECONDS)


def track(run: "Run", key: str, stage: str | None, done: int = 0, total: int = 0) -> None:
    """stage None: over. Bytes total 0: unknown."""
    if stage is None:
        run.fetching.pop(key, None)
    else:
        run.fetching[key] = {"stage": stage, "done": done, "total": total}


def filed(run: "Run", con: sqlite3.Connection, dest: Path, want: Want) -> None:
    track(run, want.key, "filing")
    finish(run, con, dest, want)


# ---- the jobs


SEARCHED = "s.service IN ('spotify', 'youtube', 'deezer', 'discover')"  # searched songs (SoundCloud's are downloaded)


def _missing(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Searched songs not in the library, lists' first, greyed-out first, one per recording."""
    rows = con.execute(
        "SELECT s.*, coalesce(a.tries, 0) AS tries, coalesce(a.last_try, 0) AS last_try, "
        f"{followed.only_artists()} AS artist_only FROM wanted s LEFT JOIN attempts a ON a.song_key = s.key "
        f"WHERE {SEARCHED} AND s.file IS NULL ORDER BY artist_only, s.unavailable IS NULL, s.artist, s.title"
    ).fetchall()
    twins = recordings.twins(rows)
    return [r for r in rows if r["key"] not in twins]


def _for(run: "Run", con: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    if run.only is None:
        return rows
    marks = ", ".join("?" * len(run.only))
    sql = (
        "SELECT ls.song_key FROM list_songs ls JOIN sources src ON src.key = ls.list_key "
        f"WHERE src.enabled AND src.user_id IN ({marks})"
    )
    keys = {r[0] for r in con.execute(sql, tuple(run.only))}
    return [r for r in rows if r["key"] in keys]


def _new(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return [r for r in _missing(con) if not r["tries"]]


def unsearched(con: sqlite3.Connection) -> set[str]:
    """Missing songs never searched. A just-found song and its ISRC twin are left out: filed, waiting for Library
    upkeep,
    no Soulseek job needs to give way for them."""
    new = _new(con)
    if not new:
        return set()
    found = ", ".join("?" * len(FOUND))
    filed = f"SELECT 1 FROM events e JOIN files f ON f.path = e.path WHERE e.song = s.key AND e.action IN ({found})"
    sql = f"SELECT key, isrc FROM songs s WHERE (file IS NOT NULL AND NOT close_match) OR EXISTS ({filed})"
    have = con.execute(sql, tuple(FOUND)).fetchall()
    keys, isrcs = {r["key"] for r in have}, {recordings.isrc_key(r["isrc"]) for r in have} - {""}
    return {r["key"] for r in new if r["key"] not in keys and recordings.isrc_key(r["isrc"]) not in isrcs}


def _search(run: "Run", songs: list[sqlite3.Row], purpose: str, new: bool = False) -> str:
    """`new`: songs arriving meanwhile join the run, lists' before followed artists', and a miss starts the
    fallback."""
    room = [ARTIST_BATCH]
    yours = _your_library(run) if purpose == "search" else None
    if yours and (found := [r for r in songs if _in_yours(run, want_of(r), yours)]):
        run.note(f"{len(found)} songs found in your music folder")
        songs = [r for r in songs if r not in found]
    songs = _admit(run.todo(songs), room) if new else run.todo(songs)
    if not songs:
        return "nothing to search"
    fetcher = Fetcher(run, purpose, len(songs))
    state = fetcher.daemon.status()["state"]  # raises if unreachable
    if "Disconnected" in state:  # the daemon is restarted after 15 min
        raise soulseek.DaemonError("Soulseek not logged in: the songs wait for it")
    with contextlib.closing(run.connect()) as con:
        index = recordings.Index(catalog.Catalog.from_db(con))
    deadline = time.monotonic() + 20 * 60 + 15 * len(songs)  # runs share Soulseek
    counts: dict[str, int] = {}
    done, total = 0, len(songs)
    lock, waiting, logged_out = threading.Lock(), threading.Lock(), threading.Event()

    def one(row: sqlite3.Row) -> None:
        busy = row["file"] or row["key"]
        with SEARCHING_LOCK:
            if busy in SEARCHING:
                return
            SEARCHING.add(busy)
        try:
            search(row)
        finally:
            with SEARCHING_LOCK:
                SEARCHING.discard(busy)

    def search(row: sqlite3.Row) -> None:
        nonlocal done
        if run.stop.is_set() or run.give_way.is_set() or time.monotonic() > deadline:
            return
        want = want_of(row)
        track(run, want.key, "searching")
        try:
            outcome = _in_yours(run, want, yours) or (_in_library(run, want, index) if purpose == "search" else None)
            outcome = outcome or fetcher.song(want, row["tries"])
        except soulseek.Lost:
            outcome = Outcome("interrupted", "the daemon restarted")
        except soulseek.Cancelled:
            track(run, want.key, None)
            return
        except soulseek.DaemonError as e:
            log.warning("%s: %s - %s: %s", purpose, want.artist, want.title, e)
            outcome = Outcome("failed", str(e))
        except Exception as e:
            log.exception("%s: %s - %s", purpose, want.artist, want.title)
            outcome = Outcome("failed", str(e))
        if outcome.action not in FOUND and not _logged_in(fetcher.daemon):
            # not the song's fault: no try counted
            track(run, want.key, None)
            outcome = Outcome("interrupted", "Soulseek not logged in")
            back = _soulseek_back(run, fetcher.daemon, waiting)
            if not (back or run.give_way.is_set() or run.stop.is_set()):
                run.note("Soulseek not logged in for 20 min: the rest waits for the next run")
                logged_out.set()
                run.stop.set()
        with contextlib.closing(run.connect()) as con:
            _count(con, purpose, want.key, outcome.action, outcome.report)
        if outcome.action != "interrupted":  # else a resumed run searches it again
            with lock:
                run.handled.add(row["key"])
            if new and outcome.action not in FOUND:
                run.start("fallback")
        track(run, want.key, None)  # only now: the pages never see it searched but neither counted nor found
        log.info("%s: %s - %s: %s %s", purpose, want.artist, want.title, outcome.action, outcome.detail)
        run.note(f"{want.artist} – {want.title}: {outcome.action}" + (f" · {outcome.detail}" if outcome.detail else ""))
        with lock:
            done += 1
            counts[outcome.action] = counts.get(outcome.action, 0) + 1
            summary = ", ".join(f"{n} {a}" for a, n in sorted(counts.items()))
            run.say(f"{run.of(done, total)} songs: {summary}", done, total)

    queue, seen = list(songs), {r["key"] for r in songs}
    with ThreadPoolExecutor(fetcher.opts.parallel, thread_name_prefix=purpose) as pool:
        busy: set[Future] = set()
        while queue or busy:
            while queue and len(busy) < fetcher.opts.parallel:
                busy.add(pool.submit(one, queue.pop(0)))
            ended, busy = wait(busy, REFILL_SECONDS if new else None, FIRST_COMPLETED)
            for f in ended:
                f.result()
            if new and not (run.stop.is_set() or run.give_way.is_set()) and time.monotonic() < deadline:
                with contextlib.closing(run.connect()) as con:
                    came = _admit([r for r in run.todo(_new(con)) if r["key"] not in seen], room)
                seen |= {r["key"] for r in came}
                queue = sorted(queue + came, key=lambda r: r["artist_only"])
                total += len(came)
                deadline += 15 * len(came)
    if counts.keys() & FOUND:
        run.after.add("library")
    summary = f"{done} of {total} songs: " + (", ".join(f"{n} {a}" for a, n in sorted(counts.items())) or "none")
    if run.give_way.is_set() and not run.stop.is_set() and done < total:
        run.left = total - done
        summary += run.gave_way()
    if logged_out.is_set():
        raise soulseek.DaemonError(f"Soulseek not logged in for 20 min: the rest waits. {summary}")
    return summary


def _admit(rows: list[sqlite3.Row], room: list[int]) -> list[sqlite3.Row]:
    """All list songs, and followed artists' songs only while room[0] allows (counted down)."""
    out = []
    for r in rows:
        if r["artist_only"]:
            if room[0] <= 0:
                continue
            room[0] -= 1
        out.append(r)
    return out


def _your_library(run: "Run") -> catalog.Catalog | None:
    with contextlib.closing(run.connect()) as con:
        found = existing.entries(con)
    return catalog.Catalog(found) if found else None


def _in_yours(run: "Run", want: Want, yours: catalog.Catalog | None) -> Outcome | None:
    """A song with a file in your music folder has its copy there: not searched."""
    hits = yours.song(want.artist, want.title, want.length, want.artists, isrc=want.isrc) if yours else []
    if yours and (picked := yours.picked.get(want.key)):
        hits = [picked]
    if not hits:
        return None
    with contextlib.closing(run.connect()) as con, con:
        con.execute("UPDATE songs SET file = ? WHERE key = ? AND file IS NULL", (hits[0].path, want.key))
    return Outcome("linked", hits[0].path)


def _in_library(run: "Run", want: Want, index: recordings.Index) -> Outcome | None:
    """A library file under other names (same release audio) is linked, not searched."""
    with contextlib.closing(run.connect()) as con:
        if e := recordings.in_library(con, run.paths, want, index):
            recordings.link(con, run.paths, want.key, want, e, "the release's audio")
            return Outcome("linked", e.path)
        return None


def copy_of(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT file FROM songs WHERE key = ?", (key,)).fetchone()
    return row[0] or None if row else None


def same_audio(run: "Run", con: sqlite3.Connection, want: Want, prepared: audio.Prepared) -> tuple[str, str] | None:
    """(library file, detail) when the FLAC is the same master as the song's lossy file: differing names then make
    it a
    probable match for Review, never a reject."""
    if prepared.fake or not (copy := copy_of(con, want.key)):
        return None
    share = identity.same_master(prepared.path, run.paths.tracks / copy)
    return (copy, f"the same audio as your copy ({share:.3f})") if share >= identity.SAME_MASTER else None


def _unlike_copy(
    run: "Run", con: sqlite3.Connection, want: Want, prepared: audio.Prepared, heard: identity.Evidence
) -> str:
    """For an upgrade the release's audio did not confirm: how unlike the library copy the new file is, '' when
    alike or
    unreadable. Such a FLAC goes to Review. Costs two fingerprints, so not asked when the release's audio
    decided."""
    if heard.verdict or prepared.fake:  # filing discards a fake FLAC anyway
        return ""
    if not (copy := copy_of(con, want.key)):
        return ""
    share = identity.alike(prepared.path, run.paths.tracks / copy)
    return f"{rules.UNLIKE_COPY} ({share:.2f})" if 0 < share < recordings.ALIKE else ""


def want_of(row: sqlite3.Row | dict) -> Want:
    """SoundCloud titles lose their release decoration."""
    want = Want.of(row)
    if row["service"] == "soundcloud":
        want = dataclasses.replace(want, title=tagging.clean_title(want.title, want.artist))
    return want


SOULSEEK_WAIT = 20 * 60  # s, the daemon's watchdog takes 15 min
SOULSEEK_POLL = 15  # s


def _soulseek_back(run: "Run", daemon: soulseek.Daemon, waiting: threading.Lock) -> bool:
    """Waits while Soulseek has lost the login (outage, daemon restart). A state of None can log in with the next
    search.
    One thread waits, the others queue on `waiting`. True: go on."""
    with waiting:
        end = time.monotonic() + SOULSEEK_WAIT
        while not (run.stop.is_set() or run.give_way.is_set()):
            try:
                st = daemon.status()
            except soulseek.DaemonError:
                st = {"ready": False, "state": "daemon not reachable"}
            if st["ready"] or st["state"] in ("", "None"):
                return True
            if time.monotonic() > end:
                return False
            run.say(f"waiting for Soulseek ({st['state']})")
            run.stop.wait(SOULSEEK_POLL)
        return False


def _logged_in(daemon: soulseek.Daemon) -> bool:
    try:
        return daemon.status()["ready"]
    except soulseek.DaemonError:
        return False


def _count(con: sqlite3.Connection, purpose: str, key: str, action: str, report: dict | None = None) -> None:
    """A find leaves the table, a miss counts a try, an interrupted search counts nothing."""
    table = "attempts" if purpose == "search" else "upgrades"
    success = action in FOUND if purpose == "search" else action == "upgrade"
    with con:
        if success:
            con.execute(f"DELETE FROM {table} WHERE song_key = ?", (key,))
        elif action != "interrupted":
            con.execute(
                f"INSERT INTO {table} (song_key, tries, last_try) VALUES (?, 1, ?) ON CONFLICT (song_key) "
                "DO UPDATE SET tries = tries + 1, last_try = excluded.last_try",
                (key, int(time.time())),
            )
            if report and purpose == "search":
                con.execute("UPDATE attempts SET result = ? WHERE song_key = ?", (json.dumps(report), key))


def search_new(run: "Run") -> str:
    parts = []
    with contextlib.closing(run.connect()) as con:
        catalog.refresh(con, run.paths.tracks)
        if linked := recordings.link_isrc(con, run.paths):
            catalog.match_songs(con)
            parts.append(f"{linked} linked by ISRC")
        songs = _new(con)
    if not songs:
        return "; ".join(parts) or "no new songs"
    parts.append(_search(run, songs, "search", new=True))
    return "; ".join(parts)


def sweep(run: "Run") -> str:
    with contextlib.closing(run.connect()) as con:
        catalog.refresh(con, run.paths.tracks)
        if recordings.link_isrc(con, run.paths):
            catalog.match_songs(con)
        now, missing = time.time(), _for(run, con, _missing(con))
        by_hand = run.trigger == "manual"
        songs = [r for r in missing if by_hand or now >= next_search(r["tries"], r["last_try"])]
        if songs or fallback_songs(con):
            run.after.add("fallback")
    if not songs:
        return f"{len(missing)} missing songs, none due" if missing else "no missing songs"
    return _search(run, songs, "search")


def upgrade(run: "Run") -> str:
    return _upgrade(run, everything=False)


def upgrade_all(run: "Run") -> str:
    return _upgrade(run, everything=True)


def _upgradable(con: sqlite3.Connection) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT s.*, coalesce(u.tries, 0) AS tries, coalesce(u.last_try, 0) AS last_try FROM wanted s "
        "JOIN files f ON f.path = s.file LEFT JOIN upgrades u ON u.song_key = s.key "
        f"WHERE f.quality != 'lossless' AND NOT s.close_match AND s.service != '{catalog.LOCAL}' "
        f"AND s.key NOT IN ({origin.BEST}) AND ({SEARCHED} OR NOT EXISTS "
        "(SELECT 1 FROM wanted o WHERE o.service != 'soundcloud' AND o.file = s.file)) ORDER BY last_try"
    ).fetchall()


def _upgrade(run: "Run", everything: bool) -> str:
    """FLAC-only search for songs without a genuine lossless copy. Not upgraded: close matches (a FLAC would be the
    song,
    not the version taken), the artist's own release (origin.BEST), unreleased songs, those with a FLAC in
    Review."""
    with contextlib.closing(run.connect()) as con:
        catalog.refresh(con, run.paths.tracks)
        rows = _upgradable(con)
        with con:
            con.execute(
                "DELETE FROM upgrades WHERE song_key NOT IN (SELECT s.key FROM wanted s JOIN files f "
                "ON f.path = s.file WHERE f.quality != 'lossless')"
            )
        rows = run.todo(rows)
        batch = run.budget or (len(rows) if everything else options.get(con, options.Soulseek).upgrade_batch)
        waits = review.waiting(con, run.paths.music)
    now, seen, songs = time.time(), set(), []
    by_hand = everything or run.trigger == "manual"  # a manual run ignores the wait, not the batch size
    for r in rows:
        if r["key"] in waits:
            continue
        if r["file"] not in seen and (by_hand or upgrade_due(r["tries"], r["last_try"], now)):
            seen.add(r["file"])
            songs.append(r)
    run.say(f"{len(rows)} lossy songs, {len(songs[:batch])} searched now")
    if not songs:
        return f"{len(rows)} lossy songs, none due"
    return _search(run, songs[:batch], "upgrade")


# ---- search fallback (home IP)


def fallback(run: "Run") -> str:
    """Songs Soulseek did not find, and SoundCloud songs nobody may download: YouTube, then SoundCloud, each song
    weekly
    (daily if a failing site cut the try short), never tried ones first."""
    with contextlib.closing(run.connect()) as con:
        catalog.refresh(con, run.paths.tracks)
        songs = run.todo(_for(run, con, fallback_songs(con, everything=run.trigger == "manual")))
        token = sc_api.any_token(con, run.vault)
    if not songs:
        return "none due"
    ydl = ytdlp.YtDlp(run.data / "ytdlp", token)
    added = kept = linked = 0
    down: set[str] = set()  # sites that failed this run
    for n, row in enumerate(songs, 1):
        if run.ending(n, len(songs)):
            break
        if down >= set(SITES):  # not run.left: that would resume at once and ask both sites again
            run.note("YouTube and SoundCloud searches fail: the rest waits for the next run")
            break
        want = Want.of(row)
        run.say(f"{run.of(n, len(songs))}: {want.artist} – {want.title}", n - 1, len(songs))
        con = run.connect()
        try:
            listed = row["url"] if row["service"] == "youtube" else None
            track(run, want.key, "youtube")
            strict = row["service"] != "soundcloud"
            try:
                action, report = _fallback_song(run, con, ydl, want, row["tries"], strict, listed, down)
            except Exception:
                _stamp_fallback(con, want.key, None)  # else it comes first in every run and fails it
                raise
            if run.stop.is_set():
                break  # stopped mid-search: the report is incomplete
            whole = not any(isinstance(v, dict) and v.get("failed") for v in report.values())
            done = whole or action in FOUND or action == "mismatch"
            _stamp_fallback(con, want.key, report)
        finally:
            con.close()
            track(run, want.key, None)
        run.handled.add(want.key)
        if not done:
            continue
        added += action in ("new", "upgrade")
        linked += action == "linked"
        kept += action == "mismatch"
        log.info("fallback: %s - %s: %s", want.artist, want.title, action)
        run.note(f"{want.artist} – {want.title}: {action}")
    shutil.rmtree(run.paths.inbox("fallback"), ignore_errors=True)
    if added or linked or kept:
        run.after.add("library")
    return (
        f"{added} of {len(songs)} songs found"
        + (f", {linked} in the library under other names" if linked else "")
        + (f", {kept} of another length kept for review" if kept else "")
        + (f"; {' and '.join(SITES[s] for s in SITES if s in down)} search failed" if down else "")
        + run.gave_way()
    )


SITES = {"youtube": "YouTube", "soundcloud": "SoundCloud"}
RETRY = 86400
# args: the due cutoffs after a day and after a week
CUT_SHORT = "CASE WHEN a.fallback_result LIKE '%\"failed\":%' THEN ? ELSE ? END"


def fallback_songs(con: sqlite3.Connection, everything: bool = False) -> list[sqlite3.Row]:
    now = int(time.time())
    day, week = (now + 1, now + 1) if everything else (now - RETRY, now - 7 * 86400)
    songs = con.execute(
        "SELECT s.*, coalesce(a.tries, 0) AS tries FROM wanted s LEFT JOIN attempts a ON a.song_key = s.key "
        f"WHERE s.file IS NULL AND coalesce(a.last_fallback, 0) < {CUT_SHORT} AND (({SEARCHED} "
        "AND a.tries >= 1) OR (s.service = 'soundcloud' AND s.unavailable IS NOT NULL)) "
        f"ORDER BY coalesce(a.last_fallback, 0) > 0, {followed.only_artists()}, s.unavailable IS NULL",
        (day, week),
    ).fetchall()
    twins = recordings.twins(songs)
    return [r for r in songs if r["key"] not in twins]


def _stamp_fallback(con: sqlite3.Connection, key: str, report: dict | None) -> None:
    result = None if report is None else json.dumps(report)
    with con:
        con.execute(
            "INSERT INTO attempts (song_key, tries, last_fallback, fallback_result) VALUES (?, 0, ?, ?) "
            "ON CONFLICT (song_key) DO UPDATE SET last_fallback = excluded.last_fallback, "
            "fallback_result = coalesce(excluded.fallback_result, attempts.fallback_result)",
            (key, int(time.time()), result),
        )


def _fallback_song(
    run: "Run",
    con: sqlite3.Connection,
    ydl: ytdlp.YtDlp,
    want: Want,
    tries: int,
    strict_probable: bool,
    listed: str | None = None,
    down: set[str] | None = None,
) -> tuple[str, dict]:
    """Search YouTube, then SoundCloud, and file the first pass. A YouTube song's own video (`listed`) comes first.
    Failing all, the closest length of this exact song is kept for review. A failed site joins `down`."""
    down = set() if down is None else down

    def fetch(site: str, r: dict) -> tuple[str, str]:
        track(run, want.key, "downloading")
        dest = run.paths.inbox("fallback") / want.key.replace(":", "-")
        got, error = ydl.fetch(r["url"], dest, run.stop, r.get("info"))
        if not got:
            track(run, want.key, site)
            return "download failed", error
        track(run, want.key, "checking")
        try:
            prepared = audio.prepare(got, options.get(con, options.Files).keep_hires)
        except audio.Rejected as e:
            return "bad file", str(e)
        source = "youtube" if site == "youtube" else "soundcloud-search"
        dur = want.length or audio.probe(prepared.path)[0]
        cat = catalog.Catalog.from_db(con)
        if same := recordings.already(run.paths, prepared.path, want.title, dur, recordings.Index(cat)):
            prepared.path.unlink(missing_ok=True)  # the library has it under other names
            recordings.link(con, run.paths, want.key, want, same, "the same audio")
            return "linked", ""
        youtube = want.key.startswith("youtube:")
        edit = youtube and recordings.another_edit(run.paths, prepared.path, want, cat, con=con)
        if edit:
            e, share = edit
            if share >= recordings.SAME_EDIT:
                prepared.path.unlink(missing_ok=True)
                recordings.link(con, run.paths, want.key, want, e, f"another edit, audio {share:.2f}")
                return "linked", ""
            kept = filing.keep(run.paths, prepared.path, want.artist, want.title, source)  # probably: you decide
            info = {"source": source, "song": want.key, "artist": want.artist, "title": want.title, "url": r["url"]}
            info |= {"found": r["title"], "file_name": r["title"], "wanted_seconds": round(want.length)}
            reason = recordings.EDIT_REASON.format(path=e.path, share=share)
            filing.event(con, run.paths, "mismatch", kept, reason=reason, **info)
            return EDIT_REVIEW, ""
        heard = want.heard(con, prepared.path)
        found = {"file_name": r["title"], "folders": (r["uploader"],), "fake": prepared.fake, "heard": heard}
        found["url"] = r["url"]
        checks = {"strict": True, "probable": strict_probable, "tries": tries}
        action, dest = filing.file_into(con, run.paths, prepared.path, want, source, **found, **checks)
        if dest and action in ("new", "upgrade"):
            filed(run, con, dest, want)
            with con:  # the first FLAC search comes 12 h from now
                sql = "INSERT OR REPLACE INTO upgrades (song_key, tries, last_try) VALUES (?, 1, ?)"
                con.execute(sql, (want.key, int(time.time())))
        return action, ""

    # words only: "Was!?!?" finds nothing
    query = " ".join(re.findall(r"[\w']+", f"{want.artist} {rules.release_title(want.title)}"))
    queries = {"youtube": [f'{query} "Provided to YouTube"', query], "soundcloud": [query]}  # releases' own audio first
    wanted = 0 if rules.mix_cut(want.title) else want.length
    before = filing.rejected_before(con, want.key)
    report: dict = {}
    others = []  # (how far off, site, result)
    own = _video(ydl, listed, run.stop) if listed and "youtube" not in down else None
    named = own | {"title": f"{want.artist} - {want.title}", "uploader": want.artist} if own else {}
    fits = own and (not wanted or abs(own["duration"] - wanted) <= 3)
    if fits and not filing.was_rejected(before, named["title"], own["duration"]):
        action, detail = fetch("youtube", named)
        report["listed"] = [own["title"], action, detail]
        if action in FOUND:
            return action, report
        own = None
    for site in SITES:
        if site in down:
            report[site] = {"failed": "its search failed earlier in this run"}
            continue
        track(run, want.key, site)
        try:
            found = [r for q in queries[site] for r in ydl.search(q, site, run.stop)]
        except ytdlp.SearchFailed as e:
            down.add(site)
            report[site] = {"failed": str(e)}
            log.warning("fallback: %s", e)
            continue
        results: dict[str, dict] = {}  # the listed video first
        for r in ([own] if own and site == "youtube" else []) + found:
            results.setdefault(_video_id(r["url"]), r)
        if listed and not own:
            results.pop(_video_id(listed), None)
        judged, rejected = [], collections.Counter()
        for i, r in enumerate(results.values()):
            if filing.was_rejected(before, r["title"], r["duration"] or 0):
                rejected["rejected before"] += 1
                continue
            path = f"{r['uploader']}/{r['title']}"
            verdict, rank, why = rules.prejudge(want.artist, want.title, path, r["duration"], wanted)
            if verdict != rules.REJECT:
                judged.append((rank, i, r))
                continue
            rejected[kind(why)] += 1
            if _other_length(want, path, r["duration"], wanted):
                others.append((abs(r["duration"] - wanted), site, r))
        seen = report[site] = {"results": len(results), "fits": len(judged), "rejected": dict(rejected), "tried": []}
        for _, _, r in sorted(judged, key=lambda j: j[:2])[:3]:
            action, detail = fetch(site, r)
            seen["tried"].append([r["title"], action, detail])
            if action in FOUND:
                return action, report
    near = min(others, key=lambda o: o[0], default=None)
    if near and not review.waiting(con, run.paths.music, want.key):
        _, site, r = near
        if not filing.is_blocked(con, want.key, [r["title"]]):
            action, detail = fetch(site, r)
            report["near"] = [site, r["title"], round(r["duration"]), action, detail]  # 'mismatch': kept for review
            return action, report
    return "not found", report


def _video(ydl: ytdlp.YtDlp, url: str, stop: threading.Event) -> dict | None:
    """A video as a search result with its metadata as info, None if it does not play."""
    meta = ydl.meta(url, stop)
    if not meta or not meta.get("formats"):
        return None
    uploader = meta.get("uploader") or meta.get("channel") or ""
    found = {"url": url, "title": meta.get("title") or "", "uploader": uploader, "duration": meta.get("duration") or 0}
    return found | {"info": meta}


def _video_id(url: str) -> str:
    """A search lists watch?v= addresses, a result may be written differently."""
    return (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("v") or [url])[0]


def _other_length(want: Want, path: str, seconds: float | None, wanted: float) -> bool:
    """Names exactly the song but is 2/3 to 1.5 times as long."""
    if not (wanted and seconds and 2 / 3 <= seconds / wanted <= 1.5):
        return False
    return rules.prejudge(want.artist, want.title, path, seconds, 0)[:2] == (rules.ACCEPT, 0)
