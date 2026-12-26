"""Is a download the recording the list asks for? The 30 s preview of the song's ISRC on Deezer (Apple Music's
by names as a second reference) is matched against the download by Chromaprint. On 37 library songs 0.90 to 0.96
of the bits agreed with the song's own file, at most 0.66 with other songs. Other edits of a recording agree too,
so the length still decides the edit."""

import json
import logging
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from echolot import locks
from echolot.library import audio, rules
from echolot.library.discover import Hit
from echolot.services import catalogs, fetch
from echolot.settings import options

log = logging.getLogger(__name__)

SAME, OTHER = 0.8, 0.7  # share of equal fingerprint bits: from SAME the recording, up to OTHER another one
# between them the preview's parts decide: of 68 library files 59 had 4 or 5 of 5 within 2 frames of their
# place, and another recording's lie anywhere (2026-12-26)
PARTS, ENOUGH, NEAR = 5, 4, 4  # NEAR: frames (0.5 s) a part may be off
RETRY = 7 * 86400  # s until an ISRC Deezer did not know or had no preview for is asked again
REF_LENGTH = 3  # s: a release this much longer or shorter is another one under the ISRC
CLIP_KEEP, CLIPS = 600, 8  # s, count: previews kept for the waveform check right after the fingerprint
_clips: dict[str, tuple[float, bytes]] = {}  # isrc -> (fetched at, MP3)
_clips_lock = threading.Lock()  # files are checked two at a time
APPLE_GAP = 3.5  # s between searches, Apple answers about 20 a minute
_APPLE = locks.Pace("apple")
_TO_FINGERPRINT = ["-ac", "1", "-f", "chromaprint", "-fp_format", "raw", "-"]  # ffmpeg output options
_BITS = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


@dataclass(frozen=True)
class Evidence:
    verdict: str  # same, other, or '' (not known)
    detail: str = ""  # for the event and the review page
    share: float = 0  # of the unclear audio, of whose preview `fit` parts lie where they belong
    fit: int | None = None

    @property
    def doubtful(self) -> bool:
        return self.fit is not None and self.fit < ENOUGH


UNKNOWN = Evidence("")


def standard(isrc: str | None) -> str:
    return (isrc or "").replace("-", "").upper()


def check(
    con: sqlite3.Connection,
    isrc: str,
    path: Path,
    any_length: bool = False,
    length: float = 0,
    names: tuple[str, str] = ("", ""),
) -> Evidence:
    """any_length: a DJ-mix cut, whose transitions blur the audio, so only a match counts."""
    if not (isrc := standard(isrc)):
        return UNKNOWN
    if (tag := audio.read_isrc(path)) and standard(tag) == isrc:
        return Evidence("same", "ISRC tag of the release")
    ref, of = reference(con, isrc, 0 if any_length else length), "the release"
    if ref is None and length and not any_length and all(names):
        ref, of = apple(con, isrc, *names, length), "the release on Apple Music"
    cand = fingerprint(path) if ref is not None else None
    if ref is None or cand is None or not len(cand):
        return UNKNOWN
    at, share = _place(ref, cand)
    if share >= SAME:
        return Evidence("same", f"audio of {of} ({share:.2f})")
    if share <= OTHER and not any_length:
        return Evidence("other", f"audio differs from {of} ({share:.2f})")
    if any_length:
        return Evidence("", f"audio unclear ({share:.2f})")
    fit = parts_fit(ref, cand, at)
    return Evidence("", f"audio unclear ({share:.2f}), {fit} of {PARTS} parts fit", share, fit)


def reference(con: sqlite3.Connection, isrc: str, length: float = 0) -> np.ndarray | None:
    """The preview's fingerprint, cached in refs. None without one, or when Deezer's release under the ISRC is not
    `length` long (ISRCs get reused for a remix or cover)."""
    isrc = standard(isrc)
    row = con.execute("SELECT fingerprint, checked, duration FROM refs WHERE isrc = ?", (isrc,)).fetchone()
    if row and (row["fingerprint"] or time.time() - row["checked"] < RETRY):
        if length and row["duration"] and abs(row["duration"] - length) > REF_LENGTH:
            return None
        return np.frombuffer(row["fingerprint"], dtype="<u4") if row["fingerprint"] else None
    try:
        track = _get(f"https://api.deezer.com/track/isrc:{isrc}")
        if (track.get("error") or {}).get("code", 800) != 800:  # 800: no such ISRC, others (quota) are asked again
            raise OSError(track["error"].get("message"))
        preview = _get(track["preview"], raw=True) if track.get("preview") else b""
    except (OSError, ValueError) as e:  # not cached
        log.info("deezer %s: %s", isrc, e)
        return None
    _keep(isrc, preview)
    fp = fingerprint(preview) if preview else None
    fp = fp if fp is not None and len(fp) else None
    entry = (isrc, track.get("id"), track.get("duration"), fp.tobytes() if fp is not None else None, int(time.time()))
    with con:  # columns: isrc, deezer_id, duration, fingerprint, checked
        con.execute("INSERT OR REPLACE INTO refs VALUES (?, ?, ?, ?, ?)", entry)
    if length and track.get("duration") and abs(track["duration"] - length) > REF_LENGTH:
        return None
    return fp


def apple(con: sqlite3.Connection, isrc: str, artist: str, title: str, length: float) -> np.ndarray | None:
    """The second reference, cached in apple_refs. Apple has no ISRC search, so the first release with the song's
    names and length, in the Spotify country's store, else the US one."""
    isrc = standard(isrc)
    row = con.execute("SELECT fingerprint, checked, duration FROM apple_refs WHERE isrc = ?", (isrc,)).fetchone()
    if row and (row["fingerprint"] or time.time() - row["checked"] < RETRY):
        if row["fingerprint"] is None or abs((row["duration"] or 0) - length) > REF_LENGTH:
            return None
        return np.frombuffer(row["fingerprint"], dtype="<u4")
    song = {"artist": artist, "title": title, "length": length, "isrc": ""}
    query = f"{artist} {rules.release_title(title)}"
    hit = None
    try:
        for country in dict.fromkeys((options.get(con, options.Spotify).market, "US")):
            found = [h for h in _apple_search(query, country) if h.preview and rules.same_recording(song, _song(h))]
            if found:
                hit = found[0]
                break
    except catalogs.CatalogError as e:  # not cached
        log.info("apple %s: %s", isrc, e)
        return None
    preview = clip(hit.preview) if hit else None
    if hit and not preview:  # not cached either
        return None
    _keep(f"apple:{isrc}", preview)
    fp = fingerprint(preview) if preview else None
    fp = fp if fp is not None and len(fp) else None
    url, address, seconds = (hit.url, hit.preview, round(hit.seconds)) if hit else (None, None, None)
    entry = (isrc, url, address, seconds, fp.tobytes() if fp is not None else None, int(time.time()))
    with con:  # columns: isrc, url, preview, duration, fingerprint, checked
        con.execute("INSERT OR REPLACE INTO apple_refs VALUES (?, ?, ?, ?, ?, ?)", entry)
    return fp


def _song(hit: Hit) -> dict:
    return {"artist": hit.artist, "title": hit.title, "length": hit.seconds, "isrc": ""}


def _apple_search(query: str, country: str) -> list[Hit]:
    _APPLE.wait(APPLE_GAP)
    return catalogs.apple(query, country, 10)


def fingerprint(source: Path | bytes) -> np.ndarray | None:
    data = source if isinstance(source, bytes) else None
    cmd = ["ffmpeg", "-v", "error", "-i", "pipe:0" if data else str(source), *_TO_FINGERPRINT]
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return np.frombuffer(r.stdout, dtype="<u4") if r.returncode == 0 else None


FRAME = 0.1238  # s per fingerprint value
LEAD = 16  # frames (2 s) a preview may begin before a file that lacks the silent lead-in


def similarity(ref: np.ndarray, cand: np.ndarray) -> float:
    return _place(ref, cand)[1]


def previews_alike(a: np.ndarray, b: np.ndarray) -> float:
    """Matches the middle half, as two releases' previews may start seconds apart."""
    q = len(a) // 4
    return similarity(a[q : 3 * q], b) if q else 0.0


def _place(ref: np.ndarray, cand: np.ndarray) -> tuple[int, float]:
    """(Frame of `cand` where `ref` fits best, down to -LEAD, share of equal bits). (0, 0.0) if `cand` is shorter."""
    n = len(ref)
    if not n or len(cand) < n:
        return 0, 0.0
    windows = np.lib.stride_tricks.sliding_window_view(cand, n)
    diff = _BITS[np.bitwise_xor(windows, ref).view(np.uint8)].reshape(len(windows), -1).sum(axis=1)
    at = int(diff.argmin())
    best = 1 - float(diff[at]) / (32 * n)
    for k in range(1, min(LEAD, n // 2) + 1):
        share = 1 - float(_BITS[np.bitwise_xor(ref[k:], cand[: n - k]).view(np.uint8)].sum()) / (32 * (n - k))
        if share > best:
            at, best = -k, share
    return at, best


def parts_fit(ref: np.ndarray, cand: np.ndarray, at: int) -> int:
    """How many of the preview's PARTS lie in `cand` where they belong when it starts at frame `at`. Each is looked
    for in the whole file: another master blurs the bits, another recording also moves the parts."""
    size = len(ref) // PARTS
    starts = [k * size for k in range(PARTS)] if size else []
    return sum(abs(_place(ref[s : s + size], cand)[0] - at - s) <= NEAR for s in starts)


def _get(url: str, raw: bool = False) -> Any:
    answer = fetch.get(url)
    return answer if raw else json.loads(answer)


def alike(a: Path, b: Path) -> float:
    """Least share of equal bits of three 25 s pieces of the shorter file in the longer. From about 0.85 the same
    recording, 0.0 if unreadable."""
    da, _ = audio.probe(a)
    db, _ = audio.probe(b)
    if not da or not db:
        return 0.0
    short, long_, d = (a, b, da) if da <= db else (b, a, db)
    whole = fingerprint(long_)
    if whole is None or not len(whole) or (pieces := _pieces(short, d, 25)) is None:
        return 0.0
    shares = []
    for piece in pieces:
        ref = fingerprint(piece) if piece else None
        shares.append(similarity(ref, whole) if ref is not None and len(ref) else 0.0)
    return min(shares)


def _pieces(path: Path, seconds: float, length: float) -> list[bytes] | None:
    out = []
    for at in (0.25, 0.5, 0.75):
        cut = ["-ss", str(max(0.0, seconds * at - length / 2)), "-t", str(length), "-i", str(path)]
        cmd = ["ffmpeg", "-v", "error", *cut, "-ac", "1", "-f", "wav", "-"]
        try:
            run = subprocess.run(cmd, capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out.append(run.stdout)
    return out


def against(path: Path, copy: Path) -> tuple[float | None, float | None]:
    """(similarity, waveform) of a file against three 30 s pieces of another copy, the weakest of each."""
    seconds, _ = audio.probe(copy)
    whole = fingerprint(path) if seconds else None
    pieces = _pieces(copy, seconds, 30) if whole is not None and len(whole) else None
    if not pieces or not all(pieces):
        return None, None
    shares, waves = [], []
    for piece in pieces:
        ref = fingerprint(piece)
        shares.append(similarity(ref, whole) if ref is not None and len(ref) else 0.0)
        waves.append(waveform(path, piece))
    known = [w for w in waves if w is not None]
    return min(shares), (min(known) if known else None)


# measured: the release's audio 0.94-1.0, other masters 0.71-0.82, other songs < 0.1
WAVE_SAME = 0.9
SAME_MASTER = 0.98  # the same audio in another codec (measured 0.995 and more)
_RATE = 11025  # Hz, mono, enough to tell mixes apart


def _pcm(src: Path | bytes) -> np.ndarray:
    name, data = ("pipe:0", src) if isinstance(src, bytes) else (str(src), None)
    cmd = ["ffmpeg", "-v", "error", "-i", name, "-ac", "1", "-ar", str(_RATE), "-f", "f32le", "-"]
    try:
        out = subprocess.run(cmd, input=data, capture_output=True, timeout=300).stdout
    except (OSError, subprocess.TimeoutExpired):
        return np.zeros(0, dtype="<f4")
    return np.frombuffer(out, dtype="<f4")


def _offset(a: np.ndarray, b: np.ndarray, frames: int = 120) -> int:
    """The shift in fingerprint frames (up to 15 s) where b agrees best with a."""
    best, shift = -1.0, 0
    for k in range(-frames, frames + 1):
        x, y = (a[k:], b) if k >= 0 else (a, b[-k:])
        n = min(len(x), len(y))
        if n >= 100 and (share := 1 - _BITS[np.bitwise_xor(x[:n], y[:n]).view(np.uint8)].sum() / (32 * n)) > best:
            best, shift = share, k
    return shift


def _agreement(piece: np.ndarray, room: np.ndarray) -> np.ndarray:
    """How well `piece` agrees with `room` at each place it fits (cross-correlation)."""
    size = 1 << int(len(room) + len(piece)).bit_length()
    c = np.fft.irfft(np.fft.rfft(room, size) * np.conj(np.fft.rfft(piece, size)), size)
    return c[: len(room) - len(piece) + 1]


def _lag(x: np.ndarray, y: np.ndarray, guess: int, span: int) -> int:
    """The lag in samples (guess ± span) at which y matches x best."""
    m, n = len(x) // 3, 20 * _RATE
    lo = max(0, m + guess - span)
    piece, room = x[m : m + n], y[lo : m + guess + n + span]
    if len(piece) < _RATE or len(room) < len(piece):
        return guess
    return int(np.argmax(_agreement(piece, room))) + lo - m


def same_master(a: Path, b: Path) -> float:
    """The weakest correlation of aligned 10 s windows: 0.995 and more for the same master in another codec, far
    below for another master or mix. 0.0 if lengths differ over 2 s, unreadable or silent."""
    fa, fb = fingerprint(a), fingerprint(b)
    if fa is None or fb is None or not len(fa) or not len(fb):
        return 0.0
    x, y = _pcm(a), _pcm(b)
    if not len(x) or not len(y) or abs(len(x) - len(y)) > 2 * _RATE:
        return 0.0
    k = _lag(x, y, round(_offset(fa, fb) * -FRAME * _RATE), _RATE // 2)
    x, y = (x, y[k:]) if k >= 0 else (x[-k:], y)
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    shares = []
    for i in range(0, n - 5 * _RATE, 10 * _RATE):
        u, v = x[i : i + 10 * _RATE], y[i : i + 10 * _RATE]
        if u.std() < 1e-3 or v.std() < 1e-3:
            continue  # silence says nothing
        shares.append(float(np.corrcoef(u, v)[0, 1]))
    return max(min(shares, default=0.0), 0.0)


def preview(isrc: str) -> bytes | None:
    """The 30 s MP3 preview from Deezer. Its address expires, so it is fetched again unless kept."""
    isrc = standard(isrc)
    if (hit := _clips.get(isrc)) and time.monotonic() - hit[0] < CLIP_KEEP:
        return hit[1]
    try:
        track = _get(f"https://api.deezer.com/track/isrc:{isrc}")
        clip = _get(track["preview"], raw=True) if track.get("preview") else None
    except (OSError, ValueError, KeyError) as e:
        log.info("deezer preview %s: %s", isrc, e)
        return None
    _keep(isrc, clip)
    return clip


def apple_preview(con: sqlite3.Connection, isrc: str) -> bytes | None:
    isrc = standard(isrc)
    if (hit := _clips.get(f"apple:{isrc}")) and time.monotonic() - hit[0] < CLIP_KEEP:
        return hit[1]
    row = con.execute("SELECT preview FROM apple_refs WHERE isrc = ?", (isrc,)).fetchone()
    return clip(row[0]) if row and row[0] else None


def _keep(isrc: str, clip: bytes | None) -> None:
    if not clip:
        return
    with _clips_lock:
        _clips[isrc] = (time.monotonic(), clip)
        for old in sorted(_clips, key=lambda k: _clips[k][0])[:-CLIPS]:
            del _clips[old]


def clip(url: str) -> bytes | None:
    """None if it can't be had."""
    try:
        return _get(url, raw=True) or None
    except (OSError, ValueError) as e:
        log.info("preview %s: %s", url, e)
        return None


def waveform(path: Path, clip: bytes) -> float | None:
    """Median correlation of the preview's 5 s windows with the file, placed by fingerprint (the MP3 preview starts
    some 25 ms early). Same master and mix about 0.95 and more, another song near 0. None if it can't be told."""
    fc, ff = fingerprint(clip), fingerprint(path)
    if fc is None or ff is None or len(fc) < 50 or len(ff) < len(fc):
        return None
    at = _place(fc, ff)[0]
    y, x = _pcm(clip), _pcm(path)
    if len(y) < 10 * _RATE or len(x) < len(y):
        return None
    pad = 2 * _RATE  # the clip may begin up to LEAD frames early
    x = np.concatenate([np.zeros(pad, dtype=x.dtype), x, np.zeros(pad, dtype=x.dtype)])
    base, near, n = pad + round(at * FRAME * _RATE), _RATE // 10, 5 * _RATE
    scores = []
    # the clip fades in and out, so its first and last 2 s are left out
    for i in range(2 * _RATE, len(y) - n - 2 * _RATE + 1, n):
        u = y[i : i + n]
        room = x[base + i - _RATE : base + i + n + _RATE]
        if u.std() < 1e-3 or len(room) < n + 2 * _RATE:
            continue
        lo = _RATE - near
        k = lo + int(np.argmax(_agreement(u, room)[lo : _RATE + near + 1]))
        v = room[k : k + n]
        if v.std() > 1e-3:
            scores.append(float(np.corrcoef(u, v)[0, 1]))
    return max(float(np.median(scores)), 0.0) if scores else None


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def compare(a: Path, b: Path) -> str:
    """A few words for review on how file `a` differs from `b`. Timing is a Theil-Sen line through the offsets of
    5 s pieces, its slope the speed difference. '' if unreadable."""
    fa, fb = fingerprint(a), fingerprint(b)
    if fa is None or fb is None or not len(fa) or not len(fb):
        return ""
    x, y = _pcm(a), _pcm(b)
    if not len(x) or not len(y):
        return ""
    k = _offset(fa, fb)
    guess, span, w = round(k * -FRAME * _RATE), 3 * _RATE, 5 * _RATE
    pieces = []
    for i in range(0, len(x) - w, w):
        piece = x[i : i + w]
        lo = max(0, i + guess - span)
        room = y[lo : i + guess + w + span]
        if piece.std() < 1e-3 or len(room) < w:
            continue  # silence, or past the other file's end
        j = int(np.argmax(_agreement(piece, room)))
        seg = room[j:][:w]
        r = float(np.corrcoef(piece, seg)[0, 1]) if seg.std() > 1e-6 else 0.0
        pieces.append((i / _RATE, (lo + j - i) / _RATE, r))
    if not pieces:
        return ""
    t, lag, agree = (np.array(column) for column in zip(*pieces, strict=True))
    first, second = np.triu_indices(len(t), 1)
    slope = float(np.median((lag[second] - lag[first]) / (t[second] - t[first]))) if len(t) > 2 else 0.0
    on_line = (np.abs(lag - np.median(lag - slope * t) - slope * t) <= 0.03).mean() if len(t) > 2 else 0.0
    timed = on_line >= 0.6 and abs(slope) <= 0.03  # releases of one recording differ by a few % at most
    u, v = (fa[k:], fb) if k >= 0 else (fa, fb[-k:])
    n = min(len(u), len(v))  # same recording from 0.85 equal bits
    same_recording = n > 100 and 1 - _BITS[np.bitwise_xor(u[:n], v[:n]).view(np.uint8)].sum() / (32 * n) >= 0.85
    if agree.min() >= 0.95:
        what = "same audio"
    elif (agree >= 0.9).mean() >= 0.3:
        spans, start, end = [], None, len(x) / _RATE
        for at, _, r in pieces:
            if r < 0.9 and start is None:
                start = at
            elif r >= 0.9 and start is not None:
                spans.append((start, at))
                start = None
        if start is not None:
            spans.append((start, end))
        shown = [f"{_clock(s)}–{'end' if e >= end - 5 else _clock(e)}" for s, e in spans[:3]]
        what = "same mix, differs at " + ", ".join(shown) + (" …" if len(spans) > 3 else "")
    elif timed or same_recording:
        what = "same recording, another master"
        if timed and abs(slope) >= 0.002:  # a's offset in b grows: a plays faster
            what += f", {abs(slope) * 100:.1f} % {'faster' if slope > 0 else 'slower'}"
    else:
        what = "another version"
    level = 10 * np.log10(np.mean(x.astype(np.float64) ** 2) / max(np.mean(y.astype(np.float64) ** 2), 1e-12))
    longer = (len(x) - len(y)) / _RATE
    notes = [what]
    if abs(level) >= 1:
        notes.append(f"{abs(level):.1f} dB {'louder' if level > 0 else 'quieter'}")
    if abs(longer) >= 2:
        notes.append(f"{abs(longer):.0f} s {'longer' if longer > 0 else 'shorter'}")
    return ", ".join(notes)
