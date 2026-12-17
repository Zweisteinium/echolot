"""Credentials in the database, encrypted with Fernet; never logged or shown.

Key: ECHOLOT_SECRET_KEY, else the file ECHOLOT_SECRET_KEY_FILE, else <data dir>/secret.key (created on first
use). With the key in the environment, a copy of the database alone reveals no secret.

A database belongs to the Echolot that opened it first (claim, owns): a copy started elsewhere with the same key
reads the secrets but leaves a login that works once (SoundCloud's refresh token) to the original.
"""

import os
import sqlite3
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

# name -> what it is for (listing)
KNOWN = {
    "spotify.client_secret": "Spotify app: client secret",
    "spotify.refresh_token": "Spotify: refresh token of the connected account",
    "soundcloud.token": "SoundCloud: OAuth token of the account",
    "soundcloud.refresh_token": "SoundCloud: refresh token that renews the account's token each day",
    "navidrome.service_password": "Navidrome: password of the service account (a Navidrome admin)",
}
INSTANCE = "instance"  # meta: the id of the Echolot the database belongs to (the file of that name in its data dir)


class VaultError(RuntimeError):
    """The key is missing or wrong (message for the user)."""


class Vault:
    def __init__(self, key: bytes, source: str, instance: str = "") -> None:
        try:
            self._fernet = Fernet(key)
        except ValueError as err:
            raise VaultError(f"The secret key from {source} is not a Fernet key (32 bytes, URL-safe base64).") from err
        self.source = source  # where the key came from (shown)
        self.instance = instance  # this Echolot's id: a copy of its database started elsewhere has another

    @classmethod
    def from_env(cls, data_dir: Path, env: dict[str, str] | None = None) -> "Vault":
        env = os.environ if env is None else env
        instance = _instance(data_dir)
        if key := env.get("ECHOLOT_SECRET_KEY", "").strip():
            return cls(key.encode(), "ECHOLOT_SECRET_KEY", instance)
        path = Path(env.get("ECHOLOT_SECRET_KEY_FILE") or data_dir / "secret.key")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        return cls(path.read_bytes().strip(), str(path), instance)

    def claim(self, con: sqlite3.Connection, again: bool = False) -> None:
        """The database becomes this Echolot's if it belongs to none yet; with `again` also then (a new login)."""
        mine = "DO UPDATE SET value = excluded.value" if again else "DO NOTHING"
        con.execute(f"INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) {mine}", (INSTANCE, self.instance))

    def owns(self, con: sqlite3.Connection) -> bool:
        """Whether the database is this Echolot's and not a copy of another's (claim): only then does it use up a
        login that works once."""
        row = con.execute("SELECT value FROM meta WHERE key = ?", (INSTANCE,)).fetchone()
        return row is None or row[0] == self.instance

    def set(self, con: sqlite3.Connection, name: str, value: str) -> None:
        if not value:
            raise ValueError("empty secret")
        con.execute(
            "INSERT INTO secrets (name, value, updated) VALUES (?, ?, ?) ON CONFLICT (name) "
            "DO UPDATE SET value = excluded.value, updated = excluded.updated",
            (name, self._fernet.encrypt(value.encode()), datetime.now().isoformat(timespec="seconds")),
        )

    def get(self, con: sqlite3.Connection, name: str) -> str | None:
        row = con.execute("SELECT value FROM secrets WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        try:
            return self._fernet.decrypt(row[0]).decode()
        except InvalidToken as err:
            raise VaultError(
                f"Secret '{name}' can't be decrypted: it was stored with another key than {self.source}."
            ) from err

    def has(self, con: sqlite3.Connection, name: str) -> bool:
        """Without decrypting it."""
        return con.execute("SELECT 1 FROM secrets WHERE name = ?", (name,)).fetchone() is not None

    def delete(self, con: sqlite3.Connection, name: str) -> bool:
        return con.execute("DELETE FROM secrets WHERE name = ?", (name,)).rowcount > 0


def _instance(data_dir: Path) -> str:
    """This Echolot's id: <data dir>/instance, made on first use (a copy of the whole data dir keeps it)."""
    path = data_dir / INSTANCE
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:  # (another process of this Echolot made it a moment ago)
            return path.read_text().strip()
        with os.fdopen(fd, "w") as f:
            f.write(os.urandom(8).hex())
    return path.read_text().strip()


def listing(con: sqlite3.Connection) -> list[dict[str, str | None]]:
    """Known and stored secrets with when they changed (never the values)."""
    stored = {r[0]: r[1] for r in con.execute("SELECT name, updated FROM secrets")}
    names = list(KNOWN) + sorted(n for n in stored if n not in KNOWN)
    return [{"name": n, "help": KNOWN.get(n, ""), "updated": stored.get(n)} for n in names]
