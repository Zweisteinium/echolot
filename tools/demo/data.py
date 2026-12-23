"""The demo's data: a made-up Echolot library (users rick, sam and jo, a dozen lists, some five thousand songs,
six weeks of history) for the README video. Built from scratch with a fixed seed; times are relative to now, so
it is built right before recording (make.py does that).

    uv run python tools/demo/data.py <work dir> [--fast]

writes <work dir>/data/echolot.db, <work dir>/music (only the files a scene plays or checks exist; the rest are
rows) and <work dir>/upload (the files the upload scene drops). --fast: no audio files and a snapshot every 6
hours (the test). Rows are written by column name, and a column the schema no longer has is left out with a note
(write), so a schema change seldom needs a change here. The history is not made up: the state is replayed in the
order songs and files came in, and Echolot's own snapshot code (history.collect) counts each hour. What the
scenes rely on is checked at the end (contract)."""

import base64
import datetime as dt
import itertools
import json
import math
import random
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from pools import (
    CLASSICAL,
    EXT,
    EXTRA_HITS,
    FEATS,
    HITS,
    NCS,
    POP_ARTISTS,
    POP_TITLES,
    STORY_HITS,
    SUFFIXES,
    TECHNO,
    TECHNO_ARTISTS,
    TECHNO_SUFFIX,
    TRANCE,
    TRANCE_ARTISTS,
    TRANCE_SUFFIX,
    UPLOADS,
    WORDS_A,
    WORDS_B,
)

from echolot import db
from echolot.jobs.availability import GREYED_OUT
from echolot.jobs.soundcloud import NOT_ON_SOUNDCLOUD
from echolot.library import history, identity
from echolot.library.rules import clean_name

R = random.Random(20261006)
DEMO = Path(sys.argv[1])
FAST = "--fast" in sys.argv[2:]
DATA, MUSIC = DEMO / "data", DEMO / "music"
DBP = DATA / "echolot.db"
for p in DATA.glob("echolot.db*"):
    p.unlink()
db.init(DBP)
con = db.connect(DBP)
con.execute("PRAGMA foreign_keys = OFF")
COLUMNS: dict[str, list[str]] = {}
LEFT_OUT: set[tuple[str, str]] = set()


def write(table: str, row: dict, verb: str = "INSERT") -> int:
    """One row by column name; a column the table no longer has is left out (noted once)."""
    cols = COLUMNS.setdefault(table, [r[1] for r in con.execute(f"PRAGMA table_info({table})")])
    for gone in row.keys() - set(cols):
        if (table, gone) not in LEFT_OUT:
            LEFT_OUT.add((table, gone))
            print(f"note: {table}.{gone} is not in the schema any more, left out", file=sys.stderr)
    keys = [k for k in row if k in cols]
    sql = f"{verb} INTO {table} ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})"
    return con.execute(sql, [row[k] for k in keys]).lastrowid or 0


NOW = dt.datetime.now().replace(microsecond=0)
TODAY = NOW.date().isoformat()
DAYS = 42  # of history: an established library, its first snapshot six weeks ago
START = NOW - dt.timedelta(days=DAYS, hours=5)


def ago(minutes: float) -> str:
    return (NOW - dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")


def unix_ago(minutes: float) -> int:
    return int((NOW - dt.timedelta(minutes=minutes)).timestamp())


def day(d: float) -> dt.datetime:  # d days after the midnight before the first snapshot (.75: at 18:00)
    return START.replace(hour=0, minute=0, second=0) + dt.timedelta(days=d)


def before() -> dt.datetime:  # some time before the history: the library it starts with
    return START - dt.timedelta(days=R.uniform(1, 400))


# How rick's lists grew: most songs were on them before the history (an established library); since then a list
# made or followed came whole, others grew in bursts (a batch added at once) and by a trickle of likes. Each
# song's file followed within hours, some at the night's sweep, a few days later (fetched).
NEW_LISTS = {  # list -> (day it came, minutes its songs came over)
    "spotify:playlist:demo4": (8.9, 25),  # Trance Classics
    "spotify:playlist:demo5": (19.75, 55),  # Gym
    "spotify:playlist:demo6": (24.6, 30),  # Chill
    "soundcloud:djsets/sets/trance": (16.4, 0),  # Trance Sets, followed
    "youtube:PLdemo1": (38.62, 0),  # Open Classics, followed
}
BURSTS = [  # (day, list, songs, over minutes)
    (3.8, "spotify:playlist:demo3", 45, 40),
    (13.85, "spotify:likes:1", 130, 150),  # an evening of likes
    (27.83, "spotify:playlist:demo1", 70, 25),
    (33.8, "soundcloud:rick/likes", 240, 10),  # synced again after the SoundCloud login had expired
]
TRICKLE = {"spotify:likes:1": 2.5, "soundcloud:rick/likes": 1.5, "spotify:playlist:demo1": 0.25}  # songs a day
QUIET = 10 * 60  # minutes: the last ones are the story's (the first screen of Activity), no made-up arrivals


# ------------------------------------------------------------------ users, lists, sources
users = [
    (1, "rick", "2026-09-23T18:02:11", ago(3), 0, "nd-1", 1, "", "mine", 0, "rick"),
    (2, "sam", "2026-09-25T20:14:40", ago(60 * 26), 0, "nd-2", 0, "review", "mine", 0, ""),
    (3, "jo", "2026-09-29T09:31:05", ago(60 * 75), 0, "nd-3", 0, "", "mine", 0, ""),
]
USER_COLS = [
    "id",
    "name",
    "created",
    "last_login",
    "admin",
    "navidrome_id",
    "navidrome_admin",
    "permissions",
    "view",
    "disabled",
    "soundcloud_user",
]
for u in users:
    write("users", dict(zip(USER_COLS, u, strict=True)))

LISTS = [  # key, service, title, url, creator
    ("spotify:likes:1", "spotify", "Liked Songs", "https://open.spotify.com/collection/tracks", "rick"),
    ("spotify:playlist:demo1", "spotify", "NCS Releases", "https://open.spotify.com/playlist/demo1", "rick"),
    ("spotify:playlist:demo2", "spotify", "Fun", "https://open.spotify.com/playlist/demo2", "rick"),
    ("spotify:playlist:demo3", "spotify", "Techno", "https://open.spotify.com/playlist/demo3", "rick"),
    ("spotify:playlist:demo4", "spotify", "Trance Classics", "https://open.spotify.com/playlist/demo4", "rick"),
    ("spotify:playlist:demo5", "spotify", "Gym", "https://open.spotify.com/playlist/demo5", "rick"),
    ("spotify:playlist:demo6", "spotify", "Chill", "https://open.spotify.com/playlist/demo6", "rick"),
    ("soundcloud:rick/likes", "soundcloud", "Likes", "https://soundcloud.com/rick/likes", "rick"),
    (
        "soundcloud:djsets/sets/trance",
        "soundcloud",
        "Trance Sets",
        "https://soundcloud.com/djsets/sets/trance",
        "djsets",
    ),
    ("youtube:PLdemo1", "youtube", "Open Classics", "https://www.youtube.com/playlist?list=PLdemo1", "Kimiko Ishizaka"),
    ("spotify:likes:2", "spotify", "Liked Songs", "https://open.spotify.com/collection/tracks", "sam"),
    ("youtube:PLdemo2", "youtube", "Workout Mix", "https://www.youtube.com/playlist?list=PLdemo2", "jo"),
]
COVERS = [("#1f6bcf", "#0b2a5b"), ("#1a8f9c", "#06343f"), ("#7a5af0", "#2a1763"), ("#e0517a", "#5a1030")]
COVERS += [("#f08a3c", "#6b2408"), ("#2fa36b", "#0b3d26")]


def cover(title: str) -> str:
    """A list's cover, drawn (a data URI: the demo loads nothing from elsewhere): a gradient by its title, an echo's
    rings and the title, clear of the Library's source mark in the corner below it."""
    top, bottom = COVERS[zlib.crc32(title.encode()) % len(COVERS)]
    ring = "<circle cx='250' cy='50' r='{}' fill='none' stroke='#fff' stroke-opacity='.18' stroke-width='3'/>"
    shade = f"<stop stop-color='{top}'/><stop offset='1' stop-color='{bottom}'/>"
    size = min(34, int(250 / (0.6 * max(len(title), 1))))  # (a long title smaller: it fits the 256 px)
    font = f"font-family='system-ui, sans-serif' font-size='{size}' font-weight='700'"
    parts = [f"<defs><linearGradient id='g' x2='1' y2='1'>{shade}</linearGradient></defs>"]
    parts += ["<rect width='300' height='300' fill='url(#g)'/>", *(ring.format(r) for r in (28, 58, 88))]
    parts += [f"<text x='22' y='236' fill='#fff' {font}>{title.replace('&', '&amp;')}</text>"]
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 300 300'>{''.join(parts)}</svg>"
    return "data:image/svg+xml," + urllib.parse.quote(svg)


for pos, (key, service, title, url, creator) in enumerate(LISTS):
    spotify = "demo" if service == "spotify" else None
    con.execute(
        "INSERT INTO lists (key, service, title, url, position, playlist, fetched, snapshot, fetched_at, creator, "
        "cover_url) VALUES (?, ?, ?, ?, ?, 1, 1, ?, ?, ?, ?)",
        (key, service, title, url, pos, spotify, ago(R.randint(5, 50)), creator, cover(title)),
    )
FOLLOWS = {
    1: [k for k, *_ in LISTS[:10]],
    2: ["spotify:likes:2", "spotify:playlist:demo2", "spotify:playlist:demo6"],
    3: ["spotify:playlist:demo1", "soundcloud:djsets/sets/trance", "youtube:PLdemo2"],
}
URLS = {k: u for k, _, _, u, _ in LISTS}
for uid, keys in FOLLOWS.items():
    for pos, key in enumerate(keys):
        added = users[uid - 1][2]  # a list that came since: rick's when it came, the others' a day or two later
        if key in NEW_LISTS:
            added = day(NEW_LISTS[key][0] + (0 if uid == 1 else 1.4)).isoformat(timespec="seconds")
        likes = int(key.startswith("spotify:likes") or key.endswith("/likes"))
        con.execute(
            "INSERT INTO sources (user_id, key, service, likes, url, title, playlist, enabled, position, added) "
            "VALUES (?, ?, ?, ?, ?, NULL, 1, 1, ?, ?)",
            (uid, key, key.split(":")[0], likes, URLS[key], pos, added),
        )

# ------------------------------------------------------------------ songs and files
songs: dict[str, dict] = {}
files: dict[str, dict] = {}
by_name: dict[tuple, str] = {}  # (service, artist, title) -> key
counter = {"spotify": 0, "soundcloud": 0, "youtube": 0}
list_songs: dict[str, list[str]] = {k: [] for k, *_ in LISTS}

QUAL_W = {  # tier weights per service (the library ends near 89 % FLAC, as a real one)
    "spotify": [("lossless", 92.5), ("fake", 1.2), ("lossy-high", 4.1), ("lossy-mid", 1.4), ("lossy-low", 0.8)],
    "soundcloud": [("lossless", 80), ("fake", 1.2), ("lossy-high", 11), ("lossy-mid", 4.5), ("lossy-low", 3.3)],
    "youtube": [("lossless", 72), ("fake", 1), ("lossy-high", 8), ("lossy-mid", 15), ("lossy-low", 4)],
}


def pick_tier(service: str) -> str:
    tiers, weights = zip(*QUAL_W[service], strict=True)
    return R.choices(tiers, weights)[0]


def fmt_for(tier: str, service: str) -> tuple[str, int]:
    if tier in ("lossless", "fake"):
        return "flac", R.randint(600, 940)
    if tier == "lossy-high":
        return R.choice([("mp3", 320), ("mp3", 320), ("m4a", 256), ("opus", 256)])
    if tier == "lossy-mid":
        return R.choice([("mp3", 192), ("opus", 160), ("mp3", 224), ("m4a", 160)])
    return R.choice([("mp3", 128), ("opus", 128), ("mp3", 128), ("opus", 96), ("mp3", 132)])


def make_file(
    artist: str,
    title: str,
    seconds: float,
    tier: str,
    ext: str | None = None,
    kbps: int | None = None,
    service: str = "spotify",
    path: str | None = None,
) -> str:
    e, k = fmt_for(tier, service)
    ext, kbps = ext or e, kbps or k
    folder = clean_name(artist)
    path = path or f"{folder}/{folder} - {clean_name(title)}.{ext}"
    if path in files:
        return path
    dur = max(seconds + R.uniform(-0.6, 0.6), 1)
    size = int(kbps * 1000 / 8 * dur) + R.randint(20_000, 900_000)
    files[path] = {"path": path, "size": size, "mtime": 0, "duration": round(dur, 3), "kbps": kbps, "quality": tier}
    return path


def add_song(
    service: str,
    artist: str,
    title: str,
    seconds: float,
    extra=(),
    tier: str | None = "auto",
    url: str | None = None,
    file: str | None = None,
    **more,
) -> str:
    name = (service, artist.lower(), title.lower())
    if name in by_name:
        return by_name[name]
    counter[service] += 1
    key = f"{service}:demo{counter[service]}"
    if service == "soundcloud" and not url:
        slug = clean_name(title).lower().replace(" ", "-")
        url = f"https://soundcloud.com/{clean_name(artist).lower().replace(' ', '')}/{slug}"
    if service == "youtube" and not url:
        url = f"https://www.youtube.com/watch?v=demo{counter[service]:05d}"
    s = {
        "key": key,
        "service": service,
        "artist": artist,
        "title": title,
        "length": float(seconds),
        "artists": json.dumps([artist, *extra]) if service == "spotify" else None,
        "url": url,
        "file": None,
        "unavailable": None,
        "link": None,
        "close_match": 0,
        "archived": 0,
    }
    if service == "soundcloud":
        s["archived"] = 1
    if file:
        s["file"] = file
    elif tier is not None:
        t = pick_tier(service) if tier == "auto" else tier
        s["file"] = make_file(artist, title, seconds, t, service=service, **more)
    if service == "soundcloud" and s["file"]:
        s["stem"] = s["file"].rsplit(".", 1)[0]
    songs[key] = s
    by_name[name] = key
    return key


used_names: set[tuple] = set()


def filler(kind: str) -> tuple[str, str, int, list]:
    while True:
        if kind == "pop":
            a, t = R.choice(POP_ARTISTS), R.choice(POP_TITLES)
            suf = R.choice(SUFFIXES).format(f=R.choice(FEATS))
            n, extra = R.randint(165, 275), []
        elif kind == "trance":
            a, t = R.choice(TRANCE_ARTISTS), f"{R.choice(WORDS_A)} {R.choice(WORDS_B)}"
            suf, n, extra = R.choice(TRANCE_SUFFIX), R.randint(300, 520), []
        elif kind == "techno":
            a, t = R.choice(TECHNO_ARTISTS), R.choice([f"{R.choice(WORDS_A)} {R.choice(WORDS_B)}", R.choice(WORDS_B)])
            suf, n, extra = R.choice(TECHNO_SUFFIX), R.randint(320, 480), []
        else:  # chill / night
            a, t = R.choice(POP_ARTISTS + TECHNO_ARTISTS[:20]), f"{R.choice(WORDS_A)} {R.choice(WORDS_B)}"
            suf, n, extra = "", R.randint(200, 360), []
        title = t + suf
        if (a, title) not in used_names:
            used_names.add((a, title))
            return a, title, n, extra


def put(list_key: str, key: str) -> None:
    if key not in list_songs[list_key]:
        list_songs[list_key].append(key)


# ---- the songs that show: NCS Releases on top (the list scene), every quality in the first rows
NCS_TIERS = {
    2: ("lossy-high", "mp3", 320),
    5: ("lossy-mid", "mp3", 192),
    9: ("fake", "flac", 912),
    11: ("lossy-low", "mp3", 128),
    14: ("lossy-high", "m4a", 256),
    21: ("lossy-low", "opus", 128),
    27: ("lossy-high", "mp3", 320),
    33: ("fake", "flac", 870),
}
for i, (a, t, n) in enumerate(NCS):
    tier, ext, kbps = NCS_TIERS.get(i, ("lossless", None, None))
    put("spotify:playlist:demo1", add_song("spotify", a, t, n, tier=tier, ext=ext, kbps=kbps))
for a, t, n, extra in TRANCE:
    put("spotify:playlist:demo4", add_song("spotify", a, t, n, extra))

# ---- missing songs (Spotify), and the review items
MISSING = {}  # name -> key


def missing_song(list_keys, artist, title, seconds, extra=(), service="spotify", **kw):
    key = add_song(service, artist, title, seconds, extra, tier=None, **kw)
    MISSING[f"{artist} - {title}"] = key
    for lk, pos in list_keys:
        lst = list_songs[lk]
        if key not in lst:
            lst.insert(min(pos, len(lst)), key) if pos is not None else lst.append(key)
    return key


hits_rows = [*STORY_HITS, *HITS, *EXTRA_HITS]
R.shuffle(hits_rows)
hits_rows.insert(0, hits_rows.pop(next(i for i, h in enumerate(hits_rows) if h[0] == "Rick Astley")))  # (on top)
MISSING_HITS = {
    ("Scatman John", "Scatman (Ski-Ba-Bop-Ba-Dop-Bop)"),
    ("Eduard Khil", "Trololo"),
    ("Las Ketchup", "Asereje"),
    ("Ylvis", "The Fox (What Does the Fox Say?)"),
    ("Los Del Rio", "Macarena - Bayside Boys Remix"),
    ("Rednex", "Cotton Eye Joe"),
    ("Baha Men", "Who Let the Dogs Out"),
}
FEAT: dict[str, list[str]] = {}
special_tiers = {
    ("Rick Astley", "Never Gonna Give You Up"): ("lossless", "flac", 1012),
    ("a-ha", "Take On Me"): ("lossless", "flac", 987),
    ("Gala", "Freed From Desire - Radio Edit"): ("lossy-high", "mp3", 320),
    ("Lipps Inc.", "Funkytown"): ("lossy-mid", "mp3", 192),
    ("Crazy Frog", "Axel F - Radio Edit"): ("lossy-high", "mp3", 320),
    ("Lou Bega", "Mambo No. 5 - Radio Version"): ("lossless", "flac", 1004),
}
for a, t, n in hits_rows:
    if (a, t) in MISSING_HITS:
        continue
    if a == "Haddaway" and t.startswith("What Is Love"):
        continue  # a close match, below
    if a == "Captain Jack" and t.startswith("Captain Jack"):
        continue
    tier, ext, kbps = special_tiers.get((a, t), ("auto", None, None))
    key = add_song("spotify", a, t, n, FEAT.get(f"{a} - {t}", []), tier=tier, ext=ext, kbps=kbps)
    put("spotify:playlist:demo2", key)

# the close matches: another version taken in review
for a, t, n, other, other_n in [
    ("Haddaway", "What Is Love", 227, "What Is Love (Extended Mix)", 352),
    ("Captain Jack", "Captain Jack", 255, "Captain Jack (Extended Mix)", 390),
]:
    path = make_file(a, other, other_n, "lossless", "flac", R.randint(900, 1100))
    key = add_song("spotify", a, t, n, [], file=path)
    songs[key]["close_match"] = 1
    songs[key]["link"] = json.dumps([a, other, other_n])
    put("spotify:playlist:demo2", key)

# Hits songs that are missing, placed in the list order
for a, t, n in hits_rows:
    if (a, t) in MISSING_HITS:
        pos = next((i for i, h in enumerate(hits_rows) if (h[0], h[1]) == (a, t)), None)
        missing_song([("spotify:playlist:demo2", pos)], a, t, n, FEAT.get(f"{a} - {t}", []))

# the Fun list padded with invented songs below the real ones, so it mirrors no real list (audit.py)
while len(list_songs["spotify:playlist:demo2"]) < 150:
    a, t, n, extra = filler("pop")
    put("spotify:playlist:demo2", add_song("spotify", a, t, n, extra))

# Techno: real ones, a few missing
for a, t, n, extra in TECHNO:
    put("spotify:playlist:demo3", add_song("spotify", a, t, n, extra))
for a, t, n, extra, pos in [
    ("Adam Beyer", "Your Mind", 398, ["Bart Skils"], 7),
    ("Boris Brejcha", "Gravity", 389, [], 12),
    ("Charlotte de Witte", "Sgadi Li Mi", 346, [], 3),
    ("Kölsch", "Grey", 401, [], 18),
    ("Paul Kalkbrenner", "Sky and Sand", 245, ["Fritz Kalkbrenner"], 22),
    ("Stephan Bodzin", "Powers of Ten", 412, [], 9),
]:
    missing_song([("spotify:playlist:demo3", pos)], a, t, n, extra)

# Open Classics (YouTube) and the two NCS review songs (Spotify, in Liked Songs)
for a, t, n in CLASSICAL:
    put("youtube:PLdemo1", add_song("youtube", a, t, n))
FADE = add_song("spotify", "Alan Walker", "Fade", 264, tier=None)
songs[FADE]["file"] = "Alan Walker/Alan Walker - Fade.flac"
files[songs[FADE]["file"]] = {
    "path": songs[FADE]["file"],
    "size": 29_388_211,
    "mtime": unix_ago(4),
    "duration": 263.2,
    "kbps": 893,
    "quality": "lossless",
}
JANJI = missing_song([], "Janji", "Heroes Tonight (feat. Johnning)", 208, ["Johnning"])

# SoundCloud likes: the shown ones
FISHER = missing_song([("soundcloud:rick/likes", 14)], "Fisher", "Losing It", 251, service="soundcloud")
songs[FISHER]["unavailable"] = NOT_ON_SOUNDCLOUD
songs[FISHER]["url"] = "https://soundcloud.com/fishermusic/losing-it"
PURPLE = add_song("soundcloud", "Boris Brejcha", "Purple Noise", 439, tier="lossy-low", ext="opus", kbps=128)
LENS = add_song("soundcloud", "Amelie Lens", "In My Mind", 281, tier=None)
songs[LENS]["file"] = make_file("Amelie Lens", "In My Mind", 281, "lossy-high", "m4a", 256)
songs[LENS]["stem"] = songs[LENS]["file"].rsplit(".", 1)[0]
BLUE_SC = add_song("soundcloud", "Eiffel 65", "Blue (Da Ba Dee) (Radio Edit)", 272, tier=None)
blue_sp = by_name[("spotify", "eiffel 65", "blue (da ba dee)")]
songs[BLUE_SC]["file"] = songs[blue_sp]["file"]
songs[BLUE_SC]["link"] = json.dumps(["Eiffel 65", "Blue (Da Ba Dee)", 272])
AMELIE_HYP = missing_song([("spotify:playlist:demo3", None)], "Amelie Lens", "Hypnotized", 382)

# ---- Liked Songs: newest first; the review and missing songs among them
liked = list_songs["spotify:likes:1"]
pool_spotify = [k for k in songs if k.startswith("spotify:") and songs[k]["file"] and k != FADE]
liked += [FADE]
while len(liked) < 2500:
    r = R.random()
    if r < 0.18:
        k = R.choice(pool_spotify)  # also on a playlist
    else:
        kind = R.choices(["pop", "trance", "techno", "chill"], [55, 15, 18, 12])[0]
        a, t, n, extra = filler(kind)
        k = add_song("spotify", a, t, n, extra)
    if k not in liked:
        liked.append(k)


def insert(lst, pos, key):
    if key in lst:
        lst.remove(key)
    lst.insert(pos, key)


insert(liked, 1, by_name[("spotify", "rick astley", "never gonna give you up")])
insert(liked, 211, JANJI)
for name in (
    "Scatman John - Scatman (Ski-Ba-Bop-Ba-Dop-Bop)",
    "Eduard Khil - Trololo",
    "Baha Men - Who Let the Dogs Out",
    "Boris Brejcha - Gravity",
):
    insert(liked, R.randint(300, 2300), MISSING[name])

# NCS Releases fillers, Techno fillers, playlists
for _ in range(312 - len(list_songs["spotify:playlist:demo1"])):
    a, t, n, extra = filler("pop")
    put("spotify:playlist:demo1", add_song("spotify", a, t, n, extra))
for _ in range(124 - len(list_songs["spotify:playlist:demo3"])):
    a, t, n, extra = filler("techno")
    put("spotify:playlist:demo3", add_song("spotify", a, t, n, extra))
for lk, size, kinds in [
    ("spotify:playlist:demo4", 120, ["trance"]),
    ("spotify:playlist:demo5", 82, ["pop", "techno"]),
    ("spotify:playlist:demo6", 96, ["chill", "pop"]),
]:
    while len(list_songs[lk]) < size:
        if R.random() < 0.3:
            k = R.choice([x for x in liked if songs[x]["file"]])
        else:
            a, t, n, extra = filler(R.choice(kinds))
            k = add_song("spotify", a, t, n, extra)
        put(lk, k)

# SoundCloud likes: some the same recordings as Spotify songs (one file), the rest their own
sc = list_songs["soundcloud:rick/likes"]
for k in (PURPLE, LENS, BLUE_SC):
    insert(sc, R.randint(0, 12), k)
spotify_with_files = [k for k in liked if songs[k]["file"]]
while len(sc) < 1400:
    if R.random() < 0.16:
        src = songs[R.choice(spotify_with_files)]
        k = add_song("soundcloud", src["artist"], src["title"], src["length"], file=src["file"])
    else:
        kind = R.choices(["techno", "trance", "pop", "chill"], [45, 20, 20, 15])[0]
        a, t, n, _ = filler(kind)
        k = add_song("soundcloud", a, t, n)
    if k not in sc:
        sc.append(k)
insert(sc, 14, FISHER)

# Trance Sets: long DJ sets, lossy
for _ in range(38):
    a = R.choice(TRANCE_ARTISTS)
    t = (
        f"{R.choice(['Live at', 'Recorded at', 'Sunrise Set at', 'Closing Set at'])} "
        f"{R.choice(['the Harbour Stage', 'the Old Mill', 'Club Meridian', 'the Lighthouse', 'Open Air Nord'])} "
        f"{R.choice(range(2012, 2026))}"
    )
    n = R.randint(3000, 5400)
    t1 = R.choices(["lossy-high", "lossy-mid", "lossy-low", "lossless"], [45, 25, 20, 10])[0]
    put("soundcloud:djsets/sets/trance", add_song("soundcloud", a, t, n, tier=t1))


# sam's likes (a third shared with rick's) and jo's workout mix
while len(list_songs["spotify:likes:2"]) < 300:
    if R.random() < 0.3:
        k = R.choice(liked)
    else:
        a, t, n, extra = filler(R.choice(["pop", "chill"]))
        k = add_song("spotify", a, t, n, extra)
    put("spotify:likes:2", k)
for extra_song in [("Rick Astley", "Together Forever", 183)]:
    put("spotify:likes:2", add_song("spotify", *extra_song))
while len(list_songs["youtube:PLdemo2"]) < 90:
    a, t, n, _ = filler(R.choice(["pop", "techno"]))
    put("youtube:PLdemo2", add_song("youtube", a, t, n))

# songs that left every list (their files stay)
for _ in range(40):
    a, t, n, extra = filler(R.choice(["pop", "techno", "trance", "chill"]))
    add_song("spotify", a, t, n, extra)

# fake FLACs: the spectrum check's verdicts
for f in files.values():
    if f["quality"] == "fake":
        write(
            "lossy_sourced",
            {
                "stem": f["path"].rsplit(".", 1)[0],
                "source": R.choice(["~128 kbps", "~192 kbps", "~320 kbps"]),
                "detected": ago(R.randint(600, 18000)),
            },
        )

# ------------------------------------------------------------------ write songs, files, lists
for s in songs.values():
    con.execute(
        "INSERT INTO songs (key, service, artist, title, length, unavailable, stem, file, artists, link, close_match, "
        "url, archived) VALUES (:key, :service, :artist, :title, :length, :unavailable, :stem, :file, :artists, "
        ":link, :close_match, :url, :archived)",
        {"stem": None, **s},
    )


def artwork(artist: str, title: str) -> str:
    """A song's release cover, drawn like a list's (cover) but without words: the artist's colours, and rings and a
    disc placed by the title, so Home's tiles and the rows show covers as they do with real releases. Small (some 600
    bytes), as a long playlist's rows carry one each."""
    top, bottom = COVERS[zlib.crc32(artist.encode()) % len(COVERS)]
    seed = zlib.crc32(title.encode())
    x, y, r = 60 + seed % 180, 60 + (seed >> 8) % 180, 40 + (seed >> 16) % 60
    rings = "".join(f"<circle cx='{x}' cy='{y}' r='{r + n * 34}'/>" for n in range(3))
    parts = [f"<linearGradient id='g' x1='1' x2='0' y2='1'><stop stop-color='{top}'/><stop offset='1' "]
    parts += [f"stop-color='{bottom}'/></linearGradient><rect width='300' height='300' fill='url(#g)'/>"]
    parts += [f"<g fill='none' stroke='#fff' stroke-opacity='.2' stroke-width='3'>{rings}</g>"]
    parts += [f"<circle cx='{x}' cy='{y}' r='{r // 2}' fill='#fff' fill-opacity='.85'/>"]
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 300 300'>{''.join(parts)}</svg>"
    return "data:image/svg+xml," + urllib.parse.quote(svg, safe="/:='.()")


for s in songs.values():  # each song with a file on a single of its own, as library/covers finds them
    if s["file"]:
        release = {"song_key": s["key"], "album_id": f"demo:{s['key']}", "album": s["title"], "track": 1, "tracks": 1}
        release |= {"image": artwork(s["artist"], s["title"]), "how": "isrc", "checked": TODAY, "listed": "same"}
        write("song_releases", release)


def came(lk: str, n: int) -> list[dt.datetime]:
    """When a list's n songs came onto it, newest first: a new list's all at once, the others' by their bursts
    and trickle (by day, not in the story's last hours), the rest before the history."""
    if lk in NEW_LISTS:
        d, spread = NEW_LISTS[lk]
        return sorted((day(d) + dt.timedelta(minutes=R.uniform(0, spread)) for _ in range(n)), reverse=True)
    times = []
    for d, key, count, spread in BURSTS:
        times += [day(d) + dt.timedelta(minutes=R.uniform(0, spread)) for _ in range(count if key == lk else 0)]
    for _ in range(round(TRICKLE.get(lk, 0) * DAYS)):
        when = day(R.uniform(0, DAYS + 1)).replace(hour=R.randint(9, 23), minute=R.randint(0, 59))
        if START < when < NOW - dt.timedelta(minutes=QUIET):
            times.append(when)
    times = sorted(times, reverse=True)[:n]
    return times + sorted((before() for _ in range(n - len(times))), reverse=True)


SEEN: dict[tuple[str, str], dt.datetime] = {}  # when each list song came onto its list (the history replays it)
for lk, keys in list_songs.items():
    newest = keys if lk.startswith("spotify:likes") or lk.endswith("/likes") else keys[::-1]
    SEEN |= {(lk, k): when for k, when in zip(newest, came(lk, len(keys)), strict=True)}
SEEN[("spotify:likes:1", FADE)] = NOW - dt.timedelta(minutes=50)  # liked, found 4 min ago, waits in Review
for k in (AMELIE_HYP, MISSING["Adam Beyer - Your Mind"]):  # added a few hours ago (Changes)
    SEEN[("spotify:playlist:demo3", k)] = NOW - dt.timedelta(minutes=R.randint(150, 400))
ADDED = {pair: when.isoformat(timespec="seconds") for pair, when in SEEN.items()}
for lk, keys in list_songs.items():
    for pos, k in enumerate(keys):
        added = ADDED[(lk, k)]
        write("list_songs", {"list_key": lk, "position": pos, "song_key": k, "added": added})
        write(
            "list_history",
            {"list_key": lk, "song_key": k, "first_seen": added[:10], "last_seen": TODAY},
            "INSERT OR IGNORE",
        )
# a few that left their lists
for k in R.sample([k for k in songs if not any(k in v for v in list_songs.values())], 20):
    write(
        "list_history",
        {
            "list_key": "spotify:likes:1",
            "song_key": k,
            "first_seen": (START - dt.timedelta(days=3)).date().isoformat(),
            "last_seen": (START + dt.timedelta(days=R.randint(1, 12))).date().isoformat(),
        },
    )

# ------------------------------------------------------------------ attempts (Missing page)
M = MISSING
GREY = [
    "Scatman John - Scatman (Ski-Ba-Bop-Ba-Dop-Bop)",
    "Eduard Khil - Trololo",
    "Paul Kalkbrenner - Sky and Sand",
    "Baha Men - Who Let the Dogs Out",
]
for name in GREY:
    con.execute("UPDATE songs SET unavailable = ? WHERE key = ?", (GREYED_OUT, M[name]))


def attempt(name, tries, last_min, result=None, fallback=None, fallback_min=None):
    write(
        "attempts",
        {
            "song_key": M[name],
            "tries": tries,
            "last_try": unix_ago(last_min) if tries else None,
            "last_fallback": unix_ago(fallback_min) if fallback_min else None,
            "result": json.dumps(result) if result else None,
            "fallback_result": json.dumps(fallback) if fallback else None,
        },
    )


def rep(stage, results, fits, rejected, tried=()):
    return {"stage": stage, "results": results, "fits": fits, "rejected": rejected, "tried": [list(t) for t in tried]}


attempt("Adam Beyer - Your Mind", 1, 138, rep(0, 3, 0, {"another length": 2, "artist missing": 1}))
attempt(
    "Scatman John - Scatman (Ski-Ba-Bop-Ba-Dop-Bop)",
    13,
    60 * 24 * 4.2,
    rep(2, 2, 0, {"another length": 2}),
    {
        "youtube": {"results": 11, "fits": 0, "rejected": {"another length": 7, "lacks the version": 4}, "tried": []},
        "soundcloud": {"results": 6, "fits": 0, "rejected": {"another length": 4, "another song": 2}, "tried": []},
    },
    60 * 24 * 4.1,
)
attempt(
    "Boris Brejcha - Gravity",
    3,
    60 * 19,
    rep(1, 7, 1, {"another length": 4, "lacks the version": 2}, [("Boris Brejcha - Gravity.flac", "mismatch", "")]),
    {
        "youtube": {
            "results": 14,
            "fits": 2,
            "rejected": {"another length": 6, "another song": 4, "lacks the version": 2},
            "tried": [
                [
                    "Boris Brejcha - Gravity (Live at Cercle)",
                    "wrong-song",
                    "file name 'Boris Brejcha - Gravity (Live at Cercle)' names another version than 'Gravity'",
                ],
                ["Boris Brejcha - Gravity [Fckng Serious]", "mismatch", ""],
            ],
        },
        "soundcloud": {
            "results": 5,
            "fits": 0,
            "rejected": {"another length": 3, "rejected before": 1, "another song": 1},
            "tried": [],
        },
    },
    60 * 18.5,
)
attempt(
    "Charlotte de Witte - Sgadi Li Mi",
    2,
    60 * 21,
    rep(
        1,
        3,
        2,
        {"another length": 1},
        [
            ("Charlotte de Witte - Sgadi Li Mi (Original Mix).flac", "failed", "no progress (queued at the peer)"),
            ("Sgadi Li Mi.flac", "failed", "no progress (queued at the peer)"),
        ],
    ),
)
attempt(
    "Fisher - Losing It",
    0,
    0,
    None,
    {
        "youtube": {"results": 9, "fits": 0, "rejected": {"another length": 5, "another song": 4}, "tried": []},
        "soundcloud": {
            "results": 6,
            "fits": 1,
            "rejected": {"another length": 3, "artist missing": 2},
            "tried": [["FISHER - Losing It", "download failed", "DRM-protected"]],
        },
    },
    60 * 7.2,
)
attempt(
    "Janji - Heroes Tonight (feat. Johnning)",
    3,
    19,
    rep(
        1,
        4,
        2,
        {"another length": 1, "lacks the version": 1},
        [
            ("Janji - Heroes Tonight (feat. Johnning).mp3", "mismatch", ""),
            ("Heroes Tonight.flac", "failed", "no progress (queued at the peer)"),
        ],
    ),
)
attempt("Eduard Khil - Trololo", 6, 60 * 24 * 2.3, rep(2, 1, 0, {"another length": 1}))
attempt("Kölsch - Grey", 2, 60 * 20.5, rep(1, 2, 0, {"lacks the version": 2}))
attempt("Rednex - Cotton Eye Joe", 1, 60 * 3.1, rep(0, 0, 0, {}))
attempt("Paul Kalkbrenner - Sky and Sand", 9, 60 * 24 * 3.9, rep(2, 4, 0, {"another length": 3, "another song": 1}))
attempt(
    "Ylvis - The Fox (What Does the Fox Say?)",
    4,
    60 * 22,
    rep(2, 5, 0, {"another length": 3, "artist in another name": 2}),
    {
        "youtube": {
            "results": 12,
            "fits": 1,
            "rejected": {"another length": 8, "another song": 3},
            "tried": [["Ylvis - The Fox (What Does the Fox Say?) [Official Music Video]", "mismatch", ""]],
        },
        "soundcloud": {"results": 3, "fits": 0, "rejected": {"another song": 3}, "tried": []},
    },
    60 * 21,
)
attempt("Los Del Rio - Macarena - Bayside Boys Remix", 2, 60 * 20, rep(1, 1, 0, {"another length": 1}))
attempt(
    "Stephan Bodzin - Powers of Ten",
    5,
    60 * 23,
    rep(
        2,
        2,
        1,
        {"another length": 1},
        [("Stephan Bodzin - Powers Of Ten (Original Mix).flac", "bad file", "decoding failed at 2:11")],
    ),
)
attempt("Las Ketchup - Asereje", 1, 60 * 2.6, rep(0, 2, 0, {"artist missing": 2}))
attempt("Baha Men - Who Let the Dogs Out", 13, 60 * 24 * 4.4, rep(2, 3, 0, {"another length": 3}))

# ------------------------------------------------------------------ events
events: list[dict] = []


def ev(minutes, action, path, **kw):
    e = {"ts": ago(minutes), "action": action, "path": path, **kw}
    if "ext" not in e and path and "." in path.rsplit("/", 1)[-1]:
        e["ext"] = path.rsplit(".", 1)[-1].lower()
    events.append(e)
    return e


def song_of(name_artist, title, service="spotify"):
    return by_name[(service, name_artist.lower(), title.lower())]


def lib(key):
    return songs[key]["file"]


def size_of(path):
    return files[path]["size"]


def kept_path(artist, title, source, ext, day=TODAY):
    return f"/music/inbox/review/{day}/{clean_name(artist)} - {clean_name(title)} [{source}].{ext}"


def replaced_path(path, day=TODAY):
    return f"/music/inbox/replaced/{day}/{path}"


WAS: dict[str, tuple[str, int, int, str]] = {}  # an upgraded file: (when, kbps, bytes and extension before)


def upgrade(minutes, key, old_ext, old_kbps, old_bytes, source="soulseek", hand=False, **kw):
    s = songs[key]
    new = lib(key)
    WAS[new] = (ago(minutes), old_kbps, old_bytes, old_ext)
    old = new.rsplit(".", 1)[0] + "." + old_ext
    why = "replaced by hand" if hand else "replaced by genuine lossless"
    ev(
        minutes,
        "retired",
        replaced_path(old),
        ext=old_ext,
        bytes=old_bytes,
        kbps=old_kbps,
        seconds=round(s["length"]),
        reason=f"{why} (was {old})",
    )
    base = (
        {
            "file_name": f"{s['artist']} - {s['title']}.flac",
            "found": s["title"],
            "fake": 0,
            "tries": 0,
            "audio": f"audio of the release (0.9{R.randint(1, 8)})",
        }
        if not hand
        else {}
    )
    ev(
        minutes,
        "upgrade",
        new,
        bytes=size_of(new),
        kbps=files[new]["kbps"],
        seconds=round(files[new]["duration"]),
        source="manual" if hand else source,
        artist=s["artist"],
        title=s["title"],
        song=key,
        **{**base, **kw},
    )


def new(minutes, key, source="soulseek", matched="exact", **kw):
    s = songs[key]
    p = lib(key)
    f = files[p]
    extra = (
        {
            "file_name": f"{s['artist']} - {s['title']}.{p.rsplit('.', 1)[1]}",
            "found": s["title"],
            "fake": int(f["quality"] == "fake"),
            "tries": kw.pop("tries", 0),
        }
        if source == "soulseek"
        else {}
    )
    ev(
        minutes,
        "new",
        p,
        bytes=f["size"],
        kbps=f["kbps"],
        seconds=round(f["duration"]),
        source=source,
        artist=s["artist"],
        title=s["title"],
        song=key,
        matched=matched,
        **{**extra, **kw},
    )


# the review history behind what shows now
blame = song_of("Dr. Alban", "Sing Hallelujah!")
blame_ev = ev(
    60 * 46,
    "new",
    lib(blame),
    bytes=size_of(lib(blame)),
    kbps=files[lib(blame)]["kbps"],
    seconds=round(files[lib(blame)]["duration"]),
    source="soulseek",
    artist="Dr. Alban",
    title="Sing Hallelujah!",
    song=blame,
    matched="probable",
    reason="probable: 'Sing Hallelujah! [Radio Edit]' has the core title, the same version words, length within 3 s",
    found="Sing Hallelujah! [Radio Edit]",
    file_name="Dr. Alban - Sing Hallelujah! [Radio Edit].flac",
    fake=0,
    tries=1,
    audio="audio unclear (0.64)",
)
move = song_of("Eiffel 65", "Move Your Body")
move_ev = ev(
    60 * 30,
    "mismatch",
    kept_path("Eiffel 65", "Move Your Body", "soulseek", "flac", (NOW - dt.timedelta(hours=30)).date().isoformat()),
    bytes=36_220_114,
    kbps=968,
    seconds=299,
    source="soulseek",
    artist="Eiffel 65",
    title="Move Your Body",
    song=move,
    found="Move Your Body",
    file_name="Eiffel 65 - Move Your Body.flac",
    fake=0,
    tries=0,
    wanted_seconds=223,
    audio="audio unclear (0.52)",
)
love = song_of("Haddaway", "What Is Love")
love_old = "Haddaway/Haddaway - What Is Love.flac"
love_ev = ev(
    60 * 27,
    "new",
    love_old,
    bytes=size_of(lib(love)),
    kbps=files[lib(love)]["kbps"],
    seconds=352,
    source="soulseek",
    artist="Haddaway",
    title="What Is Love",
    song=love,
    matched="probable",
    reason="probable: 'What Is Love' has the core title, the same version words, length within 3 s",
    found="What Is Love",
    file_name="Haddaway - What Is Love.flac",
    fake=0,
    tries=2,
    audio="audio unclear (0.71)",
)
venga = song_of("Vengaboys", "Boom, Boom, Boom, Boom!!")
venga_kept = ev(
    60 * 31,
    "mismatch",
    kept_path(
        "Vengaboys", "Boom, Boom, Boom, Boom!!", "youtube", "opus", (NOW - dt.timedelta(hours=31)).date().isoformat()
    ),
    bytes=4_710_332,
    kbps=160,
    seconds=236,
    source="youtube",
    artist="Vengaboys",
    title="Boom, Boom, Boom, Boom!!",
    song=venga,
    found="Vengaboys - Boom, Boom, Boom, Boom!! (Official Video)",
    file_name="Vengaboys - Boom, Boom, Boom, Boom!! (Official Video)",
    url="https://www.youtube.com/watch?v=demoVenga1",
    wanted_seconds=227,
)
mambo = song_of("Lou Bega", "Mambo No. 5 - Radio Version")
mambo_retired = ev(
    60 * 24 * 3,
    "retired",
    replaced_path(lib(mambo), (NOW - dt.timedelta(days=3)).date().isoformat()),
    bytes=size_of(lib(mambo)),
    kbps=files[lib(mambo)]["kbps"],
    seconds=198,
    reason=f"no match in review (was {lib(mambo)})",
)
mambo_ev = ev(
    60 * 24 * 3.2,
    "new",
    lib(mambo),
    bytes=size_of(lib(mambo)),
    kbps=files[lib(mambo)]["kbps"],
    seconds=198,
    source="soulseek",
    artist="Lou Bega",
    title="Mambo No. 5 - Radio Version",
    song=mambo,
    matched="probable",
    reason="probable: 'Mambo No. 5 (Radio Version)' has the core title, the same version words, length within 3 s",
    found="Mambo No. 5 (Radio Version)",
    file_name="Lou Bega - Mambo No. 5 (Radio Version).flac",
    fake=0,
    tries=0,
)
gravity = M["Boris Brejcha - Gravity"]
gravity_kept = ev(
    60 * 19.2,
    "mismatch",
    kept_path("Boris Brejcha", "Gravity", "soulseek", "flac", (NOW - dt.timedelta(hours=19.2)).date().isoformat()),
    bytes=71_404_220,
    kbps=1043,
    seconds=488,
    source="soulseek",
    artist="Boris Brejcha",
    title="Gravity",
    song=gravity,
    found="Gravity",
    file_name="Boris Brejcha - Gravity.flac",
    fake=0,
    tries=2,
    wanted_seconds=389,
    audio="audio unclear (0.47)",
)
gravity_yt = ev(
    60 * 18.6,
    "wrong-song",
    "/music/inbox/fallback/spotify-demo/Boris Brejcha - Gravity (Live at Cercle).opus",
    bytes=8_810_002,
    kbps=129,
    seconds=512,
    source="youtube",
    artist="Boris Brejcha",
    title="Gravity",
    song=gravity,
    reason="file name 'Boris Brejcha - Gravity (Live at Cercle)' names another version than 'Gravity'",
    found="Boris Brejcha - Gravity (Live at Cercle)",
    file_name="Boris Brejcha - Gravity (Live at Cercle)",
    url="https://www.youtube.com/watch?v=demoGravity1",
    fake=0,
    tries=3,
)
gravity_old = ev(
    60 * 24 * 4.5,
    "wrong-song",
    kept_path("Boris Brejcha", "Gravity", "soulseek", "flac", (NOW - dt.timedelta(days=4.5)).date().isoformat()),
    bytes=58_112_903,
    kbps=1012,
    seconds=391,
    source="soulseek",
    artist="Boris Brejcha",
    title="Gravity",
    song=gravity,
    reason="probable: 'Gravity (Original Mix)' has the core title, the same version words, length within 3 s, "
    "but the audio differs from the release (0.16)",
    found="Gravity (Original Mix)",
    file_name="Boris Brejcha - Gravity (Original Mix).flac",
    fake=0,
    tries=0,
    audio="audio differs from the release (0.16)",
)
fox = M["Ylvis - The Fox (What Does the Fox Say?)"]
ev(
    60 * 21,
    "mismatch",
    kept_path(
        "Ylvis",
        "The Fox (What Does the Fox Say?)",
        "youtube",
        "opus",
        (NOW - dt.timedelta(hours=21)).date().isoformat(),
    ),
    bytes=5_102_377,
    kbps=131,
    seconds=284,
    source="youtube",
    artist="Ylvis",
    title="The Fox (What Does the Fox Say?)",
    song=fox,
    found="Ylvis - The Fox (What Does the Fox Say?) [Official Music Video]",
    file_name="Ylvis - The Fox (What Does the Fox Say?) [Official Music Video]",
    url="https://www.youtube.com/watch?v=demoFox1",
    wanted_seconds=204,
)

# ---- the first screen of Activity (newest first when read from the bottom up here)
ret = ev(60 * 5.5, "retagged", "/music/tracks", ext="", bytes=0, reason="186 files: 120 album, 66 date")
ev(
    60 * 2.6,
    "retired",
    replaced_path("Rick Astley/Rick Astley - Together Forever (Lew Laboratories Mix).flac"),
    ext="flac",
    bytes=48_377_015,
    kbps=1046,
    seconds=303,
    reason="close match removed by hand (was Rick Astley/Rick Astley - Together Forever (Lew Laboratories Mix).flac)",
)
axel = song_of("Crazy Frog", "Axel F - Radio Edit")
axel_ev = ev(
    60 * 7.4,
    "wrong-song",
    kept_path("Crazy Frog", "Axel F - Radio Edit", "soulseek", "flac"),
    bytes=33_290_118,
    kbps=1028,
    seconds=258,
    source="soulseek",
    artist="Crazy Frog",
    title="Axel F - Radio Edit",
    song=axel,
    reason="probable: 'Axel F (Radio Edit)' has the core title, the same version words, "
    "length within 3 s (not filed: soulseek probable matches need a review)",
    found="Axel F (Radio Edit)",
    file_name="Crazy Frog - Axel F (Radio Edit).flac",
    fake=0,
    tries=0,
    audio="audio unclear (0.58)",
)
ev(
    60 * 6.6,
    "restored",
    lib(mambo),
    bytes=size_of(lib(mambo)),
    kbps=files[lib(mambo)]["kbps"],
    seconds=198,
    song=mambo,
    artist="Lou Bega",
    title="Mambo No. 5 - Radio Version",
    reason="No match taken back by an admin",
)
ev(
    60 * 5.9,
    "new",
    lib(venga),
    bytes=size_of(lib(venga)),
    kbps=files[lib(venga)]["kbps"],
    seconds=round(files[lib(venga)]["duration"]),
    source="youtube",
    artist="Vengaboys",
    title="Boom, Boom, Boom, Boom!!",
    song=venga,
    matched="review",
    found="Vengaboys - Boom, Boom, Boom, Boom!! (Official Video)",
    file_name="Vengaboys - Boom, Boom, Boom, Boom!! (Official Video)",
    url="https://www.youtube.com/watch?v=demoVenga1",
)
# (Vengaboys's copy is the YouTube download: 160 kbps)
files[lib(venga)].update(kbps=160, quality="lossy-mid", size=4_610_220)
old_sigala = lib(venga)
new_sigala = old_sigala.rsplit(".", 1)[0] + ".opus"
files[new_sigala] = {**files.pop(old_sigala), "path": new_sigala}
songs[venga]["file"] = new_sigala
events[-1].update(path=new_sigala, ext="opus", kbps=160, bytes=4_610_220)
freed = song_of("Gala", "Freed From Desire - Radio Edit")
ev(
    60 * 5.2,
    "wrong-song",
    kept_path("Gala", "Freed From Desire - Radio Edit", "soulseek", "flac"),
    bytes=27_114_590,
    kbps=1049,
    seconds=205,
    source="soulseek",
    artist="Gala",
    title="Freed From Desire - Radio Edit",
    song=freed,
    reason="probable: 'Freed From Desire (Radio Edit)' has the core title, the same version words, length within 3 s, "
    "but the audio differs from the release (0.18)",
    found="Freed From Desire (Radio Edit)",
    file_name="Gala - Freed From Desire (Radio Edit).flac",
    fake=0,
    tries=0,
    audio="audio differs from the release (0.18)",
)
love_new = lib(love)
ev(
    60 * 4.6,
    "renamed",
    love_new,
    bytes=size_of(love_new),
    kbps=files[love_new]["kbps"],
    seconds=352,
    artist="Haddaway",
    title="What Is Love (Extended Mix)",
    reason=f"close match for Haddaway - What Is Love (was {love_old})",
)
jack = song_of("Captain Jack", "Captain Jack")
ev(
    60 * 4.4,
    "new",
    lib(jack),
    bytes=size_of(lib(jack)),
    kbps=files[lib(jack)]["kbps"],
    seconds=390,
    source="soulseek",
    artist="Captain Jack",
    title="Captain Jack",
    song=jack,
    matched="close",
    found="Captain Jack (Extended Mix)",
    file_name="Captain Jack - Captain Jack (Extended Mix).flac",
    fake=0,
    tries=3,
)
tiger = song_of("Survivor", "Eye of the Tiger")
ev(
    60 * 3.9,
    "wrong-song",
    "/music/inbox/soulseek/demo/Eye of the Tiger.flac",
    bytes=0,
    kbps=1011,
    seconds=215,
    source="soulseek",
    artist="Survivor",
    title="Eye of the Tiger",
    song=tiger,
    reason="artist 'Survivor' not in the tags 'Vitamin String Quartet', the file name 'Eye of the Tiger.flac' or its folders",
    found="Eye of the Tiger",
    file_name="Eye of the Tiger.flac",
    fake=0,
    tries=0,
)
blame_re = ev(
    60 * 3.3,
    "recheck",
    lib(blame),
    bytes=size_of(lib(blame)),
    kbps=files[lib(blame)]["kbps"],
    seconds=round(files[lib(blame)]["duration"]),
    source="soulseek",
    artist="Dr. Alban",
    title="Sing Hallelujah!",
    song=blame,
    matched="probable",
    reason="back in review: taken by a user, rick looks again",
    found="Sing Hallelujah! [Radio Edit]",
    file_name="Dr. Alban - Sing Hallelujah! [Radio Edit].flac",
)
purple_ev = ev(
    60 * 2.8,
    "confirm",
    kept_path("Boris Brejcha", "Purple Noise", "soulseek", "flac"),
    bytes=57_920_448,
    kbps=1055,
    seconds=439,
    source="soulseek",
    artist="Boris Brejcha",
    title="Purple Noise",
    song=PURPLE,
    matched="probable",
    reason="probable: 'Purple Noise (Original Mix)' has the core title, the same version words, length within 3 s",
    found="Purple Noise (Original Mix)",
    file_name="Boris Brejcha - Purple Noise (Original Mix).flac",
    fake=0,
    tries=0,
)
ymca = song_of("Village People", "Y.M.C.A. - Original Version 1978")
ev(
    60 * 2.3,
    "wrong-song",
    kept_path("Village People", "Y.M.C.A. - Original Version 1978", "soulseek", "flac"),
    bytes=30_877_201,
    kbps=979,
    seconds=275,
    source="soulseek",
    artist="Village People",
    title="Y.M.C.A. - Original Version 1978",
    song=ymca,
    reason="file name 'Village People - Y.M.C.A. (Live at Madison Square Garden)' names another version than "
    "'Y.M.C.A. - Original Version 1978'",
    found="Y.M.C.A. (Live at Madison Square Garden)",
    file_name="Village People - Y.M.C.A. (Live at Madison Square Garden).flac",
    fake=0,
    tries=0,
)
takeonme = song_of("a-ha", "Take On Me")
upgrade(60 * 1.9, takeonme, "mp3", 128, 3_490_112, hand=True)
ev(
    60 * 1.4,
    "linked",
    lib(BLUE_SC),
    bytes=size_of(lib(BLUE_SC)),
    kbps=files[lib(BLUE_SC)]["kbps"],
    seconds=272,
    song=BLUE_SC,
    artist="Eiffel 65",
    title="Blue (Da Ba Dee) (Radio Edit)",
    reason=f"same recording as {lib(BLUE_SC)} (the same audio)",
)
funky = song_of("Lipps Inc.", "Funkytown")
ev(
    60 * 1.1,
    "wrong-song",
    kept_path("Lipps Inc.", "Funkytown", "soulseek", "flac"),
    bytes=24_301_877,
    kbps=1017,
    seconds=188,
    source="soulseek",
    artist="Lipps Inc.",
    title="Funkytown",
    song=funky,
    reason="title 'Funkytown': no reading of tag 'Funkytown / Le Freak (Medley)' or file name "
    "'Lipps Inc. - Funkytown - Le Freak (Medley).flac' has the same core title and version",
    found="Funkytown / Le Freak (Medley)",
    file_name="Lipps Inc. - Funkytown - Le Freak (Medley).flac",
    fake=0,
    tries=0,
)
ev(
    52,
    "new",
    lib(LENS),
    bytes=size_of(lib(LENS)),
    kbps=256,
    seconds=281,
    source="soundcloud",
    artist="Amelie Lens",
    title="In My Mind",
    song=LENS,
    url=songs[LENS]["url"],
)
coco = song_of("Mr. President", "Coco Jamboo")
ev(
    34,
    "duplicate",
    lib(coco),
    bytes=size_of(lib(coco)),
    kbps=files[lib(coco)]["kbps"],
    seconds=245,
    source="soulseek",
    artist="Mr. President",
    title="Coco Jamboo",
    song=coco,
    matched="exact",
    found="Coco Jamboo",
    file_name="Mr. President - Coco Jamboo.flac",
    fake=1,
    tries=0,
    peer_bytes=33_810_221,
)
janji_ev = ev(
    19,
    "mismatch",
    kept_path("Janji", "Heroes Tonight (feat. Johnning)", "soulseek", "mp3"),
    bytes=12_330_510,
    kbps=320,
    seconds=308,
    source="soulseek",
    artist="Janji",
    title="Heroes Tonight (feat. Johnning)",
    song=JANJI,
    found="Heroes Tonight",
    file_name="Janji - Heroes Tonight (feat. Johnning).mp3",
    fake=0,
    tries=3,
    wanted_seconds=208,
    audio="audio of the release (0.83)",
    compared="",
    peer_bytes=12_330_510,
)
never = song_of("Rick Astley", "Never Gonna Give You Up")
upgrade(11, never, "mp3", 320, 6_310_442)
fade_ev = ev(
    4,
    "new",
    lib(FADE),
    bytes=29_388_211,
    kbps=893,
    seconds=263,
    source="soulseek",
    artist="Alan Walker",
    title="Fade",
    song=FADE,
    matched="probable",
    reason="probable: 'Fade [NCS Release]' has the core title, the same version words, length within 3 s",
    found="Fade [NCS Release]",
    file_name="Alan Walker - Fade [NCS Release].flac",
    fake=0,
    tries=2,
    audio="audio unclear (0.61)",
    compared="",
    peer_bytes=29_388_211,
)

# ---- the files' arrivals, which the history replays: a file came in after the first of its songs came onto a
# list, before the history (the library it starts with, but for a few late finds) or in it (fetched); the story's
# files when its events say. Each arrival in the history is a download ("new"); some came lossy first and were
# upgraded since, and older files were upgraded now and then (WAS: the FLAC share rises slowly).
holders: dict[str, list[str]] = {}
for k, s_ in songs.items():
    if s_["file"]:
        holders.setdefault(s_["file"], []).append(k)
wanted_at: dict[str, dt.datetime] = {}
for (_, k), when in SEEN.items():
    wanted_at[k] = min(when, wanted_at.get(k, when))
needs = {p: min(wanted_at[k] if k in wanted_at else before() for k in ks) for p, ks in sorted(holders.items())}
story = {e["path"] for e in events if e["action"] in ("new", "upgrade") and e["path"] in files} | {love_new}
ARRIVED = {e["path"]: dt.datetime.fromisoformat(e["ts"]) for e in events if e["action"] == "new" and e["path"] in files}
ARRIVED[love_new] = dt.datetime.fromisoformat(love_ev["ts"])  # (renamed since)
LATEST = NOW - dt.timedelta(minutes=QUIET)  # no made-up arrival after this


def fetched(wanted: list[tuple[dt.datetime, str]]) -> dict[str, dt.datetime]:
    """When the files wanted (time, path) came in: most by the search after the sync (one after another, a
    minute or two each), some by the next night's sweep, a few by a fallback days later."""
    out, free = {}, START
    for need, p in sorted(wanted):
        r = R.random()
        if r < 0.82:
            free = max(free, need + dt.timedelta(minutes=R.uniform(2, 9))) + dt.timedelta(seconds=R.uniform(40, 150))
            when = free
        elif r < 0.95:  # the sweep from 03:00
            when = (need + dt.timedelta(hours=2)).replace(hour=3, minute=0) + dt.timedelta(minutes=R.uniform(0, 150))
            when += dt.timedelta(days=1 if when < need + dt.timedelta(hours=2) else 0)
        else:
            when = need + dt.timedelta(days=R.uniform(1.2, 3.5))
        out[p] = max(need + dt.timedelta(minutes=5), min(when, LATEST - dt.timedelta(minutes=R.uniform(10, 90))))
    return out


ARRIVED |= fetched([(need, p) for p, need in needs.items() if need >= START and p not in ARRIVED])
older = [p for p, need in needs.items() if need < START and p not in story]
for p in R.sample(older, 36):  # late finds: missing when the history starts, found by a night's sweep
    ARRIVED[p] = max(day(R.uniform(1, DAYS - 1)).replace(hour=3, minute=R.randint(0, 59)), START)
for p, need in needs.items():
    ARRIVED.setdefault(p, min(need + dt.timedelta(hours=R.uniform(0.2, 30)), START - dt.timedelta(hours=1)))


def minutes_ago(when: dt.datetime) -> float:
    return (NOW - when).total_seconds() / 60


def key_of(p: str) -> str:  # the song a file is downloaded as (a Spotify song's, if one has it)
    return next((k for k in holders[p] if k.startswith("spotify:")), holders[p][0])


came_in = sorted((when, p) for p, when in ARRIVED.items() if when >= START and p not in story)
FIRST = {  # what came lossy first (no FLAC found then): a SoundCloud song's own download, else the search's
    "spotify": (0.18, [("mp3", 320), ("mp3", 320), ("m4a", 256), ("mp3", 192), ("opus", 160)]),
    "soundcloud": (0.45, [("m4a", 256), ("opus", 160), ("mp3", 128)]),
}
for p in [p for _, p in came_in if files[p]["quality"] == "lossless"]:
    share, formats = FIRST.get(key_of(p).split(":")[0], FIRST["spotify"])
    when = ARRIVED[p] + dt.timedelta(days=R.uniform(0.6, 6))
    if R.random() < share and when < LATEST:
        old_ext, old_kbps = R.choice(formats)
        upgrade(minutes_ago(when), key_of(p), old_ext, old_kbps, int(old_kbps * 125 * files[p]["duration"]))
spotify = [p for p in older if files[p]["quality"] == "lossless" and key_of(p).startswith("spotify:")]
for p in R.sample(spotify, 140):  # the upgrade jobs' finds for older lossy copies
    when, old_kbps = day(R.uniform(0, DAYS + 1)), R.choice([128, 192, 256, 320])
    if START < when < LATEST:
        old_bytes = int(old_kbps * 125 * files[p]["duration"])
        upgrade(minutes_ago(when), key_of(p), R.choice(["mp3", "opus", "m4a"]), old_kbps, old_bytes)
for when, p in came_in:
    k, f = key_of(p), files[p]
    first = p in WAS and WAS[p][0] > when.isoformat()  # its first copy was lossy
    if k.startswith("spotify:"):
        source = "youtube" if f["quality"] in ("lossy-mid", "lossy-low") and R.random() < 0.3 else "soulseek"
    else:
        source = "soulseek" if f["quality"] in ("lossless", "fake") and not first else k.split(":")[0]
    new(minutes_ago(when), k, source=source, tries=0 if when - wanted_at.get(k, when) < dt.timedelta(hours=6) else 2)
    if first:
        _, old_kbps, old_bytes, old_ext = WAS[p]
        e = events[-1]
        e.update(path=f"{p.rsplit('.', 1)[0]}.{old_ext}", ext=old_ext, kbps=old_kbps, bytes=old_bytes, fake=0)
        if e.get("file_name"):
            e["file_name"] = f"{e['file_name'].rsplit('.', 1)[0]}.{old_ext}"
for _ in range(70):  # downloads that changed nothing: no better than the copy, or not the song
    p = R.choice(came_in)[1]
    when = ARRIVED[p] + dt.timedelta(days=R.uniform(0.1, 9))  # (searched again)
    if when > LATEST:
        continue
    k, f = key_of(p), files[p]
    s = songs[k]
    wrong = R.random() < 0.4
    found, name = (f"{s['title']} (Live)", f"{s['artist']} - {s['title']} (Live).flac") if wrong else (s["title"], "")
    path = kept_path(s["artist"], s["title"], "soulseek", "flac", when.date().isoformat()) if wrong else p
    info = {"source": "soulseek", "artist": s["artist"], "title": s["title"], "song": k, "found": found, "tries": 0}
    info |= {"file_name": name or f"{s['artist']} - {s['title']}.flac", "fake": int(not wrong and R.random() < 0.3)}
    if wrong:
        why = f"no reading of tag '{found}' or file name '{name}' has the same core title and version"
        info["reason"] = f"title '{s['title']}': {why}"
    size, kbps = (R.randint(20_000_000, 45_000_000), R.randint(800, 1100)) if wrong else (f["size"], f["kbps"])
    seconds = round(s["length"]) + R.randint(-2, 2) if wrong else round(f["duration"])
    ev(minutes_ago(when), "wrong-song" if wrong else "duplicate", path, bytes=size, kbps=kbps, seconds=seconds, **info)

events.sort(key=lambda e: e["ts"])  # (stable: a retired file before its upgrade)
COLS = [
    "ts",
    "action",
    "path",
    "ext",
    "bytes",
    "kbps",
    "seconds",
    "source",
    "artist",
    "title",
    "reason",
    "song",
    "matched",
    "found",
    "file_name",
    "fake",
    "tries",
    "wanted_seconds",
    "audio",
    "url",
    "compared",
    "peer_bytes",
]
for e in events:
    e["id"] = write("events", {c: e.get(c) for c in COLS})

# files after the edits above, written when they came in, or by their last download (an upgrade)
for p, f in files.items():
    f["mtime"] = int(ARRIVED[p].timestamp())
for e in events:
    if e["action"] in ("new", "upgrade") and e["path"] in files:
        files[e["path"]]["mtime"] = int(dt.datetime.fromisoformat(e["ts"]).timestamp())
for f in files.values():
    write("files", {k: f[k] for k in ("path", "size", "mtime", "duration", "kbps", "quality")})
con.execute("UPDATE songs SET file = ? WHERE key = ?", (songs[venga]["file"], venga))


# ------------------------------------------------------------------ review decisions
def decide(e, decision, user_id, after_min, result, name=None, overridden=None):
    decided = (dt.datetime.fromisoformat(e["ts"]) + dt.timedelta(minutes=after_min)).isoformat(timespec="seconds")
    applied = (dt.datetime.fromisoformat(decided) + dt.timedelta(minutes=3)).isoformat(timespec="seconds")
    write(
        "review_decisions",
        {
            "id": f"{e['ts']} {e['path']}",
            "event_id": e["id"],
            "decision": decision,
            "name": name,
            "decided": decided,
            "applied": applied,
            "result": result,
            "user_id": user_id,
            "overridden": overridden,
        },
    )


decide(blame_ev, "ok", 2, 60 * 9, "kept", overridden=f"rick {blame_re['ts']}")
decide(move_ev, "discard", 2, 60 * 4, "deleted")
decide(blame_re, "ok", 1, 22, "kept")
decide(love_ev, "close", 1, 60 * 22, f"renamed {love_new}", name="Haddaway - What Is Love (Extended Mix)")
decide(venga_kept, "accept", 1, 60 * 25, f"new {new_sigala}")
decide(mambo_ev, "wrong", 1, 60 * 2, "retired")
decide(gravity_kept, "discard", 1, 60 * 3, "deleted")
decide(gravity_old, "discard", 1, 60 * 5, "deleted")
decide(axel_ev, "discard", 1, 50, "deleted")
decide(purple_ev, "discard", 1, 35, "deleted")
for e in events:  # older probable matches: confirmed
    if (
        e["action"] == "new"
        and e.get("matched") == "probable"
        and e is not fade_ev
        and e not in (blame_ev, love_ev, mambo_ev)
    ):
        decide(e, "ok", 1, 90, "kept")
for key, name in [
    (gravity, "Gravity"),
    (gravity, "Gravity (Original Mix)"),
    (move, "Move Your Body"),
    (PURPLE, "Purple Noise (Original Mix)"),
]:
    write("blocked", {"song_key": key, "name": name})

# ------------------------------------------------------------------ jobs, availability, changes
n_files = len(files)
n_wanted = len({k for keys in list_songs.values() for k in keys})
n_have = len({k for keys in list_songs.values() for k in keys if songs[k]["file"]})
JOBS = [  # their last runs, in the words the jobs use (the Jobs page reads counts from them)
    ("sync", 2, 2, "10 playlists, 1 changed"),
    ("search_new", 2, 1, "3 of 3 songs: 2 new, 1 not found"),
    ("soundcloud", 3, 3, "2 playlists, 0 changed"),
    ("youtube", 21, 21, "2 playlists, 0 changed"),
    ("sweep", 60 * 19.3, 60 * 18.4, "12 of 12 songs: 1 new, 11 not found"),
    ("fallback", 60 * 18.4, 60 * 17.9, "9 of 9 songs: 1 new, 8 not found"),
    ("upgrade", 25, 9, "40 of 40 songs: 6 upgrade, 1 interrupted, 33 not found"),
    ("upgrade_all", 60 * 24 * 3, 60 * 24 * 2.9, "212 of 212 songs: 9 upgrade, 203 not found"),
    (
        "library",
        4,
        4,
        f"{n_files} files, 2 new or changed (2 probed), 0 gone; {n_have} of {n_wanted} songs in the library; 1 playlists written",
    ),
    ("covers", 60 * 5, 60 * 4.9, "3 replaced, 2 retagged"),
    (
        "availability",
        60 * 6.1,
        60 * 5.8,
        f"{n_wanted} songs checked: 9 taken down, 31 replaced; 2 changes, 0 removals explained",
    ),
    ("lyrics", 33, 32, "4 synced, 1 plain, 2 none on LRCLIB"),
    ("filetags", 60 * 9, 60 * 9, "nothing to do"),
    ("loudness", 14, 13, "3 files measured"),
    ("faces", 41, 40, "2 found, 1 no proof"),
    ("lossy", 60 * 30, 60 * 29, "11 lossy, 3 doubtful, 3790 ok; marked 0 made from lossy, unmarked 0"),
]
for name, start, end, msg in JOBS:
    write("jobs", {"name": name, "started": ago(start), "finished": ago(end), "ok": 1, "message": msg})

GONE = [
    (M["Scatman John - Scatman (Ski-Ba-Bop-Ba-Dop-Bop)"], "blocked", 9),
    (M["Eduard Khil - Trololo"], "taken_down", 6),
    (M["Paul Kalkbrenner - Sky and Sand"], "blocked", 8),
    (M["Baha Men - Who Let the Dogs Out"], "blocked", 11),
]
trance = [by_name[("spotify", a.lower(), t.lower())] for a, t, _, _ in TRANCE]
KEPT = [k for k in trance if songs[k]["file"]][3:5]  # taken down, and their files stay
GONE += [(k, "taken_down", days) for k, days in zip(KEPT, (3, 15), strict=True)]
for k in KEPT:
    con.execute("UPDATE songs SET unavailable = ? WHERE key = ?", (GREYED_OUT, k))
for key, state, since in GONE:
    write(
        "availability",
        {
            "song_key": key,
            "state": state,
            "since": (NOW - dt.timedelta(days=since)).date().isoformat(),
            "checked": ago(60 * 5.8),
        },
    )
    con.execute(
        "INSERT INTO changes (ts, song_key, list_key, change) VALUES (?, ?, NULL, ?)",
        (ago(60 * 24 * since), key, state),
    )
for (lk, k), added in sorted(ADDED.items(), key=lambda a: a[1]):  # what the syncs saw added to the lists that grew
    if added > START.isoformat() and lk not in NEW_LISTS:
        con.execute("INSERT INTO changes (ts, song_key, list_key, change) VALUES (?, ?, ?, 'added')", (added, k, lk))
con.execute(
    "INSERT INTO changes (ts, song_key, list_key, change, detail) VALUES (?, ?, 'spotify:playlist:demo2', "
    "'removed', 'taken down at its source')",
    (ago(60 * 30), song_of("Vengaboys", "We like to Party! (The Vengabus)")),
)
con.commit()


# ------------------------------------------------------------------ Buy: Bandcamp prices and free downloads
# Lossy SoundCloud songs by made-up artists (no real track gets a made-up price): three for sale, a free Bandcamp
# download that did not come in, Hypeddit gates for the button that gets them all, a Dropbox zip of presets.
def page_of(artist, title):
    """(the artist's Bandcamp name, the track's): letters and digits, the title's words joined by hyphens."""
    words = ["".join(c for c in w if c.isalnum()) for w in title.lower().split()]
    return "".join(c for c in artist.lower() if c.isalnum()), "-".join(w for w in words if w)


for artist, title, price, currency, free, result in [
    ("Xeno Field", "Rising Rain", 1.0, "EUR", 0, ""),
    ("Hollow Index", "Theory", 0.0, "EUR", 0, ""),
    ("Pale Harbor", "Falling - Remastered", 1.5, "USD", 0, ""),
    ("Sector Grey", "Tides", None, "", 1, "download failed: Bandcamp did not answer (timed out)"),
]:
    key, (band, track) = song_of(artist, title, "soundcloud"), page_of(artist, title)
    offer = {"song_key": key, "url": f"https://{band}.bandcamp.com/track/{track}", "artist": artist, "title": title}
    offer |= {"seconds": songs[key]["length"], "price": price, "currency": currency, "free": free, "result": result}
    write("bandcamp", offer | {"checked": ago(R.uniform(60, 60 * 40))})
for artist, title, site, fetch, result in [
    ("Nadir Works", "Lost Motion - Extended Mix", "Hypeddit", 0, ""),
    ("Grain Machine", "Cosmic Memories - Original Mix", "Hypeddit", 0, ""),
    ("Talon Arcade", "Dark Season", "Dropbox", 1, "no song: 20 Serum presets, no audio"),
    ("Mirr Dalen", "Signal", "Hypeddit", 0, "elsewhere: https://mirrdalen.bandcamp.com/track/signal"),
]:
    key, (band, track) = song_of(artist, title, "soundcloud"), page_of(artist, title)
    url = f"https://hypeddit.com/{band}/{track}" if site == "Hypeddit" else f"https://www.dropbox.com/s/{track}.zip"
    link = {"song_key": key, "url": url, "site": site, "label": "Free Download", "fetch": fetch, "result": result}
    write("free_links", link | {"checked": ago(R.uniform(60, 60 * 40))})
con.commit()

# ------------------------------------------------------------------ the history: replayed and counted by Echolot
# Hour by hour from the first snapshot: the files that had come in by then (an upgraded one at its old quality
# before its upgrade), the songs they hold, the list songs added by then; history.collect counts each hour (older
# than history keeps hourly: the day's last), so every graph and metric shows what Echolot would have stored.
con.execute("PRAGMA foreign_keys = ON")
con.commit()
mem = sqlite3.connect(":memory:")
con.backup(mem)
arrivals = sorted((ARRIVED[p], p) for p in files)
adds = sorted((when, lk, k) for (lk, k), when in SEEN.items())
positions = {(lk, k): pos for lk, keys in list_songs.items() for pos, k in enumerate(keys)}
mem.execute("DELETE FROM snapshots")
mem.execute("DELETE FROM files")
mem.execute("DELETE FROM list_songs")
mem.execute("UPDATE songs SET file = NULL")
step, hourly = dt.timedelta(hours=6 if FAST else 1), NOW - dt.timedelta(days=history.KEEP_HOURLY_DAYS)
when, fi, ai, upgraded, rows = (START - dt.timedelta(hours=1)).replace(minute=7, second=12), 0, 0, set(), []
while when < NOW - dt.timedelta(minutes=50):
    iso = when.isoformat(timespec="seconds")
    while fi < len(arrivals) and arrivals[fi][0] <= when:
        p = arrivals[fi][1]
        f, old = files[p], WAS.get(p)
        if old and old[0] > iso:  # (at its quality before the upgrade)
            tier = "lossy-high" if old[1] >= 256 else "lossy-mid" if old[1] >= 160 else "lossy-low"
            f = {**f, "size": old[2], "kbps": old[1], "quality": tier}
        row = (p, f["size"], f["mtime"], f["duration"], f["kbps"], f["quality"])
        mem.execute("INSERT INTO files (path, size, mtime, duration, kbps, quality) VALUES (?, ?, ?, ?, ?, ?)", row)
        mem.executemany("UPDATE songs SET file = ? WHERE key = ?", [(p, k) for k in holders.get(p, [])])
        fi += 1
    for p, (ts, *_) in WAS.items():
        if p not in upgraded and ts <= iso:
            upgraded.add(p)
            f = files[p]
            mem.execute(
                "UPDATE files SET size = ?, kbps = ?, quality = ? WHERE path = ?",
                (f["size"], f["kbps"], f["quality"], p),
            )
    while ai < len(adds) and adds[ai][0] <= when:
        _, lk, k = adds[ai]
        mem.execute(
            "INSERT INTO list_songs (list_key, position, song_key) VALUES (?, ?, ?)", (lk, positions[(lk, k)], k)
        )
        ai += 1
    if when >= hourly or history.utc(when)[:10] != history.utc(when + step)[:10]:
        rows += [(history.utc(when), m, k, v) for m, k, v in history.collect(mem)]
    when += step
mem.close()
con.executemany("INSERT OR IGNORE INTO snapshots (ts, metric, key, value) VALUES (?, ?, ?, ?)", rows)
con.commit()
history.snapshot(con, now=NOW, force=True)  # and now

# ------------------------------------------------------------------ the review files on disk
for d in (
    "tracks",
    "playlists",
    "inbox/soulseek",
    "inbox/soundcloud",
    "inbox/fallback",
    "inbox/review",
    "inbox/replaced",
    "inbox/upload",
):
    (MUSIC / d).mkdir(parents=True, exist_ok=True)
(MUSIC / "inbox" / ".ndignore").write_text("")
fade_file = MUSIC / "tracks" / "Alan Walker" / "Alan Walker - Fade.flac"
fade_file.parent.mkdir(parents=True, exist_ok=True)
janji_file = MUSIC / janji_ev["path"].removeprefix("/music/")
janji_file.parent.mkdir(parents=True, exist_ok=True)
for out in (fade_file, janji_file) if FAST else ():  # (Review lists a download whose file is there; none plays)
    out.write_bytes(b"")
import wave  # noqa: E402

for out, artist, title, seconds, codec in (
    []
    if FAST
    else [
        (fade_file, "Alan Walker", "Fade [NCS Release]", 263, ["-c:a", "flac"]),
        (janji_file, "Janji feat. Johnning", "Heroes Tonight", 308, ["-c:a", "libmp3lame", "-b:a", "320k"]),
    ]
):
    raw = DATA / "tone.wav"
    with wave.open(str(raw), "wb") as w:  # a quiet, slowly pulsing tone: something to play
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        one = bytearray()
        for i in range(22050):
            v = int(1500 * math.sin(2 * math.pi * 220 * i / 22050) * (0.6 + 0.4 * math.sin(2 * math.pi * i / 22050)))
            one += v.to_bytes(2, "little", signed=True)
        w.writeframes(bytes(one) * seconds)
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(raw),
            "-ac",
            "2",
            "-ar",
            "44100",
            *codec,
            "-metadata",
            f"artist={artist}",
            "-metadata",
            f"title={title}",
            str(out),
        ],
        check=True,
    )
    raw.unlink()

# ------------------------------------------------------------------ the upload scene's files (pools.UPLOADS)
# Made-up recordings, so Echolot's own check tells them apart: the uploads, the copies they meet in the library,
# and the previews of the songs' releases (by their ISRC, made up: refs keeps a preview's fingerprint, and
# previews/<isrc>.mp3 its clip, which serve.py hands the waveform check: no Deezer). The release of each song is its
# seeded recording; the upload is that recording, or another one.
RATE = 44100
CODECS = {
    "flac": ["-c:a", "flac", "-sample_fmt", "s16"],
    "mp3 128": ["-c:a", "libmp3lame", "-b:a", "128k"],
    "mp3 320": ["-c:a", "libmp3lame", "-b:a", "320k"],
    "aac 256": ["-c:a", "aac", "-b:a", "242k"],  # (ffmpeg's AAC encoder runs over: this measures 256 kbps)
}


def recording(seed: int, seconds: float) -> np.ndarray:
    """A made-up recording (stereo, float): drums, bass, chords and a lead over a seeded progression, peaking
    near 0 dB, a little hiss up to 22 kHz as a genuine master has. The same seed gives the same recording;
    another one's fingerprint agrees about 0.6 (another song)."""
    rng = np.random.default_rng(seed)
    n, beat = int(seconds * RATE), 60 / rng.uniform(118, 128)
    out = np.zeros((n, 2), dtype=np.float32)
    t = np.arange(int(RATE * 1.2)) / RATE
    kick = np.sin(2 * np.pi * (45 * t + 2 * (1 - np.exp(-t * 30)))) * np.exp(-t * 9)
    hat = np.diff(rng.standard_normal(int(RATE * 0.05)) * np.exp(-np.arange(int(RATE * 0.05)) / 530), prepend=0)
    snare = rng.standard_normal(int(RATE * 0.2)) * np.exp(-np.arange(int(RATE * 0.2)) / 2200)
    root, scale, tones = rng.integers(40, 52), np.array([0, 2, 3, 5, 7, 8, 10]), {}

    def tone(midi: int, seconds: float, harmonics: int, decay: float) -> np.ndarray:
        if (midi, seconds, harmonics, decay) not in tones:
            k, f = np.arange(int(seconds * RATE)) / RATE, 440 * 2 ** ((midi - 69) / 12)
            wave = sum(np.sin(2 * np.pi * f * h * k) / h for h in range(1, harmonics + 1) if f * h < 16000)
            tones[midi, seconds, harmonics, decay] = wave * np.minimum(k / 0.01, 1) * np.exp(-k * decay)
        return tones[midi, seconds, harmonics, decay]

    def put(sig: np.ndarray, at: float, gain: float, pan: float = 0.0) -> None:
        i = int(at * RATE)
        sig = sig[: max(n - i, 0)] * gain
        out[i : i + len(sig)] += np.outer(sig, [1 - pan, 1 + pan])

    phrases, pos, bar = [rng.choice(7, 4) for _ in range(4)], 0.0, 0
    while pos < seconds:
        chord = (phrases[(bar // 8) % 4] if rng.random() > 0.15 else rng.choice(7, 4))[bar % 4]
        for k in range(4):
            put(kick, pos + k * beat, 0.9)
            put(hat, pos + (k + 0.5) * beat, 0.35, 0.3)
            put(snare, pos + k * beat, 0.3 * (k % 2), -0.2)
        put(tone(int(root + scale[chord] - 12), 4 * beat, 3, 1.5), pos, 0.35)
        for d in (0, 2, 4):
            note = root + 12 + scale[(chord + d) % 7] + 12 * ((chord + d) // 7)
            put(tone(int(note), 4 * beat, 6, 0.8), pos, 0.12, rng.uniform(-0.5, 0.5))
        for k in range(8):
            note = int(root + 24 + scale[rng.integers(0, 7)])
            put(tone(note, beat / 2, 4, 6), pos + k * beat / 2, 0.16 * (rng.random() < 0.7), rng.uniform(-0.3, 0.3))
        pos, bar = pos + 4 * beat, bar + 1
    out = np.tanh(1.4 * (out + 0.002 * rng.standard_normal(out.shape)))
    return (out / np.abs(out).max() * 10 ** (-0.4 / 20)).astype(np.float32)


def encode(sig: np.ndarray, codec: str, out: Path | str = "-", tags: tuple[str, str] = ("", "")) -> bytes:
    """The recording in a format, into a file (with its tags) or as bytes ("-")."""
    where = ["-metadata", f"artist={tags[0]}", "-metadata", f"title={tags[1]}", str(out)] if out != "-" else []
    raw = ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0"]
    muxer = ["-f", codec.split()[0], "-"] if out == "-" else []
    cmd = [*raw, *CODECS[codec], *where, *muxer]
    return subprocess.run(cmd, input=sig.tobytes(), capture_output=True, check=True).stdout


UPLOADED, PREVIEWS = DEMO / "upload", DEMO / "previews"
for p in [*UPLOADED.glob("*"), *PREVIEWS.glob("*")]:
    p.unlink()
PREVIEWS.mkdir(parents=True, exist_ok=True)
for n, (name, fmt, seconds, copy, other) in enumerate(UPLOADS):
    artist, _, title = (other or name).partition(" - ")
    key = song_of(artist, title)
    isrc = f"XXDMO26{n + 1:05d}"  # (no such recording: Deezer finds none)
    con.execute("UPDATE songs SET isrc = ? WHERE key = ?", (isrc, key))
    if FAST:
        continue
    seed = zlib.crc32(name.encode())  # (the same recordings in any order)
    release = recording(seed, songs[key]["length"] if other else seconds)  # (its copy and its upload too)
    preview = release[int(len(release) * 0.35) :][: 30 * RATE]  # Deezer's 30 s, an MP3
    clip = encode(preview, "mp3 128")
    (PREVIEWS / f"{isrc}.mp3").write_bytes(clip)
    ref = identity.fingerprint(clip)
    entry = (isrc, round(songs[key]["length"]), ref.tobytes(), unix_ago(0))  # (isrc, deezer_id, duration, ...)
    con.execute("INSERT INTO refs VALUES (?, NULL, ?, ?, ?)", entry)
    if copy:  # the library's copy: the release, as the files row says
        have = files[lib(key)]
        codec = "flac" if have["quality"] == "lossless" else f"mp3 {have['kbps']}"
        (MUSIC / "tracks" / have["path"]).parent.mkdir(parents=True, exist_ok=True)
        encode(release, codec, MUSIC / "tracks" / have["path"], (artist, title))
    UPLOADED.mkdir(exist_ok=True)
    sig = recording(seed + 1, seconds) if other else release
    encode(sig, fmt, UPLOADED / f"{name}.{EXT[fmt]}", tuple(name.split(" - ", 1)))
con.commit()

# ------------------------------------------------------------------ albums: the artists with the most songs have one
ALBUM_NAMES = ["Glass Season", "Night Drive", "The Long Way", "Afterimage", "Low Orbit"]
ALBUM_NAMES += ["Paper Moons", "Hinterland", "Second Sun", "Static Bloom", "Undertow"]
sql = "SELECT DISTINCT s.artist, s.key FROM songs s JOIN list_songs l ON l.song_key = s.key "
theirs = con.execute(sql + "WHERE s.file IS NOT NULL AND s.service = 'spotify' ORDER BY s.artist, s.key").fetchall()
by_artist = [[r["key"] for r in group][:9] for _, group in itertools.groupby(theirs, key=lambda r: r["artist"])]
for n, keys in enumerate(k for k in by_artist if len(k) >= 6):
    album, year = ALBUM_NAMES[n % len(ALBUM_NAMES)], f"{2010 + n % 15}-05-01"
    whole = len(keys) + n % 4  # (some lack a song or three)
    image = con.execute("SELECT image FROM song_releases WHERE song_key = ?", (keys[0],)).fetchone()[0]
    sql = "UPDATE song_releases SET album_id = ?, album = ?, released = ?, track = ?, tracks = ?, image = ? "
    for track, key in enumerate(keys, 1):
        con.execute(sql + "WHERE song_key = ?", (f"demo:album{n}", album, year, track, whole, image, key))

# ------------------------------------------------------------------ Open Stage: the songs that really play
# Ten songs anyone may use (tools/demo/songs: their licences are in songs.json), first in rick's Library. Written
# last, so the made-up library around them stays as it is.
OPEN, OPEN_LIST = Path(__file__).parent / "songs", "youtube:PLopenstage"
url = "https://www.youtube.com/playlist?list=PLopenstage"
con.execute("UPDATE lists SET position = position + 1")
con.execute("UPDATE sources SET position = position + 1 WHERE user_id = 1")
row = {"key": OPEN_LIST, "service": "youtube", "title": "Open Stage", "url": url, "position": 0, "playlist": 1}
write("lists", row | {"fetched": 1, "fetched_at": ago(12), "creator": "rick", "cover_url": cover("Open Stage")})
row = {"user_id": 1, "key": OPEN_LIST, "service": "youtube", "likes": 0, "url": url, "playlist": 1, "enabled": 1}
write("sources", row | {"position": 0, "added": ago(60 * 24 * 9)})
for n, s in enumerate(json.loads((OPEN / "songs.json").read_text())):
    song, path = f"youtube:open{n + 1}", f"{s['artist']}/{s['artist']} - {s['title']}.opus"
    placed = MUSIC / "tracks" / path
    placed.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(OPEN / f"{s['name']}.opus", placed)
    size, small = placed.stat().st_size, (OPEN / f"{s['name']}-small.jpg").read_bytes()
    row = {"key": song, "service": "youtube", "artist": s["artist"], "title": s["title"], "length": s["length"]}
    write("songs", row | {"file": path, "url": s["source"], "released": s["released"], "archived": 0, "close_match": 0})
    file = {"path": path, "duration": s["length"], "kbps": s["kbps"]}
    write("files", file | {"size": size, "mtime": unix_ago(60 * 24 * 9), "quality": "lossy-low"})
    write("loudness", file | {"lufs": s["lufs"]})
    release = {"song_key": song, "album_id": f"demo:{song}", "album": s["album"], "released": s["released"]}
    drawn = "data:image/jpeg;base64," + base64.b64encode(small).decode()
    write("song_releases", release | {"image": drawn, "how": "isrc", "checked": TODAY, "listed": "same"})
    row = {"list_key": OPEN_LIST, "song_key": song}
    write("list_songs", row | {"position": n, "added": ago(60 * 24 * 9)})
    write("list_history", row | {"first_seen": TODAY, "last_seen": TODAY})
write("list_plays", {"user_id": 1, "list_key": OPEN_LIST, "played": ago(3)})
write("meta", {"key": "setup", "value": "done"}, "INSERT OR REPLACE")
con.commit()

# ------------------------------------------------------------------ contract: what the scenes rely on
q = lambda sql, *a: con.execute(sql, a).fetchone()  # noqa: E731
rick = [r[0] for r in con.execute("SELECT key FROM sources WHERE user_id = 1")]
problems = []
if q("SELECT count(*) FROM list_songs WHERE list_key = 'spotify:playlist:demo1'")[0] < 300:
    problems.append("the list scene's NCS Releases has fewer than 300 songs")
marks = ", ".join("?" * len(rick))
on_lists = f"(SELECT count(*) FROM list_songs ls WHERE ls.song_key = s.key AND ls.list_key IN ({marks}))"
for name, fmt, _, copy, other in UPLOADS:  # each upload meets the song its outcome needs
    artist, _, title = (other or name).partition(" - ")
    sql = f"SELECT s.file, f.quality, f.kbps, s.isrc, {on_lists} FROM songs s LEFT JOIN files f ON f.path = s.file"
    row = q(f"{sql} WHERE s.artist = ? AND s.title = ?", *rick, artist, title)
    has = "" if not row or not row[0] else "FLAC" if row[1] == "lossless" else f"{row[2]} kbps"
    if not row or not row[4] or has != copy:
        problems.append(f"upload: {artist} - {title} must be on one of rick's lists, {copy or 'missing'}")
        continue
    made = (UPLOADED / f"{name}.{EXT[fmt]}").exists() and q("SELECT 1 FROM refs WHERE isrc = ?", row[3])
    if not (FAST or made):
        problems.append(f"upload: {name}.{EXT[fmt]} or its release's preview was not made")
pending = q(
    "SELECT count(*) FROM events e WHERE e.id = ? AND NOT EXISTS (SELECT 1 FROM review_decisions d "
    "WHERE d.event_id = e.id)",
    fade_ev["id"],
)[0]
if not pending or not (FAST or fade_file.exists()):
    problems.append("review: the Perfect match download (Fade) must wait, its file on disk")
days = q("SELECT julianday(max(ts)) - julianday(min(ts)), count(DISTINCT ts) FROM snapshots")
if days[0] < DAYS - 1:
    problems.append(f"the history covers {days[0]:.1f} days, not {DAYS}")
by_ts = "FROM snapshots WHERE metric = ? AND key LIKE ? GROUP BY ts ORDER BY ts"
files_then = [r[0] for r in con.execute(f"SELECT sum(value) {by_ts}", ("library_files", "%"))]
wanted_then = [r[0] for r in con.execute(f"SELECT sum(value) {by_ts}", ("user_songs_wanted", "1"))]
flac = "sum(value * (key = '1:lossless')) / sum(value)"
flac_then = [r[0] for r in con.execute(f"SELECT {flac} {by_ts}", ("user_songs_by_quality", "1:%"))]
if files_then[0] < 0.75 * files_then[-1]:
    problems.append("library: the history must start with an established library, not fill one from nothing")
if wanted_then[0] > 0.92 * wanted_then[-1]:
    problems.append("library: rick's lists must grow in the history (the steps the songs graph shows)")
if not 0.83 < flac_then[0] < flac_then[-1] < 0.93:
    problems.append(f"library: rick's FLAC share must be plausible and rise: {flac_then[0]:.1%} to {flac_then[-1]:.1%}")

print(
    "songs",
    q("SELECT count(*) FROM songs")[0],
    "wanted",
    q("SELECT count(*) FROM wanted")[0],
    "files",
    q("SELECT count(*), round(sum(size) / 1e9, 1) FROM files")[:],
    "snapshots",
    days[1],
)
print("quality", [tuple(r) for r in con.execute("SELECT quality, count(*) FROM files GROUP BY quality")])
con.close()
for problem in problems:
    print("contract:", problem, file=sys.stderr)
sys.exit(1 if problems else 0)
