"""Sense: Echolot's optional audio-analysis sidecar.

Echolot asks it over HTTP what the audio models hear in a library file: Discogs-EffNet's 400 styles, embedding
and mood heads, MAEST's styles, the tempo (Essentia's two beat trackers and TempoCNN), the key, and second by
second how the song feels. The numbers come out as the genre bench made them, so its results stay comparable.

The model weights (essentia.upf.edu, CC BY-NC-SA 4.0) are not part of the image. They are fetched into
SENSE_MODELS only once their licence is accepted: SENSE_ACCEPT_LICENCE=yes or POST /models {"accept": true}.
"""

import base64
import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from multiprocessing import get_context
from pathlib import Path

import numpy as np

VERSION = 1
MUSIC = Path(os.environ.get("SENSE_MUSIC", "/music"))
MODELS = Path(os.environ.get("SENSE_MODELS", "/models"))
PORT = int(os.environ.get("SENSE_PORT", "8492"))
WORKERS = max(1, int(os.environ.get("SENSE_WORKERS", "2")))
ACCEPTED = MODELS / "licence-accepted"

BASE = "https://essentia.upf.edu/models/"
EFFNET = "feature-extractors/discogs-effnet/discogs-effnet-bs64-1"
MAEST = "feature-extractors/maest/discogs-maest-30s-pw-2"
GENRE = "classification-heads/genre_discogs400/genre_discogs400-discogs-effnet-1"
TEMPO = ["tempo/tempocnn/deeptemp-k16-3", "tempo/tempocnn/deepsquare-k16-3"]
# The heads on EffNet's embeddings: name -> (path, the class kept, its name in the curves)
HEADS = {
    "voice": ("classification-heads/voice_instrumental/voice_instrumental-discogs-effnet-1", "voice", "voice"),
    "danceable": ("classification-heads/danceability/danceability-discogs-effnet-1", "danceable", "dance"),
    "aggressive": ("classification-heads/mood_aggressive/mood_aggressive-discogs-effnet-1", "aggressive", "aggressive"),
    "happy": ("classification-heads/mood_happy/mood_happy-discogs-effnet-1", "happy", "happy"),
    "party": ("classification-heads/mood_party/mood_party-discogs-effnet-1", "party", "party"),
    "relaxed": ("classification-heads/mood_relaxed/mood_relaxed-discogs-effnet-1", "relaxed", "relaxed"),
    "sad": ("classification-heads/mood_sad/mood_sad-discogs-effnet-1", "sad", "sad"),
}
REMOTE = [EFFNET, MAEST, GENRE, *TEMPO, *(h[0] for h in HEADS.values())]
FILES = [rel.rsplit("/", 1)[1] + ext for rel in REMOTE for ext in (".json", ".pb")]

MAEST_OUT = "PartitionedCall/Identity_13"
MAEST_PATCH, MAEST_HOP = 1876, 1875  # mel frames (256 samples at 16 kHz) per 30 s window, and between windows
MAEST_MAX = 92  # seconds of the song's middle that MAEST hears
RHYTHM_MAX = 600  # seconds of the song's middle for the tempo and the key
HOP, MID = 62 * 256 / 16000, 64 * 256 / 16000  # seconds between EffNet's pieces, and to a piece's middle
LIMIT = 1 << 16  # bytes of a request body

FETCH = {"name": None, "thread": None}
LOCK = threading.Lock()
LABELS = []


def file_of(rel):
    return MODELS / rel.rsplit("/", 1)[1]


def meta(rel):
    return json.loads(file_of(rel).with_suffix(".json").read_text())


def f16(values):
    return base64.b64encode(np.asarray(values, dtype="<f2").tobytes()).decode()


def packed(values):
    return base64.b64encode(np.clip(np.round(values * 255), 0, 255).astype(np.uint8).tobytes()).decode()


def seconds(values, length):
    """A curve by the second (0, 1, 2, …) from EffNet's pieces."""
    return np.interp(np.arange(int(np.ceil(length)) + 1), MID + HOP * np.arange(len(values)), values)


def decode(file):
    # ffmpeg instead of Essentia's MonoLoader, which aborts on some opus files with cover art
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", file, "-map", "0:a:0", "-ac", "1", "-ar", "44100", "-f", "f32le"]
    raw = subprocess.run([*cmd, "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def pb(rel):
    return str(file_of(rel).with_suffix(".pb"))


def load():
    """Every model, loaded once per worker."""
    import essentia
    import essentia.standard as es

    essentia.log.warningActive = essentia.log.infoActive = False
    m = {"es": es, "pool": essentia.Pool, "mel": es.TensorflowInputMusiCNN()}
    m["effnet"] = es.TensorflowPredictEffnetDiscogs(graphFilename=pb(EFFNET), output="PartitionedCall:1")
    genre_in = "serving_default_model_Placeholder"
    m["genre"] = es.TensorflowPredict2D(graphFilename=pb(GENRE), input=genre_in, output="PartitionedCall:0")
    m["maest"] = es.TensorflowPredict(graphFilename=pb(MAEST), inputs=["melspectrogram"], outputs=[MAEST_OUT])
    m["heads"] = {}
    for name, (rel, label, _) in HEADS.items():
        head = es.TensorflowPredict2D(graphFilename=pb(rel), output="model/Softmax")
        m["heads"][name] = (head, meta(rel)["classes"].index(label))
    m["cnn"] = [es.TensorflowPredictTempoCNN(graphFilename=pb(rel)) for rel in TEMPO]
    m["resample16"] = es.Resample(inputSampleRate=44100, outputSampleRate=16000, quality=4)
    m["resample11"] = es.Resample(inputSampleRate=44100, outputSampleRate=11025, quality=4)
    return m


def maest(m, a16):
    """MAEST's styles, the mean over its 30 s windows in the song's middle MAEST_MAX seconds, and where that
    middle lies; (None, None) when the song is too short for one window. Mel frames and normalisation as
    Essentia's TensorflowPredictMAEST makes them."""
    cut = max(0, (len(a16) - MAEST_MAX * 16000) // 2)
    frames = m["es"].FrameGenerator(a16[cut : cut + MAEST_MAX * 16000], frameSize=512, hopSize=256, startFromZero=False)
    mel = np.array([m["mel"](f) for f in frames], dtype=np.float32)
    mel = (mel - 2.06755686098554) / (1.268292820667291 * 2)
    starts = range(0, len(mel) - MAEST_PATCH + 1, MAEST_HOP)
    if not starts:
        return None, None
    styles = []
    for s in starts:
        pool = m["pool"]()
        pool.set("melspectrogram", mel[s : s + MAEST_PATCH][None, None])
        styles.append(np.asarray(m["maest"](pool)[MAEST_OUT]).reshape(-1, 400))
    window = [round(cut / 16000), round(min(len(a16), cut + MAEST_MAX * 16000) / 16000)]
    return f16(np.concatenate(styles).mean(axis=0)), window


def tempo(m, a44):
    """The tempo and the key of the song's middle RHYTHM_MAX seconds. TempoCNN gives a distribution over
    30-285 BPM per patch of about 12 s: its mean, and the curve (each patch's peak, both networks averaged)."""
    cut = max(0, (len(a44) - RHYTHM_MAX * 44100) // 2)
    mid = a44[cut : cut + RHYTHM_MAX * 44100]
    es = m["es"]
    # Fresh per song: after one failure (buffer full on a multi-hour set) an instance fails every later song
    bpm, _, confidence, _, _ = es.RhythmExtractor2013(method="multifeature")(mid)
    key, scale, strength = es.KeyExtractor(profileType="edma")(mid)
    degara = es.RhythmExtractor2013(method="degara")(mid)[0]
    a11 = m["resample11"](mid)
    ps = [np.asarray(cnn(a11)).reshape(-1, 256) for cnn in m["cnn"]]
    out = {"multifeature": round(float(bpm), 1), "confidence": round(float(confidence), 2)}
    out |= {"degara": round(float(degara), 1), "deeptemp": None, "deepsquare": None, "curve": None}
    if all(len(p) for p in ps):  # (none under one patch)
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


def hear(m, a44, with_maest, with_tempo):
    a16 = m["resample16"](a44)
    duration = round(len(a44) / 44100, 1)
    emb = np.asarray(m["effnet"](a16))
    styles = np.asarray(m["genre"](emb))
    r = {"version": VERSION, "duration": duration, "seconds": None}
    r |= {"effnet": f16(styles.mean(axis=0)), "embedding": f16(emb.mean(axis=0))}
    r["heads"] = {n: round(float(np.asarray(h(emb)).mean(axis=0)[i]), 3) for n, (h, i) in m["heads"].items()}
    r["maest"], r["maest_window"] = maest(m, a16) if with_maest else (None, None)
    r["tempo"], r["key"], r["key_strength"] = tempo(m, a44) if with_tempo else (None, None, None)
    r["curves"], r["parts"] = feel(m, emb, duration)
    return r


def fail(why):
    return {"status": 422, "body": {"error": why}}


def analyse(m, job):
    t = time.time()
    try:
        a44 = decode(job["file"])
    except subprocess.CalledProcessError as e:
        print(f"sense: {job['file']}: {e.stderr.decode(errors='replace').strip()[:300]}", file=sys.stderr)
        return fail("The file can't be decoded.")
    if not len(a44):
        return fail("The file holds no audio.")
    try:
        r = hear(m, a44, job["maest"], job["tempo"])
    except Exception as e:  # a broken file must not stop the worker
        print(f"sense: {job['file']}: {e!r}"[:400], file=sys.stderr)
        return fail("The file can't be analysed.")
    r["seconds"] = round(time.time() - t, 1)
    return {"status": 200, "body": r}


def work(conn):
    """A worker process: loads the models once, then analyses one file per message until the server goes."""
    os.nice(10)
    os.environ |= {"TF_NUM_INTRAOP_THREADS": "1", "TF_NUM_INTEROP_THREADS": "1", "TF_CPP_MIN_LOG_LEVEL": "3"}
    try:
        m = load()
    except Exception as e:
        print(f"sense: the models could not be loaded: {e!r}"[:400], file=sys.stderr)
        m = None
    while True:
        try:
            job = conn.recv()
        except EOFError:
            return
        if m is None:
            conn.send({"status": 500, "body": {"error": "The models could not be loaded."}, "exit": True})
            return
        conn.send(analyse(m, job))


class Worker:
    def __init__(self):
        ctx = get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=work, args=(child,), daemon=True)
        self.proc.start()
        child.close()

    def ask(self, job):
        """The worker's answer, or None when it died on the job."""
        try:
            self.conn.send(job)
            return self.conn.recv()
        except (EOFError, OSError):
            return None

    def stop(self):
        self.proc.kill()
        self.proc.join()
        self.conn.close()


class Pool:
    """Up to `size` workers, started when a request needs one; one that died is left for a new one."""

    def __init__(self, size):
        self.size, self.idle, self.made, self.busy = size, [], 0, 0
        self.cond = threading.Condition()

    def ask(self, job):
        with self.cond:
            while not self.idle and self.made >= self.size:
                self.cond.wait()
            w = self.idle.pop() if self.idle else None
            self.made += w is None
            self.busy += 1
        answer = None
        try:
            if w is not None and not w.proc.is_alive():  # killed while idle
                w.stop()
                w = None
            w = w or Worker()
            answer = w.ask(job)
        finally:
            with self.cond:
                self.busy -= 1
                if answer is None or answer.get("exit"):
                    self.made -= 1
                    if w is not None:
                        w.stop()
                else:
                    self.idle.append(w)
                self.cond.notify()
        return answer


POOL = Pool(WORKERS)


def accepted():
    return ACCEPTED.is_file() or os.environ.get("SENSE_ACCEPT_LICENCE", "").lower() == "yes"


def accept():
    ACCEPTED.write_text(f"The licence of the model weights (CC BY-NC-SA 4.0) was accepted on {time.ctime()}.\n")


def missing():
    return [f for f in FILES if not (MODELS / f).is_file()]


def fetch():
    """Fetches the missing weights in the background, unless that runs already."""
    with LOCK:
        if FETCH["thread"] and FETCH["thread"].is_alive():
            return
        FETCH["thread"] = threading.Thread(target=fetching, daemon=True)
        FETCH["thread"].start()


def fetching():
    for rel in REMOTE:
        for ext in (".json", ".pb"):
            dst = file_of(rel).with_suffix(ext)
            if dst.is_file():
                continue
            FETCH["name"] = dst.name
            part = dst.with_name(dst.name + ".part")
            try:
                with urllib.request.urlopen(BASE + rel + ext, timeout=60) as r, open(part, "wb") as f:
                    shutil.copyfileobj(r, f, 1 << 20)
                part.replace(dst)
                print(f"sense: fetched {dst.name}", file=sys.stderr)
            except Exception as e:  # the next POST /models tries again
                print(f"sense: fetching {dst.name} failed: {e!r}", file=sys.stderr)
                part.unlink(missing_ok=True)
    FETCH["name"] = None


def health():
    gone = missing()
    out = {"status": "ok", "version": VERSION, "ready": not gone, "licence": accepted(), "missing": gone}
    return out | {"fetching": FETCH["name"], "workers": WORKERS, "busy": POOL.busy}


def labels():
    if not LABELS:
        LABELS.extend(meta(GENRE)["classes"])
    return LABELS


def inside(rel):
    """The file a request names, or None when the path leads out of the music folder."""
    if rel.startswith("/") or "\x00" in rel or ".." in Path(rel).parts:
        return None
    root = MUSIC.resolve()
    file = (root / rel).resolve()
    return file if file != root and file.is_relative_to(root) else None


def analyse_request(body):
    rel, with_maest, with_tempo = body.get("path"), body.get("maest", False), body.get("tempo", False)
    if not isinstance(rel, str) or not rel or not isinstance(with_maest, bool) or not isinstance(with_tempo, bool):
        return 400, {"error": "Send a path and, as true or false, maest and tempo."}
    file = inside(rel)
    if file is None:
        return 400, {"error": "The path leads out of the music folder."}
    if missing():
        return 409, {"error": "The models are not there yet."}
    if not file.is_file():
        return 404, {"error": "There is no such file."}
    answer = POOL.ask({"file": str(file), "maest": with_maest, "tempo": with_tempo})
    if answer is None:
        print(f"sense: a worker died on {file}", file=sys.stderr)
        return 500, {"error": "The worker stopped on this file."}
    return answer["status"], answer["body"]


def models_request(body):
    if body.get("accept") is True:
        try:
            accept()
        except OSError:
            return 500, {"error": "The models folder is not writable."}
    if not accepted():
        return 400, {"error": "Accept the licence of the model weights (CC BY-NC-SA 4.0) to fetch them."}
    if missing():
        fetch()
    return 202, health()


class Handler(BaseHTTPRequestHandler):
    server_version = "sense/1"

    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-"):
        if self.path != "/healthz":
            super().log_request(code, size)

    def do_GET(self):
        if self.path == "/healthz":
            self.reply(200, health())
        elif self.path == "/labels" and missing():
            self.reply(409, {"error": "The models are not there yet."})
        elif self.path == "/labels":
            self.reply(200, {"labels": labels()})
        else:
            self.reply(404, {"error": "There is no such page."})

    def do_POST(self):
        routes = {"/analyse": analyse_request, "/models": models_request}
        if self.path not in routes:
            return self.reply(404, {"error": "There is no such page."})
        try:
            size = int(self.headers.get("Content-Length", ""))
            body = json.loads(self.rfile.read(size)) if 0 < size <= LIMIT else None
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self.reply(400, {"error": "Send a JSON object."})
        self.reply(*routes[self.path](body))


def main():
    if os.environ.get("SENSE_ACCEPT_LICENCE", "").lower() == "yes" and not ACCEPTED.is_file():
        try:
            accept()
        except OSError:
            print("sense: the models folder is not writable", file=sys.stderr)
    if accepted() and missing():
        fetch()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"sense: listening on {PORT} with up to {WORKERS} workers, models {'ready' if not missing() else 'missing'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
