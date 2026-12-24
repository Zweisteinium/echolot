"""SQLite database: the schema (its version: PRAGMA user_version) and the migration steps (13 onwards)."""

import contextlib
import logging
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from echolot import locks

log = logging.getLogger(__name__)
VERSION = 79
SCHEMA = """
CREATE TABLE files (                -- audio files in the library
    path TEXT PRIMARY KEY,          -- relative to the library: <Artist>/<Artist> - <Title>.<ext>; ../<folder>/...: a
                                    -- file of your music folder beside it, read-only (library/existing.py)
    size INTEGER NOT NULL,
    mtime INTEGER NOT NULL,
    duration REAL NOT NULL,         -- seconds, 0 = unknown
    kbps INTEGER NOT NULL,
    quality TEXT,                   -- see catalog.QUALITY
    pages TEXT,                     -- JSON: the track pages in its source tags (jobs/soundcloud); NULL: not read since it changed
    tier TEXT                       -- the tier the pages count it in (catalog.TIERS: a fake FLAC in its source's)
);
CREATE TABLE lossy_sourced (        -- FLACs the lossy checks found to be made from lossy files (audio.judge)
    stem TEXT PRIMARY KEY,          -- files.path without extension
    source TEXT,                    -- estimated original, e.g. "~128 kbps", "AAC ~258 kbps"
    detected TEXT
);
CREATE TABLE lossy_checks (         -- the library FLACs' lossy checks (jobs/lossycheck)
    path TEXT PRIMARY KEY,          -- files.path
    size INTEGER NOT NULL,
    mtime INTEGER NOT NULL,
    md5 TEXT NOT NULL,              -- STREAMINFO's audio MD5 (a retag keeps it: not checked again)
    spectrum TEXT,                  -- audio.spectrum's result (JSON)
    lossprint TEXT,                 -- audio.lossprint's (JSON; null: not installed or off)
    verdict TEXT NOT NULL,          -- audio.judge: lossy, doubtful or ok
    checked TEXT NOT NULL
);
CREATE TABLE bandcamp (             -- a song's track on Bandcamp, linked from its SoundCloud page (jobs/bandcamp)
    song_key TEXT PRIMARY KEY,
    url TEXT NOT NULL,              -- the track's page
    artist TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0,
    price REAL,                     -- the least it sells for (0: name your price); NULL: not for sale
    currency TEXT NOT NULL DEFAULT '',
    free INTEGER NOT NULL DEFAULT 0,  -- a free download (no email asked): downloaded by the job
    result TEXT NOT NULL DEFAULT '',  -- what the free download came to (filed, not the song, ...)
    checked TEXT NOT NULL
);
CREATE TABLE origins (              -- where a file uploaded by hand came from (library/origin)
    song_key TEXT PRIMARY KEY,
    file TEXT NOT NULL,             -- the file it came with (another file of the song ends the note)
    kind TEXT NOT NULL,             -- free (the artist's free download), bought, elsewhere
    site TEXT NOT NULL DEFAULT '',  -- Hypeddit, Bandcamp, ...
    url TEXT NOT NULL DEFAULT '',
    since TEXT NOT NULL
);
CREATE TABLE free_links (           -- a song's free download outside Bandcamp, linked from its SoundCloud page
    song_key TEXT PRIMARY KEY,
    url TEXT NOT NULL,              -- '': none (looked at again only by hand)
    site TEXT NOT NULL DEFAULT '',  -- Hypeddit, Dropbox, ... (services/free_links)
    label TEXT NOT NULL DEFAULT '', -- the uploader's name for it on the buy button
    fetch INTEGER NOT NULL DEFAULT 0, -- a file Echolot downloads (else a gate, by hand)
    result TEXT NOT NULL DEFAULT '',  -- what the download came to (filed, not the song, ...)
    checked TEXT NOT NULL
);
CREATE TABLE short_links (          -- where a short link Echolot can't follow leads, as someone pasted it (Buy page)
    url TEXT PRIMARY KEY,           -- the short link, as https (services/short_links.find)
    target TEXT NOT NULL,           -- the page it opens: Bandcamp, a gate, Dropbox
    added TEXT NOT NULL
);
CREATE TABLE discogs (              -- a release of library songs and what Discogs lists of it (jobs/discogs)
    album TEXT PRIMARY KEY,         -- jobs/discogs.album_key: its first artist and title, as words
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    state TEXT NOT NULL,            -- listed (as a download), digital (only in other formats), missing
    found TEXT,                     -- JSON: the Discogs release found (listed, digital)
    store TEXT,                     -- JSON: its Beatport release (services/beatport); {}: none; NULL: not looked
    genre TEXT NOT NULL DEFAULT '', -- its songs' genre in Navidrome (the most common)
    checked TEXT NOT NULL
);
CREATE TABLE lists (                -- the followed lists as last fetched, once however many users follow one
    key TEXT PRIMARY KEY,           -- spotify:likes:<user id>, spotify:playlist:<id>, soundcloud:<path>
    service TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT,
    position INTEGER NOT NULL,
    playlist INTEGER NOT NULL DEFAULT 1,  -- shown as a playlist in the music server
    fetched INTEGER NOT NULL DEFAULT 1,   -- 0: not fetched yet
    cover_url TEXT,                 -- the list's picture at its source
    cover_file TEXT,                -- the cover_url saved next to its playlist file
    snapshot TEXT,                  -- Spotify: snapshot_id of the last listing
    fetched_at TEXT,                -- last successful listing
    creator TEXT                    -- who made the list at its source (Spotify's owner, YouTube's author)
);
CREATE TABLE songs (                -- every song of every list, once; kept when it leaves every list
    key TEXT PRIMARY KEY,           -- spotify:<track id>, soundcloud:<track id>
    service TEXT NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT NOT NULL DEFAULT '',
    length REAL NOT NULL DEFAULT 0,
    unavailable TEXT,               -- why the source cannot deliver it (greyed out, DRM)
    stem TEXT,                      -- SoundCloud: the library file it was downloaded as
    file TEXT,                      -- best library copy (files.path), NULL = missing
    artists TEXT,                   -- JSON list of all the song's artists (Spotify)
    link TEXT,                      -- JSON [artist, title]: the library song it is (review decision)
    close_match INTEGER NOT NULL DEFAULT 0,  -- the link is another version, taken as a close match in review
    url TEXT,                       -- SoundCloud: the track page it is downloaded from
    archived INTEGER NOT NULL DEFAULT 0,  -- SoundCloud: downloaded once
    isrc TEXT,                      -- Spotify: the recording's ISRC
    released TEXT,                  -- Spotify: its release's date (YYYY, YYYY-MM or YYYY-MM-DD)
    track INTEGER,                  -- Spotify: its number on that release, of `tracks`, on disc `disc`
    tracks INTEGER,
    disc INTEGER,
    artist_alias TEXT               -- Spotify: the artist's English name if it differs (祖堅 正慶: Masayoshi Soken),
                                    -- searched and matched as well; '' = checked, the same; NULL = not asked yet
);
CREATE TABLE song_uploads (         -- what a YouTube or SoundCloud song is as an upload (library/takes)
    song_key TEXT PRIMARY KEY,
    kind TEXT,                      -- release, official, version, known, upload (none of these); NULL: not judged
    video_title TEXT                -- YouTube: the title of the video (the song names are read from it)
);
CREATE TABLE song_releases (       -- a song's own release on Spotify, else Deezer (library/covers): its cover, and the
                                    -- album, date and track its file is tagged with; none: the list's release
    song_key TEXT PRIMARY KEY,
    album_id TEXT NOT NULL,
    album TEXT NOT NULL,
    released TEXT,
    track INTEGER,
    tracks INTEGER,
    disc INTEGER,
    image TEXT NOT NULL,            -- its cover's address
    how TEXT NOT NULL,              -- isrc, names (no own release under its ISRC: one by its names and length), or
                                    -- deezer (none on Spotify: Deezer's by its ISRC, album_id deezer:<id>)
    checked TEXT NOT NULL,          -- date
                                    -- listed: the list's release beside it: same, own (its artist's single or album:
                                    -- covers as listed take that one, options.Files), other (a compilation); NULL: not
                                    -- known. listed_image: its cover, as the pages show it where the file has it
    listed TEXT,
    listed_image TEXT
);
CREATE TABLE lyrics (               -- the library files' lyrics (library/lyrics)
    path TEXT PRIMARY KEY,          -- files.path
    song_key TEXT NOT NULL,         -- the song they were looked up as
    state TEXT NOT NULL,            -- synced, plain, instrumental (from LRCLIB), own (the file had some), none, unreadable,
                                    -- failed (LRCLIB failed: asked again the next day)
    source TEXT NOT NULL DEFAULT '',-- lrclib:<entry id>
    size INTEGER NOT NULL,          -- the file's size and mtime then (changed since: looked at again)
    mtime INTEGER NOT NULL,
    checked TEXT NOT NULL           -- date
);
CREATE TABLE tag_originals (        -- a library file's own tags, saved once (library/originals): what the File tags
                                    -- setting cleans comes back from here
    path TEXT PRIMARY KEY,          -- files.path; a retired file's: its place in the inbox (/music/inbox/...)
    taken TEXT NOT NULL,            -- when saved
    duration REAL,                  -- the file's length then (another one at that path since: saved again)
    tags BLOB NOT NULL,             -- zlib JSON (originals.snapshot): every field but the pictures
    release TEXT NOT NULL DEFAULT '',  -- the MusicBrainz release it says it is from, and its album name there
    album TEXT NOT NULL DEFAULT '', -- the album Echolot tags it with (originals.album_key), for the album facts
    mode TEXT NOT NULL DEFAULT '',  -- as it is cleaned: clean, reset; '': not (cleaning)
    facts INTEGER                   -- cleaning kept its album facts (originals.agrees)
);
CREATE INDEX tag_originals_album ON tag_originals(album);
CREATE INDEX tag_originals_release ON tag_originals(release);
CREATE TABLE list_songs (
    list_key TEXT NOT NULL REFERENCES lists(key) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    song_key TEXT NOT NULL REFERENCES songs(key),
    added TEXT,                     -- came into the list (UTC): the source's time, else when Echolot saw it
    PRIMARY KEY (list_key, position)
);
CREATE INDEX list_songs_song ON list_songs(song_key);
CREATE TABLE list_held (            -- a list's songs it does not take (library/takes): waiting for a choice, left out
    list_key TEXT NOT NULL REFERENCES lists(key) ON DELETE CASCADE,
    position INTEGER NOT NULL,      -- its place in the list, as list_songs.position (the two share the numbers)
    song_key TEXT NOT NULL REFERENCES songs(key),
    added TEXT,
    why TEXT NOT NULL,              -- long, unreleased (waiting for a choice); out, skip (left out by one, by the
                                    -- list's rule); wait (not judged yet)
    PRIMARY KEY (list_key, position)
);
CREATE INDEX list_held_song ON list_held(song_key);
CREATE TABLE list_rules (           -- which songs a list takes (library/takes); none: takes.default
    list_key TEXT PRIMARY KEY,
    takes TEXT NOT NULL,            -- songs (asking about the rest), strict (songs only), all; an artist: main, own, all
    longest INTEGER                 -- minutes: a longer upload is no song unless released; NULL: no limit
);
CREATE TABLE artist_releases (      -- the releases of the followed artists on Deezer, as last read (library/artists)
    artist TEXT NOT NULL,           -- Deezer's artist id
    release TEXT NOT NULL,          -- Deezer's album id
    title TEXT NOT NULL,
    kind TEXT NOT NULL,             -- album, ep, single, compile
    released TEXT,                  -- YYYY-MM-DD
    songs TEXT NOT NULL,            -- JSON: the release's songs of the artist (library/artists.of_release)
    upc TEXT,                       -- its barcode, as Deezer gives it ('': none); NULL: not read yet
    PRIMARY KEY (artist, release)
);
CREATE TABLE artist_songs (         -- a followed artist's songs beyond their own releases (library/artists)
    artist TEXT NOT NULL,           -- Deezer's artist id
    source TEXT NOT NULL,           -- deezer: another's release a search found; soundcloud: an upload of their profile
    id TEXT NOT NULL,               -- the track's id there
    theirs INTEGER NOT NULL,        -- 1: Deezer credits them on it, or their profile uploaded it; 0: checked, not theirs
    song TEXT,                      -- JSON as an artist_releases song, with its release; NULL when not theirs
    PRIMARY KEY (artist, source, id)
);
CREATE TABLE artist_settings (      -- a followed artist's SoundCloud profile and whether its uploads count (shared)
    artist TEXT PRIMARY KEY,        -- Deezer's artist id
    name TEXT,                      -- their name on Deezer (what a title part naming them says: artists.maker)
    soundcloud INTEGER NOT NULL DEFAULT 0,  -- 1: their uploads no release has come in too
    sc_id TEXT,                     -- their SoundCloud profile's id; NULL: none known
    sc_page TEXT,                   -- its address
    sc_name TEXT,
    sc_how TEXT,                    -- found (by their name and songs), link (a user pasted it), none (looked, not found)
    sc_uploads INTEGER,             -- its count of uploads when last read
    sc_read TEXT,                   -- when its uploads were last read (YYYY-MM-DD)
    sp_id TEXT,                     -- the same artist on Spotify, whose releases vouch for Deezer's (artists.checks)
    sp_name TEXT,
    sp_how TEXT,                    -- follow (followed there), link (pasted), found (shares their releases), none
                                    -- (no artist of their name on Spotify shares them), off (no Spotify app)
    sp_releases TEXT,               -- JSON: their releases there, others' with them on too (spotify.artist_releases)
    sp_count INTEGER,               -- how many Spotify listed (a new count reads them again)
    sp_read TEXT,                   -- when they were read (YYYY-MM-DD)
    sp_picture TEXT,                -- their picture there as shown (empty if none and NULL before it was asked)
                                    -- (no comma in this comment: SQLite drops the next column up to one)
    mb_id TEXT,                     -- their artist on MusicBrainz (of their Deezer page, else of the Spotify one)
    mb_how TEXT,                    -- what MusicBrainz says of the two: same, apart, several, one, none
    mb_spotify TEXT,                -- the Spotify artist MusicBrainz links to their Deezer page, when not theirs
    mb_read TEXT                    -- when MusicBrainz was asked (YYYY-MM-DD)
);
CREATE TABLE artist_pictures (      -- the platform whose picture an artist shows, as a user chose it (shared): else
    artist TEXT PRIMARY KEY,        -- Spotify's, else Deezer's (library/artists.pictures). Deezer's artist id
    source TEXT NOT NULL,           -- spotify, deezer, apple, soundcloud
    picture TEXT NOT NULL,          -- its picture there as the pages show it (about 600 px), as last seen
    full TEXT NOT NULL,             -- the largest there
    chosen TEXT NOT NULL            -- when
);
CREATE TABLE named_artists (        -- the artist on Deezer of a name nobody follows, where their top songs there share
    key TEXT PRIMARY KEY,           -- songs with the library's of that name (library/named): rules.artist_key
    deezer_id TEXT,                 -- NULL: no proof (none of that name, or none or several sharing songs)
    picture TEXT,                   -- Deezer's picture of them
    checked TEXT NOT NULL           -- when (local time): asked again after 30 days
) WITHOUT ROWID;
CREATE TABLE artist_isrcs (         -- whether Spotify credits a followed artist's Spotify artist on a recording
    artist TEXT NOT NULL,           -- Deezer's artist id
    isrc TEXT NOT NULL,             -- as recordings.isrc_key
    theirs INTEGER NOT NULL,        -- 1: Spotify credits them on it; 0: it doesn't, or has no such recording
    checked TEXT NOT NULL,          -- YYYY-MM-DD
    credits TEXT,                   -- JSON: the artists Spotify credits on it, id: name
    PRIMARY KEY (artist, isrc)
);
CREATE TABLE spotify_profiles (     -- other profiles on Spotify of a followed artist's name (library/artists.verdict)
    id TEXT PRIMARY KEY,
    own INTEGER NOT NULL,           -- how many releases it has as its own
    read TEXT NOT NULL              -- YYYY-MM-DD
) WITHOUT ROWID;
CREATE TABLE artist_suggestions (   -- artists a user follows on Spotify, offered to follow here one by one
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    spotify_id TEXT NOT NULL,
    name TEXT NOT NULL,
    picture TEXT,
    deezer_id TEXT,                 -- the same artist on Deezer; NULL: not found there
    choice TEXT,                    -- NULL: open; skip: not wanted (follow: the user follows it here)
    seen TEXT NOT NULL,             -- when Spotify last listed it
    PRIMARY KEY (user_id, spotify_id)
);
CREATE TABLE list_choices (         -- a user's choice for a song of a list; kept when the song leaves the list
    list_key TEXT NOT NULL,
    song_key TEXT NOT NULL,
    choice TEXT NOT NULL,           -- keep, out
    user_id INTEGER,
    at TEXT NOT NULL,
    PRIMARY KEY (list_key, song_key)
);
CREATE TABLE exports (              -- a list's songs as a zip to download (library/exports)
    id INTEGER PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    list_key TEXT NOT NULL,         -- (no reference: the zip outlives a list unfollowed)
    title TEXT NOT NULL,            -- the list's name then
    preset TEXT NOT NULL,           -- exports.PRESETS: opus:256, flac:cd, original
    split INTEGER NOT NULL DEFAULT 0,  -- in parts of at most 4 GB (FAT32)
    state TEXT NOT NULL,            -- waiting, running, ready, failed
    created TEXT NOT NULL,
    started TEXT,                   -- its encoding began (the time left: web/exports)
    finished TEXT,
    expires TEXT,                   -- deleted then: kept days after finishing, or the link's end if later
    songs INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,   -- songs ready so far
    size INTEGER NOT NULL DEFAULT 0,   -- bytes of its zips
    parts INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',  -- why it failed, which songs are not in it
    link_hash TEXT,                 -- SHA-256 of its link's token (the token itself in the vault)
    link_until TEXT,                -- the link works until then
    plan TEXT                       -- JSON: its songs, fixed when it starts (exports.Entry); then in which part each is
);
CREATE INDEX exports_link ON exports(link_hash);
CREATE INDEX songs_file ON songs(file);  -- the songs of a file (tags, shared files, merges)
CREATE INDEX songs_stem ON songs(stem);
CREATE INDEX songs_isrc ON songs(upper(replace(isrc, '-', '')));  -- one recording's songs (recordings.link_isrc)
CREATE VIEW wanted AS SELECT * FROM songs WHERE key IN (SELECT song_key FROM list_songs);
CREATE TABLE list_history (         -- every song a list ever had (first and last seen)
    list_key TEXT NOT NULL,
    song_key TEXT NOT NULL,
    first_seen TEXT NOT NULL,       -- date
    last_seen TEXT NOT NULL,
    PRIMARY KEY (list_key, song_key)
);
CREATE TABLE attempts (             -- searches for songs that were not found
    song_key TEXT PRIMARY KEY,
    tries INTEGER NOT NULL,
    last_try INTEGER,               -- unix time
    last_fallback INTEGER,          -- unix time of the last YouTube/SoundCloud search
    result TEXT,                    -- JSON: what the last Soulseek search saw (acquire.Fetcher.song)
    fallback_result TEXT            -- JSON: what the last YouTube/SoundCloud search saw (acquire.fallback)
);
CREATE TABLE upgrades (             -- FLAC searches that found nothing better yet
    song_key TEXT PRIMARY KEY,
    tries INTEGER NOT NULL,
    last_try INTEGER NOT NULL       -- unix time
);
CREATE TABLE refs (                 -- the releases behind ISRCs, for the audio check (identity.py)
    isrc TEXT PRIMARY KEY,
    deezer_id INTEGER,              -- NULL: Deezer does not know it
    duration INTEGER,
    fingerprint BLOB,               -- Chromaprint of the 30 s preview; NULL: none
    checked INTEGER NOT NULL        -- unix time
);
CREATE TABLE apple_refs (           -- the second reference, where Deezer has none: Apple Music's release of the
    isrc TEXT PRIMARY KEY,          -- song, found by its names and length (identity.apple)
    url TEXT,                       -- its page; NULL: none found
    preview TEXT,                   -- the address of its 30 s preview (AAC)
    duration INTEGER,
    fingerprint BLOB,               -- Chromaprint of the preview; NULL: none
    checked INTEGER NOT NULL        -- unix time
);
CREATE TABLE events (               -- everything that was filed into or taken out of the library
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,               -- local time, ISO 8601
    action TEXT NOT NULL,           -- new, upgrade, duplicate, wrong-song, mismatch, retired, ...
    path TEXT,
    ext TEXT,
    bytes INTEGER,
    kbps INTEGER,
    seconds INTEGER,
    source TEXT,
    artist TEXT,
    title TEXT,
    reason TEXT,
    song TEXT,                      -- songs.key the download was for
    matched TEXT,                   -- exact, probable (loosened search), review (accepted)
    found TEXT,                     -- tag title or source file name of the download
    file_name TEXT,                 -- source file name (Soulseek) or video title
    fake INTEGER,                   -- FLAC made from a lossy file
    tries INTEGER,                  -- searches that had not found the song before
    wanted_seconds INTEGER,
    audio TEXT,                     -- what the audio check found
    url TEXT,                       -- the page a download came from (YouTube, SoundCloud)
    compared TEXT,                  -- review: what differs from your copy (identity.compare); '' = nothing to compare
    peer_bytes INTEGER,             -- Soulseek: the size of the peer's file (it tells the same file in later searches)
    peer TEXT,                      -- Soulseek: the user it came from
    peer_path TEXT,                 -- Soulseek: its path at the peer, folders and all
    arrived INTEGER                 -- Soulseek: the bytes that arrived (a short transfer: fewer than peer_bytes)
);
CREATE INDEX events_ts ON events(ts);
CREATE INDEX events_path ON events(path);  -- a file's filing (tags, review, place_back)
CREATE INDEX events_song ON events(song);
CREATE TABLE availability (         -- whether a song still plays at its source, as last checked (jobs/availability)
    song_key TEXT PRIMARY KEY,
    state TEXT NOT NULL,            -- available, taken_down (plays nowhere), blocked (not in this country),
                                    -- gone (exists no more), preview (SoundCloud: 30 s without Go+), replaced
    since TEXT NOT NULL,            -- date it came to this state; '' when it was so at its first check
    checked TEXT NOT NULL,
    detail TEXT,                    -- replaced: the song key of the release it plays as now
    searched TEXT,                  -- Spotify: when another release of a song that plays nowhere here was last
                                    -- looked for (by its ISRC; Spotify relinks only some)
    plays TEXT                      -- replaced, Spotify: JSON of the release it plays as, by that one's own names
                                    -- (key, artist, artists, title, album, length, isrc), and once told for a
                                    -- missing song whether it is its recording (audio: same, other)
);
CREATE TABLE changes (              -- what happened to the songs and lists of everyone (jobs/availability)
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    song_key TEXT NOT NULL DEFAULT '',  -- '' for a list's own change
    list_key TEXT,                  -- the list it happened in (added, removed, replaced, re-uploaded, unreadable)
    change TEXT NOT NULL,           -- added, removed, replaced, re-uploaded, unreadable, readable, or a state
    detail TEXT                     -- removed: why (filled in by the next check); replaced: the new song's key
);
CREATE INDEX changes_ts ON changes(ts);
CREATE INDEX changes_song ON changes(song_key);
CREATE TABLE blocked (              -- downloads marked wrong in review: never taken for the song again
    song_key TEXT NOT NULL,
    name TEXT NOT NULL,             -- tag title or source file name
    PRIMARY KEY (song_key, name)
);
CREATE TABLE review_decisions (
    id TEXT PRIMARY KEY,            -- review.decision_id: '<event ts> <path>'
    event_id INTEGER,
    decision TEXT NOT NULL,         -- ok, close, wrong (filed); accept, close, discard (kept)
    name TEXT,                      -- close: 'Artist - Title', what the download really is
    decided TEXT NOT NULL,
    applied TEXT,                   -- NULL: not yet (can be reverted)
    result TEXT,
    user_id INTEGER,                -- who decided (NULL: before users were recorded)
    overridden TEXT                 -- '<admin> <time>': an admin took it back after it was applied
);
CREATE TABLE snapshots (            -- metrics over time (history.py), hourly
    ts TEXT NOT NULL,               -- UTC, ISO 8601 ("...T14:00:00Z"); all rows of one snapshot share it
    metric TEXT NOT NULL,           -- see history.METRICS
    key TEXT NOT NULL DEFAULT '',   -- label value: quality tier, format, service, list key, ...
    value REAL NOT NULL,
    PRIMARY KEY (metric, ts, key)
) WITHOUT ROWID;
CREATE TABLE jobs (                 -- last run of each scheduled job
    name TEXT PRIMARY KEY,
    started TEXT,
    finished TEXT,                  -- NULL while running
    ok INTEGER,
    message TEXT,
    fails INTEGER NOT NULL DEFAULT 0  -- runs in a row that failed (jobs/notices)
);
CREATE TABLE song_facts (           -- what each song counts as on the pages, kept ready (library/facts.py)
    key TEXT PRIMARY KEY,
    wanted INTEGER NOT NULL,        -- on a list
    file TEXT,                      -- songs.file
    tier TEXT,                      -- its file's tier (the quality until the library job set it)
    fake INTEGER NOT NULL,          -- its file is a fake FLAC
    close INTEGER NOT NULL,         -- its file is a close match
    best INTEGER NOT NULL,          -- at the best quality there is
    wiped INTEGER NOT NULL,         -- gone from Spotify and searched out, or unreleased
    recording TEXT NOT NULL         -- one per recording (ISRC): missing songs count once
) WITHOUT ROWID;
CREATE TABLE user_songs (           -- the songs on the lists each user follows (library/facts.py)
    user_id INTEGER NOT NULL,
    song_key TEXT NOT NULL,
    PRIMARY KEY (user_id, song_key)
) WITHOUT ROWID;
CREATE TABLE facts_dirty (          -- songs to work out again into song_facts and user_songs (facts.TRIGGERS)
    key TEXT PRIMARY KEY
) WITHOUT ROWID;
CREATE TABLE loudness (             -- how loud each file is (library/loudness.py), for the player's even volume
    path TEXT PRIMARY KEY,          -- files.path
    duration REAL NOT NULL,         -- files.duration and kbps when it was measured: others are another audio
    kbps INTEGER NOT NULL,
    lufs REAL NOT NULL
) WITHOUT ROWID;
CREATE TABLE existing (             -- the names of each file of your music folder (library/existing.py)
    path TEXT PRIMARY KEY,          -- files.path: ../<folder>/...
    artists TEXT NOT NULL,          -- JSON list: its artist tags, else the artist its path names
    title TEXT NOT NULL,            -- its title tag, else the title its file name names
    isrc TEXT NOT NULL DEFAULT '',  -- upper case, no dashes
    album TEXT,                     -- its album tag ('': none), its album's artist, date and its place on it; NULL:
    album_artist TEXT,              -- not read yet
    released TEXT,
    track INTEGER,
    disc INTEGER,
    added TEXT NOT NULL DEFAULT '', -- when a scan first saw it; '': the folder's first
    song TEXT,                      -- the song it is (catalog.match_songs); NULL: none of the lists' songs
    near TEXT,                      -- the song it may be, for the user to say (existing.near)
    picked TEXT                     -- the user's word: that song's key, '': none; NULL: not asked
) WITHOUT ROWID;
CREATE TABLE worker_requests (      -- the web server's asks to the worker (jobs/bus.py)
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL,           -- start, follow, stop
    job TEXT NOT NULL,
    user_id INTEGER,                -- start: for this user's songs (NULL: everyone's)
    at REAL NOT NULL                -- time.time()
);
CREATE TABLE worker_runs (          -- per job its run in progress or its last one, as the worker published it
    job TEXT PRIMARY KEY,
    running INTEGER NOT NULL,
    state TEXT NOT NULL             -- JSON (bus.RunView)
) WITHOUT ROWID;
CREATE TABLE worker_log (           -- those runs' lines, the newest bus.LOG_LINES per job
    job TEXT NOT NULL,
    seq INTEGER NOT NULL,
    at TEXT NOT NULL,               -- HH:MM:SS
    line TEXT NOT NULL,
    PRIMARY KEY (job, seq)
) WITHOUT ROWID;
CREATE TABLE sources (              -- the lists each user follows, as configured (lists: as fetched)
    id INTEGER PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),  -- NULL: from before users had lists, until an admin adopts it
    key TEXT NOT NULL,              -- the list key: spotify:likes:<user id>, spotify:playlist:<id>, soundcloud:<path>
    service TEXT NOT NULL,          -- spotify, soundcloud
    likes INTEGER NOT NULL DEFAULT 0,     -- 1: the account's own likes
    url TEXT NOT NULL,
    title TEXT,                     -- name override; NULL: the list's own name
    playlist INTEGER NOT NULL DEFAULT 1,  -- also a playlist in the music server
    enabled INTEGER NOT NULL DEFAULT 1,   -- 0: likes switched off (the row keeps their options)
    position INTEGER NOT NULL,
    added TEXT NOT NULL,
    UNIQUE (user_id, key)
);
CREATE TABLE settings (             -- configuration by section (options.py), JSON
    section TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE secrets (              -- credentials, encrypted (vault.py)
    name TEXT PRIMARY KEY,
    value BLOB NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE users (               -- Navidrome's accounts that logged in (Navidrome checks the password)
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created TEXT NOT NULL,
    last_login TEXT,
    admin INTEGER NOT NULL DEFAULT 0,       -- Echolot admin, given in Echolot (a Navidrome admin is one anyway)
    navidrome_id TEXT,
    navidrome_admin INTEGER NOT NULL DEFAULT 0,  -- as Navidrome last said (login, or its user list)
    permissions TEXT NOT NULL DEFAULT '',   -- what a user who is no admin may do besides their own: 'review,run,upload'
    view TEXT NOT NULL DEFAULT 'mine',      -- an admin's pages: mine or everyone
    disabled INTEGER NOT NULL DEFAULT 0,    -- gone from Navidrome: no login, sessions and tokens ended
    soundcloud_user TEXT NOT NULL DEFAULT '',  -- whose likes their SoundCloud likes are
    scheme TEXT NOT NULL DEFAULT '',        -- the pages' look: light or dark ('': as their device is)
    accent TEXT NOT NULL DEFAULT ''         -- and its accent colour (settings/auth.ACCENTS; '': blue)
);
CREATE TABLE sessions (             -- browser logins
    id TEXT PRIMARY KEY,            -- SHA-256 of the cookie value
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,             -- token every form and htmx request of the session sends back
    created TEXT NOT NULL,
    expires TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE api_tokens (           -- bearer tokens for scripts
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,     -- SHA-256 of the token
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created TEXT NOT NULL,
    last_used TEXT
);
CREATE TABLE discover_songs (       -- songs a player's search got from Discover (web/subsonic), the library lacks
    id TEXT PRIMARY KEY,            -- ex-<hash>: the player's id of it
    data TEXT NOT NULL,             -- JSON: names, length, cover, each source's page and preview
    seen TEXT NOT NULL              -- last in a search (one not liked is forgotten after 30 days)
);
CREATE TABLE discover_likes (       -- such a song a user wants: downloaded on Search, or given a heart in a player
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    song_id TEXT NOT NULL REFERENCES discover_songs(id) ON DELETE CASCADE,
    liked TEXT NOT NULL,            -- when
    hearted INTEGER NOT NULL DEFAULT 0,  -- 0: downloaded, 1: wanted by its heart alone, 2: both (web/wishes.like)
    PRIMARY KEY (user_id, song_id)
);
CREATE TABLE recorders (            -- the users' recording apps (Mitschnitt): each its user's alone (library/recording)
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,     -- SHA-256 of its token
    app TEXT NOT NULL DEFAULT '',   -- the app and its version, as it said
    created TEXT NOT NULL,
    last_seen TEXT,                 -- when it last asked for work
    state TEXT NOT NULL DEFAULT '', -- as it said then: idle, busy, recording, setup
    detail TEXT NOT NULL DEFAULT '',
    spotify TEXT NOT NULL DEFAULT ''
);
CREATE TABLE recorder_codes (       -- connections the user approved, for the app to trade for its token (once)
    code TEXT PRIMARY KEY,          -- SHA-256 of the code
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    app TEXT NOT NULL,
    challenge TEXT NOT NULL,        -- PKCE: base64url(SHA-256(the app's verifier))
    expires TEXT NOT NULL
);
CREATE TABLE recordings (           -- recording sessions on a device
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recorder_id INTEGER NOT NULL REFERENCES recorders(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    list_key TEXT,                  -- NULL: all the user's lists (or everyone's)
    everyone INTEGER NOT NULL DEFAULT 0,  -- all lists are everyone's (an admin in the Everyone view)
    below TEXT NOT NULL,            -- what it records (recording.BELOW)
    state TEXT NOT NULL,            -- running, paused, done, stopped
    reason TEXT NOT NULL DEFAULT '',  -- paused: by_user, took_over (the user played Spotify)
    created TEXT NOT NULL,
    ended TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0  -- its summary closed on the pages
);
CREATE TABLE recording_items (      -- a session's songs, fixed when it starts
    id INTEGER PRIMARY KEY,
    recording_id INTEGER NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    song_key TEXT NOT NULL,
    state TEXT NOT NULL,            -- queued, recording (handed out), done
    result TEXT,                    -- done: filed, not_better, rejected, lossy_only, wrong_song, skipped, found, failed
    detail TEXT,
    tries INTEGER NOT NULL DEFAULT 0,  -- how often it was handed out
    lease_until REAL,               -- recording: the device's until then (unix time)
    finished TEXT,
    uri TEXT,                       -- the Spotify track it was handed out as (spotify:track:<id>)
    offered_again INTEGER NOT NULL DEFAULT 0  -- wrong_song: offered for recording again by hand
);
CREATE TABLE spotify_best (         -- songs Spotify has nothing better of than the library: not offered for recording
                                    -- again while Spotify plays them as `uri` (library/recording), for everyone
    song_key TEXT PRIMARY KEY,
    uri TEXT NOT NULL,              -- the track that was recorded (spotify:track:<id>)
    reason TEXT NOT NULL,           -- lossy (its stream is lossy), same (no better than the library's copy),
                                    -- recorded (its best, not lossless, is the library's copy now)
    detail TEXT NOT NULL DEFAULT '',
    since TEXT NOT NULL
);
CREATE TABLE spotify_links (        -- a song from elsewhere (YouTube; SoundCloud later) on Spotify: the track that
                                    -- plays it here, for recording it (library/spotify_links)
    song_key TEXT PRIMARY KEY,
    track_id TEXT,                  -- NULL: no release of it plays here (looked for again after spotify_links.AGAIN)
    plays TEXT,                     -- JSON: its names as Spotify shows them (artist, artists, title, album, length, isrc)
    how TEXT NOT NULL,              -- names (its names and length: jobs/youtube._on_spotify), isrc (a release of its ISRC)
    found TEXT NOT NULL,            -- when it was found, or last looked for
    checked TEXT                    -- when Spotify last said it plays here; NULL: not asked yet
);
CREATE TABLE stars (                -- the hearts Echolot gave in Navidrome (library/stars)
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    list_key TEXT NOT NULL,
    song_key TEXT NOT NULL,
    file TEXT NOT NULL,             -- the song's file it went to
    ours INTEGER NOT NULL,          -- 0: the file had its heart already (the user's: never taken back)
    taken_back INTEGER NOT NULL DEFAULT 0,  -- 1: the user took the heart back in Echolot's player: not given again
    PRIMARY KEY (user_id, list_key, song_key)
);
CREATE TABLE list_plays (           -- when each user last played a song from a playlist (web/listening): Home's order
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    list_key TEXT NOT NULL,
    played TEXT NOT NULL,           -- local time
    PRIMARY KEY (user_id, list_key)
) WITHOUT ROWID;
CREATE TABLE combined (             -- a user's combined playlists: several playlists as one (library/combined.py)
    key TEXT PRIMARY KEY,           -- combined:<12 hex>
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    arrange TEXT NOT NULL DEFAULT 'oldest',  -- the order (combined.ARRANGE): oldest, newest, blocks
    copied TEXT,                    -- since when it is a copy (local time); NULL: in sync with its playlists
    playlist INTEGER NOT NULL DEFAULT 1,  -- also a playlist in the music server
    added TEXT NOT NULL             -- when it was made (UTC, as list_songs.added)
);
CREATE TABLE combined_lists (       -- the playlists in each
    combined TEXT NOT NULL REFERENCES combined(key) ON DELETE CASCADE,
    list_key TEXT NOT NULL,         -- lists.key, there or not any more
    position INTEGER NOT NULL,
    title TEXT NOT NULL,            -- its name and service, for one that is gone from lists
    service TEXT NOT NULL,
    kept TEXT,                      -- since when its songs stay as they were (combined_songs); NULL: as list_songs has them
    PRIMARY KEY (combined, list_key)
);
CREATE TABLE combined_songs (       -- the songs of a playlist kept as it was: of a copy, or no longer synced
    combined TEXT NOT NULL,
    list_key TEXT NOT NULL,
    position INTEGER NOT NULL,      -- as list_songs had it
    song_key TEXT NOT NULL REFERENCES songs(key) ON DELETE CASCADE,
    added TEXT,
    PRIMARY KEY (combined, list_key, position),
    FOREIGN KEY (combined, list_key) REFERENCES combined_lists(combined, list_key) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX combined_songs_song ON combined_songs(song_key);
CREATE INDEX recording_items_session ON recording_items(recording_id, state);
CREATE TABLE song_genres (          -- a song's genre and tempo as Echolot judged them (library/sense, jobs/genres)
    key TEXT PRIMARY KEY,
    genre TEXT,
    second TEXT,                    -- a second genre of another family
    via TEXT NOT NULL DEFAULT '',   -- the stage that answered: yours, title, detected, discogs, artist, ...
    unclear REAL,
    bpm REAL,
    bpm_sure INTEGER NOT NULL DEFAULT 0,
    detail TEXT,                    -- JSON: the detectors' scores, what each tempo voice counted
    model TEXT NOT NULL DEFAULT '', -- what judged: the mode, the model's version and whether the tempo was asked
    decided TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE genre_labels (         -- your own word on a song: its genres (yes, ok, no) and its tempo
    key TEXT PRIMARY KEY,
    label TEXT NOT NULL,            -- JSON {"yes": [], "ok": [], "no": [], "typical": bool, "bpm": number}
    source TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE genre_refs (           -- what catalogues say of a song (JSON each): Discogs' styles of its release,
    key TEXT PRIMARY KEY,           -- its artists' genres on Spotify, a store's tempo
    discogs TEXT,
    spotify TEXT,
    tempo TEXT,
    at TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


# version -> statements from the version before; each step is one transaction with its user_version
MIGRATIONS = {
    13: [
        "ALTER TABLE songs ADD COLUMN close_match INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE review_decisions ADD COLUMN name TEXT",
    ],
    14: ["ALTER TABLE events ADD COLUMN url TEXT"],
    15: ["ALTER TABLE events ADD COLUMN compared TEXT"],
    16: ["ALTER TABLE events ADD COLUMN peer_bytes INTEGER"],
    17: [
        "ALTER TABLE users ADD COLUMN source TEXT NOT NULL DEFAULT 'local'",
        "ALTER TABLE users ADD COLUMN admin INTEGER NOT NULL DEFAULT 1",
    ],
    18: [  # Navidrome accounts only: local ones go, with sessions and tokens
        "DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE source = 'local')",
        "DELETE FROM api_tokens WHERE user_id IN (SELECT id FROM users WHERE source = 'local')",
        "DELETE FROM users WHERE source = 'local'",
        "ALTER TABLE users ADD COLUMN navidrome_id TEXT",
        "ALTER TABLE users ADD COLUMN navidrome_admin INTEGER NOT NULL DEFAULT 0",
        "UPDATE users SET navidrome_admin = admin",
        "ALTER TABLE users ADD COLUMN permissions TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE users ADD COLUMN view TEXT NOT NULL DEFAULT 'mine'",
        "ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users DROP COLUMN password",
        "ALTER TABLE users DROP COLUMN source",
        "ALTER TABLE review_decisions ADD COLUMN user_id INTEGER",
    ],
    19: [  # lists per user; existing ones are nobody's until sources.adopt
        "ALTER TABLE users ADD COLUMN soundcloud_user TEXT NOT NULL DEFAULT ''",
        "CREATE TABLE sources_19 (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), key TEXT NOT NULL, "
        "service TEXT NOT NULL, likes INTEGER NOT NULL DEFAULT 0, url TEXT NOT NULL, title TEXT, "
        "playlist INTEGER NOT NULL DEFAULT 1, enabled INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL, "
        "added TEXT NOT NULL, UNIQUE (user_id, key))",
        "INSERT INTO sources_19 (key, service, likes, url, title, playlist, enabled, position, added) "
        "SELECT key, service, likes, url, title, playlist, enabled, position, added FROM sources ORDER BY position",
        "DROP TABLE sources",
        "ALTER TABLE sources_19 RENAME TO sources",
    ],
    20: [  # admin overrides; per-user song history (so far all the oldest owner's)
        "ALTER TABLE review_decisions ADD COLUMN overridden TEXT",
        "INSERT OR IGNORE INTO snapshots (ts, metric, key, value) SELECT ts, 'user_' || metric, "
        "(SELECT min(user_id) FROM sources) || ':' || key, value FROM snapshots WHERE metric IN "
        "('songs_by_quality', 'songs_missing_by_reason') AND (SELECT min(user_id) FROM sources) IS NOT NULL",
        "INSERT OR IGNORE INTO snapshots (ts, metric, key, value) SELECT ts, 'user_' || metric, "
        "(SELECT min(user_id) FROM sources), sum(value) FROM snapshots WHERE metric IN "
        "('songs_wanted', 'songs_in_library', 'songs_missing') AND (SELECT min(user_id) FROM sources) IS NOT NULL "
        "GROUP BY ts, metric",
    ],
    21: [  # availability tracker
        "CREATE TABLE availability (song_key TEXT PRIMARY KEY, state TEXT NOT NULL, since TEXT NOT NULL, "
        "checked TEXT NOT NULL, detail TEXT)",
        "CREATE TABLE changes (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, song_key TEXT NOT NULL DEFAULT '', "
        "list_key TEXT, change TEXT NOT NULL, detail TEXT)",
        "CREATE INDEX changes_ts ON changes(ts)",
        "CREATE INDEX changes_song ON changes(song_key)",
    ],
    22: [  # Spotify release facts; a state seen at the first check has no date
        "ALTER TABLE songs ADD COLUMN released TEXT",
        "ALTER TABLE songs ADD COLUMN track INTEGER",
        "ALTER TABLE songs ADD COLUMN tracks INTEGER",
        "ALTER TABLE songs ADD COLUMN disc INTEGER",
        "UPDATE availability SET since = '' WHERE NOT EXISTS (SELECT 1 FROM changes c "
        "WHERE c.song_key = availability.song_key AND c.change = availability.state)",
    ],
    23: ["ALTER TABLE lists ADD COLUMN creator TEXT"],  # who made a list, for its playlist's comment
    24: [  # songs of a file
        "CREATE INDEX IF NOT EXISTS songs_file ON songs(file)",
        "CREATE INDEX IF NOT EXISTS songs_stem ON songs(stem)",
    ],
    25: [  # snapshot times to UTC (converted with the server's time zone)
        "UPDATE snapshots SET ts = strftime('%Y-%m-%dT%H:%M:%SZ', ts, 'utc') "
        "WHERE ts NOT LIKE '%Z' AND strftime('%Y-%m-%dT%H:%M:%SZ', ts, 'utc') IS NOT NULL"
    ],
    26: [  # upload split from review: who had review keeps it
        "UPDATE users SET permissions = CASE WHEN ',' || permissions || ',' LIKE '%,run,%' "
        "THEN 'review,run,upload' ELSE 'review,upload' END WHERE ',' || permissions || ',' LIKE '%,review,%'"
    ],
    27: ["ALTER TABLE songs ADD COLUMN artist_alias TEXT"],  # Spotify's English name of a non-Latin artist
    28: [  # Discover songs and likes (web/subsonic)
        "CREATE TABLE IF NOT EXISTS discover_songs (id TEXT PRIMARY KEY, data TEXT NOT NULL, seen TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS discover_likes (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE "
        "CASCADE, song_id TEXT NOT NULL REFERENCES discover_songs(id) ON DELETE CASCADE, liked TEXT NOT NULL, "
        "PRIMARY KEY (user_id, song_id))",
    ],
    29: ["ALTER TABLE availability ADD COLUMN searched TEXT"],
    30: [  # recorder apps (library/recording)
        "CREATE TABLE IF NOT EXISTS recorders (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) "
        "ON DELETE CASCADE, name TEXT NOT NULL, token TEXT NOT NULL UNIQUE, app TEXT NOT NULL DEFAULT '', "
        "created TEXT NOT NULL, last_seen TEXT, state TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', "
        "spotify TEXT NOT NULL DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS recorder_codes (code TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES "
        "users(id) ON DELETE CASCADE, name TEXT NOT NULL, app TEXT NOT NULL, challenge TEXT NOT NULL, "
        "expires TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS recordings (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) "
        "ON DELETE CASCADE, recorder_id INTEGER NOT NULL REFERENCES recorders(id) ON DELETE CASCADE, "
        "title TEXT NOT NULL, list_key TEXT, below TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', "
        "created TEXT NOT NULL, ended TEXT, dismissed INTEGER NOT NULL DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS recording_items (id INTEGER PRIMARY KEY, recording_id INTEGER NOT NULL "
        "REFERENCES recordings(id) ON DELETE CASCADE, position INTEGER NOT NULL, song_key TEXT NOT NULL, "
        "state TEXT NOT NULL, result TEXT, detail TEXT, tries INTEGER NOT NULL DEFAULT 0, lease_until REAL, "
        "finished TEXT)",
        "CREATE INDEX IF NOT EXISTS recording_items_session ON recording_items(recording_id, state)",
    ],
    31: [  # spotify_best (library/recording), from earlier results
        "ALTER TABLE recording_items ADD COLUMN uri TEXT",
        "CREATE TABLE IF NOT EXISTS spotify_best (song_key TEXT PRIMARY KEY, uri TEXT NOT NULL, reason TEXT NOT NULL, "
        "detail TEXT NOT NULL DEFAULT '', since TEXT NOT NULL)",
        "INSERT OR REPLACE INTO spotify_best (song_key, uri, reason, detail, since) SELECT i.song_key, "
        "'spotify:track:' || CASE WHEN a.state = 'replaced' AND a.detail LIKE 'spotify:%' THEN substr(a.detail, 9) "
        "ELSE substr(i.song_key, 9) END, CASE i.result WHEN 'lossy_only' THEN 'lossy' ELSE 'same' END, "
        "coalesce(i.detail, ''), coalesce(i.finished, '') FROM recording_items i "
        "LEFT JOIN availability a ON a.song_key = i.song_key WHERE i.result IN ('lossy_only', 'not_better') ORDER BY i.id",
    ],
    32: [  # Soulseek peer, its path and the bytes that arrived
        "ALTER TABLE events ADD COLUMN peer TEXT",
        "ALTER TABLE events ADD COLUMN peer_path TEXT",
        "ALTER TABLE events ADD COLUMN arrived INTEGER",
    ],
    33: [  # lossy_checks
        "ALTER TABLE lossy_sourced ADD COLUMN master INTEGER NOT NULL DEFAULT 0",
        "CREATE TABLE IF NOT EXISTS lossy_checks (path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL, "
        "md5 TEXT NOT NULL, spectrum TEXT, lossprint TEXT, verdict TEXT NOT NULL, checked TEXT NOT NULL)",
    ],
    34: [  # Bandcamp offers of SoundCloud songs (jobs/bandcamp)
        "CREATE TABLE IF NOT EXISTS bandcamp (song_key TEXT PRIMARY KEY, url TEXT NOT NULL, artist TEXT NOT NULL "
        "DEFAULT '', title TEXT NOT NULL DEFAULT '', seconds REAL NOT NULL DEFAULT 0, price REAL, currency TEXT NOT "
        "NULL DEFAULT '', free INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL DEFAULT '', checked TEXT NOT NULL)"
    ],
    35: [  # fake mark of retired FLACs, from the lossy checks
        "UPDATE events SET fake = 1 WHERE action = 'retired' AND fake IS NULL AND ext = 'flac' AND EXISTS (SELECT 1 "
        "FROM lossy_checks c WHERE c.verdict = 'lossy' AND c.size = events.bytes AND instr(events.reason, "
        "'(was ' || c.path || ')') > 0)"
    ],
    36: [  # availability.plays; recordings of relinked songs judged by the wrong names are retried
        "ALTER TABLE availability ADD COLUMN plays TEXT",
        "UPDATE recording_items SET finished = NULL WHERE result = 'wrong_song' AND uri IS NOT NULL "
        "AND uri != 'spotify:track:' || substr(song_key, 9)",
    ],
    37: [  # the likes lists' hearts in Navidrome (library/stars)
        "CREATE TABLE IF NOT EXISTS stars (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "list_key TEXT NOT NULL, song_key TEXT NOT NULL, file TEXT NOT NULL, ours INTEGER NOT NULL, "
        "PRIMARY KEY (user_id, list_key, song_key))"
    ],
    38: [  # list_songs.added from first_seen and Wished likes; likes and Spotify lists re-read for their times
        "ALTER TABLE list_songs ADD COLUMN added TEXT",
        "UPDATE list_songs SET added = (SELECT h.first_seen || 'T00:00:00Z' FROM list_history h WHERE h.list_key = "
        "list_songs.list_key AND h.song_key = list_songs.song_key) WHERE list_key NOT LIKE 'spotify:likes:%' "
        "AND list_key NOT LIKE 'soundcloud:%/likes'",
        "UPDATE list_songs SET added = coalesce((SELECT strftime('%Y-%m-%dT%H:%M:%SZ', l.liked, 'utc') FROM "
        "discover_likes l WHERE l.user_id = CAST(substr(list_songs.list_key, 17) AS INTEGER) AND 'discover:' || "
        "substr(l.song_id, 4) = list_songs.song_key), added) WHERE list_key LIKE 'discover:wished:%'",
        "UPDATE lists SET snapshot = NULL WHERE service = 'spotify'",
    ],
    39: [  # jobs/discogs
        "CREATE TABLE IF NOT EXISTS discogs (album TEXT PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL, "
        "state TEXT NOT NULL, found TEXT, store TEXT, genre TEXT NOT NULL DEFAULT '', checked TEXT NOT NULL)"
    ],
    40: [  # drop snapshots rebuilt from events: only counted ones stay
        "DELETE FROM snapshots WHERE ts < (SELECT value FROM meta WHERE key = 'history_rebuilt')",
        "DELETE FROM meta WHERE key = 'history_rebuilt'",
    ],
    41: [  # files.pages: source tags' track pages, kept until the file changes
        "ALTER TABLE files ADD COLUMN pages TEXT"
    ],
    42: [  # free downloads outside Bandcamp (services/free_links)
        "CREATE TABLE IF NOT EXISTS free_links (song_key TEXT PRIMARY KEY, url TEXT NOT NULL, site TEXT NOT NULL "
        "DEFAULT '', label TEXT NOT NULL DEFAULT '', fetch INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL "
        "DEFAULT '', checked TEXT NOT NULL)"
    ],
    43: [  # files.tier (catalog.TIERS), filled by the next match_songs
        "ALTER TABLE files ADD COLUMN tier TEXT"
    ],
    44: [  # origins of hand uploads (library/origin), from now on
        "CREATE TABLE IF NOT EXISTS origins (song_key TEXT PRIMARY KEY, file TEXT NOT NULL, kind TEXT NOT NULL, "
        "site TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', since TEXT NOT NULL)"
    ],
    45: [  # lookups of a file's or a song's events scanned the table (tags normalize: one per file)
        "CREATE INDEX IF NOT EXISTS events_path ON events(path)",
        "CREATE INDEX IF NOT EXISTS events_song ON events(song)",
    ],
    46: [  # a song played as another one lately, offered for recording again (library/recording.offer_again)
        "ALTER TABLE recording_items ADD COLUMN offered_again INTEGER NOT NULL DEFAULT 0"
    ],
    47: [  # songs' own releases (library/covers.own_release), from the next cover of each
        "CREATE TABLE IF NOT EXISTS song_releases (song_key TEXT PRIMARY KEY, album_id TEXT NOT NULL, album TEXT "
        "NOT NULL, released TEXT, track INTEGER, tracks INTEGER, disc INTEGER, image TEXT NOT NULL, how TEXT NOT "
        "NULL, checked TEXT NOT NULL)"
    ],
    48: [  # the library files' lyrics (library/lyrics)
        "CREATE TABLE IF NOT EXISTS lyrics (path TEXT PRIMARY KEY, song_key TEXT NOT NULL, state TEXT NOT NULL, "
        "source TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL, mtime INTEGER NOT NULL, checked TEXT NOT NULL)"
    ],
    49: ["ALTER TABLE song_releases ADD COLUMN listed TEXT"],  # what the list's release is (covers as listed)
    50: ["CREATE INDEX IF NOT EXISTS songs_isrc ON songs(upper(replace(isrc, '-', '')))"],  # link_isrc
    51: [  # songs from elsewhere on Spotify, for recording
        "CREATE TABLE IF NOT EXISTS spotify_links (song_key TEXT PRIMARY KEY, track_id TEXT, plays TEXT, "
        "how TEXT NOT NULL, found TEXT NOT NULL, checked TEXT)"
    ],
    52: [  # which songs a list takes (library/takes); SoundCloud likes' long ones in the library stay
        "CREATE TABLE IF NOT EXISTS song_uploads (song_key TEXT PRIMARY KEY, kind TEXT, video_title TEXT)",
        "CREATE TABLE IF NOT EXISTS list_held (list_key TEXT NOT NULL REFERENCES lists(key) ON DELETE CASCADE, "
        "position INTEGER NOT NULL, song_key TEXT NOT NULL REFERENCES songs(key), added TEXT, why TEXT NOT NULL, "
        "PRIMARY KEY (list_key, position))",
        "CREATE INDEX IF NOT EXISTS list_held_song ON list_held(song_key)",
        "CREATE TABLE IF NOT EXISTS list_rules (list_key TEXT PRIMARY KEY, takes TEXT NOT NULL, longest INTEGER)",
        "CREATE TABLE IF NOT EXISTS list_choices (list_key TEXT NOT NULL, song_key TEXT NOT NULL, choice TEXT NOT "
        "NULL, user_id INTEGER, at TEXT NOT NULL, PRIMARY KEY (list_key, song_key))",
        "INSERT OR IGNORE INTO list_choices (list_key, song_key, choice, at) SELECT ls.list_key, ls.song_key, "
        "'keep', datetime('now', 'localtime') FROM list_songs ls JOIN songs s ON s.key = ls.song_key "
        "WHERE ls.list_key LIKE 'soundcloud:%/likes' AND s.file IS NOT NULL AND s.length > 720",
    ],
    53: [  # a list as a zip to download (library/exports)
        "CREATE TABLE IF NOT EXISTS exports (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE "
        "CASCADE, list_key TEXT NOT NULL, title TEXT NOT NULL, preset TEXT NOT NULL, split INTEGER NOT NULL DEFAULT "
        "0, state TEXT NOT NULL, created TEXT NOT NULL, started TEXT, finished TEXT, expires TEXT, songs INTEGER NOT "
        "NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0, parts INTEGER NOT NULL "
        "DEFAULT 0, message TEXT NOT NULL DEFAULT '', link_hash TEXT, link_until TEXT, plan TEXT)",
        "CREATE INDEX IF NOT EXISTS exports_link ON exports(link_hash)",
    ],
    54: [  # each file's own tags (library/originals); a library from before keeps its tags as they are (File tags)
        "CREATE TABLE IF NOT EXISTS tag_originals (path TEXT PRIMARY KEY, taken TEXT NOT NULL, duration REAL, tags "
        "BLOB NOT NULL, release TEXT NOT NULL DEFAULT '', album TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL "
        "DEFAULT '', facts INTEGER)",
        "CREATE INDEX IF NOT EXISTS tag_originals_album ON tag_originals(album)",
        "CREATE INDEX IF NOT EXISTS tag_originals_release ON tag_originals(release)",
        "INSERT INTO settings (section, value, updated) VALUES ('files', '{\"tags\": \"keep\"}', "
        "strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')) ON CONFLICT (section) DO UPDATE SET "
        "value = json_set(value, '$.tags', 'keep')",
    ],
    55: [  # songs an ISRC linked to a file of another length (another edit, or a compilation's other track that
        # Spotify gave its ISRC) are missing again: searched for themselves (recordings.link_isrc checks it now)
        "UPDATE songs SET link = NULL, file = NULL WHERE NOT close_match AND json_array_length(link) = 3 AND EXISTS "
        "(SELECT 1 FROM events e WHERE e.song = songs.key AND e.action = 'linked' AND e.reason LIKE '%(ISRC %' "
        "AND json_extract(songs.link, '$[2]') = e.seconds AND e.id = (SELECT max(x.id) FROM events x WHERE "
        "x.song = songs.key AND x.action = 'linked')) AND EXISTS (SELECT 1 FROM files f WHERE f.path = songs.file "
        "AND songs.length > 0 AND f.duration > 0 AND abs(songs.length - f.duration) > max(10.0, 0.04 * "
        "max(songs.length, f.duration)))"
    ],
    56: ["ALTER TABLE recordings ADD COLUMN everyone INTEGER NOT NULL DEFAULT 0"],  # an admin records everyone's lists
    57: [  # where a short link Echolot can't follow leads, pasted on the Buy page (services/short_links)
        "CREATE TABLE IF NOT EXISTS short_links (url TEXT PRIMARY KEY, target TEXT NOT NULL, added TEXT NOT NULL)"
    ],
    58: [  # a free download that was a zip is tried again: its song comes out of it now (services/free_links.unpack)
        "UPDATE free_links SET result = 'download failed' WHERE result = 'bad file: codec ''none'' in a .zip file'"
    ],
    59: [  # Apple Music's previews where Deezer has none (identity.apple); ISRCs asked as written (with dashes, in
        # lower case) are asked again in the standard form (identity.standard)
        "CREATE TABLE IF NOT EXISTS apple_refs (isrc TEXT PRIMARY KEY, url TEXT, preview TEXT, duration INTEGER, "
        "fingerprint BLOB, checked INTEGER NOT NULL)",
        "DELETE FROM refs WHERE isrc != upper(replace(isrc, '-', ''))",
    ],
    60: [  # followed artists: their releases on Deezer, and the artists a user follows on Spotify (library/artists)
        "CREATE TABLE IF NOT EXISTS artist_releases (artist TEXT NOT NULL, release TEXT NOT NULL, title TEXT NOT NULL, "
        "kind TEXT NOT NULL, released TEXT, songs TEXT NOT NULL, PRIMARY KEY (artist, release))",
        "CREATE TABLE IF NOT EXISTS artist_suggestions (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE "
        "CASCADE, spotify_id TEXT NOT NULL, name TEXT NOT NULL, picture TEXT, deezer_id TEXT, choice TEXT, "
        "seen TEXT NOT NULL, PRIMARY KEY (user_id, spotify_id))",
    ],
    61: [  # followed artists: their songs on others' releases and their SoundCloud uploads (library/artists)
        "CREATE TABLE IF NOT EXISTS artist_songs (artist TEXT NOT NULL, source TEXT NOT NULL, id TEXT NOT NULL, "
        "theirs INTEGER NOT NULL, song TEXT, PRIMARY KEY (artist, source, id))",
        "CREATE TABLE IF NOT EXISTS artist_settings (artist TEXT PRIMARY KEY, name TEXT, soundcloud INTEGER NOT NULL "
        "DEFAULT 0, sc_id TEXT, sc_page TEXT, sc_name TEXT, sc_how TEXT, sc_uploads INTEGER, sc_read TEXT)",
    ],
    62: [  # followed artists: their artist on Spotify vouches for Deezer's releases (Deezer files namesakes as one)
        "ALTER TABLE artist_releases ADD COLUMN upc TEXT",
        *(f"ALTER TABLE artist_settings ADD COLUMN {c} TEXT" for c in ("sp_id", "sp_name", "sp_how", "sp_releases")),
        "ALTER TABLE artist_settings ADD COLUMN sp_count INTEGER",
        "ALTER TABLE artist_settings ADD COLUMN sp_read TEXT",
        "CREATE TABLE IF NOT EXISTS artist_isrcs (artist TEXT NOT NULL, isrc TEXT NOT NULL, theirs INTEGER NOT NULL, "
        "checked TEXT NOT NULL, PRIMARY KEY (artist, isrc))",
        "UPDATE artist_settings SET (sp_id, sp_name, sp_how) = (SELECT spotify_id, name, 'follow' FROM "
        "artist_suggestions WHERE deezer_id = artist AND choice = 'follow' ORDER BY seen DESC LIMIT 1) WHERE EXISTS "
        "(SELECT 1 FROM artist_suggestions WHERE deezer_id = artist AND choice = 'follow')",
        "DELETE FROM artist_suggestions WHERE choice IS NULL",  # (matched to Deezer by name: by releases at the next read)
    ],
    63: ["ALTER TABLE artist_settings ADD COLUMN sp_picture TEXT"],  # a followed artist's picture is Spotify's
    64: [  # MusicBrainz checks a followed artist's artist on Spotify (artists.musicbrainz)
        *(f"ALTER TABLE artist_settings ADD COLUMN {c} TEXT" for c in ("mb_id", "mb_how", "mb_spotify", "mb_read"))
    ],
    65: [  # genres and tempo from the audio (library/sense): what was judged, your own word, the catalogues' word
        "CREATE TABLE IF NOT EXISTS song_genres (key TEXT PRIMARY KEY, genre TEXT, second TEXT, via TEXT NOT NULL "
        "DEFAULT '', unclear REAL, bpm REAL, bpm_sure INTEGER NOT NULL DEFAULT 0, detail TEXT, model TEXT NOT NULL "
        "DEFAULT '', decided TEXT NOT NULL) WITHOUT ROWID",
        "CREATE TABLE IF NOT EXISTS genre_labels (key TEXT PRIMARY KEY, label TEXT NOT NULL, source TEXT NOT NULL "
        "DEFAULT '', at TEXT NOT NULL) WITHOUT ROWID",
        "CREATE TABLE IF NOT EXISTS genre_refs (key TEXT PRIMARY KEY, discogs TEXT, spotify TEXT, tempo TEXT, "
        "at TEXT NOT NULL) WITHOUT ROWID",
    ],
    66: [  # the worker in its own process (jobs/bus.py)
        "CREATE TABLE IF NOT EXISTS worker_requests (id INTEGER PRIMARY KEY, action TEXT NOT NULL, job TEXT NOT NULL, "
        "user_id INTEGER, at REAL NOT NULL)",
        "CREATE TABLE IF NOT EXISTS worker_runs (job TEXT PRIMARY KEY, running INTEGER NOT NULL, state TEXT NOT NULL) "
        "WITHOUT ROWID",
        "CREATE TABLE IF NOT EXISTS worker_log (job TEXT NOT NULL, seq INTEGER NOT NULL, at TEXT NOT NULL, "
        "line TEXT NOT NULL, PRIMARY KEY (job, seq)) WITHOUT ROWID",
    ],
    67: [  # figures kept ready (library/facts.py: its triggers come with check); snapshots without a second key
        "CREATE TABLE IF NOT EXISTS song_facts (key TEXT PRIMARY KEY, wanted INTEGER NOT NULL, file TEXT, tier TEXT, "
        "fake INTEGER NOT NULL, close INTEGER NOT NULL, best INTEGER NOT NULL, wiped INTEGER NOT NULL, recording TEXT "
        "NOT NULL) WITHOUT ROWID",
        "CREATE TABLE IF NOT EXISTS user_songs (user_id INTEGER NOT NULL, song_key TEXT NOT NULL, PRIMARY KEY "
        "(user_id, song_key)) WITHOUT ROWID",
        "CREATE TABLE IF NOT EXISTS facts_dirty (key TEXT PRIMARY KEY) WITHOUT ROWID",
        "CREATE TABLE snapshots_new (ts TEXT NOT NULL, metric TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', value REAL "
        "NOT NULL, PRIMARY KEY (ts, metric, key)) WITHOUT ROWID",
        "INSERT INTO snapshots_new SELECT ts, metric, key, value FROM snapshots",
        "DROP TABLE snapshots",
        "ALTER TABLE snapshots_new RENAME TO snapshots",
        "CREATE INDEX snapshots_metric ON snapshots(metric, ts)",
    ],
    68: [  # your music folder beside Echolot's (library/existing.py)
        "CREATE TABLE IF NOT EXISTS existing (path TEXT PRIMARY KEY, artists TEXT NOT NULL, title TEXT NOT NULL, "
        "isrc TEXT NOT NULL DEFAULT '') WITHOUT ROWID"
    ],
    69: [  # a Hypeddit gate that gave no file is tried again: a Spotify step with a Skip link is skipped now
        "UPDATE free_links SET result = '' WHERE site = 'Hypeddit' AND result = 'no file'"
    ],
    70: [  # an artist's picture: the platform a user chose
        "CREATE TABLE IF NOT EXISTS artist_pictures (artist TEXT PRIMARY KEY, source TEXT NOT NULL, picture TEXT NOT "
        "NULL, full TEXT NOT NULL, chosen TEXT NOT NULL)"
    ],
    71: [  # a heart the user took back in the player stays off (library/stars); the playlists in the order played
        "ALTER TABLE stars ADD COLUMN taken_back INTEGER NOT NULL DEFAULT 0",
        "CREATE TABLE IF NOT EXISTS list_plays (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "list_key TEXT NOT NULL, played TEXT NOT NULL, PRIMARY KEY (user_id, list_key)) WITHOUT ROWID",
    ],
    72: [  # the artist on Deezer of a name nobody follows, for their picture (library/named)
        "CREATE TABLE IF NOT EXISTS named_artists (key TEXT PRIMARY KEY, deezer_id TEXT, picture TEXT, checked TEXT "
        "NOT NULL) WITHOUT ROWID"
    ],
    73: ["ALTER TABLE song_releases ADD COLUMN listed_image TEXT"],  # the list's release's cover (library/covers)
    74: [  # combined playlists (library/combined)
        "CREATE TABLE IF NOT EXISTS combined (key TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON "
        "DELETE CASCADE, title TEXT NOT NULL, arrange TEXT NOT NULL DEFAULT 'oldest', copied TEXT, playlist INTEGER "
        "NOT NULL DEFAULT 1, added TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS combined_lists (combined TEXT NOT NULL REFERENCES combined(key) ON DELETE CASCADE, "
        "list_key TEXT NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL, service TEXT NOT NULL, kept TEXT, "
        "PRIMARY KEY (combined, list_key))",
        "CREATE TABLE IF NOT EXISTS combined_songs (combined TEXT NOT NULL, list_key TEXT NOT NULL, position INTEGER "
        "NOT NULL, song_key TEXT NOT NULL REFERENCES songs(key) ON DELETE CASCADE, added TEXT, PRIMARY KEY (combined, "
        "list_key, position), FOREIGN KEY (combined, list_key) REFERENCES combined_lists(combined, list_key) ON DELETE "
        "CASCADE) WITHOUT ROWID",
        "CREATE INDEX IF NOT EXISTS combined_songs_song ON combined_songs(song_key)",
    ],
    75: [  # Echolot · Wished is no playlist any more: a download is no like. The hearts given before stay
        "ALTER TABLE discover_likes ADD COLUMN hearted INTEGER NOT NULL DEFAULT 0",
        "UPDATE discover_likes SET hearted = 2",
        "UPDATE sources SET playlist = 0 WHERE service = 'discover'",
        "UPDATE lists SET title = 'Downloads', playlist = 0 WHERE service = 'discover'",
    ],
    76: [  # your music folder: albums, and which song each file is (library/existing)
        *(f"ALTER TABLE existing ADD COLUMN {c} TEXT" for c in ("album", "album_artist", "released")),
        *(f"ALTER TABLE existing ADD COLUMN {c} INTEGER" for c in ("track", "disc")),
        "ALTER TABLE existing ADD COLUMN added TEXT NOT NULL DEFAULT ''",
        *(f"ALTER TABLE existing ADD COLUMN {c} TEXT" for c in ("song", "near", "picked")),
    ],
    77: [  # how loud the files are, jobs that keep failing, and the setup guide, for new installs only (web/setup)
        "CREATE TABLE IF NOT EXISTS loudness (path TEXT PRIMARY KEY, duration REAL NOT NULL, kbps INTEGER NOT NULL, "
        "lufs REAL NOT NULL) WITHOUT ROWID",
        "ALTER TABLE jobs ADD COLUMN fails INTEGER NOT NULL DEFAULT 0",
        "INSERT OR IGNORE INTO meta (key, value) SELECT 'setup', 'done' WHERE EXISTS (SELECT 1 FROM users)",
        # Germany was the country unless one was set. It stays for those who have run so
        "INSERT INTO settings (section, value, updated) SELECT 'spotify', '{\"market\": \"DE\"}', datetime('now') WHERE "
        "EXISTS (SELECT 1 FROM users) ON CONFLICT (section) DO UPDATE SET value = json_insert(value, '$.market', 'DE')",
    ],
    78: [  # the snapshots once instead of twice (their index held every column), a column no version uses, a job that
        # is part of Covers now, and Lyrics as a setting (it was a job to switch off on the schedule)
        "CREATE TABLE snapshots_new (ts TEXT NOT NULL, metric TEXT NOT NULL, key TEXT NOT NULL DEFAULT '', "
        "value REAL NOT NULL, PRIMARY KEY (metric, ts, key)) WITHOUT ROWID",
        "INSERT INTO snapshots_new (metric, ts, key, value) SELECT metric, ts, key, value FROM snapshots ORDER BY 1, 2, 3",
        "DROP TABLE snapshots",
        "ALTER TABLE snapshots_new RENAME TO snapshots",
        "ALTER TABLE lossy_sourced DROP COLUMN master",
        "DELETE FROM jobs WHERE name = 'covers_release'",
        "DELETE FROM worker_runs WHERE job = 'covers_release'",
        "DELETE FROM worker_log WHERE job = 'covers_release'",
        "INSERT INTO settings (section, value, updated) SELECT 'files', '{\"lyrics\": false}', datetime('now') FROM settings "
        "WHERE section = 'schedule' AND json_type(value, '$.lyrics') = 'null' ON CONFLICT (section) DO UPDATE SET "
        "value = json_set(value, '$.lyrics', json('false'))",
    ],
    79: [  # whom Spotify credits on a followed artist's songs instead of them: those not theirs are looked up again, and
        # who is on their own releases. And each user's light or dark pages and accent colour
        "ALTER TABLE artist_isrcs ADD COLUMN credits TEXT",
        "DELETE FROM artist_isrcs WHERE NOT theirs",
        "UPDATE artist_settings SET sp_read = NULL",
        "CREATE TABLE IF NOT EXISTS spotify_profiles (id TEXT PRIMARY KEY, own INTEGER NOT NULL, read TEXT NOT NULL) "
        "WITHOUT ROWID",
        "ALTER TABLE users ADD COLUMN scheme TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE users ADD COLUMN accent TEXT NOT NULL DEFAULT ''",
    ],
}


def play_url(songs: str = "s") -> str:
    """SQL: the link that plays a song (table alias `songs`): its url, else the track Spotify relinked it to
    (availability replaced). Its own link misplays: Spotify's desktop app counts only playable tracks, so a
    greyed-out one before it starts the next song."""
    return (
        f"coalesce({songs}.url, (SELECT 'https://open.spotify.com/track/' || substr(detail, 9) FROM availability "
        f"WHERE song_key = {songs}.key AND state = 'replaced' AND detail LIKE 'spotify:%'))"
    )


PRAGMAS = (
    "PRAGMA foreign_keys = ON",
    "PRAGMA synchronous = NORMAL",  # in WAL mode: a commit waits for no fsync; a power cut may lose the last ones only
    "PRAGMA cache_size = -32768",  # KiB
    "PRAGMA mmap_size = 268435456",  # reads from the pages the OS caches, shared by every connection
    "PRAGMA temp_store = MEMORY",  # the temporary tables of a query (an IN list of a user's songs)
)


def connect(path: Path) -> sqlite3.Connection:
    # one connection per request or job; FastAPI may open and use it on different threads
    con = sqlite3.connect(path, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    for pragma in PRAGMAS:
        con.execute(pragma)
    return con


_MIGRATING = locks.Lock("migrate")


def init(path: Path) -> None:
    """Create the database, or bring it to this schema (from version 12 on)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _MIGRATING, contextlib.closing(connect(path)) as con:  # (the web server and the worker start together)
        con.execute("PRAGMA journal_mode = WAL")  # readers don't wait for the jobs' writes
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and not con.execute("SELECT 1 FROM sqlite_master").fetchone():
            con.executescript(f"BEGIN; {SCHEMA}; PRAGMA user_version = {VERSION}; COMMIT;")
            version = VERSION
        elif not 12 <= version <= VERSION:
            raise RuntimeError(f"{path} has database schema {version}; this Echolot needs {VERSION}")
        if version < VERSION:
            backup(con, path, version)
        for step in range(version + 1, VERSION + 1):
            con.executescript(f"BEGIN; {'; '.join(MIGRATIONS[step])}; PRAGMA user_version = {step}; COMMIT;")


BACKUPS = 10  # the newest schema backups kept (backup); older ones of that name go
_BACKUP = re.compile(r"echolot-\d{8}-\d{6}-v\d+\.db")  # backup's names (deploy.sh writes the same); others stay


def backup(con: sqlite3.Connection, path: Path, version: int) -> Path | None:
    """A copy of the database before its schema changes, in backups/ beside it (as deploy.sh makes one, so
    an update by `docker compose pull` gets one too); none if one of this version is less than an hour old.
    The newest BACKUPS of these are kept."""
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    recent = [p for p in folder.glob(f"echolot-*-v{version}.db") if time.time() - p.stat().st_mtime < 3600]
    if recent:
        return None
    dest = folder / f"echolot-{time.strftime('%Y%m%d-%H%M%S')}-v{version}.db"
    partial = dest.with_name(dest.name + ".partial")  # (a failed copy, a full disk, never passes as recent)
    try:
        con.execute("VACUUM INTO ?", (str(partial),))
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.replace(dest)
    ours = sorted((p for p in folder.iterdir() if _BACKUP.fullmatch(p.name)), key=lambda p: p.stat().st_mtime)
    for old in ours[:-BACKUPS]:
        old.unlink()
    return dest


DAILY = 7  # the newest daily copies kept (daily_backup)
_DAILY = re.compile(r"daily-\d{8}\.db")  # their names. Not echolot-…: deploy.sh and backup count those by theirs
_DAILY_PART = re.compile(r"daily-\d{8}\.db\.partial")
DAILY_RETRY = 3600  # s before a copy that failed is tried again
DAILY_ERROR = "daily_backup_error"  # meta: "<unix time> <why>" of the last try, none after a copy


def daily_backup(con: sqlite3.Connection, path: Path) -> str:
    """The day's copy of the database, in backups/ beside those from before a schema change (backup), which it leaves
    alone: checked before it counts, the newest DAILY kept. What it did, for the upkeep's line ('' for nothing).
    It never raises: a copy that failed is noted (last_backup) and tried again after DAILY_RETRY."""
    try:
        folder = path.parent / "backups"
        dest = folder / f"daily-{time.strftime('%Y%m%d')}.db"
        tried = float(get_meta(con, DAILY_ERROR).partition(" ")[0] or 0)
        if dest.exists() or abs(time.time() - tried) < DAILY_RETRY:
            return ""
        if why := _copy_daily(con, path, dest):
            log.warning("No daily backup: %s", why)
            with con:
                set_meta(con, DAILY_ERROR, f"{time.time():.0f} {why}")
            return f"no daily backup: {why}"
        with con:
            con.execute("DELETE FROM meta WHERE key = ?", (DAILY_ERROR,))
        for old in _dailies(folder)[:-DAILY]:
            old.unlink()
        return "database backed up"
    except (OSError, ValueError, sqlite3.Error) as e:
        log.warning("The daily backup: %s", e)
        return f"no daily backup: {e}"


def _copy_daily(con: sqlite3.Connection, path: Path, dest: Path) -> str:
    """Copies the database to `dest`: '' once it is there and sound, else why not."""
    partial = dest.with_name(dest.name + ".partial")
    try:
        dest.parent.mkdir(exist_ok=True)
        for left in dest.parent.iterdir():  # (of a copy cut off by a restart)
            if _DAILY_PART.fullmatch(left.name):
                left.unlink()
        wal = path.with_name(path.name + "-wal")
        size = path.stat().st_size + (wal.stat().st_size if wal.exists() else 0)
        if shutil.disk_usage(dest.parent).free < 2 * size:
            return "too little free space"
        con.execute("VACUUM INTO ?", (str(partial),))
        if not _sound(partial, con.execute("PRAGMA user_version").fetchone()[0]):
            return "the copy is damaged"
        shutil.copymode(path, partial)
        partial.replace(dest)
        return ""
    except (OSError, sqlite3.Error) as e:
        return str(e)
    finally:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)


def _sound(copy: Path, version: int) -> bool:
    """Whether a copy opens, has the schema `version` and passes SQLite's integrity check."""
    try:
        with contextlib.closing(sqlite3.connect(f"{copy.absolute().as_uri()}?mode=ro&immutable=1", uri=True)) as con:
            same = con.execute("PRAGMA user_version").fetchone()[0] == version
            return same and con.execute("PRAGMA integrity_check(1)").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


def _dailies(folder: Path) -> list[Path]:
    """The daily copies, oldest first."""
    return sorted(p for p in folder.iterdir() if _DAILY.fullmatch(p.name)) if folder.is_dir() else []


def last_backup(con: sqlite3.Connection, path: Path) -> dict[str, Any]:
    """The daily copies for the settings page: their folder, when the newest was made (unix time, None without one)
    and why the last try failed ('' if it did not)."""
    folder, made = path.parent / "backups", None
    with contextlib.suppress(OSError):  # (a folder that cannot be read must not take the page down)
        made = int(copies[-1].stat().st_mtime) if (copies := _dailies(folder)) else None
    return {"folder": folder, "made": made, "error": get_meta(con, DAILY_ERROR).partition(" ")[2]}


def now(shift: timedelta = timedelta()) -> str:
    """The local time as the tables hold it (2026-12-23T21:05:00), or the one `shift` from now."""
    return (datetime.now() + shift).isoformat(timespec="seconds")


def get_meta(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
