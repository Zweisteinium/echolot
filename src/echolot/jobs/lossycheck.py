"""The library's lossy check, by hand (downloads are judged as they arrive: audio.prepare): every library
FLAC not checked yet through both checks (audio.judge; lossprint at the lowest CPU priority), stored in
lossy_checks. Once per audio (the STREAMINFO MD5): neither a retag nor a download judged on arrival
(audio.arrivals) is checked again. apply turns the verdicts into marks (lossy_sourced): lossy marks, ok and
doubtful unmark. ECHOLOT_LOSSPRINT off: nothing.
"""

import datetime
import json
import sqlite3
from collections import Counter
from typing import TYPE_CHECKING

from echolot.library import audio, catalog, filing

if TYPE_CHECKING:
    from echolot.jobs.worker import Run


def run(run: "Run") -> str:
    if not audio.lossprint_on():
        return "off (ECHOLOT_LOSSPRINT)"
    con = run.connect()
    try:
        checks = {r["path"]: r for r in con.execute("SELECT * FROM lossy_checks")}
        flacs = (  # (an unreleased song's file was checked once, when it was uploaded: library/unreleased; of your
            # own library only the songs' copies: library/existing)
            "SELECT path, size, mtime FROM files WHERE lower(path) LIKE '%.flac' AND path NOT LIKE ? AND (path NOT "
            "LIKE '../%' OR path IN (SELECT file FROM songs)) ORDER BY path"
        )
        stale = [r for r in con.execute(flacs, (f"{catalog.UNRELEASED}/%",)) if _stale(r, checks.get(r["path"]))]
        todo = run.todo(stale, lambda r: r["path"])
        arrived = audio.arrivals() if todo else {}
        counts: Counter[str] = Counter()
        for n, row in enumerate(todo, 1):
            if run.ending(n, len(todo)):
                break
            run.say(f"{run.of(n, len(todo))}: {row['path']}", n - 1, len(todo))
            outcome = _one(run, con, row, checks.get(row["path"]), arrived)
            counts[outcome] += 1
            if outcome == "lossy":
                run.note(f"{row['path']}: lossy")
            run.handled.add(row["path"])
        with con:
            con.execute("DELETE FROM lossy_checks WHERE path NOT IN (SELECT path FROM files)")
        marked, unmarked = apply(con)
    finally:
        con.close()
    order = ["lossy", "doubtful", "ok"]
    found = ", ".join(f"{counts[k]} {k}" for k in sorted(counts, key=lambda k: order.index(k) if k in order else 3))
    parts = [found] if found else []
    if marked or unmarked:
        parts.append(f"marked {len(marked)} made from lossy, unmarked {len(unmarked)}")
    if run.left:
        parts.append(f"{run.left} left")
    return "; ".join(parts) or "nothing to do"


def _stale(row: sqlite3.Row, check: sqlite3.Row | None) -> bool:
    """Not checked, or changed since (its size or mtime; a retag too: _one tells it by the audio MD5)."""
    return check is None or (check["size"], check["mtime"]) != (row["size"], row["mtime"])


def _one(run: "Run", con: sqlite3.Connection, row: sqlite3.Row, old: sqlite3.Row | None, arrived: audio.Checks) -> str:
    """Check one library FLAC (its old check, or the one on arrival, stands for the same audio); its verdict, or
    why none."""
    path = run.paths.tracks / row["path"]
    if not path.is_file():
        return "gone"
    md5 = audio.streaminfo_md5(path)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    if old is not None and md5 and old["md5"] == md5:
        moved = "UPDATE lossy_checks SET size = ?, mtime = ? WHERE path = ?"
        with con:
            con.execute(moved, (row["size"], row["mtime"], row["path"]))
        return "retagged"
    if md5 in arrived:
        spec, lp = arrived[md5]
    else:
        spec, lp = audio.spectrum(path), audio.lossprint(path, background=True)
    if lp is None:
        return "not checked (lossprint not installed)"
    verdict, _ = audio.judge(spec, lp)
    with con:
        con.execute(
            "INSERT OR REPLACE INTO lossy_checks (path, size, mtime, md5, spectrum, lossprint, verdict, checked) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (row["path"], row["size"], row["mtime"], md5, json.dumps(spec), json.dumps(lp), verdict, now),
        )
    return verdict


def apply(con: sqlite3.Connection) -> tuple[list[str], list[str]]:
    """The stored verdicts of the files as they are now (their size and mtime) applied to the marks: (the files
    marked made from lossy, those unmarked); the songs' tiers follow."""
    current = (
        "SELECT c.path, c.spectrum, c.lossprint, c.verdict, l.stem IS NOT NULL AS marked "
        "FROM lossy_checks c JOIN files f ON f.path = c.path AND f.size = c.size AND f.mtime = c.mtime "
        "LEFT JOIN lossy_sourced l ON l.stem = substr(c.path, 1, length(c.path) - 5)"
    )
    rows = con.execute(current).fetchall()
    mark = [r for r in rows if r["verdict"] == "lossy" and not r["marked"]]
    unmark = [r for r in rows if r["verdict"] != "lossy" and r["marked"]]
    if mark or unmark:
        today = datetime.date.today().isoformat()
        with filing.LOCK, con:
            for r in mark:
                _, source = audio.judge(json.loads(r["spectrum"] or "{}"), json.loads(r["lossprint"] or "null"))
                add = "INSERT OR IGNORE INTO lossy_sourced (stem, source, detected) VALUES (?, ?, ?)"
                con.execute(add, (r["path"][:-5], source, today))
            stems = [(r["path"][:-5],) for r in unmark]
            con.executemany("DELETE FROM lossy_sourced WHERE stem = ?", stems)
        catalog.match_songs(con)
    return [r["path"] for r in mark], [r["path"] for r in unmark]
