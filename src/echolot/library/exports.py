"""A list's songs as a zip to download, in the format and quality the user picks (web/exports).

The export job makes the zips one after another: the list's songs in the library, in its order, each as
"<n> - <artist> - <title>.<ext>" with its tags, lyrics and cover, an .m3u8 in that order and the list's cover,
in a folder named after the list. A file already in that format and no bigger than asked goes in as it is; so
does a lossy file for a lossless format (encoding it would only make it bigger). The zip before of the same
list and preset gives its unchanged songs. The encoders run at the lowest priority, as many at a time as fit
under the CPU share the settings allow (options.Exports), counting what everything else on the machine uses.
A zip can come in parts of at most 4 GB, for FAT32 sticks.

Zips live in <music>/exports/<id>/ (Navidrome skips the folder) until they expire: kept days after they are
made, or until their link ends if that is later. A link works without login; its token is in the vault.
"""

import contextlib
import dataclasses
import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import zipfile
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echolot.library import audio, catalog, combined, playlists, tagging
from echolot.library.rules import clean_name
from echolot.settings import options
from echolot.settings.vault import Vault

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

log = logging.getLogger(__name__)
FOLDER = "exports"  # in the music folder
PART = 4_000_000_000  # bytes: the most a part may hold, under FAT32's 4 GiB
BUSY = threading.Event()  # the export job runs (the upkeep starts it only when it does not)
LINK = "export_link:{}"  # the vault's name of an export's link token
TMP = ".tmp-"  # a file being written in the work folder
TICK = 3.0  # seconds between looks at the encoders (progress, pace, stop)
COPY_RATE = 100e6  # bytes a second the zipping reads and writes on one disk (for the estimate)


@dataclass(frozen=True)
class Format:
    label: str
    ext: str
    args: tuple[str, ...]  # ffmpeg: encoder and container
    speed: int  # times real time on one core (an i3-10105F; for the estimate)
    same: tuple[str, ...]  # the codecs a file goes in as it is
    qualities: tuple[tuple[str, str], ...]  # (value, label); none: the files as they are
    default: str
    hint: str
    lossless: bool = False


def _kbps(*rates: int) -> tuple[tuple[str, str], ...]:
    return tuple((str(k), f"{k} kbps") for k in rates)


AS_IS = (("same", "As in the library"), ("cd", "CD quality: 16 bit, 44.1 kHz"))
LOSSY_KEPT = "Lossy songs stay as they are."
FORMATS = {
    "opus": Format(
        "Opus",
        "opus",
        ("-c:a", "libopus", "-f", "opus"),
        90,
        ("opus",),
        _kbps(96, 128, 160, 192, 256, 320),
        "256",
        "The best sound for its size. Most apps and phones play it, some cars don't.",
    ),
    "mp3": Format(
        "MP3",
        "mp3",
        ("-c:a", "libmp3lame", "-f", "mp3"),
        60,
        ("mp3",),
        (*_kbps(128, 192, 256, 320), ("v0", "VBR V0, about 245 kbps"), ("v2", "VBR V2, about 190 kbps")),
        "320",
        "Plays everywhere, also in old cars and players.",
    ),
    "aac": Format(
        "AAC",
        "m4a",
        ("-c:a", "aac", "-f", "ipod"),
        40,
        ("aac",),
        _kbps(128, 192, 256, 320),
        "256",
        "For Apple devices and iTunes.",
    ),
    "vorbis": Format(
        "Ogg Vorbis",
        "ogg",
        ("-c:a", "libvorbis", "-f", "ogg"),
        75,
        ("vorbis",),
        _kbps(128, 192, 256, 320),
        "256",
        "Opus' older sibling, for players without Opus.",
    ),
    "flac": Format(
        "FLAC",
        "flac",
        ("-c:a", "flac", "-f", "flac"),
        500,
        ("flac",),
        AS_IS,
        "same",
        f"Lossless. {LOSSY_KEPT}",
        lossless=True,
    ),
    "alac": Format(
        "ALAC",
        "m4a",
        ("-c:a", "alac", "-f", "ipod"),
        250,
        ("alac",),
        AS_IS,
        "same",
        f"Lossless, for Apple devices. {LOSSY_KEPT}",
        lossless=True,
    ),
    "wav": Format(
        "WAV",
        "wav",
        ("-f", "wav"),
        1000,
        (),
        AS_IS,
        "same",
        f"Uncompressed, for DJ software. About twice the size of FLAC. {LOSSY_KEPT}",
        lossless=True,
    ),
    "aiff": Format(
        "AIFF",
        "aiff",
        ("-f", "aiff", "-write_id3v2", "1"),
        1000,
        (),
        AS_IS,
        "same",
        f"Uncompressed, for DJ software and Apple. {LOSSY_KEPT}",
        lossless=True,
    ),
    "original": Format("Original files", "", (), 0, (), (), "", "Each song as it is in your library.", lossless=True),
}
DEFAULT = "opus:256"
VBR = {"v0": 245, "v2": 190}  # MP3's VBR levels, their usual kbps
PCM = {"wav": "pcm_s{}le", "aiff": "pcm_s{}be"}
CD = {"flac": "s16", "alac": "s16p", "wav": "s16", "aiff": "s16"}  # the 16-bit sample format each takes
# what ffmpeg adds of its own: dropped, the tags come from the file (_tag)
JUNK = {
    "vorbis": {"encoder", "compatible_brands", "major_brand", "minor_version", "handler_name", "vendor_id", "language"},
    "id3": {"TSSE", "TXXX:USLT", "TXXX:isrc", "TXXX:ISRC", "TXXX:LYRICS", "TXXX:lyrics"},
    "mp4": {"\xa9too"},
}


def parse(preset: str) -> tuple[str, str]:
    """'opus:256' -> ('opus', '256'); ValueError if it is none of FORMATS' presets."""
    name, _, quality = preset.partition(":")
    fmt = FORMATS.get(name)
    if fmt is None or (quality not in dict(fmt.qualities) if fmt.qualities else quality):
        raise ValueError(f"no such preset: {preset}")
    return name, quality


def label(preset: str) -> str:
    """Opus 256k, MP3 VBR V0, FLAC, FLAC CD quality, Original files."""
    name, quality = parse(preset)
    fmt = FORMATS[name]
    if not quality or quality == "same":
        return fmt.label
    if quality == "cd":
        return f"{fmt.label} CD quality"
    return f"{fmt.label} VBR {quality.upper()}" if quality in VBR else f"{fmt.label} {quality}k"


@dataclass
class Entry:
    """A song of an export: its name in the zip and how it gets there."""

    name: str
    song: str  # songs.key
    file: str  # files.path
    sig: str  # the file's size and time: a later export takes the encoding while they stay
    how: str  # copy (the file as it is) or encode
    kbps: int  # a lossy file's encoding: at most its own rate (0: the preset's)
    seconds: float
    size: int  # the file's bytes
    label: str  # "Artist - Title", for the .m3u8
    part: int = 0  # the zip it went into


SONGS = (
    "SELECT s.key, s.artist, s.title, s.length, f.path, f.size, f.mtime, f.duration, f.kbps, f.quality "
    "FROM {} ls JOIN songs s ON s.key = ls.song_key JOIN files f ON f.path = s.file ORDER BY ls.position"
)
WAITING = "SELECT id FROM exports WHERE state IN ('waiting', 'running') ORDER BY id"
RUNNING = "UPDATE exports SET state = 'running', plan = ?, songs = ?, started = coalesce(started, ?) WHERE id = ?"


def codec(path: str, quality: str | None) -> str:
    ext = path.rsplit(".", 1)[-1].lower()
    if ext == "m4a" and quality == "lossless":
        return "alac"
    return catalog.CODECS.get(ext, ext)


def _how(name: str, quality: str, source: str, lossy: bool, kbps: int) -> tuple[str, int]:
    """(copy or encode, the bitrate a lossy file is encoded at: never above its own; 0: the preset's)."""
    fmt = FORMATS[name]
    if not fmt.qualities:
        return "copy", 0
    if fmt.lossless:
        return ("copy", 0) if lossy or (quality == "same" and source in fmt.same) else ("encode", 0)
    want = VBR.get(quality) or int(quality)
    if lossy and source in fmt.same and kbps <= want * 1.05:
        return "copy", 0
    if lossy and quality not in VBR:
        rates = [int(v) for v, _ in fmt.qualities if v.isdigit()]
        return "encode", min(want, next((r for r in rates if r >= kbps), rates[-1]))
    return "encode", 0


def _cut(stem: str, most: int = 150) -> str:
    """A name short enough for every file system (255 bytes, with room for the folder's)."""
    while len(stem.encode()) > most:
        stem = stem[:-1]
    return stem.rstrip(" .")


def plan(con: sqlite3.Connection, key: str, preset: str) -> list[Entry]:
    """The list's songs in the library, in its order, each file once."""
    name, quality = parse(preset)
    seen: set[str] = set()
    table, arg = combined.rows(con, key)
    rows = [r for r in con.execute(SONGS.format(table), (arg,)) if not (r["path"] in seen or seen.add(r["path"]))]
    width = max(2, len(str(len(rows))))
    out = []
    for n, r in enumerate(rows, 1):
        lossy = (r["quality"] or "").startswith("lossy")
        how, kbps = _how(name, quality, codec(r["path"], r["quality"]), lossy, r["kbps"])
        ext = r["path"].rsplit(".", 1)[-1].lower() if how == "copy" else FORMATS[name].ext
        stem = _cut(f"{n:0{width}d} - {clean_name(r['artist'])} - {clean_name(r['title'])}")
        sig, title = f"{r['size']}:{r['mtime']}", f"{r['artist']} - {r['title']}"
        seconds = r["duration"] or r["length"] or 0
        out.append(Entry(f"{stem}.{ext}", r["key"], r["path"], sig, how, kbps, seconds, r["size"], title))
    return out


def workers(share: int) -> int:
    """The most encoders at a time: the share of the machine's threads."""
    return max(1, int((os.cpu_count() or 1) * share / 100))


def speedup(n: int) -> float:
    """How many encoders' work n at a time get done: a core's second thread adds little (measured on 4 cores,
    8 threads: 4 at a time 3.1, 6 at a time 3.5)."""
    cores = max(1, (os.cpu_count() or 1) // 2)
    return max(1.0, 0.77 * min(n, cores) + 0.2 * max(0, n - cores))


def estimate(entries: list[Entry], preset: str, share: int) -> tuple[int, float]:
    """(bytes, seconds) the zip about takes."""
    name, quality = parse(preset)
    fmt, size, work = FORMATS[name], 0.0, 0.0
    for e in entries:
        if e.how == "copy":
            size += e.size
            continue
        work += e.seconds / fmt.speed
        if not fmt.lossless:
            size += e.seconds * (e.kbps or VBR.get(quality) or int(quality)) * 125
        elif quality == "cd":
            size += e.seconds * 176_400 * (0.6 if name in ("flac", "alac") else 1)
        else:  # a FLAC's audio, encoded again or unpacked
            size += e.size * (1.05 if name in ("flac", "alac") else 1.7)
    return int(size), work / speedup(workers(share)) + size / COPY_RATE


# encoding


def _info(path: Path) -> tuple[int, int]:
    """(sample rate, bits) of a file; 0 where unknown."""
    from mutagen import File

    try:
        info = File(path).info
    except Exception:
        return 0, 0
    return getattr(info, "sample_rate", 0) or 0, getattr(info, "bits_per_sample", 0) or 0


def command(src: Path, dest: Path, name: str, quality: str, kbps: int) -> list[str]:
    """ffmpeg's arguments for one file: the audio, the tags it maps (an Ogg file keeps them in its stream)."""
    fmt = FORMATS[name]
    tags = "0:s:a:0" if src.suffix.lower() in (".ogg", ".opus") else "0"
    args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-map_metadata", tags]
    rate, bits = _info(src)
    if not fmt.lossless:
        args += ["-q:a", quality[1]] if quality in VBR else ["-b:a", f"{kbps or int(quality)}k"]
        if rate > 48000 and name != "opus":  # (Opus is 48 kHz always)
            args += ["-af", f"aresample={44100 if rate % 44100 == 0 else 48000}:resampler=soxr"]
    elif quality == "cd":
        args += ["-af", f"aresample=44100:resampler=soxr:osf={CD[name]}:dither_method=triangular"]
        args += ["-c:a", PCM[name].format(16)] if name in PCM else ["-sample_fmt", CD[name]]
    elif name in PCM:
        args += ["-c:a", PCM[name].format(bits if bits in (16, 24, 32) else 16)]
    return [*args, *fmt.args, str(dest)]


def _drop_junk(dest: Path) -> None:
    """Drop what ffmpeg adds of its own (its name, keys of the file's container, misnamed copies)."""
    m = tagging._raw(dest)
    if m is None or m.tags is None:
        return
    junk = JUNK[tagging._kind(m.tags)]
    gone = [k for k in list(m.tags.keys()) if k in junk]
    for k in gone:
        del m.tags[k]
    if gone:
        m.save()


def _tag(src: Path, dest: Path) -> None:
    """The file's tags, lyrics and cover on its encoding: ffmpeg's mapping misses some (the ISRC in M4A,
    lyrics in MP3, every tag in WAV). MP3 gets ID3v2.3, which old players and cars read."""
    _drop_junk(dest)
    have = tagging.read(src)
    if have["artists"] or have["title"]:
        album = have["album"] or None
        tags = tagging.Tags(have["artists"], have["albumartist"], have["title"], album, have["sources"])
        tags.download, tags.facts = have["download"], have["facts"]
        tagging.write(dest, tags)
    if lyrics := audio.read_lyrics(src):
        audio.write_lyrics(dest, lyrics)
    if cover := audio.picture(src):
        audio.embed_cover(dest, cover, replace=True)
    if dest.suffix == ".mp3":
        from mutagen.id3 import ID3

        ID3(dest).save(dest, v2_version=3)


def encode(src: Path, dest: Path, preset: str, kbps: int = 0) -> None:
    """Encode one file at the lowest priority, through a temporary name (a stopped encoding leaves none);
    subprocess.CalledProcessError or OSError if it fails."""
    name, quality = parse(preset)
    tmp = dest.with_name(f"{TMP}{dest.name}")  # (its extension stays: mutagen goes by it too)
    nice = ["nice", "-n", "19"] if shutil.which("nice") else []
    try:
        subprocess.run([*nice, *command(src, tmp, name, quality, kbps)], check=True, capture_output=True, timeout=3600)
        _tag(src, tmp)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


class Pace:
    """How many encoders may run: the CPU share less what everything else uses, at least one. Inside a
    container /proc/stat counts the whole machine and the cgroup's cpu.stat Echolot alone."""

    def __init__(self, share: int) -> None:
        self.cpus, self.share = os.cpu_count() or 1, share
        self.most = self.limit = workers(share)
        self._last = self._sample()

    @staticmethod
    def _sample() -> tuple[float, float, float, float] | None:
        """(busy, total) jiffies of the machine, Echolot's CPU seconds, the time."""
        try:
            fields = [int(v) for v in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
            usage = Path("/sys/fs/cgroup/cpu.stat").read_text().split("\n", 1)[0].split()
            if usage[0] != "usage_usec":
                return None
            own = int(usage[1]) / 1e6
        except (OSError, ValueError, IndexError):
            return None
        return sum(fields) - fields[3] - fields[4], sum(fields), own, time.monotonic()

    def update(self) -> int:
        now = self._sample()
        if now and self._last and now[1] > self._last[1] and now[3] > self._last[3]:
            busy = (now[0] - self._last[0]) / (now[1] - self._last[1]) * self.cpus
            own = (now[2] - self._last[2]) / (now[3] - self._last[3])
            others = max(0.0, busy - own)
            self.limit = max(1, min(self.most, int(self.cpus * self.share / 100 - others)))
        self._last = now
        return self.limit


# the job


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def folder(music: Path, export_id: int | None = None) -> Path:
    """The exports folder (made, Navidrome told to skip it), or one export's."""
    root = music / FOLDER
    if not (ignore := root / ".ndignore").exists():
        root.mkdir(parents=True, exist_ok=True)
        ignore.write_text("")
    return root if export_id is None else root / str(export_id)


def _entries(text: str | None) -> list[Entry]:
    return [Entry(**e) for e in json.loads(text or "[]")]


def _dump(entries: list[Entry]) -> str:
    return json.dumps([dataclasses.asdict(e) for e in entries], ensure_ascii=False)


def gb(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{max(1, round(size / 1e6))} MB"


class Stopped(Exception):
    """The export was deleted while it ran."""


def run(job: "Run") -> str:
    """The export job: the waiting exports, oldest first."""
    made: list[str] = []
    BUSY.set()
    try:
        while not (job.stop.is_set() or job.give_way.is_set()):
            con = job.connect()
            try:
                row = con.execute(WAITING).fetchone()
            finally:
                con.close()
            if row is None:
                break
            if said := make(job, row["id"]):
                made.append(said)
        if job.give_way.is_set() and not job.stop.is_set():
            job.left = 1  # (it goes on after the pause: Worker.resume)
    finally:
        BUSY.clear()
    return "; ".join(made) or ("gave way" if job.left else "nothing waits")


def make(job: "Run", export_id: int) -> str:
    """One export: plan it (once), take what the one before has, encode the rest, zip it."""
    con = job.connect()
    try:
        row = con.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
        if row is None:  # (deleted a moment ago)
            return ""
        settings = options.get(con, options.Exports)
        cover_url = con.execute("SELECT cover_url FROM lists WHERE key = ?", (row["list_key"],)).fetchone()
        try:
            entries = _entries(row["plan"]) if row["plan"] else plan(con, row["list_key"], row["preset"])
        except ValueError as e:  # (a preset no longer known)
            return _fail(job, export_id, settings.keep_days, str(e))
        before = _before(con, row)
        with con:
            con.execute(RUNNING, (_dump(entries), len(entries), _now(), export_id))
    finally:
        con.close()
    where = folder(job.paths.music, export_id)
    try:
        parts, kept, missed = _build(job, row, entries, before, settings.cpu, cover_url[0] if cover_url else None)
    except Stopped:
        shutil.rmtree(where, ignore_errors=True)
        return f"{row['title']}: deleted while it ran"
    except Unfinished as e:
        return _fail(job, export_id, settings.keep_days, str(e)) if str(e) else f"{row['title']}: goes on later"
    except Exception as e:
        log.exception("export %s", export_id)
        return _fail(job, export_id, settings.keep_days, f"It stopped: {e}")
    total = sum(p.stat().st_size for p in parts)
    note = f"{len(missed)} could not be added: {', '.join(missed[:5])}" if missed else ""
    con = job.connect()
    try:
        link = con.execute("SELECT link_until FROM exports WHERE id = ?", (export_id,)).fetchone()
        expires = (datetime.now() + timedelta(days=settings.keep_days)).isoformat(timespec="seconds")
        done = {"finished": _now(), "expires": max(expires, (link and link[0]) or ""), "size": total}
        done |= {"parts": len(parts), "done": len(kept), "songs": len(kept), "message": note, "plan": _dump(kept)}
    finally:
        con.close()
    try:
        _set(job, export_id, state="ready", **done)
    except Stopped:
        shutil.rmtree(where, ignore_errors=True)
        return f"{row['title']}: deleted while it ran"
    return f"{row['title']}: {len(kept)} songs, {gb(total)}" + (f", {len(missed)} failed" if missed else "")


class Unfinished(Exception):
    """The export stops: why (it failed), or nothing (it goes on after the pause)."""


def _build(
    job: "Run", row: sqlite3.Row, entries: list[Entry], before: list, share: int, cover_url: str | None
) -> tuple[list[Path], list[Entry], list[str]]:
    """Encode what needs it into the work folder, then zip: (the zips, the songs in them, those that failed)."""
    if not entries:
        raise Unfinished("None of its songs is in the library yet.")
    where = folder(job.paths.music, row["id"])
    work = where / "work"
    work.mkdir(parents=True, exist_ok=True)
    for stale in work.glob(f"{TMP}*"):  # (an encoding cut off by a stop)
        stale.unlink()
    size, _ = estimate(entries, row["preset"], share)
    have = sum(f.stat().st_size for f in work.iterdir())
    free = shutil.disk_usage(where).free
    if free < (size - have) * 1.1 + 1e9:
        raise Unfinished(f"Not enough room on the music disk: it needs about {gb(size)}, {gb(free)} are free.")
    todo = [e for e in entries if e.how == "encode" and not (work / e.name).exists()]
    reused = _reuse(before, todo, work)
    todo = [e for e in todo if e.name not in reused]
    failed = _encode_all(job, row, todo, work, share, len(entries) - len(todo))
    if job.stop.is_set() or job.give_way.is_set():
        _set(job, row["id"], state="waiting", message="")
        raise Unfinished("")
    # (a copy's file may be gone since the plan: replaced by a FLAC, retired)
    failed |= {e.name for e in entries if e.how == "copy" and not (job.paths.tracks / e.file).is_file()}
    kept = [e for e in entries if e.name not in failed]
    if not kept:
        raise Unfinished("None of its songs could be converted.")
    job.say(f"{row['title']}: zipping")
    _set(job, row["id"], message="zipping")
    parts = _zip(where, row["title"], kept, work, job.paths.tracks, _list_cover(cover_url), bool(row["split"]))
    shutil.rmtree(work, ignore_errors=True)
    return parts, kept, [e.label for e in entries if e.name in failed]


def _set(job: "Run", export_id: int, **values: Any) -> None:
    """Change an export's fields; Stopped if it is gone (deleted while it ran)."""
    con = job.connect()
    try:
        sql = f"UPDATE exports SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?"
        with con:
            changed = con.execute(sql, (*values.values(), export_id)).rowcount
        if not changed:
            raise Stopped
    finally:
        con.close()


def _fail(job: "Run", export_id: int, keep: int, why: str) -> str:
    shutil.rmtree(folder(job.paths.music, export_id), ignore_errors=True)
    expires = (datetime.now() + timedelta(days=keep)).isoformat(timespec="seconds")
    with contextlib.suppress(Stopped):
        _set(job, export_id, state="failed", finished=_now(), expires=expires, message=why)
    return why


def _before(con: sqlite3.Connection, row: sqlite3.Row) -> list[tuple[Path, list[Entry]]]:
    """The newest finished export of the same list and preset: its zips' folder and songs."""
    old = con.execute(
        "SELECT id, plan FROM exports WHERE list_key = ? AND preset = ? AND state = 'ready' AND id != ? "
        "ORDER BY id DESC LIMIT 1",
        (row["list_key"], row["preset"], row["id"]),
    ).fetchone()
    return [(Path(str(old["id"])), _entries(old["plan"]))] if old else []


def _reuse(before: list[tuple[Path, list[Entry]]], todo: list[Entry], work: Path) -> set[str]:
    """Take the songs whose file is unchanged from the export before (its zips), into the work folder."""
    taken: set[str] = set()
    for old_id, old in before:
        old_folder = work.parent.parent / old_id
        by_file = {(e.file, e.sig, e.how, e.kbps): e for e in old if e.part}
        wanted = [(e, by_file.get((e.file, e.sig, e.how, e.kbps))) for e in todo]
        for part in sorted({o.part for _, o in wanted if o}):
            path = old_folder / f"part{part}.zip"
            try:
                with zipfile.ZipFile(path) as zf:
                    names = {Path(n).name: n for n in zf.namelist()}
                    for e, o in wanted:
                        if o and o.part == part and o.name in names:
                            tmp = work / f"{TMP}{e.name}"
                            with zf.open(names[o.name]) as r, tmp.open("wb") as w:
                                shutil.copyfileobj(r, w, 1 << 20)
                            tmp.replace(work / e.name)
                            taken.add(e.name)
            except (OSError, zipfile.BadZipFile) as err:
                log.info("export before not reused (%s): %s", path, err)
    return taken


def _encode_all(job: "Run", row: sqlite3.Row, todo: list[Entry], work: Path, share: int, ready: int) -> set[str]:
    """Encode the songs, as many at a time as Pace allows; the names that failed. Stops taking new ones when
    the job ends or gives way (the work folder keeps the finished ones); Stopped when the export is deleted."""
    pace, queue, failed = Pace(share), deque(todo), set()
    gate, finished = threading.Condition(), threading.Event()
    state = {"active": 0, "done": 0, "stop": False, "seconds": 0.0, "alive": pace.most}
    tracks, preset, total = job.paths.tracks, row["preset"], len(todo) + ready

    def one(e: Entry) -> None:
        try:
            encode(tracks / e.file, work / e.name, preset, e.kbps)
        except (OSError, subprocess.SubprocessError, ValueError) as err:
            detail = (getattr(err, "stderr", b"") or b"")[-300:].decode(errors="replace")
            log.warning("export %s: %s not converted: %s %s", row["id"], e.file, err, detail)
            failed.add(e.name)

    def worker() -> None:
        try:
            while True:
                with gate:
                    while not state["stop"] and queue and state["active"] >= pace.limit:
                        gate.wait(1)
                    if state["stop"] or not queue:
                        return
                    e = queue.popleft()
                    state["active"] += 1
                try:
                    one(e)
                finally:
                    with gate:
                        state["active"] -= 1
                        state["done"] += 1
                        state["seconds"] += e.seconds
                        gate.notify_all()
        finally:
            with gate:
                state["alive"] -= 1
                if not state["alive"]:
                    finished.set()

    for n in range(pace.most):
        threading.Thread(target=worker, name=f"export-{n}", daemon=True).start()
    began, audio_left = time.monotonic(), sum(e.seconds for e in todo)
    while not finished.wait(TICK):
        with gate:
            pace.update()
            gate.notify_all()
            done, seconds = state["done"], state["seconds"]
            state["stop"] = state["stop"] or job.stop.is_set() or job.give_way.is_set()
        elapsed = time.monotonic() - began
        left = (audio_left - seconds) * elapsed / seconds if seconds and elapsed > 10 else None
        message = f"about {max(1, round(left / 60))} min left" if left is not None else ""
        job.say(f"{row['title']}: {ready + done} of {total} songs, {pace.limit} at a time", ready + done, total)
        try:
            _set(job, row["id"], done=ready + done, message=message)
        except Stopped:
            with gate:
                state["stop"] = True
            finished.wait()
            raise
    _set(job, row["id"], done=ready + state["done"])
    return failed


def _list_cover(url: str | None) -> tuple[str, bytes] | None:
    """The list's picture for the zip ('cover.jpg' or .png), None if it has none or it can't be had."""
    if not url:
        return None
    try:
        data = playlists.picture(url)
    except OSError as e:
        log.info("list cover not fetched: %s", e)
        return None
    return ("cover.png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "cover.jpg"), data


def _m3u8(title: str, entries: list[Entry]) -> str:
    lines = ["#EXTM3U", f"#PLAYLIST:{title}"]
    for e in entries:
        lines += [f"#EXTINF:{round(e.seconds)},{e.label}", e.name]
    return "\n".join(lines) + "\n"


def _zip(
    where: Path,
    title: str,
    entries: list[Entry],
    work: Path,
    tracks: Path,
    cover: tuple[str, bytes] | None,
    split: bool,
) -> list[Path]:
    """The zips (part1.zip, ...): a folder named after the list with its songs, the .m3u8 and the cover; in
    parts of at most PART bytes if split, each with the .m3u8 and the cover. The songs are stored as they are
    (audio does not compress)."""
    top = _cut(clean_name(title))
    extras = [(f"{top}/{top}.m3u8", _m3u8(title, entries).encode())]
    extras += [(f"{top}/{cover[0]}", cover[1])] if cover else []
    parts: list[Path] = []
    zf: zipfile.ZipFile | None = None
    used = 0

    def start() -> zipfile.ZipFile:
        nonlocal used
        parts.append(where / f".part{len(parts) + 1}.zip.partial")
        out = zipfile.ZipFile(parts[-1], "w", zipfile.ZIP_STORED, allowZip64=True, strict_timestamps=False)
        for arcname, data in extras:
            out.writestr(arcname, data)
        used = sum(len(d) + 2 * len(n.encode()) + 100 for n, d in extras)
        return out

    try:
        for e in entries:
            src = tracks / e.file if e.how == "copy" else work / e.name
            size = src.stat().st_size
            if zf is None or (split and used + size + 200 > PART):
                if zf is not None:
                    zf.close()
                zf = start()
            zf.write(src, f"{top}/{e.name}")
            used += size + 2 * len(e.name.encode()) + 200
            e.part = len(parts)
            if e.how == "encode":
                src.unlink()
        if zf is None:
            zf = start()
        zf.close()
    except BaseException:
        for p in parts:
            p.unlink(missing_ok=True)
        raise
    final = []
    for n, p in enumerate(parts, 1):
        final.append(p.replace(where / f"part{n}.zip"))
    return final


# links and upkeep


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_link(con: sqlite3.Connection, vault: Vault, export_id: int, days: int) -> str:
    """A new link for an export, valid `days` (the old one stops); the zip stays at least as long."""
    token = secrets.token_urlsafe(24)
    until = (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")
    with con:
        vault.set(con, LINK.format(export_id), token)
        con.execute(
            "UPDATE exports SET link_hash = ?, link_until = ?, expires = max(coalesce(expires, ''), ?) WHERE id = ?",
            (_hash(token), until, until, export_id),
        )
    return token


def drop_link(con: sqlite3.Connection, vault: Vault, export_id: int) -> None:
    with con:
        vault.delete(con, LINK.format(export_id))
        con.execute("UPDATE exports SET link_hash = NULL, link_until = NULL WHERE id = ?", (export_id,))


def link_token(con: sqlite3.Connection, vault: Vault, export_id: int) -> str | None:
    return vault.get(con, LINK.format(export_id))


def by_link(con: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """The finished export a link opens, while it works."""
    row = con.execute("SELECT * FROM exports WHERE link_hash = ?", (_hash(token),)).fetchone()
    if row is None or row["state"] != "ready" or not row["link_until"] or row["link_until"] < _now():
        return None
    return row


def zip_path(music: Path, row: sqlite3.Row, part: int) -> Path | None:
    """An export's zip (part 1, 2, ...), None if there is no such part or its file is gone."""
    if row["state"] != "ready" or not 1 <= part <= row["parts"]:
        return None
    path = music / FOLDER / str(row["id"]) / f"part{part}.zip"
    return path if path.is_file() else None


def file_name(row: sqlite3.Row, part: int) -> str:
    """The name a zip downloads as: "The Usual Playlist (Opus 256k).zip", "... part 2 of 3.zip"."""
    base = f"{_cut(clean_name(row['title']))} ({label(row['preset'])})"
    return f"{base} part {part} of {row['parts']}.zip" if row["parts"] > 1 else f"{base}.zip"


def delete(con: sqlite3.Connection, vault: Vault, music: Path, export_id: int) -> None:
    """An export and its zips (a running one stops: its job finds it gone)."""
    with con:
        vault.delete(con, LINK.format(export_id))
        con.execute("DELETE FROM exports WHERE id = ?", (export_id,))
    shutil.rmtree(music / FOLDER / str(export_id), ignore_errors=True)


def purge(con: sqlite3.Connection, vault: Vault, music: Path) -> list[str]:
    """Delete the exports past their time, and folders of none (an export deleted while its job was away)."""
    gone = con.execute("SELECT id, title FROM exports WHERE expires < ?", (_now(),)).fetchall()
    for r in gone:
        delete(con, vault, music, r["id"])
    root = music / FOLDER
    if root.is_dir():
        ids = {r[0] for r in con.execute("SELECT id FROM exports")}
        for d in root.iterdir():
            if d.is_dir() and d.name.isdigit() and int(d.name) not in ids:
                shutil.rmtree(d, ignore_errors=True)
    return [r["title"] for r in gone]


def waiting(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT 1 FROM exports WHERE state IN ('waiting', 'running')").fetchone() is not None
