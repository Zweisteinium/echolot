"""How loud each file is (LUFS, EBU R 128), so that the player plays loud and quiet songs evenly (static/player.js).
The file itself stays as it is. Measured once per audio (table loudness): a retag keeps it."""

import re
import sqlite3
import subprocess
from pathlib import Path

SILENT = -70.0  # ffmpeg's answer for silence: also what a file that does not decode counts as
WAITING = (  # (its length and bitrate tell another audio at the same place; a retag changes neither)
    "FROM files f LEFT JOIN loudness l ON l.path = f.path WHERE f.duration > 0 AND "
    "(l.path IS NULL OR l.duration != f.duration OR l.kbps != f.kbps)"
)


def measure(path: Path) -> float:
    """The loudness of the whole song, at the lowest CPU priority (some half a second)."""
    cmd = ["nice", "-n", "19", "ffmpeg", "-nostdin", "-v", "info", "-nostats", "-i", str(path), "-map", "0:a:0"]
    try:
        r = subprocess.run([*cmd, "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return SILENT
    found = re.findall(r"\bI:\s*(-?[0-9.]+) LUFS", r.stderr.decode(errors="replace"))
    return float(found[-1]) if found else SILENT


def due(con: sqlite3.Connection) -> bool:
    return con.execute(f"SELECT 1 {WAITING} LIMIT 1").fetchone() is not None


def waiting(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """The files to measure, the newest first."""
    return con.execute(f"SELECT f.path, f.duration, f.kbps {WAITING} ORDER BY f.rowid DESC").fetchall()


def store(con: sqlite3.Connection, row: sqlite3.Row, lufs: float) -> None:
    facts = (row["path"], row["duration"], row["kbps"], lufs)
    con.execute("INSERT OR REPLACE INTO loudness (path, duration, kbps, lufs) VALUES (?, ?, ?, ?)", facts)


def levels(con: sqlite3.Connection) -> dict[str, float]:
    """Each measured file's loudness; one without sound has none."""
    return dict(con.execute("SELECT path, lufs FROM loudness WHERE lufs > ?", (SILENT,)).fetchall())
