"""The visualizer's film on the landing page: its looks as the demo plays them, on the graphics card, one flowing into
the next. Run it after a change that shows there.

    uv run --with playwright==1.65.2 --with pillow==11.3.0 python tools/site/film.py <built site>"""

import base64
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright
from shots import BARE, GPU, HIDE, NO_HAT, served

OUT = Path(__file__).parent.parent.parent / "site" / "video" / "visualizer.mp4"
# look, the place its festival is in, the song and where it starts, seconds shown
CLIPS = [("festival", "", "High Technologic Beat Explosion", 60, 7), ("", "", "Everything Is Groovy", 20, 5)]
CLIPS += [("festival", "mountains", "Cut and Run", 45, 6), ("fluid", "", "Night Owl", 60, 5)]
SIZE, FPS, BLEND, SETTLE = (1280, 720), 30, 0.8, 7  # SETTLE: seconds before a clip, for what grows and moves in
PLAY = """async ([theme, place, title, from]) => {
  const open = await (await fetch("songs/queue.json")).json(), P = EcholotPlayer;
  P.visual({ ...P.visual(), theme, place });
  P.play(open.songs, Math.max(open.songs.findIndex((s) => s.title === title), 0), open.title, open.list);
  P.seek(from);
  P.stage(true);
  if (!theme) for (let i = 0; i < 50 && !P.look("mandala"); i++) await new Promise((done) => setTimeout(done, 100));
}"""
RECORD = """async ([seconds, fps]) => {
  const stream = document.querySelector(".stage-canvas").captureStream(fps), parts = [];
  const film = new MediaRecorder(stream, { mimeType: "video/webm;codecs=vp9", videoBitsPerSecond: 40e6 });
  film.ondataavailable = (e) => parts.push(e.data);
  const ended = new Promise((done) => (film.onstop = done));
  film.start();
  setTimeout(() => film.stop(), seconds * 1000);
  await ended;
  const read = new FileReader();
  return new Promise((done) => { read.onload = () => done(read.result.split(",")[1]); read.readAsDataURL(new Blob(parts)); });
}"""


def clip(base: str, folder: Path, n: int) -> Path:
    look, place, title, start, seconds = CLIPS[n]
    out = folder / f"{n}.webm"
    with sync_playwright() as p:
        browser = p.chromium.launch(args=GPU)
        page = browser.new_page(viewport=dict(zip(("width", "height"), SIZE, strict=True)), color_scheme="dark")
        page.add_init_script(NO_HAT)
        page.goto(base + "index.html")
        page.add_style_tag(content=HIDE + BARE)
        page.evaluate(PLAY, [look, place, title, start - SETTLE])
        page.wait_for_timeout(SETTLE * 1000)
        out.write_bytes(base64.b64decode(page.evaluate(RECORD, [seconds + BLEND + 0.3, FPS])))
        browser.close()
    return out


def main() -> None:
    with served(Path(sys.argv[1])) as base, tempfile.TemporaryDirectory(dir=Path.home() / ".cache") as temp:
        with ThreadPoolExecutor(2) as two:  # (more at once and the graphics card falls behind)
            clips = list(two.map(lambda n: clip(base, Path(temp), n), range(len(CLIPS))))
        same = f"setpts=PTS-STARTPTS,fps={FPS},scale={SIZE[0]}:{SIZE[1]},setsar=1,format=yuv420p,settb=1/{FPS}"
        parts = [f"[{n}:v]{same}[v{n}]" for n in range(len(clips))]
        last, at = "v0", 0.0
        for n in range(1, len(clips)):
            at += CLIPS[n - 1][4]
            parts.append(f"[{last}][v{n}]xfade=transition=fade:duration={BLEND}:offset={at:.2f}[x{n}]")
            last = f"x{n}"
        whole = at + CLIPS[-1][4]
        command = ["ffmpeg", "-y", "-loglevel", "error", *(a for c in clips for a in ("-i", str(c)))]
        command += ["-filter_complex", ";".join(parts), "-map", f"[{last}]", "-t", f"{whole:.2f}", "-c:v", "libx264"]
        command += ["-preset", "slow", "-crf", "31", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT)]
        subprocess.run(command, check=True)
    print(f"{OUT.name}: {whole:.0f} s, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
