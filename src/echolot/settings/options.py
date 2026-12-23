"""Settings by section (table settings, one JSON value each), each a pydantic model with defaults: an unsaved
section reads as its defaults, a stored value that no longer validates falls back field by field. The schedule
is a section too (jobs/schedule); the lists are in the sources table.
"""

import json
import re
import sqlite3
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Right = Literal["review", "upload", "run"]  # auth.PERMISSIONS, for non-admins


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    SECTION: ClassVar[str]


class SourceOptions(Section):
    SECTION = "sources"
    soundcloud_user: str = Field("", description="whose SoundCloud likes 'likes' means")


class Metrics(Section):
    SECTION = "metrics"
    public: bool = Field(False, description="/metrics answers without login (for Prometheus; else an API token)")


class Auth(Section):
    SECTION = "auth"
    session_days: int = Field(30, ge=1, le=365, description="how long a login lasts")
    new_user_rights: list[Right] = Field(default_factory=list, description="what someone new gets at their first login")


class Navidrome(Section):
    SECTION = "navidrome"
    url: str = Field("", description="Navidrome's address: its accounts log in (empty: ECHOLOT_NAVIDROME_URL)")
    service_user: str = Field("admin", description="the Navidrome admin Echolot works as (password in the vault)")

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and not re.fullmatch(r"https?://[^\s/]+(/\S*)?", v):
            raise ValueError("an address like http://192.168.1.10:4533")
        return v


class Files(Section):
    SECTION = "files"
    keep_hires: bool = Field(False, description="hi-res FLAC (above 48 kHz) stays (else 44.1/48 kHz, 24 bit)")
    covers_as_listed: bool = Field(
        True, description="covers and album tags of the release on your lists, the artist's own (else the original)"
    )
    gate_email: str = Field("", description="an address for free downloads that ask for one (Hypeddit email gates)")
    tags: Literal["keep", "clean", "reset"] = Field(
        "clean", description="file tags: keep (as they came), clean (what players show), reset (to release info)"
    )

    lyrics: bool = Field(True, description="look up lyrics on LRCLIB and embed them (a file's own stay)")

    @field_validator("gate_email")
    @classmethod
    def _gate_email(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
            raise ValueError("an address like you@example.com")
        return v


OWN_FOLDERS = ("tracks", "playlists", "inbox")  # Echolot's folders in the music directory (filing.Paths)


class Existing(Section):
    SECTION = "existing"
    folder: str = Field(
        "", description="your music folder in the music directory, read-only (empty: none, .: all of it)"
    )
    mode: Literal["beside", "copy"] = Field(
        "beside", description="beside (its songs play from your files) or copy (Echolot files its own copies)"
    )

    @field_validator("folder")
    @classmethod
    def _folder(cls, v: str) -> str:
        v = v.strip()
        if v in (".", "./", "/music", "/music/"):  # (all of the music directory but Echolot's own folders)
            return "."
        v = v.removeprefix("/music/").strip("/")
        parts = v.split("/") if v else []
        if any(p in ("", ".", "..") or p.startswith(".") for p in parts) or (parts and parts[0] in OWN_FOLDERS):
            raise ValueError("a folder in the music directory beside Echolot's own, like library")
        return v


class Genres(Section):
    SECTION = "genres"
    mode: Literal["off", "standard", "full"] = Field(
        "off", description="genres from the audio: off, standard (the model's own style), full (Echolot's pipeline)"
    )
    bpm: bool = Field(False, description="each song's tempo, counted from its audio")
    url: str = Field("http://sense:8492", description="the analysis container's address")
    parallel: int = Field(2, ge=1, le=16, description="files analysed at a time")

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not re.fullmatch(r"https?://[^\s/]+(/\S*)?", v):
            raise ValueError("an address like http://sense:8492")
        return v

    @property
    def on(self) -> bool:
        return self.mode != "off" or self.bpm


class Jobs(Section):
    SECTION = "jobs"
    paused: bool = Field(False, description="no job starts; running ones end after their songs in progress")


class Spotify(Section):
    SECTION = "spotify"
    client_id: str = Field("", description="of your Spotify developer app")
    market: str = Field("US", pattern=r"^[A-Z]{2}$", description="the country whose catalogue is checked")


class Soulseek(Section):
    SECTION = "soulseek"
    backend: Literal["sockseek", "slskd"] = Field("sockseek", description="the Soulseek client Echolot uses")
    url: str = Field("http://sockseek:5031", description="the Sockseek daemon's API")
    slskd_url: str = Field("http://slskd:5030", description="slskd's address")
    slskd_user: str = Field("", description="slskd's web login (none: the secret is an API key)")
    slskd_downloads: str = Field("/music/inbox/slskd", description="slskd's downloads folder, as Echolot sees it")
    user: str = Field("", description="the Soulseek account the daemon logs in with")
    daemon_music: str = Field("/music", description="the music directory as the daemon sees it")
    parallel: int = Field(4, ge=1, le=8, description="songs searched and downloaded at a time")
    upgrade_batch: int = Field(150, ge=1, le=2000, description="FLAC searches per upgrade run")
    stall_minutes: int = Field(10, ge=2, le=120, description="a download without progress this long is given up")


class Discogs(Section):
    SECTION = "discogs"
    enabled: bool = Field(False, description="the Discogs page: which releases Discogs lacks (token in the vault)")
    user: str = Field("", description="the Discogs account of the token (shown in the settings)")


class Exports(Section):
    SECTION = "exports"
    cpu: int = Field(80, ge=10, le=100, description="the most of the machine's CPU a download's encoding takes, in %")
    keep_days: int = Field(7, ge=1, le=90, description="how long a finished download stays")
    links: bool = Field(True, description="a download may get a link that works without login, for a time")


class Notify(Section):
    SECTION = "notify"
    kind: Literal["off", "ntfy", "webhook"] = Field("off", description="where notifications go (address in the vault)")


class Review(Section):
    SECTION = "review"
    versions: Literal["review", "reject"] = Field(
        "review", description="another version of a song (a remix, live, instrumental): kept for Review, or rejected"
    )


SECTIONS: list[type[Section]] = [
    SourceOptions,
    Metrics,
    Auth,
    Navidrome,
    Files,
    Existing,
    Genres,
    Jobs,
    Spotify,
    Soulseek,
    Discogs,
    Exports,
    Notify,
    Review,
]
BY_NAME = {s.SECTION: s for s in SECTIONS}


class OptionsError(ValueError):
    """Invalid settings (message for the user)."""


def raw(con: sqlite3.Connection, section: str) -> Any:
    row = con.execute("SELECT value FROM settings WHERE section = ?", (section,)).fetchone()
    return json.loads(row[0]) if row else None


def put_raw(con: sqlite3.Connection, section: str, value: Any) -> None:
    con.execute(
        "INSERT INTO settings (section, value, updated) VALUES (?, ?, ?) ON CONFLICT (section) "
        "DO UPDATE SET value = excluded.value, updated = excluded.updated",
        (section, json.dumps(value, sort_keys=True), datetime.now().isoformat(timespec="seconds")),
    )


def get[S: Section](con: sqlite3.Connection, model: type[S]) -> S:
    stored = raw(con, model.SECTION)
    if not isinstance(stored, dict):
        return model()
    try:
        return model.model_validate(stored)
    except ValidationError:  # keep what is still valid
        good = {}
        for name, value in stored.items():
            try:
                model.model_validate({name: value})
                good[name] = value
            except ValidationError:
                pass
        return model.model_validate(good)


def validate[S: Section](model: type[S], value: Any) -> S:
    """A section from user input, or OptionsError with every problem."""
    try:
        return model.model_validate(value if value is not None else {})
    except ValidationError as err:
        problems = [f"{model.SECTION}.{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in err.errors()]
        raise OptionsError(" ".join(problems)) from err


def put(con: sqlite3.Connection, value: Section) -> None:
    put_raw(con, value.SECTION, value.model_dump())


def update[S: Section](con: sqlite3.Connection, model: type[S], **changes: Any) -> S:
    """Change some fields of a section (validated), keep the others."""
    new = validate(model, {**get(con, model).model_dump(), **changes})
    put(con, new)
    return new
