"""yt-dlp for SoundCloud lists and downloads and the search fallback (YouTube, SoundCloud), from the home IP
(YouTube refuses VPN exits). The SoundCloud token goes in a private netrc file, never on the command line (ps).
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from echolot.library.rules import tidy_name, title_key

log = logging.getLogger(__name__)

NETRC_DAYS = 2  # a netrc file older than this goes (its token lasted a day)
# a list or a download: spaced requests, asked again on trouble (SoundCloud and YouTube block bursts). A search a
# person waits for (Search) is a few requests, asked once
GENTLE = ["--sleep-requests", "1.5", "--extractor-retries", "8"]
RETRIES = ["--retry-sleep", "extractor:exp=10:300", "--retry-sleep", "http:exp=10:300"]
# originals first (kept lossless), then the best streams
SC_FORMATS = "download/http_aac_256/hls_aac_256/hls_aac_160k/http_mp3_1_0/hls_mp3_1_0/bestaudio/best"
UNSOLVED = re.compile(r"Error solving|solving failed|No supported JavaScript runtime")  # YouTube's JS challenges
_unsolved_logged = threading.Event()  # once a process


def _found(e: dict[str, Any], url: str) -> dict[str, Any]:
    """A search's result (YtDlp.search). Its picture: SoundCloud's in the size Search shows (its original can be a
    print scan's)."""
    pictures = [t["url"] for t in e.get("thumbnails") or [] if t.get("url")]
    out = {"url": url, "page": e.get("webpage_url") or url, "title": e.get("title") or ""}
    out["artist"], out["uploader"] = e.get("artist") or "", e.get("uploader") or e.get("channel") or ""
    out["duration"], out["plays"], out["year"] = e.get("duration") or 0, e.get("view_count") or 0, e.get("release_year")
    out["cover"] = pictures[-1].replace("-original.", "-t300x300.") if pictures else ""
    out["year"] = str(out["year"] or "")
    return out


class SearchFailed(RuntimeError):
    """A search that failed (a bot check, a block, no network): not the same as one without results."""


class YtDlp:
    def __init__(self, private: Path, sc_token: str | None = None) -> None:
        """private: a directory only Echolot reads, for the netrc file (one per token: accounts run side by
        side)."""
        self.netrc: Path | None = None
        if sc_token:
            private.mkdir(parents=True, exist_ok=True)
            self.netrc = private / f"netrc-{hashlib.sha256(sc_token.encode()).hexdigest()[:12]}"
            fd = os.open(self.netrc, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(f"machine soundcloud login oauth password {sc_token}\n")
            for stale in private.glob("netrc*"):
                with contextlib.suppress(OSError):  # (gone meanwhile: another client's cleanup)
                    if stale.stat().st_mtime < time.time() - NETRC_DAYS * 86400:
                        stale.unlink()

    def run(
        self, args: list[str], stop: threading.Event | None = None, timeout: float = 3600, gentle: bool = True
    ) -> subprocess.CompletedProcess:
        cmd = ["yt-dlp", "--js-runtimes", "quickjs", *(GENTLE + RETRIES if gentle else [])]
        if self.netrc:
            cmd += ["--netrc", "--netrc-location", str(self.netrc)]
        p = subprocess.Popen(cmd + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            out, err = p.communicate(timeout=timeout) if stop is None else _communicate(p, stop, timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
            err += "\n(stopped: took too long)"
        return subprocess.CompletedProcess(p.args, p.returncode, out, _without_warnings(err))

    # ------------------------------------------------------------ SoundCloud lists

    def listing(
        self, url: str, stop: threading.Event, empty: bool = False
    ) -> tuple[list[tuple[str, str]] | None, dict[str, Any]]:
        """(id, url) of a SoundCloud list's tracks in order, and its info; None if listing failed. Liked sets
        are left out (follow a set as its own list). SoundCloud answers bursts with 429 or an empty page: asked
        again, unless the list is known to be `empty`."""
        for attempt in range(6):
            r = self.run(["--flat-playlist", "-J", url], stop, 600)
            if r.returncode == 0:
                info = json.loads(r.stdout)
                entries = [e for e in info.get("entries") or [] if e and e.get("id")]
                if entries or empty:
                    tracks = [
                        (str(e["id"]), e.get("url") or "") for e in entries if "/sets/" not in (e.get("url") or "")
                    ]
                    return tracks, info
            elif "429" not in r.stderr:
                log.warning("soundcloud: listing %s failed: %s", url, r.stderr.strip()[-300:])
                return None, {}
            log.info("soundcloud: %s rate limited or empty, waiting 2 min (%d/6)", url, attempt + 1)
            if stop.wait(120):
                break
        return None, {}

    def video_ids(self, url: str, stop: threading.Event) -> list[str] | None:
        """The videos of a YouTube playlist in order, also those that no longer play (YouTube Music leaves
        them out); None if listing failed."""
        r = self.run(["--flat-playlist", "-J", url], stop, 600)
        if r.returncode != 0:
            log.warning("youtube: listing %s failed: %s", url, r.stderr.strip()[-300:])
            return None
        try:
            entries = json.loads(r.stdout).get("entries") or []
        except ValueError:
            return None
        return [str(e["id"]) for e in entries if e and e.get("id")]

    def download(
        self, tracks: list[tuple[str, str]], folder: Path, stop: threading.Event, longest: float | None = None
    ) -> list[dict[str, str]]:
        """Download (id, url) tracks into folder: [{id, uploader, artist, title, duration, path}] of the
        finished ones, thumbnails as <id>.jpg; one longer than `longest` s is skipped. After a 429 the rest is
        tried again after a pause."""
        only = ["--match-filter", f"duration <=? {int(longest)}"] if longest else []
        folder.mkdir(parents=True, exist_ok=True)
        done_file, batch = folder / "done.tsv", folder / "batch.txt"
        done: dict[str, dict[str, str]] = {}
        for attempt in range(4):
            todo = [url for tid, url in tracks if tid not in done and url]
            if not todo:
                break
            batch.write_text("\n".join(todo) + "\n")
            done_file.unlink(missing_ok=True)
            r = self.run(["-f", SC_FORMATS, "--ignore-errors", "--no-overwrites", "--write-thumbnail",
                          "--convert-thumbnails", "jpg", "--embed-metadata", "--no-embed-thumbnail",
                          "-o", str(folder / "%(id)s.%(ext)s"), "-o", "thumbnail:" + str(folder / "%(id)s"),
                          "--print-to-file", "after_move:%(id)s\t%(uploader)s\t%(artist)s\t%(title)s\t"
                          "%(duration)s\t%(filepath)s", str(done_file), *only, "-a", str(batch)],
                         stop)  # fmt: skip
            lines = done_file.read_text(encoding="utf-8", errors="replace").splitlines() if done_file.exists() else []
            for line in lines:
                parts = line.split("\t")
                if len(parts) >= 6 and Path(parts[5]).is_file():
                    keys = ("id", "uploader", "artist", "title", "duration", "path")
                    done[parts[0]] = dict(zip(keys, parts[:6], strict=True))
            if "429" not in r.stderr or stop.is_set():
                break
            log.info("soundcloud: rate limited while downloading, waiting 3 min (%d/4)", attempt + 1)
            if stop.wait(180):
                break
        batch.unlink(missing_ok=True)
        done_file.unlink(missing_ok=True)
        return list(done.values())

    def meta(self, url: str, stop: threading.Event) -> dict[str, Any] | None:
        """A track's metadata without downloading; formats [] = SoundCloud hands it out to nobody."""
        r = self.run(["-J", "--skip-download", "--ignore-no-formats-error", url], stop, 300)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return None

    # ------------------------------------------------------------ search fallback

    def search(self, query: str, site: str, stop: threading.Event, most: int = 5, quick: bool = False) -> list[dict]:
        """Up to `most` results, site youtube or soundcloud: [{url, page, title, uploader, artist, duration,
        cover, plays, year}]. `quick`: for a person waiting (Search), not spaced. SearchFailed when yt-dlp failed
        without any (a bot check, a block, no network)."""
        prefix = f"ytsearch{most}:" if site == "youtube" else f"scsearch{most}:"
        r = self.run(["--flat-playlist", "-j", prefix + query], stop, 20 if quick else 300, gentle=not quick)
        if r.returncode != 0 and not r.stdout.strip() and not stop.is_set():
            raise SearchFailed(f"{site} search failed: {(r.stderr.strip().splitlines() or ['no answer'])[-1][:200]}")
        out = []
        for line in r.stdout.splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if url := e.get("url") or e.get("webpage_url"):
                out.append(_found(e, url))
        return out

    def fetch(self, url: str, dest: Path, stop: threading.Event, info: dict | None = None) -> tuple[Path | None, str]:
        """Best audio of a found video or track as dest.<ext>: (path, '') or (None, why). `info`: its metadata
        (meta), so YouTube is not asked for it again (half of a video's time: its player and JavaScript). A
        YouTube 403 is asked once more, anew (it hands out a new stream)."""
        got, why = self._fetch(url, dest, stop, info)
        if got is None and "403" in why and not stop.is_set():
            got, why = self._fetch(url, dest, stop)
        return got, why

    def _fetch(self, url: str, dest: Path, stop: threading.Event, info: dict | None = None) -> tuple[Path | None, str]:
        loaded = dest.with_name(f"{dest.name}.info.json")
        if info:
            loaded.parent.mkdir(parents=True, exist_ok=True)
            loaded.write_text(json.dumps(info), encoding="utf-8")
        source = ["--load-info-json", str(loaded)] if info else [url]
        try:
            r = self.run(["-f", "bestaudio/best", "-x", "--audio-quality", "0", "--embed-metadata",
                          "--no-playlist", "-o", f"{dest}.%(ext)s", "--print", "after_move:filepath", *source],
                         stop, 900)  # fmt: skip
        finally:
            loaded.unlink(missing_ok=True)
        out = [line for line in r.stdout.splitlines() if line.strip()]
        if r.returncode == 0 and out and os.path.isfile(out[-1]):
            return Path(out[-1]), ""
        err = r.stderr.strip()
        log.info("fallback: download of %s failed: %s", url, err[-200:])
        if "DRM" in err:
            return None, "DRM-protected"
        return None, (err.splitlines()[-1].removeprefix("ERROR: ")[:160] if err else "failed")


def _communicate(p: subprocess.Popen, stop: threading.Event, timeout: float) -> tuple[str, str]:
    """communicate() that gives up when `stop` is set."""
    result: list[tuple[str, str]] = []
    t = threading.Thread(target=lambda: result.append(p.communicate()), daemon=True)
    t.start()
    waited = 0.0
    while t.is_alive():
        t.join(2)
        waited += 2
        if stop.is_set() or waited > timeout:
            p.terminate()
            t.join(30)
            if t.is_alive():
                p.kill()
                t.join()
            break
    return result[0] if result else ("", "(stopped)")


def _without_warnings(err: str) -> str:
    """yt-dlp's stderr without its warnings and their indented lines, as with --no-warnings. The first warning
    that YouTube's JavaScript challenges went unsolved is logged: YouTube then gives fewer formats, silently."""
    kept, warning = [], False
    for line in err.splitlines():
        warning = line.startswith("WARNING:") or (warning and line[:1].isspace())
        if not warning:
            kept.append(line)
        elif UNSOLVED.search(line) and not _unsolved_logged.is_set():
            _unsolved_logged.set()
            log.warning("youtube: JavaScript challenges not solved, fewer formats: %s", line[9:300])
    return "\n".join(kept)


ARTISTS = re.compile(r"\s*[,，;]\s*|\s+[/xX&]\s+|\s+feat\.?\s+|\s+ft\.?\s+")  # between artists ("KI/KI" is one)
PREMIERE = re.compile(r"^(?:\S+\s+)?premiere\s*[:|]\s*", re.I)  # a channel's "Premiere: Artist - Title"


def artist_title(uploader: str, artist: str, title: str) -> tuple[str, str]:
    """A SoundCloud track's artist and title: 'Artist - Title' from the title, else the artist field,
    else the uploader; the first artist only. Names as written ("everything falls apart :(")."""
    title = PREMIERE.sub("", title or "")
    m = re.match(r"^(?P<a>[^-]{1,60}?)\s+-\s+(?P<t>.+)$", title)
    if m and title_key(m.group("t")):  # "Song - Original Mix" is a title, not "Artist - Title"
        a, t = m.group("a"), m.group("t")
    else:
        a = artist if artist and artist != "NA" else uploader
        t = title
    a = ARTISTS.split(a or "")[0] or (uploader or "Unknown")
    return tidy_name(a) or "Unknown", tidy_name(t) or "Unknown"
