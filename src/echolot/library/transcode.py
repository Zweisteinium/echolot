"""Songs made smaller for a slow line (Streaming quality, web/player.py): Opus at 160 or 96 kbps, made by
Echolot's ffmpeg into a cache in the data folder. An entry's name comes from its file, the file's version (size
and change time) and the bitrate, so a file once changed never plays an old copy. Each copy is made once, at most
PARALLEL at a time. While ffmpeg makes it, it streams as Ogg (grow), which browsers play as it grows. The whole
copy is WebM with its index in front: a jump in it is one request, where an Ogg file takes some five one after
another (measured on a 1 Mbit/s line: 2 s against 5 s). A copy nobody waits for any more is dropped. The cache
keeps the copies played last, at most CACHE_BYTES."""

import asyncio
import contextlib
import functools
import hashlib
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

log = logging.getLogger(__name__)

RATES = {"160": 160, "96": 96}  # the player's q -> kbps (High, Data saver)
LOSSY = {".mp3", ".m4a", ".opus", ".ogg"}
NEAR = 1.1  # a lossy file up to this much above the bitrate plays as it is: lossy to lossy would save next to nothing
PARALLEL = 3  # ffmpeg runs at a time (a song takes some 2 s of one core)
CACHE_BYTES = 5 * 1024**3  # some 950 songs at 160 kbps
TRIM = 0.9  # a full cache is trimmed to this share of it, so it is not trimmed after every song
GRACE_S = 3.0  # a copy nobody has waited for this long is dropped (a browser may ask again in between)
FAILED_S = 3600.0  # a file ffmpeg failed on plays as it is for this long
RUN_S = 900.0  # ffmpeg's longest run (a 2 h set takes some 65 s)
WAIT_S = 120.0  # how long a request waits for a copy to be whole
CHUNK = 64 * 1024
FOLDER = "transcodes"


@dataclass(eq=False)
class Job:
    """A copy ffmpeg makes: `part` (Ogg) while it writes, then `final` (WebM), the same sound."""

    source: Path
    final: Path
    kbps: int
    finished: threading.Event = field(default_factory=threading.Event)
    failed: bool = False
    dropped: bool = False
    wanted: int = 0  # the requests waiting for it or reading it now
    proc: subprocess.Popen | None = None
    part: Path = field(init=False)  # (its own: a dropped job's ffmpeg may still be stopping beside the next one)

    def __post_init__(self) -> None:
        self.part = self.final.with_name(f"{self.final.stem}.{secrets.token_hex(4)}.ogg.part")

    def written(self) -> int:
        try:
            return self.part.stat().st_size
        except FileNotFoundError:
            return 0


_lock = threading.Lock()
_jobs: dict[Path, Job] = {}
_slots = threading.BoundedSemaphore(PARALLEL)
_failed: dict[Path, float] = {}  # entry -> when ffmpeg failed on it
_totals: dict[Path, int] = {}  # cache folder -> its bytes, counted once and then kept up


@functools.cache
def available() -> bool:
    return shutil.which("ffmpeg") is not None


def target(path: Path, q: str, kbps: int | None) -> int | None:
    """The bitrate the file streams at for the player's `q`, None for the file itself: Original, a lossy file at or
    near the bitrate already, and without ffmpeg."""
    rate = RATES.get(q)
    if rate is None or not available():
        return None
    if path.suffix.lower() in LOSSY and kbps and kbps <= rate * NEAR:
        return None
    return rate


def entry(folder: Path, path: Path, kbps: int) -> Path:
    """The copy's place: named by the file, its version and the bitrate."""
    st = path.stat()
    digest = hashlib.sha256(f"{path}\0{st.st_size}\0{st.st_mtime_ns}".encode()).hexdigest()[:32]
    return folder / FOLDER / f"{digest}-{kbps}.webm"


def offer(folder: Path, path: Path, kbps: int) -> Path | Job | None:
    """The file's copy at `kbps`: its whole file, else the job that makes it (started here if none runs), None
    where ffmpeg failed on the file lately (it plays as it is)."""
    final = entry(folder, path, kbps)
    with _lock:
        job = _jobs.get(final)
        if job is not None:
            return job
        if final.is_file():
            _used(final)
            return final
        if time.monotonic() - _failed.get(final, -FAILED_S) < FAILED_S:
            return None
        final.parent.mkdir(parents=True, exist_ok=True)
        _first_look(final.parent)
        job = _jobs[final] = Job(path, final, kbps)
        job.part.touch()  # (a reader opens it at once: ffmpeg writes into this same file)
    threading.Thread(target=_make, args=(job,), name="transcode", daemon=True).start()
    return job


def _used(final: Path) -> None:
    """Marks a copy as played now: the last played stay (its access time, so its change time and ETag stay)."""
    with contextlib.suppress(OSError):
        os.utime(final, (time.time(), final.stat().st_mtime))


def _make(job: Job) -> None:
    with _slots:
        ok, said = False, ""
        if not job.dropped:
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(job.source), "-map", "0:a:0", "-map_metadata"]
            cmd += ["-1", "-c:a", "libopus", "-b:a", f"{job.kbps}k", "-flush_packets", "1", "-f", "ogg", str(job.part)]
            try:
                quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL}
                job.proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, **quiet)
                said = job.proc.communicate(timeout=RUN_S)[1].decode(errors="replace").strip()
                ok = job.proc.returncode == 0
            except subprocess.TimeoutExpired:
                job.proc.kill()
                job.proc.communicate()
                said = "took too long"
            except OSError as e:
                said = str(e)
    remuxed = _remux(job.part, job.final) if ok and not job.dropped else None
    with _lock:  # (only the job's own files: a dropped job's final name may be a newer job's copy by now)
        ok = remuxed is not None and not job.dropped
        if ok:
            remuxed.replace(job.final)
        elif remuxed is not None:
            remuxed.unlink(missing_ok=True)
        job.part.unlink(missing_ok=True)  # (a reader has it open: it reads on)
        if not ok and not job.dropped:
            _failed[job.final] = time.monotonic()
            log.warning("streaming copy of %s failed: %s", job.source.name, said[-300:] or "no output")
        job.failed = not ok
        if _jobs.get(job.final) is job:
            del _jobs[job.final]
        if ok:
            _grew(job.final.parent, job.final.stat().st_size)
        job.finished.set()


def remux_command(ogg: Path, out: Path) -> list[str]:
    """ffmpeg's arguments that put the Ogg copy's sound as it is into WebM, its index (cues) in front."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(ogg), "-map", "0:a:0", "-c", "copy"]
    return [*cmd, "-cues_to_front", "1", "-f", "webm", str(out)]


def _remux(ogg: Path, final: Path) -> Path | None:
    """The Ogg copy as WebM with its index in front (some 0.1 s): its own part beside `final`, None if it failed."""
    part = final.with_name(f"{final.stem}.{secrets.token_hex(4)}.webm.part")
    try:
        done = subprocess.run(remux_command(ogg, part), capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("streaming copy of %s not remuxed: %s", ogg.name, e)
        part.unlink(missing_ok=True)
        return None
    if done.returncode:
        log.warning("streaming copy of %s not remuxed: %s", ogg.name, done.stderr.decode(errors="replace")[-300:])
        part.unlink(missing_ok=True)
        return None
    return part


@contextlib.contextmanager
def waiting(job: Job) -> Iterator[Job]:
    """A request that waits for the copy or reads it: the job runs on while one does."""
    with _lock:
        job.wanted += 1
    try:
        yield job
    finally:
        _release(job)


def _release(job: Job) -> None:
    with _lock:
        job.wanted -= 1
        idle = job.wanted == 0 and not job.finished.is_set()
    if idle:
        timer = threading.Timer(GRACE_S, _drop_unwanted, (job,))
        timer.daemon = True
        timer.start()


def _drop_unwanted(job: Job) -> None:
    """A copy nobody waits for: ffmpeg stops, its part goes (_make)."""
    with _lock:
        if job.wanted or job.finished.is_set():
            return
        job.dropped = True
        if _jobs.get(job.final) is job:
            del _jobs[job.final]
        proc = job.proc
    if proc is not None and proc.poll() is None:
        proc.kill()


def opened(job: Job) -> BinaryIO | None:
    """The copy as ffmpeg writes it, to read while it grows: None once it is whole."""
    try:
        return job.part.open("rb")
    except FileNotFoundError:
        return None


async def grow(job: Job, f: BinaryIO) -> AsyncIterator[bytes]:
    """The copy (opened) from its first byte, as ffmpeg writes it, to its end. A copy that failed breaks off: the
    browser sees an error, not a short song."""
    with waiting(job), f:
        while True:
            whole = job.finished.is_set()  # (asked before the read: what was written by then is read)
            if data := f.read(CHUNK):
                yield data
            elif job.failed or job.dropped:
                raise OSError(f"streaming copy of {job.source.name} failed")
            elif whole:
                return
            else:
                await asyncio.sleep(0.04)


def _first_look(cache: Path) -> None:
    """Once per cache folder: its size, and the parts a stopped server left."""
    if cache in _totals:
        return
    total = 0
    for e in os.scandir(cache):
        if e.name.endswith(".part"):  # (before the first job of this server)
            os.unlink(e.path)
        elif e.name.endswith(".webm"):
            total += e.stat().st_size
    _totals[cache] = total


def _grew(cache: Path, size: int) -> None:
    """A copy more (under the lock): past CACHE_BYTES the copies played longest ago go."""
    _totals[cache] = _totals.get(cache, 0) + size
    if _totals[cache] <= CACHE_BYTES:
        return
    found = [(e.stat().st_atime, e.stat().st_size, e.path) for e in os.scandir(cache) if e.name.endswith(".webm")]
    total = sum(size for _, size, _ in found)
    for _, size, name in sorted(found):
        if total <= CACHE_BYTES * TRIM:
            break
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)
        total -= size
    _totals[cache] = total
