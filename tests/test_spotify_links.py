"""Songs from elsewhere on Spotify (library/spotify_links): the tracks that play them here, kept up to date."""

from datetime import datetime, timedelta

from echolot import db
from echolot.config import Settings
from echolot.library import spotify_links


def track(tid: str, isrc: str) -> dict:
    names = {"id": tid, "name": "Song", "artists": [{"name": "Artist"}], "album": {"name": "Album"}}
    return names | {"duration_ms": 200000, "external_ids": {"isrc": isrc}}


class Spotify:
    """a1 plays as a2 here (a relink); b1 is gone and c1 plays no more here, b's ISRC has another release (b2);
    d's and f's ISRCs have a release that plays here."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def get(self, url: str) -> dict:
        ids = url.split("ids=")[1].split("&")[0].split(",")
        found = {"a1": track("a2", "A"), "b1": None, "c1": track("c1", "C") | {"is_playable": False}}
        return {"tracks": [found.get(i, track(i, "?")) for i in ids]}

    def by_isrc(self, isrc: str, market: str) -> dict | None:
        self.asked.append(isrc)
        return {"B": track("b2", "B"), "D": track("d1", "D"), "F": track("f1", "F")}.get(isrc)


def test_links_are_kept_up_to_date(settings: Settings) -> None:
    """refresh asks about the links not asked yet, then looks for the listed songs with an ISRC and no link
    (those none played for, again after AGAIN); every day about all links: a relink, another release, none."""
    con = db.connect(settings.db_path)
    old, lately = ((datetime.now() - timedelta(days=d)).isoformat(timespec="seconds") for d in (40, 1))
    songs = {"a": "A", "b": "B", "c": "C", "d": "D", "e": "E", "f": "F", "g": "G", "h": ""}
    add = "INSERT INTO songs (key, service, artist, title, isrc) VALUES (?, 'youtube', 'Artist', 'Song', ?)"
    listed = "INSERT INTO list_songs (list_key, position, song_key) VALUES ('soundcloud:someone/likes', ?, ?)"
    with con:
        con.executemany(add, [(f"youtube:{k}", isrc) for k, isrc in songs.items()])
        con.executemany(listed, [(10 + n, f"youtube:{k}") for n, k in enumerate(songs) if k != "e"])  # e: no list
    for k in "abc":
        spotify_links.keep(con, f"youtube:{k}", track(f"{k}1", songs[k]), "names", checked=True)
    with con:  # none played here when f and g were looked for: f 40 days ago, g yesterday
        sql = "INSERT INTO spotify_links (song_key, track_id, plays, how, found) VALUES (?, NULL, NULL, 'isrc', ?)"
        con.executemany(sql, [("youtube:f", old), ("youtube:g", lately)])
    sp = Spotify()
    assert spotify_links.refresh(con, sp, "DE") == 2 and sp.asked == ["D", "F"]  # (a, b, c asked already)
    assert spotify_links.refresh(con, sp, "DE", every=True) == 0
    rows = con.execute("SELECT song_key, track_id, how, checked IS NOT NULL FROM spotify_links ORDER BY song_key")
    assert [tuple(r) for r in rows] == [
        ("youtube:a", "a2", "names", 1),  # the relink
        ("youtube:b", "b2", "names", 1),  # another release of its ISRC
        ("youtube:c", None, "names", 0),  # none plays here: its names stay, for looking again
        ("youtube:d", "d1", "isrc", 1),
        ("youtube:f", "f1", "isrc", 1),
        ("youtube:g", None, "isrc", 0),
    ]
    assert spotify_links.get(con, "youtube:c") is None and "youtube:c" not in spotify_links.linked(con)
    isrc = "SELECT json_extract(plays, '$.isrc') FROM spotify_links WHERE song_key = 'youtube:c'"
    assert con.execute(isrc).fetchone()[0] == "C"
    con.close()
