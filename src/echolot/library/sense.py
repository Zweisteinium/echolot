"""What the analysis container heard in the library's files, and what Echolot makes of it.

The store is sense.db beside the database: one row per file with the models' vectors, the tempo voices and the
curves the player draws from. It can be made again from the audio, so it stays out of the database and its
backups. judge() turns it into each song's genre and tempo (song_genres): in the mode `standard` the model's own
top style, in `full` Echolot's pipeline (library/genres) with the model file genres.npz beside the database, your
own word (genre_labels) and the catalogues' (genre_refs)."""

import datetime
import json
import re
import shutil
import sqlite3
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echolot.library import genres, originals, tempo
from echolot.services import sense as container
from echolot.settings import options

FILE, MODEL = "sense.db", "genres.npz"
SCHEMA = """
CREATE TABLE IF NOT EXISTS heard (
    path TEXT PRIMARY KEY,          -- the library file
    duration REAL,                  -- of the audio, as the container counts it
    asked REAL,                     -- the file's length in the library when it was heard: another is another audio
    version INTEGER NOT NULL,       -- of the container's answer
    effnet BLOB,                    -- 400 style scores, float16
    embedding BLOB,                 -- 1,280 numbers, float16
    maest BLOB,                     -- 400 style scores, float16 (the full mode asks for them)
    heads TEXT,                     -- JSON: voice, danceable, aggressive, happy, party, relaxed, sad
    tempo TEXT,                     -- JSON: multifeature, confidence, degara, curve, and tag, beatport, beat_this
    deeptemp BLOB,                  -- TempoCNN's two tempo distributions, 256 float16 each
    deepsquare BLOB,
    key TEXT,
    key_strength REAL,
    feel TEXT,                      -- JSON: curves, parts, and a beat grid where one is known
    error TEXT,                     -- why the file can't be analysed (then nothing else is set)
    at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
PARTS = ("maest", "tempo", "deeptemp", "deepsquare", "key", "key_strength")  # an answer without them leaves them
MOODS = {"voice": "voice", "danceable": "dance", "aggressive": "aggressive", "happy": "happy", "party": "party"}
MOODS |= {"relaxed": "relaxed", "sad": "sad"}
SAME = 2.0  # s: a file this close in length is the same audio (a retag, or a better file of the recording)
BPM_TAGS = {"vorbis": ("bpm", "tbpm"), "id3": ("TBPM",), "mp4": ("tmpo",)}
SHOP_TAGS = {"vorbis": ("encoder", "comment", "encoded_by", "encodedby"), "id3": ("TENC", "TSSE", "COMM")}
SHOP_TAGS |= {"mp4": ("\xa9too", "\xa9cmt")}
_models: dict[Path, tuple[float, genres.Model]] = {}


def now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def connect(data_dir: Path) -> sqlite3.Connection:
    con = sqlite3.connect(data_dir / FILE, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    return con


def model(data_dir: Path) -> genres.Model | None:
    """The pipeline's model beside the database (read again when the file changes), or None."""
    path = data_dir / MODEL
    if not path.is_file():
        return None
    changed = path.stat().st_mtime
    if path not in _models or _models[path][0] != changed:
        try:
            _models[path] = (changed, genres.Model.load(path))
        except Exception as e:  # (a file cut short, another format, a missing part)
            raise ValueError(f"The model file {MODEL} can't be read: {e}") from e
    return _models[path][1]


RULES = 2  # raise it when the deciding code (here, genres.py, tempo.py) answers differently: all is judged again


def signature(opts: options.Genres, mdl: genres.Model | None) -> str:
    """What judges a song now: a song judged by something else is judged again."""
    version = mdl.version if mdl and opts.mode == "full" else ""
    return f"{opts.mode}:{version}:{'bpm' if opts.bpm else ''}:{RULES}"


def labels(side: sqlite3.Connection) -> list[str]:
    row = side.execute("SELECT value FROM meta WHERE key = 'labels'").fetchone()
    return json.loads(row[0]) if row else []


def set_labels(side: sqlite3.Connection, names: list[str]) -> None:
    with side:
        side.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('labels', ?)", (json.dumps(names),))


def _tagged(snap: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    if snap.get("kind") != "id3":
        return [v for name in names for v in originals.values(snap, name)]
    frames = originals.frames(snap).items()  # (a comment's key carries its language: COMM::eng)
    return [str(x) for key, frame in frames if key.partition(":")[0] in names for x in getattr(frame, "text", [])]


def tag_tempo(snap: dict[str, Any] | None) -> tuple[float | None, bool]:
    """A file's own BPM tag, as it came, and whether a store's name is on the file (Beatport's tags count more)."""
    kind = (snap or {}).get("kind", "")
    if not snap or kind not in BPM_TAGS:
        return None, False
    said, shop = _tagged(snap, BPM_TAGS[kind]), " ".join(_tagged(snap, SHOP_TAGS[kind])).lower()
    found = re.search(r"\d{2,3}(?:[.,]\d+)?", said[0]) if said else None
    bpm = float(found.group().replace(",", ".")) if found else None
    return (bpm if bpm and 40 <= bpm <= 300 else None), "beatport" in shop


@dataclass(frozen=True)
class Waiting:
    """A file to ask the container about, and what for."""

    path: str
    maest: bool
    tempo: bool
    length: float | None = field(default=None, compare=False)  # the file's, in the library
    fresh: bool = field(default=True, compare=False)  # nothing kept of it, or another audio is at its place now


def store(side: sqlite3.Connection, w: Waiting, answer: dict[str, Any], tag: tuple[float | None, bool]) -> None:
    """A file's answer from the container. When only more was asked of a file heard before (MAEST, the tempo), what
    was stored of the rest stays. What was asked and can't be had (MAEST of a song under 30 s) is stored as empty,
    so it is not asked again."""
    old = None if w.fresh else side.execute("SELECT feel, tempo FROM heard WHERE path = ?", (w.path,)).fetchone()
    said, was = answer.get("tempo"), json.loads(old["tempo"]) if old and old["tempo"] else {}
    voices = {} if w.tempo else None
    if said:
        voices = {k: said.get(k) for k in ("multifeature", "confidence", "degara", "curve")}
        voices |= {"tag": tag[0], "beatport": tag[1]} | {k: was[k] for k in ("beat_this", "store") if k in was}
    feel = {"curves": answer["curves"], "parts": answer["parts"]} if answer.get("curves") else None
    if feel and old and old["feel"]:
        feel |= {k: v for k, v in json.loads(old["feel"]).items() if k == "grid"}
    row = {
        "path": w.path,
        "duration": answer["duration"],
        "asked": w.length,
        "version": answer["version"],
        "effnet": container.blob(answer["effnet"]),
        "embedding": container.blob(answer["embedding"]),
        "maest": container.blob(answer.get("maest")) or (b"" if w.maest else None),
        "heads": json.dumps(answer.get("heads") or {}),
        "tempo": json.dumps(voices) if voices is not None else None,
        "deeptemp": container.blob(said.get("deeptemp")) if said else None,
        "deepsquare": container.blob(said.get("deepsquare")) if said else None,
        "key": answer.get("key"),
        "key_strength": answer.get("key_strength"),
        "feel": json.dumps(feel) if feel else None,
        "at": now(),
    }
    kept = PARTS if not w.fresh else ()
    sets = (f"{c} = coalesce(excluded.{c}, {c})" if c in kept else f"{c} = excluded.{c}" for c in row if c != "path")
    keep = ", ".join(sets)
    sql = f"INSERT INTO heard ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}) ON CONFLICT (path) DO UPDATE SET "
    with side:
        side.execute(sql + keep + ", error = NULL", tuple(row.values()))


FAILED = (
    "INSERT INTO heard (path, version, error, asked, at) VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT (path) DO UPDATE SET error = excluded.error, asked = excluded.asked, at = excluded.at"
)


def fail(side: sqlite3.Connection, rel: str, error: str, asked: float | None = None) -> None:
    """A file the container can't analyse: noted, and not asked again until another audio is at its place, or an
    admin has them tried again (retry)."""
    with side:
        side.execute(FAILED, (rel, container.VERSION, error[:300], asked, now()))


def retry(side: sqlite3.Connection) -> int:
    """Forget the failures, so the next run asks about these files again. How many."""
    with side:
        kept = side.execute("UPDATE heard SET error = NULL WHERE error IS NOT NULL AND effnet IS NOT NULL").rowcount
        return kept + side.execute("DELETE FROM heard WHERE error IS NOT NULL").rowcount


def carry(con: sqlite3.Connection, side: sqlite3.Connection) -> int:
    """Files that left the library: a better file of the same recording under the same name (an upgrade to
    FLAC) takes over what was heard, without the beat grid (another encoding starts a moment earlier or later).
    The rest is forgotten. How many were taken over."""
    files = {r["path"]: r["duration"] for r in con.execute("SELECT path, duration FROM files")}
    if not files:  # (a library not scanned yet forgets nothing)
        return 0
    gone = [r for r in side.execute("SELECT path, duration, feel FROM heard") if r["path"] not in files]
    have = {r[0] for r in side.execute("SELECT path FROM heard")}
    by_stem = {p.rpartition(".")[0]: p for p in files if p not in have}
    moved = 0
    with side:
        for r in gone:
            stem = r["path"].rpartition(".")[0]
            new = by_stem.get(stem)
            if new and r["duration"] and files[new] and abs(files[new] - r["duration"]) <= SAME:
                del by_stem[stem]  # (one file takes over from one)
                feel = json.loads(r["feel"]) if r["feel"] else None
                kept = json.dumps({k: v for k, v in feel.items() if k != "grid"}) if feel else None
                sql = "UPDATE heard SET path = ?, feel = ?, asked = ? WHERE path = ?"
                side.execute(sql, (new, kept, files[new], r["path"]))
                moved += 1
            else:
                side.execute("DELETE FROM heard WHERE path = ?", (r["path"],))
    return moved


def waiting(
    con: sqlite3.Connection,
    side: sqlite3.Connection,
    opts: options.Genres,
    limit: int = 0,
    paths: Collection[str] | None = None,
) -> list[Waiting]:
    """The library's files (or those of `paths`) the container is yet to hear, or to hear more of (MAEST for the
    full mode, the tempo), the newest files first. A file whose length changed is another audio: heard again from
    the start."""
    stored = "SELECT path, coalesce(asked, duration) AS length, maest IS NOT NULL AS maest, tempo IS NOT NULL AS tempo, error FROM heard"
    files, args = "SELECT path, duration FROM files WHERE path NOT LIKE '../%'", list(paths or ())  # (Echolot's own)
    if paths is not None:
        among = f"path IN ({', '.join('?' * len(args))})"
        stored, files = f"{stored} WHERE {among}", f"{files} AND {among}"
    heard = {r["path"]: r for r in side.execute(stored, args)}
    want_maest, out = opts.mode == "full", []
    for f in con.execute(files + " ORDER BY mtime DESC", args):
        h = heard.get(f["path"])
        other = h is not None and f["duration"] and h["length"] and abs(f["duration"] - h["length"]) > SAME
        if h is None or other:
            out.append(Waiting(f["path"], want_maest, opts.bpm, f["duration"] or None))  # (0: unknown)
        elif not h["error"] and ((want_maest and not h["maest"]) or (opts.bpm and not h["tempo"])):
            more = (want_maest and not h["maest"], opts.bpm and not h["tempo"])
            out.append(Waiting(f["path"], *more, f["duration"] or None, fresh=False))
        if limit and len(out) >= limit:
            break
    return out


def counts(con: sqlite3.Connection, side: sqlite3.Connection) -> dict[str, int]:
    """For the settings: the library's own files, those heard, those that can't be, and the songs judged."""
    files = {r[0] for r in con.execute("SELECT path FROM files WHERE path NOT LIKE '../%'")}  # (as waiting)
    rows = side.execute("SELECT path, error IS NOT NULL FROM heard").fetchall()
    heard, failed = (sum(1 for p, bad in rows if p in files and bad == which) for which in (0, 1))
    judged = con.execute("SELECT count(*) FROM song_genres").fetchone()[0]
    return {"files": len(files), "heard": heard, "failed": failed, "judged": judged}


def _heard(row: sqlite3.Row) -> genres.Heard | None:
    effnet, embedding = container.numbers(row["effnet"]), container.numbers(row["embedding"])
    if effnet is None or embedding is None:
        return None
    return genres.Heard(effnet=effnet, embedding=embedding, maest=container.numbers(row["maest"]))


def _voices(row: sqlite3.Row, title: str, ref: dict[str, Any]) -> tempo.Voices | None:
    if not row["tempo"]:
        return None
    t = json.loads(row["tempo"])
    store, beats = ref.get("beatport") or t.get("store"), t.get("beat_this")
    return tempo.Voices(
        multifeature=t.get("multifeature"),
        degara=t.get("degara"),
        deeptemp=container.numbers(row["deeptemp"]),
        deepsquare=container.numbers(row["deepsquare"]),
        curve=tuple(t.get("curve") or ()),
        beat_this=(float(beats[0]), float(beats[1])) if beats else None,
        tag=t.get("tag"),
        tag_beatport=bool(t.get("beatport")),
        beatport=(float(store[0]), str(store[1])) if store else None,
        title=title,
    )


def _label(raw: str | None) -> tuple[genres.Label | None, float | None]:
    """Your word on a song as stored: its genres, and its tempo."""
    if not raw:
        return None, None
    d = json.loads(raw)
    names = {k: tuple(d.get(k) or ()) for k in ("yes", "ok", "no")}
    flags = {"typical": bool(d.get("typical")), "learned": bool(d.get("learned", True))}
    label = genres.Label(**names, **flags) if any(names.values()) else None
    return label, (float(d["bpm"]) if d.get("bpm") else None)


def _bands(mdl: genres.Model | None, label: genres.Label | None, genre: str | None) -> list[tuple[float, float]]:
    """The tempo bands a song is judged by: those of the first genre you gave it that has any, else the decided
    genre's."""
    if not mdl:
        return []
    mine = [*label.yes, *label.ok] if label else []
    return next((b for g in mine if (b := mdl.bands(g))), []) if mine else mdl.bands(genre)


def _year(released: str | None) -> int:
    return int(released[:4]) if released and released[:4].isdigit() else 0


SONGS = (
    "SELECT s.key, s.artist, s.title, s.released, s.file, l.label, r.discogs, r.spotify, r.tempo AS ref_tempo, "
    "g.genre, g.second, g.via, g.bpm, g.bpm_sure, g.model FROM songs s JOIN files f ON f.path = s.file "
    "LEFT JOIN genre_labels l ON l.key = s.key LEFT JOIN genre_refs r ON r.key = s.key "
    "LEFT JOIN song_genres g ON g.key = s.key"
)


# your word on an artist's songs counts for the artist rule whether or not the song has a file now
LABELLED = (
    "SELECT s.key, s.artist, s.title, s.released, l.label, NULL AS discogs, NULL AS spotify "
    "FROM genre_labels l JOIN songs s ON s.key = l.key"
)


def _song(r: sqlite3.Row, heard: genres.Heard | None) -> genres.Song:
    discogs, spotify = json.loads(r["discogs"] or "{}"), json.loads(r["spotify"] or "[]")
    return genres.Song(
        key=r["key"],
        artist=r["artist"] or "",
        title=r["title"] or "",
        year=_year(r["released"]),
        heard=heard,
        discogs_styles=tuple(discogs.get("styles") or ()),
        discogs_release=str(discogs.get("release") or ""),
        spotify_genres=tuple(tuple(a) for a in spotify),
        label=_label(r["label"])[0],
    )


def judge(
    con: sqlite3.Connection,
    side: sqlite3.Connection,
    opts: options.Genres,
    mdl: genres.Model | None,
    keys: Iterable[str] | None = None,
) -> int:
    """Judge the songs whose file was heard: `keys`, else every one not judged by what the settings ask now.
    How many songs' genre or tempo changed."""
    sign, only = signature(opts, mdl), set(keys) if keys is not None else None
    rows = con.execute(SONGS).fetchall()
    todo = [r for r in rows if (r["key"] in only if only is not None else r["model"] != sign)]
    if not todo:
        return 0
    full = opts.mode == "full" and mdl is not None
    others = genres.Artists(mdl, (_song(r, None) for r in con.execute(LABELLED))) if full else None
    names, changed, stamp = labels(side), 0, now()
    for r in todo:
        h = side.execute("SELECT * FROM heard WHERE path = ?", (r["file"],)).fetchone()
        heard = _heard(h) if h is not None else None
        if heard is None or (opts.mode == "standard" and not names):  # (judged once there is something to go by)
            if r["model"] is not None:
                with con:
                    con.execute("DELETE FROM song_genres WHERE key = ?", (r["key"],))
            continue
        if full and h["maest"] is None and not h["error"]:  # (the job asks for MAEST: judged when it is there)
            continue
        said = genres.Decision(None, "-")
        if full:
            said = mdl.decide(_song(r, heard), others)
        elif opts.mode == "standard":
            said = genres.Decision(genres.standard(heard, names)[0], "audio")
        beat = None
        if opts.bpm:
            ref, (label, yours) = json.loads(r["ref_tempo"] or "{}"), _label(r["label"])
            voices = _voices(h, r["title"] or "", ref)
            beat = tempo.judge(voices, _bands(mdl, label, said.genre), yours) if voices or yours else None
        detail = {"scores": said.scores} if said.scores else {}
        if beat:
            detail |= {"said": beat.said, "voices": list(beat.voices), "via": beat.via, "in_band": beat.in_band}
            detail |= {"tempos": [list(t) for t in beat.tempos]} if beat.tempos else {}
        new = (said.genre, said.second, said.via, beat.bpm if beat else None, int(bool(beat and beat.sure)))
        changed += new != (r["genre"], r["second"], r["via"], r["bpm"], r["bpm_sure"])
        sql = (
            "INSERT OR REPLACE INTO song_genres (key, genre, second, via, unclear, bpm, bpm_sure, detail, model, decided) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        with con:
            con.execute(sql, (r["key"], *new[:3], said.unclear, *new[3:], json.dumps(detail), sign, stamp))
    filed = "SELECT key FROM songs WHERE file IS NOT NULL AND file != ''"
    with con:
        con.execute(f"DELETE FROM song_genres WHERE key NOT IN ({filed})")
    return changed


def songs_of(con: sqlite3.Connection, paths: Iterable[str]) -> list[str]:
    paths = list(paths)
    marks = ", ".join("?" * len(paths))
    return [r[0] for r in con.execute(f"SELECT key FROM songs WHERE file IN ({marks})", paths)] if paths else []


LABEL = "INSERT OR REPLACE INTO genre_labels (key, label, source, at) VALUES (?, ?, ?, ?)"
REF = "INSERT OR REPLACE INTO genre_refs (key, discogs, spotify, tempo, at) VALUES (?, ?, ?, ?, ?)"


def _text(value: Any) -> str | None:
    return json.dumps(value) if value else None


def take(con: sqlite3.Connection, data_dir: Path, folder: Path) -> dict[str, int]:
    """Take over what was made elsewhere, from the files of `folder` that are there: the pipeline's model
    (genres.npz), your own word on songs (labels.json), the catalogues' (refs.json) and what was heard already
    (sense.db: only files not heard here yet). How many of each."""
    done, stamp = {"model": 0, "labels": 0, "refs": 0, "heard": 0}, now()
    if (folder / MODEL).is_file():
        shutil.copyfile(folder / MODEL, data_dir / f"{MODEL}.new")
        (data_dir / f"{MODEL}.new").replace(data_dir / MODEL)
        done["model"] = 1
    if (folder / "labels.json").is_file():
        said = json.loads((folder / "labels.json").read_text())
        songs, tempos = said.get("songs") or {}, said.get("bpm") or {}
        with con:
            for key in songs.keys() | tempos.keys():
                mine, counted = songs.get(key, {}), tempos.get(key, {})
                yours = {k: v for k, v in mine.items() if k in ("yes", "ok", "no", "typical", "unsure", "learned")}
                yours |= {k: v for k, v in counted.items() if k in ("bpm", "tempos")}
                con.execute(LABEL, (key, json.dumps(yours), str(mine.get("source") or "bpm"), stamp))
        done["labels"] = len(songs.keys() | tempos.keys())
    if (folder / "refs.json").is_file():
        with con:
            for key, r in json.loads((folder / "refs.json").read_text()).items():
                shop = r.get("beatport") or {}
                tempo = {"beatport": [shop["bpm"], shop.get("how") or "title"]} if shop.get("bpm") else None
                found = (_text(r.get("discogs")), _text(r.get("spotify")), _text(tempo))
                if any(found):
                    con.execute(REF, (key, *found, stamp))
                    done["refs"] += 1
    if (folder / FILE).is_file():
        side = connect(data_dir)
        try:
            side.execute("ATTACH DATABASE ? AS other", (str((folder / FILE).resolve()),))
            theirs = {r[1] for r in side.execute("PRAGMA other.table_info(heard)")}
            columns = ", ".join(r[1] for r in side.execute("PRAGMA table_info(heard)") if r[1] in theirs)
            new = f"INSERT OR IGNORE INTO heard ({columns}) SELECT {columns} FROM other.heard"
            with side:
                done["heard"] = side.execute(new).rowcount
                side.execute("INSERT OR IGNORE INTO meta (key, value) SELECT key, value FROM other.meta")
        finally:
            side.close()
    return done


def feel(con: sqlite3.Connection, data_dir: Path, key: str) -> dict[str, Any] | None:
    """What the player's visualizer reads of a song (static/feel.js), or None while its file is not heard:
    genre, styles and their families, tempo and a beat grid where one is known, key, moods as song means and by
    the second, and where the song changes."""
    if not (data_dir / FILE).is_file():
        return None
    judged = "SELECT s.file, g.genre, g.bpm, g.bpm_sure FROM songs s LEFT JOIN song_genres g ON g.key = s.key WHERE s.key = ?"
    song = con.execute(judged, (key,)).fetchone()
    side = sqlite3.connect(f"{(data_dir / FILE).resolve().as_uri()}?mode=ro", uri=True)
    side.row_factory = sqlite3.Row
    try:
        row = side.execute("SELECT * FROM heard WHERE path = ?", (song["file"],)).fetchone() if song else None
        heard, names = (_heard(row) if row is not None else None), labels(side)
    finally:
        side.close()
    if heard is None or not row["feel"]:
        return None
    mdl, drawn = model(data_dir), json.loads(row["feel"])
    mixed = heard.effnet if heard.maest is None else 0.7 * heard.maest + 0.3 * heard.effnet
    styles: dict[str, float] = {}
    for name, v in zip(names, mixed, strict=False):
        plain = name.partition("---")[2] or name
        styles[plain] = max(styles.get(plain, 0.0), float(v))
    top = sorted(styles.items(), key=lambda x: -x[1])[:5]
    voices = json.loads(row["tempo"] or "{}")
    bpm, grid = song["bpm"] or voices.get("multifeature"), drawn.get("grid") or {}
    out = {
        "v": 1,
        "genre": song["genre"],
        "styles": [[n, round(v, 2)] for n, v in top if v >= 0.05],
        "kinds": genres.kinds(song["genre"], styles, mdl),
        "sure": bool(song["bpm_sure"]),
        "key": row["key"],
        "length": round(float(row["duration"] or 0), 1),
        "moods": {MOODS[n]: v for n, v in json.loads(row["heads"] or "{}").items() if n in MOODS},
        "curves": drawn["curves"],
        "parts": drawn["parts"],
    }
    if bpm:
        on_grid = grid.get("bpm") and abs(grid["bpm"] / bpm - 1) < 0.02
        counted = {k: grid[k] for k in ("bpm", "beat", "bar", "down") if k in grid}
        out |= counted if on_grid else {"bpm": round(float(bpm), 2)}
    return out
