"""A song's genre from what the audio models heard (EffNet, MAEST) and what is known about it, applied with a frozen
model ("bundle", genres.npz) trained elsewhere. First answer wins:

  1. your own label (via "yours"): its most specific yes genre, then ok
  2. a genre named in the title's version part ("- Tekk Remix"), then a trusted genre word anywhere in the title,
     unless the learned layer is sure of another branch
  3. the detectors (one per branch, firing above their thresholds), made as specific as a sub-genre detector allows
  4. the Discogs release's style the audio backs most, when the learned layer leaves room for it
  5. the branch the artist's labelled songs agree on (Artists)
  6. the learned layer (a softmax over the branches), where the audio's top label is on a branch it knows
  7. the genre the artists' Spotify genres name most often
  8. the audio models' top label, with a rule against weak hard-dance labels

Regional pop (K-pop, J-pop) from the audio becomes Pop: the audio can't hear language."""

import collections
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FORMAT = 1
VERSION = re.compile(r"\(([^)]*)\)|\[([^\]]*)\]| - (.*)$")
REWORK = re.compile(r"\b(remix|edit|bootleg|rework|flip|vip|version|remake|cover)\b", re.IGNORECASE)
FILLER = re.compile(
    r"\b(remix|edit|bootleg|rework|flip|vip|version|remake|cover|mix|original|radio|extended|club|feat|ft|with|and"
    r"|the|by)\b",
    re.IGNORECASE,
)
SURE = {"yours": 1.0, "title": 0.95, "discogs": 0.9, "artist": 0.8, "rule": 0.4, "-": 0.0}
# Families of styles the player's visualizer tells apart (Discogs' names and the pipeline's own)
KINDS = {
    "hard": "Hard Techno|Schranz|Tekk|Tekno|Hardtekk|Hardcore|Gabber|Speedcore|Frenchcore|Uptempo|Industrial|EBM|"
    "Rhythmic Noise|Power Electronics|Breakcore|Terrorcore|Acid Techno",
    "rave": "Trance|Neo Trance|Hard Trance|Uplifting Trance|Progressive Trance|Tech Trance|Hardstyle|Rawstyle|"
    "Jumpstyle|Happy Hardcore|Hard House|Donk|Bounce|Hands Up|Makina|Hypertechno|Eurobeat|Hard Dance",
    "psy": "Psy-Trance|Goa Trance|Acid|Acid House|Psychedelic Rock|Acid Rock|Krautrock|Space Rock|Psychedelic",
    "techno": "Techno|Minimal|Minimal Techno|Deep Techno|Dub Techno|Melodic Techno|Electro|IDM|Bleep|Tribal|"
    "Tech House|Glitch",
    "dance": "House|Deep House|Progressive House|Electro House|Tropical House|Garage House|UK Garage|Speed Garage|"
    "Bassline|Future House|EDM|Dance-pop|Euro House|Eurodance|Italodance|Italo House|Hip-House|Europop|Schlager|"
    "K-pop|J-pop|Bubblegum|Synth-pop|Reggaeton|Salsa|Merengue|Cumbia|Dancehall|Soca|Latin|Freestyle|Tribal House|"
    "Ghetto House|Afrobeat|Swing|Big Band|Jazz-Funk|New Wave|Rock & Roll|Twist|Rockabilly",
    "disco": "Disco|Nu-Disco|Italo-Disco|Euro-Disco|Disco Polo|Funk|Boogie|P.Funk|Hi NRG|Soul-Jazz|Jazzdance",
    "hiphop": "Hip-Hop|Hip Hop|Trap|Phonk|Grime|Gangsta|Boom Bap|Pop Rap|Cloud Rap|Crunk|G-Funk|Conscious|"
    "Thug Rap|Horrorcore|Hardcore Hip-Hop|Jazzy Hip-Hop|Instrumental Hip-Hop|Contemporary R&B|RnB/Swing|"
    "New Jack Swing|Miami Bass|Bass Music|Screw",
    "rock": "Rock|Pop Rock|Classic Rock|Alternative Rock|Indie Rock|Hard Rock|Punk|Pop Punk|Garage Rock|Grunge|"
    "Blues Rock|Arena Rock|Glam|Brit Pop|Post-Punk|Southern Rock|Stoner Rock|Surf|Emo|Power Pop|AOR|Prog Rock",
    "metal": "Heavy Metal|Power Metal|Death Metal|Black Metal|Thrash|Speed Metal|Nu Metal|Metalcore|Deathcore|"
    "Doom Metal|Sludge Metal|Progressive Metal|Melodic Death Metal|Grindcore|Hardcore Punk|Crust|Folk Metal|"
    "Gothic Metal|Symphonic Rock|Viking Metal|Post-Hardcore|Industrial Rock",
    "bass": "Drum n Bass|Jungle|Breakbeat|Breaks|Dubstep|Halftime|Juke|Big Beat|Future Bass|Progressive Breaks",
    "calm": "Ambient|Dark Ambient|Drone|New Age|Downtempo|Trip Hop|Chillwave|Lo-Fi|Modern Classical|Classical|"
    "Baroque|Romantic|Impressionist|Neo-Classical|Contemporary|Choral|Opera|Score|Soundtrack|Ballad|Vocal|"
    "Easy Listening|Cool Jazz|Smooth Jazz|Bossa Nova|Folk|Acoustic|Ethereal|Dream Pop|Post Rock|Neo Soul|Soul|"
    "Berlin-School|Lounge|Chanson|Contemporary Jazz|Soft Rock|Shoegaze|Dub|Roots Reggae|Reggae|Lovers Rock",
    "chip": "Chiptune|Video Game Music|8-bit|Bitpop",
}
KINDS = {k: set(v.split("|")) for k, v in KINDS.items()}


@dataclass(frozen=True)
class Heard:
    """What the audio models heard in a file."""

    effnet: np.ndarray  # 400 style scores, float32
    embedding: np.ndarray  # 1,280 numbers
    maest: np.ndarray | None  # 400 style scores, or None (not analysed with MAEST)


@dataclass(frozen=True)
class Label:
    """Your own judgement of a song."""

    yes: tuple[str, ...] = ()
    ok: tuple[str, ...] = ()
    no: tuple[str, ...] = ()
    typical: bool = False  # this song is typical for its artist
    learned: bool = True  # among the songs the model learned from: only those speak for their artist


@dataclass(frozen=True)
class Song:
    key: str
    artist: str
    title: str
    year: int = 0  # release year, 0 unknown
    heard: Heard | None = None
    discogs_styles: tuple[str, ...] = ()
    discogs_release: str = ""  # the matched release's title
    spotify_genres: tuple[tuple[str, ...], ...] = ()  # each artist's genres, in Spotify's order
    label: Label | None = None


@dataclass(frozen=True)
class Decision:
    genre: str | None
    via: str  # "yours", "title", "detected", "discogs", "artist", "learned", "spotify", "audio", "rule", "-"
    second: str | None = None
    unclear: float = 0.0
    scores: dict[str, float] = field(default_factory=dict)  # the top detector scores, for showing


@dataclass
class _Ears:
    """A song's audio as the pipeline reads it: the audio vote, the learned layer and the detectors."""

    vote: np.ndarray
    learned: np.ndarray
    det: dict[str, float]
    tops: tuple[str, str]  # MAEST's and EffNet's top label


def version(title: str) -> str:
    """The title's version parts: brackets and what follows " - "."""
    return " ".join(" ".join(g for g in m.groups() if g) for m in VERSION.finditer(title))


def remixer(title: str) -> str | None:
    """Who reworked a song ("Dimension Remix" -> "dimension"), or None for the original or its radio edit."""
    v = version(title)
    if not REWORK.search(v):
        return None
    return re.sub(r"\s+", " ", FILLER.sub(" ", v)).strip(" -&,.").lower() or None


def other_version(title: str, release: str) -> bool:
    """A remix or edit Discogs found another release of (none of the version's own words in its title)."""
    v = version(title)
    if not REWORK.search(v):
        return False
    words = [w for w in re.findall(r"[a-z0-9äöüß]+", FILLER.sub(" ", v.lower())) if len(w) > 2]
    return bool(words) and not any(w in release.lower() for w in words)


class Model:
    """The frozen pipeline: detectors, learned layer, genre tree and options, as the bundle has them."""

    def __init__(self, meta: dict, arrays: dict[str, np.ndarray]) -> None:
        if meta.get("format") != FORMAT:
            raise ValueError(f"genre bundle format {meta.get('format')}, this Echolot reads {FORMAT}")
        self.version: str = meta["version"]
        self.classes: list[str] = meta["classes"]
        self.detectors: list[str] = meta["detectors"]
        self.thr: dict[str, float] = meta["thr"]
        self.subs: list[dict] = meta["subs"]
        self.domain = {s["genre"]: set(s["domain"]) for s in self.subs}
        self.labels: list[str] = meta["labels"]
        self.index = {n: i for i, n in enumerate(self.labels)}
        order = [i for g in meta["groups"] for i in g]  # the merged labels' groups, one after another
        self.order, self.starts = np.array(order), np.cumsum([0, *(len(g) for g in meta["groups"][:-1])])
        self.parent: dict[str, str | None] = {n: p or None for n, p in meta["tree"].items()}
        self.lower = {n.lower(): n for n in self.parent}
        self.branches: list[str] = meta["branches"]
        self.words: dict[str, str] = dict(meta["words"])
        self.patterns = [(w, re.compile(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])"), g) for w, g in meta["words"]]
        self.title_words = [(re.compile(rf"(?<![a-z]){re.escape(w)}(?![a-z])"), g) for w, g in meta["title_words"]]
        self.known, self.regional, self.hard = set(meta["known"]), set(meta["regional"]), set(meta["hard"])
        self.w, self.best = meta["w"], meta["best"]
        self.tempo_bands: dict[str, list[float]] = meta["bands"]
        self.rename: dict[str, str] = meta["rename"]
        self.det_mean, self.det_scale = arrays["det_mean"], arrays["det_scale"]
        self.det_coef = arrays["det_coef"].astype(np.float64)
        self.det_intercept = arrays["det_intercept"].astype(np.float64)
        self.mu, self.sd = arrays["learned_mu"], arrays["learned_sd"]
        self.weights, self.bias = arrays["learned_W"], arrays["learned_b"]
        self.named: dict[str, list[str]] = {}

    @classmethod
    def load(cls, path: Path) -> "Model":
        with np.load(path, allow_pickle=False) as z:
            arrays = {k: z[k] for k in z.files}
        return cls(json.loads(str(arrays.pop("meta"))), arrays)

    def up(self, genre: str | None) -> list[str]:
        """The genre and its parents."""
        out = []
        while genre:
            out.append(genre)
            genre = self.parent.get(genre)
        return out

    def canon(self, name: str) -> str | None:
        """A genre name as the tree has it ("Hip Hop" -> "Hip-Hop"), or None."""
        if name in self.parent:
            return name
        low = name.lower()
        if low in self.lower:
            return self.lower[low]
        found = self.words.get(low) or self.words.get(low.replace("-", "").replace(" ", ""))
        return found if found in self.parent else None

    def branch(self, genre: str | None) -> str | None:
        """The branch (one of the tree's classes) a genre is under, or None."""
        return next((c for c in self.up(genre) if c in self.branches), None)

    def family(self, genre: str | None) -> str | None:
        """The genre's branch, else its top genre."""
        genre = genre and self.canon(genre)
        return (self.branch(genre) or self.up(genre)[-1]) if genre else None

    def bands(self, genre: str | None) -> list[tuple[float, float]]:
        """The genre's tempo bands up the tree, most specific first."""
        c = self.canon(genre) if genre else None
        return [tuple(self.tempo_bands[x]) for x in self.up(c) if x in self.tempo_bands]

    def tag_name(self, genre: str) -> str:
        """The name written into the files."""
        return self.rename.get(genre, genre)

    def names(self, text: str) -> set[str]:
        """The genres a piece of text names (longest names first, never two on the same letters)."""
        t, taken, found = text.lower(), [], set()
        for w, pattern, genre in self.patterns:
            if w not in t:
                continue
            for m in pattern.finditer(t):
                if not any(m.start() < b and a < m.end() for a, b in taken):
                    taken.append(m.span())
                    found.add(genre)
        return found

    def merge(self, vec: np.ndarray) -> np.ndarray:
        """The 400 scores by merged label (a name Discogs uses twice: the higher score)."""
        return np.maximum.reduceat(np.asarray(vec, np.float32)[self.order], self.starts)

    def styles(self, heard: Heard, n: int = 5) -> list[tuple[str, float]]:
        """The mixed audio vote's top labels."""
        vote = self._vote(heard)
        return [(self.labels[i], float(vote[i])) for i in np.argsort(-vote)[:n]]

    def _vote(self, heard: Heard) -> np.ndarray:
        e = np.asarray(heard.effnet, np.float32)
        m = e if heard.maest is None else np.asarray(heard.maest, np.float32)
        return self.w * self.merge(m) + (1 - self.w) * self.merge(e)

    def _ears(self, heard: Heard) -> _Ears:
        e = np.asarray(heard.effnet, np.float32)
        m = e if heard.maest is None else np.asarray(heard.maest, np.float32)
        feat = np.concatenate([np.asarray(heard.embedding, np.float32), np.log(0.5 * m + 0.5 * e + 1e-4)])
        z = (feat - self.det_mean) / self.det_scale
        p = 1 / (1 + np.exp(-((z.astype(np.float64) * self.det_coef).sum(1) + self.det_intercept)))
        logits = ((feat - self.mu) / self.sd) @ self.weights + self.bias
        learned = np.exp(logits - logits.max())
        tops = (self.labels[int(self.merge(m).argmax())], self.labels[int(self.merge(e).argmax())])
        det = dict(zip(self.detectors, map(float, p), strict=True))
        return _Ears(self._vote(heard), learned / learned.sum(), det, tops)

    def fires(self, ears: _Ears, name: str) -> bool:
        return name in self.thr and ears.det.get(name, 0) >= self.thr[name]

    def primary(self, label: Label, want: tuple[str, ...] = ("yes", "ok")) -> str | None:
        """The branch a label stands for: its most specific yes genre's branch (then ok's)."""
        for w in want:
            named = [n for n in self._genres(label, w) if self.branch(n)]
            if named:
                return self.branch(min(named, key=self._rank))
        return None

    def yours(self, label: Label) -> list[str]:
        """A label's yes genres, then its ok ones, each most specific first."""
        return [g for w in ("yes", "ok") for g in sorted(self._genres(label, w), key=self._rank)]

    def _genres(self, label: Label, state: str) -> list[str]:
        states = {}
        for w in ("yes", "ok", "no"):
            states.update((c, w) for n in getattr(label, w) if (c := self.canon(n)))
        return [n for n, w in states.items() if w == state]

    def _rank(self, genre: str) -> tuple:
        """Most specific first, then by the branches' order (genres without one last), then by name."""
        b = self.branch(genre)
        return -len(self.up(genre)), self.branches.index(b) if b else len(self.branches), genre

    def decide(self, song: Song, others: "Artists") -> Decision:
        ears = self._ears(song.heard) if song.heard is not None else None
        scores = self._scores(ears) if ears else {}
        if song.label and (said := self.yours(song.label)):
            second = next((g for g in said[1:] if self._apart(said[0], g)), None)
            return Decision(said[0], "yours", second, 0.0, scores)
        genre, via = self._decide(song, ears, others)
        if genre in self.regional and via not in ("title", "discogs", "spotify"):
            genre = self.parent[genre]
        # Any answer on a branch with sub-genre detectors gets refined, as Discogs' and the detectors' already are
        if genre and ears and via not in ("detected", "discogs"):
            genre = self.detected(song, ears, genre)
        return Decision(genre, via, self.second(song, ears, genre), self.unclear(song, ears, genre, via), scores)

    def _decide(self, song: Song, ears: _Ears | None, others: "Artists") -> tuple[str | None, str]:
        best = self.best
        if found := self.names(version(song.title)) - {"Pop"}:
            return min(found, key=self._title_rank), "title"
        main = VERSION.sub(" ", song.title).lower()
        found = [g for pattern, g in self.title_words if pattern.search(main)]
        a, p = (ears.vote, ears.learned) if ears else (None, None)
        if found and not (ears and self._sure_else(ears, found[0])):
            return found[0], "title"
        if ears and (g := self.detected(song, ears)):
            return g, "detected"
        styles = [s for s in song.discogs_styles if self.agrees(ears, s, best["dc_learn"])]
        if styles and a is not None:
            top = max(styles, key=lambda s: a[self.index[s]] if s in self.index else -1)
            backed = top in self.index and a[self.index[top]] >= best["dc_gate"]
            if backed and not other_version(song.title, song.discogs_release):
                return self.detected(song, ears, top), "discogs"
        if a is None:
            return (g, "spotify") if (g := self.spotify(song, None)) else (None, "-")
        top, top_p = self.labels[int(a.argmax())], float(a.max())
        c = self.classes[int(p.argmax())]
        if f := others.prior(song):
            return f, "artist"
        if top in self.known and p.max() >= best["learn"]:
            return (top if self.branch(top) == c else c), "learned"
        if g := self.spotify(song, a):
            return g, "spotify"
        if top_p >= best["audio"]:
            if top in self.hard and top_p < best["weak_hard"] and self.branch(top) != c:
                nxt = [self.labels[i] for i in np.argsort(-a)[1:4] if self.labels[i] not in self.hard and a[i] >= 0.15]
                return (nxt[0], "rule") if nxt else (None, "rule")
            return top, "audio"
        return None, "-"

    def _title_rank(self, genre: str) -> tuple:
        b = self.branch(genre)
        return self.branches.index(b) if b else len(self.branches), -len(self.up(genre)), genre

    def _sure_else(self, ears: _Ears, word: str) -> bool:
        """The learned layer is sure of a branch other than the title word's (on audio it knows)."""
        p, top = ears.learned, self.labels[int(ears.vote.argmax())]
        sure = top in self.known and p.max() >= self.best["title_main"]
        return sure and self.classes[int(p.argmax())] != self.family(word)

    def detected(self, song: Song, ears: _Ears, label: str | None = None) -> str | None:
        """The genre the detectors name (a label on the fired branch made as specific as a sub detector allows),
        or, given a label, that label refined by its branch's sub detectors."""
        d = ears.det
        if label is None:
            fired = {b: d[b] for b in self.classes if self.fires(ears, b)}
            if not fired:
                return None
            b = max(fired, key=fired.get)
            top = self.labels[int(ears.vote.argmax())]
            label = top if self.branch(top) == b else b
        b = self.family(label)
        for s in self.subs:
            g, recent = s["genre"], s.get("recent")
            late = recent and song.year >= recent["after"] and d.get(g, 0) >= recent["min"]
            here = self.canon(label) in self.domain[g]
            if s["branch"] == b and here and (self.fires(ears, g) or late) and g not in self.up(label):
                return g
        return label

    def agrees(self, ears: _Ears | None, style: str, gate: float) -> bool:
        """Whether the learned layer leaves room for a Discogs style: its family gets at least `gate`, or is not
        one the layer knows."""
        f = self.family(style)
        return ears is None or f not in self.classes or ears.learned[self.classes.index(f)] >= gate

    def spotify(self, song: Song, a: np.ndarray | None) -> str | None:
        """The genre the artists' Spotify genres name most often; ties go to the one the audio hears more, then
        to Spotify's order."""
        order = [n for genres in song.spotify_genres for g in genres for n in self._spotify_names(g)]
        if not order:
            return None
        count, first = collections.Counter(order), {}
        for i, n in enumerate(order):
            first.setdefault(n, i)
        heard = {n: float(a[self.index[n]]) if a is not None and n in self.index else 0.0 for n in count}
        return max(count, key=lambda n: (count[n], heard[n], -first[n]))

    def _spotify_names(self, genre: str) -> list[str]:
        if genre not in self.named:
            self.named[genre] = sorted(self.names(genre))
        return self.named[genre]

    def _apart(self, label: str, g: str | None) -> bool:
        """Another family, and neither the label's parent nor its child."""
        fam = self.family(label)
        return bool(g) and self.family(g) not in (None, fam) and g not in self.up(label) and label not in self.up(g)

    def second(self, song: Song, ears: _Ears | None, label: str | None, gate: float = 0.15) -> str | None:
        """A second genre from another family: another family's detector fires, else a Discogs style of the same
        version the audio backs."""
        fam = self.family(label)
        if not label or not fam or ears is None:
            return None
        fired = [b for b in self.classes if self.fires(ears, b) and b != fam]
        for b in sorted(fired, key=lambda b: -ears.det[b]):
            if self._apart(label, g := self.detected(song, ears, b)):
                return g
        if not song.discogs_styles or other_version(song.title, song.discogs_release):
            return None
        a, gate_learn = ears.vote, self.best["dc_learn"]
        styles = [g for x in song.discogs_styles if (g := self.canon(x)) in self.index and a[self.index[g]] >= gate]
        backed = [g for g in styles if self._apart(label, g) and self.agrees(ears, g, gate_learn)]
        return max(backed, key=lambda g: a[self.index[g]]) if backed else None

    def unclear(self, song: Song, ears: _Ears | None, label: str | None, via: str) -> float:
        """0 (clear) to about 2: how unsure the deciding stage is, plus 0.25 for every other branch the sources
        name (MAEST, EffNet, Discogs, a sure learned layer)."""
        sure = SURE.get(via)
        if via == "detected":
            sure = max(ears.det.values(), default=0.0)
        if sure is None:
            sure = 0.0 if ears is None else float(ears.learned.max() if via == "learned" else ears.vote.max())
        said = [*(ears.tops if ears else ()), *song.discogs_styles[:1]]
        if ears and ears.learned.max() >= 0.5:
            said.append(self.classes[int(ears.learned.argmax())])
        fams = {self.family(x) for x in said if x} - {self.family(label)}
        return round(1 - sure + 0.25 * len(fams), 2)

    def _scores(self, ears: _Ears) -> dict[str, float]:
        """The top 5 detector scores; a sub-genre's only where its branch fires."""
        branch = {s["genre"]: s["branch"] for s in self.subs}
        d = [(n, x) for n, x in ears.det.items() if n not in branch or self.fires(ears, branch[n])]
        return dict(sorted(d, key=lambda x: -x[1])[:5])


class Artists:
    """The labelled songs of the library by artist, for the artist rule: built once from every Song that has a
    label."""

    def __init__(self, model: Model, songs: Iterable[Song]) -> None:
        self.branches = collections.defaultdict(list)  # artist: [(key, the branch of its label)]
        self.typical = collections.defaultdict(list)  # artist: [(key, the branch of its yes genres)]
        for s in songs:
            if not s.label or not s.label.learned or not (s.label.yes or s.label.ok or s.label.no):
                continue
            self.branches[s.artist.lower()].append((s.key, model.primary(s.label)))
            if s.label.typical:
                self.typical[s.artist.lower()].append((s.key, model.primary(s.label, ("yes",))))

    def prior(self, song: Song) -> str | None:
        """The branch of the artist's other songs: the one their songs marked typical agree on, or at least 3
        labelled ones that agree 80 %. A remix by someone else goes by the remixer's songs."""
        a = remixer(song.title) or song.artist.lower()
        said = {b for k, b in self.typical.get(a, []) if k != song.key and b}
        if len(said) == 1:
            return said.pop()
        fams = [b for k, b in self.branches.get(a, []) if k != song.key and b]
        if len(fams) >= 3:
            f, n = collections.Counter(fams).most_common(1)[0]
            if n / len(fams) >= 0.8:
                return f
        return None


def standard(heard: Heard, labels: list[str]) -> tuple[str | None, float]:
    """The EffNet model's own top style as it comes (the name after "---") and its score: the plain mode without a
    bundle."""
    if not len(labels) or not len(heard.effnet):
        return None, 0.0
    i = int(np.argmax(heard.effnet))
    return labels[i].split("---", 1)[-1], float(heard.effnet[i])


def kinds(genre: str | None, styles: dict[str, float], model: Model | None) -> dict[str, float]:
    """How much a song belongs to each family the player's visualizer tells apart: by its genre (and that genre's
    parents), and by the style scores (any member counts: 1 - the product of what each leaves)."""
    named = (set(model.up(genre)) if model else set()) | {genre} if genre else set()
    out = {}
    for kind, members in KINDS.items():
        heard = 1 - float(np.prod([1 - min(v, 1) for s, v in styles.items() if s in members] or [1]))
        own = 0.9 if genre in members else 0.6 if named & members else 0
        if max(heard, own) >= 0.08:
            out[kind] = round(max(heard, own), 2)
    return out
