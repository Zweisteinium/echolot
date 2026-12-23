"""The playlist files the music server reads, each user's in their folder (<music>/playlists/<user>/):
one .m3u per list they follow as a playlist, and per combined playlist of theirs (library/combined), in list
order, pointing at each song's best library copy, with the list's cover beside it (<name>.jpg/png). A list two
users follow as a playlist is two files: a Navidrome playlist has one owner (sync_owners gives each file's
playlist to its user). What songs left a list, and why, the changes record (jobs/availability).

File names come from the list keys (sources.Source.name) and never change: the music server would take a
renamed file for a new playlist. Files Echolot wrote (meta playlist_files) whose list is gone or shown no
longer are deleted, and remembered (meta playlists_gone) until Navidrome's playlist of them is deleted
too; no other file or playlist is ever touched.
"""

import contextlib
import json
import logging
import posixpath
import re
import sqlite3
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

from echolot import db
from echolot.library import catalog, combined
from echolot.library.rules import clean_name
from echolot.settings import sources

if TYPE_CHECKING:
    from echolot.services import navidrome

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parents[1] / "web" / "static"  # Echolot's own covers (/static/...)
OURS = re.compile(
    r"^(?:spotify-[A-Za-z0-9]+|soundcloud-[a-z0-9-]+|youtube-[\w-]+|deezer-[0-9]+|Spotify Liked Songs|"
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
    """Write <name>.m3u in a user's folder (paths relative to it, ../../tracks/..., as the music server
    expects; a file of your own library ../../<its folder>/...)."""
    lines = ["#EXTM3U", f"#PLAYLIST:{title}"]  # the name a newly imported playlist gets
    seen: set[str] = set()
    for f in files:
        if f not in seen:
            seen.add(f)
            lines.append(posixpath.normpath(f"../../tracks/{f}"))
    return _write(folder / f"{name}.m3u", "\n".join(lines) + "\n")


def picture(url: str) -> bytes:
    """A list's cover: one of Echolot's own (/static/...) or fetched; OSError if it can't be had."""
    if url.startswith("/static/"):
        return (STATIC / url.removeprefix("/static/")).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _cover(
    con: sqlite3.Connection, folder: Path, name: str, key: str, url: str | None, saved: str | None
) -> str | None:
    """The list's cover as <name>.jpg/png (fetched again only when its address changed; one of Echolot's own,
    /static/..., from its folder)."""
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
    """Each user's playlist folder, named after them (with their id if two names come out the same);
    not for an account gone from Navidrome (its playlists go)."""
    rows = con.execute("SELECT id, name FROM users WHERE NOT disabled ORDER BY id").fetchall()
    names = [clean_name(r["name"]) for r in rows]
    return {r["id"]: (n if names.count(n) == 1 else f"{n} ({r['id']})") for r, n in zip(rows, names, strict=True)}


# a list's files in its order: each song's best copy, as catalog.match_songs found it (the upkeep's step before)
FILES = "SELECT s.file FROM {} ls JOIN songs s ON s.key = ls.song_key ORDER BY ls.position"


def _shown(con: sqlite3.Connection, folders: dict[int, str]) -> list[tuple[int, str, sqlite3.Row]]:
    """(user, file name without its extension, its row) of every playlist the music server shows, each user's in
    order: the lists they follow, then their combined playlists."""
    lists = {r["key"]: r for r in con.execute("SELECT * FROM lists")}
    out = []
    for uid in folders:  # (not the lists nobody owns yet, nor those of an account gone from Navidrome)
        for s in sources.user_lists(con, uid):
            if (row := lists.get(s.key)) is not None and s.playlist:
                out.append((uid, clean_name(s.name), row))
        out += [(uid, f"echolot-{r['key'].replace(':', '-')}", r) for r in combined.of(con, uid) if r["playlist"]]
    return out


def write(con: sqlite3.Connection, folder: Path) -> str:
    """Write every playlist that changed, each user's in their folder; delete the files of lists no
    longer shown."""
    folder.mkdir(parents=True, exist_ok=True)
    folders = user_folders(con)
    keep: set[str] = set()  # relative to the folder: <user>/<name>.<ext>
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
    if not keep:  # no list to show: nothing is deleted (a missing configuration must not empty the folder)
        return f"{written} playlists written"
    ours = set(json.loads(db.get_meta(con, "playlist_files", "[]")))
    stale = [rel for rel in ours if rel not in keep and OURS.match(rel.rsplit("/", 1)[-1])]
    for rel in stale:
        (folder / rel).unlink(missing_ok=True)
        if (parent := (folder / rel).parent) != folder:
            with contextlib.suppress(OSError):  # a user's folder that is empty now goes too
                parent.rmdir()
    gone = set(json.loads(db.get_meta(con, "playlists_gone", "[]"))) | {r for r in stale if r.endswith(".m3u")}
    with con:
        db.set_meta(con, "playlist_files", json.dumps(sorted(n for n in keep if (folder / n).exists())))
        db.set_meta(con, "playlists_gone", json.dumps(sorted(gone)))
        db.set_meta(con, "playlist_missing", json.dumps(missing, sort_keys=True))
    return f"{written} playlists written" + (f", {len(stale)} old files removed" if stale else "")


SERVICES = {"spotify": "Spotify", "soundcloud": "SoundCloud", "youtube": "YouTube", "deezer": "Deezer"}


def comment(row: sqlite3.Row, owner: str = "", missing: int = 0) -> str:
    """A playlist's comment in the music server: "Spotify playlist · Alex · 3 songs missing · <the list's page>"
    (who made the list: Spotify's owner, YouTube's author, the SoundCloud account; Spotify's and YouTube's likes:
    their user, without a page: it opens the viewer's own)."""
    lost = f"{missing} song{'' if missing == 1 else 's'} missing" if missing else ""
    if row["service"] == sources.WISHED:
        return " · ".join(p for p in ("Songs you hearted before Echolot had them", "fetched by Echolot", lost) if p)
    if row["service"] == combined.SERVICE:
        kind = "Copy of several playlists" if row["copied"] else "Several playlists as one"
        return " · ".join(p for p in (kind, "made in Echolot", lost) if p)
    if row["service"] == catalog.LOCAL:
        return " · ".join(p for p in ("Your playlist", "made in Echolot", lost) if p)
    creator = row["creator"]
    if not creator and row["service"] == "soundcloud":
        creator = (row["url"] or "").removeprefix("https://soundcloud.com/").split("/", 1)[0]
    users_likes = str(row["key"]).startswith(("spotify:likes", "youtube:likes"))  # (SoundCloud's: an account's)
    creator = creator or (owner if users_likes else "")
    kind = "likes" if users_likes or str(row["key"]).endswith("/likes") else "playlist"
    url = None if users_likes else row["url"]
    return " · ".join(p for p in (f"{SERVICES.get(row['service'], row['service'])} {kind}", creator, lost, url) if p)


def _files(con: sqlite3.Connection) -> dict[str, tuple[sqlite3.Row, int]]:
    """Each playlist file Echolot writes (<user>/<name>.m3u, as write names them): its list's row and user."""
    folders = user_folders(con)
    return {f"{folders[uid]}/{name}.m3u": (row, uid) for uid, name, row in _shown(con, folders)}


def comments(con: sqlite3.Connection) -> dict[str, str]:
    """The comment of each playlist file Echolot writes."""
    names = dict(con.execute("SELECT id, name FROM users").fetchall())
    missing = json.loads(db.get_meta(con, "playlist_missing", "{}"))
    return {rel: comment(row, names.get(uid, ""), missing.get(rel, 0)) for rel, (row, uid) in _files(con).items()}


def sync_owners(con: sqlite3.Connection, svc: "navidrome.Service", folder: Path) -> str:
    """Navidrome's playlists of the files Echolot writes: each given to its user (the folder's) with its list's
    name (Navidrome keeps a file's first one) and comment (where the list comes from); those of files Echolot
    removed are deleted. A playlist is Echolot's only when its path is exactly one of its files; one made in
    Navidrome has none and is never touched."""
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
            # in place of Navidrome's "Auto-imported from '<file>'"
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
    if waiting := current - set(found):  # not all imported yet: the old playlists stay until the new ones are there
        svc.scan()  # (its watcher can miss a new file; the next upkeep gives the playlist to its user)
        return ", ".join([*done, f"{len(waiting)} playlists not in Navidrome yet: asked it to scan"])
    for rel in gone & set(found):
        if not (folder / rel).exists():
            for p in found[rel]:
                svc.delete_playlist(p["id"])
                deleted += 1
    with con:  # every playlist of a removed file is deleted now (Navidrome said which there are)
        db.set_meta(con, "playlists_gone", json.dumps(sorted(r for r in gone if (folder / r).exists())))
    return ", ".join(done + ([f"{deleted} old playlists deleted"] if deleted else []))
