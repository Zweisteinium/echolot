"""The screenshots on the landing page and in the README: pages of a built demo (build.py), light and dark, without
the demo's bar, as WebP in site/img. Run it after a change that shows on those pages.

    uv run --with playwright==1.65.2 --with pillow==11.3.0 python tools/site/shots.py <built site> [image ...]"""

import functools
import http.server
import io
import sys
import threading
from pathlib import Path

from build import name
from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
IMG = HERE.parent.parent / "site" / "img"
SHOTS = {"home": "/", "library": "/library", "list": "/lists/spotify:playlist:demo1"}  # image -> page
SHOTS |= {"quality": "/quality", "history": "/activity", "review": "/review", "buy": "/buy", "jobs": "/jobs"}
PHONE = {"library-phone": "/library"}  # the landing page's window onto the demo, on a phone
LAPTOP, SCALE, QUALITY = (1280, 800), 2, 72  # the page as a laptop shows it, sharp on a high-density screen
SIZES = ((LAPTOP, SHOTS), ((390, 620), PHONE))
HIDE = ".demo-bar, .demo-tour { display: none !important; } html { scrollbar-width: none; }"  # (and no scrollbar)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


def main() -> None:
    site, pick = Path(sys.argv[1]).resolve(), sys.argv[2:]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/demo/"
    IMG.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for scheme in ("light", "dark"):
            for (width, height), shots in SIZES:
                todo = {image: url for image, url in shots.items() if not pick or image in pick}
                if not todo:
                    continue
                viewport = {"width": width, "height": height}
                page = browser.new_page(viewport=viewport, device_scale_factor=SCALE, color_scheme=scheme)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
                for image, url in todo.items():
                    page.goto(base + name(url))
                    page.add_style_tag(content=HIDE)
                    page.wait_for_timeout(800)  # (the graphs and panels come in)
                    shot = Image.open(io.BytesIO(page.screenshot()))
                    out = IMG / f"{image}-{scheme}.webp"
                    shot.save(out, "WEBP", quality=QUALITY, method=6)
                    print(f"{out.name}: {out.stat().st_size // 1024} KB")
                page.close()
        browser.close()
    server.shutdown()


if __name__ == "__main__":
    main()
