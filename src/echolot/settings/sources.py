"""The lists each user follows (sources table). A list two users follow is fetched once (lists table) with per-user
options. Spotify and YouTube likes are per user (<service>:likes:<user id>), SoundCloud likes per account
(soundcloud:<name>/likes). Ownerless lists from before users had lists await adopt."""

import dataclasses
import json
import re
import sqlite3
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import yaml

from echolot import db
from echolot.library import artists, combined
from echolot.library.catalog import LOCAL
from echolot.services import deezer as deezer_api
from echolot.services import spotify as spotify_api
from echolot.services import youtube
from echolot.settings import options

SERVICES = ("spotify", "soundcloud", "youtube", "deezer")
PLAYLISTS_ONLY = ("deezer",)  # services without likes
TOP_LEVEL = {*SERVICES, "artists", "removed_playlists"}  # removed_playlists: from old files, ignored
ENTRY_KEYS = {"url", "title", "playlist"}
LIKES = {"Spotify Liked Songs", "SoundCloud Likes", "YouTube Likes"}  # the likes lists' names
LIKES_TITLE = "Spotify Likes"  # SoundCloud's is "SoundCloud Likes"
WISHED = "discover"  # songs downloaded on Search or hearted in a player (web/wishes)
WISHED_TITLE = "Downloads"  # keeps them wanted: no playlist, not in the configuration
OWN = (WISHED, LOCAL)  # lists Echolot keeps itself, not in the configuration
DEEZER_PROFILE = "deezer_profile:"


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()


@dataclass(frozen=True)
class Source:
    key: str
    # name is the playlist file's: key forms are spotify
    # youtube:likes:<user id>, <service>:playlist:<id>,
    # soundcloud:<path>, artist:deezer:<id>
    name: str
    service: str
    url: str
    title: str | None
    playlist: bool
    user_id: int | None = None  # None: nobody yet (adopt)


def _entries(value: Any) -> list[dict[str, Any]]:
    return [{"url": e} if isinstance(e, str) else dict(e) for e in value or []]


def _entry_options(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def spotify_likes_key(user_id: int | None) -> str:
    return f"spotify:likes:{user_id}" if user_id is not None else "spotify:likes"


def youtube_likes_key(user_id: int | None) -> str:
    return f"youtube:likes:{user_id}" if user_id is not None else "youtube:likes"


def derive(config: dict[str, Any], user_id: int | None = None) -> list[Source]:
    out = []
    spotify = config.get("spotify") or {}
    if likes := spotify.get("likes"):
        o = _entry_options(likes)
        out.append(
            Source(
                spotify_likes_key(user_id),
                "Spotify Liked Songs",
                "spotify",
                "https://open.spotify.com/collection/tracks",
                o.get("title"),
                o.get("playlist", True) is not False,
            )
        )
    for e in _entries(spotify.get("playlists")):
        pid = spotify_api.playlist_id(e["url"]) or slug(e["url"])
        out.append(
            Source(
                f"spotify:playlist:{pid}",
                f"spotify-{pid}",
                "spotify",
                f"https://open.spotify.com/playlist/{pid}",
                e.get("title"),
                e.get("playlist", True) is not False,
            )
        )
    soundcloud = config.get("soundcloud") or {}
    if (likes := soundcloud.get("likes")) and (user := soundcloud.get("user")):
        o = _entry_options(likes)
        out.append(
            Source(
                f"soundcloud:{user}/likes",
                "SoundCloud Likes",
                "soundcloud",
                f"https://soundcloud.com/{user}/likes",
                o.get("title"),
                o.get("playlist", True) is not False,
            )
        )
    for e in _entries(soundcloud.get("playlists")):
        path = urllib.parse.urlparse(e["url"]).path.strip("/")
        out.append(
            Source(
                f"soundcloud:{path}",
                "soundcloud-" + slug(path.replace("/sets/", "-")),
                "soundcloud",
                f"https://soundcloud.com/{path}",
                e.get("title"),
                e.get("playlist", True) is not False,
            )
        )
    yt = config.get("youtube") or {}
    if likes := yt.get("likes"):
        o = _entry_options(likes)
        title, shown = o.get("title"), o.get("playlist", True) is not False
        out.append(Source(youtube_likes_key(user_id), "YouTube Likes", "youtube", YOUTUBE_LIKES, title, shown))
    for e in _entries(yt.get("playlists")):
        pid = youtube.playlist_id(e["url"]) or slug(e["url"])
        url, shown = youtube.playlist_url(pid), e.get("playlist", True) is not False
        out.append(Source(f"youtube:playlist:{pid}", f"youtube-{pid}", "youtube", url, e.get("title"), shown))
    for e in _entries((config.get("deezer") or {}).get("playlists")):
        pid = deezer_api.playlist_id(e["url"]) or slug(e["url"])
        url, shown = f"https://www.deezer.com/playlist/{pid}", e.get("playlist", True) is not False
        out.append(Source(f"deezer:playlist:{pid}", f"deezer-{pid}", "deezer", url, e.get("title"), shown))
    for e in _entries(config.get("artists")):
        aid = deezer_api.artist_id(e["url"]) or slug(e["url"])
        url, shown = deezer_api.artist_url(aid), e.get("playlist") is True
        out.append(Source(artists.key_of(aid), f"artist-{aid}", artists.SERVICE, url, e.get("title"), shown))
    return [dataclasses.replace(x, user_id=user_id) for x in out]


class ConfigError(ValueError):
    """Message for the user."""


# ---------------------------------------------------------------- URLs


def split_link(url: str) -> urllib.parse.ParseResult:
    """https:// or not, empty parts for non-links ("[Artist] Title")."""
    try:
        return urllib.parse.urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return urllib.parse.urlparse("")


def parse_url(url: str) -> tuple[str, str]:
    """(service, canonical URL), or ConfigError."""
    url = url.strip()
    if m := re.search(r"(?:open\.spotify\.com/(?:intl-[\w-]+/)?playlist/|spotify:playlist:)(\w+)", url):
        return "spotify", f"https://open.spotify.com/playlist/{m.group(1)}"
    if re.search(r"open\.spotify\.com/collection/tracks", url):
        raise ConfigError("That is your Liked Songs. Sync them on the Sync page, under Spotify.")
    parsed = split_link(url)
    if parsed.hostname in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"):
        parts = [p for p in parsed.path.split("/") if p]
        if (len(parts) >= 3 and parts[1] == "sets") or (len(parts) == 2 and parts[1] == "likes"):
            return "soundcloud", "https://soundcloud.com/" + "/".join(parts[:3])
        raise ConfigError("Paste a SoundCloud set or likes page.")
    if parsed.hostname == "on.soundcloud.com":
        raise ConfigError("Short SoundCloud links can't be read. Open it and copy the full address.")
    if parsed.hostname in YOUTUBE_HOSTS:
        pid = (urllib.parse.parse_qs(parsed.query).get("list") or [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", pid):
            raise ConfigError("Paste a YouTube playlist link.")
        if pid == youtube.LIKED_MUSIC:
            raise ConfigError("That is your Liked Music. Sync it on the Sync page, under YouTube Music.")
        if account_list := youtube.ACCOUNT_LISTS.get(pid):
            raise ConfigError(f"{account_list} is private to your YouTube account and can't be read.")
        if pid.startswith("RD"):
            raise ConfigError("A YouTube Mix changes for every listener. Sync a playlist instead.")
        return "youtube", youtube.playlist_url(pid)
    if parsed.hostname in ("deezer.com", "www.deezer.com"):
        if pid := deezer_api.playlist_id(url):
            return "deezer", f"https://www.deezer.com/playlist/{pid}"
        if aid := deezer_api.artist_id(url):
            return artists.SERVICE, deezer_api.artist_url(aid)
        raise ConfigError("Paste a Deezer playlist link. Your Loved Tracks are on the Sync page, under Deezer.")
    if parsed.hostname in deezer_api.SHORT_HOSTS:
        raise ConfigError("Short Deezer links can't be read here. Open it and copy the full address.")
    raise ConfigError(
        "Not a playlist link. Paste a Spotify, YouTube or Deezer playlist, or a SoundCloud set or likes page."
    )


YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be")
YOUTUBE_LIKES = f"https://music.youtube.com/playlist?list={youtube.LIKED_MUSIC}"


# ---------------------------------------------------------------- checks


def check(data: Any) -> list[Source]:
    """Raises ConfigError describing every problem."""
    problems = []
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError("The file must be a mapping (spotify:, soundcloud:, youtube:, deezer:, artists:).")
    problems += [f"Unknown setting '{k}'." for k in data if k not in TOP_LEVEL]
    if not isinstance(data.get("removed_playlists", True), bool):
        problems.append("removed_playlists must be true or false.")
    for service in SERVICES:
        section = data.get(service)
        if section is None:
            continue
        if not isinstance(section, dict):
            problems.append(f"{service}: must be a mapping.")
            continue
        allowed = {"playlists"} | ({"likes"} if service not in PLAYLISTS_ONLY else set())
        allowed |= {"user"} if service == "soundcloud" else set()
        problems += [f"{service}: unknown setting '{k}'." for k in section if k not in allowed]
        likes = section.get("likes")
        if likes is not None and not isinstance(likes, bool | dict):
            problems.append(f"{service}.likes must be true, false or {{title, playlist}}.")
        if isinstance(likes, dict):
            problems += [f"{service}.likes: unknown option '{k}'." for k in likes if k not in ("title", "playlist")]
        if service == "soundcloud" and likes and not section.get("user"):
            problems.append("soundcloud.likes needs soundcloud.user (whose likes).")
        entries = section.get("playlists") or []
        if not isinstance(entries, list):
            problems.append(f"{service}.playlists must be a list.")
            continue
        for n, e in enumerate(entries, 1):
            where = f"{service}.playlists #{n}"
            if isinstance(e, dict):
                problems += [f"{where}: unknown option '{k}'." for k in e if k not in ENTRY_KEYS]
                url = e.get("url")
                if "playlist" in e and not isinstance(e["playlist"], bool):
                    problems.append(f"{where}: playlist must be true or false.")
                if "title" in e and not isinstance(e["title"], str):
                    problems.append(f"{where}: title must be text.")
            else:
                url = e
            if not isinstance(url, str) or not url:
                problems.append(f"{where}: needs a URL.")
                continue
            try:
                kind, _ = parse_url(url)
                if kind != service:
                    problems.append(f"{where}: {url} is not a {service} URL.")
            except ConfigError as err:
                problems.append(f"{where}: {err}")
    problems += _check_artists(data.get("artists"))
    if problems:
        raise ConfigError(" ".join(problems))
    lists = derive(data)
    keys = [s.key for s in lists]
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    if dupes:
        raise ConfigError("Listed twice: " + ", ".join(dupes))
    return lists


def _check_artists(entries: Any) -> list[str]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        return ["artists must be a list."]
    problems = []
    for n, e in enumerate(entries, 1):
        where, url = f"artists #{n}", e.get("url") if isinstance(e, dict) else e
        if isinstance(e, dict):
            problems += [f"{where}: unknown option '{k}'." for k in e if k not in ENTRY_KEYS]
            if "playlist" in e and not isinstance(e["playlist"], bool):
                problems.append(f"{where}: playlist must be true or false.")
            if "title" in e and not isinstance(e["title"], str):
                problems.append(f"{where}: title must be text.")
        if not isinstance(url, str) or not deezer_api.artist_id(url):
            problems.append(f"{where}: needs an artist's Deezer link (https://www.deezer.com/artist/<id>).")
    return problems


def parse(text: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError) as err:  # ValueError: a date like 2026-13-01
        raise ConfigError(f"Not valid YAML: {err}") from err
    check(data)
    return data or {}


# ---------------------------------------------------------------- the table as sources.yml


def _options(r: sqlite3.Row) -> dict[str, Any]:
    o: dict[str, Any] = {}
    if r["title"]:
        o["title"] = r["title"]
    if not r["playlist"]:
        o["playlist"] = False
    return o


def _rows(con: sqlite3.Connection, user_id: int | None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM sources WHERE user_id IS ? AND service NOT IN (?, ?) ORDER BY position, key"
    return con.execute(sql, (user_id, *OWN)).fetchall()


def wished_key(user_id: int) -> str:
    return f"discover:wished:{user_id}"


def wished(con: sqlite3.Connection, user_id: int | None) -> list[Source]:
    if (
        user_id is None
        or not con.execute("SELECT 1 FROM sources WHERE user_id = ? AND service = ?", (user_id, WISHED)).fetchone()
    ):
        return []
    return [Source(wished_key(user_id), "echolot-wished", WISHED, "/search", WISHED_TITLE, False, user_id)]


def add_wished(con: sqlite3.Connection, user_id: int) -> Source:
    """Made with the first download (no commit)."""
    con.execute(
        "INSERT OR IGNORE INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, "
        "added) VALUES (?, ?, ?, 1, '/search', NULL, 0, 1, 1000000, ?)",
        (user_id, wished_key(user_id), WISHED, db.now()),
    )
    return wished(con, user_id)[0]


def unreleased(con: sqlite3.Connection, user_id: int | None) -> list[Source]:
    if user_id is None:
        return []
    sql = "SELECT key, title, playlist FROM sources WHERE user_id = ? AND service = ? ORDER BY position, added, key"
    out = []
    for r in con.execute(sql, (user_id, LOCAL)):
        key, playlist = r["key"], bool(r["playlist"])
        out.append(Source(key, unreleased_name(key), LOCAL, f"/lists/{key}", r["title"], playlist, user_id))
    return out


def unreleased_name(key: str) -> str:
    """Stable file name from the key, not the title."""
    return f"echolot-unreleased-{key.rsplit(':', 1)[-1]}"


def soundcloud_user(con: sqlite3.Connection, user_id: int | None) -> str:
    """Ownerless lists use the old global setting."""
    if user_id is None:
        return options.get(con, options.SourceOptions).soundcloud_user
    row = con.execute("SELECT soundcloud_user FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["soundcloud_user"] if row else ""


def deezer_profile(con: sqlite3.Connection, user_id: int) -> dict[str, str] | None:
    """Its public playlists show on the Sync page."""
    value = db.get_meta(con, f"{DEEZER_PROFILE}{user_id}")
    return json.loads(value) if value else None


def set_deezer_profile(con: sqlite3.Connection, user_id: int, profile: dict[str, str] | None) -> None:
    """None disconnects, its lists stay."""
    if profile:
        db.set_meta(con, f"{DEEZER_PROFILE}{user_id}", json.dumps({"id": profile["id"], "name": profile["name"]}))
    else:
        con.execute("DELETE FROM meta WHERE key = ?", (f"{DEEZER_PROFILE}{user_id}",))


def as_config(con: sqlite3.Connection, user_id: int | None) -> dict[str, Any]:
    sections: dict[str, dict[str, Any]] = {service: {} for service in SERVICES}
    if sc_user := soundcloud_user(con, user_id):
        sections["soundcloud"]["user"] = sc_user
    rows = _rows(con, user_id)
    for r in rows:
        if r["likes"]:
            sections[r["service"]]["likes"] = (_options(r) or True) if r["enabled"] else False
    followed = []
    for r in rows:
        if r["service"] == artists.SERVICE:  # no playlist unless asked
            o = {"title": r["title"]} if r["title"] else {}
            o |= {"playlist": True} if r["playlist"] else {}
            followed.append({"url": r["url"], **o} if o else r["url"])
        elif not r["likes"]:
            o = _options(r)
            entry = {"url": r["url"], **o} if o else r["url"]
            sections[r["service"]].setdefault("playlists", []).append(entry)
    out: dict[str, Any] = {name: s for name, s in sections.items() if s}
    return out | ({"artists": followed} if followed else {})


class _Dumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)  # indents list items under their key


def dump(data: Any) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=4096)


def owners(con: sqlite3.Connection) -> list[int | None]:
    """None (ownerless) last."""
    return [r[0] for r in con.execute("SELECT DISTINCT user_id FROM sources ORDER BY user_id IS NULL, user_id")]


def user_lists(con: sqlite3.Connection, user_id: int | None) -> list[Source]:
    """Configured lists, then Downloads and Unreleased. None: ownerless."""
    return derive(as_config(con, user_id), user_id) + wished(con, user_id) + unreleased(con, user_id)


def lists(con: sqlite3.Connection) -> list[Source]:
    """A list two users follow appears twice."""
    return [s for uid in owners(con) for s in user_lists(con, uid)]


def followed(con: sqlite3.Connection) -> list[Source]:
    """Each once, as its oldest follower has it: what gets fetched."""
    seen: set[str] = set()
    return [s for s in lists(con) if not (s.key in seen or seen.add(s.key))]


def followers(con: sqlite3.Connection, key: str) -> list[int]:
    sql = "SELECT user_id FROM sources WHERE key = ? AND user_id IS NOT NULL AND enabled ORDER BY user_id"
    return [r[0] for r in con.execute(sql, (key,))]


def sync_table(con: sqlite3.Connection) -> None:
    """The lists table follows the sources, a removed list keeps its history."""
    srcs = followed(con)
    keys = [s.key for s in srcs]
    with con:
        combined.settle(con)  # a playlist nobody syncs any more keeps its songs
        for n, s in enumerate(srcs):
            con.execute(
                "INSERT INTO lists (key, service, title, url, position, playlist, fetched) "
                "VALUES (?, ?, ?, ?, ?, ?, 0) ON CONFLICT (key) DO UPDATE SET position = excluded.position, "
                "playlist = excluded.playlist, url = excluded.url",
                (s.key, s.service, s.title or default_title(s), s.url, n, int(s.playlist)),
            )
            if s.title:
                con.execute("UPDATE lists SET title = ? WHERE key = ?", (s.title, s.key))
        marks = ", ".join("?" * len(keys))
        con.execute(f"DELETE FROM lists WHERE key NOT IN ({marks})", keys)


def default_title(s: Source) -> str:
    if s.name == "Spotify Liked Songs":
        return LIKES_TITLE
    return s.name if s.name in LIKES else s.url


# ---------------------------------------------------------------- changes


def _change(con: sqlite3.Connection, user_id: int | None, change: Callable[[], None]) -> None:
    """One transaction, only if the lists stay valid."""
    try:
        with con:
            change()
            check(as_config(con, user_id))
    except sqlite3.IntegrityError as err:
        raise ConfigError("You sync that playlist already.") from err


def _next_position(con: sqlite3.Connection, user_id: int | None) -> int:
    sql = "SELECT coalesce(max(position), -1) + 1 FROM sources WHERE user_id IS ?"
    return con.execute(sql, (user_id,)).fetchone()[0]


def list_key(service: str, url: str) -> str:
    if service == artists.SERVICE:
        return derive({"artists": [url]})[0].key
    return derive({service: {"playlists": [url]}})[0].key


def _likes_key(service: str, user_id: int | None, sc_user: str) -> tuple[str, str]:
    if service == "spotify":
        return spotify_likes_key(user_id), "https://open.spotify.com/collection/tracks"
    if service == "youtube":
        return youtube_likes_key(user_id), YOUTUBE_LIKES
    return f"soundcloud:{sc_user}/likes", f"https://soundcloud.com/{sc_user}/likes"


def _insert(con: sqlite3.Connection, user_id: int | None, row: tuple, position: int) -> None:
    con.execute(
        "INSERT INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, added) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, *row, position, db.now()),
    )


def replace_rows(con: sqlite3.Connection, data: dict[str, Any], user_id: int | None) -> None:
    """Lists and SoundCloud user (no commit)."""
    rows = []
    for service in SERVICES:
        section = data.get(service) or {}
        likes = section.get("likes")
        sc_user = str(section.get("user") or "").strip().strip("/")
        if likes is not None and (service != "soundcloud" or sc_user):
            key, url = _likes_key(service, user_id, sc_user)
            o = likes if isinstance(likes, dict) else {}
            playlist = int(o.get("playlist", True) is not False)
            rows.append((key, service, 1, url, o.get("title") or None, playlist, int(bool(likes))))
        for e in section.get("playlists") or []:
            e = {"url": e} if isinstance(e, str) else e
            _, canonical = parse_url(e["url"])
            playlist = int(e.get("playlist", True) is not False)
            rows.append((list_key(service, canonical), service, 0, canonical, e.get("title") or None, playlist, 1))
    for e in _entries(data.get("artists")):
        aid, playlist = deezer_api.artist_id(e["url"]) or "", int(e.get("playlist") is True)
        url, title = deezer_api.artist_url(aid), e.get("title") or None
        rows.append((artists.key_of(aid), artists.SERVICE, 0, url, title, playlist, 1))
    con.execute("DELETE FROM sources WHERE user_id IS ? AND service NOT IN (?, ?)", (user_id, *OWN))
    for n, row in enumerate(rows):
        _insert(con, user_id, row, n)
    sc = str((data.get("soundcloud") or {}).get("user") or "").strip().strip("/")
    if user_id is not None:
        con.execute("UPDATE users SET soundcloud_user = ? WHERE id = ?", (sc, user_id))
    else:
        options.update(con, options.SourceOptions, soundcloud_user=sc)


def replace(con: sqlite3.Connection, data: Any, user_id: int | None) -> None:
    check(data)
    _change(con, user_id, lambda: replace_rows(con, data or {}, user_id))


def add_list(con: sqlite3.Connection, user_id: int, url: str, title: str = "", playlist: bool = True) -> str:
    service, canonical = parse_url(url)
    key = list_key(service, canonical)
    if con.execute("SELECT 1 FROM sources WHERE user_id = ? AND key = ?", (user_id, key)).fetchone():
        raise ConfigError("You follow that artist already." if service == "artist" else "You sync it already.")
    row = (key, service, 0, canonical, title.strip() or None, int(playlist), 1)
    _change(con, user_id, lambda: _insert(con, user_id, row, _next_position(con, user_id)))
    return key


def set_playlist(con: sqlite3.Connection, user_id: int, key: str, playlist: bool) -> None:
    if not con.execute("SELECT 1 FROM sources WHERE user_id = ? AND key = ?", (user_id, key)).fetchone():
        raise ConfigError("You don't sync that playlist.")
    sql = "UPDATE sources SET playlist = ? WHERE user_id = ? AND key = ?"
    _change(con, user_id, lambda: con.execute(sql, (int(playlist), user_id, key)))


def remove_list(con: sqlite3.Connection, user_id: int, key: str) -> None:
    """Not those Echolot keeps itself (OWN)."""
    sql = f"SELECT 1 FROM sources WHERE user_id = ? AND key = ? AND likes = 0 AND service NOT IN ({', '.join('?' * len(OWN))})"
    if not con.execute(sql, (user_id, key, *OWN)).fetchone():
        raise ConfigError("You don't sync that playlist.")
    _change(con, user_id, lambda: con.execute("DELETE FROM sources WHERE user_id = ? AND key = ?", (user_id, key)))


def set_likes(con: sqlite3.Connection, user_id: int, service: str, enabled: bool, user: str | None = None) -> None:
    """SoundCloud: `user` whose likes, kept when empty."""
    if service == "soundcloud" and user is not None:
        user = user.strip().strip("/")
        if enabled and not user:
            raise ConfigError("SoundCloud likes need your SoundCloud user name.")
    name = (user or soundcloud_user(con, user_id)) if service == "soundcloud" else ""
    if service == "soundcloud" and enabled and not name:
        raise ConfigError("SoundCloud likes need your SoundCloud user name.")

    def change() -> None:
        if service == "soundcloud" and user:
            con.execute("UPDATE users SET soundcloud_user = ? WHERE id = ?", (user, user_id))
        sql = "SELECT key FROM sources WHERE user_id = ? AND service = ? AND likes = 1"
        row = con.execute(sql, (user_id, service)).fetchone()
        key, url = _likes_key(service, user_id, name)
        if row is None:
            if enabled:
                _insert(con, user_id, (key, service, 1, url, None, 1, 1), _next_position(con, user_id))
        else:
            new = (key, url) if name or service != "soundcloud" else (row["key"], None)
            con.execute(
                "UPDATE sources SET key = ?, url = coalesce(?, url), enabled = ? WHERE user_id = ? AND key = ?",
                (new[0], new[1], int(enabled), user_id, row["key"]),
            )

    _change(con, user_id, change)


# ---------------------------------------------------------------- the lists of before users had lists


def adopt(con: sqlite3.Connection) -> str | None:
    """Give ownerless lists and the single-account logins to the oldest admin, one transaction. None if nothing to
    do."""
    owner = con.execute(
        "SELECT id, name FROM users WHERE (admin OR navidrome_admin) AND NOT disabled ORDER BY id LIMIT 1"
    ).fetchone()
    orphans = con.execute("SELECT count(*) FROM sources WHERE user_id IS NULL").fetchone()[0]
    plain = [r[0] for r in con.execute("SELECT name FROM secrets WHERE name IN (?, ?)", SINGLE_ACCOUNT)]
    if owner is None or not (orphans or plain):
        return None
    uid, old, new = owner["id"], "spotify:likes", spotify_likes_key(owner["id"])
    with con:
        sc_user = options.get(con, options.SourceOptions).soundcloud_user
        con.execute("UPDATE users SET soundcloud_user = ? WHERE id = ? AND soundcloud_user = ''", (sc_user, uid))
        con.execute("UPDATE sources SET user_id = ? WHERE user_id IS NULL", (uid,))
        con.execute("UPDATE sources SET key = ? WHERE key = ? AND user_id = ?", (new, old, uid))
        _rename_list(con, old, new)
        for name in plain:  # unless they connected their own
            taken = con.execute("SELECT 1 FROM secrets WHERE name = ?", (f"{name}:{uid}",)).fetchone()
            if not taken:
                con.execute("UPDATE secrets SET name = ? WHERE name = ?", (f"{name}:{uid}", name))
    return f"{orphans} playlists and the accounts given to {owner['name']}"


SINGLE_ACCOUNT = ("spotify.refresh_token", "soundcloud.token")  # logins from before users had lists


def _rename_list(con: sqlite3.Connection, old: str, new: str) -> None:
    """A list's key everywhere (no commit)."""
    if not con.execute("SELECT 1 FROM lists WHERE key = ?", (old,)).fetchone():
        return
    columns = "service, title, url, position, playlist, fetched, cover_url, cover_file, snapshot, fetched_at"
    con.execute(f"INSERT INTO lists (key, {columns}) SELECT ?, {columns} FROM lists WHERE key = ?", (new, old))
    con.execute("UPDATE list_songs SET list_key = ? WHERE list_key = ?", (new, old))
    con.execute("UPDATE list_history SET list_key = ? WHERE list_key = ?", (new, old))
    con.execute("UPDATE snapshots SET key = ? WHERE key = ? AND metric LIKE 'list_%'", (new, old))
    con.execute("DELETE FROM lists WHERE key = ?", (old,))
