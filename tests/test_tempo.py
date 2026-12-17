"""The BPM judge (tempo.py) on made-up voices: octave choice by the genre's band, the title, sure or not, several
tempos."""

import numpy as np
import pytest

from echolot.library.tempo import Tempo, Voices, judge, several

DNB, TRANCE = [(155, 190)], [(125, 178)]


def dist(*bpms: float) -> np.ndarray:
    """A TempoCNN distribution (30..285 BPM) with equal peaks at these tempos."""
    at = np.arange(256) + 30
    p = sum(np.exp(-0.5 * (at - b) ** 2) for b in bpms)
    return p / p.sum()


def test_octave_by_band() -> None:
    voices = Voices(multifeature=87.0, degara=87.2, deeptemp=dist(87), deepsquare=dist(87))
    fast = judge(voices, DNB)
    assert (fast.bpm, fast.sure, fast.via, fast.in_band) == (174.0, True, "judged", True)
    assert fast.voices == ("Essentia", "TempoCNN") and fast.said == {"cnn": 87.0, "mf": 87.0, "dg": 87.2}
    plain = judge(voices, [])
    assert (plain.bpm, plain.sure) == (87.0, True)


def test_title_wins_when_the_audio_hears_it() -> None:
    voices = Voices(multifeature=100.0, deeptemp=dist(100), deepsquare=dist(100), title="Song (200 BPM)")
    t = judge(voices, [])
    assert (t.bpm, t.via, t.sure) == (200.0, "title", True)
    other = judge(Voices(multifeature=100.0, deeptemp=dist(100), deepsquare=dist(100), title="Song (175 BPM)"), [])
    assert (other.bpm, other.via) == (100.0, "judged")


def test_sure_needs_two_methods() -> None:
    alone = judge(Voices(multifeature=128.0), [])
    assert (alone.bpm, alone.sure, alone.voices) == (128.0, False, ("Essentia",))
    tagged = judge(Voices(multifeature=128.0, tag=128.0), [])
    assert not tagged.sure and tagged.voices == ("Essentia", "tag")  # (a reference does not settle the level)
    both = judge(Voices(multifeature=128.0, deeptemp=dist(128), deepsquare=dist(128)), [])
    assert both.sure and both.voices == ("Essentia", "TempoCNN")


def test_references_only_within_one_percent() -> None:
    voices = Voices(multifeature=125.0, deeptemp=dist(125), deepsquare=dist(125), beatport=(128.0, "isrc"))
    assert judge(voices, TRANCE).bpm == 125.0
    close = Voices(multifeature=125.0, deeptemp=dist(125), deepsquare=dist(125), beatport=(125.5, "isrc"))
    assert judge(close, TRANCE).bpm == 125.5


def test_several_tempos() -> None:
    curve = (140,) * 10 + (100,) * 11  # the last patch, cut short, is left out
    t = judge(Voices(multifeature=140.0, deeptemp=dist(140), deepsquare=dist(140), curve=curve), TRANCE)
    assert (t.bpm, t.sure, t.tempos) == (140.0, False, ((140.0, 0.5), (100.0, 0.5)))
    assert several((140,) * 10 + (70,) * 11, 140) == ()  # an octave is the same tempo
    assert several((140,) * 9 + (100, 140) * 6, 140) == ()  # never twice in a row


def test_yours_and_nothing() -> None:
    assert judge(Voices(multifeature=128.0), TRANCE, yours=150) == Tempo(150, True, "yours", ("you",))
    assert judge(Voices(), TRANCE) is None
    assert judge(Voices(tag=20.0), TRANCE) is None


@pytest.mark.parametrize("bpm", [140.0, 150.5, 172.0])
def test_one_network(bpm: float) -> None:
    t = judge(Voices(deeptemp=dist(bpm), degara=bpm), [])
    assert t.bpm == bpm and t.voices == ("Essentia", "TempoCNN")
