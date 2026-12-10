"""The audio check (identity.py): a download's fingerprint against the release's preview."""

from pathlib import Path

import numpy as np
import pytest

from echolot import db
from echolot.library import identity


def noisy(fp: np.ndarray, share: float, rng: np.random.Generator) -> np.ndarray:
    """fp with about 1 - share of its bits flipped (a lossy copy of the same audio)."""
    flips = rng.random((len(fp), 32)) > share
    return fp ^ np.packbits(flips, axis=1, bitorder="little").view("<u4").ravel()


@pytest.fixture
def con(tmp_path: Path):
    db.init(tmp_path / "e.db")
    c = db.connect(tmp_path / "e.db")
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
