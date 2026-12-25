"""One GET, for pictures, previews and small answers."""

import http.client
import urllib.request

ECHOLOT = {"User-Agent": "Echolot (self-hosted music library)"}
BROWSER = {"User-Agent": "Mozilla/5.0"}


def get(url: str, headers: dict[str, str] = ECHOLOT, timeout: float = 30) -> bytes:
    """Raises OSError, also for an answer cut off."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            return r.read()
    except http.client.HTTPException as e:
        raise OSError(f"{url}: {e!r}") from e
