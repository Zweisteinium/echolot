"""Makes static/ships.bin again: how open each corner of the festival's ship lies (static/ships.js), worked out once on a
graphics card, so that no browser has to. Needed after every change to the ship's shape (tests/test_festival.py tells).

uv run --with playwright python tools/ship_light.py
"""

import base64
import functools
import http.server
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

STATIC = Path(__file__).parent.parent / "src" / "echolot" / "web" / "static"
CHROME = ["--use-angle=gl-egl", "--enable-gpu", "--ignore-gpu-blocklist"]
MAKE = """async () => {
  const ships = await import("/ships.js"), gl = document.createElement("canvas").getContext("webgl2");
  const program = (...code) => {
    const p = gl.createProgram(), at = {};
    code.forEach((text, i) => {
      const s = gl.createShader(i ? gl.FRAGMENT_SHADER : gl.VERTEX_SHADER);
      gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(p, s);
    });
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const { name } = gl.getActiveUniform(p, i); at[name] = gl.getUniformLocation(p, name); }
    return { p, at };
  };
  const { cast, open } = ships.dressed("", 0, [1, 1]), here = { take: (name) => ships.built(name) };
  const fleet = ships.fleet({ gl }, program, { ship: cast, cast, open }, here, Promise.resolve(null));
  await null;
  let file = null;
  for (let i = 0; i < 2000 && !(file = fleet.packed); i++) fleet.prepare([0.6, 0.6, 0.5], false);
  const card = gl.getExtension("WEBGL_debug_renderer_info");
  return [card ? gl.getParameter(card.UNMASKED_RENDERER_WEBGL) : "", btoa(Array.from(file, (v) => String.fromCharCode(v)).join(""))];
}"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass


def main() -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=STATIC))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as play:
        browser = play.chromium.launch(args=CHROME)
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{server.server_port}/manifest.json")
        card, data = page.evaluate(MAKE)
        browser.close()
    file = base64.b64decode(data)
    (STATIC / "ships.bin").write_bytes(file)
    print(f"ships.bin: {len(file)} bytes, made on {card}")


if __name__ == "__main__":
    main()
