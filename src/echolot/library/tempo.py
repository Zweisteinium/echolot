"""A song's BPM as a DJ would count it, judged from several voices: TempoCNN (its peak and a strong second one),
Essentia's multifeature and degara counts, beat_this, the file's BPM tag, Beatport and a BPM in the title. Every
voice and its x1/2, x2, x2/3 and x3/2 are candidates, scored by the voices at that tempo (less at an octave),
TempoCNN's probability and the genre's tempo bands (its own, then its parents'). The exact value comes from the most
precise audio voice; a reference (the title, Beatport, the tag) replaces it only within 1 %. Sure: two independent
methods hear the pulse and the level is settled."""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

SAME = 0.025  # two tempos within 2.5 % are the same
# Each voice's say: beat_this weighs most (more without a genre band: it counts like the people who annotated its
# training data); multifeature and degara share their front end and count on a coarse grid above ~150 BPM
WEIGHT = {
    "bt": 1.5,
    "bt_free": 2.2,
    "cnn": 1.0,
    "mf": 0.6,
    "dg": 0.4,
    "tag": 0.6,
    "tag_bp": 0.8,  # the tag of a file bought at Beatport: like an ISRC match (often half the DJ count)
    "bp_isrc": 0.8,
    "bp_title": 0.4,
    "title": 2.0,
}
SOURCE = {
    "bt": "beat_this",
    "cnn": "TempoCNN",
    "cnn2": "TempoCNN",
    "mf": "Essentia",
    "dg": "Essentia",
    "tag": "tag",
    "bp": "Beatport",
    "title": "title",
}
PRECISE = ("cnn", "bt", "dg", "mf", "cnn2")  # who gives the exact value, best first
REFS = ("title", "bp", "tag")
REFERENCES = {"tag", "Beatport", "title"}  # the references by SOURCE name: one method for "sure"
REF = 0.01  # a reference replaces the exact value only this close to it
TITLE = re.compile(r"\b(\d{2,3}(?:[.,]\d)?)\s*bpm\b", re.IGNORECASE)


@dataclass(frozen=True)
class Voices:
    """What each estimator and reference said about a song's tempo."""

    multifeature: float | None = None
    degara: float | None = None
    deeptemp: np.ndarray | None = None  # 256 numbers, 30..285 BPM
    deepsquare: np.ndarray | None = None
    curve: tuple[int, ...] = ()
    beat_this: tuple[float, float] | None = None  # (tempo, share), only for imported songs
    tag: float | None = None  # the file's own BPM tag, as it came
    tag_beatport: bool = False
    beatport: tuple[float, str] | None = None  # (bpm, "isrc" | "title")
    title: str = ""


@dataclass(frozen=True)
class Tempo:
    bpm: float
    sure: bool
    via: str  # "yours", "title", "judged"
    voices: tuple[str, ...]  # the voices at that tempo or an octave of it
    said: dict[str, float] = field(default_factory=dict)  # what each voice counted
    in_band: bool = True
    tempos: tuple[tuple[float, float], ...] = ()  # (BPM, share of the song) when parts run at another tempo


def near(a: float | None, b: float | None, tol: float = SAME) -> bool:
    return bool(a and b and abs(math.log(a / b)) < tol)


def cnn_voices(p: np.ndarray) -> dict[str, tuple[float, float]]:
    """TempoCNN's peak (summed over +-2 BPM, its value interpolated) and a second peak when it is strong and not an
    octave of the first."""
    sm = np.convolve(p, np.ones(5), "same")
    top = int(np.argmax(sm))
    top = max(0, top - 2) + int(np.argmax(p[max(0, top - 2) : top + 3]))
    w = p[max(0, top - 2) : top + 3]
    out = {"cnn": (float((np.arange(len(w)) + max(0, top - 2) + 30) @ w / w.sum()), WEIGHT["cnn"])}
    for i in np.argsort(sm)[::-1][1:12]:
        t2, t1 = i + 30, top + 30
        peak = sm[i] >= sm[max(0, i - 1)] and sm[i] >= sm[min(len(sm) - 1, i + 1)]
        octave = near(t2, t1, 0.06) or near(t2, 2 * t1) or near(2 * t2, t1)
        if sm[i] > 0.6 * sm[top] and peak and not octave:
            out["cnn2"] = (float(t2), 0.8 * WEIGHT["cnn"] * float(sm[i] / sm[top]))
            break
    return out


def several(curve: tuple[int, ...], main: float, share: float = 0.2) -> tuple[tuple[float, float], ...]:
    """((tempo, share of the song), ...) when TempoCNN's curve (one tempo per ~6 s patch) holds a second tempo besides
    the main one, neither it nor an octave of it, for at least `share` of the song and twice in a row; else ().
    Patches without a tempo (the lowest bin) and the last, cut short, are left out."""
    c = np.array([x for x in curve[:-1] if x > 31], float)
    if len(c) < 6 or not main:
        return ()
    f = np.log2(c / main)
    f -= np.round(f)  # octave-folded distance to the main tempo, -0.5..0.5
    on = np.abs(f) < 0.08
    off = np.where(~on)[0]
    if on.mean() < share or not len(off):
        return ()
    alt = max((off[np.abs(f[off] - f[i]) < 0.06] for i in off), key=len)
    if len(alt) / len(c) < share or len(alt) < 3 or not (np.diff(alt) == 1).any():
        return ()
    other = round(float(main * 2 ** np.median(f[alt])), 1)
    return (round(float(main), 1), round(float(on.mean()), 2)), (other, round(len(alt) / len(c), 2))


def _voices(voices: Voices, bands: list[tuple[float, float]]) -> tuple[dict[str, tuple[float, float]], np.ndarray]:
    """{name: (BPM, weight)} of every voice, and TempoCNN's distribution (empty without one)."""
    dists = [np.asarray(x, float) for x in (voices.deeptemp, voices.deepsquare) if x is not None]
    cnn = (dists[0] + dists[1]) / 2 if len(dists) == 2 else dists[0] if dists else np.zeros(0)
    v = cnn_voices(cnn) if len(cnn) else {}
    v["mf"] = (voices.multifeature, WEIGHT["mf"])
    v["dg"] = (voices.degara, WEIGHT["dg"])
    if voices.beat_this:
        tempo, share = voices.beat_this
        v["bt"] = (tempo, WEIGHT["bt" if bands else "bt_free"] * min(1, share + 0.3))
    if voices.tag:  # a store's or download tool's tag: often half or double
        v["tag"] = (voices.tag, WEIGHT["tag_bp" if voices.tag_beatport else "tag"])
    if voices.beatport:
        v["bp"] = (float(voices.beatport[0]), WEIGHT["bp_" + voices.beatport[1]])
    if m := TITLE.search(voices.title):
        v["title"] = (float(m.group(1).replace(",", ".")), WEIGHT["title"])
    return {k: x for k, x in v.items() if x[0] and 40 <= x[0] <= 400}, cnn


def judge(voices: Voices, bands: list[tuple[float, float]], yours: float | None = None) -> Tempo | None:
    """The best candidate tempo (see the module's docstring), or None when no voice said anything; `yours` (your
    correction) wins."""
    if yours:
        return Tempo(yours, True, "yours", ("you",))
    v, cnn = _voices(voices, bands)
    if not v:
        return None
    cands = {round(e * m, 1) for e, _ in v.values() for m in (0.5, 1, 2, 2 / 3, 1.5) if 55 <= e * m <= 300}

    def mass(t: float) -> float:
        i = int(np.rint(t)) - 30
        return float(cnn[max(0, i - 2) : i + 3].sum()) if 0 <= i < len(cnn) else 0.0

    def score(t: float) -> float:
        exact = sum(w for e, w in v.values() if near(e, t))
        octave = sum(w for e, w in v.values() if near(e * 2, t) or near(e / 2, t))
        triplet = sum(w for e, w in v.values() if near(e * 1.5, t) or near(e / 1.5, t))
        sc = exact + 0.7 * octave + 0.15 * triplet + 0.3 * math.log(mass(t) + 0.02)
        if bands:
            inside = [lo <= t <= hi for lo, hi in bands]
            sc += 0 if inside[0] else -1.0 if any(inside) else -3.0
        else:
            sc -= 1.5 * (max(0, math.log2(t / 180)) + max(0, math.log2(65 / t)))
        return sc - (1.5 if exact == 0 and octave == 0 else 0)  # a triplet relative alone needs the band

    ranked = sorted(((score(t), t) for t in cands), reverse=True)
    best = ranked[0][1]
    title = v["title"][0] if "title" in v else None
    heard = [n for n, (e, _) in v.items() if n != "title" and title for m in (1, 2, 0.5) if near(e * m, title)]
    if heard:
        best = title  # "200 BPM in your body": the title wins when the audio hears that pulse
    exact = next((v[n][0] * m for n in PRECISE for m in (1, 2, 0.5) if n in v and near(v[n][0] * m, best)), best)
    exact = next((v[n][0] * m for n in REFS for m in (1, 2, 0.5) if n in v and near(v[n][0] * m, exact, REF)), exact)
    backers = sorted({SOURCE[n] for n, (e, _) in v.items() if any(near(e * m, exact) for m in (1, 2, 0.5))})
    in_band = not bands or any(lo <= exact <= hi for lo, hi in bands)
    margin = ranked[0][0] - next((x for x, t in ranked[1:] if not near(t, best)), -9)

    def group(names: Iterable[str]) -> set[str]:
        names = set(names)
        return (names - REFERENCES) | ({"references"} if names & REFERENCES else set())

    # Sure: two independent methods (beat_this, TempoCNN, Essentia, the references) hear this pulse, and the level
    # is settled: two of the three that listen count this very tempo, or the genre's band picked it clearly. A
    # reference does not settle the level: the bench's figures for "sure" were measured that way. Outside the
    # bands only when no multiple of it fits them (then the genre is the doubt, not the tempo).
    level = {SOURCE[n] for n, (e, _) in v.items() if near(e, exact)} - REFERENCES
    fits = any(lo <= exact * m <= hi for lo, hi in bands for m in (0.5, 2 / 3, 1.5, 2))
    settled = len(level) >= 2 or (in_band and bool(bands) and margin > 0.8)
    sure = len(group(backers)) >= 2 and (bool(heard) or (settled and (in_band or not fits)))
    tempos = several(voices.curve, exact)
    via = "title" if title and near(title, exact) else "judged"
    said = {n: round(float(e), 1) for n, (e, _) in v.items()}
    return Tempo(round(float(exact), 1), bool(sure) and not tempos, via, tuple(backers), said, in_band, tempos)
