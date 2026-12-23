"""Messages to the admin's phone or chat: ntfy (a topic's address), or a webhook that takes JSON (Discord, Slack,
Mattermost, Home Assistant and most others read one of its fields). The address and the token are in the vault: who
knows them can read along or write there."""

import json
import urllib.error
import urllib.request

ADDRESS, TOKEN = "notify.address", "notify.token"  # vault names
TIMEOUT = 15


class NotifyError(RuntimeError):
    """Message for the user."""


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object) -> None:
        """No redirect is followed: the token goes to the address given, and nowhere else."""
        return None


_open = urllib.request.build_opener(_Stay).open


def send(kind: str, address: str, token: str, text: str, title: str = "Echolot") -> None:
    headers = {"User-Agent": "Echolot"} | ({"Authorization": f"Bearer {token}"} if token else {})
    if kind == "ntfy":
        body, headers["Title"] = text.encode(), title
    else:
        fields = {"title": title, "message": text, "text": f"{title}: {text}", "content": f"{title}: {text}"}
        body, headers["Content-Type"] = json.dumps(fields).encode(), "application/json"
    try:
        with _open(urllib.request.Request(address, body, headers), timeout=TIMEOUT):
            pass
    except urllib.error.HTTPError as e:
        why = "It wants a valid token." if e.code in (401, 403) else "Check the address."
        raise NotifyError(f"The address answered with error {e.code}. {why}") from e
    except (OSError, ValueError) as e:
        raise NotifyError(f"The address does not answer: {getattr(e, 'reason', None) or e}.") from e
