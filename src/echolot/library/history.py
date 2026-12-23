"""Metrics over time, for dashboards (the JSON API, Prometheus /metrics, or Grafana reading the database).

The refresh job stores a snapshot of every metric at most once per SNAPSHOT_SECONDS in `snapshots`: one row
per (ts, metric, key), key the label value (a tier, a format, a list, ...; '' for none), ts in UTC
("2026-10-06T14:00:00Z": no hour twice when the clocks go back). Snapshots older than KEEP_HOURLY_DAYS are
thinned to the last of each UTC day. Downloads are a time series already (events).
"""

import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath

from echolot.library.catalog import COUNTED, TIERS

SNAPSHOT_SECONDS = 3600
KEEP_HOURLY_DAYS = 14
ALWAYS = "library_files"  # a metric every snapshot has, one row each
REASONS = ("not_found", "unavailable", "waiting")  # why a song is missing

# metric -> (label name, help); the label name is None for a single value
METRICS: dict[str, tuple[str | None, str]] = {
    "library_files": (None, "Audio files in the library"),
    "library_bytes": (None, "Size of the library in bytes"),
    "library_files_by_quality": ("quality", "Library files per quality tier (a fake FLAC in its source's)"),
    "library_files_fake": (None, "Library FLACs made from lossy files (counted in their source's tier)"),
    "library_files_by_format": ("format", "Library files per file format"),
    "library_bytes_by_format": ("format", "Library bytes per file format"),
    "songs_wanted": ("service", "Songs on the synced lists"),
    "songs_in_library": ("service", "Wanted songs that are in the library"),
    "songs_missing": ("service", "Wanted songs that are not in the library"),
    "songs_missing_by_reason": (
        "reason",
        "Missing songs: unavailable (greyed out, DRM), not_found (searched), waiting (not searched yet)",
    ),
    "songs_not_found_by_tries": ("tries", "Missing songs by searches that did not find them (any reason)"),
    "songs_by_quality": ("quality", "Wanted songs by the quality of their best library copy"),
    "user_songs_wanted": ("user", "A user's songs: on the lists they sync"),
    "user_songs_in_library": ("user", "A user's songs that are in the library"),
    "user_library_files": ("user", "Library files a user's songs have (a file several songs share counts once)"),
    "user_songs_missing": ("user", "A user's songs that are not in the library"),
    "user_songs_by_quality": ("user_quality", "A user's songs by the quality of their best copy ('<user id>:<tier>')"),
    "user_songs_missing_by_reason": ("user_reason", "A user's missing songs by reason ('<user id>:<reason>')"),
    "songs_by_format": ("format", "Wanted songs by the format of their best library copy"),
    "list_songs": ("list", "Songs per list"),
    "list_in_library": ("list", "Songs per list that are in the library"),
    "list_lossless": ("list", "Songs per list with a genuine lossless copy"),
}


def _format(path: str) -> str:
    return PurePosixPath(path).suffix.lstrip(".").lower() or "none"


def _tries(n: int) -> str:
    return "1" if n <= 1 else "2-3" if n <= 3 else "4+"


def collect(con: sqlite3.Connection) -> list[tuple[str, str, float]]:
    """(metric, key, value) for the current state."""
    rows: list[tuple[str, str, float]] = []
    counted = f"SELECT path, size, coalesce(tier, quality), quality FROM files WHERE {COUNTED}"
    files = con.execute(counted).fetchall()
    rows += [("library_files", "", len(files)), ("library_bytes", "", sum(f[1] for f in files))]
    tiers = Counter(f[2] or "unknown" for f in files)
    rows += [("library_files_by_quality", q, tiers.get(q, 0)) for q, _ in TIERS]
    rows += [("library_files_fake", "", sum(f[3] == "fake" for f in files))]
    formats, fbytes = Counter(), Counter()
    for path, size, *_ in files:
        formats[_format(path)] += 1
        fbytes[_format(path)] += size
    rows += [("library_files_by_format", k, v) for k, v in sorted(formats.items())]
    rows += [("library_bytes_by_format", k, v) for k, v in sorted(fbytes.items())]

    songs = con.execute(
        "SELECT s.service, s.file, s.unavailable, coalesce(f.tier, f.quality), a.tries FROM wanted s "
        "LEFT JOIN files f ON f.path = s.file LEFT JOIN attempts a ON a.song_key = s.key"
    ).fetchall()
    wanted, have, reasons, tries, quality, fmt = (Counter() for _ in range(6))
    for service, file, unavailable, q, n in songs:
        wanted[service] += 1
        if file:
            have[service] += 1
            quality[q or "unknown"] += 1
            fmt[_format(file)] += 1
        else:
            reasons["unavailable" if unavailable else "not_found" if n else "waiting"] += 1
            if n:
                tries[_tries(n)] += 1
    for service in sorted(wanted):
        rows += [
            ("songs_wanted", service, wanted[service]),
            ("songs_in_library", service, have[service]),
            ("songs_missing", service, wanted[service] - have[service]),
        ]
    rows += [("songs_missing_by_reason", r, reasons[r]) for r in REASONS]
    rows += [("songs_not_found_by_tries", t, tries[t]) for t in ("1", "2-3", "4+")]
    rows += [("songs_by_quality", q, quality.get(q, 0)) for q, _ in TIERS]
    rows += [("songs_by_format", k, v) for k, v in sorted(fmt.items())]

    rows += _per_user(con)
    for key, total, in_library, lossless in con.execute(
        "SELECT ls.list_key, count(*), count(s.file), sum(f.quality = 'lossless') FROM list_songs ls "
        "JOIN songs s ON s.key = ls.song_key LEFT JOIN files f ON f.path = s.file GROUP BY ls.list_key"
    ):
        rows += [
            ("list_songs", key, total),
            ("list_in_library", key, in_library),
            ("list_lossless", key, lossless or 0),
        ]
    return rows


def _per_user(con: sqlite3.Connection) -> list[tuple[str, str, float]]:
    """Each user's songs (on the lists they follow): wanted, in the library, missing (and why), quality."""
    rows: list[tuple[str, str, float]] = []
    users = [r[0] for r in con.execute("SELECT DISTINCT user_id FROM sources WHERE user_id IS NOT NULL ORDER BY 1")]
    for uid in users:
        songs = con.execute(
            "SELECT s.file, s.unavailable, coalesce(f.tier, f.quality), a.tries FROM songs s LEFT JOIN files f ON f.path = s.file "
            "LEFT JOIN attempts a ON a.song_key = s.key WHERE s.key IN (SELECT ls.song_key FROM list_songs ls "
            "JOIN sources src ON src.key = ls.list_key WHERE src.user_id = ? AND src.enabled)",
            (uid,),
        ).fetchall()
        have = [r for r in songs if r[0]]
        quality = Counter(r[2] or "unknown" for r in have)
        reasons = Counter("unavailable" if r[1] else "not_found" if r[3] else "waiting" for r in songs if not r[0])
        rows += [("user_songs_wanted", f"{uid}", len(songs)), ("user_songs_in_library", f"{uid}", len(have))]
        rows += [("user_library_files", f"{uid}", len({r[0] for r in have}))]
        rows += [("user_songs_missing", f"{uid}", len(songs) - len(have))]
        rows += [("user_songs_by_quality", f"{uid}:{q}", quality.get(q, 0)) for q, _ in TIERS]
        rows += [("user_songs_missing_by_reason", f"{uid}:{r}", reasons[r]) for r in REASONS]
    return rows


def utc(when: datetime | str) -> str:
    """A time as the snapshots store it (UTC); a time or ISO text without a zone is local time."""
    when = datetime.fromisoformat(when) if isinstance(when, str) else when
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def snapshot(con: sqlite3.Connection, now: datetime | None = None, force: bool = False) -> bool:
    """Store a snapshot unless the last is younger than SNAPSHOT_SECONDS (less a minute, so a 5-min refresh
    does not drift to every 65 min). True if one was stored."""
    now = (now or datetime.now()).astimezone(UTC)
    last = _last(con)
    if not force and last and (now - datetime.fromisoformat(last)).total_seconds() < SNAPSHOT_SECONDS - 60:
        return False
    ts, cutoff = utc(now), utc(now - timedelta(days=KEEP_HOURLY_DAYS))
    with con:
        con.executemany(
            "INSERT OR REPLACE INTO snapshots (ts, metric, key, value) VALUES (?, ?, ?, ?)",
            [(ts, m, k, v) for m, k, v in collect(con)],
        )
        old = "SELECT ts FROM snapshots WHERE metric = ? AND ts < ?"  # (every snapshot has this metric)
        kept = f"SELECT max(ts) FROM ({old}) GROUP BY substr(ts, 1, 10)"
        thin = con.execute(f"{old} AND ts NOT IN ({kept})", (ALWAYS, cutoff, ALWAYS, cutoff)).fetchall()
        if thin:
            con.execute(f"DELETE FROM snapshots WHERE ts IN ({', '.join('?' * len(thin))})", [r[0] for r in thin])
    return True


def _last(con: sqlite3.Connection) -> str | None:
    """When the newest snapshot was taken."""
    return con.execute("SELECT max(ts) FROM snapshots WHERE metric = ?", (ALWAYS,)).fetchone()[0]


def totals(con: sqlite3.Connection, metric: str, key: str | None = None) -> list[tuple[str, float]]:
    """(ts, value) of one metric over time, its keys added up (or one key's), oldest first."""
    one = " AND key = ?" if key is not None else ""
    sql = f"SELECT ts, sum(value) FROM snapshots WHERE metric = ?{one} GROUP BY ts ORDER BY ts"
    return [(ts, v) for ts, v in con.execute(sql, (metric, key) if key is not None else (metric,))]


def keyed(con: sqlite3.Connection, metric: str, prefix: str = "") -> list[tuple[str, dict[str, float]]]:
    """(ts, {key: value}) of one metric over time, oldest first; with `prefix`, only its keys, without it
    ("2:" for a user's 'user_songs_by_quality')."""
    sql = "SELECT ts, key, value FROM snapshots WHERE metric = ? AND substr(key, 1, ?) = ? ORDER BY ts"
    out: dict[str, dict[str, float]] = {}
    for ts, key, value in con.execute(sql, (metric, len(prefix), prefix)):
        out.setdefault(ts, {})[key.removeprefix(prefix)] = value
    return list(out.items())


def latest(con: sqlite3.Connection) -> tuple[str | None, dict[str, dict[str, float]]]:
    """The newest snapshot: (ts, {metric: {key: value}})."""
    ts = _last(con)
    out: dict[str, dict[str, float]] = {}
    sql = "SELECT metric, key, value FROM snapshots WHERE ts = ? ORDER BY metric, key"
    for metric, key, value in con.execute(sql, (ts,)):
        out.setdefault(metric, {})[key] = value
    return ts, out


def series(
    con: sqlite3.Connection, metric: str, key: str | None = None, since: str | None = None, until: str | None = None
) -> list[sqlite3.Row]:
    """Rows (ts, key, value) of one metric, oldest first."""
    where, args = ["metric = ?"], [metric]
    for clause, value in (("key = ?", key), ("ts >= ?", since), ("ts <= ?", until)):
        if value is not None:
            where.append(clause)
            args.append(value)
    sql = f"SELECT ts, key, value FROM snapshots WHERE {' AND '.join(where)} ORDER BY ts, key"
    return con.execute(sql, args).fetchall()


def daily_events(con: sqlite3.Connection, days: int = 30) -> list[sqlite3.Row]:
    """Downloads per day, action, source and format (new, upgrade, wrong-song, ...)."""
    since = (datetime.now() - timedelta(days=days)).date().isoformat()
    return con.execute(
        "SELECT substr(ts, 1, 10) AS day, action, coalesce(source, '') AS source, "
        "coalesce(ext, '') AS format, count(*) AS count, coalesce(sum(bytes), 0) AS bytes "
        "FROM events WHERE ts >= ? GROUP BY day, action, source, format ORDER BY day, action",
        (since,),
    ).fetchall()


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def prometheus(con: sqlite3.Connection) -> str:
    """Current values in the Prometheus text format (Prometheus keeps the history)."""
    values: dict[str, dict[str, float]] = {}
    for metric, key, value in collect(con):
        values.setdefault(metric, {})[key] = value
    lines = []
    for metric, (label, help_text) in METRICS.items():
        name = f"echolot_{metric}"
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge"]
        for key, value in values.get(metric, {}).items():
            labels = f'{{{label}="{_escape(key)}"}}' if label else ""
            lines.append(f"{name}{labels} {value:g}")
    lines += [
        "# HELP echolot_events_total Library events since the start (new, upgrade, wrong-song, ...)",
        "# TYPE echolot_events_total counter",
    ]
    sql = "SELECT action, coalesce(source, ''), count(*) FROM events GROUP BY action, source ORDER BY 1, 2"
    for action, source, n in con.execute(sql):
        lines.append(f'echolot_events_total{{action="{_escape(action)}",source="{_escape(source)}"}} {n}')
    refreshed = con.execute("SELECT finished FROM jobs WHERE name = 'library'").fetchone()
    if refreshed and refreshed[0]:
        lines += [
            "# HELP echolot_refresh_timestamp_seconds Last library scan",
            "# TYPE echolot_refresh_timestamp_seconds gauge",
            f"echolot_refresh_timestamp_seconds {datetime.fromisoformat(refreshed[0]).timestamp():.0f}",
        ]
    return "\n".join(lines) + "\n"
