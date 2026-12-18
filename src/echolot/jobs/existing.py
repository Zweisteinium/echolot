"""The Your library job: reads your own library (library/existing.scan), matches the songs to it, and in Copy
mode files a copy of each song found there in Echolot's folder (take_in)."""

import json
import shutil
import sqlite3
from collections import Counter
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import audio, catalog, existing, filing
from echolot.library.filing import Want
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

FAILED = "existing_failed"  # meta: {path: size} of your files a copy failed for (not tried again while unchanged)


def run(run: "Run") -> str:
    con = run.connect()
    try:
        opts = options.get(con, options.Existing)
        existing.setup(con, run.paths.music)
        scanned = existing.scan(con, run.paths.music, opts.folder, say=run.say)
        if not opts.folder:
            return scanned
        catalog.match_songs(con)
        parts = [scanned, f"{existing.counts(con)[1]} songs play from your library"]
        if opts.mode == "copy":
            parts.append(take_in(run, con))
        return "; ".join(parts)
    finally:
        con.close()


def take_in(run: "Run", con: sqlite3.Connection) -> str:
    """Each song whose copy is a file of your library gets a copy in Echolot's folder, checked and filed as a
    download is (audio.prepare, filing.file_into): it ranks above yours from then on (catalog.Entry.rank). It
    replaces a worse copy of Echolot's own (yours ranked above it). Your file stays as it is."""
    from echolot.jobs.acquire import finish

    failed = json.loads(db.get_meta(con, FAILED) or "{}")
    sizes = dict(con.execute(f"SELECT path, size FROM files WHERE NOT {existing.OWN}").fetchall())
    rows = con.execute(f"SELECT * FROM songs WHERE file LIKE '{existing.PREFIX}%' ORDER BY key").fetchall()
    todo = run.todo([r for r in rows if failed.get(r["file"]) != sizes.get(r["file"])])
    staging = run.paths.inbox("existing")
    staging.mkdir(parents=True, exist_ok=True)
    keep_hires = options.get(con, options.Files).keep_hires
    counts: Counter[str] = Counter()
    for n, song in enumerate(todo, 1):
        if run.ending(n, len(todo)):
            break
        run.say(f"Copying {run.of(n, len(todo))}: {song['file'].removeprefix(existing.PREFIX)}", n - 1, len(todo))
        src = run.paths.tracks / song["file"]
        tmp = staging / f"{n:04d}{src.suffix.lower()}"
        try:
            shutil.copy2(src, tmp)
            prepared = audio.prepare(tmp, keep_hires)
        except (OSError, audio.Rejected) as e:
            tmp.unlink(missing_ok=True)
            failed[song["file"]] = sizes.get(song["file"])
            run.note(f"{song['artist']} – {song['title']}: not copied, {e}")
            counts["failed"] += 1
            continue
        want, fake = Want.of(song), prepared.fake
        source = (prepared.spectrum or {}).get("source", "")
        info = {"match": "exact", "fake": fake, "fake_source": source, "replace": True, "file_name": song["file"]}
        action, dest = filing.file_into(con, run.paths, prepared.path, want, "library", **info)
        if dest and action in ("new", "upgrade"):
            finish(run, con, dest, want)
        counts[action] += 1
        run.handled.add(song["key"])
    with con:
        db.set_meta(con, FAILED, json.dumps(failed))
    catalog.match_songs(con)
    done = ", ".join(f"{n} {a}" for a, n in sorted(counts.items()))
    return f"copied in: {done}" + (f", {run.left} left" if run.left else "") if done else "nothing to copy"
