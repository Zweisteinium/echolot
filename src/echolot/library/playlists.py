"""The playlist files the music server reads: <music>/playlists/<user>/<name>.m3u with a cover, one per followed
list and combined playlist. Names never change (the server would take a rename for a new playlist). Only files
Echolot wrote (meta playlist_files) are ever deleted."""

import contextlib
import json
import logging
import posixpath
import re
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import catalog, combined
from echolot.library.rules import clean_name
from echolot.services import fetch
from echolot.settings import sources

if TYPE_CHECKING:
    from echolot.services import navidrome

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parents[1] / "web" / "static"  # Echolot's own covers (/static/...)
OURS = re.compile(
    r"^(?:spotify-[A-Za-z0-9]+|soundcloud-[a-z0-9-]+|youtube-[\w-]+|deezer-[0-9]+|artist-[0-9]+|Spotify Liked Songs|"
    r"SoundCloud Likes|YouTube Likes|echolot-wished|echolot-unreleased-[0-9a-f]+|echolot-combined-[0-9a-f]+)"
    r"\.(?:m3u|jpg|png)$"
)


def _write(path: Path, text: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True


def _m3u(folder: Path, name: str, title: str, files: list[str]) -> bool:
    """Paths relative to the user's folder (../../tracks/...), as the music server expects."""
    lines = ["#EXTM3U", f"#PLAYLIST:{title}"]  # a newly imported playlist's name
    seen: set[str] = set()
    for f in files:
        if f not in seen:
            seen.add(f)
            lines.append(posixpath.normpath(f"../../tracks/{f}"))
    return _write(folder / f"{name}.m3u", "\n".join(lines) + "\n")


def picture(url: str) -> bytes:
    if url.startswith("/static/"):
        return (STATIC / url.removeprefix("/static/")).read_bytes()
    return fetch.get(url, fetch.BROWSER)


def _cover(
    con: sqlite3.Connection, folder: Path, name: str, key: str, url: str | None, saved: str | None
) -> str | None:
    """Saved as <name>.jpg/png, fetched again only when the URL changed."""
    have = [e for e in ("jpg", "png") if (folder / f"{name}.{e}").exists()]
    if not url or (saved == url and have):
        return have[0] if have else None
    try:
        data = picture(url)
    except OSError as e:
        log.info("cover of %s not fetched: %s", name, e)
        return have[0] if have else None
    ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "jpg"
    tmp = folder / f".{name}.{ext}.tmp"
    tmp.write_bytes(data)
    tmp.replace(folder / f"{name}.{ext}")
    for other in {"jpg", "png"} - {ext}:
        (folder / f"{name}.{other}").unlink(missing_ok=True)
    with con:
        con.execute("UPDATE lists SET cover_file = ? WHERE key = ?", (url, key))
    return ext


def user_folders(con: sqlite3.Connection) -> dict[int, str]:
    """Named after the user, plus the id if two names clash. None for an account gone from Navidrome."""
    rows = con.execute("SELECT id, name FROM users WHERE NOT disabled ORDER BY id").fetchall()
    names = [clean_name(r["name"]) for r in rows]
    return {r["id"]: (n if names.count(n) == 1 else f"{n} ({r['id']})") for r, n in zip(rows, names, strict=True)}


# songs.file: each song's best copy, as catalog.match_songs found it
FILES = "SELECT s.file FROM {} ls JOIN songs s ON s.key = ls.song_key ORDER BY ls.position"


def _shown(con: sqlite3.Connection, folders: dict[int, str]) -> list[tuple[int, str, sqlite3.Row]]:
    lists = {r["key"]: r for r in con.execute("SELECT * FROM lists")}
    out = []
    for uid in folders:
        for s in sources.user_lists(con, uid):
            if (row := lists.get(s.key)) is not None and s.playlist:
                out.append((uid, clean_name(s.name), row))
        out += [(uid, f"echolot-{r['key'].replace(':', '-')}", r) for r in combined.of(con, uid) if r["playlist"]]
    return out


def write(con: sqlite3.Connection, folder: Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    folders = user_folders(con)
    keep: set[str] = set()  # relative: <user>/<name>.<ext>
    missing: dict[str, int] = {}
    written = 0
    for uid, name, row in _shown(con, folders):
        mine = folder / folders[uid]
        keep.update(f"{folders[uid]}/{name}.{e}" for e in ("m3u", "jpg", "png"))
        if not row["fetched"]:  # not listed yet: its old files stay
            continue
        mine.mkdir(exist_ok=True)
        table, arg = combined.rows(con, row["key"])
        files = [r["file"] for r in con.execute(FILES.format(table), (arg,))]
        written += _m3u(mine, name, row["title"], [f for f in files if f])
        missing[f"{folders[uid]}/{name}.m3u"] = files.count(None)
        _cover(con, mine, name, row["key"], row["cover_url"], row["cover_file"])
    ours = set(json.loads(db.get_meta(con, "playlist_files", "[]")))
    stale = [rel for rel in ours if rel not in keep and OURS.match(rel.rsplit("/", 1)[-1])]
    if not keep:  # a missing configuration must not empty the folder, but an artist has no playlist any more
        stale = [rel for rel in stale if rel.rsplit("/", 1)[-1].startswith("artist-")]
        if not stale:
            return f"{written} playlists written"
        keep = ours - set(stale)
    for rel in stale:
        (folder / rel).unlink(missing_ok=True)
        if (parent := (folder / rel).parent) != folder:
            with contextlib.suppress(OSError):
                parent.rmdir()
    gone = set(json.loads(db.get_meta(con, "playlists_gone", "[]"))) | {r for r in stale if r.endswith(".m3u")}
    with con:
        db.set_meta(con, "playlist_files", json.dumps(sorted(n for n in keep if (folder / n).exists())))
        db.set_meta(con, "playlists_gone", json.dumps(sorted(gone)))
        db.set_meta(con, "playlist_missing", json.dumps(missing, sort_keys=True))
    return f"{written} playlists written" + (f", {len(stale)} old files removed" if stale else "")


SERVICES = {"spotify": "Spotify", "soundcloud": "SoundCloud", "youtube": "YouTube", "deezer": "Deezer"}


def comment(row: sqlite3.Row, owner: str = "", missing: int = 0) -> str:
    """E.g. "Spotify playlist · Alex · 3 songs missing · <the list's page>"."""
    lost = f"{missing} song{'' if missing == 1 else 's'} missing" if missing else ""
    if row["service"] == combined.SERVICE:
        kind = "Copy of several playlists" if row["copied"] else "Several playlists as one"
        return " · ".join(p for p in (kind, "made in Echolot", lost) if p)
    if row["service"] == catalog.LOCAL:
        return " · ".join(p for p in ("Your playlist", "made in Echolot", lost) if p)
    creator = row["creator"]
    if not creator and row["service"] == "soundcloud":
        creator = (row["url"] or "").removeprefix("https://soundcloud.com/").split("/", 1)[0]
    users_likes = str(row["key"]).startswith(
        ("spotify:likes", "youtube:likes")
    )  # SoundCloud likes are an account's, these open the viewer's own
    creator = creator or (owner if users_likes else "")
    kind = "likes" if users_likes or str(row["key"]).endswith("/likes") else "playlist"
    url = None if users_likes else row["url"]
    return " · ".join(p for p in (f"{SERVICES.get(row['service'], row['service'])} {kind}", creator, lost, url) if p)


def _files(con: sqlite3.Connection) -> dict[str, tuple[sqlite3.Row, int]]:
    folders = user_folders(con)
    return {f"{folders[uid]}/{name}.m3u": (row, uid) for uid, name, row in _shown(con, folders)}


def comments(con: sqlite3.Connection) -> dict[str, str]:
    names = dict(con.execute("SELECT id, name FROM users").fetchall())
    missing = json.loads(db.get_meta(con, "playlist_missing", "{}"))
    return {rel: comment(row, names.get(uid, ""), missing.get(rel, 0)) for rel, (row, uid) in _files(con).items()}


def sync_owners(con: sqlite3.Connection, svc: "navidrome.Service", folder: Path) -> str:
    """Gives each file's Navidrome playlist its user, name and comment, and deletes those of removed files. Only a
    playlist whose path is exactly one of Echolot's files is touched."""
    folders = user_folders(con)
    ids = dict(con.execute("SELECT id, navidrome_id FROM users WHERE navidrome_id IS NOT NULL").fetchall())
    owner_of = {name: ids[uid] for uid, name in folders.items() if uid in ids}
    current = {r for r in json.loads(db.get_meta(con, "playlist_files", "[]")) if r.endswith(".m3u")}
    gone = set(json.loads(db.get_meta(con, "playlists_gone", "[]")))
    given = deleted = commented = renamed = 0
    found: dict[str, list[dict]] = {}
    for p in svc.playlists():
        path = p.get("path") or ""
        if rel := next((r for r in current | gone if path.endswith(f"/{folder.name}/{r}")), None):
            found.setdefault(rel, []).append(p)
    notes = comments(con)
    titles = {rel: row["title"] for rel, (row, _) in _files(con).items()}
    for rel in sorted(current & set(found)):
        owner = owner_of.get(rel.split("/", 1)[0]) if "/" in rel else None
        for p in found[rel]:
            fields = {"ownerId": owner} if owner and p.get("ownerId") != owner else {}

            if (note := notes.get(rel)) and p.get("comment") != note:
                fields["comment"] = note
            if (title := titles.get(rel)) and p.get("name") != title:
                fields["name"] = title
            if fields:
                svc.update_playlist(p["id"], fields)
                given += "ownerId" in fields
                commented += "comment" in fields
                renamed += "name" in fields
    done = [f"{given} playlists given to their users"] if given else []
    done += [f"{commented} playlist comments set"] if commented else []
    done += [f"{renamed} playlists renamed"] if renamed else []
    if waiting := current - set(found):  # old playlists stay until the new ones are imported
        svc.scan()  # its watcher can miss a new file
        return ", ".join([*done, f"{len(waiting)} playlists not in Navidrome yet: asked it to scan"])
    for rel in gone & set(found):
        if not (folder / rel).exists():
            for p in found[rel]:
                svc.delete_playlist(p["id"])
                deleted += 1
    with con:
        db.set_meta(con, "playlists_gone", json.dumps(sorted(r for r in gone if (folder / r).exists())))
    return ", ".join(done + ([f"{deleted} old playlists deleted"] if deleted else []))
