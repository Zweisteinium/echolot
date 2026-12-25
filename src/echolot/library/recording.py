"""Recording Spotify songs with a recorder on the user's computer (Mitschnitt): devices, what to record, sessions
and their songs (items), handed out one at a time. A device is its user's alone, not even an admin's. One session
per device, its songs fixed at the start. A song handed out is leased to the device until it answers.
"""

import base64
import hashlib
import json
import re
import secrets
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from echolot import db
from echolot.library import artists as followed
from echolot.library import rules, spotify_links

WORST = ["missing", "lossy-low", "lossy-mid", "lossy-high", "fake"]  # the order a session records in
BELOW = {  # the tiers each choice records, a fake FLAC is worse than lossless only
    "lossless": tuple(WORST),
    "lossy-high": ("missing", "lossy-low", "lossy-mid"),
    "lossy-mid": ("missing", "lossy-low"),
    "missing": ("missing",),
}
BELOW_LABELS = {
    "lossless": "All but FLAC",
    "lossy-high": "Missing, lossy medium and low",
    "lossy-mid": "Missing and lossy low",
    "missing": "Missing only",
}
CODE_MINUTES = 10  # a connection's code works this long, once
ONLINE_SECONDS = 75  # a device asks at least every 30 s
LEASE_SLACK = 15 * 60  # s beyond the song's length to answer
TRIES = 2  # times a failing or unanswered song is handed out
SKIP_DAYS = 30  # a song Spotify plays as another is not offered again this long
# "skipped" is for this session only, lossy_only for good (block)
SKIPS = ("lossy_only", "wrong_song", "skipped")
BEST = {  # spotify_best.reason
    "lossy": "Spotify plays this song lossy only",
    "same": "Spotify's stream is no better than your copy",
    "recorded": "your copy is the best Spotify has (recorded, not lossless)",
    "other": "Spotify plays another recording of this song than the release's",
}
DIFFERENT = "Sounds different"  # a rejected recording's detail (block "other")
DOUBT = "Spotify plays this release in its place. Echolot has nothing to compare it with, so only you can tell."
FOUND = {"names": "its names and length", "isrc": "its ISRC"}


def found(how: str) -> str:
    """Review's words for a recording of a song from elsewhere that nothing confirms."""
    return f"Echolot found this song on Spotify by {FOUND.get(how, how)}. Nothing to compare it with, so only you can tell."


PLAYS_AS = (  # SQL: the Spotify track the song {key} plays as here: its relink, else the link of a song from elsewhere
    "'spotify:track:' || CASE WHEN a.state = 'replaced' AND a.detail LIKE 'spotify:%' THEN substr(a.detail, 9) "
    "WHEN {key} LIKE 'spotify:%' THEN substr({key}, 9) "
    "ELSE (SELECT track_id FROM spotify_links WHERE song_key = {key}) END"
)
OWN = "s.key LIKE 'spotify:%'"  # SQL: a Spotify song, so availability is Spotify's
UPLOADED = ("filed", "not_better", "rejected")  # what Echolot made of a recording
AGAIN = ("stalled", "failed")  # could not record: queued again until TRIES
TOKEN = "echolot_rec_"
EXPIRED = "no answer from the device"  # an item's detail once its lease ran out
STOPPED = "its session was stopped while it was recorded"
RELEASED = "the device restarted while it was recorded"
LATE = (EXPIRED, STOPPED, RELEASED)  # queued again so, the device's late answer still counts (open_for)
TROUBLE_HOURS = 24  # a song whose start failed within this goes last in a new session


class RecordingError(ValueError):
    """Not possible (for the user): no such device, already recording, nothing to record, a wrong code."""


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    """UTC, for the device (API)."""
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---------------------------------------------------------------- devices


def approve(con: sqlite3.Connection, user_id: int, name: str, app: str, challenge: str) -> str:
    """The user approved the connection in the browser: a code for the app to exchange (OAuth with PKCE)."""
    if not 43 <= len(challenge) <= 128:
        raise RecordingError("The app sent no valid challenge.")
    code = secrets.token_urlsafe(24)
    expires = db.now(timedelta(minutes=CODE_MINUTES))
    with con:
        con.execute("DELETE FROM recorder_codes WHERE expires < ?", (db.now(),))
        con.execute(
            "INSERT INTO recorder_codes (code, user_id, name, app, challenge, expires) VALUES (?, ?, ?, ?, ?, ?)",
            (_sha(code), user_id, _name(name), app[:80], challenge, expires),
        )
    return code


def exchange(
    con: sqlite3.Connection, code: str, verifier: str, name: str = "", app: str = ""
) -> tuple[str, sqlite3.Row]:
    """(token, device) for an approved code and its PKCE verifier."""
    row = con.execute("SELECT * FROM recorder_codes WHERE code = ?", (_sha(code),)).fetchone()
    if row is None or row["expires"] < db.now():
        raise RecordingError("Unknown or expired code: connect again.")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    if not secrets.compare_digest(challenge, row["challenge"]):
        raise RecordingError("The code does not belong to this app.")
    token = TOKEN + secrets.token_urlsafe(32)
    with con:
        con.execute("DELETE FROM recorder_codes WHERE code = ?", (row["code"],))
        cur = con.execute(
            "INSERT INTO recorders (user_id, name, token, app, created) VALUES (?, ?, ?, ?, ?)",
            (row["user_id"], _name(name or row["name"]), _sha(token), (app or row["app"])[:80], db.now()),
        )
    return token, con.execute("SELECT * FROM recorders WHERE id = ?", (cur.lastrowid,)).fetchone()


def by_token(con: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """A disabled user's devices answer to nothing."""
    if not token.startswith(TOKEN):
        return None
    return con.execute(
        "SELECT r.*, u.name AS user_name, u.admin, u.permissions FROM recorders r JOIN users u ON u.id = r.user_id "
        "WHERE r.token = ? AND NOT u.disabled",
        (_sha(token),),
    ).fetchone()


def devices(con: sqlite3.Connection, user_id: int) -> list[dict]:
    """The user's devices, last seen first, with online and session."""
    since = db.now(-timedelta(seconds=ONLINE_SECONDS))
    out = []
    sql = "SELECT * FROM recorders WHERE user_id = ? ORDER BY last_seen IS NULL, last_seen DESC, id DESC"
    for r in con.execute(sql, (user_id,)):
        d = dict(r) | {"online": bool(r["last_seen"] and r["last_seen"] >= since)}
        session = active(con, r["id"])
        d["session"] = summary(con, session["id"]) if session else None
        out.append(d)
    return out


def device(con: sqlite3.Connection, user_id: int, recorder_id: int) -> sqlite3.Row:
    row = con.execute("SELECT * FROM recorders WHERE id = ? AND user_id = ?", (recorder_id, user_id)).fetchone()
    if row is None:
        raise RecordingError("No such device.")
    return row


def rename(con: sqlite3.Connection, user_id: int, recorder_id: int, name: str) -> None:
    device(con, user_id, recorder_id)
    if not name.strip():
        raise RecordingError("A device needs a name.")
    with con:
        con.execute("UPDATE recorders SET name = ? WHERE id = ?", (_name(name), recorder_id))


def disconnect(con: sqlite3.Connection, recorder_id: int) -> None:
    """Its token stops working at once."""
    with con:
        con.execute("DELETE FROM recorders WHERE id = ?", (recorder_id,))


def seen(con: sqlite3.Connection, recorder_id: int, state: str, detail: str, spotify: str, app: str) -> None:
    """What the device reported when asking for work."""
    sql = "UPDATE recorders SET last_seen = ?, state = ?, detail = ?, spotify = ?, app = coalesce(nullif(?, ''), app) WHERE id = ?"
    with con:
        con.execute(sql, (db.now(), state[:20], detail[:200], spotify[:20], app[:80], recorder_id))


def _name(name: str) -> str:
    return " ".join(name.split())[:60] or "Recorder"


# ---------------------------------------------------------------- what to record


@dataclass
class Track:
    """A song to record. `uri` is the release Spotify relinks it to: the list's own can start the album one song
    off. length in s, isrc the relink's as the player shows it."""

    key: str
    uri: str
    artist: str
    artists: list[str]
    title: str
    album: str
    length: float
    isrc: str
    have: str

    def item(self) -> dict:
        d = asdict(self)
        d["duration_ms"] = round(d.pop("length") * 1000)
        return d


@dataclass(frozen=True)
class Mark:
    """Why a song is not to record: lossless, best (nothing better, lifted by Try again), gone, or lately (played
    as another song)."""

    kind: str
    why: str = ""


Songs = list[tuple[sqlite3.Row, Mark | None]]  # with why not to record
Survey = tuple[list[Track], list[str]]  # songs to record, and what is left out


GONE = {  # availability state (jobs/availability.UNPLAYABLE) -> why
    "taken_down": "Spotify no longer plays it (taken down)",
    "blocked": "Spotify does not play it in this country",
    "gone": "It is no longer on Spotify",
}
GREYED_OUT = "Spotify no longer plays it (greyed out)"
LEFT_OUT = {  # Mark.kind -> the Record dialog's words
    "lossless": "{n} lossless already",
    "best": "{n} Spotify has nothing better of",
    "gone": "{n} Spotify no longer plays",
    "lately": "{n} played as another song lately",
}


def _mark(r: sqlite3.Row, held: dict[str, sqlite3.Row], lately: dict[str, str]) -> Mark | None:
    """rows: key, file, close_match, quality, unavailable, state. None: record it."""
    if _have(r) == "lossless":
        return Mark("lossless")
    if (b := held.get(r["key"])) is not None:
        why = f"Spotify has nothing better: {BEST.get(b['reason'], b['reason'])} (since {b['since'][:10]})"
        return Mark("best", why)
    if r["unavailable"] or r["state"] in GONE:
        stays = ", this copy stays the best one for now" if _have(r) != "missing" else ""
        return Mark("gone", f"{GONE.get(r['state'], GREYED_OUT)}: it cannot be recorded{stays}")
    if t := lately.get(r["key"]):
        again = (datetime.fromisoformat(t) + timedelta(days=SKIP_DAYS)).date().isoformat()
        why = f"Spotify played another song for it on {t[:10]}: offered for recording again from {again}"
        return Mark("lately", why)
    return None


def _lately(con: sqlite3.Connection, user_id: int) -> dict[str, str]:
    """Song key -> last time it played as another song within SKIP_DAYS, unless offered again."""
    sql = (
        "SELECT i.song_key, max(i.finished) FROM recording_items i JOIN recordings r ON r.id = i.recording_id "
        "WHERE r.user_id = ? AND i.result = 'wrong_song' AND NOT i.offered_again AND i.finished >= ? "
        "GROUP BY i.song_key"
    )
    return dict(con.execute(sql, (user_id, db.now(-timedelta(days=SKIP_DAYS)))).fetchall())


def marks(con: sqlite3.Connection, user_id: int, rows: list[sqlite3.Row] | list[dict]) -> dict[str, Mark]:
    """Song key -> Mark for the songs Spotify plays that are worse than lossless yet not to record."""
    held, lately, linked = blocks(con), _lately(con, user_id), spotify_links.linked(con)
    out = {}
    for r in rows:
        if not r["key"].startswith("spotify:"):
            if r["key"] not in linked:
                continue
            r = {**dict(r), "unavailable": None, "state": None}  # its own source's states, not Spotify's
        if (m := _mark(r, held, lately)) and m.kind != "lossless":
            out[r["key"]] = m
    return out


def recordable(con: sqlite3.Connection, list_keys: list[str]) -> set[str]:
    """The lists with songs that have a track on Spotify."""
    if not list_keys:
        return set()
    sql = (
        "SELECT DISTINCT ls.list_key FROM list_songs ls LEFT JOIN spotify_links k ON k.song_key = ls.song_key "
        f"WHERE ls.list_key IN ({', '.join('?' * len(list_keys))}) "
        "AND (ls.song_key LIKE 'spotify:%' OR k.track_id IS NOT NULL)"
    )
    return {r[0] for r in con.execute(sql, list_keys)}


def any_recordable(con: sqlite3.Connection, keys: list[str]) -> bool:
    """One of these songs has a track on Spotify."""
    linked = "SELECT 1 FROM spotify_links WHERE track_id IS NOT NULL AND song_key IN (SELECT value FROM json_each(?))"
    if any(k.startswith("spotify:") for k in keys):
        return True
    return con.execute(f"{linked} LIMIT 1", (json.dumps(keys),)).fetchone() is not None


def _by(row: sqlite3.Row, name: str) -> bool:
    """The song credits the artist."""
    return rules.artist_key(name) in {rules.artist_key(n) for n in (row["artist"], *json.loads(row["artists"] or "[]"))}


def _songs(con: sqlite3.Connection, user_id: int, list_key: str | None, everyone: bool = False) -> Songs:
    """The songs of a choice Spotify plays, each recording once across lists (key, file or ISRC), with its Mark.
    list_key by:<name>: the artist's on all of the user's lists."""
    by = list_key.removeprefix(followed.BY) if list_key and list_key.startswith(followed.BY) else ""
    songs = (
        "SELECT s.key, s.artist, s.artists, s.title, s.album, s.length, s.isrc, s.file, s.close_match, "
        f"CASE WHEN {OWN} THEN s.unavailable END AS unavailable, f.quality, a.state, a.detail, a.plays, k.track_id, "
        "k.plays AS link FROM lists l JOIN list_songs ls ON ls.list_key = l.key JOIN songs s ON s.key = ls.song_key "
        f"LEFT JOIN files f ON f.path = s.file LEFT JOIN availability a ON a.song_key = s.key AND {OWN} "
        "LEFT JOIN spotify_links k ON k.song_key = s.key"
    )
    spotify = f"({OWN} OR k.track_id IS NOT NULL)"
    if list_key and not by:
        sql, args = f"{songs} WHERE l.key = ? AND {spotify} ORDER BY ls.position", (list_key,)
    else:
        theirs = f"{songs} JOIN sources src ON src.key = l.key WHERE src.enabled AND {spotify}"
        if everyone:  # the user's own lists first
            sql = f"{theirs} ORDER BY src.user_id IS NOT ?, src.user_id, src.position, ls.position"
        else:
            sql = f"{theirs} AND src.user_id = ? ORDER BY src.position, ls.position"
        args = (user_id,)
    held, lately = blocks(con), _lately(con, user_id)
    seen: set[str] = set()
    out = []
    for r in con.execute(sql, args):
        if by and not _by(r, by):
            continue
        ids = {f"key:{r['key']}"} | {
            m for m in (r["file"] and f"file:{r['file']}", r["isrc"] and f"isrc:{r['isrc']}") if m
        }
        if ids & seen:
            continue
        seen |= ids
        out.append((r, _mark(r, held, lately)))
    return out


def candidates(
    con: sqlite3.Connection, user_id: int, list_key: str | None = None, everyone: bool = False
) -> list[Track]:
    """The songs to record, worst first, then in list order. `everyone` (admins) and `list_key` reach other users'
    lists: the pages decide who may."""
    return survey(con, user_id, list_key, everyone)[0]


def survey(con: sqlite3.Connection, user_id: int, list_key: str | None = None, everyone: bool = False) -> Survey:
    """(songs to record, what is left out as words)."""
    return _survey(_songs(con, user_id, list_key, everyone))


def dialog(con: sqlite3.Connection, user_id: int, list_key: str | None, everyone: bool) -> tuple[Survey, list[dict]]:
    """(survey, played_other) of a choice, reading its songs once."""
    songs = _songs(con, user_id, list_key, everyone)
    return _survey(songs), _played_other(con, user_id, songs)


def _survey(songs: Songs) -> Survey:
    out: list[Track] = []
    left: Counter[str] = Counter()
    for r, mark in songs:
        if mark is not None:
            left[mark.kind] += 1
            continue
        have = _have(r)
        sid = r["key"].removeprefix("spotify:") if r["key"].startswith("spotify:") else r["track_id"]
        if r["state"] == "replaced" and (r["detail"] or "").startswith("spotify:"):
            sid = r["detail"].removeprefix("spotify:")
        artists = json.loads(r["artists"]) if r["artists"] else [r["artist"]]
        names = (r["artist"], artists, r["title"], r["album"] or "", r["length"] or 0, r["isrc"] or "")
        # the device checks the player's names: the relink's (even if another recording, the audio tells later),
        # for a song from elsewhere its track's
        if plays := plays_as(r) or (json.loads(r["link"]) if r["track_id"] and r["link"] else None):
            names = (*(plays[k] for k in ("artist", "artists", "title", "album", "length")), plays["isrc"] or "")
        out.append(Track(r["key"], f"spotify:track:{sid}", *names, have))
    words = [w.format(n=left[kind]) for kind, w in LEFT_OUT.items() if left[kind]]
    return sorted(out, key=lambda t: WORST.index(t.have)), words


def plays_as(row: sqlite3.Row) -> dict | None:
    """What Spotify plays a relinked song as, while it still relinks it so."""
    if row["state"] != "replaced" or not row["plays"]:
        return None
    plays = json.loads(row["plays"])
    return plays if plays.get("key") == row["detail"] else None


def unsure(con: sqlite3.Connection, key: str, uri: str) -> str:
    """ "Artist – Title" of the release at `uri` when it may be another recording (rules.same_recording), else ''.
    A recording of it must then sound like the release's preview or the library's copy."""
    sql = (
        "SELECT s.artist, s.title, s.length, s.isrc, a.state, a.detail, a.plays FROM songs s "
        "LEFT JOIN availability a ON a.song_key = s.key WHERE s.key = ?"
    )
    row = con.execute(sql, (key,)).fetchone()
    plays = plays_as(row) if row is not None else None
    if plays is None or uri != f"spotify:track:{plays['key'].removeprefix('spotify:')}":
        return ""
    return "" if rules.same_recording(row, plays) else f"{plays['artist']} – {plays['title']}"


ALIKE_SECONDS = 3  # a release with the song's title, this close in length, may be it


def alike(con: sqlite3.Connection, key: str, uri: str) -> str:
    """ "Artist - Title" when `uri` plays in the song's place with its title and length: a recording that sounds
    different then waits in Review (moo's Habbat Krryh is Abu Ali's nasheed, altered)."""
    sql = (
        "SELECT s.title, s.length, a.state, a.detail, a.plays FROM songs s "
        "LEFT JOIN availability a ON a.song_key = s.key WHERE s.key = ?"
    )
    row = con.execute(sql, (key,)).fetchone()
    if row is None or not (plays := plays_as(row) or spotify_links.get(con, key)):
        return ""
    sid = plays["key"].removeprefix("spotify:") if "key" in plays else plays["track_id"]
    near = abs((plays.get("length") or 0) - (row["length"] or 0)) <= ALIKE_SECONDS
    same = rules.fold(rules.release_title(plays["title"] or "")) == rules.fold(rules.release_title(row["title"]))
    return f"{plays['artist']} - {plays['title']}" if uri == f"spotify:track:{sid}" and near and same else ""


def as_listed(con: sqlite3.Connection, key: str, uri: str) -> bool:
    """`uri` is the list's own track, played without a relink: its recording is the song as listed."""
    if not key.startswith("spotify:") or uri != f"spotify:track:{key.removeprefix('spotify:')}":
        return False
    row = con.execute("SELECT state FROM availability WHERE song_key = ?", (key,)).fetchone()
    return row is None or row["state"] != "replaced"


_BEST = "FROM spotify_best b LEFT JOIN availability a ON a.song_key = b.song_key"
_HELD = f"{_BEST} WHERE b.uri = {PLAYS_AS.format(key='b.song_key')}"
HELD = f"SELECT b.song_key {_HELD}"  # SQL: keys of the songs Spotify has nothing better of


def blocks(con: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """song key -> spotify_best row, while Spotify still plays the recorded track: a later relink may be better."""
    return {r["song_key"]: r for r in con.execute(f"SELECT b.* {_HELD}")}


def block(con: sqlite3.Connection, key: str, uri: str | None, reason: str, detail: str = "") -> None:
    """Spotify has nothing better of the song than the library, while it plays it as `uri` (None: as now)."""
    if not uri:
        plays = PLAYS_AS.format(key="q.key")
        sql = f"SELECT {plays} FROM (SELECT ? AS key) q LEFT JOIN availability a ON a.song_key = q.key"
        uri = con.execute(sql, (key,)).fetchone()[0]
    with con:
        con.execute(
            "INSERT OR REPLACE INTO spotify_best (song_key, uri, reason, detail, since) VALUES (?, ?, ?, ?, ?)",
            (key, uri, reason, detail[:300], db.now()),
        )


def unblock(con: sqlite3.Connection, key: str) -> bool:
    """The user wants Spotify tried again."""
    with con:
        return con.execute("DELETE FROM spotify_best WHERE song_key = ?", (key,)).rowcount > 0


def played_other(
    con: sqlite3.Connection, user_id: int, list_key: str | None = None, everyone: bool = False
) -> list[dict]:
    """The choice's songs left out as played as another song lately."""
    return _played_other(con, user_id, _songs(con, user_id, list_key, everyone))


def _played_other(con: sqlite3.Connection, user_id: int, songs: Songs) -> list[dict]:
    when = _lately(con, user_id)
    lately = [r for r, m in songs if m is not None and m.kind == "lately"]
    return [{"key": r["key"], "artist": r["artist"], "title": r["title"], "when": when[r["key"]]} for r in lately]


def offer_again(con: sqlite3.Connection, user_id: int, keys: list[str]) -> None:
    """Undo "played another song lately", often a glitch of the Spotify app."""
    if not keys:
        return
    marks = ", ".join("?" * len(keys))
    with con:
        con.execute(
            "UPDATE recording_items SET offered_again = 1 WHERE result = 'wrong_song' AND NOT offered_again "
            f"AND song_key IN ({marks}) AND recording_id IN (SELECT id FROM recordings WHERE user_id = ?)",
            (*keys, user_id),
        )


def _have(row: sqlite3.Row) -> str:
    """'missing' (also under a close match) or the file's tier."""
    if not row["file"] or row["close_match"]:
        return "missing"
    return row["quality"] or "missing"


def select(tracks: list[Track], below: str) -> list[Track]:
    return [t for t in tracks if t.have in BELOW[below]]


def choices(tracks: list[Track]) -> list[dict]:
    """For the Record dialog."""
    out = []
    for below, label in BELOW_LABELS.items():
        mine = select(tracks, below)
        out.append({"below": below, "label": label, "songs": len(mine), "seconds": sum(t.length for t in mine)})
    return out


# ---------------------------------------------------------------- sessions


def start(
    con: sqlite3.Connection, user_id: int, recorder_id: int, list_key: str | None, below: str, everyone: bool = False
) -> int:
    """A new session with every song of the choice, fixed now."""
    if below not in BELOW:
        raise RecordingError("Choose what to record.")
    device(con, user_id, recorder_id)
    everyone = everyone and not list_key
    tracks = select(candidates(con, user_id, list_key, everyone), below)
    if not tracks:
        raise RecordingError("Nothing to record: every song is there in that quality.")
    if old := active(con, recorder_id):  # a new session replaces the old
        control(con, old["id"], "stop")
    since = db.now(-timedelta(hours=TROUBLE_HOURS))
    failed = (  # a try counted, not done
        "SELECT i.song_key FROM recording_items i JOIN recordings r ON r.id = i.recording_id WHERE r.user_id = ? "
        "AND r.created >= ? AND (i.result = 'failed' OR (i.state = 'queued' AND i.tries > 0))"
    )
    trouble = {r[0] for r in con.execute(failed, (user_id, since))}
    tracks.sort(key=lambda t: t.key in trouble)  # stable: otherwise worst first
    with con:
        cur = con.execute(
            "INSERT INTO recordings (user_id, recorder_id, title, list_key, everyone, below, state, created) "
            "VALUES (?, ?, ?, ?, ?, ?, 'running', ?)",
            (user_id, recorder_id, _title(con, list_key, below, everyone), list_key, int(everyone), below, db.now()),
        )
        con.executemany(
            "INSERT INTO recording_items (recording_id, position, song_key, state) VALUES (?, ?, ?, 'queued')",
            [(cur.lastrowid, n, t.key) for n, t in enumerate(tracks)],
        )
    return cur.lastrowid


def _title(con: sqlite3.Connection, list_key: str | None, below: str, everyone: bool = False) -> str:
    name = "Everyone's playlists" if everyone else "All your playlists"
    if list_key:
        row = con.execute("SELECT title FROM lists WHERE key = ?", (list_key,)).fetchone()
        name = row["title"] if row else list_key.removeprefix(followed.BY)
    return f"{name} · {BELOW_LABELS[below]}"


def active(con: sqlite3.Connection, recorder_id: int) -> sqlite3.Row | None:
    return con.execute(
        "SELECT * FROM recordings WHERE recorder_id = ? AND state IN ('running', 'paused') ORDER BY id DESC LIMIT 1",
        (recorder_id,),
    ).fetchone()


def latest(con: sqlite3.Connection, user_id: int, list_key: str | None = None, hours: int = 24) -> sqlite3.Row | None:
    """A running or paused session, else the newest if it ended within `hours` and was not dismissed."""
    one = " AND list_key IS ?" if list_key is not None else ""
    args = (user_id, list_key) if list_key is not None else (user_id,)
    row = con.execute(
        f"SELECT * FROM recordings WHERE user_id = ?{one} ORDER BY state IN ('running', 'paused') DESC, id DESC LIMIT 1",
        args,
    ).fetchone()
    if row is None or row["state"] in ("running", "paused"):
        return row
    fresh = (row["ended"] or "") >= db.now(-timedelta(hours=hours))
    return row if fresh and not row["dismissed"] else None


def control(con: sqlite3.Connection, session_id: int, action: str, reason: str = "by_user") -> None:
    """Pause, resume, stop or dismiss. Stopping queues the song being recorded again without counting a try."""
    s = con.execute("SELECT * FROM recordings WHERE id = ?", (session_id,)).fetchone()
    if s is None:
        raise RecordingError("No such session.")
    if action == "stop" and s["state"] in ("running", "paused"):
        leased = "SELECT id FROM recording_items WHERE recording_id = ? AND state = 'recording'"
        _release(con, [r[0] for r in con.execute(leased, (session_id,))], STOPPED)
    with con:
        if action == "pause" and s["state"] == "running":
            con.execute("UPDATE recordings SET state = 'paused', reason = ? WHERE id = ?", (reason, session_id))
        elif action == "resume" and s["state"] == "paused":
            con.execute("UPDATE recordings SET state = 'running', reason = '' WHERE id = ?", (session_id,))
        elif action == "stop" and s["state"] in ("running", "paused"):
            sql = "UPDATE recordings SET state = 'stopped', reason = '', ended = ? WHERE id = ?"
            con.execute(sql, (db.now(), session_id))
        elif action == "dismiss" and s["state"] in ("done", "stopped"):  # and the user's older ones
            sql = "UPDATE recordings SET dismissed = 1 WHERE user_id = ? AND id <= ? AND state IN ('done', 'stopped')"
            con.execute(sql, (s["user_id"], session_id))


def session_of(con: sqlite3.Connection, user_id: int, session_id: int) -> sqlite3.Row:
    row = con.execute("SELECT * FROM recordings WHERE id = ? AND user_id = ?", (session_id, user_id)).fetchone()
    if row is None:
        raise RecordingError("No such session.")
    return row


def summary(con: sqlite3.Connection, session_id: int) -> dict:
    """For the device and the pages, lengths in s."""
    s = con.execute("SELECT * FROM recordings WHERE id = ?", (session_id,)).fetchone()
    counts: dict[str, int] = {}
    left = everything = 0.0
    for r in con.execute(
        "SELECT i.state, i.result, i.detail, s.length FROM recording_items i LEFT JOIN songs s ON s.key = i.song_key "
        "WHERE i.recording_id = ?",
        (session_id,),
    ):
        other = r["result"] == "rejected" and (r["detail"] or "").startswith(DIFFERENT)
        what = "other" if other else r["result"] or r["state"]
        counts[what] = counts.get(what, 0) + 1
        everything += r["length"] or 0
        if r["state"] != "done":
            left += r["length"] or 0
    total = sum(counts.values())
    n = counts.get
    out = {"id": s["id"], "title": s["title"], "state": s["state"], "reason": s["reason"], "list": s["list_key"]}
    out |= {"created": s["created"], "ended": s["ended"]}
    out |= {"total": total, "done": total - n("queued", 0) - n("recording", 0), "filed": n("filed", 0)}
    out |= {"not_better": n("not_better", 0), "skipped": sum(n(k, 0) for k in (*SKIPS, "found", "other"))}
    out |= {"found": n("found", 0), "lossy_only": n("lossy_only", 0), "wrong_song": n("wrong_song", 0)}
    out |= {"other": n("other", 0), "by_user": n("skipped", 0)}
    out |= {"failed": n("failed", 0) + n("rejected", 0), "minutes_left": round(left / 60)}
    out |= {"seconds_total": round(everything), "seconds_done": round(everything - left)}
    return out | {"recording": current(con, session_id)}


TIME = re.compile(r"(\d+):(\d{2}) / (\d+):(\d{2})")  # a recording device's detail: its position in the song


def clock(device: dict) -> dict | None:
    """From its last "1:12 / 3:45" (sent every 30 s) and the time since. None when it records nothing."""
    m = TIME.search(device.get("detail") or "")
    if device.get("state") != "recording" or not m or not device.get("last_seen"):
        return None
    at, total = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    since = (datetime.now() - datetime.fromisoformat(device["last_seen"])).total_seconds()
    return {"at": round(min(at + max(since, 0), total)), "total": total}


def current(con: sqlite3.Connection, session_id: int) -> dict | None:
    row = con.execute(
        "SELECT s.artist, s.title FROM recording_items i JOIN songs s ON s.key = i.song_key "
        "WHERE i.recording_id = ? AND i.state = 'recording' LIMIT 1",
        (session_id,),
    ).fetchone()
    return dict(row) if row else None


def items(con: sqlite3.Connection, session_id: int) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT i.*, s.artist, s.title FROM recording_items i LEFT JOIN songs s ON s.key = i.song_key "
        "WHERE i.recording_id = ? ORDER BY i.position",
        (session_id,),
    ).fetchall()


def hand_out(con: sqlite3.Connection, recorder_id: int) -> dict | None:
    """Lease the next song of the running session to the device, None when there is nothing to do. Songs that
    got better meanwhile are skipped."""
    s = active(con, recorder_id)
    if s is None:
        return None
    _expire(con, s["id"])
    if s["state"] != "running":
        return None
    while True:
        row = con.execute(
            "SELECT * FROM recording_items WHERE recording_id = ? AND state = 'queued' ORDER BY position LIMIT 1",
            (s["id"],),
        ).fetchone()
        if row is None:
            _end_if_done(con, s["id"])
            return None
        songs = candidates(con, s["user_id"], s["list_key"], bool(s["everyone"]))
        track = next((t for t in songs if t.key == row["song_key"]), None)
        if track is None or track.have not in BELOW[s["below"]]:
            _finish(con, row["id"], *_gone(con, row["song_key"]))
            continue
        until = _now() + timedelta(seconds=track.length + LEASE_SLACK)
        with con:
            sql = "UPDATE recording_items SET state = 'recording', tries = tries + 1, lease_until = ?, uri = ? WHERE id = ?"
            con.execute(sql, (until.timestamp(), track.uri, row["id"]))
        out = track.item() | {"id": row["id"], "lease_until": _iso(until)}
        return out | {
            "upload": f"/api/recorder/items/{row['id']}/file",
            "result": f"/api/recorder/items/{row['id']}/result",
        }


def _gone(con: sqlite3.Connection, key: str) -> tuple[str, str]:
    """(result, detail) for a session's song that is no longer to record."""
    if (held := blocks(con).get(key)) is not None:
        return "not_better", f"Spotify has nothing better: {BEST.get(held['reason'], held['reason'])}"
    row = con.execute(
        "SELECT s.file, s.close_match, f.quality FROM songs s LEFT JOIN files f ON f.path = s.file WHERE s.key = ?",
        (key,),
    ).fetchone()
    if row is not None and _have(row) != "missing":
        return "found", "Echolot found it meanwhile"
    return "failed", "no longer to record: Spotify no longer plays it, or it left your playlists"


def item_of(con: sqlite3.Connection, recorder_id: int, item_id: int) -> sqlite3.Row:
    row = con.execute(
        "SELECT i.*, r.user_id, r.state AS session_state, r.below, r.list_key, r.everyone FROM recording_items i "
        "JOIN recordings r ON r.id = i.recording_id WHERE i.id = ? AND r.recorder_id = ?",
        (item_id, recorder_id),
    ).fetchone()
    if row is None:
        raise RecordingError("No such song in this device's sessions.")
    return row


def open_for(item: sqlite3.Row) -> bool:
    """Handed to it, or let go (LATE) and neither handed out again nor answered since."""
    late = item["detail"] in LATE and (item["state"] == "queued" or item["result"] == "failed")
    return item["state"] == "recording" or late


def fresh(con: sqlite3.Connection, recorder_id: int) -> int:
    """The device (re)started: release what it was recording. Returns how many."""
    sql = (
        "SELECT i.id FROM recording_items i JOIN recordings r ON r.id = i.recording_id "
        "WHERE r.recorder_id = ? AND i.state = 'recording'"
    )
    ids = [r[0] for r in con.execute(sql, (recorder_id,))]
    _release(con, ids, RELEASED)
    return len(ids)


def _release(con: sqlite3.Connection, item_ids: list[int], why: str) -> None:
    """Queue handed out items again, the try not counted."""
    if not item_ids:
        return
    marks = ", ".join("?" * len(item_ids))
    sql = (
        "UPDATE recording_items SET state = 'queued', tries = max(tries - 1, 0), lease_until = NULL, detail = ? "
        f"WHERE id IN ({marks}) AND state = 'recording'"
    )
    with con:
        con.execute(sql, (why, *item_ids))


def answer(
    con: sqlite3.Connection, item: sqlite3.Row, result: str, detail: str = "", tier: str = "", stream: str = ""
) -> None:
    """Record what became of a song handed out. took_over (the user played Spotify or stopped the device) pauses
    the session. Spotify is blocked for the song when its stream is lossy or a recording is no better than the copy."""
    if result in (*UPLOADED, *SKIPS):
        _finish(con, item["id"], result, detail)
        uploaded = tier and (result == "not_better" or (result == "filed" and tier != "lossless"))
        if result == "lossy_only" or uploaded:
            lossy = result == "lossy_only" or stream == "lossy" or tier.startswith("lossy")
            reason = "lossy" if lossy else "same" if result == "not_better" else "recorded"
            block(con, item["song_key"], item["uri"], reason, detail)
    elif result == "took_over":
        # the try counts back only for an item still handed out, a failed one stays ended
        sql = (
            "UPDATE recording_items SET state = 'queued', tries = max(tries - (state = 'recording'), 0), "
            "lease_until = NULL WHERE id = ? AND state IN ('recording', 'queued')"
        )
        with con:
            con.execute(sql, (item["id"],))
        control(con, item["recording_id"], "pause", "took_over")
    elif result in AGAIN:
        _again(con, item["id"], detail)
    else:
        raise RecordingError(f"Unknown result {result!r}.")
    _end_if_done(con, item["recording_id"])


def _again(con: sqlite3.Connection, item_id: int, detail: str) -> None:
    """Failed for good after TRIES, else queued again at the end."""
    row = con.execute("SELECT tries, recording_id FROM recording_items WHERE id = ?", (item_id,)).fetchone()
    if row["tries"] >= TRIES:
        _finish(con, item_id, "failed", detail)
    else:
        last = "SELECT max(position) + 1 FROM recording_items WHERE recording_id = ?"
        end = con.execute(last, (row["recording_id"],)).fetchone()[0]
        with con:
            sql = "UPDATE recording_items SET state = 'queued', lease_until = NULL, detail = ?, position = ?"
            sql += " WHERE id = ?"
            con.execute(sql, (detail[:300], end, item_id))


def _finish(con: sqlite3.Connection, item_id: int, result: str, detail: str) -> None:
    with con:
        con.execute(
            "UPDATE recording_items SET state = 'done', result = ?, detail = ?, lease_until = NULL, finished = ? WHERE id = ?",
            (result, detail[:300], db.now(), item_id),
        )


def _expire(con: sqlite3.Connection, session_id: int) -> None:
    late = con.execute(
        "SELECT id FROM recording_items WHERE recording_id = ? AND state = 'recording' AND lease_until < ?",
        (session_id, _now().timestamp()),
    ).fetchall()
    for r in late:
        _again(con, r["id"], EXPIRED)


def _end_if_done(con: sqlite3.Connection, session_id: int) -> None:
    left = "SELECT 1 FROM recording_items WHERE recording_id = ? AND state != 'done'"
    if not con.execute(left, (session_id,)).fetchone():
        with con:
            con.execute(
                "UPDATE recordings SET state = 'done', reason = '', ended = ? WHERE id = ? AND state IN ('running', 'paused')",
                (db.now(), session_id),
            )


def export(
    con: sqlite3.Connection, user_id: int, user: str, base: str, list_key: str | None, below: str, everyone: bool
) -> dict:
    """A file for a recorder without a connection."""
    if below not in BELOW:
        raise RecordingError("Choose what to record.")
    everyone = everyone and not list_key
    tracks = select(candidates(con, user_id, list_key, everyone), below)
    out = {"echolot": base, "user": user, "title": _title(con, list_key, below, everyone), "below": below}
    return out | {"exported": _iso(_now()), "tracks": [t.item() for t in tracks]}
