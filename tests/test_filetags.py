"""The File tags setting (library/cleaning, library/originals, jobs/filetags) on real files of every format: each
file's own tags are saved once, cleaning takes what players show wrongly, Keep puts it all back."""

import errno
import shutil
import sqlite3
import threading
import wave
from pathlib import Path

import pytest
from mutagen import File, MutagenError
from mutagen.flac import FLAC

from echolot import db
from echolot.config import Settings
from echolot.jobs import filetags
from echolot.jobs.schedule import BY_NAME
from echolot.jobs.worker import Run
from echolot.library import catalog, cleaning, filing, originals, tagging
from echolot.library.filing import Paths, Want
from echolot.settings import options
from echolot.settings.vault import Vault

AUDIO = Path(__file__).parent / "fixtures" / "audio"
FORMATS = ["flac", "mp3", "m4a", "opus", "wav"]
REL = "Kölsch/Kölsch - Goldfisch"
PAGE = "https://open.spotify.com/track/goldfisch"


@pytest.fixture
def env(tmp_path: Path):
    paths = Paths(tmp_path / "music")
    paths.tracks.mkdir(parents=True)
    db.init(tmp_path / "echolot.db")
    con = db.connect(tmp_path / "echolot.db")
    yield con, paths
    con.close()


def copy(paths: Paths, ext: str, rel: str = REL) -> Path:
    dest = paths.tracks / f"{rel}.{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(AUDIO / f"silence.{ext}", dest)
    return dest


def add_song(con: sqlite3.Connection, key: str, title: str, file: str, album: str = "Goldfisch") -> None:
    row = (key, "Kölsch", title, album, file, "2019-03-01", 1, 1)
    sql = "INSERT INTO songs (key, service, artist, title, length, album, file, released, track, tracks) "
    with con:
        con.execute(sql + "VALUES (?, 'spotify', ?, ?, 1, ?, ?, ?, ?, ?)", row)


def messy(p: Path, ext: str, album: str = "Old Comp", mbid: str = "mbid-1", comment: str = "") -> None:
    """An uploader's tags as rips come: a rip site's stamp (PMEDIA, a typed field failing), another site's link,
    a DJ tool's rating and note as the remixer, another release's album facts, beside a real label, the genre,
    DJ data and ReplayGain."""
    comment = comment or "Downloaded from https://3ost.ru"
    m = File(p)
    if m.tags is None:
        m.add_tags()
    t = m.tags
    if ext in ("mp3", "wav"):
        from mutagen.id3 import COMM, GEOB, TALB, TBPM, TCMP, TCON, TCOP, TIT1, TKEY, TLAN, TPE4, TPUB, TXXX, WXXX

        for frame in (TLAN(text=["PMEDIA"]), TPUB(text=["PMEDIA"]), TCOP(text=["PMEDIA"]), TCON(text=["Techno"])):
            t.add(frame)
        t.add(TXXX(encoding=3, desc="LABEL", text=["Kompakt"]))
        t.add(WXXX(encoding=3, desc="", url="https://fordjonly.com"))
        t.add(GEOB(encoding=0, mime="application/octet-stream", filename="", desc="Serato Markers2", data=b"\x01\x02"))
        t.add(TKEY(text=["8A"]))
        t.add(TBPM(text=["124"]))
        t.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["-7.10 dB"]))
        t.add(TIT1(text=["04 Energy"]))
        t.add(TPE4(text=["Peak"]))
        t.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[mbid]))
        t.add(TALB(text=[album]))
        t.add(TXXX(encoding=3, desc="RELEASETYPE", text=["compilation"]))
        t.add(TCMP(text=["1"]))
        t.add(COMM(encoding=3, lang="eng", desc="", text=[comment]))
    elif ext == "m4a":
        from mutagen.mp4 import MP4FreeForm

        free = {"LANGUAGE": "PMEDIA", "PUBLISHER": "PMEDIA", "LABEL": "Kompakt", "WEBSITE": "https://fordjonly.com"}
        free |= {"initialkey": "8A", "replaygain_track_gain": "-7.10 dB", "REMIXER": "Peak"}
        free |= {"MusicBrainz Album Id": mbid, "RELEASETYPE": "compilation"}
        for k, v in free.items():
            t[f"----:com.apple.iTunes:{k}"] = [MP4FreeForm(v.encode())]
        t["----:com.serato.dj:markersv2"] = [MP4FreeForm(b"\x01\x02", dataformat=0)]
        t["\xa9gen"], t["tmpo"], t["\xa9grp"], t["\xa9alb"] = ["Techno"], [124], ["04 Energy"], [album]
        t["cprt"] = ["PMEDIA"]
        t["cpil"], t["\xa9cmt"] = True, [comment]
        t["----:com.apple.iTunes:MusicBrainz Album Type"] = []  # (an empty atom, as some taggers leave)
    else:
        values = {"language": "PMEDIA", "publisher": "PMEDIA", "copyright": "PMEDIA", "label": "Kompakt"}
        values |= {"website": "https://fordjonly.com"}
        values |= {"genre": "Techno", "serato_markers_v2": "AQID", "bpm": "124", "initialkey": "8A"}
        values |= {"replaygain_track_gain": "-7.10 dB", "grouping": "04 Energy", "remixer": "Peak"}
        values |= {"musicbrainz_albumid": mbid, "album": album, "releasetype": "compilation", "compilation": "1"}
        for k, v in (values | {"comment": comment}).items():
            t[k] = [v]
    m.save()


def theirs(p: Path) -> list[tuple[str, str]]:
    """The file's fields but Echolot's, with their values."""
    t = File(p).tags
    kind = originals.kind(t)
    found = [f for f in cleaning.fields(t, kind) if not cleaning.ours(f.name)]
    return sorted((f.key, repr(f.texts) if f.texts is not None else repr(t[f.key])) for f in found)


def names(p: Path) -> set[str]:
    t = File(p).tags
    return {f.name for f in cleaning.fields(t, originals.kind(t))}


def retag(con: sqlite3.Connection, rel: str, p: Path) -> tagging.Tags:
    tags = tagging.for_file(con, rel, p)
    assert tags is not None
    tagging.write(p, tags)
    return tags


@pytest.mark.parametrize("ext", FORMATS)
def test_clean_takes_what_players_show_wrongly_and_keep_brings_it_back(env, ext: str) -> None:
    con, paths = env
    p, rel = copy(paths, ext), f"{REL}.{ext}"
    messy(p, ext)
    add_song(con, "spotify:goldfisch", "Goldfisch", rel)
    assert originals.save(con, rel, p) and not originals.save(con, rel, p)  # (once)
    before = theirs(p)
    with con:
        options.update(con, options.Files, tags="keep")  # (a library from before)
    retag(con, rel, p)
    assert theirs(p) == before and "remixer" in names(p)
    with con:
        options.update(con, options.Files, tags="clean")
    tags = tagging.for_file(con, rel, p)
    assert tags.mode == "clean" and not tags.album_facts and tags.page == PAGE
    assert {"credits", "links", "stamp", "ratings", "album"} <= set(tagging.differs(p, tags))
    tagging.write(p, tags)
    text = tagging.read(p)["text"]
    for gone in ("PMEDIA", "fordjonly", "04 Energy", "Peak", "mbid-1", "3ost"):
        assert gone not in text, gone
    for kept in ("Techno", "Kompakt", "124", "8A", "-7.10 dB", PAGE):
        assert kept in text, kept
    assert "compilation" not in names(p) and "releasetype" not in names(p)
    assert any(cleaning.is_dj(n) for n in names(p) if n not in ("bpm", "initialkey"))  # the Serato markers stay
    assert tagging.differs(p, tagging.for_file(con, rel, p)) == []  # done: a second write changes nothing
    assert originals.state(con, rel)["mode"] == "clean"
    with con:
        options.update(con, options.Files, tags="reset")
    retag(con, rel, p)
    text = tagging.read(p)["text"]
    assert "Techno" not in text and "Kompakt" not in text and "-7.10 dB" in text and "8A" in text and PAGE in text
    with con:
        options.update(con, options.Files, tags="keep")
    retag(con, rel, p)
    assert theirs(p) == before  # all back as it came, the comment too
    assert originals.state(con, rel)["mode"] == "" and tagging.differs(p, tagging.for_file(con, rel, p)) == []


def test_a_comment_with_words_stays_and_the_release_date_is_one(env) -> None:
    """A DJ's note in the comment stays; the date is the release date too (Navidrome reads a FLAC's DATE as the
    recording's, an M4A's as the release's: one album would split)."""
    con, paths = env
    p, rel = copy(paths, "flac"), f"{REL}.flac"
    messy(p, "flac", comment="3A - 124")
    add_song(con, "spotify:goldfisch", "Goldfisch", rel)
    originals.save(con, rel, p)
    with con:
        options.update(con, options.Files, tags="clean")
    retag(con, rel, p)
    t = File(p).tags
    assert t["comment"] == ["3A - 124"] and t["releasedate"] == t["date"] == ["2019-03-01"]
    mp3, rel3 = copy(paths, "mp3", "Kölsch/Kölsch - Other"), "Kölsch/Kölsch - Other.mp3"
    add_song(con, "spotify:other", "Other", rel3)
    retag(con, rel3, mp3)  # (no original saved: nothing is cleaned)
    assert str(File(mp3).tags["TDRL"]) == "2019-03-01"


def test_keep_brings_back_the_release_facts_of_a_song_without_its_own(env) -> None:
    """The uploader's track total and year go with Reset; a song without release facts gets them back with Keep
    (Echolot takes them only when it writes its own)."""
    con, paths = env
    p, rel = copy(paths, "flac"), f"{REL}.flac"
    messy(p, "flac")
    m = File(p)
    m.tags["totaltracks"], m.tags["year"] = ["12"], ["2011"]
    m.save()
    add_song(con, "spotify:goldfisch", "Goldfisch", rel)
    with con:
        con.execute("UPDATE songs SET released = NULL")
        options.update(con, options.Files, tags="reset")
    originals.save(con, rel, p)
    before = theirs(p)
    assert not retag(con, rel, p).facts and "totaltracks" not in names(p) and "year" not in names(p)
    with con:
        options.update(con, options.Files, tags="keep")
    retag(con, rel, p)
    assert theirs(p) == before


def test_album_facts_stay_while_the_albums_files_agree(env) -> None:
    """An album's MusicBrainz release stays when all its files say it, of its name, and no other album's file
    does; a file from that release on another album takes it from all (the job retags the others)."""
    con, paths = env
    with con:
        options.update(con, options.Files, tags="clean")
    files = []
    for title in ("Goldfisch", "Grey"):
        p, rel = copy(paths, "flac", f"Kölsch/Kölsch - {title}"), f"Kölsch/Kölsch - {title}.flac"
        messy(p, "flac", album="Goldfisch")
        add_song(con, f"spotify:{title.lower()}", title, rel)
        originals.save(con, rel, p)
        files.append((rel, p))
    for rel, p in files:
        assert retag(con, rel, p).album_facts
    for rel, p in files:
        assert retag(con, rel, p).album_facts and File(p).tags["musicbrainz_albumid"] == ["mbid-1"]
    assert "compilation" in names(files[0][1])  # the release's, as all its files say
    assert filetags._waiting(con) == []
    p, rel = copy(paths, "flac", "Kölsch/Kölsch - Loop"), "Kölsch/Kölsch - Loop.flac"
    messy(p, "flac", album="Goldfisch")
    add_song(con, "spotify:loop", "Loop", rel, album="1977")
    originals.save(con, rel, p)
    assert not retag(con, rel, p).album_facts
    assert filetags._waiting(con) == [rel for rel, _ in files]  # their facts are no longer the album's
    for rel, p in files:
        assert not retag(con, rel, p).album_facts and "musicbrainz_albumid" not in File(p).tags
    assert filetags._waiting(con) == []


def wav(paths: Paths, name: str) -> Path:
    path = paths.inbox("soulseek") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(100)
        w.writeframes(b"\x80" * 100 * 200)
    return path


def test_a_files_own_tags_follow_it(env) -> None:
    """Saved as it is filed, kept through a rename, kept with it while retired and back with it when put back,
    gone with the inbox day."""
    con, paths = env
    src = wav(paths, "a.wav")
    m = File(src)
    m.add_tags()
    from mutagen.id3 import TCON

    m.tags.add(TCON(text=["Techno"]))
    m.save()
    _, dest = filing.file_into(con, paths, src, Want("No Chasa", "MASTER DISASTER"), "x")
    rel = dest.relative_to(paths.tracks).as_posix()
    assert originals.values(originals.load(con, rel), "TCON") == ["Techno"]
    entry = catalog.Catalog.from_db(con).entries[0]
    dest = filing.rename(con, paths, entry, "No Chasa", "MASTER DISASTER (EXTENDED MIX)", "close match")
    new = dest.relative_to(paths.tracks).as_posix()
    assert originals.load(con, rel) is None and originals.values(originals.load(con, new), "TCON") == ["Techno"]
    retired = filing.retire(con, paths, catalog.Catalog.from_db(con).entries[0], "replaced by hand")
    inbox = filing.event_path(paths, retired)
    assert inbox.startswith(originals.RETIRED) and originals.load(con, inbox) and not originals.load(con, new)
    with filing.LOCK:
        filing.place_back(con, paths, retired, dest)
    assert originals.values(originals.load(con, new), "TCON") == ["Techno"]
    filing.retire(con, paths, catalog.Catalog.from_db(con).entries[0], "replaced by hand")
    originals.forget(con, [inbox.rsplit("/", 2)[0]])  # (filing.purge's: the day's folder)
    assert con.execute("SELECT count(*) FROM tag_originals").fetchone()[0] == 0


def test_the_job_saves_the_files_from_before_then_follows_the_setting(bare_settings: Settings) -> None:
    """A library from before (Keep): the job saves every file's tags and changes none; switched to Clean, it
    cleans the files Echolot tags; back on Keep, it puts all back, also in a file that names another song since.
    Nothing waits after a run (upkeep: due), a file is noted as cleaned only once it is."""
    settings = bare_settings
    tracks = settings.library_dir
    p = tracks / f"{REL}.flac"
    p.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(AUDIO / "silence.flac", p)
    messy(p, "flac")
    con = db.connect(settings.db_path)
    with con:
        options.update(con, options.Files, tags="keep")
    add_song(con, "spotify:goldfisch", "Goldfisch", f"{REL}.flac")
    catalog.scan(con, tracks)
    before = theirs(p)

    def run() -> str:
        r = Run(BY_NAME["filetags"], settings, Vault.from_env(settings.data_dir, {}), "manual")
        r.stop = threading.Event()
        return filetags.run(r)

    assert filetags.due(con)
    assert run().startswith("4 saved") and not filetags.due(con)  # (the 3 others are not audio mutagen reads)
    assert theirs(p) == before
    with con:
        options.update(con, options.Files, tags="clean")
    assert filetags.due(con)
    assert run() == "1 cleaned" and not filetags.due(con)
    assert "PMEDIA" not in tagging.read(p)["text"]
    with con:
        options.update(con, options.Files, tags="keep")
    assert run() == "1 put back" and not filetags.due(con) and theirs(p) == before
    with con:
        options.update(con, options.Files, tags="clean")
    assert run() == "1 cleaned"
    with con:  # (the song now has another name: a file naming another song is not Echolot's to clean)
        con.execute("UPDATE songs SET title = 'Zebrastreifen'")
        options.update(con, options.Files, tags="keep")
    tags = tagging.for_file(con, f"{REL}.flac", p)  # (another job's look that writes nothing)
    assert originals.state(con, f"{REL}.flac")["mode"] == "clean" and filetags.due(con)  # (noted once it is so)
    assert tags.mode == "keep" and tagging.conflict(tagging.read(p)["title"], tags.title)
    assert run() == "1 put back" and not filetags.due(con) and theirs(p) == before
    con.close()


def test_a_full_or_read_only_disk_ends_the_run_and_marks_nothing(
    bare_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No file's fault: none is noted as cleaned, so the next run cleans them once the disk takes them."""
    settings = bare_settings
    for title in ("Goldfisch", "Zebra"):
        p = settings.library_dir / f"Kölsch/Kölsch - {title}.flac"
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(AUDIO / "silence.flac", p)
        messy(p, "flac")
    con = db.connect(settings.db_path)
    add_song(con, "spotify:goldfisch", "Goldfisch", f"{REL}.flac")
    add_song(con, "spotify:zebra", "Zebra", "Kölsch/Kölsch - Zebra.flac")
    with con:
        options.update(con, options.Files, tags="clean")
    catalog.scan(con, settings.library_dir)

    def run() -> str:
        r = Run(BY_NAME["filetags"], settings, Vault.from_env(settings.data_dir, {}), "manual")
        r.stop = threading.Event()
        return filetags.run(r)

    def full(self, *a, **k) -> None:
        raise MutagenError(OSError(errno.ENOSPC, "No space left on device"))

    with monkeypatch.context() as m:
        m.setattr(FLAC, "save", full)
        assert run().endswith("The library can't be written (No space left on device)")
    assert filetags.due(con) and run() == "2 cleaned" and not filetags.due(con)
    con.close()
