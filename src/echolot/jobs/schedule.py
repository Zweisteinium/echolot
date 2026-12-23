"""When the jobs run: per job minutes between starts, fixed local times ("20:30", "sat,sun 15:00") or off,
stored as the settings section 'schedule'.

A job is due when its interval has passed since its last start, or a fixed time has passed since it; a
fixed-time run that could not start within LATE (Soulseek busy, Echolot down) is dropped. A job never runs twice
at once: one due while it runs starts when it ends. Resources and priorities: worker.py.

How often: at least FLOOR minutes apart, and a third of the job's last run (least). The settings warn (advice)
when runs would come back to back, so often that a service may throttle or block this server (PACE), or so seldom
that songs wait long.
"""

import itertools
import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from echolot.settings import options
from echolot.settings.sources import ConfigError

SECTION = "schedule"  # settings section: {job: minutes | ["HH:MM", ...] | null}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
LATE = timedelta(hours=6)
FLOOR = 1  # minutes: the least between two runs of any job

Rule = int | list[str] | None  # minutes, ["20:30", "sat,sun 15:00"], or off


@dataclass(frozen=True)
class JobInfo:
    name: str
    label: str
    resource: str  # jobs sharing one run one at a time (web: the home IP)
    default: Rule
    help: str  # one line, under its name
    details: str  # how it works, behind the info button
    priority: int = 0  # a lower one gives way to a higher one of its resource (worker.py)
    started_by: str = ""  # the job that starts it (no schedule of its own)
    beside: bool = False  # starts beside a lower one; makes it give way only from Run.claim on


JOBS = [
    JobInfo("sync", "Spotify playlists", "spotify", 3,
            "Checks your Spotify playlists. New songs start the search.",
            "Asks Spotify what changed and reads only those playlists, a few requests a run. New songs start New songs "
            "search.", priority=3),
    JobInfo("search_new", "New songs search", "soulseek", None,
            "Searches the new songs of your playlists and the artists you follow.",
            "Looks in your library first: the same recording is linked, not downloaded. Then searches Soulseek, FLAC "
            "first, and checks each download's length, tags and audio. Doubtful ones wait in Review. Songs Soulseek "
            "lacks go to the YouTube and SoundCloud search. Your playlists' songs come first.", priority=3,
            started_by="Spotify, YouTube and Deezer playlists, and followed artists"),
    JobInfo("soundcloud", "New SoundCloud songs", "web", 5,
            "Checks your SoundCloud playlists and downloads new songs.",
            "Asks SoundCloud what changed and reads only those playlists, each at least hourly. Downloads the "
            "uploader's own file where allowed, else the stream. A recording the library has is linked, not kept "
            "twice. Likes ask you about uploads longer than 12 minutes before downloading them.",
            priority=3, beside=True),
    JobInfo("youtube", "YouTube playlists", "web", 30,
            "Reads your YouTube playlists and Liked Music. New songs start the search.",
            "YouTube reports no changes, so each playlist is read in full: a public one as nobody, a private one and "
            "Liked Music with your YouTube Music login. New songs get Spotify's names, ISRC and "
            "length where Spotify has them, and are searched like Spotify songs. Likes take the songs and ask you "
            "about the rest. Videos that no longer play stay in the playlist and show under Availability. A song "
            "leaves a playlist once two reads agree.", priority=3, beside=True),
    JobInfo("deezer", "Deezer playlists", "web", 15,
            "Reads your Deezer playlists. New songs start the search.",
            "Asks Deezer whether each public playlist changed and reads only those. Its songs come with their ISRC "
            "and are searched like Spotify songs. Private playlists can't be read: Deezer takes no new apps.",
            priority=3, beside=True),
    JobInfo("artists", "Followed artists", "web", 180,
            "Checks the artists you follow for new releases. New songs start the search.",
            "Asks Deezer how many releases each artist has and reads their releases again only when that changed, "
            "and once a week. Deezer files artists of one name together, so each release must also be the "
            "artist's on Spotify, by barcode or by a song's ISRC. The rest waits for you. Where MusicBrainz knows "
            "the artist, it checks that Echolot picked the right one on Spotify. A new release's songs "
            "come in like a playlist's. Your own playlists' songs are searched first, then the artists' songs, a "
            "batch at a time. It also looks at the artists you follow on Spotify, offered to you under Artists.",
            priority=3, beside=True),
    JobInfo("fallback", "YouTube & SoundCloud search", "web", 120,
            "Searches YouTube and SoundCloud for songs Soulseek lacks.",
            "Tries the song's own video, the release's audio on YouTube, a YouTube search, then SoundCloud. The "
            "first result that passes the checks is filed. One of another length waits in Review. Each song at most "
            "once a week, or a day later when a site failed. The result is lossy, so FLAC upgrade keeps looking.", priority=2),
    JobInfo("sweep", "Missing songs", "soulseek", ["20:00", "sat,sun 15:00"],
            "Searches Soulseek again for songs found nowhere.",
            "Runs at Soulseek's busiest hours. Each song daily, weekly after 7 misses. After 2 misses the search "
            "terms get looser, after 4 looser still.", priority=2),
    JobInfo("upgrade", "FLAC upgrade", "soulseek", ["14:00", "20:30"],
            "Looks for genuine FLACs of your lossy songs.",
            "Searches Soulseek for FLACs only, for songs whose file is lossy or a fake FLAC. Each song 12 h, 1 day "
            "and 2 days after its last search, then every 3 days. A genuine FLAC replaces the file. One that sounds "
            "unlike your copy waits in Review.", priority=1),
    JobInfo("upgrade_all", "FLAC upgrade, all songs", "soulseek", None,
            "Every lossy song at once. Start it with All songs.",
            "Searches a FLAC for every lossy song, however recently searched. Makes way for other Soulseek jobs and "
            "goes on after them. Off on the schedule."),
    JobInfo("covers", "Covers from your playlists", "pictures", None,
            "Gives files their song's cover. Start it with Add missing.",
            "New files get their cover when they are filed. This does the rest: the cover of the release on your "
            "playlists or the original one on Spotify or Deezer (Server settings, Files), the SoundCloud artwork, or "
            "the YouTube video's picture. Old pictures and tags are kept in cover-backups. Off on the schedule."),
    JobInfo("covers_all", "Covers, all files", "pictures", None,
            "Gives every file its song's cover again. Start it with Replace all.",
            "Like Add missing, for every file. One request per song, so it takes hours. Off on the schedule."),
    JobInfo("covers_release", "Covers after the switch", "pictures", None,
            "Gives the files the cover of the release the Covers switch chose.",
            "Only the files whose cover or album name the switch changes, about one request per song. Old pictures "
            "and tags are kept in cover-backups.", started_by="the Covers switch in Files"),
    JobInfo("filetags", "File tags", "pictures", None,
            "Keeps each file's own tags and cleans what players show, as set in Files.",
            "Saves each file's tags once, as they came, then gives the files the File tags setting: cleaned, reset "
            "to release info, or back as they came. Only files of songs Echolot tags. A few files a second.",
            started_by="the File tags setting in Files, and new files"),
    JobInfo("availability", "Availability check", "catalog", ["05:30"],
            "Checks whether your playlists' songs still play.",
            "Asks Spotify and SoundCloud about every song, 50 at a time: does it play, as another release, or not at "
            "all. What changed shows under Availability. Songs Spotify stopped playing are searched first.", priority=1),
    JobInfo("library", "Library upkeep", "local", 5,
            "Rescans the library, applies Review decisions, writes the playlists.",
            "Reads new and changed files, applies decisions once their undo time is over, matches songs to files and "
            "writes one Navidrome playlist per playlist. Hearts liked songs in Navidrome. Deletes replaced files "
            "after 30 days. Backs up the database once a day."),
    JobInfo("existing", "Your music folder", "existing", 60,
            "Finds your songs in your music folder.",
            "Reads the new and changed files in the folder set in Server settings, by their tags. Echolot never "
            "changes a file there. A song found there is not downloaded. Beside Echolot, its playlist plays your "
            "file. Copy, Echolot files a copy of its own and keeps it like a download. Off until a folder is set."),
    JobInfo("lossy", "Lossy check", "audio", None,
            "Checks your FLACs for a lossy source. Start it with Check FLACs.",
            "Runs the two checks every download gets: the spectrum and lossprint. A few seconds per file, at low "
            "priority. A fake FLAC counts as lossy, so FLAC upgrade looks for a better one. Off on the schedule."),
    JobInfo("genres", "Genres and BPM", "genres", None,
            "Hears the files not heard yet. Off unless switched on in Server settings.",
            "The analysis container listens to each file once, about 40 s of CPU time a song. New files are heard "
            "right after they arrive, outside this job. It takes the rest, a few at a time. Echolot stores what it "
            "heard and judges the genre and the tempo from it. A changed setting judges the songs again without "
            "listening again.",
            started_by="Library upkeep, while files wait"),
    JobInfo("loudness", "Even volume", "audio", None,
            "Measures how loud each file is, so the player can even it out.",
            "Reads each file once, about half a second at the lowest priority, and notes its loudness. The files "
            "stay as they are. The player turns loud songs down to the level of the others. Each device can "
            "switch that off in the player settings.", started_by="Library upkeep, while files wait"),
    JobInfo("lyrics", "Lyrics", "pictures", 60,
            "Adds lyrics from LRCLIB, synced where it has them.",
            "Keeps only lyrics that surely are the song's: same artist, title and version, as long as the file. They "
            "are embedded in the file, so Navidrome and other players show them. A new song gets them as it "
            "arrives. This job does the rest. A file's own lyrics stay. Songs without lyrics are asked again after "
            "a month."),
    JobInfo("faces", "Artist pictures", "web", 60,
            "Finds pictures of the artists in your library nobody follows.",
            "Looks up 10 artists a run on Deezer, those with the most songs first. An artist of their name counts "
            "only when their most played songs there share songs with yours. Without that proof none is shown. "
            "Each artist is asked again after 30 days. Opening an artist's page looks them up at once."),
    # not on the Jobs page, so never scheduled (rules)
    JobInfo("bandcamp", "Bandcamp offers", "web", None,
            "Finds Bandcamp offers of your lossy SoundCloud songs.",
            "Reads the Bandcamp page a SoundCloud song links to. Its price goes to the Buy page, a free FLAC is "
            "filed with the usual checks. One page every 2 s.", started_by="New SoundCloud songs"),
    JobInfo("hypeddit", "Free downloads", "web", None,
            "Gets the Hypeddit free downloads of your lossy SoundCloud songs.",
            "Downloads each file directly, without clicking through its page, one every 2 s, and files it like any "
            "download. Downloads that ask for an email use the address in Settings.", started_by="the Buy page"),
    # not on the Jobs page either
    JobInfo("discogs", "Discogs check", "web", None,
            "Finds the releases of a playlist that Discogs lacks.",
            "Looks up each release on Discogs, about one a second, and on Beatport for what to submit. Nothing is "
            "submitted.", started_by="Check on the Discogs page"),
    JobInfo("export", "Downloads", "export", None,
            "Makes the zips of playlists to download.",
            "Encodes each playlist's songs in the format asked, at the lowest priority and with as many encoders as "
            "the CPU share in the settings allows. Files already in that format are taken as they are.",
            started_by="Download on a playlist's page"),
]  # fmt: skip
BY_NAME = {j.name: j for j in JOBS}


@dataclass(frozen=True)
class Pace:
    """What a job risks when its runs come less than `fast` minutes apart, and what waits when they come more
    than `slow` minutes apart ({gap}: that time). 0: nothing worth a word."""

    fast: int = 0
    risk: str = ""
    slow: int = 0
    late: str = ""


# the risks as the services state them (2026-12): SoundCloud's public API allows 500 likes requests a day (the web
# API Echolot reads publishes no limits); YouTube about 1,000 page requests an hour without a login (yt-dlp's
# wiki), then blocks the IP for hours or longer; the Soulseek server bans for 30 minutes for repeated searches;
# Spotify publishes no limits, counts each item of a request against its quota and has locked apps out for up to
# two days. Spotify lists, Deezer (50 requests in 5 s) and the jobs whose songs wait their turn (fallback, sweep,
# upgrade, lyrics) ask too little to risk anything
LIKES = (
    "This asks for your SoundCloud likes over 500 times a day. SoundCloud's public API allows 500, the web API "
    "Echolot reads publishes no limit."
)
PAGES = (
    "Each run reads every playlist in full. YouTube blocks a server that asks too much (about 1,000 pages an hour "
    "without a login), and the YouTube search with it."
)
QUOTA = (
    "Each run asks Spotify about every song, and Spotify counts each song against its quota. It publishes no "
    "limits, and has locked apps out for up to two days."
)
REPEAT = "Each run searches every lossy song again. Soulseek bans for 30 minutes when searches repeat quickly."
COVERS = "Each run asks for every song's cover, one request each. Better off, and started by hand."
ADDED = "A song added on {} comes in up to {{gap}} later."
WAITED = "A run every {gap} searches all that waited, so it takes long."
PACE = {
    "sync": Pace(slow=60, late=ADDED.format("Spotify")),
    "soundcloud": Pace(3, LIKES, 60, ADDED.format("SoundCloud")),
    "youtube": Pace(10, PAGES, 180, ADDED.format("YouTube")),
    "deezer": Pace(slow=180, late=ADDED.format("Deezer")),
    "artists": Pace(slow=1440, late="A new release comes in up to {gap} after it came out."),
    "library": Pace(slow=60, late="New files, Review decisions and playlists wait up to {gap}."),
    "fallback": Pace(slow=1440, late="Songs Soulseek lacks wait up to {gap} for YouTube and SoundCloud."),
    "sweep": Pace(slow=2880, late="Songs are due daily. " + WAITED),
    "upgrade": Pace(slow=1440, late="Songs are due again 12 h after a search. " + WAITED),
    "upgrade_all": Pace(1440, REPEAT),
    "availability": Pace(360, QUOTA, 10080, "Songs that stopped playing show up to {gap} late."),
    "covers_all": Pace(10080, COVERS),
    "lyrics": Pace(slow=10080, late="Songs without lyrics wait up to {gap} for them."),
    "existing": Pace(slow=1440, late="New files in your music folder wait up to {gap} to be found."),
}
STEPS = {  # each job's short name inside its task
    "sync": "Spotify",
    "search_new": "Soulseek search",
    "soundcloud": "SoundCloud",
    "youtube": "YouTube",
    "deezer": "Deezer",
    "artists": "Artists",
    "sweep": "Soulseek",
    "fallback": "YouTube & SoundCloud",
    "upgrade": "Scheduled",
    "upgrade_all": "All songs",
    "library": "",
    "covers": "Add missing",
    "covers_all": "Replace all",
    "covers_release": "After the switch",
    "filetags": "",
    "availability": "",
    "lossy": "Lossy check",
    "existing": "",
    "genres": "",
    "lyrics": "",
    "faces": "",
}


@dataclass(frozen=True)
class Task:
    """A card of the jobs page: its jobs (steps), buttons (label, jobs started, hover text) and `about`, its
    info card. `group`: getting music (first, the sidebar's next job), or a GROUPS heading."""

    name: str
    label: str
    help: str
    jobs: tuple[str, ...]
    buttons: tuple[tuple[str, tuple[str, ...], str], ...]
    group: str = "music"
    about: str = ""
    confirm: dict[str, str] = field(default_factory=dict)  # button label -> question first


# the jobs page's headings after the tasks that get music: (label, lead)
UPKEEP = "These keep Echolot in step with your music folder and the services. Nothing to do unless one fails."
GROUPS = {"files": ("Files", "Lyrics, covers and tags for your files."), "upkeep": ("Upkeep", UPKEEP)}
TASKS = [
    Task(
        "new",
        "New songs",
        "Checks your playlists and gets their new songs.",
        ("sync", "soundcloud", "youtube", "deezer", "artists", "search_new"),  # tile order
        (("Check now", ("sync", "youtube", "soundcloud", "deezer", "artists"), "Check all your playlists now"),),
        about="Spotify and SoundCloud are asked every few minutes, Deezer and YouTube less often, the artists you follow every few hours. A song the library has is linked. Others come from Soulseek as FLAC where possible, else from YouTube or SoundCloud. Doubtful downloads wait in Review.",
    ),
    Task(
        "missing",
        "Missing songs",
        "Searches songs found nowhere again.",
        ("fallback", "sweep"),
        (("Search all now", ("sweep", "fallback"), "Search every missing song now"),),
        about="Soulseek at its busiest hours, YouTube and SoundCloud every few hours. Each song daily at first, then weekly, with looser terms the longer it is missing.",
    ),
    Task(
        "upgrade",
        "FLAC upgrade",
        "Looks for genuine FLACs of your lossy songs.",
        ("upgrade", "upgrade_all", "lossy"),
        (
            ("Run now", ("upgrade",), "Search the next batch now"),
            ("All songs", ("upgrade_all",), "Search every lossy song now"),
            ("Check FLACs", ("lossy",), "Check the FLACs not checked yet for a lossy source"),
        ),
        about="Lossy songs are searched on Soulseek a few times a day, soon after they came and then less often. A FLAC found replaces your copy. Check FLACs finds FLACs made from a lossy file. They count as lossy and get an upgrade too.",
    ),
    Task(
        "library",
        "Library upkeep",
        "Rescans the library, applies Review decisions, writes the playlists.",
        ("library",),
        (("Run now", ("library",), "Rescan the library now"),),
        group="upkeep",
        about="Keeps Echolot in step with the music folder, applies Review decisions and writes a Navidrome playlist for every playlist. Once a day it backs up the database.",
    ),
    Task(
        "existing",
        "Your music folder",
        "Finds your songs in your music folder.",
        ("existing",),
        (("Run now", ("existing",), "Read your music folder now"),),
        group="upkeep",
        about="Reads the folder set in Server settings by the files' tags, and never changes a file there. A song of your playlists found there is not downloaded. It plays from your file, or Echolot copies it into its own folder, as set.",
    ),
    Task(
        "availability",
        "Availability check",
        "Checks whether your playlists' songs still play.",
        ("availability",),
        (("Run now", ("availability",), "Check every song now"),),
        group="upkeep",
        about="Once a day every song is checked at its source. What changed shows under Availability.",
    ),
    Task(
        "faces",
        "Artist pictures",
        "Finds pictures of the artists nobody follows.",
        ("faces",),
        (("Run now", ("faces",), "Look up the next artists now"),),
        group="upkeep",
        about="The artists with the most songs in your library are looked up on Deezer, a few each hour. A picture shows only when their songs there prove it is them.",
    ),
    Task(
        "lyrics",
        "Lyrics",
        "Adds lyrics from LRCLIB, synced where it has them.",
        ("lyrics",),
        (("Run now", ("lyrics",), "Look for lyrics now"),),
        group="files",
        about="Embeds each song's lyrics when they surely are the song's, so Navidrome and other players show them. Synced lyrics scroll along. A new song gets them as it arrives. A file's own lyrics stay.",
    ),
    Task(
        "covers",
        "Covers from your playlists",
        "Gives every file its song's cover.",
        ("covers", "covers_all", "covers_release"),
        (
            ("Add missing", ("covers",), "Files not done yet"),
            ("Replace all", ("covers_all",), "Every file again. Takes hours."),
        ),
        group="files",
        about="The cover of the release on your playlists or the original one on Spotify or Deezer (Server settings, Files), the SoundCloud artwork, or the YouTube video's picture, in place of the uploader's. The old pictures are kept.",
        confirm={
            "Replace all": "Check the cover of every file again? This takes hours. Covers that are right already stay."
        },
    ),
    Task(
        "filetags",
        "File tags",
        "Keeps each file's own tags and cleans what players show.",
        ("filetags",),
        (("Run now", ("filetags",), "Save new files' tags and apply the setting now"),),
        group="files",
        about="Each file's tags are saved once, as they came. Then the files get the File tags setting from Server settings: kept as they came, cleaned of what players show wrongly, or reset to release info. Switching back to Keep puts everything back.",
    ),
    Task(
        "loudness",
        "Even volume",
        "Measures how loud each file is, so songs play equally loud.",
        ("loudness",),
        (("Run now", ("loudness",), "Measure the files not measured yet"),),
        group="files",
        about="Each file is measured once, about half a second a song, and stays as it is. The player turns loud songs down to the level of the others. Each device can switch that off in the player settings.",
    ),
    Task(
        "genres",
        "Genres and BPM",
        "Hears each file's genre and tempo, when switched on.",
        ("genres",),
        (("Run now", ("genres",), "Hear the files not heard yet now"),),
        group="files",
        about="Switched on in Server settings. An extra container listens to each file once with audio models, about 40 s of CPU time a song. Echolot keeps what it heard, so another setting or a better model judges the songs again in seconds. New files are heard as they arrive.",
    ),
]
TASK_OF = {job: t for t in TASKS for job in t.jobs}

TIME = re.compile(r"(?:([a-z,\s]+?)\s+)?(\d{1,2}):(\d\d)")


def parse_time(entry: str) -> tuple[set[int] | None, int, int]:
    """'sat,sun 15:00' -> ({5, 6}, 15, 0); ConfigError if invalid."""
    m = TIME.fullmatch(entry.strip().lower())
    if not m or int(m.group(2)) > 23 or int(m.group(3)) > 59:
        raise ConfigError(f"'{entry}' is not a time like 20:30 or sat,sun 15:00.")
    days = None
    if m.group(1):
        names = [d.strip() for d in m.group(1).split(",") if d.strip()]
        if not names or any(d not in DAYS for d in names):
            raise ConfigError(f"'{entry}': days are mon, tue, wed, thu, fri, sat, sun.")
        days = {DAYS.index(d) for d in names}
    return days, int(m.group(2)), int(m.group(3))


def normalise(entry: str) -> str:
    days, h, m = parse_time(entry)
    prefix = ",".join(DAYS[d] for d in sorted(days)) + " " if days else ""
    return f"{prefix}{h:02d}:{m:02d}"


def gaps(rule: Rule) -> tuple[int, int] | None:
    """The shortest and the longest time between two runs of a rule, in minutes (fixed times: over a week);
    None when off."""
    if rule is None:
        return None
    if isinstance(rule, int):
        return rule, rule
    week = set()
    for days, h, m in map(parse_time, rule):
        week |= {d * 1440 + h * 60 + m for d in (range(7) if days is None else days)}
    points = sorted(week)
    between = [b - a for a, b in itertools.pairwise(points)] + [points[0] + 7 * 1440 - points[-1]]
    return min(between), max(between)


def took(con: sqlite3.Connection) -> dict[str, float]:
    """How long each job's last run took that went well, in minutes."""
    rows = con.execute("SELECT name, started, finished FROM jobs WHERE ok = 1 AND started AND finished")
    spans = {n: datetime.fromisoformat(b) - datetime.fromisoformat(a) for n, a, b in rows}
    return {n: span.total_seconds() / 60 for n, span in spans.items()}


def least(last: float | None) -> int:
    """The fewest minutes between two runs of a job whose last run took `last` minutes: a third of it (the next
    run then is due when this one is a third done, and starts as it ends), at least FLOOR."""
    return max(FLOOR, math.ceil((last or 0) / 3))


def minutes(m: float) -> str:
    """'45 min', '2.5 h', '3 d'."""
    if m < 60:
        return f"{max(round(m), 1)} min"
    return f"{m / 60:.1f}".removesuffix(".0") + " h" if m < 1440 else f"{m / 1440:.1f}".removesuffix(".0") + " d"


def check(job: JobInfo, rule: Rule, last: float | None) -> None:
    """ConfigError when the runs of `rule` come less than least() apart."""
    span, floor = gaps(rule), least(last)
    if span and span[0] < floor:
        why = f"Its last run took {minutes(last)}, so runs" if last and floor > FLOOR else "Runs"
        raise ConfigError(f"{why} at least {minutes(floor)} apart.")


def changed(job: JobInfo, rule: Rule, last: float | None) -> None:
    """check() for a rule being saved: ConfigError naming the job."""
    try:
        check(job, rule, last)
    except ConfigError as err:
        raise ConfigError(f"{job.label}: {str(err)[0].lower()}{str(err)[1:]}") from err


def advice(job: JobInfo, rule: Rule, last: float | None) -> str:
    """A word on how often a job runs, or '': back to back (its last run took longer than the time between
    two), so often that a service may throttle or block (PACE), or so seldom that songs wait long."""
    span, pace = gaps(rule), PACE.get(job.name, Pace())
    if span is None:
        return ""
    if last and last >= 1 and last > span[0]:
        return f"Its last run took {minutes(last)}, so it would run back to back."
    if span[0] < pace.fast:
        return pace.risk
    if pace.slow and span[1] > pace.slow:
        return pace.late.format(gap=minutes(span[1]))
    return ""


def parse_when(text: str, job: JobInfo) -> Rule:
    """Settings form value: '30' (minutes), '20:00; sat,sun 15:00' (times) or 'off' / '' / '0'."""
    text = text.strip().lower()
    if text in ("", "off", "0"):
        return None
    if text.isdigit():
        if int(text) < FLOOR:
            raise ConfigError(f"At least {FLOOR} minute between runs, or off.")
        return int(text)
    return [normalise(t) for t in text.split(";") if t.strip()]


def describe(rule: Rule) -> str:
    """'every 30 min', '20:00; sat,sun 15:00' or 'off'."""
    return "off" if rule is None else f"every {minutes(rule)}" if isinstance(rule, int) else "; ".join(rule)


def when_text(rule: Rule) -> str:
    """The form value for a rule."""
    if rule is None:
        return "off"
    return str(rule) if isinstance(rule, int) else "; ".join(rule)


def _rule(value: object, job: JobInfo) -> Rule:
    """A stored rule, with the defaults for anything invalid."""
    if value is False or value == 0 or value is None:
        return None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return max(int(value), FLOOR)
    times = value.get("at") if isinstance(value, dict) else value
    if isinstance(times, list):
        try:
            return [normalise(str(t)) for t in times] or job.default
        except ConfigError:
            return job.default
    return job.default


def rules(con: sqlite3.Connection) -> dict[str, Rule]:
    """The rule per job (the default where none is stored); a job of no task is never scheduled."""
    stored = options.raw(con, SECTION)
    stored = stored if isinstance(stored, dict) else {}
    out = {j.name: _rule(stored[j.name], j) if j.name in stored else j.default for j in JOBS}
    return {name: rule if name in TASK_OF else None for name, rule in out.items()}


def scheduled(values: dict[str, Rule]) -> dict[str, Rule]:
    """The rules of the jobs of a task: what the settings and echolot.yml show."""
    return {name: rule for name, rule in values.items() if name in TASK_OF}


def parse_rules(data: object) -> dict[str, Rule]:
    """Rules in the file format (echolot.yml: minutes, {at: [...]} or off), strictly checked."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError("schedule must be a mapping of job: minutes, {at: [...]} or off.")
    out: dict[str, Rule] = {}
    for name, value in data.items():
        job = BY_NAME.get(name) if name in TASK_OF else None
        if job is None:
            raise ConfigError(f"schedule: unknown job '{name}' ({', '.join(TASK_OF)}).")
        if value is False or value is None or value == "off":
            out[name] = None
        elif isinstance(value, int) and not isinstance(value, bool):
            out[name] = parse_when(str(value), job)
        elif isinstance(value, dict) and set(value) == {"at"} and isinstance(value["at"], list):
            out[name] = [normalise(str(t)) for t in value["at"]] or None
        else:
            raise ConfigError(f"schedule.{name}: minutes, {{at: [...]}} or off.")
    return out


def file_form(values: dict[str, Rule]) -> dict[str, object]:
    """Rules as echolot.yml writes them: minutes, {at: [...]} or off."""
    return {
        name: {"at": rule} if isinstance(rule, list) else ("off" if rule is None else rule)
        for name, rule in values.items()
    }


def store(con: sqlite3.Connection, values: dict[str, Rule]) -> None:
    """Check and store rules (jobs not in `values` keep theirs); a changed one comes no closer than least() to
    its last run. No commit."""
    now, last = rules(con), took(con)
    for j in JOBS:
        v = values.get(j.name)
        if isinstance(v, list):
            for t in v:
                parse_time(t)
        if j.name in values and v != now.get(j.name):
            changed(j, v, last.get(j.name))
    new = {**now, **{k: v for k, v in values.items() if k in TASK_OF}}
    options.put_raw(con, SECTION, new)


def save(con: sqlite3.Connection, values: dict[str, Rule]) -> None:
    with con:
        store(con, values)


def last_point(times: list[str], now: datetime) -> datetime | None:
    """The most recent scheduled moment at or before now."""
    parsed = [parse_time(t) for t in times]
    for back in range(8):
        day = (now - timedelta(days=back)).replace(second=0, microsecond=0)
        hits = [day.replace(hour=h, minute=m) for days, h, m in parsed if days is None or day.weekday() in days]
        hits = [t for t in hits if t <= now]
        if hits:
            return max(hits)
    return None


def next_time(times: list[str], after: datetime) -> datetime | None:
    """The first scheduled moment after `after`."""
    parsed = [parse_time(t) for t in times]
    for ahead in range(8):
        day = (after + timedelta(days=ahead)).replace(second=0, microsecond=0)
        hits = [day.replace(hour=h, minute=m) for days, h, m in parsed if days is None or day.weekday() in days]
        hits = [t for t in hits if t > after]
        if hits:
            return min(hits)
    return None


def due(rule: Rule, last: datetime | None, now: datetime) -> bool:
    if rule is None:
        return False
    if isinstance(rule, int):
        return last is None or now - last >= timedelta(minutes=rule)
    point = last_point(rule, now)
    return point is not None and (last is None or last < point) and now - point <= LATE


def next_run(rule: Rule, last: datetime | None, now: datetime) -> datetime | None:
    """When the job runs next: a moment at or before now while it is due but has not started (it waits for its
    resource, web/jobs shows by what)."""
    if rule is None:
        return None
    if isinstance(rule, int):
        return (last + timedelta(minutes=rule)) if last else now
    return last_point(rule, now) if due(rule, last, now) else next_time(rule, now)
