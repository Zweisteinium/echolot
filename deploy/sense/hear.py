"""Sense's worker (sense.py starts it): what the audio models hear in one file after another. It takes a job as a line
of JSON and answers with one. It never holds more than the 10 minutes in a file's middle, however long the file is.

The numbers come out as Essentia's own algorithms with TensorFlow made them (to 0.001), so answers from before stay
comparable."""

import base64
import ctypes
import itertools
import json
import os
import subprocess
import sys
import time

import nets
import numpy as np
from sense import EFFNET, HEADS, MAEST, MUSIC_RATE, TEMPO, VERSION, file_of, meta

MAEST_PATCH, MAEST_HOP = 1876, 1875  # mel frames (256 samples at 16 kHz) per 30 s window, and between windows
MAEST_MAX = 92  # seconds of the song's middle that MAEST hears
RHYTHM_MAX = 600  # seconds of the song's middle for the tempo and the key
PIECE, STEP = 128, 62  # mel frames per piece EffNet hears, and between pieces
HOP, MID = STEP * 256 / 16000, PIECE / 2 * 256 / 16000  # seconds between EffNet's pieces, and to a piece's middle
ALGORITHMS = ["FrameCutter", "KeyExtractor", "RhythmExtractor2013", "TensorflowInputMusiCNN", "TensorflowInputTempoCNN"]
CHUNK = 30 * MUSIC_RATE  # samples read from ffmpeg at once
TO_16K = float(np.float32(16000) / np.float32(MUSIC_RATE))  # (as Essentia has it, in single precision)


def f16(values):
    return base64.b64encode(np.asarray(values, dtype="<f2").tobytes()).decode()


def packed(values):
    return base64.b64encode(np.clip(np.round(values * 255), 0, 255).astype(np.uint8).tobytes()).decode()


def seconds(values, length):
    """A curve by the second (0, 1, 2, …) from EffNet's pieces."""
    return np.interp(np.arange(int(np.ceil(length)) + 1), MID + HOP * np.arange(len(values)), values)


def decode(file):
    """The file's samples (mono, 44.1 kHz) in chunks. ffmpeg instead of Essentia's loader, which aborts on some opus
    files with cover art."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-i", file, "-map", "0:a:0", "-ac", "1"]
    with subprocess.Popen([*cmd, "-ar", str(MUSIC_RATE), "-f", "f32le", "-"], stdout=subprocess.PIPE) as ffmpeg:
        try:
            while raw := ffmpeg.stdout.read(4 * CHUNK):
                yield np.frombuffer(raw, dtype="<f4", count=len(raw) // 4)
        finally:
            ffmpeg.stdout.close()
    if ffmpeg.returncode:
        raise subprocess.CalledProcessError(ffmpeg.returncode, cmd)


def length16(n):
    """How many samples at 16 kHz n at 44.1 kHz make."""
    return int(np.ceil(n * TO_16K))


def at16(a44, start, lo, hi):
    """Samples lo to hi of the song at 16 kHz, from its samples a44 at 44.1 kHz that begin at `start`: linear, as
    Essentia's Resample with quality 4."""
    at = np.arange(lo, hi) / TO_16K - 1 - start
    i = np.floor(at).astype(np.int64)
    part = (at - i).astype(np.float32)
    i = np.clip(i, 0, len(a44) - 1)
    return a44[i] * (1 - part) + a44[np.minimum(i + 1, len(a44) - 1)] * part


class Pieces:
    """EffNet over a song that comes in chunks: its styles and its embedding, a row per piece."""

    def __init__(self, m):
        self.m, self.out = m, []
        self.tail, self.start = np.zeros(0, np.float32), 0  # the last samples (44.1 kHz), and where they begin
        self.done = self.frames = 0  # samples at 16 kHz and mel frames so far
        self.audio, self.mel = np.zeros(256, np.float32), np.zeros((0, 96), np.float32)  # (the first frame is centred)

    def add(self, chunk, last=False):
        a44 = np.concatenate([self.tail, chunk])
        end = self.start + len(a44)
        ready = length16(end) if last else max(length16(end) - 2, self.done)
        if ready > self.done:
            self.audio = np.concatenate([self.audio, at16(a44, self.start, self.done, ready)])
            self.done = ready
        self.tail = a44[-8:].copy()
        self.start = end - len(self.tail)
        if last:
            self.audio = np.concatenate([self.audio, np.zeros(512, np.float32)])
        frames = max((len(self.audio) - 512) // 256 + 1, 0)
        fresh = [self.m["mel"](self.audio[256 * k : 256 * k + 512]) for k in range(frames)]
        self.audio = self.audio[256 * frames :].copy()
        if last:  # (a frame begins before the song's end)
            total = -(-(self.done + 256) // 256)
            fresh = fresh[: len(fresh) - max(self.frames + len(fresh) - total, 0)]
        if fresh:
            self.mel = np.concatenate([self.mel, np.array(fresh, dtype=np.float32)])
        self.frames += len(fresh)
        n = (len(self.mel) - PIECE) // STEP + 1
        if n > 0:
            pieces = np.stack([self.mel[STEP * i : STEP * i + PIECE] for i in range(n)])
            self.out.append(nets.batches(self.m["effnet"], ["activations", "embeddings"], "melspectrogram", pieces))
            self.mel = self.mel[STEP * n :].copy()

    def end(self):
        self.add(np.zeros(0, np.float32), last=True)
        if not self.out:
            raise ValueError("too short")
        return [np.concatenate(part) for part in zip(*self.out, strict=True)]


def listen(m, file):
    """What EffNet hears in the whole song, its length in samples, and its middle RHYTHM_MAX seconds."""
    most, n = RHYTHM_MAX * MUSIC_RATE, 0
    middle = np.empty(most, np.float32)  # (memory is only taken where it is written)
    pieces = Pieces(m)
    for chunk in decode(file):
        if n < most:
            part = chunk[: most - n]
            middle[n : n + len(part)] = part
        pieces.add(chunk)
        n += len(chunk)
    if not n:
        return None, 0, None, 0
    if n <= most:
        return pieces.end(), n, middle[:n], 0
    cut, at = (n - most) // 2, 0  # a long mix: read once more for its middle, now that its length is known
    for chunk in decode(file):
        lo, hi = max(cut - at, 0), min(cut + most - at, len(chunk))
        if lo < hi:
            middle[at + lo - cut : at + hi - cut] = chunk[lo:hi]
        at += len(chunk)
        if at >= cut + most:
            break
    return pieces.end(), n, middle, cut


def load():
    """Every model but MAEST, which only the full mode needs (maest)."""
    import essentia

    # essentia.standard makes one of each of its 200 algorithms on import, which leaves 95 MB behind
    essentia._essentia.keys = lambda: ALGORITHMS
    import essentia.standard as es

    essentia.log.warningActive = essentia.log.infoActive = False
    m = {"es": es, "mel": es.TensorflowInputMusiCNN(), "tempo mel": es.TensorflowInputTempoCNN(), "maest": None}
    m["effnet"] = nets.session(str(file_of(EFFNET)))
    m["heads"] = {}
    for name, (rel, label, _) in HEADS.items():
        m["heads"][name] = (nets.mood(file_of(rel)), meta(rel)["classes"].index(label))
    m["cnn"] = [nets.tempo_cnn(file_of(rel)) for rel in TEMPO]
    return m


def mels(m, name, audio, size, hop):
    frames = m["es"].FrameGenerator(audio, frameSize=size, hopSize=hop, startFromZero=False)
    return np.array([m[name](f) for f in frames], dtype=np.float32)


def maest(m, a44, start, n):
    """MAEST's styles, the mean over its 30 s windows in the song's middle MAEST_MAX seconds, and where that
    middle lies; (None, None) when the song is too short for one window. Mel frames and normalisation as
    Essentia's TensorflowPredictMAEST makes them."""
    whole = length16(n)
    cut = max(0, (whole - MAEST_MAX * 16000) // 2)
    end = min(whole, cut + MAEST_MAX * 16000)
    mel = mels(m, "mel", at16(a44, start, cut, end), 512, 256)
    mel = (mel - 2.06755686098554) / (1.268292820667291 * 2)
    starts = range(0, len(mel) - MAEST_PATCH + 1, MAEST_HOP)
    if not starts:
        return None, None
    m["maest"] = m["maest"] or nets.maest(file_of(MAEST))
    styles = [m["maest"].run(None, {"in": mel[None, s : s + MAEST_PATCH].astype(np.float32)})[0] for s in starts]
    return f16(np.concatenate(styles).mean(axis=0)), [round(cut / 16000), round(end / 16000)]


def tempo(m, mid):
    """The tempo and the key of the song's middle RHYTHM_MAX seconds. TempoCNN gives a distribution over
    30-285 BPM per patch of about 12 s: its mean, and the curve (each patch's peak, both networks averaged)."""
    es = m["es"]
    # Fresh per song: after one failure (buffer full on a multi-hour set) an instance fails every later song
    bpm, _, confidence, _, _ = es.RhythmExtractor2013(method="multifeature")(mid)
    key, scale, strength = es.KeyExtractor(profileType="edma")(mid)
    degara = es.RhythmExtractor2013(method="degara")(mid)[0]
    out = {"multifeature": round(float(bpm), 1), "confidence": round(float(confidence), 2)}
    out |= {"degara": round(float(degara), 1), "deeptemp": None, "deepsquare": None, "curve": None}
    a11 = np.concatenate([mid[:1], mid[3::4]])[: -(-len(mid) // 4)]  # (every fourth sample, as Essentia's Resample)
    mel = mels(m, "tempo mel", a11, 1024, 512)
    n = (len(mel) - 256) // 128 + 1
    if n > 0:  # (none under one patch)
        patches = np.stack([mel[128 * i : 128 * i + 256] for i in range(n)])
        spread = patches.std(axis=(1, 2), keepdims=True)
        patches = (patches - patches.mean(axis=(1, 2), keepdims=True)) / np.where(spread > 0, spread, 1)
        patches = patches.transpose(0, 2, 1)[:, None].astype(np.float32)
        ps = [nets.batches(cnn, None, "in", patches)[0] for cnn in m["cnn"]]
        out |= {"deeptemp": f16(ps[0].mean(axis=0)), "deepsquare": f16(ps[1].mean(axis=0))}
        out["curve"] = [int(np.argmax(x)) + 30 for x in (ps[0] + ps[1]) / 2]
    return out, f"{key} {scale}", round(float(strength), 2)


def parts(emb, curves):
    """Where the song changes: peaks of the embedding's novelty (a checkerboard over its self-similarity, along
    the diagonal), each part with its energy within the song (0-1); and that energy per piece."""
    e = emb / np.maximum(np.linalg.norm(emb, axis=1, keepdims=True), 1e-9)
    k = np.ones(5) / 5
    e = np.stack([np.convolve(e[:, j], k, "same") for j in range(0, e.shape[1], 4)], axis=1)  # (a quarter is plenty)
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    n, half = len(e), 12
    taper = np.exp(-0.5 * (np.arange(-half, half) + 0.5) ** 2 / (half / 2) ** 2)
    sign = np.sign(np.arange(-half, half) + 0.5)
    kern = np.outer(taper, taper) * np.outer(sign, sign)
    nov = np.zeros(n)
    for t in range(half, n - half):
        block = e[t - half : t + half]
        nov[t] = np.sum((block @ block.T) * kern)
    cuts = []
    if nov.max() > 0:
        floor = max(nov.mean() + 0.6 * nov.std(), 0.3 * nov.max())
        for t in np.argsort(nov)[::-1]:
            if nov[t] < floor:
                break
            if all(abs(t - c) >= 10 for c in cuts) and 8 <= t <= n - 8:
                cuts.append(int(t))
    energy = 0.45 * curves["party"] + 0.45 * curves["aggressive"] + 0.1 * curves["dance"] - 0.5 * curves["relaxed"]
    lo, hi = np.percentile(energy, [5, 95])
    span = max(hi - lo, 0.25)  # (a song that stays as it is has no drama made up for it)
    energy = np.clip((energy - (lo + hi) / 2) / span + 0.5, 0, 1)
    edges = [0, *sorted(cuts), n]
    out = []
    for a, b in itertools.pairwise(edges):
        at = 0.0 if a == 0 else MID + HOP * a - HOP / 2
        out.append([round(float(at), 2), round(float(energy[a:b].mean()), 2)])
    return out, energy


def feel(m, emb, length):
    """The heads and the energy by the second, and the parts; (None, None) under 30 pieces. They run on the
    embedding as float16, as the bench stored it."""
    if len(emb) < 30:
        return None, None
    emb = emb.astype(np.float16).astype(np.float32)
    by_piece = {HEADS[n][2]: np.asarray(h(emb))[:, i] for n, (h, i) in m["heads"].items()}
    cut, energy = parts(emb, by_piece)
    curves = {n: packed(seconds(v, length)) for n, v in by_piece.items()}
    return curves | {"energy": packed(seconds(energy, length))}, cut


def hear(m, file, with_maest, with_tempo):
    heard, n, middle, start = listen(m, file)
    if not n:
        return None
    styles, emb = heard
    duration = round(n / MUSIC_RATE, 1)
    r = {"version": VERSION, "duration": duration, "seconds": None}
    r |= {"effnet": f16(styles.mean(axis=0)), "embedding": f16(emb.mean(axis=0))}
    r["heads"] = {name: round(float(h(emb).mean(axis=0)[i]), 3) for name, (h, i) in m["heads"].items()}
    r["maest"], r["maest_window"] = maest(m, middle, start, n) if with_maest else (None, None)
    r["tempo"], r["key"], r["key_strength"] = tempo(m, middle) if with_tempo else (None, None, None)
    r["curves"], r["parts"] = feel(m, emb, duration)
    return r


def fail(why):
    return {"status": 422, "body": {"error": why}}


def analyse(m, job):
    t = time.time()
    try:
        r = hear(m, job["file"], job["maest"], job["tempo"])
    except subprocess.CalledProcessError:
        print(f"sense: ffmpeg can't decode {job['file']}", file=sys.stderr)
        return fail("The file can't be decoded.")
    except Exception as e:  # a broken file must not stop the worker
        print(f"sense: {job['file']}: {e!r}"[:400], file=sys.stderr)
        return fail("The file can't be analysed.")
    if r is None:
        return fail("The file holds no audio.")
    r["seconds"] = round(time.time() - t, 1)
    return {"status": 200, "body": r}


def main():
    """Loads the models once, then takes a job a line until the server closes the pipe."""
    os.nice(10)
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # (the libraries write notes to stdout)
    try:
        m = load()
    except Exception as e:
        print(f"sense: the models could not be loaded: {e!r}"[:400], file=sys.stderr)
        m = None
    libc = ctypes.CDLL(None)
    for line in sys.stdin:
        if m is None:
            answer = {"status": 500, "body": {"error": "The models could not be loaded."}, "exit": True}
        else:
            answer = analyse(m, json.loads(line))
        print(json.dumps(answer), file=answers, flush=True)
        libc.malloc_trim(0)


if __name__ == "__main__":
    main()
