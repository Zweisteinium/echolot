"""Each file's loudness (LUFS, EBU R 128) for the player to even out. Measured once per audio, a retag keeps it."""

import re
import sqlite3
import subprocess
from pathlib import Path

SILENT = -70.0  # ffmpeg's answer for silence, also used for undecodable files
WAITING = (  # length and bitrate tell replaced audio, a retag changes neither
    "FROM files f LEFT JOIN loudness l ON l.path = f.path WHERE f.duration > 0 AND "
    "(l.path IS NULL OR l.duration != f.duration OR l.kbps != f.kbps)"
)


def measure(path: Path) -> float:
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
    return con.execute(f"SELECT f.path, f.duration, f.kbps {WAITING} ORDER BY f.rowid DESC").fetchall()


def store(con: sqlite3.Connection, row: sqlite3.Row, lufs: float) -> None:
    facts = (row["path"], row["duration"], row["kbps"], lufs)
    con.execute("INSERT OR REPLACE INTO loudness (path, duration, kbps, lufs) VALUES (?, ?, ?, ?)", facts)


def levels(con: sqlite3.Connection) -> dict[str, float]:
    return dict(con.execute("SELECT path, lufs FROM loudness WHERE lufs > ?", (SILENT,)).fetchall())
