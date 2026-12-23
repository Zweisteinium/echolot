// The song's feel, for the visualizer (static/visualizer.js): what kind of music it is and how it feels right
// now, so that the picture fits it.
//
// - Where an audio model has heard the song (web/player.py: the feel file), its values lead: the moods second by
//   second, the families of styles, the tempo and the beats, the places where the song changes.
// - Without them the feel is worked out from the sound as it plays: simpler, a few seconds late, and without a
//   look ahead.
// Either way the same things come out of it (`now`): the moods (traits), the piece in the middle that fits (look),
// the beat's clock, whether a drop is building (tension), has just come (drop) or the song has gone quiet (hush),
// the colours (palette: the picture's own colours, nudged by the mood, or the mood's) and what the title asks
// for (eggs).

const MOODS = ["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"];
const DANCED = ["walk", "ymca", "rick", "gallop", "macarena", "lean", "point", "windmill"];  // (title words that are danced)
const LAG = 0.055;  // (seconds from a beat in the file to the listener hearing it: its window of sound, and a frame)
// a song with a dance of its own whose tempo moves, so that the analysis gives it no beats: its recording (known by its
// length) as [beat from the first downbeat, second], steady in between. The Macarena (Bayside Boys Mix) has two joints
// and a held breath before the last verse
const SCORES = { macarena: { length: 223.8, beats: [[0, 2.25], [194, 115.07], [196, 116.19], [276, 162.68], [280, 165.755], [380, 223.91]] } };
const KINDS = ["hard", "rave", "psy", "techno", "dance", "disco", "hiphop", "rock", "metal", "bass", "calm", "chip"];
// a hue (OKLCH, degrees) for what a song can be: red for aggressive, gold for happy, pink for a happy party,
// teal for relaxed, indigo for sad, and one per family
const MOOD_HUES = { aggressive: 22, happy: 72, glad: 342, relaxed: 190, sad: 262 };
const KIND_HUES = { hard: 16, rave: 292, psy: 135, techno: 236, dance: 322, disco: 48, hiphop: 62, rock: 42, metal: 12, bass: 205, calm: 200, chip: 150 };
const NAMED = [  // a colour in the title is the song's colour
  [/\b(blue|blau|azul|bleu)\b/, 255], [/\b(red|rot|rojo|rouge|blood|blut)\b/, 26], [/\b(green|gr(ü|ue)n|verde)\b/, 146], [/\b(yellow|gelb|lemon)\b/, 102],
  [/\b(gold|golden|sun|sonne|sunshine|sol)\b/, 82], [/\b(purple|violet|lila|lavender)\b/, 304], [/\b(pink|rosa|rose)\b/, 350], [/\b(orange|amber)\b/, 58],
  [/\b(turquoise|teal|t(ü|ue)rkis|cyan|aqua)\b/, 195],
];
const WORDS = {  // what a title can ask for
  rain: /\b(rain|rains|raining|rainy|regen|lluvia|pluie)\b/, snow: /\b(snow\w*|schnee\w*|winter|christmas|xmas|weihnacht\w*|frozen|frost)\b/,
  embers: /\b(fire|feuer|burn\w*|flame\w*|flamme\w*|inferno|lava|hell|h(ö|oe)lle)\b/, stars: /\b(stars?|sterne?|space|galaxy|cosmic|kosmos|universe|moon|mond|orbit|astronaut|rocket|interstellar|starman)\b/,
  storm: /\b(\w*storm|sturm|hurricane|tornado|typhoon|cyclone)\b/, whale: /\b(ocean|sea|meer|deep|water|wasser|waves?|wellen?|whale|underwater|atlantis|submarine)\b/,
  heart: /\b(love|liebe|heart|herz|amor|amour)\b/, echo: /\b(echo|echoes|sonar|radar|echolot)\b/, bolt: /\b(thunder\w*|lightning|blitz|donner)\b/,
  shark: /\b(shark|sharks|hai|jaws)\b/, robot: /\b(robot\w*|roboter|computer|machine|maschine|android|cyborg)\b/, black: /\b(black|schwarz|noir|dark|darkness)\b/,
  rainbow: /\b(rainbow|regenbogen|colou?rs?|farben)\b/,
  // and a few songs of their own
  walk: /\baround the world\b/, ymca: /\by\.?m\.?c\.?a\b/, rick: /\bnever gonna give you up\b/, nosleep: /\binsomnia\b/, cubes: /\b(tetris|korobeiniki|minecraft)\b/,
  gallop: /\bgangnam style\b/, macarena: /\bmacarena\b/, lean: /\bsmooth criminal\b/, point: /\b(stayin'? alive|night fever|disco inferno)\b/, sketch: /\btake on me\b/, windmill: /\b(pinball wizard|my generation|won'?t get fooled again)\b/,
};

const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));
const wrap = (x) => x - Math.round(x);  // (into -0.5 … 0.5)
const turn = (a, b) => ((b - a + 540) % 360) - 180;  // the short way from hue a to hue b

// colours: OKLCH (even steps for the eye) to and from the screen's
const lit = (x) => (x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055), unlit = (x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
const linear = (L, C, h) => {
  const a = C * Math.cos((h * Math.PI) / 180), b = C * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3, s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s, -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s];
};
const shown = (L, C, h) => linear(L, C, h).every((v) => v > -0.002 && v < 1.002);  // (whether the screen can show it)
export function colour(L, C, h) {  // (as much of the chroma as the screen can show)
  for (let c = C; ; c *= 0.92) if (c < 0.004 || shown(L, c, h)) return linear(L, c, h).map((v) => lit(clamp(v)));
}
function lab(r, g, b) {
  r = unlit(r); g = unlit(g); b = unlit(b);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
const polar = (A, B) => [Math.hypot(A, B), ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360];
function lch(r, g, b) { const [L, A, B] = lab(r, g, b); return [L, ...polar(A, B)]; }
const sun = (h) => Math.max(0, 1 - Math.abs(turn(h, 100)) / 45);  // how yellow a hue is
const VIVID = { calm: 0.85, intense: 1.12 };  // how colourful a style is (else as the song)
// a picture's own colours: its pixels (in OKLab, the middle counting a little more) gathered into up to eight
// colours, each with its share of the picture, how light and colourful it is overall, and the tints of its dark and
// its light parts
const SIDE = 48;  // (the picture's side, in pixels, its colours are gathered from: player.js makes them so small)
const idle = (fn) => (window.requestIdleCallback ? requestIdleCallback(fn, { timeout: 400 }) : setTimeout(fn, 0));
// work done a step at a time in the frames' spare time (`steps` yields between them), some 5 ms at most at once: run
// once a song, the code is still slow (some 13 ms for the colours in one go)
const slowly = (steps, done) => {
  const go = (deadline) => {
    const until = performance.now() + 5;
    let step;
    try { do step = steps.next(); while (!step.done && deadline?.timeRemaining?.() > 3 && performance.now() < until); } catch (e) { return done(null); }
    if (step.done) done(step.value); else idle(go);
  };
  idle(go);
};
const pixels = (image) => {  // (on the main thread: where player.js could not make them)
  const box = document.createElement("canvas");
  box.width = box.height = SIDE;
  const g = box.getContext("2d", { willReadFrequently: true });
  g.imageSmoothingQuality = "high";
  g.drawImage(image, 0, 0, SIDE, SIDE);
  return g.getImageData(0, 0, SIDE, SIDE).data;
};
function* colours(px) {  // (px: SIDE x SIDE of them, RGBA)
  const side = SIDE, n = side * side, mid = (side - 1) / 2, at = new Float32Array(3 * n), weight = new Float32Array(n), dark = [0, 0, 0], light = [0, 0, 0];
  let total = 0, lightness = 0, chroma = 0;
  for (let i = 0; i < n; i++) {
    const [L, A, B] = lab(px[4 * i] / 255, px[4 * i + 1] / 255, px[4 * i + 2] / 255), x = (i % side) / mid - 1, y = Math.floor(i / side) / mid - 1;
    const w = 1 + 0.5 * Math.max(0, 1 - x * x - y * y), d = w * clamp((0.5 - L) / 0.3), l = w * clamp((L - 0.55) / 0.3);
    at[3 * i] = L; at[3 * i + 1] = A; at[3 * i + 2] = B; weight[i] = w;
    total += w; lightness += w * L; chroma += w * Math.hypot(A, B);
    dark[0] += d; dark[1] += d * A; dark[2] += d * B; light[0] += l; light[1] += l * A; light[2] += l * B;
    if (i % 576 === 575) yield;
  }
  // k-means: the first centre the mean, each next the pixel farthest from all before it (a small vivid patch gets one)
  const K = 8, gap = (i, c) => 0.6 * (at[3 * i] - c[0]) ** 2 + (at[3 * i + 1] - c[1]) ** 2 + (at[3 * i + 2] - c[2]) ** 2, nearest = new Float32Array(n).fill(9);
  const centres = [[lightness / total, 0, 0]];
  for (let i = 0; i < n; i++) { centres[0][1] += (weight[i] * at[3 * i + 1]) / total; centres[0][2] += (weight[i] * at[3 * i + 2]) / total; }
  while (centres.length < K) {
    const c = centres[centres.length - 1];
    let far = 0;
    for (let i = 0; i < n; i++) { nearest[i] = Math.min(nearest[i], gap(i, c)); if (nearest[i] > nearest[far]) far = i; }
    centres.push([at[3 * far], at[3 * far + 1], at[3 * far + 2]]);
    yield;
  }
  let sums = [];
  for (let round = 0; round < 8; round++) {
    sums = centres.map(() => [0, 0, 0, 0]);
    for (let i = 0; i < n; i++) {
      let k = 0, best = gap(i, centres[0]);
      for (let j = 1; j < K; j++) { const d = gap(i, centres[j]); if (d < best) { best = d; k = j; } }
      const s = sums[k], w = weight[i];
      s[0] += w; s[1] += w * at[3 * i]; s[2] += w * at[3 * i + 1]; s[3] += w * at[3 * i + 2];
    }
    sums.forEach((s, k) => { if (s[0]) centres[k] = [s[1] / s[0], s[2] / s[0], s[3] / s[0]]; });
    yield;
  }
  const groups = [];  // (two that came out nearly alike are one)
  for (const k of [...centres.keys()].sort((x, y) => sums[y][0] - sums[x][0])) {
    const w = sums[k][0], [L, A, B] = centres[k], same = groups.find((o) => 0.6 * (o.L - L) ** 2 + (o.A - A) ** 2 + (o.B - B) ** 2 < 0.0025);
    if (!w) continue;
    if (!same) { groups.push({ w, L, A, B }); continue; }
    const s = same.w + w;
    same.L += ((L - same.L) * w) / s; same.A += ((A - same.A) * w) / s; same.B += ((B - same.B) * w) / s; same.w = s;
  }
  const found = groups.map(({ w, L, A, B }) => { const [C, h] = polar(A, B); return { L, C, h, w: w / total }; }).filter((c) => c.w >= 0.01);
  const tint = ([w, A, B]) => { if (w < 0.02 * total) return null; const [C, h] = polar(A / w, B / w); return { C, h }; };
  return { found, L: lightness / total, vivid: chroma / total, dark: tint(dark), light: tint(light) };
}

const hash = (text) => { let h = 2166136261; for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619); return h >>> 0; };
const bytes = (text) => Uint8Array.from(atob(text || ""), (c) => c.charCodeAt(0));

// what a genre's name says beyond its families: sung songs (pop, soul, reggae…), bass music, the hypnotic kinds of
// techno and house, the hard ones, rock
const SUNG = /\b(pop|soul|r&b|rnb|reggae|folk|country|singer|songwriter|acoustic|chanson|schlager|latin|bossa|ballad|gospel|vocal|lounge|afro\w*|swing)\b/i;
const BASSY = /\b(trap|phonk|drill|dubstep|drum n bass|jungle|breakbeat|breaks|halftime|bass|grime|footwork)\b/i;
const HYPNOTIC = /\b(deep house|tech house|minimal|techno|dub techno|electro|idm|synthwave|electronica)\b/i;
const HARD = /\b(hard techno|hardstyle|hardcore|gabber|frenchcore|tekk|tekno|schranz|industrial|hardtekk|rawstyle)\b/i;
const ROCK = /\b(rock|metal|punk|grunge)\b/i;
// what suits a song with these moods (0-1) of these families and this genre: a score per piece in the middle, and
// for lasers. Over a library of 13,000 songs each piece takes a kind of music: dancers house, disco, hip-hop and
// rock, the orbit trance, the speaker bass music, the bloom sung pop and soul, the deep the calm, the gyro techno
export function fits(m, k, genre = "") {
  const of = (name) => k[name] || 0;
  const sung = SUNG.test(genre) && !/\b(electro|synth|dance|k-pop)\b/i.test(genre) ? 1 : 0, bassy = BASSY.test(genre) ? 1 : 0;
  const hard = Math.max(of("hard"), HARD.test(genre) ? 0.9 : 0), hypnotic = HYPNOTIC.test(genre) && !HARD.test(genre) ? 1 : 0;
  const rock = ROCK.test(genre) ? 1 : Math.max(of("rock"), of("metal")), soft = 1 - m.aggressive, club = Math.max(of("rave"), of("techno"), of("bass"), hard);
  const dancers = Math.max(
    Math.max(of("dance"), of("disco")) * m.dance * (0.3 + 0.7 * m.party) * (1 - 0.5 * m.aggressive) * (1 - 0.6 * of("rave")) * (1 - 0.45 * hypnotic) * (1 - 0.5 * sung),
    of("hiphop") * m.dance * (0.45 + 0.55 * m.party) * (1 - 0.6 * bassy) * 0.92,
    rock * (0.45 + 0.55 * Math.max(m.party, m.aggressive)) * (1 - 0.45 * sung * soft) * 0.92,
  );
  return {
    dancers,
    chains: hard * (0.55 + 0.45 * m.aggressive) * (1 - 0.4 * m.happy),
    mandala: of("psy") * (0.75 + 0.25 * (1 - m.happy)),
    deep: Math.max(of("calm"), 0.4) * m.relaxed * (1 - 0.8 * m.party) * (1 - 0.4 * Math.max(of("techno"), of("rave"), of("bass"))) + 0.3 * m.sad * (1 - m.party),
    bloom: m.voice * (0.4 + 0.6 * Math.max(m.happy, 0.8 * m.relaxed)) * soft * (0.35 + 0.65 * Math.max(sung, 0.6 * of("calm"))) * (1 - 0.7 * club),
    orbit: of("rave") * (1 - 0.7 * hard) * (1 - 0.5 * of("psy")) * (0.6 + 0.4 * m.dance) * 0.92,
    speaker: Math.max(of("bass"), 0.9 * bassy) * (0.55 + 0.45 * m.party) * (1 - 0.3 * m.happy),
    gyro: 0.3 + 0.32 * of("techno") * (1 - 0.5 * hard) + 0.25 * hypnotic * (1 - m.relaxed * (1 - m.party)),
    cubes: of("chip") >= 0.5 ? 0.95 : 0,
    // (lasers belong to a party of club music, never to a relaxed song: and they come only where it is loud, see step)
    lasers: Math.max(of("rave") * m.party * (0.6 + 0.4 * m.happy), of("bass") * m.party * 0.8, of("techno") * m.party * 0.6) * (1 - 0.8 * m.relaxed),
  };
}
const CENTRES = ["gyro", "dancers", "chains", "mandala", "deep", "cubes", "bloom", "orbit", "speaker"];
// a style's leaning: how lively the picture is (else the song's own), which pieces it favours, and lasers. And its
// temper (now.temper): how fast the picture moves (speed), how far (swing), how long it takes to answer the sound (lag,
// a factor on its smoothing), how hard a beat lands (hits), how bright it shines (glow) and how much detail it has
const STYLES = {
  calm: { lively: 0.12, deep: 0.3, bloom: 0.2, orbit: 0.15, gyro: 0.05, chains: -0.35, dancers: -0.2, speaker: -0.25, lasers: -1,
    temper: { speed: 0.5, swing: 0.55, lag: 3, hits: 0.3, glow: 0.8, detail: 0.7 } },
  lively: { lively: 0.6, dancers: 0.08, bloom: 0.05, temper: { speed: 1, swing: 1, lag: 1, hits: 1, glow: 1, detail: 1 } },
  intense: { lively: 0.95, chains: 0.15, speaker: 0.12, dancers: 0.1, deep: -0.3, bloom: -0.15, lasers: 0.2,
    temper: { speed: 1.5, swing: 1.4, lag: 0.6, hits: 1.5, glow: 1.2, detail: 1.3 } },
};
// the song's own temper: between calm and intense as lively as it is, never quite either
const tempered = (out, lively) => {
  const x = clamp(lively, 0.2, 0.85), [a, b, f] = x < 0.6 ? [STYLES.calm, STYLES.lively, (x - 0.12) / 0.48] : [STYLES.lively, STYLES.intense, (x - 0.6) / 0.35];
  for (const k in a.temper) out[k] = a.temper[k] + (b.temper[k] - a.temper[k]) * f;
  return out;
};
const best = (scores, held, lean = {}) => {  // (the piece that is there stays unless another fits clearly better)
  let top = held || "gyro";
  const score = (name) => scores[name] + (lean[name] || 0);
  for (const name of CENTRES) if (score(name) > score(top) + (held ? 0.08 : 0)) top = name;
  return top;
};
// the pieces of a song with saved values: the whole song's, and each part's where it fits clearly another one
export function plan(saved, lean = {}) {
  const kinds = saved.kinds || {}, genre = saved.genre || "", curves = {};
  for (const name of [...MOODS, "energy"]) curves[name] = bytes(saved.curves[name]);
  const main = best(fits(saved.moods, kinds, genre), "", lean);
  const looks = (saved.parts || []).map(([at], i, parts) => {
    const end = i + 1 < parts.length ? parts[i + 1][0] : saved.length, m = {};
    const a = Math.max(Math.floor(at), 0), b = Math.max(Math.min(Math.ceil(end), curves.energy.length), a + 1);
    for (const name of MOODS) { let sum = 0; for (let s = a; s < b; s++) sum += curves[name][s] || 0; m[name] = 0.3 * saved.moods[name] + (0.7 * sum) / (b - a) / 255; }
    const scores = fits(m, kinds, genre), here = best(scores, main, lean);
    return { look: end - at >= 12 ? here : main, lasers: scores.lasers + (lean.lasers || 0) };
  });
  return { main, looks, curves };
}
// how a dancer of this song moves
const manner = (k, genre, eggs) => {
  const of = (name) => k[name] || 0;
  if (eggs.robot || /synth-pop|electro$|new wave|italo|kraut/i.test(genre || "")) return "robot";
  if (of("metal") >= 0.6) return "metal";
  if (of("rock") >= 0.6) return "rock";
  if (of("hiphop") >= 0.6) return "hiphop";
  if (of("disco") >= 0.6 || eggs.point) return "disco";
  if (of("hard") >= 0.6 || of("rave") >= 0.6 || of("bass") >= 0.6) return "rave";
  if (of("calm") >= 0.6) return "sway";
  return "house";
};

export function create(heard, style) {
  const own = (name, fallback) => {  // the theme's accent, where a song gives no colour
    const m = /^#([0-9a-f]{6})$/i.exec(style.getPropertyValue(name).trim());
    return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16) / 255) : fallback;
  };
  const BLUE = lch(...own("--accent", [0.42, 0.66, 0.95]))[2], TEAL = lch(...own("--accent-2", [0.25, 0.76, 0.79]))[2];
  const traits = { energy: 0.5, hard: 0, trip: 0 };
  for (const m of MOODS) traits[m] = 0.3;
  const beat = { bpm: 0, period: 0.5, anchor: 0, bar: 4, down: null, lock: 0, phase: 0, count: 0, inBar: 0, pos: 0, hit: false, barHit: false, known: false, fixed: false };
  const now = {
    traits, beat, look: "gyro", lasers: 0, style: "house", pair: false, hush: 0, tension: 0, drop: 0, dropped: false, fresh: false, saved: false, accent: 0,
    weather: "", eggs: {}, seed: 1, kinds: {}, genre: "", part: 0, fireworks: false, intensity: 0.4, lively: 0.5, song: null, info: null, curves: null,
    temper: { speed: 1, swing: 1, lag: 1, hits: 1, glow: 1, detail: 1 },
    // (c: a third colour, the picture's where it has one. shares: how much of the picture each of a, b and c is.
    // mixed: how far the colours go by those shares, 1 for a picture's, or from a to b as the sound goes, 0)
    palette: { a: colour(0.74, 0.14, BLUE), b: colour(0.8, 0.12, TEAL), c: colour(0.8, 0.12, TEAL), hot: [0.85, 0.95, 1], lead: colour(0.85, 0.15, TEAL - 50), warm: colour(0.78, 0.15, 60), below: [0.01, 0.017, 0.034], above: [0.016, 0.034, 0.068], shares: [0.5, 0.5, 0], mixed: 0 },
  };
  // what the listener chose on the stage (player.js): a style ("": the song's own) and where the colours come from
  // (cover: the song's picture, nudged by the mood, mood: the mood alone, own: their own colours, one or more as a
  // gradient)
  const wish = { style: "", colour: "cover", own: [] };
  let score = null, slip = 0, asked = "", song = null, saved = null, curves = null, parts = [], looks = [], cover = { found: [], vivid: 0 }, named = null, age = 0, was = 0;
  let calmest = 0, loudest = 1, along = 0;  // (the song's quiet and loud energy, and where its own colours' gradient is)
  const loudness = { low: 0.3, high: 0.6 };
  const SLOTS = 24, slots = new Float32Array(SLOTS), RATE = 100, SPAN = 8 * RATE, SHORT = Math.round(RATE / 3), LONG = Math.round(0.75 * RATE), FAR = 4 * LONG;
  const flux = new Float32Array(SPAN), line = new Float32Array(SPAN), again = new Float32Array(FAR + 3);
  let base = 0, ref = 0, spot = 0, found = false, fitted = 0, astray = 0, fluxAt = 0, filled = 0, timed = 0, agreed = 0, wanted = 0, sinceKick = 9, kickless = 0, build = 0, fired = -9, moved = 0, lastCount = null, decided = 0;
  const live = { loud: 0, kicks: 0, sparks: 0, before: 0, sub: 0, settled: 0 }, glided = {};  // (glided: each colour on its way, in OKLCH)
  const aimed = {}, its = {};  // (the traits before smoothing, and the song's own temper)
  // what a build and a drop are heard by (step): the bass and the floor (the bass in the song's full parts), how long
  // the floor or the kick has been gone and the bass's lowest since, and the signs of a build (the highs rising, all
  // of it louder, a roll of hats or kicks)
  const FRESH = { bass: 0, floor: 0, gone: 0, last: 0, after: 9, under: 1, low: 1, up: 0, ahead: 0, maybe: 0, kicks: 0, rise: 0, risen: 0, loud: 0, frames: 0, second: 0, seconds: 0 };
  const watch = { ...FRESH, sums: new Float32Array(3), means: new Float32Array(15) };  // (means: of the signs, a second each, the newest first)
  // the bar's first beat by ear (tally): the last two beats' sound, and per place in the bar its beats' votes
  const meter = { sum: null, last: null, frames: 0, sub: 0, lastSub: 0, kick: 0, snare: 0, since: 9, heard: 0, landed: 0, votes: new Float32Array(4), cues: [0, 1, 2, 3].map(() => ({ mean: 0, spread: 0 })) };

  // a ring's highlight (now.accent: how clear, on the frame it falls, else 0): a peak of the lows' rise (a kick) or of
  // the whole spectrum's (a strum, a snare) that stands out from its last 1.5 s as far as its strongest peaks of the
  // last seconds do, and is not small against those of the last half minute. Where the beat's clock is sure, only on
  // its beats. Never closer than half a beat (one and a half from FAST beats a minute, as the pings went before)
  const RISES = [{ floor: 0.25, near: 0.6, weight: 1 }, { floor: 0.06, near: 0.9, weight: 0.6 }].map((r) => ({ ...r, was: 0, before: 0, level: 0, top: 0, far: 0 })), FAST = 160;
  let accented = -9;
  const reset = () => {
    Object.assign(beat, { bpm: 0, period: 0.5, anchor: 0, bar: 4, down: null, lock: 0, known: false, fixed: false });
    slots.fill(0); flux.fill(0); base = ref = spot = fitted = astray = fluxAt = filled = timed = agreed = wanted = 0; found = false; sinceKick = 9; kickless = 0; build = 0; fired = -9; moved = 0; lastCount = null; decided = 0; age = 0;
    Object.assign(live, { loud: 0, kicks: 0, sparks: 0, before: 0, sub: 0, settled: 0 });
    Object.assign(watch, FRESH);
    watch.sums.fill(0); watch.means.fill(0);
    Object.assign(meter, { frames: 0, since: 9, heard: 0, landed: 0 });
    meter.votes.fill(0);
    for (const cue of meter.cues) Object.assign(cue, { mean: 0, spread: 0 });
    Object.assign(now, { hush: 0, tension: 0, drop: 0, lasers: 0, part: 0, intensity: 0.4 });
    Object.assign(loudness, { low: 0.3, high: 0.6 });
    for (const r of RISES) Object.assign(r, { was: 0, before: 0, level: 0, top: 0, far: 0 });
    accented = -9;
  };
  const seeked = () => {  // another place in the song: what was building there is gone, and its drop may come again
    accented = -9;
    build = 0; kickless = 0; fired = -9; moved = 0; lastCount = null;
    Object.assign(watch, { gone: 0, last: 0, after: 9, under: 1, low: 1, up: 0, ahead: 0, maybe: 0, rise: 0, risen: 0, frames: 0, second: 0, seconds: 0 });
    watch.sums.fill(0);
    meter.frames = 0; meter.landed = 0;
    now.tension = 0; now.drop = 0;
  };
  const lean = () => STYLES[wish.style] || {};
  const strong = () => clamp((now.intensity - 0.45) * 3.5) * clamp((now.lively - 0.35) * 4);  // (where lasers may shine)
  const replan = () => {  // each part's piece, for the song and the style chosen
    if (!saved) return;
    looks = plan(saved, lean()).looks;
    if (asked) looks = looks.map((l) => ({ ...l, look: asked }));
  };
  const paired = () => !!(now.eggs.gallop || now.eggs.macarena);  // (a dance of its own is danced by two)
  // a dance counted by hand, if this is its recording (told by the length; the ear need not find its beat then)
  const counted = (length) => {
    score = Object.entries(SCORES).find(([name, x]) => now.eggs[name] && Math.abs(length - x.length) < 1.5)?.[1].beats || null;
    now.scored = !!score;
    if (score) Object.assign(beat, { fixed: true, lock: 1, bar: 4, bpm: beat.bpm || 60 / piece(0)[2] });
  };
  // the saved values of the song, once they have come
  const take = (feel) => {
    saved = feel && feel.moods && feel.curves ? feel : null;
    now.saved = !!saved;
    curves = null; parts = []; looks = []; score = null; now.scored = false; slip = 0; zero = NaN;
    now.info = saved; now.curves = null;  // (for a theme that shows the song: static/themes.js)
    now.kinds = saved ? saved.kinds || {} : {};
    now.genre = saved ? saved.genre || "" : "";
    if (!saved) return void (feel && song && counted(song.length));  // (nothing saved of it)
    parts = saved.parts || [];
    ({ curves, looks } = plan(saved, lean()));
    now.curves = curves;
    if (saved.bpm) {
      Object.assign(beat, { bpm: saved.bpm, period: 60 / saved.bpm, known: true, bar: saved.bar || 4 });
      base = beat.period;
      if (saved.beat != null) Object.assign(beat, { anchor: saved.beat + LAG, fixed: true, lock: 1, down: saved.down != null ? saved.down + LAG : null });
    }
    if (saved.beat == null) counted(saved.length);
    // its quiet and its loud: how strong a moment is, is measured between them (a calm song has loud parts too)
    const sorted = Array.from(curves.energy).sort((x, y) => x - y);
    calmest = sorted.length ? sorted[Math.floor(0.12 * (sorted.length - 1))] / 255 : 0;
    loudest = sorted.length ? sorted[Math.floor(0.92 * (sorted.length - 1))] / 255 : 1;
    now.style = manner(now.kinds, now.genre, now.eggs);
    now.pair = paired() || saved.moods.party >= 0.85 && (saved.moods.happy >= 0.3 || (now.kinds.disco || 0) >= 0.6);
  };

  const at = (curve, t) => {  // a curve's value at this second (0-1)
    if (!curve || !curve.length) return 0;
    const i = clamp(t, 0, curve.length - 1), a = Math.floor(i), b = Math.min(a + 1, curve.length - 1);
    return (curve[a] + (curve[b] - curve[a]) * (i - a)) / 255;
  };

  // the beat's clock: the tempo (saved, or heard) and where in the beat the sound jumps (the listener's `jump`). The
  // jumps are gathered over the beat's 24 parts: the kicks pile up in one of them, whatever plays between them
  const part = (i) => slots[((i % SLOTS) + SLOTS) % SLOTS], near = (i) => part(i - 1) + part(i) + part(i + 1);
  const middle = (i) => (i + 0.5 + (part(i + 1) - part(i - 1)) / Math.max(near(i), 1e-6)) / SLOTS;  // (where around part i they pile up)
  const retime = (t, period, anew) => {  // another tempo: the beat stays where it is right now
    const place = (t - ref) / beat.period, stretch = period / beat.period;
    beat.anchor = t - (t - beat.anchor) * stretch;  // (and so does its count, else the bar's first beat moves with each new tempo)
    if (beat.down != null) beat.down = t - (t - beat.down) * stretch;
    Object.assign(beat, { period, bpm: 60 / period });
    ref = t - (place - Math.floor(place)) * period;
    if (anew) { slots.fill(0); found = false; }
  };
  // the tempo by ear: the time after which the jumps of the last seconds best repeat, and repeat again after two, three
  // and four times that time. Between 80 and 180 beats a minute, or close to the saved tempo (in hundredths of a second)
  const tempo = (from, to) => {
    let mean = 0, spread = 0;
    for (let k = 0; k < SPAN; k++) { line[k] = flux[(fluxAt + 1 + k) % SPAN]; mean += line[k] / SPAN; }  // (the oldest first)
    for (let k = 0; k < SPAN; k++) { line[k] -= mean; spread += line[k] * line[k]; }
    if (spread < 1e-6) return 0;
    for (let lag = Math.floor(from); lag <= FAR + 1; lag++) {
      let sum = 0;
      for (let k = lag; k < SPAN; k++) sum += line[k] * line[k - lag];
      again[lag] = sum / (SPAN - lag);
    }
    const at = (x) => { const i = Math.floor(x); return again[i] + (again[i + 1] - again[i]) * (x - i); };
    const fit = (period) => { let sum = 0, n = 0; for (let m = 1; m <= 4 && m * period <= FAR; m++) { sum += at(m * period); n += 1; } return sum / n; };
    let best = 0, top = 0;
    for (let period = from; period <= to; period += 0.25) {
      // (of two that fit alike the faster one; the one it has keeps a lead, else a song goes to and fro between a tempo and its half)
      const mine = beat.bpm && Math.abs(period / RATE / beat.period - 1) < 0.04, value = fit(period) * (1 - (0.1 * (period - from)) / (to - from)) * (mine ? 1.3 : 1);
      if (value > top) { top = value; best = period; }
    }
    if (top < (0.1 * spread) / SPAN) return 0;
    let sum = 0, weight = 0;  // (the middle of that peak: its top is as rough as the frames are)
    for (let period = Math.max(best - 1.5, from); period <= Math.min(best + 1.5, to); period += 0.25) { const w = Math.max(fit(period) - 0.7 * fit(best), 0); sum += w * period; weight += w; }
    return sum / weight / RATE;
  };
  // the piece of the score that plays at this time (its first beat, that one's second, a beat's length)
  const piece = (t) => {
    let i = 0;
    while (i + 2 < score.length && score[i + 1][1] <= t) i += 1;
    const [n, at] = score[i], [m, to] = score[i + 1];
    return [n, at, (to - at) / (m - n)];
  };
  const read = (t) => {  // (its beats are the clock's, `slip` later as the ear hears them)
    const [n, at, period] = piece(t - LAG - slip);
    if (period !== beat.period) { const bpm = beat.bpm; retime(t, period); beat.bpm = bpm; }
    beat.anchor = beat.down = at - n * period + LAG + slip;
  };
  // how many bars a time is after the song's first downbeat (that one stays where it was when the bar's length or place shifts a little)
  let zero = NaN;
  now.barOf = (t) => {
    if (score) { const [n, at, period] = piece(t - LAG - slip); return (n + (t - LAG - slip - at) / period) / 4; }
    const span = beat.bar * beat.period, down = beat.down ?? beat.anchor;
    zero = down + span * Math.round((zero - down) / span);
    if (!(zero < 0.95 * span && zero > -0.2 * span)) zero = down - span * Math.floor(down / span + 0.05);
    return (t - zero) / span;
  };
  const tick = (t, dt, playing) => {
    if (score) read(t);
    if (playing && !beat.fixed) {
      const i = Math.floor(t * RATE);
      if (i < fluxAt || i - fluxAt > SPAN) { flux.fill(0); fluxAt = i; filled = 0; }  // (another place in the song)
      const from = fluxAt;
      while (fluxAt < i) { fluxAt += 1; flux[fluxAt % SPAN] = 0; }
      const over = Math.max(Math.min(i - from, 5), 1);  // (it jumped somewhere since the last frame)
      for (let k = 0; k < over; k++) flux[(i - k) % SPAN] += (heard.jump || 0) / over;
      filled += dt;
      timed += dt;
      if (timed > 0.5 && filled > 4) {
        timed = 0;
        const said = beat.known ? clamp(base * RATE, 0.26 * RATE, 0.97 * RATE) : 0;  // (a saved tempo is about right: the ear only sets it exactly)
        const period = said ? tempo(0.97 * said, 1.03 * said) : tempo(SHORT, LONG);
        if (period) {
          const other = !beat.bpm || Math.abs(period / beat.period - 1) > 0.04;
          agreed = other && Math.abs(period / (wanted || 1) - 1) < 0.03 ? agreed + 1 : 0;
          wanted = period;
          if (!other || agreed >= (beat.bpm ? 7 : 2)) retime(t, other ? period : beat.period + (period - beat.period) * 0.2, other);  // (the first one once it says so three times, another after 4 s of it: on 44 songs right for 89 % of the time instead of 76, with 8 changes instead of 81)
        }
      }
    }
    if (beat.bpm && playing) {
      const fade = Math.exp(-dt / 5), place = (t - ref) / beat.period;
      for (let i = 0; i < SLOTS; i++) slots[i] *= fade;
      slots[Math.floor((place - Math.floor(place)) * SLOTS) % SLOTS] += heard.jump || 0;
      fitted += dt;
      if (fitted >= beat.period) {  // once a beat: where do they pile up, and how much of them there
        fitted = 0;
        let total = 0, top = 0;
        for (let i = 0; i < SLOTS; i++) { total += slots[i]; if (near(i) > near(top)) top = i; }
        if (beat.fixed) spot = (beat.anchor - ref) / beat.period - Math.floor((beat.anchor - ref) / beat.period);
        let mine = Math.floor(spot * SLOTS) % SLOTS;
        if (total > 0.5) {
          const share = near(mine) / total, best = near(top) / total;
          if (beat.fixed) {
            // a saved beat is only nudged. Where the kicks keep falling well beside it, it is another file's, and the ear takes over
            const off = wrap(middle(top) - spot), late = Math.abs(off) * beat.period;
            astray = late > 0.08 && best > 0.6 && share < 0.2 ? astray + 1 : 0;
            if (astray > 16) { Object.assign(beat, { fixed: false, down: null, lock: 0 }); score = null; now.scored = false; }
            else if (late < 0.06 && best > 0.3 && score) slip += 0.06 * off * beat.period;
            else if (late < 0.06 && best > 0.3) { beat.anchor += 0.06 * off * beat.period; if (beat.down != null) beat.down += 0.06 * off * beat.period; }
          } else {
            if (!found || near(top) > 1.35 * near(mine)) { spot = middle(top); mine = top; found = true; }  // (not to and fro between a kick and a bass off the beat)
            else {
              const off = wrap(middle(mine) - spot);
              spot += 0.35 * off;
            }
            spot -= Math.floor(spot);
            beat.lock = follow(beat.lock, clamp((near(Math.floor(spot * SLOTS) % SLOTS) / total - 0.125) / 0.5), 1, 2.5);
          }
        } else if (!beat.fixed) beat.lock = follow(beat.lock, 0, 1, 8);  // (no kicks for a while: it counts on, less and less sure)
        if (!beat.fixed) {
          const to = ref + spot * beat.period, by = wrap((to - beat.anchor) / beat.period) * beat.period;  // (the nearest beat to where it was)
          beat.anchor += by;
          if (beat.down != null) beat.down += by;
        }
      }
    }
    beat.pos = (t - beat.anchor) / beat.period;
    beat.count = Math.floor(beat.pos);
    beat.phase = beat.pos - beat.count;
    beat.hit = playing && lastCount !== null && beat.count === lastCount + 1;
    lastCount = beat.count;
    tally(dt, playing);
    beat.inBar = ofBar(beat.count - first());
    beat.barHit = beat.hit && beat.inBar === 0;
  };

  // where the bar begins, by ear. Each beat's sound against the beat before: a bar's first beat brings the most change
  // (in the spectrum and in the sub) and its kick hits hardest, a snare or clap falls on two and four (it counts for
  // less: many songs clap on every beat). Each place in the bar gathers its beats' scores (each cue against its last
  // 64 beats), forgetting over some 24 bars. A saved downbeat stays. Weighed on 25 songs of all kinds against a
  // downbeat tracker (madmom)
  const trusted = () => beat.fixed && (score || saved?.down != null);
  const first = () => (beat.down != null ? Math.round((beat.down - beat.anchor) / beat.period) : 0);
  const ofBar = (count) => ((count % beat.bar) + beat.bar) % beat.bar;
  const decide = () => {  // (to another first beat only when its votes are clearly ahead)
    if (trusted()) return;
    const bar = beat.bar, mine = ofBar(first());
    let top = mine;
    for (let p = 0; p < bar; p++) if (meter.votes[p] > meter.votes[top]) top = p;
    if (top !== mine && meter.votes[top] - meter.votes[mine] > 2) beat.down = beat.anchor + top * beat.period;
  };
  const landOn = (when) => {  // a drop falls on a bar's first beat: the votes turn with it (the count may have slipped in a breakdown)
    const bar = beat.bar, place = ofBar(Math.round((when - beat.anchor) / beat.period)), was = Array.from(meter.votes.subarray(0, bar));
    let top = 0;
    for (let p = 1; p < bar; p++) if (was[p] > was[top]) top = p;
    for (let p = 0; p < bar; p++) meter.votes[(p + place - top + bar) % bar] = was[p];
    beat.down = beat.anchor + place * beat.period;
  };
  const tally = (dt, playing) => {
    const n = heard.raw.length;
    if (!meter.sum) { meter.sum = new Float32Array(n); meter.last = new Float32Array(n); }
    if (!playing || !beat.bpm) return;
    if (beat.hit) {
      if (meter.frames > 2) {  // (the beat that just ended, against the one before it)
        let change = 0;
        for (let c = 0; c < n; c++) { const v = meter.sum[c] / meter.frames; change += Math.abs(v - meter.last[c]) / n; meter.last[c] = v; }
        const sub = meter.sub / meter.frames, cues = [change, Math.abs(sub - meter.lastSub), meter.kick, -meter.snare], WEIGHTS = [1, 1, 1.5, 0.5];
        meter.lastSub = sub;
        meter.heard += 1;
        let score = 0;
        for (let k = 0; k < cues.length; k++) {
          const cue = meter.cues[k], a = 1 / Math.min(meter.heard, 64);
          cue.mean += (cues[k] - cue.mean) * a;
          cue.spread += ((cues[k] - cue.mean) ** 2 - cue.spread) * a;
          score += WEIGHTS[k] * clamp((cues[k] - cue.mean) / Math.sqrt(cue.spread + 1e-9), -4, 4);
        }
        for (let p = 0; p < 4; p++) meter.votes[p] *= Math.exp(-1 / 96);
        if (meter.heard > 8) meter.votes[ofBar(beat.count - 1)] += score;
        if (meter.heard > 24) decide();
      }
      meter.sum.fill(0);
      meter.frames = 0; meter.sub = 0; meter.kick = 0; meter.snare = 0; meter.since = 0;
    }
    meter.since += dt;
    meter.frames += 1;
    meter.sub += heard.sub;
    for (let c = 0; c < n; c++) meter.sum[c] += heard.raw[c];
    if (meter.since < 0.12) {  // (the hits: the kick's jump, and the snare as new sound at 1.5 to 5 kHz of the listener's 36 Hz to 15 kHz)
      let snare = 0;
      const a = Math.round(0.62 * n), b = Math.round(0.82 * n);
      for (let c = a; c < b; c++) snare += heard.struck[c] / (b - a);
      meter.kick = Math.max(meter.kick, heard.jump || 0);
      meter.snare = Math.max(meter.snare, snare);
    }
  };

  // the picture's own colours as light on the dark (OKLCH aims): the colour that leads it (by its share, a vivid one
  // counting more and a dark one less, a small one more than its size), a second and a third (other hues where it has
  // them, else its white and grey as silver, else a near shade), each with its share. They are as light or dark and as
  // muted or vivid as in the picture, its light parts tint the white, its dark parts the water. A picture without
  // colour gives its tint, restrained. The mood only picks between colours that count alike, and nudges them
  const painted = (wanted, mood, style, pale) => {
    const t = traits, near = (h) => Math.max(0, ...wanted.map((x) => Math.min(x.w, 1) * Math.max(0, 1 - Math.abs(turn(x.h, h)) / 70)));
    const tint = [cover.light, cover.dark].find((x) => x && x.C > 0.008) || { C: 0.008, h: BLUE };
    const coloured = cover.found.filter((c) => c.C >= 0.04 && c.L > 0.12).map((c) => ({ ...c, score: Math.sqrt(c.w) * clamp(c.C / 0.09, 0.45, 2.2) * clamp((c.L - 0.05) / 0.25, 0.3, 1) * (1 + 0.3 * near(c.h)) }));
    coloured.sort((x, y) => y.score - x.score);
    // (its white and grey: silver lines. Its black counts half, as the dark between them)
    const greys = cover.found.filter((c) => c.C < 0.04), lights = greys.filter((c) => c.L > 0.45), grey = greys.reduce((sum, c) => sum + c.w * (c.L > 0.45 ? 1 : 0.5), 0);
    const whites = lights.reduce((sum, c) => sum + c.w, 0), white = whites ? lights.reduce((sum, c) => sum + c.w * c.L, 0) / whites : 0.8;
    const silver = grey > 0 && { L: white, C: Math.min(tint.C, 0.03), h: tint.h, score: 0.45 * Math.sqrt(grey) };
    const apart = (x, y) => Math.abs(turn(x.h, y.h)) >= 28 || (Math.min(x.C, y.C) < 0.07 && Math.max(x.C, y.C) > 2 * Math.min(x.C, y.C));
    let a, b, c;
    if (!coloured.length) {
      const L = Math.max(white, 0.8), C = clamp(1.3 * tint.C, 0.012, 0.05);
      a = { L: L - 0.05, C, h: tint.h, score: 0.6 };
      b = { L: L + 0.08, C: 0.5 * C, h: tint.h, score: 0.4 };
    } else {
      a = coloured[0];
      const others = [...coloured.slice(1), silver].filter((x) => x && apart(x, a)).sort((x, y) => y.score - x.score);
      b = others[0] || { L: a.L + 0.15, C: 0.6 * a.C, h: a.h + (mood && turn(a.h, mood.h) < 0 ? -14 : 14), score: 0.3 * a.score };
      c = others.find((x) => x !== b && apart(x, b) && (x === silver || x.C >= 0.06) && x.score >= 0.2 * a.score);
    }
    const sum = a.score + b.score + (c ? c.score : 0), wb = Math.max(b.score / sum, 0.18), wc = c ? Math.max(c.score / sum, 0.08) : 0;
    const lift = 0.02 * t.happy - 0.03 * t.sad + 0.1 * cover.L, more = pale * (1 + 0.08 * t.aggressive - 0.06 * t.relaxed - 0.06 * t.sad);
    // (lighter, to shine on the dark, and a little purer, as the lines are dimmed: a dark colour keeps its depth, a
    // vivid one goes as near as the screen still shows it all, else where it is most vivid. A yellow is never dark,
    // and leans to gold: dimmed, a greenish one turns olive)
    const room = (L, h) => { let lo = 0, hi = 0.4; for (let i = 0; i < 7; i++) { const mid = (lo + hi) / 2; if (shown(L, mid, h)) lo = mid; else hi = mid; } return lo; };
    const light = (x) => {
      const h = x.h - 12 * sun(x.h) * clamp(x.C / 0.08), floor = 0.6 + 0.22 * sun(h), C = Math.min(Math.max(1.2 * x.C, 0.012) * (1 + 0.6 * clamp((0.45 - x.L) / 0.3)) * more, 0.23);
      const up = Math.max(0.5 + 0.34 * x.L + lift + 0.1 * sun(h) * clamp(C / 0.08), floor);
      let L = -1, most = 0;
      for (let y = floor; y <= 0.93; y += 0.02) if (shown(y, C, h) && (L < 0 || Math.abs(y - up) < Math.abs(L - up))) L = y;
      if (L < 0) for (let y = floor; y <= 0.93; y += 0.02) { const r = room(y, h); if (r > most) { most = r; L = y; } }
      const edge = 0.96 * room(L, h);  // (a style's colourfulness on what the screen shows, a little inside its edge)
      return [L, Math.min(Math.min(C, edge) * style, edge), h];
    };
    const quiet = clamp(cover.vivid / 0.1, 0.2, 1), third = c ? light(c) : light(b), coloured3 = c && c !== silver;
    const deep = cover.dark && cover.dark.C > 0.012 ? cover.dark : { C: 0.012, h: a.h }, amber = sun(deep.h), water = (L, C) => [L, C * (1 - 0.4 * amber) * pale, deep.h - 40 * amber];
    return {
      a: light(a), b: light(b), c: third, hot: [0.95, clamp(0.5 * tint.C, 0.006, 0.04) * pale, tint.h],
      lead: coloured3 ? [0.86, Math.max(third[1], 0.1 * more), third[2]] : [0.86, 0.16 * quiet * more * style, b.h + clamp(0.8 * turn(a.h, b.h), -60, 60)],
      below: water(0.085 + 0.05 * cover.L, clamp(0.5 * deep.C, 0.008, 0.045)), above: water(0.15 + 0.07 * cover.L, clamp(0.75 * deep.C, 0.012, 0.065)),
      shares: [1 - wb - wc, wb, wc], mixed: 1,
    };
  };
  // the colours: the picture's own (painted), or the hues the mood stands for, or their own
  const tones = (dt) => {
    const t = traits, k = now.kinds, wanted = [];
    const add = (h, w) => {
      if (w < 0.08) return;
      const near = wanted.find((x) => Math.abs(turn(x.h, h)) < 40);
      if (near) { near.h = (near.h + (turn(near.h, h) * w) / (near.w + w) + 360) % 360; near.w += w; } else wanted.push({ h, w });
    };
    add(MOOD_HUES.aggressive, 1.2 * Math.max(t.aggressive - 0.2, 0));
    add(MOOD_HUES.happy, 1.2 * Math.max(t.happy - 0.2, 0));
    add(MOOD_HUES.glad, 0.6 * t.party * t.happy);
    add(MOOD_HUES.relaxed, 1.2 * Math.max(t.relaxed - 0.25, 0));
    add(MOOD_HUES.sad, 1.5 * Math.max(t.sad - 0.1, 0));
    for (const name of KINDS) add(KIND_HUES[name], 0.5 * (k[name] || 0));
    wanted.sort((x, y) => y.w - x.w);
    const mood = wanted[0], other = wanted[1], pictured = wish.colour === "cover" && cover.found.length > 0;
    let a = mood ? mood.h : BLUE, b = other ? other.h : mood ? mood.h + 40 : TEAL;
    if (!now.saved && !wanted.length) { a = BLUE; b = TEAL; }
    if (named != null && wish.colour === "cover") { b = Math.abs(turn(named, a)) >= 45 ? a : named + 55; a = named; }
    if (now.eggs.rainbow && wish.colour === "cover") { a += age * 14; b += age * 14; }
    const dark = clamp(t.hard * 1.2), pale = now.eggs.black ? 0.25 : 1, vivid = (VIVID[wish.style] || 1) * pale;
    const rate = age < 1.5 ? 0.05 : 2.5;  // (a new song has its colours at once, then they glide)
    let la = 0.74 + 0.03 * t.happy - 0.05 * t.sad - 0.06 * dark, ca = (0.15 + 0.03 * t.aggressive + 0.04 * dark - 0.05 * t.sad - 0.02 * t.relaxed) * vivid;
    let lb = 0.8 + 0.06 * dark, cb = (0.13 - 0.04 * t.sad - 0.08 * dark) * vivid;  // (a hard song: its colour against steel)
    const own = wish.colour === "own" ? wish.own : [];
    if (own.length) {  // their own colours: as they are, but light enough to shine on the dark. Three or more go round slowly
      const n = own.length, stop = (x) => { const i = Math.floor(x), f = x - i, p = own[((i % n) + n) % n], q = own[(((i + 1) % n) + n) % n]; return [p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f, p[2] + turn(p[2], q[2]) * f]; };
      along += dt * (1 / 40 + 0.05 * now.drop);
      const first = n > 2 ? stop(along * n) : own[0], second = n > 2 ? stop(along * n + 1) : n > 1 ? own[1] : [own[0][0] + 0.06, own[0][1] * 0.8, own[0][2] + 35];
      [la, ca, a] = [clamp(first[0], 0.62, 0.9), Math.min(first[1], 0.3), first[2]];
      [lb, cb, b] = [clamp(second[0], 0.62, 0.92), Math.min(second[1], 0.3), second[2]];
    }
    // (yellow is a colour only where it is light, and a mud where it is dark: lighter there, the dark around it more of an amber)
    const aim = pictured ? painted(wanted, mood, VIVID[wish.style] || 1, pale) : {
      a: [la + 0.12 * sun(a), ca, a], b: [lb + 0.08 * sun(b), cb, b], hot: [0.95, 0.045 * pale, b],
      lead: [0.85, 0.16 * pale, b + clamp(0.8 * turn(a, b), -60, 60)],  // (the melody: one step on from the first colour past the second)
      below: [0.11, 0.03 * pale * (1 - 0.4 * sun(a)), a - 40 * sun(a)], above: [0.185, 0.045 * pale * (1 - 0.4 * sun(a)), a - 40 * sun(a)], shares: [0.5, 0.5, 0], mixed: 0,
    };
    if (pictured && named != null) {  // (a colour in the title leads, the picture's first follows)
      const first = aim.a[2];
      aim.a = [Math.max(aim.a[0], 0.74 + 0.12 * sun(named)), Math.max(aim.a[1], 0.14 * pale), named];
      aim.b[2] = Math.abs(turn(named, first)) >= 45 ? first : named + 55;
    }
    if (pictured && now.eggs.rainbow) for (const name of ["a", "b", "c", "lead"]) aim[name][2] += age * 14;
    aim.c ??= aim.b;
    const p = now.palette, ease = 1 - Math.exp(-dt / rate);
    for (const name of ["a", "b", "c", "hot", "lead", "below", "above"]) {
      const [L, C, h] = aim[name], g = (glided[name] ??= [L, C, h]);
      g[0] += (L - g[0]) * ease; g[1] += (C - g[1]) * ease; g[2] = (g[2] + turn(g[2], h) * ease + 360) % 360;
      p[name] = colour(g[0], g[1], g[2]);
    }
    for (let i = 0; i < 3; i++) p.shares[i] += (aim.shares[i] - p.shares[i]) * ease;
    p.mixed += (aim.mixed - p.mixed) * ease;
    p.warm = colour(0.78, 0.15, now.weather === "storm" ? 75 : 50);
  };

  const accent = (t, dt, playing) => {
    const sure = beat.lock > 0.5;
    let clear = 0;
    RISES.forEach((r, k) => {
      const x = (k ? heard.burst : heard.punch) || 0, peak = r.was > r.before && r.was >= x ? r.was : 0;  // (the frame before was the top)
      r.before = r.was; r.was = x;
      if (peak > r.floor) {
        const most = Math.max(r.top, (sure ? r.near : Math.max(r.near, 0.8)) * r.far);
        clear = Math.max(clear, r.weight * clamp((peak - r.level) / Math.max(most - r.level, 1e-3)));
        r.top = Math.max(r.top, peak); r.far = Math.max(r.far, peak);
      }
      r.level = follow(r.level, x, dt, 1.5);
      r.top *= Math.exp(-dt / 3); r.far *= Math.exp(-dt / 30);
    });
    const period = beat.bpm ? beat.period : 0.5, racing = beat.bpm >= FAST, least = sure ? 0.45 : 0.6;
    const off = wrap(beat.pos) * period, onBeat = !sure || (off > -0.05 && off < 0.07), apart = t - accented > period * (racing ? 1.5 : sure ? 0.5 : 0.7);
    if (!playing || clear < least || !onBeat || !apart) return 0;
    accented = t;
    return 0.35 + 0.65 * clamp((clear - least) / (0.9 - least));
  };

  const step = (dt, clock) => {
    const t = clock.time || 0, playing = !clock.paused, off = Math.abs(t - was - (playing ? dt : 0)), steady = playing && off < 0.4;
    was = t;
    if (off > 1) seeked();  // (a frame late by more than its 0.1 s is a seek too)
    moved += playing ? dt : 0;
    now.fresh = age === 0 && !!song;
    now.dropped = false;
    if (playing) age += dt;
    sinceKick = heard.beat ? 0 : sinceKick + (playing ? dt : 0);
    const pace = 1 - Math.exp(-dt / clamp(age * 0.5, 1.5, 10)), rate = (on) => (on ? 1 / Math.max(dt, 0.004) : 0);
    live.loud += (heard.loud - live.loud) * pace;
    live.kicks += (rate(heard.beat) - live.kicks) * pace;
    live.sparks += (rate(heard.sparked) - live.sparks) * pace;
    tick(t, dt, playing);
    now.accent = accent(t, dt, playing);
    // the floor: the bass in the song's full parts (it rises with them at once and sinks over some three minutes, over
    // ten while it is gone). It is gone where the bass is some 16 dB under it (back within 10 dB), or where the kick is
    // gone: a build grows there, and the drop is where it comes back
    const w = watch, had = live.kicks > 0.7 || beat.known;
    kickless = had && playing && heard.loud > 0.12 ? (sinceKick > Math.max(2.2, 4.5 * beat.period) ? kickless + dt : 0) : 0;
    w.bass = follow(w.bass, heard.sub, dt, 0.4);
    w.floor = follow(w.floor, w.bass, dt, w.bass > w.floor ? 0.5 : w.gone > 0 ? 600 : 180);
    const out = (w.floor > 0.3 && w.bass < w.floor - (w.gone > 0 ? 0.2 : 0.33)) || kickless > 0;
    if (playing) {
      if (out && heard.loud > 0.05) { w.gone += dt; w.after = 0; }
      else if (w.gone > 0) { w.last = w.gone; w.gone = 0; w.after = 0; }
      else w.after += dt;
    }
    const span = w.gone || (w.after < 0.5 ? w.last : 0);  // (how long it was gone: the drop may be heard a moment after)
    w.under = span > 0 ? Math.min(w.under, heard.sub) : 1;
    w.low = w.gone > 0 ? Math.min(w.low, w.bass) : 1;
    const bars = (n) => n * beat.bar * beat.period;
    w.up = w.gone > 0 && w.bass > w.low + 0.3 ? w.up + dt : 0;
    const landed = w.up > bars(1);  // (some of the bass back for a bar, 15 dB or more: a quieter part of its own, no build)
    // the signs of a build, each for four seconds on end: the highs rising (a riser, a filter opening), all of it
    // growing louder, hats rolling faster. And kicks rolling faster than the beat. (Not a sound growing brighter: it
    // does so as the bass leaves)
    let highs = 0;
    for (let c = Math.round(0.75 * heard.raw.length); c < heard.raw.length; c++) highs += heard.raw[c] / (0.25 * heard.raw.length);
    const signs = [highs, heard.loud, rate(heard.sparked)], SCALES = [0.02, 0.02, 1], K = signs.length;
    if (playing) {
      for (let k = 0; k < K; k++) w.sums[k] += signs[k];
      w.frames += 1;
      w.second += dt;
      if (w.second >= 1) { w.means.copyWithin(K, 0, 4 * K); for (let k = 0; k < K; k++) w.means[k] = w.sums[k] / w.frames; w.sums.fill(0); w.frames = 0; w.second = 0; w.seconds += 1; }
    }
    const steps = (k) => { let least = 9; for (let s = 0; s < 4; s++) least = Math.min(least, w.means[s * K + k] - w.means[(s + 1) * K + k]); return least; };
    w.kicks = follow(w.kicks, rate(heard.beat), dt, 1);
    let rise = beat.bpm ? clamp((w.kicks * beat.period - 1.4) / 0.6) : 0;
    if (w.seconds >= 5) for (let k = 0; k < K; k++) rise = Math.max(rise, clamp(steps(k) / SCALES[k]));
    w.rise = w.gone > 0 ? rise : 0;
    w.risen = Math.max(w.rise, w.risen * Math.exp(-dt / 4));
    // how much the bass came back against its lowest since the floor went, or how much louder it all got against the
    // last seconds: a drop is one only when it is heard (the bass some 10 to 28 dB up, or all of it 3 to 11 dB)
    live.settled = steady ? live.settled + dt : 0;
    const back = Math.max((heard.sub - Math.min(w.under, live.sub) - 0.2) / 0.35, (heard.loud - live.before - 0.08) / 0.24);
    const louder = live.settled > 0.5 ? clamp(back) : 0;  // (not as a song starts, nor right after a seek)
    const settle = 1 - Math.exp(-dt / (live.settled > 1 ? 3 : 0.1));
    live.before += (heard.loud - live.before) * settle;
    live.sub += (heard.sub - live.sub) * settle;

    // the moods right now
    let quiet = 0, ahead = 0, near = false;
    if (saved) {
      for (const name of MOODS) aimed[name] = 0.35 * saved.moods[name] + 0.65 * at(curves[name], t);
      aimed.energy = 0.6 * at(curves.energy, t) + 0.4 * heard.loud;
      let i = 0;
      while (i + 1 < parts.length && parts[i + 1][0] <= t) i += 1;
      now.part = i;
      if (looks[i] && age > 0) { now.look = looks[i].look; now.lasers = follow(now.lasers, clamp((looks[i].lasers - 0.45) * 4) * strong(), dt, 1.5); }
      // (where the floor is gone, the next part may bring the drop. A part that begins two bars or more after the
      // floor went is the build: it grows over its last eight bars. Elsewhere the signs of one alone let it grow over
      // the last four bars before a part. It holds till the floor comes back. The parts' energies say little of a
      // drop, and a drop comes only where a part begins)
      if (i + 1 < parts.length && w.gone > 0 && !landed) {
        const start = parts[i][0], next = parts[i + 1][0], from = Math.max(start, next - bars(8));
        if (start > t - w.gone + bars(2)) ahead = t >= from ? 0.4 + 0.6 * clamp((t - from) / (next - from)) : 0;
        else ahead = clamp(1 - (next - t) / Math.min(bars(4), 8, 0.6 * (next - start))) * w.risen;
      }
      w.ahead = w.gone > 0 && !landed ? Math.max(ahead, w.ahead) : 0;
      ahead = w.ahead;
      near = Math.abs(t - parts[i][0]) < 1.25 || (i + 1 < parts.length && parts[i + 1][0] - t < 1.25);
      quiet = clamp((0.38 - at(curves.energy, t)) * 3.5) * (sinceKick < 1.6 * beat.period && heard.low > 0.35 ? 0.3 : 0.85);  // (less so while a kick goes on)
    } else {
      // by ear: a steady beat and how full and loud the sound is stand in for the model's moods
      const bpm = beat.bpm || 0, lock = beat.lock, full = heard.full, k = now.kinds;
      aimed.relaxed = clamp(1.3 - 0.5 * live.kicks - 1.2 * Math.max(full - 0.2, 0) - Math.max(live.loud - 0.6, 0));
      aimed.party = clamp(0.6 * lock + 0.25 * live.kicks) * clamp(1.3 * live.loud);
      aimed.dance = clamp(0.7 * lock + 0.15 * live.kicks);
      // (a steady beat's tempo says what kind of night it is: slow and nodding, a dance floor, a rave, or hard and fast)
      // (but a tempo alone is no rave: only a loud, full sound with a steady kick makes one)
      const sure = clamp((lock - 0.3) / 0.3), band = (lo, hi) => clamp((bpm - lo) / 6) * clamp((hi - bpm) / 6) * sure;
      const club = clamp((live.loud - 0.35) * 4) * clamp((full - 0.3) * 4) * clamp(live.kicks - 0.8);
      k.hard = clamp((bpm - 148) / 6) * sure * clamp((full - 0.45) * 4) * club;
      k.rave = 0.8 * band(132, 152) * club;
      k.dance = Math.max(band(98, 136), 0.65 * k.rave);
      k.hiphop = bpm ? clamp((98 - bpm) / 6) * sure : 0;
      aimed.aggressive = Math.max(clamp((full - 0.4) * 2.2) * clamp((bpm - 118) / 40) * lock + 0.3 * clamp((full - 0.5) * 3), 0.75 * k.hard);
      aimed.happy = 0.35;
      aimed.sad = 0.25 * aimed.relaxed;
      aimed.voice = 0.5;
      aimed.energy = clamp(0.55 * live.loud + 0.2 * live.kicks);
      k.calm = aimed.relaxed;
      decided += playing ? dt : 0;
      if (age > 7 && decided > (now.look === "gyro" ? 1.5 : 12)) {  // (it listens a while before it decides, and stays with it)
        const scores = fits(aimed, k), here = asked || best(scores, now.look, lean());
        if (here !== now.look) { now.look = here; decided = 0; }
        now.lasers = follow(now.lasers, clamp((scores.lasers + (lean().lasers || 0) - 0.45) * 4) * strong(), dt, 3);
        now.style = manner(k, "", now.eggs);
        now.pair = paired() || aimed.party > 0.85;
      }
    }
    const pull = 1 - Math.exp(-dt / (age < 1.5 ? 0.1 : 2));
    for (const name of [...MOODS, "energy"]) traits[name] += (aimed[name] - traits[name]) * pull;
    traits.hard = (now.kinds.hard || 0) * (0.45 + 0.55 * traits.aggressive);
    traits.trip = now.kinds.psy || 0;

    // a quiet stretch, a drop building, the drop. While the floor is gone the build grows with the signs of one,
    // while the kick is gone too, and in a sudden quiet after two bars (the pause before the drop). Without them it
    // fades slowly, never under what the time without the floor gives (a third at most). The drop: the floor back
    // with a kick (within some 10 dB of the song's full bass) and heard, after two bars without it (or less right
    // after a seek into such a stretch), where a part begins (and on a saved bar's first beat). By ear, after four
    // bars without it, at once after a build, else only when the bass is still there a beat later: a single boom in
    // a breakdown sounds like a drop at first. Not where some of the bass has been back for a while
    const pause = w.gone > bars(2) && heard.loud < w.loud - 0.12, grow = 0.12 * w.rise + (pause ? 0.5 : 0) + (kickless > 0 ? 0.05 + 0.03 * live.sparks : 0);
    w.loud = follow(w.loud, heard.loud, dt, 3);
    build = w.gone > 0 && !landed ? clamp(build + dt * (grow - 0.03 * (1 - w.risen)), Math.min(0.005 * w.gone, 0.3), 1) : follow(build, 0, dt, landed ? 1.5 : 0.6);
    const ready = span >= Math.max(3, bars(2)) || (span >= 0.75 && span >= moved - 1), parted = saved && parts.length > 1;
    const heardBack = sinceKick < 0.4 && heard.low > 0.5 && heard.sub > w.floor - 0.2 && louder >= 0.25;
    let when = t;
    if (steady && t - fired > 5 && ready && heardBack && !w.maybe && !landed) {
      if (parted && near && (!trusted() || (beat.inBar === 0 && beat.phase < 0.5) || (beat.inBar === beat.bar - 1 && beat.phase > 0.8))) now.dropped = true;
      else if (!parted && span >= bars(4)) { if (build >= 0.35) now.dropped = true; else w.maybe = t; }
    }
    if (w.maybe && t - w.maybe > 1.25 * beat.period) {
      if (steady && heard.sub > w.floor - 0.25) { now.dropped = true; when = w.maybe; }
      w.maybe = 0;
    }
    if (now.dropped) {
      fired = t; build = 0; kickless = 0; w.gone = w.last = 0; now.drop = louder;
      if (!trusted()) { landOn(when); meter.landed = when; }
    }
    if (meter.landed && t - meter.landed > bars(2)) { landOn(meter.landed); meter.landed = 0; }  // (again once the beat is found after the breakdown)
    if (t - fired < 0.6) now.drop = Math.max(now.drop, louder);  // (as big as the jump grows in its first moments)
    now.drop *= Math.exp(-dt / 2.2);
    now.tension = follow(now.tension, Math.max(ahead, build), dt, 0.35);
    now.hush = follow(now.hush, Math.max(quiet, kickless > 0 ? 1 : 0, playing ? 0 : 0.7) * (1 - now.tension * 0.5), dt, 1.2);
    // how strong this moment is within the song (0-1): its energy between the song's quiet and loud, and how loud it
    // sounds against the last half minute. It leaps with a drop and sinks with a hush
    const drift = 1 - Math.exp(-dt / 30), loud = heard.loud;
    loudness.low = loud < loudness.low ? follow(loudness.low, loud, dt, 2) : loudness.low + (loud - loudness.low) * drift;
    loudness.high = loud > loudness.high ? follow(loudness.high, loud, dt, 0.5) : loudness.high + (loud - loudness.high) * drift;
    const sounds = clamp((loud - loudness.low) / Math.max(loudness.high - loudness.low, 0.12));
    const strength = saved ? 0.6 * clamp((at(curves.energy, t) - calmest) / Math.max(loudest - calmest, 0.08)) + 0.4 * sounds : 0.7 * sounds + 0.3 * clamp(live.kicks / 2);
    const intensity = clamp(Math.max(strength, now.drop) * (1 - 0.6 * now.hush) + 0.25 * now.tension), slow = Math.sqrt(now.temper.lag);  // (a calm style follows it more slowly)
    now.intensity = follow(now.intensity, playing ? intensity : 0.2, dt, (intensity > now.intensity ? 0.3 : 1.4) * slow);
    // how lively the picture is and its temper: the song's own (a party, a dance, its anger, against its calm), or the style's
    const m = traits, own = clamp(0.15 + 0.5 * m.party * m.dance + 0.25 * m.aggressive + 0.25 * m.energy - 0.35 * m.relaxed * (1 - m.party) - 0.2 * m.sad);
    now.lively = follow(now.lively, lean().lively ?? own, dt, age < 1.5 ? 0.1 : 2);
    const temper = lean().temper || tempered(its, own);
    for (const k in temper) now.temper[k] = follow(now.temper[k], temper[k], dt, age < 1.5 ? 0.1 : 2);
    tones(dt);
  };

  // a new song: `info` has its names, its picture's address and (a promise of) its saved feel
  const next = (info) => {
    if (song && info && song.key === info.key && song.v === info.v) return;
    song = info;
    now.song = info;  // (which song: a theme starts over with each)
    reset();
    take(null);
    cover = { found: [], vivid: 0 };
    if (!info) return;
    const title = (info.title || "").toLowerCase(), eggs = {};
    for (const [name, word] of Object.entries(WORDS)) if (word.test(title)) eggs[name] = true;
    const day = new Date(), month = day.getMonth() + 1, date = day.getDate();
    if (month === 12 && date <= 26) eggs.hat = true;
    if (month === 12 && date >= 24 && date <= 26) eggs.snow = true;
    now.fireworks = (month === 12 && date === 31 && day.getHours() >= 20) || (month === 1 && date === 1 && day.getHours() < 6);
    now.eggs = eggs;
    now.weather = ["storm", "rain", "snow", "embers", "stars"].find((w) => eggs[w]) || "";
    named = null;
    for (const [word, h] of NAMED) if (named == null && word.test(title)) named = h;
    now.seed = hash(info.key || title);
    asked = eggs.cubes ? "cubes" : DANCED.some((name) => eggs[name]) ? "dancers" : "";  // (a title that asks for a piece gets it)
    now.look = asked || "gyro";
    now.style = manner({}, "", eggs);
    now.pair = paired();
    Promise.resolve(info.saved).then((feel) => { if (song === info) { take(feel); if (asked) looks = looks.map((l) => ({ ...l, look: asked })); } }).catch(() => {});
    // the picture's pixels, made small by player.js off the main thread (a big cover drawn whole on a canvas took
    // some 25 ms of a frame), else here. A preview's picture from elsewhere gives them where its site allows
    const gather = (px) => slowly(colours(px), (found) => { if (song === info) cover = found || { found: [], vivid: 0 }; });
    Promise.resolve(info.pixels).then((px) => {
      if (px?.length === 4 * SIDE * SIDE) return gather(px);
      if (!info.cover || song !== info) return;
      const image = new Image();
      image.crossOrigin = "anonymous";
      image.onload = () => { try { gather(pixels(image)); } catch (e) {} };
      image.src = info.cover;
    }, () => {});
  };

  // the listener's choice on the stage: a style ("", calm, lively, intense) and the colours (cover, mood, own with
  // one to three colours as #rrggbb)
  const want = (choice) => {
    const style = choice.style in STYLES ? choice.style : "", colour = ["mood", "own"].includes(choice.colour) ? choice.colour : "cover";
    const own = (choice.own || []).filter((c) => /^#[0-9a-f]{6}$/i.test(c)).slice(0, 3).map((c) => lch(...[1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16) / 255)));
    const restyled = style !== wish.style;
    Object.assign(wish, { style, colour: colour === "own" && !own.length ? "cover" : colour, own });
    if (restyled) replan();
    return { ...wish };
  };

  return { now, song: next, step, live, want };
}
