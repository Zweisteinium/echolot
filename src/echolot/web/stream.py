"""A library file for the player, whole or by Range, with its embedded pictures hidden.

A browser that finds a picture reads megabytes more before the song starts (Chromium: some 5 MB, 12 s on a 4 Mbit/s
line, 0.6 s without). A hidden picture keeps its place and size, so only a few header bytes change."""

import functools
import re
import zlib
from collections.abc import Iterator
from email.utils import formatdate
from pathlib import Path
from typing import BinaryIO

from fastapi import Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.datastructures import MutableHeaders

Patch = tuple[int, bytes]  # (offset, replacement bytes)
CHUNK = 64 * 1024
# "From here to the end" gets this much, and the browser asks for the next piece when it needs it. A browser leaves an
# answer it does not need yet unread, and a few unread songs fill the HTTP/2 connection every other request shares:
# clicks then hung until the player closed (Chromium takes 15 MB per connection)
PIECE = 2 * 1024 * 1024
BLOCKS = 256  # bound on FLAC blocks, ID3 frames or MP4 atoms: a broken header loops no further
PICTURE_KEY = re.compile(rb"(?i)metadata_block_picture=")


def _syncsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _flac(f: BinaryIO) -> list[Patch]:
    out, at = [], 4
    for _ in range(BLOCKS):
        f.seek(at)
        head = f.read(4)
        if len(head) < 4:
            return []
        last, kind, size = head[0] & 0x80, head[0] & 0x7F, int.from_bytes(head[1:], "big")
        if kind == 6:
            out.append((at, bytes([last | 1])))
        elif kind == 4 and size > 4096:  # a picture as a comment, as in Ogg
            out += [(at + 4 + m.start(), b"X") for m in PICTURE_KEY.finditer(f.read(size))]
        at += 4 + size
        if last:
            return out
    return []


def _id3(f: BinaryIO) -> list[Patch]:
    """ID3v2.2 names pictures PIC, 2.3 and 2.4 APIC. Unsynchronised tags are left: their headers may be altered."""
    f.seek(0)
    head = f.read(10)
    major, flags, end = head[3], head[5], 10 + _syncsafe(head[6:10])
    if major not in (2, 3, 4) or flags & 0x80:
        return []
    at, width, out = 10, 6 if major == 2 else 10, []
    if flags & 0x40 and major > 2:  # extended header: its size includes itself in 2.4, not 2.3
        f.seek(10)
        size = f.read(4)
        at += _syncsafe(size) if major == 4 else 4 + int.from_bytes(size, "big")
    for _ in range(BLOCKS):
        if at + width > end:
            break
        f.seek(at)
        frame = f.read(width)
        name = frame[:3] if major == 2 else frame[:4]
        size = frame[3:6] if major == 2 else frame[4:8]
        if not name.strip(b"\0"):  # padding
            break
        if name in (b"PIC", b"APIC"):
            out.append((at, b"X"))
        at += width + (_syncsafe(size) if major == 4 else int.from_bytes(size, "big"))
    return out


def _mp4(f: BinaryIO, size: int) -> list[Patch]:
    """moov/udta/meta/ilst/covr, moov anywhere (often behind the sound)."""
    out: list[Patch] = []

    def walk(at: int, end: int, path: tuple[bytes, ...]) -> None:
        for _ in range(BLOCKS):
            if at + 8 > end:
                return
            f.seek(at)
            head = f.read(16)
            n, kind, width = int.from_bytes(head[:4], "big"), head[4:8], 8
            if n == 1:
                n, width = int.from_bytes(head[8:16], "big"), 16
            elif n == 0:
                n = end - at
            if n < width:
                return
            inside = (*path, kind)
            if inside == (b"moov", b"udta", b"meta", b"ilst", b"covr"):
                out.append((at + 4, b"free"))
            elif inside in ((b"moov",), (b"moov", b"udta"), (b"moov", b"udta", b"meta", b"ilst")):
                walk(at + width, at + n, inside)
            elif inside == (b"moov", b"udta", b"meta"):  # iTunes' meta is a full box: version and flags first
                f.seek(at + width)
                full = f.read(12)[8:12] == b"hdlr"
                walk(at + width + (4 if full else 0), at + n, inside)
            at += n

    walk(0, size, ())
    return out


@functools.cache
def _crc_table() -> tuple[int, ...]:
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else c << 1
        table.append(c & 0xFFFFFFFF)
    return tuple(table)


def _ogg_crc(page: bytes) -> int:
    crc, table = 0, _crc_table()
    for b in page:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[(crc >> 24) ^ b]
    return crc


def _ogg(f: BinaryIO) -> list[Patch]:
    """A key cut by a page's end stays."""
    out, at = [], 0
    for _ in range(BLOCKS):
        f.seek(at)
        head = f.read(27)
        if len(head) < 27 or head[:4] != b"OggS":
            break
        table = f.read(head[26])
        page = bytearray(head + table + f.read(sum(table)))
        hits = list(PICTURE_KEY.finditer(page, 27 + len(table)))
        if hits:
            for m in hits:
                page[m.start()] = ord("X")
            page[22:26] = b"\0\0\0\0"
            out += [(at + m.start(), b"X") for m in hits] + [(at + 22, _ogg_crc(page).to_bytes(4, "little"))]
        if int.from_bytes(head[6:14], "little") not in (0, 2**64 - 1):  # a page with sound: comments came before
            break
        at += len(page)
    return out


@functools.lru_cache(maxsize=512)
def _patches(path: str, size: int, mtime: int) -> tuple[Patch, ...]:
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if head[:4] == b"fLaC":
                return tuple(_flac(f))
            if head[:3] == b"ID3":
                return tuple(_id3(f))
            if head[:4] == b"OggS":
                return tuple(_ogg(f))
            if head[4:8] == b"ftyp":
                return tuple(_mp4(f, size))
    except (OSError, IndexError, ValueError):
        pass
    return ()


def patches(path: Path) -> tuple[Patch, ...]:
    st = path.stat()
    return _patches(str(path), st.st_size, st.st_mtime_ns)


def _patched(data: bytes, at: int, fixes: tuple[Patch, ...]) -> bytes:
    hits = [(offset, new) for offset, new in fixes if offset < at + len(data) and offset + len(new) > at]
    if not hits:
        return data
    buf = bytearray(data)
    for offset, new in hits:
        lo, hi = max(offset, at), min(offset + len(new), at + len(data))
        buf[lo - at : hi - at] = new[lo - offset : hi - offset]
    return bytes(buf)


def _chunks(path: Path, start: int, end: int, fixes: tuple[Patch, ...]) -> Iterator[bytes]:
    with path.open("rb") as f:
        f.seek(start)
        while start < end and (data := f.read(min(CHUNK, end - start))):
            yield _patched(data, start, fixes)
            start += len(data)


def _span(request: Request, size: int, validators: tuple[str, str]) -> tuple[int, int] | None:
    """[start, end) of a single range, else None; also when If-Range names another version."""
    asked, since = request.headers.get("range", ""), request.headers.get("if-range")
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", asked.strip())
    if not m or not (m[1] or m[2]) or (since is not None and since not in validators):
        return None
    if not m[1]:
        return max(size - int(m[2]), 0), size
    return int(m[1]), min(int(m[2]) + 1 if m[2] else int(m[1]) + PIECE, size)


def whole(request: Request, path: Path, media_type: str | None, headers: dict[str, str]) -> FileResponse:
    """The file as it is, an open Range answered with a PIECE."""
    if m := re.fullmatch(r"bytes=(\d+)-", request.headers.get("range", "").strip()):
        MutableHeaders(scope=request.scope)["range"] = f"bytes={m[1]}-{int(m[1]) + PIECE - 1}"
    return FileResponse(path, media_type=media_type, headers=headers)


def answer(request: Request, path: Path, media_type: str | None, headers: dict[str, str]) -> Response:
    fixes = patches(path)
    if not fixes:
        return whole(request, path, media_type, headers)
    st = path.stat()
    size, modified = st.st_size, formatdate(st.st_mtime, usegmt=True)
    tag = f'"{zlib.crc32(f"{st.st_mtime_ns}:{size}".encode()):x}-hidden"'  # not the file's own ETag: other bytes
    out = headers | {"accept-ranges": "bytes", "etag": tag, "last-modified": modified}
    start, end, status = 0, size, 200
    if (span := _span(request, size, (tag, modified))) is not None:
        start, end, status = *span, 206
        if start >= end:
            return Response(status_code=416, headers={"content-range": f"bytes */{size}"})
        out["content-range"] = f"bytes {start}-{end - 1}/{size}"
    out["content-length"] = str(end - start)
    if request.method == "HEAD":
        return Response(status_code=status, headers=out, media_type=media_type)
    return StreamingResponse(_chunks(path, start, end, fixes), status_code=status, headers=out, media_type=media_type)
