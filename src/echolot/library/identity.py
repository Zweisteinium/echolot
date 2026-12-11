"""Is a download the recording the list asks for? Spotify gives each song's ISRC (the recording's id); Deezer
finds the release by ISRC (97 % of the library) with a 30 s preview (93 %). The preview's Chromaprint
fingerprint, slid along the download's, tells the recording: on 37 library songs 0.90 to 0.96 of the bits
agreed with the song's own file, at most 0.66 (median 0.55) with other songs. Another edit of the recording (a
longer intro) agrees too, so the length still decides the edit. A download tagged with the song's ISRC needs no
fingerprint. Where Deezer has no preview, or does not answer, Apple Music's is the second reference, found by
the song's names and length: on 45 library songs both stores have, it said what Deezer's said. Without an ISRC
or a preview, the name rules decide alone."""

import json
import logging
import sqlite3
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from echolot.library import audio, rules
from echolot.library.discover import Hit
from echolot.services import catalogs
from echolot.settings import options

log = logging.getLogger(__name__)

SAME, OTHER = 0.8, 0.7  # share of equal fingerprint bits: from SAME on the recording, up to OTHER another one
RETRY = 7 * 86400  # an ISRC Deezer did not know (or had no preview for) is asked again after a week
REF_LENGTH = 3  # s: a Deezer release longer or shorter than the song is another one under its ISRC (ignored)
CLIP_KEEP, CLIPS = 600, 8  # s, count: previews kept for the waveform check right after their fingerprint (preview)
_clips: dict[str, tuple[float, bytes]] = {}  # isrc -> (fetched at, the preview's MP3)
_clips_lock = threading.Lock()  # (files are checked two at a time)
APPLE_GAP = 3.5  # s between two Apple Music searches (it answers about 20 a minute)
_apple_lock = threading.Lock()
_apple_next = 0.0  # (monotonic) when the next search may start
_TO_FINGERPRINT = ["-ac", "1", "-f", "chromaprint", "-fp_format", "raw", "-"]  # ffmpeg output options
_BITS = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


@dataclass(frozen=True)
class Evidence:
    verdict: str  # same, other, or '' (not known)
    detail: str = ""  # for the event and the review page


UNKNOWN = Evidence("")


def standard(isrc: str | None) -> str:
    """An ISRC as Deezer knows it: services write it with or without dashes, in either case."""
    return (isrc or "").replace("-", "").upper()


def check(
    con: sqlite3.Connection,
    isrc: str,
    path: Path,
    any_length: bool = False,
    length: float = 0,
    names: tuple[str, str] = ("", ""),
) -> Evidence:
    """What the audio of `path` says about the recording `isrc` (`length` s long: reference; `names`, its
    artist and title: apple, where Deezer has none). any_length: a DJ-mix cut, whose transitions blur the
    audio: only a match counts."""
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
    share = similarity(ref, cand)
    if share >= SAME:
        return Evidence("same", f"audio of {of} ({share:.2f})")
    if share <= OTHER and not any_length:
        return Evidence("other", f"audio differs from {of} ({share:.2f})")
    return Evidence("", f"audio unclear ({share:.2f})")


def reference(con: sqlite3.Connection, isrc: str, length: float = 0) -> np.ndarray | None:
    """The fingerprint of the release's preview (cached in refs); None if Deezer has none, or when the song is
    `length` s long and Deezer's release under the ISRC is not (REF_LENGTH): another one (an ISRC reused for a
    remix or a cover: LilC4 - V4MP's is LG Izz - V4MP Remix on Deezer, 2:19 to 1:56)."""
    isrc = standard(isrc)
    row = con.execute("SELECT fingerprint, checked, duration FROM refs WHERE isrc = ?", (isrc,)).fetchone()
    if row and (row["fingerprint"] or time.time() - row["checked"] < RETRY):
        if length and row["duration"] and abs(row["duration"] - length) > REF_LENGTH:
            return None
        return np.frombuffer(row["fingerprint"], dtype="<u4") if row["fingerprint"] else None
    try:
        track = _get(f"https://api.deezer.com/track/isrc:{isrc}")
        if (track.get("error") or {}).get("code", 800) != 800:  # 800: no such ISRC; others (quota): ask again
            raise OSError(track["error"].get("message"))
        preview = _get(track["preview"], raw=True) if track.get("preview") else b""
    except (OSError, ValueError) as e:  # not cached: asked again next time
        log.info("deezer %s: %s", isrc, e)
        return None
    _keep(isrc, preview)
    fp = fingerprint(preview) if preview else None
    fp = fp if fp is not None and len(fp) else None
    entry = (isrc, track.get("id"), track.get("duration"), fp.tobytes() if fp is not None else None, int(time.time()))
    with con:  # the columns in their order: isrc, deezer_id, duration, fingerprint, checked
        con.execute("INSERT OR REPLACE INTO refs VALUES (?, ?, ?, ?, ?)", entry)
    if length and track.get("duration") and abs(track["duration"] - length) > REF_LENGTH:
        return None
    return fp


def apple(con: sqlite3.Connection, isrc: str, artist: str, title: str, length: float) -> np.ndarray | None:
    """The fingerprint of the song's preview on Apple Music (cached in apple_refs), the second reference: Apple
    has no ISRC search, so the release is the first with the song's artist, title and length within 2 s
    (rules.same_recording), in the store of the Spotify country, else the US one. None if there is none, or
    it is not `length` s long (REF_LENGTH: another edit under the ISRC)."""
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
    except catalogs.CatalogError as e:  # not cached: asked again next time
        log.info("apple %s: %s", isrc, e)
        return None
    preview = clip(hit.preview) if hit else None
    if hit and not preview:  # (not cached either)
        return None
    _keep(f"apple:{isrc}", preview)
    fp = fingerprint(preview) if preview else None
    fp = fp if fp is not None and len(fp) else None
    url, address, seconds = (hit.url, hit.preview, round(hit.seconds)) if hit else (None, None, None)
    entry = (isrc, url, address, seconds, fp.tobytes() if fp is not None else None, int(time.time()))
    with con:  # the columns in their order: isrc, url, preview, duration, fingerprint, checked
        con.execute("INSERT OR REPLACE INTO apple_refs VALUES (?, ?, ?, ?, ?, ?)", entry)
    return fp


def _song(hit: Hit) -> dict:
    """A catalogue's hit as rules.same_recording takes a song."""
    return {"artist": hit.artist, "title": hit.title, "length": hit.seconds, "isrc": ""}


def _apple_search(query: str, country: str) -> list[Hit]:
    """catalogs.apple, APPLE_GAP after the last search (files are checked two at a time)."""
    global _apple_next
    with _apple_lock:
        time.sleep(max(0.0, _apple_next - time.monotonic()))
        _apple_next = time.monotonic() + APPLE_GAP
    return catalogs.apple(query, country, 10)


def fingerprint(source: Path | bytes) -> np.ndarray | None:
    """Chromaprint of a file or of audio bytes (ffmpeg's muxer): one 32-bit value per 0.124 s; None if
    unreadable."""
    data = source if isinstance(source, bytes) else None
    cmd = ["ffmpeg", "-v", "error", "-i", "pipe:0" if data else str(source), *_TO_FINGERPRINT]
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return np.frombuffer(r.stdout, dtype="<u4") if r.returncode == 0 else None


FRAME = 0.1238  # s per fingerprint value
LEAD = 16  # fingerprint frames (2 s) a preview may begin before the file: a lead-in of silence the file lacks


def similarity(ref: np.ndarray, cand: np.ndarray) -> float:
    """Share of equal bits of `ref` at its best position inside `cand` (about 0.5: unrelated audio)."""
    return _place(ref, cand)[1]


def previews_alike(a: np.ndarray, b: np.ndarray) -> float:
    """How alike two previews are: the middle half of `a` at its best position in `b` (two releases' 30 s may
    start a few seconds apart)."""
    q = len(a) // 4
    return similarity(a[q : 3 * q], b) if q else 0.0


def _place(ref: np.ndarray, cand: np.ndarray) -> tuple[int, float]:
    """Where `ref` fits `cand` best (the frame of `cand` its start falls on; down to -LEAD when `cand` lacks the
    release's silent lead-in, as a recording of Spotify's stream may) and the share of equal bits there, over
    the frames both have. (0, 0.0) when `cand` is shorter than `ref`."""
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


def _get(url: str, raw: bool = False) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "Echolot (self-hosted music library)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read() if raw else json.load(r)


def alike(a: Path, b: Path) -> float:
    """How alike two recordings are: the least share of equal bits of three 25 s pieces of the shorter file (at
    1/4, 1/2, 3/4) at their best place in the longer one. From about 0.85 the same recording (a remix sharing
    the chorus differs somewhere); 0.0 if one could not be read."""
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
    """Three `length` s pieces (mono WAV) of a file `seconds` long, at 1/4, 1/2, 3/4; None if ffmpeg failed."""
    out = []
    for at in (0.25, 0.5, 0.75):
        cmd = ["ffmpeg", "-v", "error", "-ss", str(max(0.0, seconds * at - length / 2)), "-t", str(length)]
        try:
            run = subprocess.run(
                [*cmd, "-i", str(path), "-ac", "1", "-f", "wav", "-"], capture_output=True, timeout=120
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        out.append(run.stdout)
    return out


def against(path: Path, copy: Path) -> tuple[float | None, float | None]:
    """How alike a file is to another file of the song (the library's copy), on the preview's scales
    (similarity, waveform): three 30 s pieces of the copy, each held against the file as a preview is; the
    weakest of each. (None, None) if either could not be read."""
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


# waveform from here on: the release's audio (measured: 0.94-1.0; other masters 0.71-0.82, other songs < 0.1)
WAVE_SAME = 0.9
SAME_MASTER = 0.98  # same_master from here on: the same audio in another codec (measured: 0.995 and more)
_RATE = 11025  # Hz, mono: enough to tell a mix or master from another


def _pcm(path: Path) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(_RATE), "-f", "f32le", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=300).stdout
    except (OSError, subprocess.TimeoutExpired):
        return np.zeros(0, dtype="<f4")
    return np.frombuffer(out, dtype="<f4")


def _offset(a: np.ndarray, b: np.ndarray, frames: int = 120) -> int:
    """The shift (fingerprint frames, up to about 15 s) at which b's fingerprint agrees best with a's."""
    best, shift = -1.0, 0
    for k in range(-frames, frames + 1):
        x, y = (a[k:], b) if k >= 0 else (a, b[-k:])
        n = min(len(x), len(y))
        if n >= 100 and (share := 1 - _BITS[np.bitwise_xor(x[:n], y[:n]).view(np.uint8)].sum() / (32 * n)) > best:
            best, shift = share, k
    return shift


def _lag(x: np.ndarray, y: np.ndarray, guess: int, span: int) -> int:
    """The lag k (samples, guess ± span) at which y[i + k] matches x[i] best, from a 20 s piece of x."""
    m, n = len(x) // 3, 20 * _RATE
    lo = max(0, m + guess - span)
    piece, room = x[m : m + n], y[lo : m + guess + n + span]
    if len(piece) < _RATE or len(room) < len(piece):
        return guess
    size = 1 << int(len(room) + len(piece)).bit_length()
    c = np.fft.irfft(np.fft.rfft(room, size) * np.conj(np.fft.rfft(piece, size)), size)[: len(room) - len(piece) + 1]
    return int(np.argmax(c)) + lo - m


def same_master(a: Path, b: Path) -> float:
    """How alike two files' decoded audio is, sample by sample once aligned: the weakest correlation of its 10 s
    windows. The same master in another codec keeps 0.995 and more; another master or mix of the recording (a
    remaster, a single version, a remix sharing the chorus) falls far below, though its fingerprint agrees.
    0.0 when the lengths differ by more than 2 s, one cannot be read, or all is silence."""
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
    """The release's 30 s preview (MP3) from Deezer: refs keeps only its fingerprint, and its address expires, so
    it is fetched afresh unless it came in the last CLIP_KEEP s (reference, or another file of the song); None if
    none."""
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
    """The song's preview (AAC) on Apple Music the second reference is of (apple); None if none."""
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
        for old in sorted(_clips, key=lambda k: _clips[k][0])[:-CLIPS]:  # (the oldest beyond CLIPS)
            del _clips[old]


def clip(url: str) -> bytes | None:
    """A 30 s preview (MP3) by its address (a catalogue's search answer gives it); None if it can't be had."""
    try:
        return _get(url, raw=True) or None
    except (OSError, ValueError) as e:
        log.info("preview %s: %s", url, e)
        return None


def _pcm_of(data: bytes) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(_RATE), "-f", "f32le", "-"]
    try:
        out = subprocess.run(cmd, input=data, capture_output=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return np.zeros(0, dtype="<f4")
    return np.frombuffer(out, dtype="<f4")


def waveform(path: Path, clip: bytes) -> float | None:
    """How alike a file's decoded audio is to the release's preview `clip`, sample by sample: the clip is placed
    by its fingerprint, then each of its 5 s windows at its best place within 0.1 s of there (the MP3 preview
    starts some 25 ms early); the median correlation is the score. The same master and mix keeps about 0.95
    and more; another master, mix or version falls below, though its fingerprint agrees; another song stays
    near 0. None when it cannot be told (unreadable, too short, silent)."""
    fc, ff = fingerprint(clip), fingerprint(path)
    if fc is None or ff is None or len(fc) < 50 or len(ff) < len(fc):
        return None
    at = _place(fc, ff)[0]
    y, x = _pcm_of(clip), _pcm(path)
    if len(y) < 10 * _RATE or len(x) < len(y):
        return None
    pad = 2 * _RATE  # room before the file's start (the clip may begin up to LEAD frames before it)
    x = np.concatenate([np.zeros(pad, dtype=x.dtype), x, np.zeros(pad, dtype=x.dtype)])
    base, near, n = pad + round(at * FRAME * _RATE), _RATE // 10, 5 * _RATE
    scores = []
    # the clip fades in and out: its first and last 2 s are left out
    for i in range(2 * _RATE, len(y) - n - 2 * _RATE + 1, n):
        u = y[i : i + n]
        room = x[base + i - _RATE : base + i + n + _RATE]  # a second either side for the window's place
        if u.std() < 1e-3 or len(room) < n + 2 * _RATE:
            continue
        size = 1 << int(len(room) + n).bit_length()
        c = np.fft.irfft(np.fft.rfft(room, size) * np.conj(np.fft.rfft(u, size)), size)[: len(room) - n + 1]
        lo = _RATE - near  # within 0.1 s of the fingerprint's place
        k = lo + int(np.argmax(c[lo : _RATE + near + 1]))
        v = room[k : k + n]
        if v.std() > 1e-3:
            scores.append(float(np.corrcoef(u, v)[0, 1]))
    return max(float(np.median(scores)), 0.0) if scores else None


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def compare(a: Path, b: Path) -> str:
    """What differs between a download `a` and another file of the song `b`, in a few words for review: 'same
    audio', 'same mix, differs at 0:00–0:35' (parts of the waveform agree: another export, a remix of a part),
    'same recording, another master' (the timing or the fingerprint agrees, the waveform nowhere; '0.8 %
    faster' when one plays faster), or 'another version'; then louder or quieter (from 1 dB) and longer or
    shorter (from 2 s). Each 5 s piece of `a` is aligned within 3 s of the overall offset; a robust line
    through those offsets (Theil-Sen) is the timing: it agrees when most pieces lie on it, its slope is the
    speed difference. '' if one cannot be read."""
    fa, fb = fingerprint(a), fingerprint(b)
    if fa is None or fb is None or not len(fa) or not len(fb):
        return ""
    x, y = _pcm(a), _pcm(b)
    if not len(x) or not len(y):
        return ""
    k = _offset(fa, fb)
    guess, span, w = round(k * -FRAME * _RATE), 3 * _RATE, 5 * _RATE
    pieces = []  # (start in s, offset in s, agreement)
    for i in range(0, len(x) - w, w):
        piece = x[i : i + w]
        lo = max(0, i + guess - span)
        room = y[lo : i + guess + w + span]
        if piece.std() < 1e-3 or len(room) < w:
            continue  # silence, or past the other file's end
        size = 1 << int(len(room) + w).bit_length()
        c = np.fft.irfft(np.fft.rfft(room, size) * np.conj(np.fft.rfft(piece, size)), size)[: len(room) - w + 1]
        j = int(np.argmax(c))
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
    n = min(len(u), len(v))  # the fingerprints at their offset: the same recording from 0.85 of equal bits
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
