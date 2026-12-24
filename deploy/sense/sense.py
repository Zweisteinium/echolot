"""Sense: Echolot's optional audio-analysis sidecar.

Echolot asks it over HTTP what the audio models hear in a library file: Discogs-EffNet's 400 styles, embedding
and mood heads, MAEST's styles, the tempo (Essentia's two beat trackers and TempoCNN), the key, and second by
second how the song feels.

This is the server alone, and small (15 MB). The hearing happens in workers (hear.py, nets.py), which start when a
file comes and end after a minute without one, so an idle Sense takes no memory for the models.

The model weights (essentia.upf.edu, CC BY-NC-SA 4.0) are not part of the image. They are fetched into
SENSE_MODELS only once their licence is accepted: SENSE_ACCEPT_LICENCE=yes or POST /models {"accept": true}.
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = 1
MUSIC = Path(os.environ.get("SENSE_MUSIC", "/music"))
MODELS = Path(os.environ.get("SENSE_MODELS", "/models"))
PORT = int(os.environ.get("SENSE_PORT", "8492"))
WORKERS = max(1, int(os.environ.get("SENSE_WORKERS", "2")))
IDLE = 60  # seconds a worker waits for its next file before it ends
MUSIC_RATE = 44100
ACCEPTED = MODELS / "licence-accepted"

BASE = "https://essentia.upf.edu/models/"
EFFNET = "feature-extractors/discogs-effnet/discogs-effnet-bsdynamic-1.onnx"
MAEST = "feature-extractors/maest/discogs-maest-30s-pw-2.onnx"
STYLES = "feature-extractors/discogs-effnet/discogs-effnet-bs64-1.json"  # (the 400 styles' names, both models')
TEMPO = ["tempo/tempocnn/deeptemp-k16-3.pb", "tempo/tempocnn/deepsquare-k16-3.pb"]
# The heads on EffNet's embeddings: name -> (path, the class kept, its name in the curves)
HEADS = {
    "voice": ("classification-heads/voice_instrumental/voice_instrumental-discogs-effnet-1.pb", "voice", "voice"),
    "danceable": ("classification-heads/danceability/danceability-discogs-effnet-1.pb", "danceable", "dance"),
    "aggressive": (
        "classification-heads/mood_aggressive/mood_aggressive-discogs-effnet-1.pb",
        "aggressive",
        "aggressive",
    ),
    "happy": ("classification-heads/mood_happy/mood_happy-discogs-effnet-1.pb", "happy", "happy"),
    "party": ("classification-heads/mood_party/mood_party-discogs-effnet-1.pb", "party", "party"),
    "relaxed": ("classification-heads/mood_relaxed/mood_relaxed-discogs-effnet-1.pb", "relaxed", "relaxed"),
    "sad": ("classification-heads/mood_sad/mood_sad-discogs-effnet-1.pb", "sad", "sad"),
}
REMOTE = [EFFNET, MAEST, STYLES, *TEMPO, *(h[0] for h in HEADS.values())]
REMOTE += [h[0].replace(".pb", ".json") for h in HEADS.values()]
LIMIT = 1 << 16  # bytes of a request body

FETCH = {"name": None, "thread": None}
LOCK = threading.Lock()
LABELS = []


def file_of(rel):
    return MODELS / rel.rsplit("/", 1)[1]


def meta(rel):
    return json.loads(file_of(rel).with_suffix(".json").read_text())


class Worker:
    """hear.py in a process of its own: a job a line, an answer a line."""

    def __init__(self):
        # One allocator arena, and larger blocks straight from the system: what a file took goes back after it
        settings = {"MALLOC_ARENA_MAX": "1", "MALLOC_MMAP_THRESHOLD_": "262144", "OPENBLAS_NUM_THREADS": "1"}
        pipe = subprocess.PIPE
        cmd = [sys.executable, str(Path(__file__).with_name("hear.py"))]
        self.proc = subprocess.Popen(cmd, stdin=pipe, stdout=pipe, env=os.environ | settings)
        self.since = time.monotonic()

    def alive(self):
        return self.proc.poll() is None

    def ask(self, job):
        """The worker's answer, or None when it died on the job."""
        try:
            self.proc.stdin.write(json.dumps(job).encode() + b"\n")
            self.proc.stdin.flush()
            return json.loads(self.proc.stdout.readline())
        except (OSError, ValueError):
            return None

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            with contextlib.suppress(OSError):
                pipe.close()


class Pool:
    """Up to `size` workers, started when a request needs one. One that died is left for a new one, one without work
    for IDLE seconds ends."""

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
            if w is not None and not w.alive():  # killed while idle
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
                    w.since = time.monotonic()
                    self.idle.append(w)
                self.cond.notify()
        return answer

    def rest(self):
        """Ends the workers that had nothing to do for a while."""
        while True:
            time.sleep(IDLE / 4)
            with self.cond:
                done = [w for w in self.idle if time.monotonic() - w.since > IDLE]
                self.idle = [w for w in self.idle if w not in done]
                self.made -= len(done)
            for w in done:
                w.stop()


POOL = Pool(WORKERS)


def accepted():
    return ACCEPTED.is_file() or os.environ.get("SENSE_ACCEPT_LICENCE", "").lower() == "yes"


def accept():
    ACCEPTED.write_text(f"The licence of the model weights (CC BY-NC-SA 4.0) was accepted on {time.ctime()}.\n")


def missing():
    return [f.name for f in map(file_of, REMOTE) if not f.is_file()]


def fetch():
    """Fetches the missing weights in the background, unless that runs already."""
    with LOCK:
        if FETCH["thread"] and FETCH["thread"].is_alive():
            return
        FETCH["thread"] = threading.Thread(target=fetching, daemon=True)
        FETCH["thread"].start()


def fetching():
    for rel in REMOTE:
        dst = file_of(rel)
        if dst.is_file():
            continue
        import urllib.request  # (5 MB that only the first start needs)

        FETCH["name"] = dst.name
        part = dst.with_name(dst.name + ".part")
        try:
            with urllib.request.urlopen(BASE + rel, timeout=60) as r, open(part, "wb") as f:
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
        LABELS.extend(meta(STYLES)["classes"])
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
    threading.Thread(target=POOL.rest, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"sense: listening on {PORT} with up to {WORKERS} workers, models {'ready' if not missing() else 'missing'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
