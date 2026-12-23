"""Getting songs: Soulseek through the daemon (search_new, sweep, upgrade) and the fallback search on
YouTube and SoundCloud. SoundCloud songs come from SoundCloud itself (lists.soundcloud: their artist names
are too unreliable to file search results by); a FLAC the upgrade finds for one waits in Review.

One song, one attempt:
  1. search (looser after every search that found nothing: LOOSEN)
  2. judge every result by its path and length (rules.prejudge): clear mismatches are never downloaded;
     results naming the title come first, then those that say nothing about it, each in the daemon's order
  3. download the best one; a transfer without progress (queued at the peer) is given up
  4. check the file (audio.prepare) and whether it is the song (filing.file_into, strict: tags and names)
  5. filed, or kept for review; else the next result (at most MAX_RESULTS)
"""

import collections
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
from echolot.library.filing import Want
from echolot.services import deezer, slskd, soulseek, spotify, ytdlp
from echolot.services import soundcloud as sc_api
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)

# Songs Soulseek did not find are searched looser after every search that found nothing:
#   0-1: as listed; the artist must be in the Soulseek path (rules.prejudge)
#   2-3: title without feat. credits, 'From "Film"' and plain suffixes, first artist only; desperate:
#        a search without results is repeated with the title alone and the artist alone (any length)
#   4+ : the artist need not be in the path (the tags are still checked after the download)
LOOSEN = [(4, {"desperate": True, "strict_artist": False}), (2, {"desperate": True})]
MAX_RESULTS = 5  # downloads tried per song and attempt
SEARCH_SECONDS = 300  # including the wait behind the rate limit
TRANSFER_SECONDS = 45 * 60  # a download's limit
SLOW_AFTER = 120  # s a download moves before its speed tells whether it ends in TRANSFER_SECONDS
POLL_SECONDS = 2
REFILL_SECONDS = 15  # a run of new songs takes the songs that came meanwhile this often (and as a song ends)
ARTIST_BATCH = 50  # songs only followed artists have, per run of new songs: the lists' new songs never wait long
EDIT_REVIEW = "another edit, in review"  # a YouTube song's download, probably a library song's other edit
FOUND = {"new", "upgrade", "duplicate", "linked", EDIT_REVIEW}  # linked: the library had it under other names
RULED_OUT = {"duplicate", "wrong-song", "mismatch"}  # by the file's content (not a failed or damaged transfer)
# songs (or files, upgrades) searched now, by any run: one started beside a run giving way skips them
SEARCHING: set[str] = set()
SEARCHING_LOCK = threading.Lock()


def stage(tries: int) -> int:
    """How far the search is loosened for a song not found `tries` times: 0, 1 or 2 (see LOOSEN)."""
    return sum(tries >= n for n, _ in LOOSEN)


def kind(why: str) -> str:
    """A prejudge reason as a short kind, counted in the search reports."""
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
    """(loosened search terms, search options) for a song not found `tries` times."""
    for n, opts in LOOSEN:
        if tries >= n:
            return True, opts
    return False, {}


# the evening search (sweep) takes a song found nowhere daily, weekly after WEEKLY_AFTER misses
DAILY, WEEKLY, WEEKLY_AFTER = 20 * 3600, int(6.5 * 86400), 7
UPGRADE_WAIT = (12 * 3600, 3 * 86400)  # a lossy song's FLAC search: after 12 h, 1 d, 2 d, then every 3 d


def next_search(tries: int, last: int) -> float:
    """From when the evening search takes a song searched `tries` times without a find."""
    return (last or 0) + (DAILY if tries < WEEKLY_AFTER else WEEKLY)


def retry_at(tries: int, last: int, first: int, cap: int) -> float:
    """When a song searched `tries` times is due again: `first` seconds after the last search, doubling up
    to `cap` (half an hour early, so it makes the run at that time)."""
    return (last or 0) + min(first * 2 ** max(tries - 1, 0), cap) - 1800


def due(tries: int, last: int, first: int, cap: int, now: float) -> bool:
    return not tries or now >= retry_at(tries, last, first, cap)


# ---------------------------------------------------------------- one song


@dataclass
class Outcome:
    action: str  # new, upgrade, duplicate, not found, failed, ...
    detail: str = ""
    report: dict | None = None  # what the search saw: {stage, results, fits, rejected: {kind: n}, tried}


class Fetcher:
    """Searches and downloads songs through the daemon; one per job run, shared by its threads."""

    def __init__(self, run: "Run", purpose: str) -> None:
        self.run, self.purpose = run, purpose  # purpose: search or upgrade
        con = run.connect()
        try:
            self.opts = options.get(con, options.Soulseek)
            self.keep_hires = options.get(con, options.Files).keep_hires
            # a missing song whose results are all other versions gets one for Review (a remix beats nothing)
            self.versions = purpose == "search" and options.get(con, options.Review).versions == "review"
            if self.opts.backend == "slskd":  # downloads go to <slskd's downloads>/echolot/<name>
                self.daemon: soulseek.Daemon | slskd.Slskd = slskd.connect(con, run.vault, self.opts)
                self.local_inbox, self.daemon_inbox = Path(self.opts.slskd_downloads) / "echolot", "echolot"
            else:  # the Sockseek daemon downloads to <music>/inbox/soulseek/<name>, as it sees the music folder
                self.daemon = soulseek.Daemon(self.opts.url)
                self.local_inbox = run.paths.inbox("soulseek")
                self.daemon_inbox = self.opts.daemon_music.rstrip("/") + "/inbox/soulseek"
        finally:
            con.close()

    def local(self, daemon_path: str) -> Path:
        """The backend's path of a downloaded file, as Echolot sees it (slskd's: already Echolot's)."""
        if self.opts.backend == "slskd":
            return Path(daemon_path)
        rel = Path(daemon_path).relative_to(self.opts.daemon_music)
        return self.run.paths.music / rel

    def song(self, want: Want, tries: int) -> Outcome:
        """Search and download the song; with nothing that fits under the artist's name, once more under its
        English one (祖堅 正慶 as Masayoshi Soken: peers name folders either way)."""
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
        job = self.daemon.search(artist, title, length, settings)
        try:
            self.daemon.wait(job, self.run.stop, time.monotonic() + SEARCH_SECONDS)
            found = self.daemon.results(job)
            con = self.run.connect()
            try:
                blocked = [r[0] for r in con.execute("SELECT name FROM blocked WHERE song_key = ?", (want.key,))]
                before = filing.rejected_before(con, want.key, fakes=self.purpose == "upgrade")
            finally:
                con.close()
            wanted = 0 if rules.mix_cut(want.title) else want.length
            terms = (wanted, opts.get("strict_artist", True), blocked, loosen)
            judged, rejected = [], collections.Counter()
            versions = []  # other versions of the song by their names (a remix, live), the daemon's order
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
            tried, seen = [], set()  # seen: sizes of files their content ruled out (an identical copy is too)
            for _, _, c in sorted(judged, key=lambda j: j[:2])[:MAX_RESULTS]:
                if self.run.stop.is_set():
                    break
                if c.size and c.size in seen:
                    continue
                outcome = self.attempt(job, c, want, tries, settings)
                if outcome.action in ("upgrade", "confirm") or (outcome.action in FOUND and self.purpose == "search"):
                    return outcome
                if outcome.action in RULED_OUT:
                    seen.add(c.size)
                tried.append(f"{c.name}: {outcome.detail or outcome.action}")
                report["tried"].append([c.name, outcome.action, outcome.detail])
            if versions and self.versions and not self.run.stop.is_set() and (other := self.version(want, versions)):
                outcome = self.attempt(job, other, want, tries, settings)
                report["version"] = [other.name, outcome.action, outcome.detail]  # 'wrong-song': kept for Review
                tried.append(f"{other.name}: {outcome.detail or outcome.action}")
            return Outcome("not found", f"{len(found)} results; tried " + "; ".join(tried), report)
        finally:
            self.done(job)

    def version(self, want: Want, versions: list) -> soulseek.Candidate | None:
        """The other version of a missing song to download for Review, the daemon's best: none while something
        of the song waits there (one at a time; one told No match is blocked, prejudge)."""
        con = self.run.connect()
        try:
            waits = review.waiting(con, self.run.paths.music, want.key)
        finally:
            con.close()
        return None if waits else min(versions, key=lambda v: v[0])[1]

    def done(self, search_job: str) -> None:
        """The song's search is over: slskd deletes it (Sockseek forgets its jobs by itself)."""
        if close := getattr(self.daemon, "close", None):
            close(search_job)

    def attempt(self, search_job: str, c: soulseek.Candidate, want: Want, tries: int, settings: dict) -> Outcome:
        name = uuid.uuid4().hex[:12]
        local_dir = self.local_inbox / name
        try:
            job = self.daemon.download(search_job, c, f"{self.daemon_inbox}/{name}", settings)
            t = self.watch(job, want.key)
            if t.state != "done" or not t.path:
                track(self.run, want.key, "searching")
                return Outcome("failed", t.reason)
            track(self.run, want.key, "checking")
            got = self.local(t.path)
            # a copy of our own (another inode): a late write of the daemon to its file reaches neither the
            # check nor the library (it damaged filed files)
            own = self.local_inbox / f".{name}" / got.name
            own.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(got, own)
            peer = (c.user, c.path, own.stat().st_size)
            try:
                prepared = audio.prepare(own, self.keep_hires)
            except audio.Damaged as e:  # the next result is tried; this file not again (filing.rejected_before)
                con = self.run.connect()
                try:
                    info = {"song": rules.norm_key(want.key), "artist": want.artist, "title": want.title}
                    info |= {"source": "soulseek", "file_name": c.name, "peer_bytes": c.size, "reason": str(e)}
                    info |= {"peer": c.user, "peer_path": c.path, "arrived": peer[2]}
                    filing.event(con, self.run.paths, "damaged", own, **info)
                finally:
                    con.close()
                return Outcome("bad file", str(e))
            except audio.Rejected as e:
                return Outcome("bad file", str(e))
            con = self.run.connect()
            try:
                heard = want.heard(con, prepared.path)
                confirm = self.purpose == "upgrade" and want.key.startswith("soundcloud:")
                same = _same_audio(self.run, con, want, prepared) if self.purpose == "upgrade" else None
                upgrading = self.purpose == "upgrade" and not confirm
                unlike = upgrading and not same and _unlike_copy(self.run, con, want, prepared, heard)
                if unlike:  # the names say it is the song, the audio does not agree with the copy: you tell
                    heard = identity.Evidence(heard.verdict, " · ".join(x for x in (heard.detail, unlike) if x))
                action, dest = filing.file_into(
                    con, self.run.paths, prepared.path, want, "soulseek", strict=True,
                    file_name=c.name, folders=c.folders, probable=self.purpose == "search",
                    tries=tries, fake=prepared.fake, heard=heard, confirm=(confirm and not same) or bool(unlike),
                    same_audio=same[1] if same else "", replaces=same[0] if same else "", peer_bytes=c.size,
                    peer=peer,
                )  # fmt: skip
                if dest and action in ("new", "upgrade"):
                    filed(self.run, con, dest, want)
            finally:
                con.close()
            return Outcome(action, str(dest.relative_to(self.run.paths.tracks)) if dest else "")
        finally:
            shutil.rmtree(local_dir, ignore_errors=True)
            shutil.rmtree(self.local_inbox / f".{name}", ignore_errors=True)

    def watch(self, job: str, key: str = "") -> soulseek.Transfer:
        """Wait for a download of the song `key`, noting its progress (track). Given up after stall_minutes
        without progress (queued at the peer: Sockseek keeps such a download alive while the peer serves
        others), or when at its speed it would not end within TRANSFER_SECONDS."""
        start = last_change = time.monotonic()
        last_bytes, moving = -1, None  # moving: (when, bytes) first seen with bytes arrived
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
    """Note a song's fetch stage in Run.fetching (None: over); downloading: bytes done and total (0: unknown)."""
    if stage is None:
        run.fetching.pop(key, None)
    else:
        run.fetching[key] = {"stage": stage, "done": done, "total": total}


def filed(run: "Run", con: sqlite3.Connection, dest: Path, want: Want) -> None:
    """A search's download just filed (finish), its stage shown."""
    track(run, want.key, "filing")
    finish(run, con, dest, want)


def finish(run: "Run", con: sqlite3.Connection, dest: Path, want: Want, cover: Path | None = None) -> None:
    """A song just filed gets its cover and the artist picture, then its tags (tagging.for_file, of the release
    its cover is of; an empty album: the title, as a single), then the song has its file at once (the pages show it
    in the library, the player plays it) and its lyrics are looked up beside (jobs.lyrics.arrived). Failures only
    cost the tags, the pictures or the lyrics (the lyrics job asks again)."""
    from echolot.jobs import lyrics

    rel = dest.relative_to(run.paths.tracks).as_posix()
    pictures(run, con, dest, want, cover)
    with filing.LOCK:  # (File tags, lyrics and covers write the library's files too)
        try:
            if tags := tagging.for_file(con, rel, dest, want.key):
                tagging.write(dest, tags)
        except Exception as e:
            log.warning("tags of %s not written: %s", dest.name, e)
        audio.write_tags(dest, album_if_empty=want.title)
    try:
        catalog.match_song(con, want.key)  # (first: the lyrics' look-up finds the song by its file)
        lyrics.arrived(con, run.paths, rel)
    except sqlite3.Error as e:
        log.warning("lyrics of %s not looked up: %s", dest.name, e)


def pictures(run: "Run", con: sqlite3.Connection, dest: Path, want: Want, cover: Path | None) -> None:
    """The song's cover in place of the uploader's (`cover`: a SoundCloud download's artwork, else
    covers.Covers), noted done for the covers job, and the artist picture from Spotify (its artist from the
    track the cover's search found, else asked). Never for an unreleased song (library/unreleased). While
    Spotify asks to wait, a cover found without it (its own release found before or on Deezer, the picture
    Search showed, the SoundCloud artwork, the video's), not noted done, and no artist picture: the covers job
    and the artist's next song do the rest."""
    from echolot.jobs import covers

    if want.key.startswith(f"{catalog.LOCAL}:"):
        return

    finder: covers.Covers | None = None
    resting, rel, done = spotify.resting_until(con) > time.time(), dest.relative_to(run.paths.tracks).as_posix(), False
    try:
        song = tagging.lead(con, rel, want.key)
        given = cover.read_bytes() if cover and cover.is_file() else None
        finder = covers.Covers(con, run, resting) if song and given is None else None
        jpg = given or (finder.of(song) if finder else None)
        kept = jpg and covers.keeps(audio.picture(dest), jpg)  # the uploader's is the song's, larger
        with filing.LOCK:
            done = bool(jpg and (kept or audio.embed_cover(dest, jpg, replace=True))) and not (resting and finder)
    except (spotify.SpotifyError, sc_api.SoundCloudError, deezer.DeezerError, OSError) as e:
        log.info("cover of %s: %s", dest.name, e)
    if data := getattr(run, "data", None):  # (the covers job does it, also in place of a file done at its path)
        (covers.note_done if done else covers.forget_done)(data, rel)
    if cover and not want.key.startswith("spotify:"):
        return  # a SoundCloud download: its uploader's name is no Spotify artist to look up
    picture = dest.parent / "artist.jpg"
    if picture.exists() or resting:
        return  # the artist's folder has its picture, or Spotify asks to wait
    try:
        sp = spotify.Spotify(con, run.vault)
        if want.key.startswith("spotify:"):
            sid = want.key.removeprefix("spotify:")
            track = finder.track(sid) if finder and finder.sp else sp.track(sid)
            artists = (track or {}).get("artists") or []  # the song's own track: its first artist is the folder's
        else:  # a track found by the names: the folder's artist may be a collaboration's second
            track = sp.find_track(want.artist, want.title)
            own = rules.artist_key(want.artist)
            artists = [a for a in (track or {}).get("artists") or [] if rules.artist_key(a.get("name") or "") == own]
        if not track or not artists:
            return
        artist_id = (artists[0] or {}).get("id")
        if artist_id and (url := sp.artist_image(artist_id)):
            picture.write_bytes(covers.download(url))
    except (spotify.SpotifyError, OSError) as e:
        log.info("pictures for %s: %s", dest.name, e)


# ---------------------------------------------------------------- the jobs


SEARCHED = "s.service IN ('spotify', 'youtube', 'deezer', 'discover')"  # the songs searched (SoundCloud's: downloaded)


def _missing(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Searched songs not in the library: the lists' first, then those only followed artists have (artist_only),
    greyed-out ones first (most at risk); one per recording (recordings.twins)."""
    rows = con.execute(
        "SELECT s.*, coalesce(a.tries, 0) AS tries, coalesce(a.last_try, 0) AS last_try, "
        f"{followed.only_artists()} AS artist_only FROM wanted s LEFT JOIN attempts a ON a.song_key = s.key "
        f"WHERE {SEARCHED} AND s.file IS NULL ORDER BY artist_only, s.unavailable IS NULL, s.artist, s.title"
    ).fetchall()
    twins = recordings.twins(rows)
    return [r for r in rows if r["key"] not in twins]


def _for(run: "Run", con: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """The rows of the users a run by hand is for (Run.only)."""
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
    """The missing songs never searched."""
    return [r for r in _missing(con) if not r["tries"]]


def unsearched(con: sqlite3.Connection) -> set[str]:
    """The keys of the missing songs never searched (_new): those a list sync brought in are the ones it
    names, the rest wait in search_new's run. Not a song just found, nor its twin (one ISRC): its file is
    filed and waits for Library upkeep (catalog.match_songs, recordings.link_isrc), so no Soulseek job need
    give way for it (a find leaves no attempt: it looks never searched)."""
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
    """Search and download songs, several at a time, each song's attempt counted as it ends. `new` (New songs
    search): songs that come meanwhile join while it runs (a slow download holds up only its own place), the
    lists' songs before those only followed artists have (ARTIST_BATCH of them a run), and a miss starts the
    fallback at once."""
    room = [ARTIST_BATCH]  # (new) songs only followed artists have, still taken this run
    yours = _your_library(run) if purpose == "search" else None
    if yours and (found := [r for r in songs if _in_yours(run, _want(r), yours)]):
        run.note(f"{len(found)} songs found in your music folder")
        songs = [r for r in songs if r not in found]
    songs = _admit(run.todo(songs), room) if new else run.todo(songs)
    if not songs:
        return "nothing to search"
    fetcher = Fetcher(run, purpose)
    state = fetcher.daemon.status()["state"]  # raises if unreachable; it logs in with the first search
    if "Disconnected" in state:  # it tried and failed: the songs wait (the daemon is restarted after 15 min)
        raise soulseek.DaemonError("Soulseek not logged in: the songs wait for it")
    con = run.connect()
    try:
        index = recordings.Index(catalog.Catalog.from_db(con))
    finally:
        con.close()
    deadline = time.monotonic() + 20 * 60 + 15 * len(songs)  # a run shares Soulseek with the others
    counts: dict[str, int] = {}
    done, total = 0, len(songs)
    lock, waiting, logged_out = threading.Lock(), threading.Lock(), threading.Event()

    def one(row: sqlite3.Row) -> None:
        busy = row["file"] or row["key"]
        with SEARCHING_LOCK:
            if busy in SEARCHING:
                return  # another run searches it now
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
        want = _want(row)
        track(run, want.key, "searching")
        try:
            outcome = _in_yours(run, want, yours) or (_in_library(run, want, index) if purpose == "search" else None)
            outcome = outcome or fetcher.song(want, row["tries"])
        except soulseek.Lost:
            outcome = Outcome("interrupted", "the daemon restarted")
        except soulseek.Cancelled:
            track(run, want.key, None)
            return
        except soulseek.DaemonError as e:  # (not reachable: below it waits for the daemon)
            log.warning("%s: %s - %s: %s", purpose, want.artist, want.title, e)
            outcome = Outcome("failed", str(e))
        except Exception as e:  # one song's trouble never stops the others
            log.exception("%s: %s - %s", purpose, want.artist, want.title)
            outcome = Outcome("failed", str(e))
        if outcome.action not in FOUND and not _logged_in(fetcher.daemon):
            # not the song's fault: no try counted; the rest waits until Soulseek is back, or the next run
            track(run, want.key, None)
            outcome = Outcome("interrupted", "Soulseek not logged in")
            back = _soulseek_back(run, fetcher.daemon, waiting)
            if not (back or run.give_way.is_set() or run.stop.is_set()):
                run.note("Soulseek not logged in for 20 min: the rest waits for the next run")
                logged_out.set()
                run.stop.set()
        con = run.connect()
        try:
            _count(con, purpose, want.key, outcome.action, outcome.report)
        finally:
            con.close()
        if outcome.action != "interrupted":  # (else a run that goes on from this one searches it again)
            with lock:
                run.handled.add(row["key"])
            if new and outcome.action not in FOUND:
                run.start("fallback")
        track(run, want.key, None)  # (only now: the pages never see it searched and neither counted nor found)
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
                con = run.connect()
                try:
                    came = _admit([r for r in run.todo(_new(con)) if r["key"] not in seen], room)
                finally:
                    con.close()
                seen |= {r["key"] for r in came}
                queue = sorted(queue + came, key=lambda r: r["artist_only"])  # (the lists' songs first)
                total += len(came)
                deadline += 15 * len(came)
    if counts.keys() & FOUND:
        run.after.add("library")
    summary = f"{done} of {total} songs: " + (", ".join(f"{n} {a}" for a, n in sorted(counts.items())) or "none")
    if run.give_way.is_set() and not run.stop.is_set() and done < total:
        run.left = total - done
        summary += f"; gave way, {run.left} left"
    if logged_out.is_set():
        raise soulseek.DaemonError(f"Soulseek not logged in for 20 min: the rest waits. {summary}")
    return summary


def _admit(rows: list[sqlite3.Row], room: list[int]) -> list[sqlite3.Row]:
    """The rows a run takes: every list's song, and of those only followed artists have as many as `room` still
    allows (room[0], counted down)."""
    out = []
    for r in rows:
        if r["artist_only"]:
            if room[0] <= 0:
                continue
            room[0] -= 1
        out.append(r)
    return out


def _your_library(run: "Run") -> catalog.Catalog | None:
    """The files of your music folder as songs match them (library/existing); None without one."""
    con = run.connect()
    try:
        found = existing.entries(con)
    finally:
        con.close()
    return catalog.Catalog(found) if found else None


def _in_yours(run: "Run", want: Want, yours: catalog.Catalog | None) -> Outcome | None:
    """The song is a file of your music folder: that is its copy (as catalog.match_songs finds it), not searched."""
    hits = yours.song(want.artist, want.title, want.length, want.artists, isrc=want.isrc) if yours else []
    if yours and (picked := yours.picked.get(want.key)):  # (the user said so)
        hits = [picked]
    if not hits:
        return None
    con = run.connect()
    try:
        with con:
            con.execute("UPDATE songs SET file = ? WHERE key = ? AND file IS NULL", (hits[0].path, want.key))
    finally:
        con.close()
    return Outcome("linked", hits[0].path)


def _in_library(run: "Run", want: Want, index: recordings.Index) -> Outcome | None:
    """The song is a library file under other names (its release's audio): linked, not searched."""
    con = run.connect()
    try:
        if e := recordings.in_library(con, run.paths, want, index):
            recordings.link(con, run.paths, want.key, want, e, "the release's audio")
            return Outcome("linked", e.path)
        return None
    finally:
        con.close()


def _same_audio(run: "Run", con: sqlite3.Connection, want: Want, prepared: audio.Prepared) -> tuple[str, str] | None:
    """(library file, detail) when a FLAC upgrade is the audio of the song's lossy file in another codec
    (identity.same_master): your song, so names that differ make it a probable match filed for Review (Please
    confirm), never a reject (Technikal - Wizards Of The Sonic (OM) waited as one)."""
    row = con.execute("SELECT file FROM songs WHERE key = ?", (want.key,)).fetchone()
    if prepared.fake or not row or not row[0]:
        return None
    share = identity.same_master(prepared.path, run.paths.tracks / row[0])
    return (row[0], f"the same audio as your copy ({share:.3f})") if share >= identity.SAME_MASTER else None


def _unlike_copy(
    run: "Run", con: sqlite3.Connection, want: Want, prepared: audio.Prepared, heard: identity.Evidence
) -> str:
    """For an upgrade the release's audio did not confirm (no preview, or an unclear match): how unlike the
    song's library copy the new file is, when it is another recording by that measure (recordings.ALIKE); ''
    when it is alike, or the copy could not be read (no evidence). Such a FLAC waits in Review instead of
    replacing the copy on its names alone. Not asked when the release's audio has spoken (same, or other:
    filing rejects it), as it costs two fingerprints."""
    if heard.verdict or prepared.fake:  # (filing discards a fake FLAC anyway)
        return ""
    row = con.execute("SELECT file FROM songs WHERE key = ?", (want.key,)).fetchone()
    if not row or not row[0]:
        return ""
    share = identity.alike(prepared.path, run.paths.tracks / row[0])
    return f"{rules.UNLIKE_COPY} ({share:.2f})" if 0 < share < recordings.ALIKE else ""


def _want(row: sqlite3.Row) -> Want:
    """The song to search for; a SoundCloud title without its release decoration (tagging.clean_title)."""
    want = Want.of(row)
    if row["service"] == "soundcloud":
        want = dataclasses.replace(want, title=tagging.clean_title(want.title, want.artist))
    return want


SOULSEEK_WAIT = 20 * 60  # seconds a run waits for a lost Soulseek login (the daemon's watchdog: 15 min)
SOULSEEK_POLL = 15  # seconds between looks meanwhile


def _soulseek_back(run: "Run", daemon: soulseek.Daemon, waiting: threading.Lock) -> bool:
    """Soulseek dropped the login (an outage, a daemon restart): wait at most SOULSEEK_WAIT, while the run
    neither stops nor gives way, until the daemon is logged in or can log in (a fresh one: state None, it
    logs in with the next search). One thread waits, the others queue on `waiting`. True: go on."""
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
    """Record a search: a find leaves the table, a miss counts a try and keeps what the search saw; an
    interrupted search counts nothing."""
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


def sync(run: "Run") -> str:
    """The Spotify lists job (lists.fetch_spotify), then the availability of the songs it brought in
    (availability.check_new). Only songs never searched start search_new, so the Soulseek jobs give way only for
    real work; the message names those this run brought in."""
    from echolot.jobs import availability, lists

    con = run.connect()
    try:
        before = unsearched(con)
    finally:
        con.close()
    message = lists.fetch_spotify(run)
    con = run.connect()
    try:
        try:
            availability.check_new(con, run)
        except spotify.SpotifyResting:
            pass  # the lists' message says Spotify asks to wait
        except spotify.SpotifyError as e:
            log.warning("availability of new songs: %s", e)
        after = unsearched(con)
    finally:
        con.close()
    if after:
        run.after.add("search_new")
    new = len(after - before)
    return message + (f"; {new} new songs to search" if new else "")


def search_new(run: "Run") -> str:
    """The songs never searched: the library first (the same recording under other names is linked), then
    Soulseek, with the ones that come meanwhile; a miss starts the fallback at once."""
    parts = []
    con = run.connect()
    try:
        catalog.refresh(con, run.paths.tracks)
        if linked := recordings.link_isrc(con, run.paths):
            catalog.match_songs(con)
            parts.append(f"{linked} linked by ISRC")
        songs = _new(con)
    finally:
        con.close()
    if not songs:
        return "; ".join(parts) or "no new songs"
    parts.append(_search(run, songs, "search", new=True))
    return "; ".join(parts)


def sweep(run: "Run") -> str:
    """The songs found nowhere, again: each daily, weekly after WEEKLY_AFTER misses; by hand every one. Then YouTube
    and SoundCloud (fallback), for the songs due there."""
    con = run.connect()
    try:
        catalog.refresh(con, run.paths.tracks)
        if recordings.link_isrc(con, run.paths):
            catalog.match_songs(con)
        now, missing = time.time(), _for(run, con, _missing(con))
        by_hand = run.trigger == "manual"
        songs = [r for r in missing if by_hand or now >= next_search(r["tries"], r["last_try"])]
        if songs or fallback_songs(con):  # (also when Soulseek is down)
            run.after.add("fallback")
    finally:
        con.close()
    if not songs:
        return f"{len(missing)} missing songs, none due" if missing else "no missing songs"
    return _search(run, songs, "search")


def upgrade(run: "Run") -> str:
    return _upgrade(run, everything=False)


def upgrade_all(run: "Run") -> str:
    """_upgrade for every lossy song, whatever its wait."""
    return _upgrade(run, everything=True)


def _upgradable(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """The songs _upgrade searches, with their tries, the longest waiting first."""
    return con.execute(
        "SELECT s.*, coalesce(u.tries, 0) AS tries, coalesce(u.last_try, 0) AS last_try FROM wanted s "
        "JOIN files f ON f.path = s.file LEFT JOIN upgrades u ON u.song_key = s.key "
        f"WHERE f.quality != 'lossless' AND NOT s.close_match AND s.service != '{catalog.LOCAL}' "
        f"AND s.key NOT IN ({origin.BEST}) AND ({SEARCHED} OR NOT EXISTS "
        "(SELECT 1 FROM wanted o WHERE o.service != 'soundcloud' AND o.file = s.file)) ORDER BY last_try"
    ).fetchall()


def _upgrade(run: "Run", everything: bool) -> str:
    """FLAC-only search for wanted songs whose copy is not genuine lossless, each after UPGRADE_WAIT, the
    longest waiting first, at most upgrade_batch per run (or what a run that gave way left). A SoundCloud
    song's FLAC waits in Review (Fetcher.attempt), and the song is not searched while it does; one whose
    file a Spotify or YouTube song has is upgraded as that one. Not upgraded: close matches (a FLAC found
    would be the song, not the version taken), the artist's own release (origin.BEST) and unreleased songs."""
    con = run.connect()
    try:
        catalog.refresh(con, run.paths.tracks)
        rows = _upgradable(con)
        with con:  # songs that are lossless now or left every list
            con.execute(
                "DELETE FROM upgrades WHERE song_key NOT IN (SELECT s.key FROM wanted s JOIN files f "
                "ON f.path = s.file WHERE f.quality != 'lossless')"
            )
        rows = run.todo(rows)
        batch = run.budget or (len(rows) if everything else options.get(con, options.Soulseek).upgrade_batch)
        waits = review.waiting(con, run.paths.music)
    finally:
        con.close()
    now, seen, songs = time.time(), set(), []
    by_hand = everything or run.trigger == "manual"  # Run now: whatever their wait (the batch still counts)
    for r in rows:
        if r["key"] in waits:
            continue  # a FLAC of it waits for your answer
        if r["file"] not in seen and (by_hand or due(r["tries"], r["last_try"], *UPGRADE_WAIT, now)):
            seen.add(r["file"])
            songs.append(r)
    run.say(f"{len(rows)} lossy songs, {len(songs[:batch])} searched now")
    if not songs:
        return f"{len(rows)} lossy songs, none due"
    return _search(run, songs[:batch], "upgrade")


# ---------------------------------------------------------------- search fallback (home IP)


def fallback(run: "Run") -> str:
    """Songs Soulseek did not find, and SoundCloud songs SoundCloud hands out to nobody: YouTube, then
    SoundCloud (_fallback_song), each song at most once a week (a day after a failing site cut it short), the
    ones never tried first."""
    con = run.connect()
    try:
        catalog.refresh(con, run.paths.tracks)
        songs = run.todo(_for(run, con, fallback_songs(con, everything=run.trigger == "manual")))
        token = sc_api.any_token(con, run.vault)
    finally:
        con.close()
    if not songs:
        return "none due"
    ydl = ytdlp.YtDlp(run.data / "ytdlp", token)
    added = kept = linked = 0
    down: set[str] = set()  # sites whose search failed this run: left out for the rest of it
    for n, row in enumerate(songs, 1):
        if run.ending(n, len(songs)):
            break
        if down >= set(SITES):  # (not run.left: that would resume it at once, and ask both sites again)
            run.note("YouTube and SoundCloud searches fail: the rest waits for the next run")
            break
        want = Want.of(row)
        run.say(f"{run.of(n, len(songs))}: {want.artist} – {want.title}", n - 1, len(songs))
        con = run.connect()
        try:
            listed = row["url"] if row["service"] == "youtube" else None
            track(run, want.key, "youtube")  # (its first site)
            strict = row["service"] != "soundcloud"
            try:
                action, report = _fallback_song(run, con, ydl, want, row["tries"], strict, listed, down)
            except Exception:
                _stamp_fallback(con, want.key, None)  # (else it comes first in every run, and fails it)
                raise
            if run.stop.is_set():
                break  # (stopped mid-search: the report is not what the sites said)
            whole = not any(isinstance(v, dict) and v.get("failed") for v in report.values())
            done = whole or action in FOUND or action == "mismatch"
            _stamp_fallback(con, want.key, report)  # cut short: its failed site makes it due in a day
        finally:
            con.close()
            track(run, want.key, None)  # (after the stamp, as in _search)
        run.handled.add(want.key)
        if not done:
            continue  # a search a failing site cut short: tried again a day later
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


SITES = {"youtube": "YouTube", "soundcloud": "SoundCloud"}  # the fallback's sites, in order
RETRY = 86400  # a fallback try a failing site cut short is due again a day later, not a week
# the due cutoff (args: a day's, a week's): a day for a try cut short (a site's "failed" in its report)
CUT_SHORT = "CASE WHEN a.fallback_result LIKE '%\"failed\":%' THEN ? ELSE ? END"


def fallback_songs(con: sqlite3.Connection, everything: bool = False) -> list[sqlite3.Row]:
    """The missing songs due on YouTube and SoundCloud (`everything`: whatever their wait), one per recording."""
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
    """Note a fallback try of a song now, and what it found (None: as was)."""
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
    """Search YouTube, then SoundCloud, and file the first result that passes the checks. A YouTube song's
    own video (`listed`) comes first, as the song (it is, by its list) when it is as long. Failing all, the
    result closest in length that names exactly this song (an official video often has its own edit) is
    kept for review: only a listener can tell; not while one waits there, nor once discarded. The result
    is lossy: the FLAC upgrade looks for a FLAC 12 h later. Returns the action and, per site, what the
    search saw ({"failed": why} for a site whose search failed: it joins `down`, left out from then on)."""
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
            e, share = edit  # by its audio, a library song's other edit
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
        found["url"] = r["url"]  # the page, for the DOWNLOAD tag
        checks = {"strict": True, "probable": strict_probable, "tries": tries}
        action, dest = filing.file_into(con, run.paths, prepared.path, want, source, **found, **checks)
        if dest and action in ("new", "upgrade"):
            filed(run, con, dest, want)
            with con:  # lossy: the FLAC upgrade's first search 12 h from now (Soulseek just had nothing)
                sql = "INSERT OR REPLACE INTO upgrades (song_key, tries, last_try) VALUES (?, 1, ?)"
                con.execute(sql, (want.key, int(time.time())))
        return action, ""

    # words only: "Was!?!?" finds nothing
    query = " ".join(re.findall(r"[\w']+", f"{want.artist} {rules.release_title(want.title)}"))
    queries = {"youtube": [f'{query} "Provided to YouTube"', query], "soundcloud": [query]}  # releases' own audio first
    wanted = 0 if rules.mix_cut(want.title) else want.length
    before = filing.rejected_before(con, want.key)
    report: dict = {}
    others = []  # (how far off, site, result): the song by name, another length
    own = _video(ydl, listed, run.stop) if listed and "youtube" not in down else None
    named = own | {"title": f"{want.artist} - {want.title}", "uploader": want.artist} if own else {}
    fits = own and (not wanted or abs(own["duration"] - wanted) <= 3)
    if fits and not filing.was_rejected(before, named["title"], own["duration"]):
        action, detail = fetch("youtube", named)
        report["listed"] = [own["title"], action, detail]
        if action in FOUND:
            return action, report
        own = None  # tried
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
        results: dict[str, dict] = {}  # (the listed video first, with its metadata)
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
    """A video as a search result: {url, title, uploader, duration, info (its metadata: fetch asks no more)};
    None if it does not play."""
    meta = ydl.meta(url, stop)
    if not meta or not meta.get("formats"):
        return None
    uploader = meta.get("uploader") or meta.get("channel") or ""
    found = {"url": url, "title": meta.get("title") or "", "uploader": uploader, "duration": meta.get("duration") or 0}
    return found | {"info": meta}


def _video_id(url: str) -> str:
    """A result's video, however its address is written (a search lists https://www.youtube.com/watch?v=)."""
    return (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("v") or [url])[0]


def _other_length(want: Want, path: str, seconds: float | None, wanted: float) -> bool:
    """A result that names exactly the song but is another length (from 2/3 to 1.5 times as long)."""
    if not (wanted and seconds and 2 / 3 <= seconds / wanted <= 1.5):
        return False
    return rules.prejudge(want.artist, want.title, path, seconds, 0)[:2] == (rules.ACCEPT, 0)
