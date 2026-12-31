// The stage's visualizer: what plays, drawn as a sounding. Frequencies ring the fountain (bass at the sides, treble in
// front and behind), each ring a moment travelling outwards. Held notes, hits, the lead and beats are drawn as layers
// on the rings. The piece in the middle answers the bands, the wave around it the two sides. Colours, shapes and
// weather follow the song's feel (feel.js). Everything is light added up, drawn by the GPU from a few small textures.
// - the spectrum: the rings of the fountain. Each ring is one moment of the song, its height the level along the
//   frequencies (bass at the sides, treble in front and behind). It is born at the fountain's top, the moment as
//   it sounds, falls outwards to the floor and travels on like an echo. The rings' own heights tell how strong a
//   moment is: the fountain's top moves only a little
// - the layers on the rings: held notes (keys, a voice, pads, the bass line) in the song's colours, hits whiter
//   and sharper, the lead (the melody) a little higher and in a colour of its own, so it draws its line outwards
// - a beat: the ring of that moment is a brighter, wider one, a ping, and the piece in the middle answers it
// - lows, mids, highs and the eight bands: the piece in the middle, each in its own way (static/figures.js)
// - highs also: the drifting specks light up and glitter
// - the wave itself: the ring around the middle, the left side's on the left, the right side's on the right
// - loudness: the glow behind it all, how bright the rings are, how close the view is. How strong the moment is
//   within the song (feel.js: intensity) lifts the fountain, brightens it all and moves the pieces more
// - its colour (dull or bright sound): the rings and the glow go from the song's first colour to its second. A
//   picture's colours instead each take their share of the rings and specks, and a bright sound moves a ring on
// What stands in the middle, the colours, the floor's shape and the weather follow the song's feel
// (static/feel.js): its moods and kind as an audio model heard them, or as worked out from the sound.
// Everything is lines and points whose light adds up, drawn by the graphics card from a few small textures:
// a frame costs the browser a spectrum, two waves and seven draw calls. The picture is drawn smaller when frames

const COLS = 64, ROWS = 40, SEGS = 256, WAVE = 256, SPECKS = 900, STROKES = 6000;
const F_LOW = 36, F_HIGH = 15000;
const WIDE = 80;                     // columns from 20 Hz to 20 kHz (the Lab theme's spectrum, themes.js)
const FLOOR = -70, RANGE = 50;
const TILT = 4.5;                    // dB an octave that highs are raised by (music falls about that much)
const UNSEEN_MS = 60000;  // out of sight this long, a theme gives the graphics card's memory back
const BACK_MS = 4000;  // a lost drawing not given back by then gets a new canvas
// The drawing's quality: 1 is a picture of up to two pixels per point, `least` the lowest. It follows the time a frame
// takes (part: how much of it the drawing may use, up: below which share it may get better)
const QUALITY = { least: 0.4, step: 0.85, pixels: 3.7e6, sharp: 3, part: 0.78, up: 0.62 };
// Where that time is not known (phones, Firefox, Safari) the quality moves along these steps, dearest first: the scale,
// and of how many frames one is drawn. Fewer frames come before a coarse picture
const STEPS = [[1.5, 1], [1.25, 1], [1, 1], [0.85, 1], [0.7, 1], [1, 2], [0.85, 2], [0.7, 2], [0.55, 2]], DIM = [[0.75, 1], [0.6, 1], [0.45, 1]];
// Low performance mode: a capped scale and pixel ratio, and every other frame of a usual screen (gap: ms between two
// drawings). It is asked for (parts.slow) where the scale falls to `from`, on a phone where nothing else helps
const LIGHT = { gap: 23, from: 0.55, settled: 3, ...(matchMedia("(pointer: coarse)").matches ? { most: 0.75, dpr: 2 } : { most: 0.6, dpr: 1.25 }) };
// what the picture is made of, per piece in the middle (LOOKS: what differs from BASE). Values follow their aim over a
// second or two
const BASE = {
  rate: 24, spread: 0.27, gain: 1, sharp: 0, sides: 6, poly: 0, twist: 0, bowl: 0, steps: 0, ringLit: 1,
  jet: 0.5, start: 2.1, reach: 0.095,
  waveY: 1.75, waveR: 1.5, waveSwing: 0.5, waveLit: 1,
  rise: 0.014, swirl: 0.04, wobble: 0, size: 1, streak: 0, hollow: 0, lit: 0.07, glitter: 1,
  camH: 4.1, camFar: 9.6, camSpeed: 0.04, aimY: 1.05,
};
const LOOKS = {  // (in the order of the panel's list, _player.html)
  gyro: {},
  dancers: { jet: 0.2, start: 2, waveY: 0.06, waveR: 1.8, waveSwing: 0.2, camH: 3.7, camFar: 9.2, aimY: 0.95 },
  bloom: { rate: 18, gain: 0.9, jet: 0.33, start: 2.2, reach: 0.11, ringLit: 1.4, waveY: 0.06, waveR: 2.05, waveSwing: 0.2, waveLit: 0.6, size: 1.3, lit: 0.1, glitter: 0.6,
    camH: 3.4, camFar: 8.6, aimY: 1.5 },
  orbit: { twist: 0.3, jet: 0.4, start: 2, waveY: 0.06, waveR: 2.7, waveSwing: 0.2, waveLit: 0.5, rise: 0.006, swirl: 0.09, glitter: 1.2, camH: 4.4, camFar: 10, aimY: 1.75 },
  speaker: { sides: 4, poly: 0.3, sharp: 0.35, gain: 1.1, jet: 0.5, start: 2, waveY: 0.06, waveR: 2.3, waveSwing: 0.2, camH: 4.3, camFar: 9.9, aimY: 1.85 },
  chains: { poly: 0.85, sharp: 0.6, jet: 0.4, start: 2, waveY: 0.06, waveR: 1.7, waveSwing: 0.2, camH: 4.2, camFar: 9.7, aimY: 1.7 },
  mandala: { twist: 0.6, jet: 0.4, start: 2.2, waveLit: 0.25, waveY: 0.06, waveR: 2.1, waveSwing: 0.25, camH: 4.05, camFar: 9.7, aimY: 1.4 },
  deep: { rate: 16, gain: 0.8, spread: 0.3, ringLit: 2.2, jet: 0.58, start: 2, reach: 0.13, waveY: 0.06, waveR: 2.4, waveSwing: 0.14, waveLit: 0.5, rise: 0.02, swirl: 0.02,
    hollow: 1, size: 1.7, lit: 0.2, glitter: 0.5, camH: 3.9, camFar: 9.9, camSpeed: 0.025, aimY: 1.4 },
  cubes: { steps: 1 / 7, sides: 4, poly: 0.6 },
};
// how the floor flows: whatever the tempo, rings travel outwards at one easy pace (some three seconds each), so beats
// show as pings and heights, not as speed. A column's level glides into the next ring, rising in `rise` s and falling
// in `low` (bass, sharp kicks) to `high` (hiss) s
const FLOW = { pace: 0.5, rise: 0.03, low: 0.04, high: 0.25 };
const WEATHER = {
  rain: { rise: -0.55, swirl: 0, wobble: 0, streak: 1, lit: 0.34, glitter: 0.15 },
  snow: { rise: -0.05, swirl: 0.01, wobble: 0.5, size: 1.7, lit: 0.3, glitter: 0.15 },
  embers: { rise: 0.13, wobble: 0.3, lit: 0.22, glitter: 1.6 },
  stars: { rise: 0, swirl: 0.004, lit: 0.2, glitter: 1.2 },
  storm: { rise: 0.03, swirl: 0.85, wobble: 0.35, lit: 0.3, glitter: 0.6 },
};

const LINES = `#version 300 es
precision highp float;
uniform mat4 u_view;
uniform vec2 u_res;
uniform float u_px;
in vec2 a_corner;
out float v_across, v_near;
out vec3 v_light;
vec4 ribbon(vec3 a, vec3 b, float width) {
  vec4 A = u_view * vec4(a, 1.0), B = u_view * vec4(b, 1.0);
  if (A.w < 0.05 || B.w < 0.05) return vec4(2.0, 2.0, 2.0, 1.0);
  vec2 d = (B.xy / B.w - A.xy / A.w) * u_res;
  float len = length(d);
  vec2 n = len > 1e-4 ? vec2(-d.y, d.x) / len : vec2(0.0, 1.0);
  vec4 P = mix(A, B, a_corner.x);
  float w = width * u_px * clamp(7.0 / P.w, 0.5, 2.2), thin = min(w / 1.7, 1.0);  // (thinner than a pixel it would break into dashes: dimmer instead)
  P.xy += n * a_corner.y * max(w, 1.7) * 2.0 / u_res * P.w;
  v_across = a_corner.y;
  v_near = smoothstep(0.8, 3.2, P.w) * thin;
  return P;
}`;
const LINE_LIGHT = `#version 300 es
precision mediump float;
in float v_across, v_near;
in vec3 v_light;
out vec4 o;
void main() {
  float d = abs(v_across);
  o = vec4(v_light * v_near * (smoothstep(0.42, 0.16, d) + 0.22 * exp(-d * d * 6.0)), 1.0);
}`;
// the song's colours a, b, c along 0-1, each over its share (palette.shares), with short steps between: halfway between
// two far hues lies mud
const SHADES = `
uniform vec3 u_a, u_b, u_c;
uniform vec4 u_shares;
vec3 shade(float k) {
  float ab = u_shares.x, bc = u_shares.x + u_shares.y;
  return mix(mix(u_a, u_b, smoothstep(ab - 0.05, ab + 0.05, k)), u_c, smoothstep(bc - 0.04, bc + 0.04, k));
}`;
const RINGS = `${LINES}${SHADES}
uniform sampler2D u_history;  // (COLS + 2) x ROWS: R the level, G how much of it struck, B the lead. Then R the ping and G the loudness, and R the fountain's height and G its reach
uniform float u_head, u_scroll, u_bright, u_much, u_start;
uniform vec4 u_form;          // a polygon's sides, how much of one the rings are, their twist, the floor's bowl
uniform vec4 u_ring;          // the rings' distance, their height, steps in it (0: smooth), how sharp
uniform vec3 u_sweep;         // a sonar's sweep: where it points, how bright, how narrow
uniform vec3 u_hot, u_lead;
in vec2 a_place;
const float COLS = ${COLS}.0, ROWS = ${ROWS}.0, SEGS = ${SEGS}.0;
int row() { return int(mod(u_head - a_place.y + ROWS, ROWS)); }
float sided(float turn) {
  float part = 6.2831853 / max(u_form.x, 3.0), a = mod(turn, part) - 0.5 * part;
  return mix(1.0, cos(0.5 * part) / cos(a), u_form.y);
}
float base(float age) {       // where the ring is: born at the fountain's top as high as it was thrown, falling to the floor
  vec2 jet = texelFetch(u_history, ivec2(${COLS + 1}, row()), 0).rg;
  float f = clamp(age / max(jet.g, 0.05), 0.0, 1.0);
  return jet.r * (1.0 - f * f) + u_form.w * age * age * 2.6;
}
vec3 point(float seg, out vec2 layer) {
  float t = seg / SEGS, col = (0.5 + 0.5 * cos(t * 12.5663706)) * (COLS - 1.0), age = (a_place.y + u_scroll) / ROWS;
  int c = int(col), r = row();
  vec3 here = mix(texelFetch(u_history, ivec2(c, r), 0).rgb, texelFetch(u_history, ivec2(min(c + 1, ${COLS - 1}), r), 0).rgb, fract(col));
  float level = here.r;
  layer = here.gb;
  if (u_ring.z > 0.5) level = floor(level * u_ring.z + 0.5) / u_ring.z;
  level = mix(level, min(pow(level, 0.6) * 1.2, 1.3) * step(0.04, level), u_ring.w);
  float turn = t * 6.2831853, rad = (u_start + (a_place.y + u_scroll) * u_ring.x) * sided(turn);
  turn += u_form.z * age * 2.4;
  level += 0.3 * here.b;
  float y = base(age) + level * 1.25 * u_ring.y * smoothstep(0.0, 0.025, age) * (1.0 - 0.4 * age);
  return vec3(sin(turn) * rad, y, cos(turn) * rad);
}
void main() {
  vec2 la, lb;
  vec3 a = point(a_place.x, la), b = point(a_place.x + 1.0, lb);
  vec2 layer = 0.5 * (la + lb);
  vec2 was = texelFetch(u_history, ivec2(${COLS}, row()), 0).rg;
  float age = (a_place.y + u_scroll) / ROWS, fade = smoothstep(0.0, 0.02, age) * pow(1.0 - age, 1.4);
  float lift = clamp((a.y + b.y) * 0.5 - base(age), 0.0, 1.0), bright = clamp(u_bright + 0.6 * lift, 0.0, 1.0);
  // (by shares: each ring has a place of its own among the colours, and a bright sound or a tall peak moves it on)
  float own = clamp(fract(float(row()) * 0.618034) + 0.35 * (bright - 0.3), 0.0, 1.0);
  vec3 tone = mix(mix(u_a, u_b, bright), shade(own), u_shares.w);
  tone = mix(tone, vec3(max(tone.r, max(tone.g, tone.b))), 0.55 * layer.x * lift);
  float off = atan(a.x, a.z) - u_sweep.x, swept = exp(-pow(atan(sin(off), cos(off)), 2.0) * u_sweep.z) * u_sweep.y;
  float lead = layer.y * (0.4 + lift) * (1.0 - 0.6 * age);
  tone = mix(tone, u_lead, min(layer.y, 1.0) * 0.85);
  v_light = (tone * (0.12 + 0.22 * was.g) * (0.5 + 1.5 * lift * lift) * u_much + u_hot * (was.r * 0.5 + swept * (0.25 + lift)) + u_lead * 0.7 * lead) * fade;
  gl_Position = ribbon(a, b, 2.4 + 1.2 * was.r + 1.6 * lead);
}`;
const WAVES = `${LINES}
uniform sampler2D u_wave;     // WAVE x 1: R the left side's samples, G the right side's
uniform vec4 u_ringed;        // the ring's radius, its swing, its height, how much of a heart it is
uniform float u_face;
uniform vec3 u_tone;
in float a_seg;
const float N = ${WAVE}.0;
vec3 point(float seg) {       // the right half of the ring is the right side's wave, the left half the left's
  float t = seg / (2.0 * N), along = fract(t * 2.0);
  vec2 both = texelFetch(u_wave, ivec2(int(min(along * N, N - 1.0)), 0), 0).rg;
  float sample_ = (t < 0.5 ? both.g : both.r) * smoothstep(0.0, 0.1, along) * smoothstep(1.0, 0.9, along);
  float turn = t * 6.2831853, rad = u_ringed.x * (1.0 + 0.05 * sample_);
  vec2 round_ = vec2(sin(turn), cos(turn));
  float h = turn - u_face;
  vec2 heart = vec2(16.0 * pow(sin(h), 3.0), -(13.0 * cos(h) - 5.0 * cos(2.0 * h) - 2.0 * cos(3.0 * h) - cos(4.0 * h))) / 15.0;
  heart = vec2(heart.x * cos(u_face) + heart.y * sin(u_face), -heart.x * sin(u_face) + heart.y * cos(u_face));
  vec2 at = mix(round_, heart, u_ringed.w) * rad;
  return vec3(at.x, u_ringed.z + sample_ * u_ringed.y, at.y);
}
void main() {
  v_light = u_tone;
  gl_Position = ribbon(point(a_seg), point(mod(a_seg + 1.0, 2.0 * N)), 3.0);
}`;
// the piece in the middle: lines the page works out each frame (static/figures.js), each with round ends
const STROKE = `#version 300 es
precision highp float;
uniform mat4 u_view;
uniform vec2 u_res;
uniform float u_px;
in vec2 a_corner;
in vec3 a_from, a_to;
in vec4 a_light;
out vec2 v_at;
out float v_long, v_near;
out vec3 v_light;
void main() {
  vec4 A = u_view * vec4(a_from, 1.0), B = u_view * vec4(a_to, 1.0);
  if (A.w < 0.05 || B.w < 0.05) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec2 d = (B.xy / B.w - A.xy / A.w) * u_res * 0.5;
  float len = length(d);
  vec2 t = len > 1e-4 ? d / len : vec2(1.0, 0.0), n = vec2(-t.y, t.x);
  vec4 P = mix(A, B, a_corner.x);
  float wide = a_light.a * u_px * clamp(7.0 / P.w, 0.5, 2.2), w = max(wide, 1.7), end = a_corner.x * 2.0 - 1.0;
  P.xy += (t * end + n * a_corner.y) * w * 2.0 / u_res * P.w;
  v_at = vec2(a_corner.x * len / w + end, a_corner.y);
  v_long = len / w;
  v_near = smoothstep(0.8, 3.2, P.w) * min(wide / 1.7, 1.0);
  v_light = a_light.rgb;
  gl_Position = P;
}`;
const STROKE_LIGHT = `#version 300 es
precision mediump float;
in vec2 v_at;
in float v_long, v_near;
in vec3 v_light;
out vec4 o;
void main() {
  float d = length(vec2(max(max(-v_at.x, v_at.x - v_long), 0.0), v_at.y));
  o = vec4(v_light * v_near * (smoothstep(0.42, 0.16, d) + 0.22 * exp(-d * d * 6.0)), 1.0);
}`;
const SPECK = `#version 300 es
precision highp float;${SHADES}
uniform mat4 u_view;
uniform float u_time, u_px, u_twinkle;
uniform vec4 u_drift;
uniform vec4 u_kind;
uniform vec4 u_lit;
uniform vec3 u_tone, u_hot;
in vec4 a_seed;
out float v_lit;
out vec3 v_tone;
void main() {
  v_tone = mix(u_tone, 0.9 * shade(fract(a_seed.x * 13.7 + a_seed.z * 5.1)) + 0.1 * u_hot, u_shares.w);
  float turn = a_seed.x * 6.2831853 + u_drift.y * (0.4 + 1.2 * a_seed.z), rad = (2.2 + 9.5 * a_seed.y) * u_drift.z;
  float y = fract(a_seed.z + u_drift.x * (0.4 + a_seed.w));
  vec3 at = vec3(sin(turn) * rad, 0.3 + y * 5.5, cos(turn) * rad);
  at.xz += u_drift.w * vec2(sin(u_time * (0.7 + a_seed.w) + a_seed.x * 40.0), cos(u_time * (0.6 + a_seed.z) + a_seed.y * 40.0));
  vec4 P = u_view * vec4(at, 1.0);
  float glitter = pow(0.5 + 0.5 * sin(u_twinkle * (0.5 + 1.5 * a_seed.w) + a_seed.x * 50.0), u_lit.w);
  float flash = u_lit.y * step(0.72, fract(a_seed.w * 7.31 + a_seed.y * 3.7));
  v_lit = (u_kind.w * (1.0 + (glitter - 0.3) * min(u_lit.z, 1.0)) + u_lit.x * u_lit.z * (0.2 + 1.3 * glitter) + 1.1 * flash) * smoothstep(0.0, 0.12, y) * smoothstep(1.0, 0.75, y);
  gl_Position = P;
  gl_PointSize = u_px * u_kind.x * (1.6 + 4.0 * min(v_lit, 1.5)) * (1.0 + 5.0 * u_kind.y) * clamp(7.0 / P.w, 0.5, 3.0);
}`;
const SPECK_LIGHT = `#version 300 es
precision highp float;
uniform vec4 u_kind;
in float v_lit;
in vec3 v_tone;
out vec4 o;
void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  p.x *= 1.0 + 5.0 * u_kind.y;
  float far = dot(p, p), ring = exp(-pow(sqrt(far) - 0.62, 2.0) * 34.0);
  o = vec4(v_tone * v_lit * mix(exp(-far * 4.5), ring, u_kind.z), 1.0);
}`;
const WATER = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
const WATER_LIGHT = `#version 300 es
precision highp float;
uniform vec2 u_res, u_middle;
uniform vec3 u_tone, u_below, u_above;
uniform float u_glow, u_time, u_tall;  // (u_tall: how much farther the view is in a tall window)
out vec4 o;
float grain(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec2 uv = gl_FragCoord.xy / u_res, p = (gl_FragCoord.xy - u_middle) / u_res.y * u_tall;
  vec3 c = mix(u_below, u_above, uv.y);
  c += u_tone * u_glow * (exp(-dot(p, p) * 4.5) + 0.25 * exp(-dot(p, p) * 0.9));
  c *= 1.0 - 0.55 * dot(uv - 0.5, uv - 0.5);
  o = vec4(c + (grain(gl_FragCoord.xy + fract(u_time)) - 0.5) / 255.0, 1.0);
}`;

// the glow: the picture's bright parts, a quarter its size and blurred, are added back onto it
const SHRINK = `#version 300 es
precision mediump float;
uniform sampler2D u_src;
uniform vec2 u_size;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, d = 1.0 / u_size * 0.25;
  vec3 c = texture(u_src, uv + d * vec2(-1.0, -1.0)).rgb + texture(u_src, uv + d * vec2(1.0, -1.0)).rgb + texture(u_src, uv + d * vec2(-1.0, 1.0)).rgb + texture(u_src, uv + d).rgb;
  o = vec4(clamp(c * 0.25 - 0.16, 0.0, 2.5), 1.0);
}`;
const BLUR = `#version 300 es
precision mediump float;
uniform sampler2D u_src;
uniform vec2 u_size, u_step;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, a = u_step * 1.3846154, b = u_step * 3.2307692;
  vec3 c = texture(u_src, uv).rgb * 0.227027 + (texture(u_src, uv + a).rgb + texture(u_src, uv - a).rgb) * 0.3162162 + (texture(u_src, uv + b).rgb + texture(u_src, uv - b).rgb) * 0.0702703;
  o = vec4(c, 1.0);
}`;
const SHOW = `#version 300 es
precision mediump float;
uniform sampler2D u_src, u_glow;
uniform vec2 u_size;
uniform float u_much;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  vec3 c = texture(u_src, uv).rgb + texture(u_glow, uv).rgb * u_much;
  float most = max(c.r, max(c.g, c.b)), kept = most > 0.55 ? 0.55 + 0.45 * (1.0 - exp(-(most - 0.55) * 2.0)) : most;
  c *= kept / max(most, 1e-4);
  o = vec4(c + (1.0 - c) * 0.5 * smoothstep(1.3, 5.0, most), 1.0);
}`;

const follow = (now, to, dt, rise, fall) => now + (to - now) * (1 - Math.exp(-dt / (to > now ? rise : fall)));
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);

function listener(ears, hearing) {
  const { sampleRate } = ears.ctx, hz = sampleRate / ears.all.fftSize;
  const dB = new Float32Array(ears.all.frequencyBinCount), sideL = new Float32Array(ears.left.fftSize), sideR = new Float32Array(ears.right.fftSize);
  let ear = null;
  try { ear = ears.tape && hearing ? hearing.create(sampleRate) : null; } catch (e) { console.error(e); }
  const newest = ear && new Float32Array(ears.tape.fftSize);
  const from = new Float32Array(COLS), to = new Float32Array(COLS), tilt = new Float32Array(COLS), raw = new Float32Array(COLS);
  for (let c = 0; c < COLS; c++) {
    from[c] = (F_LOW * (F_HIGH / F_LOW) ** (c / COLS)) / hz;
    to[c] = (F_LOW * (F_HIGH / F_LOW) ** ((c + 1) / COLS)) / hz;
    tilt[c] = Math.min(Math.max(TILT * Math.log2((0.5 * (from[c] + to[c]) * hz) / 1000), -9), 15);
  }
  const wideFrom = new Float32Array(WIDE), wideTo = new Float32Array(WIDE), wideTilt = new Float32Array(WIDE);
  for (let c = 0; c < WIDE; c++) {
    wideFrom[c] = (20 * 1000 ** (c / WIDE)) / hz;
    wideTo[c] = (20 * 1000 ** ((c + 1) / WIDE)) / hz;
    wideTilt[c] = Math.min(Math.max(TILT * Math.log2((0.5 * (wideFrom[c] + wideTo[c]) * hz) / 1000), -9), 15);
  }
  const span = (lo, hi) => [Math.max(0, Math.round((COLS * Math.log(lo / F_LOW)) / Math.log(F_HIGH / F_LOW))), Math.min(COLS, Math.round((COLS * Math.log(hi / F_LOW)) / Math.log(F_HIGH / F_LOW)))];
  const LOWS = span(F_LOW, 160), MIDS = span(300, 3000), HIGHS = span(5000, F_HIGH), SUB = span(F_LOW, 90);
  const mean = (a, b) => { let sum = 0, top = 0; for (let c = a; c < b; c++) { sum += raw[c]; top = Math.max(top, raw[c]); } return (0.5 * top + (0.5 * sum) / (b - a)) / ceiling; };
  const heard = {
    levels: new Float32Array(COLS), bands: new Float32Array(8), wave: new Float32Array(2 * WAVE), raw, left: sideL, right: sideR,
    struck: new Float32Array(COLS), leads: new Float32Array(COLS), lead: 0, leadAt: 0, held: 0, sub: 0,  // (sub: the lows below 90 Hz as loud as they are, not ranged)
    wide: new Float32Array(WIDE),
    low: 0, mid: 0, high: 0, loud: 0, peak: 0, bright: 0.4, full: 0.3, lean: 0, kick: 0, spark: 0, punch: 0, burst: 0, beat: false, sparked: false,
    ear, hits: ear ? ear.hits : [],  // (static/ear.js: the drums hit since the last frame, each {lane: 0 kick, 1 snare, 2 hi-hat, t, v}, and the beat's pulse)
  };
  // held notes against hits, much as harmonic-percussive separation: a column's median over the last HOLD frames is
  // what it holds, sound that is new above that over many columns is a hit. The lead is the clearest held peak, helped
  // by its overtones
  const HOLD = 9, past = new Float32Array(HOLD * COLS), norm = new Float32Array(COLS), held = new Float32Array(COLS), sorter = new Float32Array(11);
  const newer = new Float32Array(COLS);
  const middle = (n) => { const a = sorter.subarray(0, n).sort(); return a[n >> 1]; };
  const OCTAVE = COLS / Math.log2(F_HIGH / F_LOW), LEAD = span(180, 5000), prominent = new Float32Array(COLS);
  let pastAt = 0, leadWas = -1, stayed = 0;
  // a band's level between its own recent quiet and loud, so each band uses its whole range
  const quiet = new Float32Array(11), most = new Float32Array(11).fill(0.4), fresh = new Float32Array(2 * WAVE);
  const ranged = (b, x, dt) => {
    const drift = 1 - Math.exp(-dt / 6);
    quiet[b] = x < quiet[b] ? x : quiet[b] + (x - quiet[b]) * drift;
    most[b] = x > most[b] ? x : most[b] + (x - most[b]) * drift;
    const top = Math.max(most[b], 0.3), reach = Math.max(top - quiet[b], 0.3);
    return Math.min(x / 0.4, 1) * Math.min(Math.max((x - top + reach) / reach, 0), 1) ** 1.6;
  };
  let ceiling = 0.3, lowWas = 0, highWas = 0, lowFlux = 0, highFlux = 0, sinceKick = 1, sinceSpark = 1;
  // lows by amplitude: there a kick stands far above the bass, which it does not in decibels
  const THUMP = [Math.max(1, Math.round(30 / hz)), Math.round(150 / hz) + 1];
  let thumpFar = 0.002;
  // for feel.js: accent. The rise of the lows (punch) and the whole spectrum (burst) over the last 40 ms from their
  // lowest, as a kick's rise spans several frames at 120 Hz
  const RISE = 0.04, PAST = 12, thumps = new Float32Array(PAST), spectra = new Float32Array(PAST * COLS), stamps = new Float64Array(PAST).fill(-1);
  const lowest = new Float32Array(COLS);
  let pastFrame = 0, ticks = 0;
  const onset = (dt) => {
    let power = 0;
    for (let i = THUMP[0]; i < THUMP[1]; i++) power += 10 ** (dB[i] / 10);
    const thump = Math.sqrt(power);
    ticks += dt;
    let least = thump, burst = 0;
    lowest.set(raw);
    for (let k = 0; k < PAST; k++) {
      if (stamps[k] < 0 || ticks - stamps[k] > RISE) continue;
      least = Math.min(least, thumps[k]);
      for (let c = 0; c < COLS; c++) lowest[c] = Math.min(lowest[c], spectra[k * COLS + c]);
    }
    for (let c = 0; c < COLS; c++) burst += (raw[c] - lowest[c]) / COLS;
    thumpFar = Math.max(thumpFar * Math.exp(-dt / 30), thump, 0.002);
    heard.punch = (thump - least) / thumpFar;
    heard.burst = burst;
    thumps[pastFrame] = thump; stamps[pastFrame] = ticks;
    spectra.set(raw, pastFrame * COLS);
    pastFrame = (pastFrame + 1) % PAST;
  };
  // a column's level from bins a to b (never bin 0: it holds the wave's offset), highs raised by tilt (0 to 1.2)
  const levelOf = (a, b, tilt) => {
    let level = -200;
    if (b - a < 1) { const at = Math.max(0.5 * (a + b), 1), i = Math.min(Math.floor(at), dB.length - 2), f = at - i; level = dB[i] + (dB[i + 1] - dB[i]) * f; }
    else for (let i = Math.max(Math.floor(a), 1); i < Math.min(Math.ceil(b), dB.length); i++) level = Math.max(level, dB[i]);
    return Number.isFinite(level) ? Math.min(Math.max((level + tilt - FLOOR) / RANGE, 0), 1.2) : 0;
  };
  const start = (side) => {
    for (let i = 1; i < side.length - 3 * WAVE; i++) if (side[i - 1] < 0 && side[i] >= 0) return i;
    return 0;
  };
  heard.listen = (dt, clock) => {
    const { all, left, right, tape, ctx } = ears.room || ears;
    if (ear) { tape.getFloatTimeDomainData(newest); ear.listen(newest, ctx.currentTime, clock.time || 0, !clock.paused); }
    all.getFloatFrequencyData(dB);
    left.getFloatTimeDomainData(sideL);
    right.getFloatTimeDomainData(sideR);
    let top = 0, weight = 0, centre = 0;
    for (let c = 0; c < COLS; c++) {
      raw[c] = levelOf(from[c], to[c], tilt[c]);
      top = Math.max(top, raw[c]);
    }
    ceiling = Math.max(ceiling * Math.exp(-dt / 8), top, 0.3);
    for (let c = 0; c < WIDE; c++) heard.wide[c] = follow(heard.wide[c], Math.min(levelOf(wideFrom[c], wideTo[c], wideTilt[c]) / ceiling, 1) ** 1.5, dt, 0.018, 0.16);
    let sub = 0;
    for (let c = SUB[0]; c < SUB[1]; c++) sub += raw[c] / (SUB[1] - SUB[0]);
    heard.sub = follow(heard.sub, sub, dt, 0.02, 0.3);
    for (let c = 0; c < COLS; c++) norm[c] = Math.min((0.25 * raw[Math.max(c - 1, 0)] + 0.5 * raw[c] + 0.25 * raw[Math.min(c + 1, COLS - 1)]) / ceiling, 1);
    past.set(norm, pastAt * COLS);
    pastAt = (pastAt + 1) % HOLD;
    for (let c = 0; c < COLS; c++) {
      for (let k = 0; k < HOLD; k++) sorter[k] = past[k * COLS + c];
      held[c] = middle(HOLD);
      newer[c] = Math.max(norm[c] - held[c], 0);
    }
    let heldSum = 0;
    for (let c = 0; c < COLS; c++) {
      for (let k = 0; k < 7; k++) sorter[k] = newer[Math.min(Math.max(c + k - 3, 0), COLS - 1)];
      const struck = clamp(middle(7) / 0.12);
      heard.struck[c] = follow(heard.struck[c], struck, dt, 0.01, 0.12);
      heldSum += held[c] * (1 - struck);
      const level = norm[c], shaped = level ** (1.5 + 0.7 * struck);
      heard.levels[c] = follow(heard.levels[c], shaped, dt, 0.018, 0.16);
      weight += level;
      centre += level * c;
    }
    heard.held = follow(heard.held, heldSum / COLS, dt, 0.3, 0.3);
    for (let c = LEAD[0]; c < LEAD[1]; c++) {
      for (let k = 0; k < 11; k++) sorter[k] = held[Math.min(Math.max(c + k - 5, 0), COLS - 1)];
      prominent[c] = Math.max(held[c] - middle(11), 0);
    }
    let best = -1, score = 0;
    const tells = (c) => prominent[c] + 0.5 * (prominent[Math.round(c + OCTAVE)] || 0) + 0.3 * (prominent[Math.round(c + 1.585 * OCTAVE)] || 0);
    for (let c = LEAD[0]; c < LEAD[1]; c++) if (tells(c) > score) { score = tells(c); best = c; }
    if (leadWas >= 0 && best >= 0 && Math.abs(best - leadWas) > 1) {
      let near = leadWas;
      for (let c = Math.max(leadWas - 1, LEAD[0]); c <= Math.min(leadWas + 1, LEAD[1] - 1); c++) if (tells(c) > tells(near)) near = c;
      if (tells(near) > 0.8 * score) { best = near; score = tells(near); }
    }
    // (some 2.5 to 8.5 dB above its neighbours, loud enough and held: a peak that hops about is no melody)
    stayed = best >= 0 && Math.abs(best - leadWas) <= 1 ? stayed + dt : 0;
    const clear = best < 0 ? 0 : clamp((score - 0.05) / 0.12) * clamp((held[best] - 0.3) / 0.25) * clamp(stayed / 0.08);
    if (best >= 0) {
      const a = tells(Math.max(best - 1, LEAD[0])), b = tells(Math.min(best + 1, LEAD[1] - 1)), bend = clamp((a - b) / (2 * (a - 2 * score + b) || 1), -0.5, 0.5);
      const at = best + bend;
      if (clear > 0.05) heard.leadAt = Math.abs(at - heard.leadAt) > 1.5 ? at : follow(heard.leadAt, at, dt, 0.03, 0.03);
      leadWas = best;
    }
    heard.lead = follow(heard.lead, clear, dt, 0.03, 0.25);
    for (let c = 0; c < COLS; c++) heard.leads[c] = heard.lead * Math.exp(-(((c - heard.leadAt) / 1.1) ** 2));
    for (let b = 0; b < 8; b++) heard.bands[b] = follow(heard.bands[b], ranged(b, mean(b * (COLS / 8), (b + 1) * (COLS / 8)), dt), dt, 0.02, 0.22);
    const low = ranged(8, mean(...LOWS), dt), mid = ranged(9, mean(...MIDS), dt), high = ranged(10, mean(...HIGHS), dt);
    heard.low = follow(heard.low, low, dt, 0.012, 0.2);
    heard.mid = follow(heard.mid, mid, dt, 0.05, 0.3);
    heard.high = follow(heard.high, high, dt, 0.01, 0.1);
    if (weight > 0.5) heard.bright = follow(heard.bright, centre / weight / COLS, dt, 0.4, 0.4);
    heard.full = follow(heard.full, top > 0.05 ? weight / COLS : 0, dt, 0.6, 0.6);
    // a beat: the lows jump well above what they just were (and above their usual jumps)
    const jump = Math.max(low - lowWas, 0), hiss = Math.max(high - highWas, 0);
    sinceKick += dt;
    sinceSpark += dt;
    onset(dt);
    heard.beat = jump > 0.14 + 1.5 * lowFlux && sinceKick > 0.18;
    heard.sparked = hiss > 0.14 + 1.5 * highFlux && sinceSpark > 0.08;
    if (heard.beat) { heard.kick = 1; sinceKick = 0; }
    if (heard.sparked) { heard.spark = 1; sinceSpark = 0; }
    lowFlux = follow(lowFlux, jump, dt, 1.2, 1.2);
    highFlux = follow(highFlux, hiss, dt, 1.2, 1.2);
    lowWas = follow(lowWas, low, dt, 0.1, 0.1);
    highWas = follow(highWas, high, dt, 0.06, 0.06);
    heard.kick *= Math.exp(-dt / 0.22);
    heard.spark *= Math.exp(-dt / 0.12);
    let powerL = 0, powerR = 0, peak = 0;
    for (let i = 0; i < sideL.length; i++) { powerL += sideL[i] * sideL[i]; powerR += sideR[i] * sideR[i]; peak = Math.max(peak, Math.abs(sideL[i]), Math.abs(sideR[i])); }
    const rms = Math.sqrt((powerL + powerR) / (2 * sideL.length));
    heard.loud = follow(heard.loud, rms > 1e-5 ? Math.min(Math.max((20 * Math.log10(rms) + 42) / 34, 0), 1) : 0, dt, 0.08, 0.5);
    heard.peak = follow(heard.peak, Math.min(peak, 1), dt, 0.005, 0.12);
    heard.lean = follow(heard.lean, powerL + powerR > 1e-9 ? (powerR - powerL) / (powerR + powerL) : 0, dt, 0.3, 0.3);
    // the wave: three samples to a point (smoother, and long enough for a bass note), each side from its crossing
    const l = start(sideL), r = start(sideR), gain = 0.3 / Math.max(heard.peak, 0.25);
    for (let i = 0; i < WAVE; i++) {
      const a = l + 3 * i, b = r + 3 * i;
      fresh[2 * i] = (sideL[a] + sideL[a + 1] + sideL[a + 2]) * gain;
      fresh[2 * i + 1] = (sideR[b] + sideR[b + 1] + sideR[b + 2]) * gain;
    }
    for (let i = 0; i < 2 * WAVE; i++) {
      const before = fresh[Math.max(i - 4, i & 1)], after = fresh[Math.min(i + 4, 2 * WAVE - 2 + (i & 1))];
      const near = fresh[Math.max(i - 2, i & 1)] + fresh[Math.min(i + 2, 2 * WAVE - 2 + (i & 1))];
      heard.wave[i] += ((before + after + 2 * near + 3 * fresh[i]) / 9 - heard.wave[i]) * 0.6;
    }
  };
  return heard;
}

const perspective = (out, fov, aspect, near, far) => {
  const f = 1 / Math.tan(fov / 2);
  out.fill(0);
  out[0] = f / aspect; out[5] = f; out[10] = (far + near) / (near - far); out[11] = -1; out[14] = (2 * far * near) / (near - far);
};
const lookAt = (out, e, c) => {
  let zx = e[0] - c[0], zy = e[1] - c[1], zz = e[2] - c[2];
  const zl = Math.hypot(zx, zy, zz);
  zx /= zl; zy /= zl; zz /= zl;
  let xx = zz, xz = -zx;
  const xl = Math.hypot(xx, xz);
  xx /= xl; xz /= xl;
  const yx = zy * xz, yy = zz * xx - zx * xz, yz = -zy * xx;
  out.set([xx, yx, zx, 0, 0, yy, zy, 0, xz, yz, zz, 0, -(xx * e[0] + xz * e[2]), -(yx * e[0] + yy * e[1] + yz * e[2]), -(zx * e[0] + zy * e[1] + zz * e[2]), 1]);
};
const multiply = (out, a, b) => {
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) out[4 * c + r] = a[r] * b[4 * c] + a[4 + r] * b[4 * c + 1] + a[8 + r] * b[4 * c + 2] + a[12 + r] * b[4 * c + 3];
};

// `ears`: the engine's analysers and clock. `parts`: feel and figures, loaded by the page from their own addresses
const begin_ = (gl, vertex, light) => {
  const p = gl.createProgram(), shaders = [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, light]].map(([type, text]) => {
    const s = gl.createShader(type);
    gl.shaderSource(s, text);
    gl.compileShader(s);
    gl.attachShader(p, s);
    return s;
  });
  gl.linkProgram(p);
  return { p, shaders };
};
// builds a theme's programs unseen, one after another, so that the browser has them in its own store once the theme opens
export const warm = async (all) => {
  const gl = globalThis.OffscreenCanvas && new OffscreenCanvas(1, 1).getContext("webgl2"), beside = gl?.getExtension("KHR_parallel_shader_compile");
  let done = 0;
  for (const code of beside ? all : []) {
    const { p, shaders } = begin_(gl, ...code);
    while (!gl.isContextLost() && !gl.getProgramParameter(p, beside.COMPLETION_STATUS_KHR)) await new Promise((next) => setTimeout(next, 60));
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) break;
    for (const s of shaders) gl.deleteShader(s);
    gl.deleteProgram(p); done += 1;
  }
  gl?.getExtension("WEBGL_lose_context")?.loseContext();
  return done === all.length;
};

export function create(canvas, ears, parts) {
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: "high-performance" });
  if (!gl) return null;
  const heard = listener(ears, parts.ear), calm = matchMedia("(prefers-reduced-motion: reduce)");
  const accents = {
    getPropertyValue(name) {
      canvas.style.color = `var(${name})`;
      const [r, g, b] = getComputedStyle(canvas).color.match(/\d+/g);
      canvas.style.color = "";
      return `#${[r, g, b].map((v) => (+v).toString(16).padStart(2, "0")).join("")}`;
    },
  };
  const feel = parts.feel.create(heard, accents), now = feel.now, figures = parts.figures.create();
  const proj = new Float32Array(16), cam = new Float32Array(16), view = new Float32Array(16), ring = new Float32Array(4 * (COLS + 2));
  const lines = new Float32Array(10 * STROKES), set = { ...BASE }, aim = { ...BASE };
  let draws = null, frame = 0, last = 0, time = 0, head = 0, scroll = 0, ping = 0, scale = parts.scale ?? 1, hold = parts.scale ? 3600 : 0, spent = 16, wide = false, W = 1, H = 1;
  let around = 0.6, speed = 0, turn = 1, turning = 1, spiral = 1, place = "", stage = "", hour = null, mids = 0.3, close = 0, risen = 0, swirled = 0, pull = 1, strokes = 0, look = "gyro", shown = 0, sweep = 0, swept = 0, silent = 0, forced = "";
  let light = !!parts.light, settled = 0;
  if (light) scale = Math.min(scale, LIGHT.most);
  let first = scale, sizes = {};
  let twinkle = 0, airy = 0;
  // the levels, the wave, the peak, the lows and the drop as the style shows them: smoothed further in a calm one
  const levels = new Float32Array(COLS), loudest = new Float32Array(COLS), hardest = new Float32Array(COLS), waved = new Float32Array(2 * WAVE);
  let peaked = 0, glowing = 0, dropping = 0, beating = 0;
  const eye = [0, 0, 0], AIM = [0, 1.05, 0], ink = [1, 1, 1, 3];
  // a colour between the song's two, brighter and whiter: into one of a few arrays in turn (a frame uses three)
  const shades = Array.from({ length: 4 }, () => new Float32Array(3));
  let shade = 0;
  const tone = (tones, f, by, white) => {
    const out = shades[(shade = (shade + 1) % shades.length)];
    for (let i = 0; i < 3; i++) out[i] = (tones.a[i] + (tones.b[i] - tones.a[i]) * f) * by + white * tones.hot[i];
    return out;
  };
  const pen = {
    fade: 1, shake: 0, lit: 1, wide: 1,
    ink(colour, by = 1, width = 3) { const k = by * pen.lit; ink[0] = colour[0] * k; ink[1] = colour[1] * k; ink[2] = colour[2] * k; ink[3] = width * pen.wide; return pen; },
    line(ax, ay, az, bx, by, bz) {
      if (strokes >= STROKES || pen.fade <= 0.004) return;
      const j = pen.shake, o = 10 * strokes++;
      lines[o] = ax + j * (Math.random() - 0.5); lines[o + 1] = ay + j * (Math.random() - 0.5); lines[o + 2] = az;
      lines[o + 3] = bx + j * (Math.random() - 0.5); lines[o + 4] = by + j * (Math.random() - 0.5); lines[o + 5] = bz;
      lines[o + 6] = ink[0] * pen.fade; lines[o + 7] = ink[1] * pen.fade; lines[o + 8] = ink[2] * pen.fade; lines[o + 9] = ink[3];
    },
    at(x, y, z) { pen.x = x; pen.y = y; pen.z = z; return pen; },
    to(x, y, z) { pen.line(pen.x, pen.y, pen.z, x, y, z); pen.x = x; pen.y = y; pen.z = z; return pen; },
    x: 0, y: 0, z: 0,
  };

  const begin = (vertex, light) => begin_(gl, vertex, light);
  const begun = new Map();
  const program = (vertex, light) => {
    const { p, shaders } = begun.get(vertex + light) || begin(vertex, light);
    begun.delete(vertex + light);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(shaders.map((s) => gl.getShaderInfoLog(s)).join("") || gl.getProgramInfoLog(p));
    const at = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const name = gl.getActiveUniform(p, i).name.replace("[0]", ""); at[name] = gl.getUniformLocation(p, name); }
    return { p, at };
  };
  const buffer = (data, usage = gl.STATIC_DRAW) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, usage); return b; };

  const build = () => {
    const strip = buffer(new Float32Array([0, -1, 1, -1, 1, 1, 0, -1, 1, 1, 0, 1]));
    const shape = (prog, fields, data, each, usage) => {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      const feed = (name, size, stride, offset, divisor) => {
        const loc = gl.getAttribLocation(prog.p, name);
        if (loc < 0) return;
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, offset);
        gl.vertexAttribDivisor(loc, divisor);
      };
      if (each) { gl.bindBuffer(gl.ARRAY_BUFFER, strip); feed("a_corner", 2, 0, 0, 0); }
      vao.data = buffer(data, usage);
      const stride = 4 * fields.reduce((sum, [, size]) => sum + size, 0);
      let offset = 0;
      for (const [name, size] of fields) { feed(name, size, stride, offset, each); offset += 4 * size; }
      gl.bindVertexArray(null);
      return vao;
    };
    const texture = (width, height, unit, four = false) => {
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      if (four) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.FLOAT, new Float32Array(4 * width * height));
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, width, height, 0, gl.RG, gl.FLOAT, new Float32Array(2 * width * height));
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      return t;
    };
    timer = matchMedia("(pointer: coarse)").matches ? null : gl.getExtension("EXT_disjoint_timer_query_webgl2");  // (a phone's card slows down until a drawing just fits, so its time tells nothing)
    wide = !!gl.getExtension("EXT_color_buffer_float") || !!gl.getExtension("EXT_color_buffer_half_float");  // (sheets that hold light past full)
    const rings = program(RINGS, LINE_LIGHT), waves = program(WAVES, LINE_LIGHT), stroke = program(STROKE, STROKE_LIGHT);
    const specks = program(SPECK, SPECK_LIGHT), water = program(WATER, WATER_LIGHT);
    const sheet = () => ({ texture: gl.createTexture(), buffer: gl.createFramebuffer(), w: 0, h: 0 });
    const places = new Float32Array(2 * ROWS * SEGS), segments = Float32Array.from({ length: 2 * WAVE }, (_, i) => i);
    for (let r = 0; r < ROWS; r++) for (let s = 0; s < SEGS; s++) places.set([s, r], 2 * (r * SEGS + s));
    const seeds = Float32Array.from({ length: 4 * SPECKS }, Math.random);
    draws = {
      rings, waves, stroke, specks, water, shrink: program(WATER, SHRINK), blur: program(WATER, BLUR), show: program(WATER, SHOW),
      whole: sheet(), small: sheet(), other: sheet(),
      ringShape: shape(rings, [["a_place", 2]], places, 1), waveShape: shape(waves, [["a_seg", 1]], segments, 1),
      strokeShape: shape(stroke, [["a_from", 3], ["a_to", 3], ["a_light", 4]], lines, 1, gl.DYNAMIC_DRAW), speckShape: shape(specks, [["a_seed", 4]], seeds, 0),
      history: texture(COLS + 2, ROWS, 0, true), wave: texture(WAVE, 1, 1),
    };
    plain();
  };
  const plain = () => {  // the state every theme begins with, also after one that broke off
    for (const what of [gl.BLEND, gl.DEPTH_TEST, gl.CULL_FACE, gl.SCISSOR_TEST, gl.POLYGON_OFFSET_FILL, gl.SAMPLE_ALPHA_TO_COVERAGE]) gl.disable(what);
    gl.depthMask(true); gl.colorMask(true, true, true, true);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.bindVertexArray(null);
  };

  // The canvas keeps the screen's size. What is drawn is smaller (W, H) and enlarged at the end, so that another quality
  // costs no new canvas
  const fit = () => {
    const sharp = Math.min(devicePixelRatio || 1, light ? LIGHT.dpr : QUALITY.sharp), w = canvas.clientWidth, h = canvas.clientHeight;
    const cut = Math.min(1, Math.sqrt(QUALITY.pixels / Math.max(w * h * sharp * sharp, 1))), wide_ = Math.max(1, Math.round(w * sharp * cut)), high_ = Math.max(1, Math.round(h * sharp * cut));
    if (canvas.width !== wide_ || canvas.height !== high_) { canvas.width = wide_; canvas.height = high_; }
    finest = Math.max(1, (sharp * cut) / 2);
    const size = Math.min(1, scale * Math.min(1, 2 / (sharp * cut)));
    W = Math.max(1, Math.round(wide_ * size)); H = Math.max(1, Math.round(high_ * size));
    const sized = (sheet, width, height) => {
      if (sheet.w === width && sheet.h === height) return;
      Object.assign(sheet, { w: width, h: height });
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, sheet.texture);
      if (wide) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.HALF_FLOAT, null);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      gl.bindFramebuffer(gl.FRAMEBUFFER, sheet.buffer);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, sheet.texture, 0);
    };
    if (!draws) return;
    sized(draws.whole, W, H);
    sized(draws.small, Math.ceil(W / 4), Math.ceil(H / 4));
    sized(draws.other, Math.ceil(W / 4), Math.ceil(H / 4));
  };
  const pass = (prog, to, from, stepX = 0, stepY = 0) => {
    const w = to ? to.w : canvas.width, h = to ? to.h : canvas.height;  // (null: the canvas)
    gl.bindFramebuffer(gl.FRAMEBUFFER, to ? to.buffer : null);
    gl.viewport(0, 0, w, h);
    gl.useProgram(prog.p);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, from.texture);
    gl.uniform1i(prog.at.u_src, 2);
    gl.uniform2f(prog.at.u_size, w, h);
    if (prog.at.u_step) gl.uniform2f(prog.at.u_step, stepX / w, stepY / h);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  // ---- the pace. What a drawing costs the graphics card is measured where the browser tells it (timer). Late frames:
  // first fewer of a quick screen's frames, evenly (every: 2 is each other one), then a lower quality. Else it is judged
  // by how late frames come (guess)
  const USUAL = 16.7, WINDOW = 40;
  let timer = null, period = USUAL, every = 1, half = 1, finest = 1.5, cost = 0, uneven = 0, asking = null, blank = 0, rest = 1800, rose = 9999, calmly = 0, refused = false, test = null;
  let frames = 0, sum = 0, tardy = 0, noise = 0, usual = 1, doubt = null;
  const gaps_ = [], late_ = [];
  const target = () => (light ? Math.max(Math.ceil(LIGHT.gap / period - 0.05), 1) : every * half) * period;
  const forget = () => { gaps_.length = late_.length = 0; calmly = uneven = 0; frames = sum = tardy = 0; };
  const measure = () => {  // (one question at a time, its answer comes some frames later)
    if (!timer || blank > 20) return false;
    if (asking) {
      if (!gl.getQueryParameter(asking, gl.QUERY_RESULT_AVAILABLE)) return false;
      const ms = gl.getQueryParameter(asking, gl.QUERY_RESULT) / 1e6, broken_ = gl.getParameter(timer.GPU_DISJOINT_EXT);
      if (!broken_ && ms > 0 && ms < 500) { cost = cost ? cost + (ms - cost) * 0.2 : ms; blank = 0; } else if (!broken_) blank += 1;
    } else asking = gl.createQuery();
    gl.beginQuery(timer.TIME_ELAPSED_EXT, asking);
    return true;
  };
  const better = (to) => { scale = clamp(to, QUALITY.least, light ? LIGHT.most : finest); rose = 0; forget(); };
  const strained = () => {
    if (light || refused || settled <= LIGHT.settled) return false;
    refused = !parts.slow?.();
    if (!refused) lighten(true);
    return !refused;
  };
  const lower = (by) => {
    if (scale <= LIGHT.from && strained()) return;
    if (scale <= QUALITY.least) {  // (nothing left to leave out: half the frames, but evenly)
      if (!light && period > 14 && every < 2 && spent > 1.15 * period) { every = 2; hold = 3600; forget(); }
      return;
    }
    if (cost) cost *= by;  // (until it is measured anew)
    scale = Math.max(QUALITY.least, scale * by);
    rest = rose < 900 ? Math.min(2 * rest, 28800) : 1800; hold = rest;
    forget();
  };
  const blind = () => !timer || blank > 20, steps = () => (light ? DIM : STEPS), stepped = (size) => { const k = steps().findIndex(([s, h]) => s / h <= size + 0.01); return k < 0 ? steps().length - 1 : k; };
  // the quality as one number that is kept per theme: the scale, halved where only half the frames are drawn
  const size = () => scale / half, sized_ = (to) => { if (blind()) [scale, half] = steps()[stepped(Math.min(to, light ? LIGHT.most : finest))]; else { scale = clamp(to, QUALITY.least, 1.5); half = 1; } };
  // Without a timer: frames may come late for many reasons (the page, the sound, a screen that is slow itself). So a step
  // down is a test. If frames come no better after two, the quality comes back, and that much lateness is what is usual
  // here. A step up that makes frames late is taken back, and the next is tried later and later
  const guess = (ms, aim_) => {
    if (settled < 1.5 || (frames += 1) < 1) return;
    sum += ms; if (ms > Math.max(aim_, USUAL) + 0.45 * Math.min(period, USUAL)) tardy += 1;
    if (frames < 90 && (frames < 12 || sum < 1500)) return;
    let slow = sum / frames / aim_, late = tardy / frames;
    const at = stepped(size()), list = steps(), low = list.length - 1, calm_ = calmly;
    const go = (k) => { [scale, half] = list[k]; forget(); frames = -6; };
    frames = sum = tardy = 0;
    if (test && slow > 0.9 * test.slow && late > 0.45 * test.late) {
      if (test.steps < 2 && at < low) { test.steps += 1; return go(at + 1); }
      noise = late; usual = Math.max(slow, 1); hold = 3600; go(test.at); test = null;
      return;
    }
    if (test) hold = rest;
    test = null; if (late < noise) noise += (late - noise) * 0.1; if (slow < usual) usual += (Math.max(slow, 1) - usual) * 0.1;
    if (late > noise + 0.12 || slow > 1.25 * usual) {
      calmly = 0;
      if (!doubt && slow < 2) return void (doubt = { slow, late });  // (once may be chance)
      if (doubt) { slow = (slow + doubt.slow) / 2; late = (late + doubt.late) / 2; }
      doubt = null;
      if (at === low) return void strained();
      if (rose < 900) { rest = Math.min(2 * rest, 28800); hold = rest; return go(at + 1); }
      const cost_ = ([s, h]) => (s * s) / h, next_ = list.findIndex((one, k) => k > at && cost_(one) * slow <= cost_(list[at]));
      test = { slow, late, at, steps: 1 };
      return go(next_ < 0 ? low : next_);
    }
    doubt = null; calmly = calm_ + 1;
    if (!hold && calmly > 2 && at > 0 && list[at - 1][0] <= (light ? LIGHT.most : finest) + 0.01) { go(at - 1); rose = 0; }
  };
  const pace = (ms) => {
    spent += (ms - spent) * 0.05; hold = Math.max(0, hold - 1); rose += 1;
    const aim_ = target();
    if (blind()) return guess(ms, aim_);
    late_.push(ms); if (late_.length > WINDOW) late_.shift();
    if (!cost) return;
    const missed = late_.filter((x) => x > aim_ + 0.45 * Math.min(period, USUAL)).length / WINDOW, mean = late_.reduce((sum_, x) => sum_ + x, 0) / late_.length;
    if (missed > 0.2 && late_.length >= 12) {
      calmly = 0;
      if (cost < 0.5 * aim_) { if (late_.length >= WINDOW && mean > 1.3 * aim_ && !light) { period = clamp(mean / every, period, 50); forget(); } return; }  // (not the card's fault: a slow screen, or something else keeps the browser busy)
      if (!light && (every + 1) * period <= 17.5) { every += 1; hold = Math.max(hold, 600); return forget(); }
      if (late_.length < 24) return;
      return lower(clamp(Math.sqrt((QUALITY.part * aim_) / cost), 0.6, 0.93));
    }
    uneven = missed > 0.04 ? uneven + 1 : Math.max(0, uneven - 1);  // (a few too late, but all the time)
    if (uneven > 200 && cost > 0.8 * aim_) return lower(0.93);
    calmly = missed < 0.03 ? calmly + 1 : 0;
    if (hold || calmly < 240) return;
    const top = light ? LIGHT.most : finest;
    if (scale < top) {  // (what it will cost is known beforehand)
      const to = Math.min(top, scale / QUALITY.step), more = (to / scale) ** 1.6;
      if (cost * more < QUALITY.up * aim_) better(to);
    } else if (every > 1 && (every - 1) * period < 17.5 && cost < 0.5 * (every - 1) * period) { every -= 1; forget(); }
  };
  // how long a frame of the screen itself is: the browser calls that often as long as nothing holds it up
  const tick = (gap) => {
    if (!(gap > 2 && gap < 60)) return;
    gaps_.push(gap); if (gaps_.length < 32) return;
    const quick = gaps_.sort((a, b) => a - b)[6]; gaps_.length = 0;
    if (quick < 0.9 * period) { period = quick; const most = Math.max(1, Math.floor(17.5 / period)); every = blind() ? most : Math.min(every, most); }
  };

  const lighten = (on) => {
    if (on === light) return;
    light = on;
    first = on ? LIGHT.most : 1; sizes = {}; refused = false; test = null; sized_(first);
    hold = cost = noise = 0; usual = 1; every = blind() ? Math.max(1, Math.floor(17.5 / period)) : 1; spent = on ? 33 : 16; forget();
  };
  // each theme keeps the size that suits it: a light one is not blurred by a heavy one before it
  const turnTo = (name) => {
    sizes[theme] = size(); sized_(sizes[name] ?? ((!light && parts.pace?.(name)) || first));
    theme = name; settled = cost = 0; test = null; spent = light ? 33 : 16; forget();
  };

  // what the picture should be right now: the look's own values, moved by the song's feel
  const scene = (dt) => {
    const t = now.traits, wants = forced || now.look;
    if (wants !== look) { shown = follow(shown, 0, dt, 0.25, 0.25); if (shown < 0.02) { look = wants; figures.reset(look); } }
    else shown = follow(shown, 1, dt, 0.5, 0.5);
    Object.assign(aim, BASE, LOOKS[look], WEATHER[now.weather]);
    const hush = now.hush, lift = 1 - 0.45 * hush, strong = now.intensity, lively = now.lively, { swing, glow } = now.temper, fast = now.temper.speed;
    aim.rate *= FLOW.pace * (0.85 + 0.1 * t.energy + 0.15 * strong) * (1 - 0.2 * hush) * (0.6 + 0.4 * fast);
    aim.gain *= (0.88 + 0.12 * t.energy + 0.2 * strong) * (1 + 0.12 * now.drop) * (0.6 + 0.4 * swing);
    aim.ringLit *= (0.85 + 0.35 * strong) * glow;
    aim.waveSwing *= 0.5 + 0.5 * swing;
    aim.swirl *= fast;
    aim.sharp = clamp(aim.sharp + 0.7 * t.aggressive - 0.3 * t.relaxed);
    aim.poly = clamp(aim.poly + 0.5 * Math.max(t.hard - 0.5, 0));
    aim.twist += 0.3 * t.trip;
    aim.bowl += 0.3 * now.tension;
    aim.spread *= 1 - 0.22 * now.tension;
    aim.camFar += 0.4 * hush - 1.3 * now.tension + 0.5 * now.drop - 0.5 * (strong - 0.4);
    aim.camH += 0.3 * hush - 0.6 * now.tension;
    aim.camSpeed *= (0.55 + 0.6 * t.energy + 0.5 * strong) * (0.6 + 0.6 * lively);
    if (!now.weather) { aim.rise *= (0.5 + 0.9 * t.energy + 0.6 * strong) * lift * (0.4 + 0.6 * fast); aim.wobble += 0.25 * t.relaxed; aim.lit += 0.1 * hush; }
    // (rings with other sides are round on the way, so they never snap)
    const reshaped = set.sides !== aim.sides;
    for (const key in set) if (key !== "sides") set[key] = follow(set[key], reshaped && key === "poly" ? 0 : aim[key], dt, reshaped && key === "poly" ? 0.5 : 1.4, 1.4);
    if (set.poly < 0.02) set.sides = aim.sides;
  };

  const draw = (at) => {
    frame = requestAnimationFrame(draw);
    if (gl.isContextLost()) return;
    tick(at - before);
    before = at;
    if (last && at - last < target() - 0.4 * period) return;
    const ms = last ? at - last : 16.7, dt = Math.min(ms / 1000, 0.1), still = calm.matches ? 0.25 : 1;
    last = at;
    time += dt;
    if (next !== theme) {
      if (ready(next)) { made[theme]?.hide?.(); turnTo(next); }
      else if (!drawn) return;
    }
    drawn = true;
    if (settled < 20 && settled + dt >= 20 && !light) parts.pace?.(theme, size());  // (what suited this device last time is where it begins the next time)
    settled = made[theme]?.busy ? 0 : settled + dt;
    gaps = ms < 250 ? gaps * Math.exp(-ms / 3000) : gaps + 1;
    if (next === theme && !made[theme]?.busy && (ms < 250 || gaps > 2)) pace(Math.min(ms, 250));  // (a single long gap is a hidden tab or a stall, several within seconds are a slow drawing)
    fit();
    const clock = ears.clock ? ears.clock() : { time, paused: false, level: 1 };
    heard.listen(dt, clock);
    feel.step(dt, clock);
    if (theme && !made[theme]) {  // (a theme's drawing is made the first time it is shown)
      try { made[theme] = homes[theme].THEMES[theme](kit); } catch (e) {
        if (gl.isContextLost()) return;
        fail(e);
      }
    }
    const asked_ = !made[theme]?.busy && measure();
    try { picture(dt, still, clock); } finally { if (asked_) gl.endQuery(timer.TIME_ELAPSED_EXT); }
  };
  const picture = (dt, still, clock) => {
    if (theme) {
      strokes = 0;
      pen.fade = 1; pen.shake = 0; pen.lit = 1; pen.wide = 1;
      kit.screen();
      let much = null;
      try {
        much = made[theme].draw({ dt: dt * still, real: dt, time, W, H, clock, still, spiral, turn, place, stage, hour, fine: Math.min(scale, 1), light, cost, room: cost ? Math.max(target() - cost, 0) : undefined });
        faults = 0;
      } catch (e) {
        if (gl.isContextLost()) return;
        if (++faults >= FAULTS) fail(e); else plain();
        return;
      }
      return much === null ? undefined : shine(much ?? 1);
    }
    scene(dt);
    const { low, mid, high, loud, spark } = heard, aspect = W / H, tones = now.palette;
    // (once the beat is sure only the clock's beats count, in a quiet stretch only those with a kick. hush never
    // reaches 0)
    const beat = now.beat.lock > 0.5 ? now.beat.hit && (now.hush < 0.3 || heard.kick > 0.5) : heard.beat;

    // the floor's newest ring: the loudest levels since the last one, and whether a beat fell in it
    const { lag, hits, glow } = now.temper, soft = Math.max(lag - 1, 0) + 1e-4, glide = Math.sqrt(lag);
    for (let c = 0; c < COLS; c++) {
      levels[c] = follow(levels[c], heard.levels[c], dt, FLOW.rise * glide, (FLOW.low + ((FLOW.high - FLOW.low) * c) / COLS) * glide);
      loudest[c] = Math.max(loudest[c], levels[c]);
      hardest[c] = Math.max(hardest[c], heard.struck[c]);
    }
    ping = Math.max(ping, now.dropped ? 1 : now.accent);
    scroll += dt * set.rate;
    gl.activeTexture(gl.TEXTURE0);
    while (scroll >= 1) {
      scroll -= 1;
      head = (head + 1) % ROWS;
      for (let c = 0; c < COLS; c++) { ring[4 * c] = loudest[c]; ring[4 * c + 1] = hardest[c] * Math.min(hits, 1); ring[4 * c + 2] = heard.leads[c]; }
      loudest.set(levels);
      hardest.set(heard.struck);
      ring[4 * COLS] = ping * still * Math.min(hits, 1.5);
      ring[4 * COLS + 1] = loud;
      const strength = (0.4 + 0.9 * now.intensity) * (1 - 0.6 * now.tension) * (1 - 0.4 * now.hush) - 0.85;
      ring[4 * COLS + 4] = (set.jet * (1 + 0.1 * strength) + 0.15 * now.drop * now.drop) * (0.5 + 0.5 * still);
      ring[4 * COLS + 5] = set.reach * (0.9 + 0.2 * now.intensity + 0.4 * now.drop);
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, COLS + 2, 1, gl.RGBA, gl.FLOAT, ring);
      ping = 0;
    }
    gl.activeTexture(gl.TEXTURE1);
    const eased = 1 - Math.exp(-dt / (0.012 * soft));
    for (let i = 0; i < 2 * WAVE; i++) waved[i] += (heard.wave[i] - waved[i]) * eased;
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, WAVE, 1, gl.RG, gl.FLOAT, waved);
    peaked = follow(peaked, heard.peak, dt, 0.02 * lag, 0.15 * lag);
    glowing = follow(glowing, low, dt, 0.05 * lag, 0.3 * lag);
    dropping = follow(dropping, now.drop, dt, 0.05 * Math.max(lag, 0.75), 0.3);
    beating = follow(beating, heard.kick, dt, 0.05, 0.1);

    // the view circles slowly at the part's pace and sways with the mids, as fast as asked (turn: 0 still, 1 the
    // song's, 2 twice)
    mids = follow(mids, mid, dt, 6, 6);
    const sway = clamp((mid - mids) / Math.max(mids, 0.1), -1, 1);
    speed = follow(speed, set.camSpeed * (1 + 2.6 * mids) * (1 + 0.2 * sway), dt, 1.5, 1.5);
    turning = follow(turning, turn, dt, 0.4, 0.4);
    around += dt * speed * turning * still;
    close = follow(close, loud, dt, 0.8, 1.6);
    const tall = 1 + 0.6 * Math.max(1 / aspect - 1, 0), far = (set.camFar - 1.1 * close) * tall;
    eye[0] = Math.sin(around) * far; eye[1] = (set.camH + 0.3 * Math.sin(time * 0.13)) * tall; eye[2] = Math.cos(around) * far;
    AIM[1] = set.aimY;
    perspective(proj, 0.8, aspect, 0.1, 80);
    proj[9] = -0.14;
    lookAt(cam, eye, AIM);
    multiply(view, proj, cam);
    const middle = (0.5 + (0.5 * (view[5] * set.aimY + view[13])) / (view[7] * set.aimY + view[15])) * H;

    // the specks: how far they have drifted, drawn in to the middle before a drop and thrown out by it
    risen += dt * set.rise * still;
    // (flashes on the hi-hats only where it is lively and strong)
    const lively = now.lively, flashy = clamp((lively - 0.6) * 4) * clamp((now.intensity - 0.5) * 3);
    twinkle += dt * (0.6 + 4 * lively * lively) * still;
    airy = follow(airy, high, dt, 0.04 + 0.5 * (1 - lively), 0.15 + 0.6 * (1 - lively));
    swirled += dt * set.swirl * (1 + 2 * mid) * still;
    pull = follow(pull, 1 - 0.35 * now.tension + 0.5 * now.drop, dt, 0.12, 0.7);
    // a sonar's sweep: once around as a song begins, and searching while nothing sounds
    silent = !clock.paused && loud < 0.01 ? silent + dt : 0;
    if (now.fresh) { sweep = 1; swept = around + Math.PI; }
    const searching = silent > 2.5 || now.eggs.echo;
    if (sweep > 0 || searching) swept += dt * 2.6 * still;
    sweep = Math.max(sweep - dt / 2.4, 0);

    strokes = 0;
    pen.fade = shown;
    pen.lit = glow; pen.wide = 0.5 + 0.5 * now.temper.detail;
    pen.shake = now.eggs.sketch ? 0.035 : 0;
    const told = { dt: dt * still, real: dt, time, heard, now, clock, beat, look, view: { eye, around, rx: cam[0], rz: cam[8], ux: cam[1], uy: cam[5], uz: cam[9] }, still, set };
    figures.draw(look, pen, told);
    pen.fade = 1;
    figures.guests(pen, told);

    gl.bindFramebuffer(gl.FRAMEBUFFER, draws.whole.buffer);
    gl.viewport(0, 0, W, H);
    const use = (prog, shape) => {
      gl.useProgram(prog.p);
      gl.bindVertexArray(shape);
      if (prog.at.u_view) gl.uniformMatrix4fv(prog.at.u_view, false, view);
      if (prog.at.u_res) gl.uniform2f(prog.at.u_res, W, H);
      if (prog.at.u_px) gl.uniform1f(prog.at.u_px, W / Math.max(canvas.clientWidth, 1));
      return prog.at;
    };
    const lean = clamp((heard.bright - 0.25) * 2.2), toned = (f, by, white) => tone(tones, f, by, white);
    gl.disable(gl.BLEND);
    let u = use(draws.water, null);
    gl.uniform2f(u.u_middle, W / 2, middle);
    gl.uniform3fv(u.u_tone, toned(lean * (1 - tones.mixed), 1, 0));
    gl.uniform3fv(u.u_below, tones.below);
    gl.uniform3fv(u.u_above, tones.above);
    gl.uniform1f(u.u_glow, (0.03 + 0.08 * close + 0.07 * glowing + 0.05 * now.intensity + 0.1 * dropping) * glow);
    gl.uniform1f(u.u_time, time);
    gl.uniform1f(u.u_tall, tall);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.BLEND);
    u = use(draws.rings, draws.ringShape);
    gl.uniform1i(u.u_history, 0);
    gl.uniform1f(u.u_head, head);
    gl.uniform1f(u.u_scroll, scroll);
    gl.uniform1f(u.u_bright, clamp((heard.bright - 0.3) * 2.5, 0, 0.6));
    gl.uniform4f(u.u_form, set.sides, set.poly, set.twist * still * spiral, set.bowl);
    gl.uniform4f(u.u_ring, set.spread, set.gain, set.steps > 0.02 ? 1 / set.steps : 0, set.sharp);
    gl.uniform1f(u.u_much, set.ringLit);
    gl.uniform1f(u.u_start, set.start);
    gl.uniform3f(u.u_sweep, swept, Math.max(sweep, searching ? 0.35 : 0), 7);
    const shares = (by) => { gl.uniform3fv(u.u_a, tones.a); gl.uniform3fv(u.u_b, tones.b); gl.uniform3fv(u.u_c, tones.c); gl.uniform4f(u.u_shares, ...tones.shares, by); };
    shares(tones.mixed);
    gl.uniform3fv(u.u_hot, tones.hot);
    gl.uniform3fv(u.u_lead, tones.lead);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, ROWS * SEGS);
    u = use(draws.specks, draws.speckShape);
    gl.uniform1f(u.u_time, time * still);
    gl.uniform1f(u.u_twinkle, twinkle);
    gl.uniform4f(u.u_drift, risen, swirled, pull, set.wobble);
    gl.uniform4f(u.u_kind, set.size, set.streak, set.hollow, set.lit);
    gl.uniform4f(u.u_lit, airy, spark * still * flashy * Math.min(hits, 1.5), set.glitter, 2 + 4 * lively);
    const warm = now.weather === "embers" || now.weather === "storm";
    gl.uniform3fv(u.u_tone, warm ? tones.warm : toned(0.6, 0.9, 0.1));
    gl.uniform3fv(u.u_hot, tones.hot);
    shares(warm ? 0 : tones.mixed);
    gl.drawArrays(gl.POINTS, 0, SPECKS);
    u = use(draws.waves, draws.waveShape);
    gl.uniform1i(u.u_wave, 1);
    gl.uniform4f(u.u_ringed, set.waveR + 0.14 * close, set.waveSwing * (0.2 + 0.8 * Math.min(peaked * 1.6, 1)), set.waveY, now.eggs.heart ? 0.85 * (0.6 + 0.4 * beating) : 0);
    gl.uniform1f(u.u_face, around);
    gl.uniform3fv(u.u_tone, toned(0.9, (0.25 + 0.6 * peaked) * set.waveLit * glow, 0.3 * peaked * set.waveLit));
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, 2 * WAVE);
    if (strokes) {
      u = use(draws.stroke, draws.strokeShape);
      gl.bindBuffer(gl.ARRAY_BUFFER, draws.strokeShape.data);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, lines, 0, 10 * strokes);
      gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, strokes);
    }
    shine((0.95 + 0.45 * close) * glow);
  };
  const shine = (much) => {
    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
    pass(draws.shrink, draws.small, draws.whole);
    pass(draws.blur, draws.other, draws.small, 1, 0);
    pass(draws.blur, draws.small, draws.other, 0, 1);
    pass(draws.blur, draws.other, draws.small, 2.4, 0);
    pass(draws.blur, draws.small, draws.other, 0, 2.4);
    gl.useProgram(draws.show.p);
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, draws.small.texture);
    gl.uniform1i(draws.show.at.u_glow, 3);
    gl.uniform1f(draws.show.at.u_much, much);
    pass(draws.show, null, draws.whole);
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, null);  // (another theme reads a depth picture there, and must not find this one)
  };
  // what a theme (themes.js, festival.js) draws with
  const flush = (matrix, W, H) => {
    if (!strokes) return;
    gl.useProgram(draws.stroke.p);
    gl.bindVertexArray(draws.strokeShape);
    gl.uniformMatrix4fv(draws.stroke.at.u_view, false, matrix);
    gl.uniform2f(draws.stroke.at.u_res, W, H);
    gl.uniform1f(draws.stroke.at.u_px, W / Math.max(canvas.clientWidth, 1));
    gl.bindBuffer(gl.ARRAY_BUFFER, draws.strokeShape.data);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, lines, 0, 10 * strokes);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, strokes);
    gl.bindVertexArray(null);
    strokes = 0;
  };
  const kit = {
    gl, canvas, heard, now, pen, program, flush, COLS, perspective, lookAt, multiply, wide: () => wide,
    begin(vertex, light) {
      const key = vertex + light, beside = gl.getExtension("KHR_parallel_shader_compile");
      if (!begun.has(key)) { begun.set(key, begin(vertex, light)); return !beside; }
      return !beside || gl.getProgramParameter(begun.get(key).p, beside.COMPLETION_STATUS_KHR);
    },
    screen() { gl.bindFramebuffer(gl.FRAMEBUFFER, draws.whole.buffer); gl.viewport(0, 0, W, H); },
  };
  let theme = "", next = "", asked = "", made = {}, drawn = false, faults = 0, gaps = 0, before = 0;
  const homes = {}, broken = new Set();
  const FAULTS = 10;
  const fail = (e) => {
    console.error(e);
    broken.add(theme);
    try { made[theme]?.hide?.(); } catch (e2) {}
    delete made[theme];
    if (next === theme) next = "";  // (else another was chosen meanwhile)
    turnTo(""); faults = 0;
    plain();
  };
  // a theme with many programs (SHADERS) gets them built beside the picture first, one per frame: some drivers stall on
  // each
  const ready = (name) => {
    if (name && !homes[name]) return false;
    const all = homes[name]?.SHADERS, beside = all && !made[name] && gl.getExtension("KHR_parallel_shader_compile");
    if (!beside) return true;
    const more = all.find(([vertex, light]) => !begun.has(vertex + light));
    if (more) begun.set(more[0] + more[1], begin(...more));
    return !more && all.every(([vertex, light]) => gl.getProgramParameter(begun.get(vertex + light).p, beside.COMPLETION_STATUS_KHR));
  };

  let wanted = false;
  const start = () => {
    wanted = true;
    if (gl.isContextLost()) return await_();
    if (frame) return;
    try { if (!draws) build(); } catch (e) { console.error(e); draws = null; return; }
    last = 0; drawn = false; forget();
    frame = requestAnimationFrame(draw);
    unseen();
  };
  const stop = () => { wanted = false; cancelAnimationFrame(frame); frame = 0; unseen(); };
  // closed, or the tab in the background: after a while the theme's large pictures go. The next frame makes them again
  let resting = 0;
  const unseen = () => {
    clearTimeout(resting);
    if (frame && !document.hidden) return;
    resting = setTimeout(() => { if (draws) { made[theme]?.hide?.(); gl.flush(); } }, UNSEEN_MS);
  };
  // The browser may drop the WebGL context (driver restart, wake from sleep, too much at once). Usually it gives it
  // back and all is made again, a little smaller. If not, the player swaps in a new canvas (parts.gone)
  let rescue = 0;
  const await_ = () => {
    clearTimeout(rescue);
    rescue = setTimeout(() => {
      if (!wanted || !gl.isContextLost()) return;
      if (document.hidden) await_();
      else parts.gone?.();
    }, BACK_MS);
  };
  canvas.addEventListener("webglcontextlost", (e) => {
    e.preventDefault();
    cancelAnimationFrame(frame);
    frame = 0; draws = null;
    canvas.style.visibility = "hidden";
    begun.clear();
    for (const m of Object.values(made)) try { m.hide?.(); } catch (e2) {}
    made = {}; theme = "";
    first = size() * 0.7; sized_(first); hold = 3600; sizes = {}; asking = test = null; cost = 0; forget();
    if (wanted) { await_(); parts.fallen?.(next); }
  });
  canvas.addEventListener("webglcontextrestored", () => {
    clearTimeout(rescue);
    canvas.style.visibility = "";
    broken.clear();
    if (wanted) start();
  });
  return {
    start, stop, unseen,
    song: (info) => feel.song(info),
    looks: () => ["", ...Object.keys(LOOKS)],
    force: (name) => { forced = name in LOOKS ? name : ""; return forced; },  // one piece whatever the song ("": the song's own)
    want(choice) {
      const asked = Number(choice.turn ?? 1), twisted = Number(choice.spiral ?? 1);
      turn = Number.isFinite(asked) ? clamp(asked, 0, 2) : 1;
      spiral = Number.isFinite(twisted) ? clamp(twisted, 0, 2) : 1;
      place = choice.place || "";
      stage = choice.scene || "";
      hour = choice.hour > 0 ? clamp((choice.hour - 1) / 20) : null;  // (0: each place's own hours)
      feel.want(choice);
    },
    theme(name, module) {
      if (module) homes[name] = module;
      if (name !== asked) broken.delete(name);
      asked = name;
      next = name && !broken.has(name) && (!homes[name] || name in homes[name].THEMES) ? name : "";
      return next;
    },
    light: lighten,
    // whether the processor draws in place of a graphics card
    soft: /swiftshader|llvmpipe|softpipe|basic render|software/i.test(`${gl.getParameter(gl.RENDERER)} ${gl.getExtension("WEBGL_debug_renderer_info") ? gl.getParameter(37446) : ""}`),
    poke: (what) => figures.poke(what),
    // turns the view by hand (parts of the picture's height, how much nearer, whether a hand still holds it). Only some themes can
    steer: (x, y, near, held) => made[theme]?.steer?.(x, y, near, held) || false,
    stats: () => ({ scale, half, light, ms: spent, cost, every, period, width: W, height: H, heard, now, look, theme, strokes, wide, clock: ears.clock ? ears.clock().time : 0 }),
  };
}
