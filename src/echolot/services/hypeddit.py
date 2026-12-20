"""A free download behind a Hypeddit gate, without the clicking. A gate page names its file and the steps it
asks for (follow on SoundCloud, follow on Instagram, ...), but Hypeddit neither performs nor checks those steps:
the download request returns the file regardless. A Spotify step it does check, unless the page offers to skip it:
the request then says the step was skipped, as the page's Skip link does. A gate with an email step wants an
address (verified once, then sent with the request, so the artist gets it); the verify has a captcha only after
five failed tries, which a valid address never reaches. Other gate sites (ToneDen, Artist Union, ...) do enforce
their steps: not here.

    gate = read(url)             # what the gate is
    file = unlock(gate, email)   # the file it gives: a short-lived link, name, format, size
    path = fetch(file, folder)   # the file itself
"""

import html
import http.client
import http.cookiejar
import json
import random
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from echolot.services.bandcamp import USER_AGENT

BASE = "https://hypeddit.com"
MAX_BYTES = 1 << 30  # a 24-bit WAV of a long mix is some 300 MB
_FILE_CHUNK = 1 << 20
_NET = (OSError, http.client.HTTPException)  # URLError, timeouts, resets, a cut-off body


class GateError(RuntimeError):
    """A gate that gives no file (message for the log)."""


class NoFile(GateError):
    """Hypeddit answers that the gate has no file: a store gate dressed as a download, an empty upload, or a step it
    checks (Spotify without a Skip link)."""


class Elsewhere(GateError):
    """The gate leads to a page instead of a file, often the song's Bandcamp page (the message is its address)."""


@dataclass
class Gate:
    url: str
    title: str
    steps: list[str]  # the step codes it asks for, without the download: sc, email, ig, sp, ...
    skips: list[str]  # the steps sent as skipped: those with a Skip link on the page (not the email, done here)
    file_id: str
    form: dict[str, str]
    csrf: str
    opener: urllib.request.OpenerDirector = field(repr=False)

    @property
    def email(self) -> bool:
        return "email" in self.steps


@dataclass(frozen=True)
class File:
    url: str  # where the file is, valid only for a while
    name: str
    ext: str  # wav, mp3, aif, zip, ...
    size: int
    kind: str  # the content type Hypeddit reports


def _opener() -> urllib.request.OpenerDirector:
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    op.addheaders = [("User-Agent", USER_AGENT), ("Accept-Language", "en")]
    return op


def _skips(page: str) -> list[str]:
    """The steps the page lets a fan skip: its visible Skip links (id skipper..., the step in data-step)."""
    out = []
    for tag in re.findall(r"<(?:a|button)\b[^>]*\bid=\"skipper\w*\"[^>]*>", page):
        step = re.search(r'\bdata-step="(\w+)"', tag)
        if step and not re.search(r'\bclass="(?:[^"]*\s)?hide[\s"]', tag) and step.group(1) not in out:
            out.append(step.group(1))
    return out


def read(url: str) -> Gate:
    """The gate at `url` (a hypeddit.com page). GateError if it is none (gone, or a link gate to a store)."""
    op = _opener()
    try:
        with op.open(url, timeout=30) as r:
            page = r.read().decode("utf-8", "replace")
    except (*_NET, ValueError) as e:
        raise GateError(f"the page did not open ({e})") from e

    def value(name: str) -> str:
        m = re.search(rf"<input[^>]*(?:id|name)=\"{re.escape(name)}\"[^>]*value=['\"]([^'\"]*)", page)
        return html.unescape(m.group(1)) if m else ""

    csrf = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    file_id = value("current_download_file_listner")
    if not (csrf and file_id):
        raise GateError("the page is not a download page")
    ext = re.search(r'"externID":"([^"]*)"', page)
    title = re.search(r"<title>\s*(.*?)\s*(?:\|\s*(?:Free Download on\s*)?Hypeddit)?\s*</title>", page, re.S | re.I)
    form = {k: value(k) for k in ("fan_gate_id", "wrndk", "nwSteps", "is_skippable", "duration", "gvf")}
    form["external_id"] = ext.group(1) if ext else ""
    steps = [s for s in value("steps_select").split(",") if s and s != "dw"]
    skips = [s for s in _skips(page) if s in steps and s != "email"]
    name = html.unescape(title.group(1)) if title else ""
    return Gate(url, name, steps, skips, file_id, form, csrf.group(1), op)


def _post(gate: Gate, path: str, data: dict[str, str] | list[tuple[str, str]]) -> dict:
    req = urllib.request.Request(
        BASE + path,
        urllib.parse.urlencode(data).encode(),
        headers={
            "X-CSRF-TOKEN": gate.csrf,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": gate.url,
            "Origin": BASE,
            "Accept": "application/json, text/javascript, */*; q=0.01",
        },
    )
    try:
        with gate.opener.open(req, timeout=30) as r:
            body = r.read()
    except _NET as e:
        raise GateError(f"Hypeddit did not answer ({e})") from e
    try:
        res = json.loads(body)
    except ValueError:
        res = None
    if not isinstance(res, dict):
        raise GateError("Hypeddit gave no answer")
    return res


def unlock(gate: Gate, email: str = "") -> File:
    """The file the gate gives; a gate with an email step needs `email`. GateError if it gives none: NoFile, or
    Elsewhere for a gate that leads to a page."""
    if gate.email:
        if not email:
            raise GateError("wants an email")
        # registers the address; the download below is the real test, so its answer is not parsed hard
        res = _post(
            gate,
            "/verifyEmailAddress",
            {
                "validateEmailAddress": email,
                "fan_gate_id": gate.form["fan_gate_id"],
                "email_name": "",
                "adcode": "",
                "hypesource": "",
            },
        )
        if str(res.get("attempts", "")).lower() == "over" or "captcha" in str(res).lower():
            raise GateError("the email step wants a captcha")
    duration = int(d) if (d := gate.form["duration"]).isdigit() and int(d) else 180_000
    form = {
        "file": urllib.parse.quote(gate.file_id, safe=""),
        "download_visit": "true",
        "profile_downloads": "true",
        "time": str(random.randrange(duration)),
        "sc_comment_text": "",
        "yt_comment_text": "",
        "page": "nonsingle",
        "is_skippable": "1" if "sp" in gate.skips else gate.form["is_skippable"],  # (as the Skip link sets it)
        "steps": gate.form["nwSteps"],
        "email": email if gate.email else "",
        "download_action": "DOWNLOAD",
        "wrndk": gate.form["wrndk"],
        "is_mobile": "0",
        "external_id": gate.form["external_id"],
        "hypesource": "",
        "adcode": "",
        "lifetime_fan_spotify": "",
        "lifetime_fan_deezer": "",
        "lifetime_fan_apple": "",
        "gvf": gate.form["gvf"] or "0",
    }
    res = _post(gate, "/gate/download/ul", [*form.items(), *(("skip_gate_steps[]", s) for s in gate.skips)])
    page = str(res.get("custom_redirection_url") or "").replace("http://", "https://", 1)
    if str(res.get("download_status")) == "True" and not res.get("URL") and page.startswith("https://"):
        raise Elsewhere(page)
    if str(res.get("download_status")) != "True" or not res.get("URL"):
        if "sp" in gate.steps and "sp" not in gate.skips:
            raise NoFile("no file without its Spotify step (no Skip link)")
        raise NoFile("no file (a store gate, or an empty upload)")
    size = int(n) if (n := str(res.get("size"))).isdigit() else 0  # (0: not checked)
    name, ext = str(res.get("name") or gate.title), str(res.get("ext") or "").lower()
    return File(str(res["URL"]), name, ext, size, str(res.get("type") or ""))


def fetch(file: File, folder: Path, max_bytes: int = MAX_BYTES) -> Path:
    """Download `file` into `folder` under its own name; its path. GateError if it does not come whole."""
    if file.size > max_bytes:
        raise GateError(f"the file is too big ({file.size / 1e6:.0f} MB)")
    if not file.url.lower().startswith("https://"):
        raise GateError("the file's link is not https")
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{file.name}.{file.ext}" if file.ext and not file.name.lower().endswith("." + file.ext) else file.name
    dest = folder / (re.sub(r"[^\w\-. ()&',!]+", "_", stem)[-150:].lstrip(". ") or "download")
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(file.url, headers={"User-Agent": USER_AGENT})
    got = 0
    try:
        with urllib.request.urlopen(req, timeout=60) as r, part.open("wb") as out:
            while chunk := r.read(_FILE_CHUNK):
                got += len(chunk)
                if got > max_bytes:
                    raise GateError(f"the file is too big (over {max_bytes / 1e6:.0f} MB)")
                out.write(chunk)
    except _NET as e:
        part.unlink(missing_ok=True)
        raise GateError(f"the file did not come ({e})") from e
    if file.size and got != file.size:
        part.unlink(missing_ok=True)
        raise GateError(f"the file came cut off ({got} of {file.size} bytes)")
    part.replace(dest)
    return dest
