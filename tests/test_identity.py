"""The audio check (identity.py): a download's fingerprint against the release's preview."""

from pathlib import Path

import numpy as np
import pytest

from echolot import db
from echolot.library import identity
from echolot.library.discover import Hit
from echolot.services import catalogs
from echolot.settings import options


def noisy(fp: np.ndarray, share: float, rng: np.random.Generator) -> np.ndarray:
    """fp with about 1 - share of its bits flipped (a lossy copy of the same audio)."""
    flips = rng.random((len(fp), 32)) > share
    return fp ^ np.packbits(flips, axis=1, bitorder="little").view("<u4").ravel()


@pytest.fixture
def con(tmp_path: Path):
    db.init(tmp_path / "e.db")
    c = db.connect(tmp_path / "e.db")
    with c:
        options.update(c, options.Spotify, market="DE")
    yield c
    c.close()


def test_similarity_finds_the_preview_inside_the_song() -> None:
    rng = np.random.default_rng(1)
    song = rng.integers(0, 2**32, 1600, dtype=np.uint32)
    preview = noisy(song[400:621], 0.93, rng)
    assert identity.similarity(preview, song) > 0.9
    assert identity.similarity(preview, rng.integers(0, 2**32, 1600, dtype=np.uint32)) < 0.6
    assert identity.similarity(preview, song[:100]) == 0.0  # shorter than the preview


def test_similarity_lets_the_preview_begin_before_the_file() -> None:
    """A recording missing the release's silent lead-in (here 3 frames) still matches the preview's start."""
    rng = np.random.default_rng(3)
    song = rng.integers(0, 2**32, 900, dtype=np.uint32)
    preview = noisy(song[:221], 0.95, rng)
    assert identity._place(preview, song[3:]) == (-3, pytest.approx(0.95, abs=0.01))
    assert identity.similarity(preview, song[3:]) > 0.9
    assert identity.similarity(preview, song[identity.LEAD + 40 :]) < 0.6  # far past the start: not found


def test_check(con, monkeypatch: pytest.MonkeyPatch) -> None:
    rng = np.random.default_rng(2)
    song, other = rng.integers(0, 2**32, (2, 1600), dtype=np.uint32)
    monkeypatch.setattr(identity, "reference", lambda con, isrc, length=0: noisy(song[100:321], 0.93, rng))
    monkeypatch.setattr(identity.audio, "read_isrc", lambda p: "")
    monkeypatch.setattr(identity, "fingerprint", lambda p: song)
    assert identity.check(con, "NLF712605912", Path("x.flac")).verdict == "same"
    monkeypatch.setattr(identity, "fingerprint", lambda p: other)
    assert identity.check(con, "NLF712605912", Path("x.flac")).verdict == "other"
    assert identity.check(con, "NLF712605912", Path("x.flac"), any_length=True).verdict == ""  # a DJ-mix cut
    assert identity.check(con, "", Path("x.flac")) == identity.UNKNOWN
    monkeypatch.setattr(identity.audio, "read_isrc", lambda p: "nl-f71-26-05912")
    assert identity.check(con, "NLF712605912", Path("x.flac")).detail == "ISRC tag of the release"


def test_reference_is_cached(con, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def get(url: str, raw: bool = False) -> object:
        calls.append(url)
        if raw:
            return b"mp3"
        return {"id": 1, "duration": 200, "preview": "https://p"} if "isrc:A" in url else {"error": {"code": 800}}

    monkeypatch.setattr(identity, "_get", get)
    monkeypatch.setattr(identity, "fingerprint", lambda source: np.arange(5, dtype="<u4"))
    assert identity.reference(con, "A").tolist() == [0, 1, 2, 3, 4]
    assert identity.reference(con, "A").tolist() == [0, 1, 2, 3, 4] and len(calls) == 2  # the second from the cache
    assert identity.reference(con, "B") is None and identity.reference(con, "B") is None
    assert len(calls) == 3  # a miss is cached too (asked again in a week)


def test_the_waveform_check_reuses_the_preview_just_fetched(con, monkeypatch: pytest.MonkeyPatch) -> None:
    """refs keeps a preview's fingerprint, not its audio: the waveform check takes the clip the fingerprint came
    from, rather than asking Deezer again; later (CLIP_KEEP) it is fetched afresh."""
    calls = []

    def get(url: str, raw: bool = False) -> object:
        calls.append(url)
        return b"mp3" if raw else {"id": 1, "duration": 200, "preview": "https://p"}

    monkeypatch.setattr(identity, "_get", get)
    monkeypatch.setattr(identity, "fingerprint", lambda source: np.arange(5, dtype="<u4"))
    assert identity.reference(con, "A") is not None and len(calls) == 2  # the track, its preview
    assert identity.preview("A") == b"mp3" and len(calls) == 2  # (the same clip)
    monkeypatch.setattr(identity, "CLIP_KEEP", 0)
    assert identity.preview("A") == b"mp3" and len(calls) == 4  # its address expires: asked afresh


def test_a_reference_of_another_length_is_another_release(con, monkeypatch: pytest.MonkeyPatch) -> None:
    """An ISRC Deezer has for a release of another length (LilC4 - V4MP's, 1:56, is LG Izz - V4MP Remix
    there, 2:19) is no reference for the song: not known, rather than another recording."""
    monkeypatch.setattr(identity, "_get", lambda url, raw=False: b"mp3" if raw else {"duration": 139, "preview": "p"})
    monkeypatch.setattr(identity, "fingerprint", lambda source: np.arange(5, dtype="<u4"))
    assert identity.reference(con, "QM42K1863073", 116) is None  # asked
    assert identity.reference(con, "QM42K1863073", 116) is None  # cached
    assert identity.reference(con, "QM42K1863073", 137).tolist() == [0, 1, 2, 3, 4]  # within REF_LENGTH
    assert identity.reference(con, "QM42K1863073").tolist() == [0, 1, 2, 3, 4]  # no length: as it is
    assert identity.check(con, "QM42K1863073", Path("x.flac"), length=116) == identity.UNKNOWN


def test_an_isrc_is_asked_in_its_standard_form(con, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spotify writes some ISRCs with dashes or in lower case; Deezer knows them in the standard form only."""
    calls = []

    def get(url: str, raw: bool = False) -> object:
        calls.append(url)
        return b"mp3" if raw else {"id": 1, "duration": 200, "preview": "https://p"}

    monkeypatch.setattr(identity, "_get", get)
    monkeypatch.setattr(identity, "fingerprint", lambda source: np.arange(5, dtype="<u4"))
    assert identity.reference(con, "us-um7-17-03861") is not None
    assert calls[0] == "https://api.deezer.com/track/isrc:USUM71703861"
    assert identity.reference(con, "USUM71703861") is not None and len(calls) == 2  # (cached as one)
    assert identity.preview("us-um7-17-03861") == b"mp3" and len(calls) == 2


def _hit(title: str, seconds: float, n: int, artist: str = "Artist") -> Hit:
    hit = Hit("apple", n, artist, title, seconds, "Album", url=f"https://music.apple.com/de/song/{n}")
    hit.preview = f"https://a/{n}.m4a"
    return hit


DEEZER_HAS_NONE = {
    "does not answer": None,  # (tests are offline)
    "does not know the ISRC": {"error": {"code": 800}},
    "has no preview": {"id": 1, "duration": 200},
}


@pytest.mark.parametrize("deezer", DEEZER_HAS_NONE.values(), ids=DEEZER_HAS_NONE.keys())
def test_apple_music_is_the_second_reference(con, monkeypatch: pytest.MonkeyPatch, deezer: dict | None) -> None:
    """Where Deezer has no preview, Apple Music's is the reference: the first release with the song's artist and
    title, as long within 2 s, in the store of the Spotify country, else the US one; kept in apple_refs."""
    rng = np.random.default_rng(4)
    song, other = rng.integers(0, 2**32, (2, 1600), dtype=np.uint32)
    if deezer is not None:
        monkeypatch.setattr(identity, "_get", lambda url, raw=False: deezer)
    searches = []
    stores = {"DE": [], "US": [_hit("Song", 250, 1), _hit("Song", 200, 2, "Other"), _hit("Song", 201.4, 3)]}
    monkeypatch.setattr(identity, "_apple_search", lambda q, country: searches.append((q, country)) or stores[country])
    monkeypatch.setattr(identity, "clip", lambda url: url.encode())
    prints = {b"https://a/3.m4a": noisy(song[100:321], 0.93, rng), "x.flac": song, "y.flac": other}
    monkeypatch.setattr(identity, "fingerprint", lambda source: prints[getattr(source, "name", source)])
    monkeypatch.setattr(identity.audio, "read_isrc", lambda p: "")
    names = ("Artist", "Song")
    heard = identity.check(con, "GBTST2600001", Path("x.flac"), length=200, names=names)
    assert heard.verdict == "same" and heard.detail.startswith("audio of the release on Apple Music (0.9")
    assert searches == [("Artist Song", "DE"), ("Artist Song", "US")]  # the Spotify country's store first
    heard = identity.check(con, "GBTST2600001", Path("y.flac"), length=200, names=names)
    assert heard.verdict == "other" and heard.detail.startswith("audio differs from the release on Apple Music")
    assert len(searches) == 2  # kept
    row = con.execute("SELECT url, preview, duration FROM apple_refs WHERE isrc = 'GBTST2600001'").fetchone()
    assert tuple(row) == ("https://music.apple.com/de/song/3", "https://a/3.m4a", 201)
    assert identity.apple_preview(con, "gb-tst-26-00001") == b"https://a/3.m4a"
    assert identity.check(con, "GBTST2600001", Path("x.flac"), length=210, names=names) == identity.UNKNOWN  # an edit
    assert identity.check(con, "GBTST2600001", Path("x.flac"), True, 200, names) == identity.UNKNOWN  # a DJ-mix cut
    assert identity.check(con, "GBTST2600001", Path("x.flac"), length=200) == identity.UNKNOWN  # no names


def test_no_release_on_apple_music_is_asked_again_in_a_week(con, monkeypatch: pytest.MonkeyPatch) -> None:
    """A song Apple Music has no release of is kept as such for RETRY; a store that did not answer is asked
    again next time."""
    searches = []

    def search(query: str, country: str) -> list[Hit]:
        searches.append(country)
        if len(searches) == 1:
            raise catalogs.CatalogError("HTTP 403")
        return [_hit("Song", 260, 1)]  # another edit

    monkeypatch.setattr(identity, "_apple_search", search)
    assert identity.apple(con, "GBTST2600002", "Artist", "Song", 200) is None and searches == ["DE"]
    assert not con.execute("SELECT 1 FROM apple_refs").fetchone()  # not kept: asked again
    assert identity.apple(con, "GBTST2600002", "Artist", "Song", 200) is None and searches == ["DE", "DE", "US"]
    assert identity.apple(con, "GBTST2600002", "Artist", "Song", 200) is None and len(searches) == 3  # kept
    con.execute("UPDATE apple_refs SET checked = checked - ?", (identity.RETRY,))
    assert identity.apple(con, "GBTST2600002", "Artist", "Song", 200) is None and len(searches) == 5


def test_the_previews_parts_tell_another_master_from_another_recording() -> None:
    rng = np.random.default_rng(7)
    whole = rng.integers(0, 2**32, 1500, dtype=np.uint32)
    ref = whole[600:840].copy()
    noise = np.zeros(240, dtype=np.uint32)
    for bit in range(32):  # another master: a quarter of the bits differ
        noise |= (rng.random(240) < 0.25).astype(np.uint32) << np.uint32(bit)
    at, share = identity._place(ref ^ noise, whole)
    assert at == 600 and identity.OTHER < share < identity.SAME
    assert identity.parts_fit(ref ^ noise, whole, at) == 5
    moved = np.concatenate([whole[600:696], whole[100:196], whole[792:840]])  # two of five from elsewhere
    assert identity.parts_fit(moved, whole, 600) == 3
    assert not identity.Evidence("", "", 0.75, 4).doubtful and identity.Evidence("", "", 0.75, 3).doubtful
    assert not identity.Evidence("").doubtful and identity.parts_fit(ref[:3], whole, 600) == 0
