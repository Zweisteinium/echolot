"""Draw Echolot's icon: a dot and three rings like a sonar ping, dark blue in the middle, fading and
lighter outwards. Writes the SVG (header, README) and, from the same geometry, favicon.ico (16, 32, 48 px)
and apple-touch-icon.png (180 px on white). Also the covers of SoundCloud's and YouTube's likes (neither has
one): a white heart on the service's colour, like Spotify's Liked Songs. numpy and the standard library only.

  uv run python tools/icons.py
"""

import struct
import zlib
from pathlib import Path

import numpy as np

STATIC = Path(__file__).resolve().parents[1] / "src" / "echolot" / "web" / "static"
INNER, OUTER = "#174ea6", "#6aa9f2"  # the accent blues of the light and the dark theme
DOT = 6.5
RINGS = [(15.0, 4.6, 1.0), (23.0, 3.8, 0.7), (29.6, 2.8, 0.42)]  # radius, width, opacity in a 64 box


def svg() -> str:
    rings = "".join(
        f'<circle cx="32" cy="32" r="{r}" stroke-width="{w}"{f' stroke-opacity="{o}"' if o < 1 else ""}/>'
        for r, w, o in RINGS
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<defs><radialGradient id="echo" cx="32" cy="32" r="32" gradientUnits="userSpaceOnUse">'
        f'<stop offset="0" stop-color="{INNER}"/><stop offset="1" stop-color="{OUTER}"/></radialGradient></defs>'
        f'<g fill="none" stroke="url(#echo)">{rings}</g><circle cx="32" cy="32" r="{DOT}" fill="url(#echo)"/></svg>\n'
    )


def render(size: int, pad: float = 0.0, background: str | None = None) -> np.ndarray:
    """RGBA pixels, 4x4 supersampled; pad: the margin around the 64 box, as a share of the size."""
    n = size * 4
    scale = 64 / (1 - 2 * pad)
    c = ((np.arange(n) + 0.5) / n - 0.5) * scale + 32
    x, y = np.meshgrid(c, c)
    r = np.hypot(x - 32, y - 32)
    alpha = (r <= DOT).astype(float)
    for radius, width, opacity in RINGS:
        alpha = np.maximum(alpha, (np.abs(r - radius) <= width / 2) * opacity)
    t = np.clip(r / 32, 0, 1)[..., None]
    rgb = _rgb(INNER) * (1 - t) + _rgb(OUTER) * t
    a = alpha.reshape(size, 4, size, 4).mean(axis=(1, 3))
    premultiplied = (rgb * alpha[..., None]).reshape(size, 4, size, 4, 3).mean(axis=(1, 3))
    if background:
        colour, a = premultiplied + _rgb(background) * (1 - a[..., None]), np.ones_like(a)
    else:
        colour = premultiplied / np.maximum(a[..., None], 1e-9)
    return np.dstack([colour, a * 255]).round().clip(0, 255).astype(np.uint8)


# each service's colour darker to lighter, top left to bottom right: SoundCloud Orange (#FF5500), YouTube Red (#FF0000)
LIKES = {"soundcloud": ("#d93a00", "#ff5500", "#ffb37a"), "youtube": ("#b00000", "#ff0000", "#ff8080")}
HEART = 0.36  # the heart's width, as a share of the cover's


def likes_cover(size: int, colours: tuple[str, str, str], ss: int = 3) -> np.ndarray:
    """RGBA pixels of a likes cover, `ss` x `ss` supersampled: the colours as a diagonal gradient, a white
    heart in the middle, the icon's: a square on its corner (half diagonal d) and a circle on each upper side,
    2.41 d wide, from d below its middle to 1.21 d above."""
    n = size * ss
    c = (np.arange(n, dtype=np.float32) + 0.5) / n
    x, y = np.meshgrid(c, c)
    t = ((x + y) / 2)[..., None]
    dark, mid, light = (_rgb(h).astype(np.float32) for h in colours)
    rgb = np.where(t < 0.5, dark + (mid - dark) * (t * 2), mid + (light - mid) * (t * 2 - 1))
    d = HEART / (1 + 2**0.5)
    u, v = x - 0.5, 0.5 - y + 0.1035 * d  # (v up; the heart's middle on the cover's)
    lobes = np.minimum((u + d / 2) ** 2, (u - d / 2) ** 2) + (v - d / 2) ** 2 <= d * d / 2
    heart = (np.abs(u) + np.abs(v) <= d) | lobes
    rgb = np.where(heart[..., None], np.float32(255), rgb)
    colour = rgb.reshape(size, ss, size, ss, 3).mean(axis=(1, 3))
    return np.dstack([colour, np.full((size, size), 255, np.float32)]).round().clip(0, 255).astype(np.uint8)


def png(pixels: np.ndarray) -> bytes:
    height, width, _ = pixels.shape
    raw = b"".join(b"\x00" + row.tobytes() for row in pixels)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8 bit RGBA
    chunks = _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + chunks


def ico(images: dict[int, bytes]) -> bytes:
    """An ICO file of PNG images (all browsers read those)."""
    offset, entries, data = 6 + 16 * len(images), b"", b""
    for size, image in images.items():
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset + len(data))
        data += image
    return struct.pack("<HHH", 0, 1, len(images)) + entries + data


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _rgb(hex_colour: str) -> np.ndarray:
    return np.array([int(hex_colour[i : i + 2], 16) for i in (1, 3, 5)], dtype=float)


if __name__ == "__main__":
    (STATIC / "echolot.svg").write_text(svg())
    (STATIC / "favicon.ico").write_bytes(ico({s: png(render(s)) for s in (16, 32, 48)}))
    (STATIC / "apple-touch-icon.png").write_bytes(png(render(180, pad=0.14, background="#ffffff")))
    for service, colours in LIKES.items():
        (STATIC / f"{service}-likes.png").write_bytes(png(likes_cover(640, colours)))
    print("wrote echolot.svg, favicon.ico, apple-touch-icon.png,", ", ".join(f"{s}-likes.png" for s in LIKES))
