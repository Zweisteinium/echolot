"""The library's songs as albums (the Library's Albums, an album's page): the songs whose files name the same album
of the same artist, and which release on Deezer an album is, so the songs it lacks can be downloaded. Never a guess:
a release counts as the album only when it has at least half of the album's songs (whole)."""

import hashlib
import posixpath
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from echolot.library import catalog, discography, rules
from echolot.services import deezer

FROM, TWO = 5, 2  # an album has so many songs, and so many of them are here; else a single, or a song of an album
MANY = 4  # or so many are here, whatever it has
VARIOUS = "Various artists"
PREFIX = "deezer:"  # song_releases.album_id of a release on Deezer
_DISC = re.compile(r"(?:cd|dis[ck])[ _.-]*\d{1,2}\b.*", re.I)  # a folder that is one disc of its album
TRIED = 4  # releases a search found whose songs are looked at


def grouped(songs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The albums of library songs (stats.library_songs), the newest here first: id, title, artist, songs (in their
    order), have, total (songs it has, as far as known), released, added, image, whole (nothing missing), album (not
    a single, FROM and TWO). First by the release's id or the files' folder, whose most named artist is the
    album's, then those of one title and artist as one."""
    first: dict[tuple[str, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for s in songs:
        if title := rules.words(s["album"] or "").strip():
            by = rules.artist_key(s["album_artist"] or "")
            place = s["album_id"] or by or (_folder(s["file"]) if s["file"].startswith(catalog.YOURS) else _artist(s))
            first[(title, place)].append(s)
    second: dict[tuple[str, ...], list[Mapping[str, Any]]] = defaultdict(list)
    names: dict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
    for (title, place), found in first.items():
        name = _named(found)
        key = (title, rules.artist_key(name)) if name != VARIOUS else (title, VARIOUS, place)
        second[key] += found
        names[key][name] += len(found)
    out = [_album(key, names[key].most_common(1)[0][0], found) for key, found in second.items()]
    out.sort(key=lambda a: a["added"], reverse=True)
    return out


def _folder(file: str) -> str:
    """The folder of an album's files, that of all its discs."""
    folder = posixpath.dirname(file)
    return posixpath.dirname(folder) if _DISC.fullmatch(posixpath.basename(folder)) else folder


def _artist(s: Mapping[str, Any]) -> str:
    return rules.artist_key(_first(s))


def _first(s: Mapping[str, Any]) -> str:
    return next(iter(s["names"]), "") or s["artist"]


def _named(songs: list[Mapping[str, Any]]) -> str:
    """Whose album it is: as its files say, else the artist most of its songs are by; VARIOUS without one."""
    said = Counter(s["album_artist"] for s in songs if s["album_artist"])
    if said:
        name = said.most_common(1)[0][0]
        return VARIOUS if rules.fold(name) in ("various artists", "various", "va") else name
    by, spelled = Counter(_artist(s) for s in songs), {_artist(s): _first(s) for s in songs}
    key, most = by.most_common(1)[0]
    return spelled[key] if len(by) == 1 or most * 2 > len(songs) else VARIOUS


def _album(key: tuple[str, ...], artist: str, songs: list[Mapping[str, Any]]) -> dict[str, Any]:
    songs = sorted(songs, key=lambda s: (s["disc"] or 1, s["track"] or 10**6, rules.fold(s["title"])))
    places = {(s["disc"] or 1, s["track"]) if s["track"] else s["file"] for s in songs}
    total = max(len(places), *((s["tracks"] or 0) for s in songs), *((s["track"] or 0) for s in songs))
    title = Counter(s["album"] for s in songs).most_common(1)[0][0]
    known = any(s["tracks"] for s in songs)
    out = {"id": hashlib.sha256("\t".join(key).encode()).hexdigest()[:16], "title": title, "artist": artist}
    out |= {"songs": songs, "have": len(songs), "total": total, "whole": known and len(places) >= total}
    out |= {"released": min((s["released"] for s in songs if s["released"]), default="")}
    out |= {"added": max(s["added"] for s in songs), "image": next((s["image"] for s in songs if s["image"]), None)}
    return out | {
        "album": (total >= FROM and len(songs) >= TWO) or len(songs) >= MANY,
        "various": artist == VARIOUS,
        "words": rules.words(f"{artist} {title}"),
    }


def whole(con: sqlite3.Connection, album: Mapping[str, Any]) -> dict[str, Any] | None:
    """The release on Deezer that is this album: its facts (deezer.album) and its songs with their files
    (discography.matched, else the album's own song of that name and length). None: none that surely is.
    DeezerError when Deezer does not answer."""
    known = [s["album_id"].removeprefix(PREFIX) for s in album["songs"] if (s["album_id"] or "").startswith(PREFIX)]
    found = [rid for rid, _ in Counter(known).most_common(1)] or _search(album)
    best: dict[str, Any] | None = None
    for rid in found[:TRIED]:
        songs = _placed(discography.matched(con, deezer.release_songs(rid)), album["songs"])
        mine = {s["file"] for s in album["songs"]}
        have = len({s["file"] for s in songs if s["file"]} & mine)
        if have * 2 < len(mine) or (best and have <= best["mine"]):
            continue
        best = deezer.album(rid) | {"songs": songs, "mine": have}
        if have == len(mine):
            break
    return best


def _search(album: Mapping[str, Any]) -> list[str]:
    """The releases on Deezer named as the album and by its artist: those of its very name first, then other editions
    ("The Stranger", "The Stranger (Legacy Edition)"), each with those of its length first."""
    by, name = "" if album["various"] else album["artist"], rules.words(album["title"])
    found: dict[str, tuple] = {}
    # (its exact search misses many a release the plain one finds, 2026-12)
    for query in (f"{by} {album['title']}".strip(), f'artist:"{by}" album:"{_EDITION.sub("", album["title"])}"'):
        for a in deezer.search_albums(query):
            other = rules.words(a["title"])
            if (name != other and _core(album["title"]) != _core(a["title"])) or not _by(a["artist"], by):
                continue
            order = (name != other, a["tracks"] < album["have"], abs(a["tracks"] - album["total"]))
            found.setdefault(a["id"], order)
        if any(not order[0] for order in found.values()):
            break
    return sorted(found, key=lambda rid: found[rid])


_EDITION = re.compile(
    r"\s*[\(\[][^\)\]]*[\)\]]\s*$|\s+-\s+[^-]*\b(?:edition|remaster(?:ed)?|deluxe|version)\b[^-]*$", re.I
)


def _core(title: str) -> str:
    return rules.words(_EDITION.sub("", title))


def _by(name: str, artist: str) -> bool:
    return not artist or rules.artist_key(name) == rules.artist_key(artist) or rules.alike_names(name, artist)


def _placed(songs: list[dict[str, Any]], mine: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The release's songs, those matched to no file with the album's own song of the same title and length."""
    left = {s["file"]: s for s in mine}
    for s in songs:
        left.pop(s["file"], None)
    for s in (s for s in songs if not s["file"]):
        title, versions = rules.title_key(s["title"]), rules.version_words(s["title"])
        for file, own in left.items():
            named = rules.title_key(own["title"]) == title and rules.version_words(own["title"]) == versions
            if named and rules.same_length(own["length"], s["length"]):
                s["file"] = file
                del left[file]
                break
    return songs
