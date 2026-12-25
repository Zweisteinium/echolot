"""A library file's own tags, saved once and never changed (tag_originals), all fields but pictures. Cleaning
(library/cleaning) only touches files whose original is saved, so put_back can restore."""

import base64
import io
import json
import sqlite3
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from echolot import db
from echolot.library import rules

PICTURES = {"metadata_block_picture", "covr"}  # and ID3's APIC
RELEASE_ID = {  # the MusicBrainz release a file says it is from
    "vorbis": "musicbrainz_albumid",
    "id3": "TXXX:MusicBrainz Album Id",
    "mp4": "----:com.apple.iTunes:MusicBrainz Album Id",
}
ALBUM_NAME = {"vorbis": "album", "id3": "TALB", "mp4": "\xa9alb"}
RETIRED = "/"  # a retired file's original is kept under its inbox path (/music/inbox/...)
# albums whose files all name one MusicBrainz release of that name, which no other album's file names
_NAME = "substr({0}, instr({0}, char(31)) + 1)"
AGREE = (
    "SELECT o.album FROM tag_originals o WHERE o.album != '' GROUP BY o.album HAVING count(DISTINCT o.release) = 1 "
    f"AND min(o.release) != '' AND {_NAME.format('min(o.release)')} = {_NAME.format('o.album')} AND (SELECT "
    "count(DISTINCT x.album) FROM tag_originals x WHERE x.release = min(o.release) AND x.album != '') = 1"
)


def kind(t: Any) -> str:
    """id3 (MP3, WAV), mp4 (M4A) or vorbis (FLAC, Ogg, Opus)."""
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

    return "id3" if isinstance(t, ID3) else "mp4" if isinstance(t, MP4Tags) else "vorbis"


def snapshot(path: Path) -> dict[str, Any]:
    """Without pictures, {"kind": ""} without tags."""
    from mutagen import File

    return of(File(path))


def of(m: Any) -> dict[str, Any]:
    t = m.tags if m is not None else None
    if t is None:
        return {"kind": ""}
    k = kind(t)
    if k == "id3":
        from mutagen.id3 import ID3

        copy = ID3()
        for frame in t.values():
            if frame.FrameID != "APIC":
                copy.add(frame)
        buf = io.BytesIO()
        copy.save(buf, v1=0, v2_version=4, padding=lambda info: 0)
        return {"kind": k, "id3": base64.b64encode(buf.getvalue()).decode()}
    if k == "mp4":
        atoms = {key: [_out(v) for v in vs] if isinstance(vs, list) else _out(vs) for key, vs in t.items()}
        return {"kind": k, "atoms": {key: v for key, v in atoms.items() if key not in PICTURES}}
    return {"kind": k, "pairs": [[key, value] for key, value in t if key.lower() not in PICTURES]}


def _out(v: Any) -> dict[str, Any]:
    from mutagen.mp4 import MP4FreeForm

    if isinstance(v, MP4FreeForm):
        return {"f": base64.b64encode(bytes(v)).decode(), "d": int(v.dataformat)}
    if isinstance(v, bool):
        return {"b": v}
    if isinstance(v, int):
        return {"i": v}
    if isinstance(v, tuple):
        return {"p": list(v)}
    if isinstance(v, bytes):
        return {"r": base64.b64encode(v).decode()}
    return {"s": str(v)}


def _in(v: dict[str, Any]) -> Any:
    from mutagen.mp4 import AtomDataType, MP4FreeForm

    if "f" in v:
        return MP4FreeForm(base64.b64decode(v["f"]), dataformat=AtomDataType(v["d"]))
    if "b" in v:
        return v["b"]
    if "i" in v:
        return v["i"]
    if "p" in v:
        return tuple(v["p"])
    return base64.b64decode(v["r"]) if "r" in v else v["s"]


def atom(raw: Any) -> Any:
    return [_in(v) for v in raw] if isinstance(raw, list) else _in(raw)


def pack(snap: dict[str, Any]) -> bytes:
    return zlib.compress(json.dumps(snap, ensure_ascii=False).encode(), 6)


def unpack(blob: bytes) -> dict[str, Any]:
    return json.loads(zlib.decompress(blob))


def frames(snap: dict[str, Any]) -> dict[str, Any]:
    from mutagen.id3 import ID3

    return dict(ID3(io.BytesIO(base64.b64decode(snap["id3"]))).items()) if snap.get("id3") else {}


def values(snap: dict[str, Any], key: str) -> list[str]:
    """Vorbis names in any case."""
    k = snap.get("kind")
    if k == "vorbis":
        return [v for name, v in snap["pairs"] if name.lower() == key.lower()]
    if k == "mp4":
        found = atom(snap["atoms"].get(key, []))
        return [bytes(v).decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in found]
    if k == "id3":
        frame = frames(snap).get(key)
        return [str(x) for x in getattr(frame, "text", [])] if frame is not None else []
    return []


def release(snap: dict[str, Any]) -> str:
    """'mbid\\x1falbum', '' without one."""
    k = snap.get("kind", "")
    mbid = (values(snap, RELEASE_ID[k]) or [""])[0].strip().lower() if k in RELEASE_ID else ""
    return f"{mbid}\x1f{rules.fold(' '.join(values(snap, ALBUM_NAME[k]))).strip()}" if mbid else ""


def album_key(albumartist: str, album: str) -> str:
    return f"{rules.fold(albumartist).strip()}\x1f{rules.fold(album).strip()}"


# ---------------------------------------------------------------- the table


def missing(con: sqlite3.Connection, limit: int = 0) -> list[str]:
    """Files without an original, or whose length differs (replaced by hand). Not your music folder's."""
    sql = (
        "SELECT f.path FROM files f LEFT JOIN tag_originals o ON o.path = f.path WHERE (o.path IS NULL OR "
        "abs(coalesce(o.duration, f.duration, 0) - coalesce(f.duration, o.duration, 0)) > 2) AND f.path NOT LIKE "
        "'../%' ORDER BY f.path"
    )
    return [r[0] for r in con.execute(sql + (f" LIMIT {int(limit)}" if limit else ""))]


def save(con: sqlite3.Connection, rel: str, path: Path, again: bool = False) -> bool:
    """True if saved now. `again` overwrites. An unreadable file gets an empty one."""
    if not again and con.execute("SELECT 1 FROM tag_originals WHERE path = ?", (rel,)).fetchone():
        return False
    from mutagen import File

    try:
        m = File(path)
        snap, duration = of(m), float(getattr(getattr(m, "info", None), "length", 0) or 0)
    except Exception as e:
        snap, duration = {"kind": "", "error": str(e)[:200]}, None
    row = (rel, db.now(), duration, pack(snap), release(snap))
    sql = "INSERT OR REPLACE INTO tag_originals (path, taken, duration, tags, release) VALUES (?, ?, ?, ?, ?)"
    with con:
        con.execute(sql, row)
    return True


def load(con: sqlite3.Connection, rel: str) -> dict[str, Any] | None:
    row = con.execute("SELECT tags FROM tag_originals WHERE path = ?", (rel,)).fetchone()
    return unpack(row[0]) if row else None


def state(con: sqlite3.Connection, rel: str) -> sqlite3.Row | None:
    """Without the tags. mode '' : never cleaned."""
    return con.execute("SELECT path, mode, facts, album FROM tag_originals WHERE path = ?", (rel,)).fetchone()


def agrees(con: sqlite3.Connection, album: str) -> bool:
    """Whether the album's files prove their album facts (AGREE's rule for one album)."""
    found = con.execute("SELECT DISTINCT release FROM tag_originals WHERE album = ?", (album,)).fetchall()
    if len(found) != 1 or not found[0][0] or found[0][0].partition("\x1f")[2] != album.partition("\x1f")[2]:
        return False
    sql = "SELECT 1 FROM tag_originals WHERE release = ? AND album != ? AND album != '' LIMIT 1"
    return con.execute(sql, (found[0][0], album)).fetchone() is None


def note(con: sqlite3.Connection, rel: str, album: str, mode: str | None = None, facts: bool = False) -> None:
    """The album the file is tagged with, and how it is cleaned."""
    with con:
        if mode is None:
            con.execute("UPDATE tag_originals SET album = ? WHERE path = ? AND album != ?", (album, rel, album))
        else:
            sql = "UPDATE tag_originals SET album = ?, mode = ?, facts = ? WHERE path = ?"
            con.execute(sql, (album, mode, int(facts) if mode else None, rel))


def move(con: sqlite3.Connection, old: str, new: str) -> None:
    """Keeps the original across a rename, retire or restore (no commit). A retired one is in no album."""
    if old == new:
        return
    con.execute("DELETE FROM tag_originals WHERE path = ?", (new,))
    album = "album = '', " if new.startswith(RETIRED) else ""
    con.execute(f"UPDATE tag_originals SET {album}path = ? WHERE path = ?", (new, old))


def drop(con: sqlite3.Connection, rels: list[str]) -> None:
    """No commit."""
    con.executemany("DELETE FROM tag_originals WHERE path = ?", [(r,) for r in rels])


def forget(con: sqlite3.Connection, folders: list[str]) -> None:
    with con:
        for d in folders:
            con.execute("DELETE FROM tag_originals WHERE substr(path, 1, ?) = ?", (len(d) + 1, d + "/"))


# ---------------------------------------------------------------- putting back


def put_back(t: Any, snap: dict[str, Any], skip: Callable[[str], bool]) -> list[str]:
    """Restores fields that are gone or hold only some of their values. Fields edited otherwise and `skip(key)`
    ones stay. Returns the keys."""
    k = snap.get("kind")
    if not k or k != kind(t):
        return []
    back = []
    if k == "vorbis":
        was: dict[str, list[str]] = {}
        for name, v in snap["pairs"]:
            was.setdefault(name.lower(), []).append(v)
        for name, old in was.items():
            if not skip(name) and _taken(list(t.get(name, [])), old):
                t[name] = old
                back.append(name)
    elif k == "mp4":
        for key, raw in snap["atoms"].items():
            old, now = atom(raw), t.get(key)
            if skip(key) or now == old:
                continue
            if (
                isinstance(old, list) and now is not None and not _taken(list(now), old)
            ):  # an emptied one comes back too
                continue
            if not isinstance(old, list) and now is not None:
                continue
            t[key] = old
            back.append(key)
    else:
        for key, frame in frames(snap).items():
            if not skip(key) and _taken(_frame_values(t.get(key)), _frame_values(frame)):
                t.add(frame)
                back.append(key)
    return back


def _frame_values(frame: Any) -> list[Any]:
    if frame is None:
        return []
    if hasattr(frame, "people"):
        return [tuple(p) for p in frame.people]
    if hasattr(frame, "text"):
        return [str(x) for x in frame.text]
    return [getattr(frame, "data", None) or getattr(frame, "url", None) or repr(frame)]


def _taken(now: list[Any], old: list[Any]) -> bool:
    """`now` is what cleaning left of `old`: a subset, or nothing."""
    return now != old and all(v in old for v in now)
