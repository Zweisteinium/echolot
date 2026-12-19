"""A picture's size from its first bytes (services/images)."""

import struct

from echolot.services import images


def test_a_pictures_size_comes_from_its_first_bytes() -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 1140, 1140) + b"\x08\x02"
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 640, 537) + b"\x00" * 10
    webp = b"RIFF\x00\x00\x00\x00WEBPVP8X" + b"\x00" * 8 + (1799).to_bytes(3, "little") + (999).to_bytes(3, "little")
    assert images.dimensions(png) == (1140, 1140)
    assert images.dimensions(b"\xff\xd8" + app0 + sof) == (537, 640)  # (width, height: SOF holds height first)
    assert images.dimensions(webp) == (1800, 1000)
    assert images.dimensions(b"\xff\xd8" + app0) is None and images.dimensions(b"GIF89a") is None
