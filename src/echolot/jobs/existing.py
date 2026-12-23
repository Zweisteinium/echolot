"""The Your music folder job: reads your music folder (library/existing.scan), matches the songs to it, and in Copy
mode files a copy of each song found there in Echolot's folder (take_in)."""

import json
import shutil
import sqlite3
from collections import Counter
from pathlib import Path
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
        scanned = existing.scan(con, run.paths.music, opts.folder, say=run.say, stop=run.stop.is_set)
        if not opts.folder:
            found = existing.suggest(run.paths.music)
            with con:
                db.set_meta(con, existing.OFFER, json.dumps(found))
            return f"{scanned}, music found in {found[0][0]}" if found else scanned
        catalog.match_songs(con)
        parts = [scanned, f"{existing.counts(con)['playing']} songs play from it"]
        if opts.mode == "copy":
            parts.append(take_in(run, con))
        return "; ".join(parts)
    finally:
        con.close()


def take_in(run: "Run", con: sqlite3.Connection) -> str:
    """Each song whose copy is a file of your library gets a copy in Echolot's folder, checked and filed as a
    download is (audio.prepare, filing.file_into): it stands in for yours from then on (existing.entries). It
    replaces a worse copy of Echolot's own (yours ranked above it). Your file stays as it is."""
    failed = json.loads(db.get_meta(con, FAILED) or "{}")
    copied = json.loads(db.get_meta(con, existing.COPIED) or "{}")
    sizes = dict(con.execute(f"SELECT path, size FROM files WHERE NOT {existing.OWN}").fetchall())
    order = "service != 'spotify', key"  # one song per file, Spotify's if it has one: its twins follow it (match_songs)
    rows = con.execute(f"SELECT * FROM songs WHERE file LIKE '{existing.PREFIX}%' ORDER BY {order}").fetchall()
    first = {r["file"]: r for r in reversed(rows)}
    todo = run.todo([r for f, r in first.items() if failed.get(f) != sizes.get(f)][::-1])
    staging = run.paths.inbox("existing")
    staging.mkdir(parents=True, exist_ok=True)
    for left in staging.iterdir():  # (of a run that broke off)
        left.unlink()
    keep_hires = options.get(con, options.Files).keep_hires
    counts: Counter[str] = Counter()
    try:
        for n, song in enumerate(todo, 1):
            if run.ending(n, len(todo)):
                break
            file = song["file"]
            run.say(f"Copying {run.of(n, len(todo))}: {file.removeprefix(existing.PREFIX)}", n - 1, len(todo))
            action = _copy_in(run, con, song, staging / f"{n:04d}{Path(file).suffix.lower()}", keep_hires)
            if action == "failed":
                failed[file] = sizes.get(file)
            elif action in ("new", "upgrade"):
                copied[file] = sizes.get(file)
            counts[action] += 1
            run.handled.add(song["key"])
    finally:
        with con:
            db.set_meta(con, FAILED, json.dumps(failed))
            db.set_meta(con, existing.COPIED, json.dumps(copied))
    catalog.match_songs(con)
    done = ", ".join(f"{n} {a}" for a, n in sorted(counts.items()))
    return f"copied in: {done}" + (f", {run.left} left" if run.left else "") if done else "nothing to copy"


def _copy_in(run: "Run", con: sqlite3.Connection, song: sqlite3.Row, tmp: Path, keep_hires: bool) -> str:
    """A song's file of yours copied to `tmp`, checked and filed: file_into's action, or 'failed'."""
    from echolot.jobs.acquire import finish

    try:
        shutil.copy2(run.paths.tracks / song["file"], tmp)
        prepared = audio.prepare(tmp, keep_hires)
    except (OSError, audio.Rejected) as e:
        tmp.unlink(missing_ok=True)
        run.note(f"{song['artist']} – {song['title']}: not copied, {e}")
        return "failed"
    want, source = Want.of(song), (prepared.spectrum or {}).get("source", "")
    named = song["file"].removeprefix(existing.PREFIX)
    info = {"match": "exact", "fake": prepared.fake, "fake_source": source, "replace": True, "file_name": named}
    action, dest = filing.file_into(con, run.paths, prepared.path, want, "library", **info)
    if dest and action in ("new", "upgrade"):
        finish(run, con, dest, want)
    return action
