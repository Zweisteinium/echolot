"""FLAC frames: where a stream's last frame ends in the file's last bytes (audio.cut_tail)."""


def _table(bits: int, polynomial: int) -> list[int]:
    top, mask, out = 1 << (bits - 1), (1 << bits) - 1, []
    for value in range(256):
        crc = value << (bits - 8)
        for _ in range(8):
            crc = ((crc << 1) ^ polynomial if crc & top else crc << 1) & mask
        out.append(crc)
    return out


CRC8, CRC16 = _table(8, 0x07), _table(16, 0x8005)
BLOCKS = {1: 192} | {n: 576 << (n - 2) for n in range(2, 6)} | {n: 256 << (n - 8) for n in range(8, 16)}
RATE_BYTES = {12: 1, 13: 2, 14: 2}  # a sample rate written out after the header's other fields
LONGEST_HEADER = 16
SHORTEST = 9  # bytes of a frame: header, one subframe, CRC


def _last_sample(data: bytes, at: int, block: int) -> int | None:
    """The number of samples up to the end of the frame whose header is at `at` (`block`: a fixed stream's block
    size, whose frames are numbered); None if no header with its CRC is there."""
    head = data[at : at + LONGEST_HEADER]
    if len(head) < LONGEST_HEADER or head[0] != 0xFF or head[1] & 0xFE != 0xF8 or head[3] & 1:
        return None
    size, rate, lead = head[2] >> 4, head[2] & 15, head[4]
    more = next((n for n in range(8) if not lead & (0x80 >> n)), 8)  # (the number is coded as UTF-8 codes one)
    if more in (1, 8):
        return None
    number, i = lead & (0x7F >> more), 5
    for _ in range(more - 1):
        number, i = number << 6 | head[i] & 0x3F, i + 1
    if size in (6, 7):  # (written out, less one)
        samples, i = int.from_bytes(head[i : i + size - 5], "big") + 1, i + size - 5
    else:
        samples = BLOCKS.get(size, 0)
    i += RATE_BYTES.get(rate, 0)
    crc = 0
    for byte in head[:i]:
        crc = CRC8[crc ^ byte]
    if not samples or i >= LONGEST_HEADER or crc != head[i]:
        return None
    return (number if head[1] & 1 else number * block) + samples


def last_ends(data: bytes, total: int, block: int) -> list[int]:
    """Where in `data`, a stream's last bytes, the frame that ends its `total` samples may end: each place its CRC
    fits (the end itself, and one more by chance in every sixth frame or so), after any zeros there: the CRC fits
    through them, and they may be its own. None: no such frame. Several: the stray bytes repeat it, so the first
    counts and the end of `data` does not."""
    starts, at = [], -1
    while (at := data.find(b"\xff", at + 1)) >= 0:
        if _last_sample(data, at, block) == total:
            starts.append(at)
    if not starts:
        return []
    crc, ends = 0, []
    for i in range(starts[0], len(data)):
        crc = (crc << 8 & 0xFFFF) ^ CRC16[crc >> 8 ^ data[i]]
        if not crc and i + 1 - starts[0] >= SHORTEST:
            ends.append(i + 1)
    return [end for end in ends if end + 1 not in ends and not (starts[1:] and end > starts[1])]
