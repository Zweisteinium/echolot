"""Files uploaded by hand: missing songs, or better copies of library songs. They wait in inbox/upload/<batch>/,
each checked once, its song is guessed, and an imported file is that song whatever its names or length. The rest
of the batch is deleted, as is a batch left alone for KEEP_SECONDS.
"""

import dataclasses
import json
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echolot.library import audio, catalog, discover, filing, identity, origin, recordings, rules
from echolot.library.arrivals import finish
from echolot.library.filing import Paths, Want

if TYPE_CHECKING:
    from echolot.settings.vault import Vault

KEEP_SECONDS = 24 * 3600  # a batch nobody imported or cancelled is deleted after this
QUIETER = 3.0  # dB RMS under your copy from which an upload is no better: recorded at a lower volume
QUIET_PEAK = -9.0  # dBFS, releases peak near 0 (recorded at 25 %: -12)
BATCH = re.compile(r"[0-9a-f]{16}")


@dataclass
class File:
    """An uploaded file as checked. n: its place in the batch, path: after audio.prepare."""

    n: int
    name: str
    path: Path | None = None
    seconds: float = 0
    kbps: int = 0
    tier: str = ""
    artist: str = ""
    title: str = ""
    error: str = ""
    source: str = ""  # a fake FLAC: the lossy file the spectrum check estimates it was made from
    band: int = 0  # Hz up to which it has sound (a lossy encoder's edge), 0: full range
    peak: float | None = None
    rms: float | None = None
    spotify_id: str = ""
    isrc: str = ""


@dataclass
class Fit:
    """A file as a song: diff is its length off the song's (s). fingerprint is the share of equal bits (same
    recording from identity.SAME, another song about 0.55), waveform the correlation (same master from
    WAVE_SAME), against the release's preview and your copy."""

    diff: float | None
    fingerprint: float | None = None
    waveform: float | None = None
    copy_fingerprint: float | None = None
    copy_waveform: float | None = None
    preview_id: int | None = None  # the Deezer track of the preview
    apple: str = ""  # else its Apple Music page


def folder(paths: Paths, batch: str) -> Path:
    if not BATCH.fullmatch(batch):
        raise ValueError("no such upload")
    return paths.inbox("upload") / batch


def start(paths: Paths) -> str:
    """A new, empty batch."""
    purge(paths)
    batch = secrets.token_hex(8)
    folder(paths, batch).mkdir(parents=True)
    return batch


_NUMBER = threading.Lock()  # files added at the same time get numbers of their own


def add(paths: Paths, batch: str, name: str, fileobj: Any, keep_hires: bool = False) -> File:
    """Save and check an uploaded file as the batch's next number. ValueError when the batch is gone."""
    d = folder(paths, batch)
    with _NUMBER:
        if not d.is_dir():
            raise ValueError("no such upload")
        taken = (re.match(r"\d+", p.name) for p in d.iterdir())
        n = 1 + max((int(m.group()) for m in taken if m), default=0)
        base = Path(name or "file").name
        stem, ext = re.sub(r"[^\w\-. ()&',!]+", "_", Path(base).stem), Path(base).suffix.lower()
        stem = stem.encode()[:120].decode("utf-8", "ignore") or "file"
        dest = d / f"{n:02d} {stem}{ext}"
        dest.touch()  # the number is taken
    with dest.open("wb") as out:
        shutil.copyfileobj(fileobj, out)
    f = File(n, base)
    try:
        prepared = audio.prepare(dest, keep_hires)
        f.path = prepared.path
        f.seconds, f.kbps = audio.probe(prepared.path)
        f.tier = tier(prepared.path, f.kbps, prepared.fake)
        f.source, f.band = (prepared.spectrum or {}).get("source", ""), _band(prepared.spectrum)
        artists, f.title = audio.read_tags(prepared.path)
        f.artist = ", ".join(dict.fromkeys(artists))
        f.peak, f.rms = audio.levels(prepared.path)
        f.spotify_id, f.isrc = audio.read_spotify_id(prepared.path), audio.read_isrc(prepared.path).upper()
    except audio.Rejected as e:
        f.error = str(e)
    if d.is_dir():  # cancelled meanwhile
        _save(d, f)
    return f


def tier(path: Path, kbps: int, fake: bool) -> str:
    return catalog.Entry(f"-/-{path.suffix}", 0, kbps, fake).quality


def files(paths: Paths, batch: str) -> list[File]:
    d = folder(paths, batch)
    out = []
    # only the batch's own records ("01.json", an upload named "x.json" is saved as "01 x.json"), and only files
    # inside the batch, whatever a record says
    for p in sorted(p for p in d.glob("*.json") if re.fullmatch(r"\d+\.json", p.name)) if d.is_dir() else []:
        raw = json.loads(p.read_text())
        path = Path(raw["path"]) if raw.get("path") else None
        raw["path"] = path if path and path.resolve().parent == d.resolve() else None
        out.append(File(**{k: v for k, v in raw.items() if k in _FIELDS}))  # a field gone since is dropped
    return out


_FIELDS = {f.name for f in dataclasses.fields(File)}


def _save(d: Path, f: File) -> None:
    raw = dataclasses.asdict(f) | {"path": str(f.path) if f.path else None}
    (d / f"{f.n:02d}.json").write_text(json.dumps(raw))


def tagged(con: sqlite3.Connection, f: File, songs: dict[str, sqlite3.Row]) -> str | None:
    """The song a file's tags name: its Spotify track (also as relinked), else its ISRC, a missing song first."""
    if f.error:
        return None
    if f.spotify_id:
        if (key := f"spotify:{f.spotify_id}") in songs:
            return key
        sql = "SELECT song_key FROM availability WHERE state = 'replaced' AND detail = ?"
        for (key,) in con.execute(sql, (f"spotify:{f.spotify_id}",)):
            if key in songs:
                return key
    if f.isrc:
        same = [s for s in songs.values() if (s["isrc"] or "").upper() == f.isrc]
        if same:
            return max(same, key=needs)["key"]
    return None


def guess(f: File, songs: list[sqlite3.Row]) -> str | None:
    """The song a file most likely is, of those whose core title its names hold, missing songs first."""
    if f.error:
        return None
    stem = re.sub(r"^\d{2} ", "", Path(f.path).stem if f.path else f.name)
    text = f" {rules.title_key(f.title)} {rules.title_key(stem)} "
    best: tuple[float, bool, float, str] | None = None
    for s in songs:
        core = rules.title_key(rules.segments(s["title"])[0])
        if not core or f" {core} " not in text:
            continue
        match, _ = rules.identify(s["artist"], s["title"], [f.artist], f.title, stem, [], f.seconds, s["length"], 6)
        score = {"exact": 3, "probable": 2}.get(match or "", 0)
        if not score and any(f" {w} " in rules.words(f"{f.artist} {stem}") for w in rules.artist_words(s["artist"])):
            score = 1  # the title and the artist somewhere, never another artist's song of that title
        if score:
            cand = (score, needs(s), -abs((f.seconds or 0) - (s["length"] or 0)), s["key"])
            best = max(best, cand) if best else cand
    return best[3] if best else _by_title(f, stem, songs)


def _by_title(f: File, stem: str, songs: list[sqlite3.Row]) -> str | None:
    """For a file naming no artist: the one song with its whole title within 2 s. Two such: none."""
    if not f.seconds or f.artist or " - " in stem:  # an artist named: guess's rules apply
        return None
    names = {k for k in (rules.title_key(f.title), rules.title_key(stem)) if k}
    fits = [s for s in songs if rules.title_key(s["title"]) in names and abs(f.seconds - (s["length"] or 0)) <= 2]
    return fits[0]["key"] if len(fits) == 1 else None


def names(f: File) -> tuple[str, str]:
    """(artist, title) by tags, else by the file name, ('', '') if neither."""
    if f.artist and f.title:
        return f.artist, f.title
    stem = re.sub(r"^\d{2} ", "", Path(f.path).stem if f.path else Path(f.name).stem)  # its number in the batch
    stem = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", stem)  # "01 - ", "01. "
    artist, sep, title = stem.partition(" - ")
    if sep and artist.strip() and title.strip():
        return f.artist or artist.strip(), f.title or title.strip()
    return f.artist, f.title


@dataclass
class Release:
    """A release the file may be. verdict: 'released' (its recording and length), 'resembles' (another edit or
    length, or unclear) or '' (only the names, no preview)."""

    result: discover.Result
    fit: Fit
    verdict: str


CANDIDATES = 3  # previews compared, a request each
NEAR = 6.0  # s (or 3 %) off the release's length that is still its edit


def release(f: File, artist: str, title: str, search: Any, loose: bool = False) -> Release | None:
    """Is the file a release? Searches the catalogue (Deezer: it gives previews) for its names, with `loose`
    also by title alone (released under another name). None when nothing is named so or only other recordings.
    Raises catalogs.CatalogError."""
    if f.error or f.path is None or not artist.strip() or not title.strip():
        return None
    core = rules.title_key(rules.segments(title)[0])
    named: list[discover.Result] = []
    for query in (f"{artist} {title}", title) if loose else (f"{artist} {title}",):
        results = [r for r in discover.merge(search(query)) if r.seconds]
        named = [r for r in results if core and rules.title_key(rules.segments(r.title)[0]) == core][:CANDIDATES]
        if named:
            break
    mine = identity.fingerprint(f.path)
    best: tuple[tuple[bool, float], discover.Result, float, bytes] | None = None
    for r in named:
        url = next((h.preview for h in r.sources if h.preview), "")
        clip = identity.clip(url) if url and mine is not None and len(mine) else None
        ref = identity.fingerprint(clip) if clip else None
        if ref is None or not len(ref):
            continue
        fp = round(identity.similarity(ref, mine), 2)
        rank = (fp >= identity.SAME and _near(f.seconds, r.seconds), fp)
        if best is None or rank > best[0]:
            best = (rank, r, fp, clip)
    if best is None:
        return Release(named[0], Fit(_diff(f.seconds, named[0].seconds)), "") if named else None
    (released, _), r, fp, clip = best
    if fp <= identity.OTHER:
        return None
    wave = identity.waveform(f.path, clip)
    fit = Fit(_diff(f.seconds, r.seconds), fp, round(wave, 2) if wave is not None else None)
    return Release(r, fit, "released" if released else "resembles")


def _near(seconds: float, length: float) -> bool:
    return not seconds or not length or abs(seconds - length) <= max(NEAR, 0.03 * length)


def _diff(seconds: float, length: float) -> float | None:
    return round(seconds - length) if seconds and length else None


def have_as(con: sqlite3.Connection, paths: Paths, f: File, title: str) -> str:
    """The library file with the same audio as the upload, '' if none."""
    if f.error or f.path is None or not title:
        return ""
    e = recordings.already(paths, f.path, title, f.seconds, recordings.Index(catalog.Catalog.from_db(con)))
    return e.path if e else ""


def needs(song: sqlite3.Row) -> bool:
    """Missing, or covered by a close match (another version)."""
    return not song["file"] or bool(song["close_match"])


def copy_label(song: sqlite3.Row) -> str:
    return {"lossless": "FLAC", "fake": "fake FLAC"}.get(song["quality"] or "", f"{song['kbps'] or '?'} kbps")


# a fake FLAC's worth in kbps, by the source the spectrum check estimates
SOURCE_KBPS = {"~128 kbps": 128, "~160-192 kbps": 176, "~256 kbps / V0": 256}
MORE = 1.25  # a better lossy copy has a quarter more
SLACK = 1000  # Hz: a band less lower is the same (above 19 kHz a few hundred go unheard, 128 kbps stops at 16)


def worth(tier: str, kbps: int, source: str = "") -> float:
    """A copy's quality as kbps. A lossy file a quarter above its estimated source (e.g. 320 from a 128 MP3)
    counts as that source, the spectrum check's buckets stay within that."""
    if tier == "lossless":
        return float("inf")
    guessed = re.fullmatch(r"\w+ ~(\d+) kbps", source)
    sourced = SOURCE_KBPS.get(source) or (int(guessed.group(1)) if guessed else 0)
    if tier == "fake":
        return sourced or 128
    return sourced if sourced and kbps > sourced * MORE else kbps or 0


def _band(spectrum: dict | None) -> int:
    s = spectrum or {}
    steep = s.get("verdict") == "lossy" or (s.get("drop_db") or 0) >= 20
    return int(s.get("cutoff_hz") or 0) if steep else 0


def _spectrum(path: Path) -> dict:
    """{} when unreadable."""
    try:
        return audio.spectrum(path)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


@dataclass
class Copy:
    """An upload against the song's copy in the library."""

    better: bool
    why: str
    quieter: float = 0.0  # dB RMS under your copy, from QUIETER on


def compare(paths: Paths, f: File, song: sqlite3.Row) -> Copy | None:
    """None when the song has no copy of its own. Genuine lossless beats lossy or fake, else it must be worth a
    quarter more and its sound reach as high. A file QUIETER than the copy is no better, whatever its quality."""
    if needs(song):  # nothing to compare with
        return None
    have = copy_label(song)
    lib = paths.tracks / song["file"]
    if f.rms is not None and lib.is_file():
        _, theirs_rms = audio.levels(lib)
        if theirs_rms is not None and f.rms < theirs_rms - QUIETER:
            down = round(theirs_rms - f.rms, 1)
            return Copy(False, f"{down:g} dB quieter than your {have} (recorded at a lower volume?)", down)
    if f.tier == "lossless":
        ok = song["quality"] != "lossless"
        return Copy(ok, "genuine lossless" + ("" if ok else f", like your {have}"))
    if song["quality"] == "lossless":
        return Copy(False, "your copy is genuine lossless")
    seen = _spectrum(f.path) if f.tier.startswith("lossy") and f.path else {}  # measured only here, where it counts
    source, f_band = f.source or seen.get("source", ""), f.band or _band(seen)
    mine = worth(f.tier, f.kbps, source)
    theirs = worth(song["quality"], song["kbps"] or 0, song["fake_source"] or "")
    what = f"{source} source" if f.tier == "fake" and source else f"{f.kbps} kbps"
    cut = f.tier.startswith("lossy") and mine < f.kbps  # its bits are more than its sound
    what += f", cut off like {source}" if cut else ""
    if mine < max(theirs * MORE, theirs + 1):
        return Copy(False, f"{what}, your copy {have}")
    band = f_band or 22050
    theirs_band = (_band(_spectrum(lib)) or 22050) if lib.is_file() else 22050
    khz = f"sound up to {band / 1000:.1f} kHz (yours {theirs_band / 1000:.1f})"
    if band < theirs_band - SLACK or (cut and band <= theirs_band + SLACK):
        return Copy(False, f"{what}, but {khz}")
    return Copy(True, f"{what} against your {have}, {khz}")


def importable(f: File, song: sqlite3.Row | None, copy: Copy | None, fit: Fit | None = None) -> bool:
    """For a missing song, or a better copy. Not another recording (unless imported by hand)."""
    return song is not None and not f.error and (copy is None or copy.better) and not sounds_different(fit)


WAVE_OTHER = 0.3  # waveform under this with a weak fingerprint: another song


def _scores(fp: float | None, wave: float | None) -> str:
    """e.g. "fingerprint 0.56, waveform 0.11" (1: the same audio)."""
    return ", ".join(f"{name} {v:.2f}" for name, v in (("fingerprint", fp), ("waveform", wave)) if v is not None)


def _other(fp: float | None, wave: float | None) -> bool:
    return fp is not None and (fp <= identity.OTHER or (fp < identity.SAME and wave is not None and wave < WAVE_OTHER))


def like_copy(fit: Fit | None) -> bool:
    """Two of three agree, so a preview unlike both is another release under the ISRC (Deezer's for Metallica -
    For Whom The Bell Tolls is a brass band's cover)."""
    return fit is not None and fit.copy_fingerprint is not None and fit.copy_fingerprint >= identity.SAME


def unlike_preview(fit: Fit | None) -> str:
    return _scores(fit.fingerprint, fit.waveform) if fit and _other(fit.fingerprint, fit.waveform) else ""


def different(fit: Fit | None, copy: bool = False) -> str:
    """Why the audio is another recording than the release's preview or your copy (`copy`: check the copy even
    with a preview), '' if not or unknown."""
    if fit is None:
        return ""
    if (scores := unlike_preview(fit)) and not like_copy(fit):
        return f"another recording than the release's ({scores})"
    if (copy or fit.fingerprint is None) and _other(fit.copy_fingerprint, fit.copy_waveform):
        return f"another recording than your copy ({_scores(fit.copy_fingerprint, fit.copy_waveform)})"
    return ""


AS_LISTED = 3  # s: a recording of the list's own track this close in length is the song


def recorded_different(fit: Fit | None, as_listed: bool, unsure: bool) -> tuple[str, str]:
    """(why a recording is not the song, a note when it is filed though a reference disagrees). `as_listed`
    (recording.as_listed): the list's own track, `unsure`: Spotify may play another recording."""
    if fit is None or heard_same(fit):
        return "", ""
    why = different(fit, copy=unsure)
    if why and as_listed and fit.diff is not None and abs(fit.diff) <= AS_LISTED:
        return "", f"the song as its playlist has it, though {why}"
    if not why and (scores := unlike_preview(fit)):  # like your copy
        return "", f"it sounds like your copy, though not like the release's preview ({scores})"
    return why, ""


def heard_same(fit: Fit | None) -> bool:
    return fit is not None and fit.fingerprint is not None and fit.fingerprint >= identity.SAME


def sounds_different(fit: Fit | None) -> bool:
    return bool(different(fit))


def fit(con: sqlite3.Connection, f: File, song: sqlite3.Row | None, tracks: Path) -> Fit | None:
    """Against the release's preview, not the file's ISRC tag (a tool that fetched by ISRC tags whatever it
    found), and against your copy (not a close match)."""
    if song is None or f.error or f.path is None:
        return None
    diff = round(f.seconds - song["length"]) if f.seconds and song["length"] else None
    out = Fit(diff)
    isrc, length = identity.standard(song["isrc"]), song["length"] or 0
    ref = identity.reference(con, isrc, length) if isrc else None
    if ref is not None and (row := con.execute("SELECT deezer_id FROM refs WHERE isrc = ?", (isrc,)).fetchone()):
        out.preview_id = row[0]
    if ref is None and isrc and length and not rules.mix_cut(song["title"]):  # by the names
        ref = identity.apple(con, isrc, song["artist"], song["title"], length)
        if ref is not None and (row := con.execute("SELECT url FROM apple_refs WHERE isrc = ?", (isrc,)).fetchone()):
            out.apple = row[0]
    cand = identity.fingerprint(f.path) if ref is not None else None
    if ref is not None and cand is not None and len(cand):
        out.fingerprint = round(identity.similarity(ref, cand), 2)
        clip = identity.apple_preview(con, isrc) if out.apple else identity.preview(isrc)
        wave = identity.waveform(f.path, clip) if clip else None
        out.waveform = round(wave, 2) if wave is not None else None
    if not needs(song) and (lib := tracks / song["file"]).is_file():
        fp, wave = identity.against(f.path, lib)
        out.copy_fingerprint = round(fp, 2) if fp is not None else None
        out.copy_waveform = round(wave, 2) if wave is not None else None
    return out


Score = tuple[str, str, str] | None  # (text, ok|warn|bad, what it says), None: not known


Check = tuple[str, str, list[Score], str, str]  # (name, what it is, [fingerprint, waveform], why neither, its page)


def checks(fit: Fit | None, song: sqlite3.Row | None) -> list[Check]:
    """The audio check for the dialog, a row per reference."""
    if fit is None or song is None:
        return []
    what = "The release's 30 s preview on Deezer, found by the song's ISRC"
    page = f"https://www.deezer.com/track/{fit.preview_id}" if fit.preview_id else ""
    if fit.apple:
        what, page = "The release's 30 s preview on Apple Music, found by the song's names and length", fit.apple
    scores = graded(fit.fingerprint, fit.waveform, "the release's preview")
    rows = [("Preview", what, scores, "file not comparable" if page else _no_preview(song), page)]
    if not needs(song):
        what = "Your copy in the library: three 30 s pieces of it, each held against the file as the preview is"
        scores = graded(fit.copy_fingerprint, fit.copy_waveform, "your copy")
        rows.append(("Your copy", what, scores, "not readable", ""))
    return [(name, what, scores, "" if any(scores) else none, page) for name, what, scores, none, page in rows]


def graded(fp: float | None, wave: float | None, against: str) -> list[Score]:
    out: list[Score] = [None, None]
    if fp is not None:
        grade = "ok" if fp >= identity.SAME else "bad" if fp <= identity.OTHER else "warn"
        says = {"ok": "the same recording", "warn": "unclear", "bad": "another recording"}[grade]
        out[0] = (f"{round(fp * 100)} %", grade, f"Fingerprint against {against}: {says}")
    if wave is not None:
        grade = "ok" if wave >= identity.WAVE_SAME else "bad" if wave < WAVE_OTHER else "warn"
        says = {"ok": "the same master and mix", "warn": "another master or mix", "bad": "another song"}[grade]
        out[1] = (f"{round(wave * 100)} %", grade, f"Waveform against {against}: {says}")
    return out


def _no_preview(song: sqlite3.Row) -> str:
    return "neither Deezer nor Apple Music has one" if song["isrc"] else "the song has no ISRC"


def release_checks(found: Release) -> list[Check]:
    what = f"The 30 s preview of {found.result.artist} – {found.result.title}"
    scores = graded(found.fit.fingerprint, found.fit.waveform, "the release's preview")
    page = next((h.url for h in found.result.sources if h.source == "deezer" and h.url), "")
    return [("Preview", what, scores, "" if any(scores) else "no preview", page)]


def labels(f: File, song: sqlite3.Row | None, fit: Fit | None, copy: Copy | None = None) -> list[tuple[str, str, str]]:
    """(text, ok|warn|bad, detail) labels for a file as its song."""
    if f.error:
        return [("Not audio", "bad", f.error)]
    if song is None:
        return [("No song found", "bad", "Neither its tags nor its name name one of your songs")]
    if copy is not None and not copy.better:
        why = f"{copy.why}: your copy stays unless you replace it anyway"
        if copy.quieter:
            return [(f"{copy.quieter:.0f} dB quieter than your copy", "bad", why)]
        return [(f"Not better than your {copy_label(song)}", "bad", why)]
    why = f"{copy.why if copy else ''}; your copy is kept 30 days in inbox/replaced"
    out = [(f"Better than your {copy_label(song)}", "ok", why)] if copy else []
    if fit and fit.diff is not None and abs(fit.diff) > 3:
        n = abs(int(fit.diff))
        amount = f"{n // 60}:{n % 60:02d}" if n >= 60 else f"{n} s"
        detail = f"{_mmss(f.seconds)}, the song {_mmss(song['length'])}"
        out.append((f"{amount} {'longer' if fit.diff > 0 else 'shorter'}", "warn", detail))
    fp, wave = (fit.fingerprint, fit.waveform) if fit else (None, None)
    mine, my_wave = (fit.copy_fingerprint, fit.copy_waveform) if fit else (None, None)
    if why := different(fit):
        out.append(("Sounds different", "bad", why[0].upper() + why[1:]))
    elif fp is not None and _other(mine, my_wave):
        scores = _scores(mine, my_wave)
        detail = f"The release's recording, but another than your copy ({scores}): was yours another song?"
        out.append(("Unlike your copy", "warn", detail))
    elif scores := unlike_preview(fit):  # like your copy: different() let it pass
        detail = f"It sounds like your copy, not like the release's preview ({scores}): another release under its ISRC?"
        out.append(("Unlike the preview", "warn", detail))
    elif wave is not None and wave < identity.WAVE_SAME:
        out.append(("Other master or mix", "warn", "The same recording, but its waveform is not the release's"))
    elif wave is None and my_wave is not None and my_wave < identity.WAVE_SAME:
        out.append(("Other master or mix", "warn", "The same recording, but its waveform is not your copy's"))
    out += file_notes(f)
    if not out:
        heard = "the release's audio" if wave is not None else "the release's recording" if fp is not None else ""
        why = f"Length fits, {heard or f'audio not compared (no preview: {_no_preview(song)})'}"
        out.append(("Looks right", "ok", why))
    return out


def file_notes(f: File) -> list["Label"]:
    """What the file itself shows, whatever song it is."""
    out = []
    if f.tier == "fake":
        out.append(("Fake FLAC", "warn", "A FLAC made from a lossy file (spectrum check)"))
    if f.peak is not None and f.peak <= QUIET_PEAK:
        detail = "Releases peak near 0 dB: recorded at a low volume? (at 25 % it peaks at -12 dB)"
        out.append((f"Quiet: peaks at {f.peak:g} dB", "warn", detail))
    return out


Label = tuple[str, str, str]  # (text, ok|warn|bad, what it says)


def found_labels(f: File, found: Release | None, have: str, failed: str) -> list[Label]:
    """Labels for a file that is none of your songs, by its release check."""
    if f.error:
        return [("Not audio", "bad", f.error)]
    out = [("Not checked", "warn", failed)] if failed else []
    who = f"{found.result.artist} – {found.result.title}" if found else ""
    if found is None:
        out.append(("No song found", "bad", "None of your songs, and no release named so (Deezer)"))
    elif found.verdict == "released":
        why = f"The recording of {who} at its length: imported as that song into your library"
        out.append(("Released", "ok", why))
    elif found.verdict == "resembles":
        why = f"Like {who}, but in another edit or length (or unclear): is it that?"
        out.append(("Resembles a release", "warn", why))
    else:
        out.append(("Named like a release", "warn", f"{who} has these names; no preview to compare the audio with"))
    if have:
        out.append(("You have it", "warn", f"The same audio as your {have}"))
    return out + file_notes(f)


def _mmss(seconds: float) -> str:
    n = round(seconds or 0)
    return f"{n // 60}:{n % 60:02d}"


@dataclass
class _Run:
    """What arrivals.finish needs of a job run."""

    paths: Paths
    vault: "Vault"
    data: Path | None = None  # for covers.note_done
    stop: threading.Event = dataclasses.field(default_factory=threading.Event)


def import_files(
    con: sqlite3.Connection,
    paths: Paths,
    vault: "Vault",
    batch: str,
    chosen: dict[int, str],
    remove: set[int] = frozenset(),
    source: str = "manual",
    origins: dict[int, str] | None = None,
    data: Path | None = None,
    review: dict[int, tuple[str, str]] | None = None,
    close: dict[int, tuple[str, str]] | None = None,
) -> list[tuple[str, str | None]]:
    """File the chosen files (n -> song key) as their songs, then delete the batch. `remove`: files whose
    song's close match goes too. `source`: as History shows it, `origins`: origin.KINDS. `review`: n -> (what the
    file is, why), filed as probable. `close`: n -> (artist, title), filed as a close match. Returns (line, key if
    the song has the file now) per file."""
    by_n = {f.n: f for f in files(paths, batch)}
    out = []
    for n, key in sorted(chosen.items()):
        f, song = by_n.get(n), con.execute("SELECT * FROM songs WHERE key = ?", (key,)).fetchone()
        if f is None or f.path is None or not f.path.is_file() or song is None:
            out.append((f"{f.name if f else n}: not imported (gone)", None))
            continue
        if n in (close or {}):
            out += _file_close(con, paths, _Run(paths, vault, data), f, song, close[n], source, n in remove)
            continue
        covered = song["file"] if song["close_match"] else None  # the version it was covered by: stays, or `remove`
        want, fake, have = Want.of(song), f.tier == "fake", None if covered else song["file"]
        if not have:
            _link(con, key, want, f.seconds)  # this file whatever its length, not a namesake version
        kind = (origins or {}).get(n, "")
        what, why = (review or {}).get(n, ("", ""))
        info = {
            "match": "probable" if what else "by hand",
            "file_name": what,
            "heard": identity.Evidence("", why),
            "fake": fake,
            "fake_source": f.source,
            "replaces": have or "",
            "replace": bool(have),
            "url": origin.link(con, key, kind)[1],
        }
        action, dest = filing.file_into(con, paths, f.path, want, source, **info)  # a better copy takes over
        if dest and action in ("new", "upgrade"):
            finish(_Run(paths, vault, data), con, dest, want)
            if kind:
                origin.note(con, key, dest.relative_to(paths.tracks).as_posix(), kind)
        if not have and action in ("new", "upgrade", "duplicate"):
            _link(con, key, want, f.seconds)
        elif have and dest and action == "upgrade":  # linked to the new copy, whatever its length
            e = next((x for x in catalog.Catalog.from_db(con).entries if paths.tracks / x.path == dest), None)
            if e is not None:
                link = json.dumps([e.path.partition("/")[0], e.title, round(e.duration)])
                with con:
                    con.execute("UPDATE songs SET link = ? WHERE key = ?", (link, key))
        if covered and n in remove and dest and action in ("new", "upgrade"):
            out.append(_remove_close(con, paths, key, covered))
        where = dest.relative_to(paths.tracks).as_posix() if dest else ""
        label = {"new": "filed as", "upgrade": "replaced the copy:", "duplicate": "the library has a better copy:"}
        line = f"{want.artist} – {want.title}: {label.get(action, action)} {where}".strip()
        out.append((line, key if action in ("new", "upgrade", "duplicate") else None))
    catalog.match_songs(con)
    cancel(paths, batch)
    return out


def _file_close(
    con: sqlite3.Connection,
    paths: Paths,
    run: _Run,
    f: File,
    song: sqlite3.Row,
    name: tuple[str, str],
    source: str,
    remove: bool,
) -> list[tuple[str, str | None]]:
    """File as a close match of a song without its own copy (as review._close_kept), which stays searched for."""
    key, song_name = song["key"], f"{song['artist']} – {song['title']}"
    if song["file"] and not song["close_match"]:
        return [(f"{song_name}: not imported, it has its own copy", None)]
    old = (song["file"], song["link"]) if song["file"] else None
    with con:  # filing compares with the song's link: not the old one
        con.execute("UPDATE songs SET link = NULL, close_match = 0 WHERE key = ?", (key,))
    info = {"match": "close", "fake": f.tier == "fake", "fake_source": f.source}
    action, dest = filing.file_into(con, paths, f.path, Want(*name, 0, key), source, **info)
    if dest is None or action not in ("new", "upgrade", "duplicate"):
        if old:  # still covered by the one it had
            with con:
                con.execute("UPDATE songs SET link = ?, close_match = 1 WHERE key = ?", (old[1], key))
        return [(f"{song_name}: not imported as a close match ({action})", None)]
    with con:  # as review._link: the close match's length, as its title can reduce to the song's
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        link = json.dumps([*name, round(audio.probe(dest)[0])])
        con.execute("UPDATE songs SET link = ?, close_match = 1 WHERE key = ?", (link, key))
    if action in ("new", "upgrade"):
        finish(run, con, dest, Want.of(song))  # the wanted song's cover, the tags from the link
    where = dest.relative_to(paths.tracks).as_posix()
    out: list[tuple[str, str | None]] = [(f"{song_name}: filed as a close match: {where}", key)]
    if old and remove and old[0] != where:
        out.append(_remove_close(con, paths, key, old[0]))
    return out


def keep_for_review(
    con: sqlite3.Connection, paths: Paths, f: File, song: sqlite3.Row, found: str, reason: str, source: str
) -> bool:
    """Keep a file that is not filed for Review. `found`: 'Artist - Title' of what it is. False when the same
    file waits there."""
    if f.path is None or not f.path.is_file():
        return False
    kept = filing.keep(paths, f.path, song["artist"], song["title"], source)
    if not kept.exists():  # an identical one is kept
        return False
    info = {"source": source, "song": song["key"], "artist": song["artist"], "title": song["title"], "found": found}
    info |= {"file_name": f.name, "wanted_seconds": round(song["length"] or 0), "fake": int(f.tier == "fake")}
    filing.event(con, paths, "mismatch", kept, reason=reason, **info)
    return True


def _remove_close(con: sqlite3.Connection, paths: Paths, key: str, path: str) -> tuple[str, None]:
    """Retire the close match a song was covered by, unless another song has that file."""
    if con.execute("SELECT 1 FROM songs WHERE file = ? AND key != ?", (path, key)).fetchone():
        return (f"{path}: kept, another song has it", None)
    entry = catalog.entry(con, path)
    if entry is None or not (paths.tracks / path).is_file():
        return (f"{path}: already gone", None)
    filing.retire(con, paths, entry, "close match removed by hand")
    return (f"{path}: removed (kept 30 days in inbox/replaced)", None)


def _link(con: sqlite3.Connection, key: str, want: Want, seconds: float = 0) -> None:
    """Link the song to <artist> - <title> whatever its length, with `seconds` to the one of that length (a close
    match's version can reduce to the same title)."""
    link = [want.artist, want.title, round(seconds)] if seconds else [want.artist, want.title]
    with con:
        con.execute("DELETE FROM attempts WHERE song_key = ?", (key,))
        con.execute("UPDATE songs SET link = ?, close_match = 0 WHERE key = ?", (json.dumps(link), key))


def cancel(paths: Paths, batch: str) -> None:
    shutil.rmtree(folder(paths, batch), ignore_errors=True)


def purge(paths: Paths, older: float = KEEP_SECONDS) -> None:
    base = paths.inbox("upload")
    for d in base.iterdir() if base.is_dir() else []:
        if d.is_dir() and BATCH.fullmatch(d.name) and time.time() - d.stat().st_mtime > older:
            shutil.rmtree(d, ignore_errors=True)
