"""Bandcamp offers of the SoundCloud songs without a genuine lossless copy: the Bandcamp track a song's
SoundCloud page links to (buy link, description), with its price, stored in `bandcamp` for the Buy page. A
free download (no email asked) is fetched and filed like any download. The pages' other free downloads go
into `free_links`: a Dropbox file is fetched the same way, a gate is listed (Hypeddit's got by `gates`).
Short links (lnk.to, bit.ly) count as where they lead (services/short_links); one Echolot can't follow is
listed for someone to paste where it leads (`short_links`), unless the page has a link Echolot can use.
After New SoundCloud songs only the songs never looked at (Bandcamp only for a link); by hand (Refresh on
the Buy page) every one again, a stored offer's own page too. Bandcamp's bot check (bandcamp.Challenged)
ends the run.
"""

import dataclasses
import datetime
import shutil
import sqlite3
import time
from typing import TYPE_CHECKING

from echolot import db
from echolot.jobs import acquire
from echolot.library import audio, filing, identity, origin
from echolot.services import bandcamp, free_links, hypeddit, short_links
from echolot.services import soundcloud as sc_api
from echolot.settings import options

if TYPE_CHECKING:
    from echolot.jobs.worker import Run

UNREAD = "page did not come"  # bandcamp.result of a song whose first look failed: looked at again after a day
_AGAIN = f"b.result = '{UNREAD}' AND b.checked < strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime', '-1 day')"
SONGS = (
    f"SELECT s.*, iif({_AGAIN}, NULL, b.song_key) AS looked, b.url AS offer_url, b.result AS offer_result, "
    "fl.song_key AS looked_free, fl.url AS free_url, fl.result AS free_result "
    "FROM wanted s LEFT JOIN files f ON f.path = s.file LEFT JOIN bandcamp b ON b.song_key = s.key "
    "LEFT JOIN free_links fl ON fl.song_key = s.key "
    "WHERE s.service = 'soundcloud' AND NOT s.close_match AND (s.file IS NULL OR f.quality != 'lossless') "
    "ORDER BY s.key"
)
RETRY = ("", "download failed")  # results after which a free download is tried again (code() of the result)
NEEDS_LINK = "needs link"  # free_links.result of a short link Echolot can't follow: someone pastes where it leads
REFUSED = "bandcamp_refused"  # meta: when Bandcamp last asked for its bot check or refused (ISO time)
COOLDOWN = datetime.timedelta(hours=24)  # after REFUSED, runs not by hand leave Bandcamp alone this long


def _resting(con: sqlite3.Connection) -> str:
    """When Bandcamp last refused, while it is left alone for it (COOLDOWN); else ''."""
    refused = db.get_meta(con, REFUSED)
    resting = refused and datetime.datetime.fromisoformat(refused) + COOLDOWN > datetime.datetime.now()
    return refused if resting else ""


def waits(con: sqlite3.Connection) -> bool:
    """Whether songs were never looked at, and Bandcamp may be asked."""
    never = f"SELECT 1 FROM ({SONGS}) WHERE looked IS NULL OR looked_free IS NULL LIMIT 1"
    return con.execute(never).fetchone() is not None and not _resting(con)


def run(run: "Run") -> str:
    every = run.trigger == "manual"
    con = run.connect()
    try:
        if not every and (refused := _resting(con)):
            return f"Bandcamp refused at {refused[11:16]}: left alone for a day (Refresh asks again)"
        rows = run.todo([r for r in con.execute(SONGS) if every or r["looked"] is None or r["looked_free"] is None])
        token = sc_api.any_token(con, run.vault)
        pasted = dict(con.execute("SELECT url, target FROM short_links").fetchall())
    finally:
        con.close()
    if not rows:
        return "nothing new"
    if not token:
        return "no SoundCloud login"
    links: dict[str, list[str]] = {}  # a track SoundCloud no longer has: none
    others: dict[str, list[free_links.Link]] = {}
    shorts: dict[str, short_links.Short] = {}  # (a link on several pages is asked once)
    ids = [r["key"].removeprefix("soundcloud:") for r in rows]
    try:
        for i in range(0, len(ids), 50):
            for t in sc_api.tracks(token, ids[i : i + 50]):
                links[f"soundcloud:{t['id']}"], others[f"soundcloud:{t['id']}"] = _links(t, pasted, shorts)
    except sc_api.SoundCloudError as e:
        return str(e)
    offers = free = filed = gates = 0
    try:
        for n, row in enumerate(rows, 1):
            if run.ending(n, len(rows)):
                break
            want = acquire._want(row)
            run.say(f"{run.of(n, len(rows))}: {want.artist} – {want.title}", n - 1, len(rows))
            con = run.connect()
            try:
                link = next(iter(others.get(row["key"]) or []), None)
                if every or row["looked_free"] is None:
                    result = _free_link(run, con, row, link, want)
                    filed += result in ("new", "upgrade")
                    gates += bool(link and not link.fetch)
                    if result in ("new", "upgrade"):
                        run.handled.add(row["key"])
                        continue  # (lossless now: no Bandcamp offer needed)
            finally:
                con.close()
            if not (every or row["looked"] is None):
                run.handled.add(row["key"])
                continue  # (its Bandcamp page was read before: only by hand again)
            urls = links.get(row["key"]) or []
            if every and row["offer_url"] and row["offer_url"] not in urls:
                urls = [*urls, row["offer_url"]]  # (found by other means than a link: read again, kept if there)
            o, unread = _offer(urls, want.title, want.length)
            if unread and not o and row["looked"] is not None:
                run.note(f"{want.artist} – {want.title}: Bandcamp's page did not come, kept as it was")
                run.handled.add(row["key"])
                continue  # (a page that did not come is no lost offer)
            con = run.connect()
            try:
                result = row["offer_result"] or "" if o and o.url == row["offer_url"] else ""
                if o and o.free and code(result) in RETRY:
                    result = _download(run, con, o, want)
                    filed += result in ("new", "upgrade")
                    run.note(f"{want.artist} – {want.title}: free on Bandcamp, {result}")
                _store(con, row["key"], o, UNREAD if unread and not o else result)
            finally:
                con.close()
            run.handled.add(row["key"])
            offers += o is not None
            free += bool(o and o.free)
    except bandcamp.Challenged as e:
        con = run.connect()
        try:
            with con:
                db.set_meta(con, REFUSED, datetime.datetime.now().isoformat(timespec="seconds"))
        finally:
            con.close()
        run.note(f"{e}: stopped")
        return f"stopped: {e} ({offers} offers before)"
    finally:
        shutil.rmtree(run.paths.inbox("bandcamp"), ignore_errors=True)
        shutil.rmtree(run.paths.inbox("free-links"), ignore_errors=True)
    if filed:
        run.after.add("library")
    done = (
        f"{len(run.handled)} songs looked at: {offers} on Bandcamp, {free} free"
        + (f", {gates} free downloads to get by hand" if gates else "")
        + (f", {filed} filed" if filed else "")
    )
    return done + run.gave_way()


def _links(
    t: dict, pasted: dict[str, str], shorts: dict[str, short_links.Short]
) -> tuple[list[str], list[free_links.Link]]:
    """A SoundCloud track's Bandcamp pages and free downloads, its short links counted as where they lead (a pasted
    target, else asked once a run: `shorts`). One Echolot can't follow comes last, to paste where it leads."""
    buy, label, text = t.get("purchase_url"), t.get("purchase_title"), t.get("description")
    found = []
    for url in short_links.find(buy, text):
        if url not in shorts:
            known = short_links.Short(url, short_links.host(url), (pasted[url],), False) if url in pasted else None
            shorts[url] = known or short_links.resolve(url)
        found.append(shorts[url])
    paste = [
        free_links.Link(s.url, s.host, label if s.url in short_links.find(buy) else "", False, paste=True)
        for s in found
        if s.by_hand
    ]
    buy, text = short_links.expand(buy, found), short_links.expand(text, found)
    return bandcamp.links(buy, text), free_links.links(buy, label, text) + paste


def _offer(urls: list[str], title: str, seconds: float) -> tuple[bandcamp.Offer | None, bool]:
    """(The first linked page with the song's track, whether a page did not come: a timeout or an error, not
    a page that is gone.)"""
    unread = False
    for url in urls:
        try:
            if o := bandcamp.offer(url, title, seconds):
                return o, unread
        except bandcamp.Challenged:
            raise
        except bandcamp.Gone:
            continue
        except bandcamp.BandcampError:
            unread = True
    return None, unread


def _free_link(
    run: "Run", con: sqlite3.Connection, row: sqlite3.Row, link: free_links.Link | None, want: filing.Want
) -> str:
    """Store the song's free download outside Bandcamp (or that it has none); a file is fetched and filed
    (again only after a failed download, or when the link changed): what it came to."""
    result = row["free_result"] or "" if link and link.url == row["free_url"] else ""
    if link and link.paste:
        result = NEEDS_LINK
    elif link and link.fetch and code(result) in RETRY:
        result = _fetch(run, con, link, want)
        run.note(f"{want.artist} – {want.title}: free on {link.site}, {result}")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    values = (link.url, link.site, link.label, int(link.fetch)) if link else ("", "", "", 0)
    with con:
        con.execute(
            "INSERT OR REPLACE INTO free_links (song_key, url, site, label, fetch, result, checked) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["key"], *values, result, now),
        )
    return result


def _fetch(run: "Run", con: sqlite3.Connection, link: free_links.Link, want: filing.Want) -> str:
    """Download a linked file and file it as a free Bandcamp FLAC is (_download): the same audio as the song's
    copy replaces it if it is better; anything else waits in Review."""
    try:
        got = free_links.fetch(link, run.paths.inbox("free-links") / want.key.replace(":", "-"))
        got = free_links.unpack(got, want.title, want.length)
        prepared = audio.prepare(got, options.get(con, options.Files).keep_hires)
    except free_links.LinkError as e:
        return f"download failed: {e}"
    except free_links.NoTrack as e:
        return _no_track(e)
    except audio.Rejected as e:
        return f"bad file: {e}"
    return _file(run, con, want, prepared, got.stem, (), link.url, link.site.lower())


def code(result: str) -> str:
    """A stored result without what it says: "download failed: timed out" is "download failed"."""
    return result.split(":", 1)[0]


def _no_track(e: free_links.NoTrack) -> str:
    """The result of a download without the song: what it holds, to get by hand when Echolot can't open it."""
    return f"{'by hand' if e.by_hand else 'no song'}: {e}"


def _store(con: sqlite3.Connection, key: str, o: bandcamp.Offer | None, result: str) -> None:
    """The song's offer, or that it has none (url ''): it is looked at again only by hand (UNREAD: after a day)."""
    now = datetime.datetime.now().isoformat(timespec="seconds")
    row = (key, o.url, o.artist, o.title, o.seconds, o.price, o.currency, int(o.free)) if o else (key, "", "", "", 0)
    with con:
        if o:
            con.execute(
                "INSERT OR REPLACE INTO bandcamp (song_key, url, artist, title, seconds, price, currency, free, result, "
                "checked) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*row, result, now),
            )
        else:
            con.execute(
                "INSERT OR REPLACE INTO bandcamp (song_key, url, artist, title, seconds, result, checked) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (*row, result, now),
            )


def _download(run: "Run", con: sqlite3.Connection, o: bandcamp.Offer, want: filing.Want) -> str:
    """Fetch a free track's FLAC and file it with the same checks as a SoundCloud song's FLAC from Soulseek: the
    audio of the song's copy in another codec replaces it; anything else waits in Review (the names on Bandcamp
    are the artist's, SoundCloud's an uploader's: only you can tell)."""
    try:
        got = bandcamp.free_flac(o, run.paths.inbox("bandcamp") / want.key.replace(":", "-"))
        prepared = audio.prepare(got, options.get(con, options.Files).keep_hires)
    except bandcamp.Challenged:
        raise
    except bandcamp.BandcampError:
        return "download failed"
    except audio.Rejected as e:
        return f"bad file: {e}"
    want = dataclasses.replace(want, artists=[*want.artists, o.artist])  # Bandcamp's artist is the song's too
    return _file(run, con, want, prepared, got.stem, (o.artist,), o.url, "bandcamp")


def _file(
    run: "Run",
    con: sqlite3.Connection,
    want: filing.Want,
    prepared: audio.Prepared,
    name: str,
    folders: tuple[str, ...],
    url: str,
    source: str,
    origin_kind: str = "",
) -> str:
    heard = want.heard(con, prepared.path)
    same = acquire._same_audio(run, con, want, prepared)
    if origin_kind and not same and (copy := _copy(con, want)):  # the artist's own file: its audio decides
        said = identity.compare(prepared.path, run.paths.tracks / copy)
        if said.startswith("same audio"):  # (lossy against lossy stays under same_master's bar)
            same = (copy, f"{said} as your copy")
        elif said.startswith("another version") and heard.verdict != "same":
            heard = identity.Evidence("other", f"{said} than your copy")
    found = {"file_name": name, "folders": folders, "fake": prepared.fake, "heard": heard, "url": url}
    checks = {"strict": True, "probable": False, "confirm": not same, "trusted": bool(origin_kind)}
    if same:
        checks |= {"same_audio": same[1], "replaces": same[0]}
        seconds, kbps = audio.probe(prepared.path)
        sure = bool(origin_kind and want.length and abs(seconds - want.length) <= 1)
        better = sure and not prepared.fake and kbps > audio.probe(run.paths.tracks / same[0])[1]
        checks |= {"sure": sure, "replace": better}  # the artist's same audio at a higher bitrate takes over
    action, dest = filing.file_into(con, run.paths, prepared.path, want, source, **found, **checks)
    if dest and action in ("new", "upgrade"):
        acquire.finish(run, con, dest, want)
        if origin_kind:  # the file is the artist's own (a free download): kept even lossy, off the Buy list
            origin.note(con, want.key, dest.relative_to(run.paths.tracks).as_posix(), origin_kind)
    return action


def _copy(con: sqlite3.Connection, want: filing.Want) -> str | None:
    row = con.execute("SELECT file FROM songs WHERE key = ?", (want.key,)).fetchone()
    return row[0] if row and row[0] else None


GATE_SITE = "Hypeddit"  # the only gate site that does not check the steps it asks for
GATE_RETRY = ("", "download failed", "needs email")  # results a gate run tries (again), as code() gives them
GATE_PACE = 2  # seconds between gates
GATES = (  # the songs whose gate to get; params: GATE_SITE, *GATE_RETRY
    "SELECT s.*, fl.url AS gate_url FROM wanted s JOIN free_links fl ON fl.song_key = s.key "
    "LEFT JOIN files f ON f.path = s.file WHERE fl.site = ? AND fl.url > '' "
    "AND substr(fl.result, 1, instr(fl.result || ':', ':') - 1) IN (?, ?, ?) "  # (its code())
    "AND NOT s.close_match AND (s.file IS NULL OR f.quality != 'lossless') "
    "AND NOT EXISTS (SELECT 1 FROM origins o WHERE o.song_key = s.key) ORDER BY s.key"
)
_GATE_NOTE = {  # a filing action as the log tells it
    "new": "filed",
    "upgrade": "replaced your copy",
    "confirm": "waits in Review",
    "duplicate": "no better than your copy",
    "wrong-song": "not the song",
    "mismatch": "another length",
}


def gates(run: "Run") -> str:
    """Get the Hypeddit free downloads of lossy songs and file them as the artist's own (origin free): the same
    audio replaces your copy, a different one waits in Review. On demand from the Buy page; an email gate needs the
    address in Settings, else it waits (needs email)."""
    con = run.connect()
    try:
        email = options.get(con, options.Files).gate_email
        rows = run.todo([dict(r) for r in con.execute(GATES, (GATE_SITE, *GATE_RETRY))])
    finally:
        con.close()
    if not rows:
        return "nothing to get"
    run.queue = [r["key"] for r in rows]
    got = review = waiting = nothing = 0
    try:
        for n, row in enumerate(rows, 1):
            if run.ending(n, len(rows)):
                break
            if n > 1:
                time.sleep(GATE_PACE)
            want = acquire._want(row)
            run.say(f"{run.of(n, len(rows))}: {want.artist} – {want.title}", n - 1, len(rows))
            con = run.connect()
            try:
                result = _gate(run, con, row, email, want)
                run.handled.add(row["key"])
            finally:
                con.close()
                run.fetching.pop(row["key"], None)  # (after handled: Buy shows it done, never waiting again)
            got += result in ("new", "upgrade")
            review += result == "confirm"
            waiting += result == "needs email"
            nothing += result not in ("new", "upgrade", "confirm", "needs email")
    finally:
        shutil.rmtree(run.paths.inbox("hypeddit"), ignore_errors=True)
        shutil.rmtree(run.paths.inbox("bandcamp"), ignore_errors=True)
    if got:
        run.after.add("library")
    done = f"{len(run.handled)} gates: {got} filed"
    done += f", {review} in Review" if review else ""
    done += f", {waiting} need an email" if waiting else ""
    done += f", {nothing} without a file" if nothing else ""
    return done + run.gave_way()


def _gate(run: "Run", con: sqlite3.Connection, row: dict, email: str, want: filing.Want) -> str:
    """Fetch and file one gate; its result (also stored in free_links). The run's `fetching` says the stage."""
    url, stage = row["gate_url"], {"stage": "Opening the page"}
    run.fetching[row["key"]] = stage
    try:
        gate = hypeddit.read(url)
        if gate.email and not email:
            result, note = "needs email", "wants an email (set one in Settings → Files)"
        else:
            file = hypeddit.unlock(gate, email)
            stage["stage"] = f"Downloading {file.size / 1e6:.0f} MB" if file.size >= 1e6 else "Downloading"
            got = hypeddit.fetch(file, run.paths.inbox("hypeddit") / want.key.replace(":", "-"))
            stage["stage"] = "Checking the audio"
            got = free_links.unpack(got, want.title, want.length)
            prepared = audio.prepare(got, options.get(con, options.Files).keep_hires)
            result = _file(run, con, want, prepared, got.stem, (), url, GATE_SITE.lower(), origin_kind="free")
            note = _GATE_NOTE.get(result, result)
    except hypeddit.Elsewhere as e:
        stage["stage"] = "Reading the page it leads to"
        result, note = f"elsewhere: {e}", f"leads to {e}{_elsewhere(run, con, str(e), want)}"
    except hypeddit.NoFile as e:
        result, note = "no file", str(e)
    except hypeddit.GateError as e:
        result, note = f"download failed: {e}", str(e)
    except free_links.NoTrack as e:
        result, note = _no_track(e), str(e)
    except audio.Rejected as e:
        result, note = f"bad file: {e}", str(e)
    run.note(f"{want.artist} – {want.title}: {GATE_SITE}, {note}")
    now = datetime.datetime.now().isoformat(timespec="seconds")
    with con:
        con.execute("UPDATE free_links SET result = ?, checked = ? WHERE song_key = ?", (result, now, row["key"]))
    return result


def _elsewhere(run: "Run", con: sqlite3.Connection, url: str, want: filing.Want) -> str:
    """A gate that leads to a Bandcamp page: its offer is stored as if the song's page linked it, a free download
    fetched. What came of it, for the log."""
    if not bandcamp.links(url):
        return ""
    known = con.execute("SELECT url FROM bandcamp WHERE song_key = ?", (want.key,)).fetchone()
    if known and known[0]:
        return ""  # (the song's own link to Bandcamp stays)
    try:
        o, _ = _offer([url], want.title, want.length)
        result = _download(run, con, o, want) if o and o.free else ""
    except bandcamp.Challenged as e:
        return f", {e}"
    if not o:
        return ", not the song's page"
    _store(con, want.key, o, result)
    return f", free on Bandcamp: {result}" if o.free else ", sold on Bandcamp"
