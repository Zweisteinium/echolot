"""The optional analysis container (deploy/sense): Essentia and beat models. Their weights are CC BY-NC-SA 4.0, so
it
downloads them only once an admin accepts."""

import base64
import http.client
import json
import urllib.error
import urllib.request
from typing import Any

import numpy as np

VERSION = 1  # version of the answers
TIMEOUT = 1800  # s: an hour-long mix, queued
QUICK = 8  # s, questions about the container


class SenseError(RuntimeError):
    """No answer or an unexpected one (message for the user)."""


class Unreadable(SenseError):
    """The file can't be analysed, retrying won't help."""


def _ask(url: str, path: str, body: dict[str, Any] | None = None, timeout: float = QUICK) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url.rstrip("/") + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as r:
            got = json.load(r)
        if not isinstance(got, dict):
            raise ValueError("not an object")
        return got
    except urllib.error.HTTPError as e:
        try:
            said = str(json.load(e).get("error") or "")
        except (ValueError, AttributeError, OSError):
            said = ""
        if e.code in (404, 422):
            raise Unreadable(said or f"HTTP {e.code}") from e
        raise SenseError(said or f"The analysis container answered HTTP {e.code}.") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise SenseError(f"The analysis container at {url} does not answer.") from e


def health(url: str, timeout: float = QUICK) -> dict[str, Any]:
    """{ready, licence, missing, fetching, workers, busy}"""
    got = _ask(url, "/healthz", timeout=timeout)
    if got.get("version") != VERSION:
        raise SenseError(f"The analysis container speaks version {got.get('version')}, Echolot needs {VERSION}.")
    return got


def labels(url: str) -> list[str]:
    """400 Discogs styles ("Electronic---Trance")."""
    return [str(x) for x in _ask(url, "/labels").get("labels") or []]


def accept(url: str) -> None:
    _ask(url, "/models", {"accept": True})


def analyse(url: str, path: str, maest: bool, tempo: bool) -> dict[str, Any]:
    """`path` as the container sees it, under its music folder."""
    got = _ask(url, "/analyse", {"path": path, "maest": maest, "tempo": tempo}, TIMEOUT)
    if got.get("version") != VERSION or "effnet" not in got:
        raise SenseError("The analysis container's answer is not one Echolot understands.")
    return got


def blob(text: str | None) -> bytes | None:
    return base64.b64decode(text) if text else None


def numbers(raw: bytes | None) -> np.ndarray | None:
    """little-endian float16"""
    return np.frombuffer(raw, dtype="<f2").astype(np.float32) if raw else None
