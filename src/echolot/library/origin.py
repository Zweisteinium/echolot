"""Where a hand-uploaded file comes from (origins): free download, bought or elsewhere. The artist's own release
is the best there is, even lossy, unless Bandcamp sells the song lossless. Files carry no sign of their origin, so
the upload dialog asks."""

import sqlite3
from dataclasses import dataclass

from echolot import db

KINDS = ("free", "bought", "elsewhere")
_OFFER = "SELECT 1 FROM bandcamp b WHERE b.song_key = o.song_key AND b.url > '' AND (b.price IS NOT NULL OR b.free)"
# SQL: songs whose file is the artist's own release that no Bandcamp offer betters (bought there is that offer)
BEST = (
    "SELECT o.song_key FROM origins o JOIN songs os ON os.key = o.song_key AND os.file = o.file "
    f"WHERE o.kind IN ('free', 'bought') AND (o.site = 'Bandcamp' OR NOT EXISTS ({_OFFER}))"
)


@dataclass(frozen=True)
class Choice:
    value: str  # KINDS
    label: str


def choices(con: sqlite3.Connection, key: str) -> tuple[str, list[Choice]]:
    link = con.execute("SELECT site FROM free_links WHERE song_key = ? AND url > ''", (key,)).fetchone()
    offer = con.execute("SELECT 1 FROM bandcamp WHERE song_key = ? AND url > ''", (key,)).fetchone()
    out = [
        Choice("free", f"{link[0]}: the artist's free download" if link else "The artist's free download"),
        Choice("bought", "Bought on Bandcamp" if offer else "Bought (Bandcamp, Beatport, …)"),
        Choice("elsewhere", "Elsewhere"),
    ]
    return ("free" if link else "bought" if offer else "elsewhere"), out


def link(con: sqlite3.Connection, key: str, kind: str) -> tuple[str, str]:
    if kind == "free":
        r = con.execute("SELECT site, url FROM free_links WHERE song_key = ? AND url > ''", (key,)).fetchone()
        return (r[0], r[1]) if r else ("", "")
    if kind == "bought":
        r = con.execute("SELECT url FROM bandcamp WHERE song_key = ? AND url > ''", (key,)).fetchone()
        return ("Bandcamp", r[0]) if r else ("", "")
    return "", ""


def note(con: sqlite3.Connection, key: str, file: str, kind: str) -> None:
    """`file`: relative to the library."""
    if kind not in KINDS:
        return
    site, url = link(con, key, kind)
    with con:
        con.execute(
            "INSERT OR REPLACE INTO origins (song_key, file, kind, site, url, since) VALUES (?, ?, ?, ?, ?, ?)",
            (key, file, kind, site, url, db.now()),
        )


def forget(con: sqlite3.Connection, key: str) -> bool:
    """For Try again. Returns whether there was a note."""
    with con:
        return con.execute("DELETE FROM origins WHERE song_key = ?", (key,)).rowcount > 0


def marks(con: sqlite3.Connection, keys: list[str]) -> dict[str, str]:
    if not keys:
        return {}
    rows = con.execute(
        "SELECT o.song_key, o.kind, o.site FROM origins o JOIN files f ON f.path = o.file "
        f"WHERE f.quality != 'lossless' AND o.song_key IN ({BEST})"
    ).fetchall()
    wanted = set(keys)
    out = {}
    for key, kind, site in rows:
        if key in wanted:
            where = (
                f"{site}: the artist's free download"
                if kind == "free" and site
                else ("the artist's free download" if kind == "free" else f"bought{' on ' + site if site else ''}")
            )
            out[key] = f"The artist's own release ({where}): the best there is"
    return out
