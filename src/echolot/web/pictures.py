"""Pictures about as large as shown: another size at the host, or a small copy of the one in a file."""

import re
import shutil
import subprocess
import threading
import zlib
from typing import Any
from urllib.parse import quote

SIZES = {"row": 96, "tile": 320, "large": 640}  # px: a row's 40, a tile's 176, the player's and a page's head
_HOSTED = (  # the size's place in a host's address -> row, tile, large
    (re.compile(r"(?<=//i\.scdn\.co/image/ab67616d0000)[0-9a-f]{4}"), ("4851", "1e02", "b273")),
    (re.compile(r"(?<=//i\.scdn\.co/image/ab6761610000)[0-9a-f]{4}"), ("f178", "5174", "e5eb")),
    (re.compile(r"(?<=//mosaic\.scdn\.co/)\d+(?=/)"), ("60", "300", "640")),
    (re.compile(r"(?<=//misc\.scdn\.co/liked-songs/liked-songs-)\d+"), ("64", "300", "640")),
    (re.compile(r"(?<=/)\d+x\d+(?=-\d{6}-\d+-\d+-\d+\.)"), ("80x80", "300x300", "600x600")),  # Deezer
    (re.compile(r"(?<=/)\d+x\d+(?=[a-z]{2}(?:-\d+)?\.\w+$)"), ("80x80", "300x300", "600x600")),  # Apple
    (re.compile(r"(?<=-)(?:t\d+x\d+|large)(?=\.\w+$)"), ("large", "t300x300", "t500x500")),  # SoundCloud
)
SMALL_BYTES = 8 * 1024  # up to this size a picture goes out as it is
_turns = threading.BoundedSemaphore(4)  # ffmpeg runs at a time (some 40 ms each)


def thumb(url: str | None, size: str) -> str:
    if not url:
        return ""
    if url.startswith("/player/cover?"):
        return f"{url}&size={size}"
    at = list(SIZES).index(size)
    for pattern, sizes in _HOSTED:
        url, found = pattern.subn(sizes[at], url, count=1)
        if found:
            break
    return url


def version(s: Any) -> str:
    """Changes with the file, its cover included."""
    return f"{zlib.crc32(f'{s["file"]}:{s["size"]}:{s["mtime"]}'.encode()):x}"


def in_file(s: Any, size: str) -> str:
    """Cached by the browser until the file changes."""
    return thumb(f"/player/cover?song={quote(s['key'], safe='')}&v={version(s)}", size)


def of_song(s: Any, size: str) -> str:
    """Its release's cover, else the file's."""
    return thumb(s["image"], size) or in_file(s, size)


def of_album(a: dict[str, Any], size: str) -> str:
    return thumb(a["image"], size) or in_file(a["songs"][0], size)


def shrink(data: bytes, size: str) -> bytes:
    """As it is if small or unreadable by ffmpeg."""
    if len(data) <= SMALL_BYTES or not shutil.which("ffmpeg"):
        return data
    scale = f"scale='min({SIZES[size]},iw)':-2:flags=area"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        "pipe:0",
        "-frames:v",
        "1",
        "-vf",
        scale,
        "-q:v",
        "3",
        "-f",
        "mjpeg",
        "pipe:1",
    ]
    try:
        with _turns:
            made = subprocess.run(cmd, input=data, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return data
    return made.stdout if made.returncode == 0 and 0 < len(made.stdout) < len(data) else data
