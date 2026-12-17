"""The genre pipeline (genres.py) on a small made-up bundle: every stage, the sub-genre refinement and the rules."""

import json
from pathlib import Path

import numpy as np
import pytest

from echolot.library.genres import Artists, Heard, Label, Model, Song, kinds, standard

RAW = ["Electronic---Trance", "Electronic---Techno", "Electronic---Hardstyle", "Pop---K-pop"]
RAW += ["Electronic---Hip Hop", "Hip Hop---Hip Hop"]
LABELS = ["Trance", "Techno", "Hardstyle", "K-pop", "Hip-Hop"]  # the last two raw labels are one
DETECTORS = ["Hardstyle", "Techno", "Trance", "Neo Trance"]
CLASSES = ["Hardstyle", "Techno", "Trance"]
EMBEDDING = 7  # 4 numbers set the detectors' scores, 3 the learned layer's logits
TREE = {"Electronic": "", "Trance": "Electronic", "Neo Trance": "Trance", "Techno": "Electronic"}
TREE |= {"Hard Techno": "Techno", "Tekk": "Hard Techno", "Hard Dance": "Electronic", "Hardstyle": "Hard Dance"}
TREE |= {"Pop": "", "K-pop": "Pop", "Hip-Hop": "", "Rock": ""}
WORDS = {"neo trance": "Neo Trance", "neotrance": "Neo Trance", "hard techno": "Hard Techno", "hardstyle": "Hardstyle"}
WORDS |= {"trance": "Trance", "techno": "Techno", "tekk": "Tekk", "k-pop": "K-pop", "k pop": "K-pop"}
WORDS |= {"hip-hop": "Hip-Hop", "hip hop": "Hip-Hop", "rap": "Hip-Hop", "pop": "Pop", "rock": "Rock"}
BEST = {"title": True, "title_main": 0.95, "discogs": True, "dc_gate": 0.03, "dc_learn": 0.05, "dc_version": True}
BEST |= {"learn": 0.6, "audio": 0.25, "weak_hard": 0.5, "artist": "before", "zone": "known", "spotify": True}
BEST |= {"detect": "first"}
NEO = {"genre": "Neo Trance", "branch": "Trance", "min": 0.8, "recent": {"after": 2019, "min": 0.5}}


def write_bundle(path: Path) -> Path:
    """A bundle in the export's format: detector i reads embedding number i, the learned layer numbers 4 to 6."""
    width = EMBEDDING + len(RAW)
    coef = np.zeros((len(DETECTORS), width), np.float32)
    coef[np.arange(len(DETECTORS)), np.arange(len(DETECTORS))] = 1
    weights = np.zeros((width, len(CLASSES)), np.float32)
    weights[np.arange(4, 7), np.arange(3)] = 1
    meta = {
        "format": 1,
        "version": "2026-12-16-test",
        "classes": CLASSES,
        "detectors": DETECTORS,
        "thr": {"Hardstyle": 0.5, "Trance": 0.9, "Neo Trance": 0.8},
        "off": ["Techno"],
        "subs": [NEO | {"domain": ["Neo Trance", "Trance"]}],
        "raw": RAW,
        "labels": LABELS,
        "groups": [[0], [1], [2], [3], [4, 5]],
        "tree": TREE,
        "branches": ["Tekk", "Hardstyle", "Hip-Hop", "Pop", "Techno", "Trance"],
        "words": sorted(WORDS.items(), key=lambda x: -len(x[0])),
        "title_words": [["tekk", "Tekk"], ["hardstyle", "Hardstyle"], ["trance", "Trance"]],
        "known": ["Hardstyle", "Techno", "Trance"],
        "regional": ["K-pop"],
        "hard": ["Hardstyle"],
        "w": 0.7,
        "best": BEST,
        "bands": {"Trance": [125, 178], "Neo Trance": [128, 175], "Techno": [115, 178], "Hardstyle": [140, 165]},
        "rename": {"Hip-Hop": "Hip Hop"},
    }
    arrays = {
        "det_mean": np.zeros((len(DETECTORS), width), np.float32),
        "det_scale": np.ones((len(DETECTORS), width), np.float32),
        "det_coef": coef,
        "det_intercept": np.zeros(len(DETECTORS), np.float32),
        "learned_mu": np.zeros(width, np.float32),
        "learned_sd": np.ones(width, np.float32),
        "learned_W": weights,
        "learned_b": np.zeros(len(CLASSES), np.float32),
    }
    np.savez_compressed(path / "genres.npz", meta=np.array(json.dumps(meta)), **arrays)
    return path / "genres.npz"


@pytest.fixture(scope="module")
def model(tmp_path_factory: pytest.TempPathFactory) -> Model:
    return Model.load(write_bundle(tmp_path_factory.mktemp("bundle")))


def heard(styles: dict[str, float], det: dict[str, float] | None = None, learned: str = "", sure: bool = True) -> Heard:
    """Audio with these style scores, detector scores and a learned layer that leans to a branch (sure: >0.99)."""
    scores = np.array([styles.get(n.split("---")[1].replace("Hip Hop", "Hip-Hop"), 0.01) for n in RAW], np.float32)
    emb = np.zeros(EMBEDDING, np.float32)
    for i, name in enumerate(DETECTORS):
        p = min(max((det or {}).get(name, 0.01), 1e-6), 1 - 1e-6)
        emb[i] = np.log(p / (1 - p))
    if learned:
        emb[4 + CLASSES.index(learned)] = 10 if sure else 0.5
    return Heard(scores, emb, scores)


def song(title: str = "Song", artist: str = "Somebody", **kw) -> Song:
    return Song(kw.pop("key", "k1"), artist, title, **kw)


@pytest.fixture(scope="module")
def nobody(model: Model) -> Artists:
    return Artists(model, [])


def test_load(model: Model, tmp_path: Path) -> None:
    assert model.version == "2026-12-16-test"
    assert model.family("Tekk") == "Tekk" and model.family("Neo Trance") == "Trance" and model.family("Rock") == "Rock"
    assert model.family("hip hop") == "Hip-Hop" and model.family("Nothing") is None and model.family(None) is None
    assert model.bands("Neo Trance") == [(128, 175), (125, 178)]
    assert model.bands("Rock") == model.bands(None) == []
    assert model.tag_name("Hip-Hop") == "Hip Hop" and model.tag_name("Trance") == "Trance"
    path = write_bundle(tmp_path)
    with np.load(path) as z:
        arrays = dict(z)
    meta = json.loads(str(arrays.pop("meta"))) | {"format": 2}
    with pytest.raises(ValueError, match="format 2"):
        Model(meta, arrays)


def test_styles_merge_labels(model: Model) -> None:
    effnet = np.array([0.1, 0.1, 0.1, 0.1, 0.2, 0.6], np.float32)
    maest = np.array([0.9, 0.1, 0.1, 0.1, 0.1, 0.1], np.float32)
    top = model.styles(Heard(effnet, np.zeros(EMBEDDING), maest), 2)
    assert [n for n, _ in top] == ["Trance", "Hip-Hop"] and top[0][1] == pytest.approx(0.7 * 0.9 + 0.3 * 0.1)
    assert model.styles(Heard(effnet, np.zeros(EMBEDDING), None), 1)[0] == ("Hip-Hop", pytest.approx(0.6))


def test_title_version_part(model: Model, nobody: Artists) -> None:
    d = model.decide(song("Song (Hardstyle Remix)", heard=heard({"Trance": 0.9})), nobody)
    assert (d.genre, d.via) == ("Hardstyle", "title")
    assert model.decide(song("Song - Neo Trance Edit"), nobody).genre == "Neo Trance"


def test_title_word_unless_learned_is_sure(model: Model, nobody: Artists) -> None:
    assert model.decide(song("Tekk Attack"), nobody).genre == "Tekk"
    sure = heard({"Trance": 0.9}, learned="Trance")
    d = model.decide(song("Tekk Attack", heard=sure), nobody)
    assert (d.genre, d.via) == ("Trance", "learned")
    assert model.decide(song("Trance Attack", heard=sure), nobody).via == "title"


def test_detectors_and_sub_genres(model: Model, nobody: Artists) -> None:
    d = model.decide(song(heard=heard({"Trance": 0.6}, {"Trance": 0.95})), nobody)
    assert (d.genre, d.via) == ("Trance", "detected")
    assert d.scores["Trance"] == pytest.approx(0.95) and "Neo Trance" in d.scores
    neo = heard({"Trance": 0.6}, {"Trance": 0.95, "Neo Trance": 0.85})
    assert model.decide(song(heard=neo), nobody).genre == "Neo Trance"
    recent = heard({"Trance": 0.6}, {"Trance": 0.95, "Neo Trance": 0.6})
    assert model.decide(song(year=2023, heard=recent), nobody).genre == "Neo Trance"
    assert model.decide(song(year=2010, heard=recent), nobody).genre == "Trance"
    # a detector names its branch when the audio's top label is elsewhere; an off one never fires
    assert model.decide(song(heard=heard({"Hip-Hop": 0.6}, {"Hardstyle": 0.7})), nobody).genre == "Hardstyle"
    assert model.decide(song(heard=heard({"Hip-Hop": 0.6}, {"Techno": 0.99})), nobody).via == "audio"


def test_sub_genre_refines_other_stages(model: Model, nobody: Artists) -> None:
    neo = heard({"Trance": 0.3}, {"Neo Trance": 0.9}, learned="Trance")
    d = model.decide(song(heard=neo), nobody)
    assert (d.genre, d.via) == ("Neo Trance", "learned")
    assert model.decide(song("Trance Attack", heard=neo), nobody).genre == "Neo Trance"


def test_discogs(model: Model, nobody: Artists) -> None:
    audio = heard({"Techno": 0.2, "Hip-Hop": 0.5})
    d = model.decide(song(heard=audio, discogs_styles=("Techno", "Rock")), nobody)
    assert (d.genre, d.via) == ("Techno", "discogs")
    other = song("Song (Somebody Remix)", heard=audio, discogs_styles=("Techno",), discogs_release="Song")
    assert model.decide(other, nobody).via == "audio"
    named = song("Song (Somebody Remix)", heard=audio, discogs_styles=("Techno",), discogs_release="Somebody Remix")
    assert model.decide(named, nobody).via == "discogs"
    no_room = song(heard=heard({"Techno": 0.2}, learned="Trance"), discogs_styles=("Techno",))
    assert model.decide(no_room, nobody).via == "learned"


def labelled(key: str, artist: str, *yes: str, typical: bool = False) -> Song:
    return Song(key, artist, "Other", label=Label(yes=yes, typical=typical))


def test_artist_rule(model: Model) -> None:
    others = Artists(model, [labelled(f"a{i}", "Somebody", "Hardstyle") for i in range(3)])
    d = model.decide(song(heard=heard({"Hip-Hop": 0.6})), others)
    assert (d.genre, d.via) == ("Hardstyle", "artist")
    assert model.decide(song(artist="Else", heard=heard({"Hip-Hop": 0.6})), others).via == "audio"
    # not the song's own label, and the remixer's songs for a remix
    assert model.decide(song(key="a0", heard=heard({"Hip-Hop": 0.6})), others).via == "audio"
    remix = song("Song (Remixer Remix)", artist="Else", heard=heard({"Hip-Hop": 0.6}))
    remixer = Artists(model, [labelled(f"a{i}", "Remixer", "Techno") for i in range(3)])
    assert model.decide(remix, remixer).genre == "Techno"
    mixed = Artists(model, [labelled(f"a{i}", "Somebody", g) for i, g in enumerate(CLASSES)])
    assert model.decide(song(heard=heard({"Hip-Hop": 0.6})), mixed).via == "audio"
    typical = Artists(model, [labelled("a0", "Somebody", "Neo Trance", typical=True)])
    assert model.decide(song(heard=heard({"Hip-Hop": 0.6})), typical).genre == "Trance"
    outside = Label(yes=("Neo Trance",), typical=True, learned=False)  # (not among the songs the model learned from)
    unheard = Artists(model, [Song("a0", "Somebody", "Other", label=outside)])
    assert model.decide(song(heard=heard({"Hip-Hop": 0.6})), unheard).via == "audio"


def test_label_rule(model: Model, nobody: Artists) -> None:
    d = model.decide(song(label=Label(yes=("Trance", "Neo Trance"), no=("Techno",))), nobody)
    assert (d.genre, d.via, d.second) == ("Neo Trance", "yours", None)
    d = model.decide(song(heard=heard({"Hip-Hop": 0.6}), label=Label(yes=("trance",), ok=("hip hop",))), nobody)
    assert (d.genre, d.via, d.second) == ("Trance", "yours", "Hip-Hop")
    assert model.decide(song(label=Label(ok=("Rock", "Pop"))), nobody).genre == "Pop"
    assert model.decide(song(label=Label(no=("Trance",))), nobody).via == "-"


def test_learned_spotify_audio(model: Model, nobody: Artists) -> None:
    assert model.decide(song(heard=heard({"Techno": 0.5}, learned="Techno")), nobody).via == "learned"
    d = model.decide(song(heard=heard({"Techno": 0.5}, learned="Trance")), nobody)
    assert (d.genre, d.via) == ("Trance", "learned")
    spotify = (("pop", "hip hop"), ("rap",))
    d = model.decide(song(heard=heard({"Rock": 0.5, "Hip-Hop": 0.3}), spotify_genres=spotify), nobody)
    assert (d.genre, d.via) == ("Hip-Hop", "spotify")
    tie = (("pop", "techno"),)
    assert model.decide(song(heard=heard({"Techno": 0.2}), spotify_genres=tie), nobody).genre == "Techno"
    assert model.decide(song(spotify_genres=tie), nobody).genre == "Pop"
    assert model.decide(song(), nobody).via == "-"
    assert model.decide(song(heard=heard({"Hip-Hop": 0.5})), nobody).genre == "Hip-Hop"
    assert model.decide(song(heard=heard({"Hip-Hop": 0.1})), nobody).genre is None


def test_weak_hard_rule(model: Model, nobody: Artists) -> None:
    d = model.decide(song(heard=heard({"Hardstyle": 0.4, "Techno": 0.2}, learned="Techno", sure=False)), nobody)
    assert (d.genre, d.via) == ("Techno", "rule")
    assert model.decide(song(heard=heard({"Hardstyle": 0.4}, learned="Techno", sure=False)), nobody).genre is None
    assert model.decide(song(heard=heard({"Hardstyle": 0.6}, learned="Techno", sure=False)), nobody).via == "audio"
    # the learned layer leans to the label's branch: no rule
    assert model.decide(song(heard=heard({"Hardstyle": 0.4}, learned="Hardstyle", sure=False)), nobody).via == "audio"


def test_regional(model: Model, nobody: Artists) -> None:
    d = model.decide(song(heard=heard({"K-pop": 0.6})), nobody)
    assert (d.genre, d.via) == ("Pop", "audio")
    assert model.decide(song("Song (K-pop Remix)", heard=heard({"K-pop": 0.6})), nobody).genre == "K-pop"


def test_second_and_unclear(model: Model, nobody: Artists) -> None:
    d = model.decide(song(heard=heard({"Trance": 0.6}, {"Trance": 0.95, "Hardstyle": 0.8})), nobody)
    assert (d.genre, d.second) == ("Trance", "Hardstyle") and d.unclear == pytest.approx(0.05)
    backed = song(heard=heard({"Trance": 0.6, "Hip-Hop": 0.2}, {"Trance": 0.95}), discogs_styles=("Hip-Hop",))
    assert model.decide(backed, nobody).second == "Hip-Hop"


def test_standard() -> None:
    effnet = np.array([0.1, 0.7, 0.2], np.float32)
    name, score = standard(Heard(effnet, np.zeros(3), None), ["A---Trance", "B---Psy-Trance", "C---Techno"])
    assert name == "Psy-Trance" and score == pytest.approx(0.7)
    assert standard(Heard(effnet, np.zeros(3), None), []) == (None, 0.0)


def test_kinds(model: Model) -> None:
    assert kinds("Neo Trance", {"Trance": 0.5, "Techno": 0.05}, model) == {"rave": 0.9}
    assert kinds("Tekk", {}, model) == {"hard": 0.9, "techno": 0.6}
    assert kinds("Tekk", {}, None) == {"hard": 0.9}
    assert kinds(None, {"Ambient": 0.5, "Drone": 0.5, "Techno": 0.05}, None) == {"calm": 0.75}
