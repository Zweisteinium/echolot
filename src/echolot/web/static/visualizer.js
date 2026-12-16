// The stage's visualizer (templates/_player.html, static/player.js): what plays, drawn as a sounding.
//
// Each part of the sound has a part of the picture of its own:
// - the spectrum: the rings on the floor. Each ring is one moment of the song, its height the level along the
//   frequencies (bass at the sides, treble in front and behind), and it travels outwards like an echo
// - a beat: the ring of that moment is a brighter, wider one, a ping, and the big cube takes a knock
// - lows: the big cube swells            - mids: the cubes turn faster, the view circles faster
// - highs: the inner cube and the drifting specks light up and glitter
// - eight bands, low to high: the eight small cubes around, each as big as its band is loud
// - the wave itself: the ring around the cubes, the left side's on the left, the right side's on the right
// - loudness: the glow behind it all, how bright the rings are, how close the view is
// - its colour (dull or bright sound): the rings go from blue to teal
// Everything is lines and points whose light adds up, drawn by the graphics card from a few small textures:
// a frame costs the browser a spectrum, two waves and six draw calls. The picture is drawn smaller when frames
// come late (QUALITY), and not at all while the stage is closed or the tab hidden.

const COLS = 64, ROWS = 40, SEGS = 256, WAVE = 256, CUBES = 10, SPECKS = 900;
const F_LOW = 36, F_HIGH = 15000;    // Hz: the spectrum's ends
const FLOOR = -70, RANGE = 50;       // dB: a level's zero and its span
const TILT = 4.5;                    // dB an octave that highs are raised by (music falls about that much)
const ROW_S = 1 / 24;                // a new ring this often
const CUBE_Y = 1.75;                 // the cubes' height over the floor
const QUALITY = { late: 22, fine: 17.5, least: 0.5, step: 0.85, pixels: 3.7e6 };  // ms a frame, the scale's floor and step

const LINES = `#version 300 es
precision highp float;
uniform mat4 u_view;
uniform vec2 u_res;
uniform float u_px;
in vec2 a_corner;            // x: the segment's start (0) or end (1), y: across it (-1, 1)
out float v_across, v_near;
out vec3 v_light;
vec4 ribbon(vec3 a, vec3 b, float width) {  // a segment as a strip, width px to each side, facing the view
  vec4 A = u_view * vec4(a, 1.0), B = u_view * vec4(b, 1.0);
  if (A.w < 0.05 || B.w < 0.05) return vec4(2.0, 2.0, 2.0, 1.0);
  vec2 d = (B.xy / B.w - A.xy / A.w) * u_res;
  float len = length(d);
  vec2 n = len > 1e-4 ? vec2(-d.y, d.x) / len : vec2(0.0, 1.0);
  vec4 P = mix(A, B, a_corner.x);
  P.xy += n * a_corner.y * width * u_px * clamp(7.0 / P.w, 0.5, 2.2) * 2.0 / u_res * P.w;
  v_across = a_corner.y;
  v_near = smoothstep(0.8, 3.2, P.w);
  return P;
}`;
const LINE_LIGHT = `#version 300 es
precision mediump float;
in float v_across, v_near;
in vec3 v_light;
out vec4 o;
void main() {  // a thin core and a soft glow around it
  float d = abs(v_across);
  o = vec4(v_light * v_near * (smoothstep(0.42, 0.16, d) + 0.22 * exp(-d * d * 6.0)), 1.0);
}`;
const RINGS = `${LINES}
uniform sampler2D u_history;  // (COLS + 1) x ROWS: R the level, the last column R the ping and G the loudness
uniform float u_head, u_scroll, u_bright;
uniform vec3 u_blue, u_teal;
in vec2 a_place;              // x: the segment around the ring, y: the ring (0: the newest)
const float COLS = ${COLS}.0, ROWS = ${ROWS}.0, SEGS = ${SEGS}.0;
int row() { return int(mod(u_head - a_place.y + ROWS, ROWS)); }
vec3 point(float seg) {       // bass at the sides, treble in front and behind, turning smoothly from one to the other
  float t = seg / SEGS, col = (0.5 + 0.5 * cos(t * 12.5663706)) * (COLS - 1.0), age = (a_place.y + u_scroll) / ROWS;
  int c = int(col), r = row();
  float level = mix(texelFetch(u_history, ivec2(c, r), 0).r, texelFetch(u_history, ivec2(min(c + 1, ${COLS - 1}), r), 0).r, fract(col));
  float rad = 1.3 + (a_place.y + u_scroll) * 0.27, turn = t * 6.2831853;
  return vec3(sin(turn) * rad, level * 1.25 * smoothstep(0.0, 0.12, age) * (1.0 - 0.35 * age), cos(turn) * rad);
}
void main() {
  vec3 a = point(a_place.x), b = point(a_place.x + 1.0);
  vec2 was = texelFetch(u_history, ivec2(${COLS}, row()), 0).rg;  // (the ring's ping and loudness)
  float age = (a_place.y + u_scroll) / ROWS, fade = smoothstep(0.0, 0.07, age) * pow(1.0 - age, 1.4);
  float lift = clamp((a.y + b.y) * 0.5, 0.0, 1.0);
  vec3 tone = mix(u_blue, u_teal, clamp(u_bright + 0.6 * lift, 0.0, 1.0));
  v_light = (tone * (0.07 + 0.3 * was.g) * (0.4 + 1.9 * lift * lift) + mix(u_teal, vec3(1.0), 0.4) * was.r * 0.5) * fade;
  gl_Position = ribbon(a, b, 2.4 + 1.2 * was.r);
}`;
const WAVES = `${LINES}
uniform sampler2D u_wave;     // WAVE x 1: R the left side's samples, G the right side's
uniform float u_radius, u_swing;
uniform vec3 u_tone;
in float a_seg;
const float N = ${WAVE}.0;
vec3 point(float seg) {       // the right half of the ring is the right side's wave, the left half the left's
  float t = seg / (2.0 * N), along = fract(t * 2.0);
  vec2 both = texelFetch(u_wave, ivec2(int(min(along * N, N - 1.0)), 0), 0).rg;
  float sample_ = (t < 0.5 ? both.g : both.r) * smoothstep(0.0, 0.1, along) * smoothstep(1.0, 0.9, along);
  float turn = t * 6.2831853, rad = u_radius * (1.0 + 0.05 * sample_);
  return vec3(sin(turn) * rad, ${CUBE_Y} + sample_ * u_swing, cos(turn) * rad);
}
void main() {
  v_light = u_tone;
  gl_Position = ribbon(point(a_seg), point(mod(a_seg + 1.0, 2.0 * N)), 3.0);
}`;
const BOXES = `${LINES}
uniform mat4 u_box[${CUBES}];
uniform vec4 u_tint[${CUBES}];  // rgb: its light, a: its lines' width
in vec3 a_from, a_to;
in float a_box;
void main() {
  int i = int(a_box);
  v_light = u_tint[i].rgb;
  gl_Position = ribbon((u_box[i] * vec4(a_from, 1.0)).xyz, (u_box[i] * vec4(a_to, 1.0)).xyz, u_tint[i].a);
}`;
const SPECK = `#version 300 es
precision highp float;
uniform mat4 u_view;
uniform float u_time, u_high, u_spark, u_px;
in vec4 a_seed;
out float v_lit;
void main() {  // each drifts up around the middle; highs light them, each glittering at its own pace
  float turn = a_seed.x * 6.2831853 + u_time * (0.015 + 0.05 * a_seed.z), rad = 2.2 + 9.5 * a_seed.y;
  float y = fract(a_seed.z + u_time * (0.008 + 0.02 * a_seed.w));
  vec4 P = u_view * vec4(sin(turn) * rad, 0.3 + y * 5.5, cos(turn) * rad, 1.0);
  float glitter = pow(0.5 + 0.5 * sin(u_time * (2.0 + 7.0 * a_seed.w) + a_seed.x * 50.0), 6.0);
  float flash = u_spark * step(0.72, fract(a_seed.w * 7.31 + a_seed.y * 3.7));
  v_lit = (0.07 + u_high * (0.2 + 1.3 * glitter) + 1.1 * flash) * smoothstep(0.0, 0.12, y) * smoothstep(1.0, 0.75, y);
  gl_Position = P;
  gl_PointSize = u_px * (1.6 + 4.0 * v_lit) * clamp(7.0 / P.w, 0.5, 3.0);
}`;
const SPECK_LIGHT = `#version 300 es
precision mediump float;
uniform vec3 u_tone;
in float v_lit;
out vec4 o;
void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  o = vec4(u_tone * v_lit * exp(-dot(p, p) * 4.5), 1.0);
}`;
const WATER = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
const WATER_LIGHT = `#version 300 es
precision highp float;
uniform vec2 u_res, u_middle;
uniform vec3 u_tone;
uniform float u_glow, u_time;
out vec4 o;
float grain(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {  // deep water: darker below, a glow behind the cubes in the cover's colour, the corners dimmed
  vec2 uv = gl_FragCoord.xy / u_res, p = (gl_FragCoord.xy - u_middle) / u_res.y;
  vec3 c = mix(vec3(0.010, 0.017, 0.034), vec3(0.016, 0.034, 0.068), uv.y);
  c += u_tone * u_glow * (exp(-dot(p, p) * 4.5) + 0.25 * exp(-dot(p, p) * 0.9));
  c *= 1.0 - 0.55 * dot(uv - 0.5, uv - 0.5);
  o = vec4(c + (grain(gl_FragCoord.xy + fract(u_time)) - 0.5) / 255.0, 1.0);  // (the grain hides the gradient's steps)
}`;

// the glow: the picture's bright parts, a quarter its size and blurred, are added back onto it
const SHRINK = `#version 300 es
precision mediump float;
uniform sampler2D u_src;
uniform vec2 u_size;
out vec4 o;
void main() {  // four taps between texels: a mean of 4 x 4 of them, less what is too dim to glow
  vec2 uv = gl_FragCoord.xy / u_size, d = 1.0 / u_size * 0.25;
  vec3 c = texture(u_src, uv + d * vec2(-1.0, -1.0)).rgb + texture(u_src, uv + d * vec2(1.0, -1.0)).rgb + texture(u_src, uv + d * vec2(-1.0, 1.0)).rgb + texture(u_src, uv + d).rgb;
  o = vec4(max(c * 0.25 - 0.16, 0.0), 1.0);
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
  o = vec4(texture(u_src, uv).rgb + texture(u_glow, uv).rgb * u_much, 1.0);
}`;

const EDGES = [[0, 1], [1, 3], [3, 2], [2, 0], [4, 5], [5, 7], [7, 6], [6, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
const corner = (i) => [i & 1 ? 1 : -1, i & 2 ? 1 : -1, i & 4 ? 1 : -1];
const follow = (now, to, dt, rise, fall) => now + (to - now) * (1 - Math.exp(-dt / (to > now ? rise : fall)));
const hex = (text, fallback) => {
  const m = /^#([0-9a-f]{6})$/i.exec(text.trim());
  return m ? [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16) / 255) : fallback;
};

// what the song is doing right now, from the engine's analysers: read once a frame into the same arrays
function listener(ears) {
  const { all, left, right, ctx } = ears, hz = ctx.sampleRate / all.fftSize;
  const dB = new Float32Array(all.frequencyBinCount), sideL = new Float32Array(left.fftSize), sideR = new Float32Array(right.fftSize);
  const from = new Float32Array(COLS), to = new Float32Array(COLS), tilt = new Float32Array(COLS), raw = new Float32Array(COLS);
  for (let c = 0; c < COLS; c++) {
    from[c] = (F_LOW * (F_HIGH / F_LOW) ** (c / COLS)) / hz;
    to[c] = (F_LOW * (F_HIGH / F_LOW) ** ((c + 1) / COLS)) / hz;
    tilt[c] = Math.min(Math.max(TILT * Math.log2((0.5 * (from[c] + to[c]) * hz) / 1000), -9), 15);
  }
  const span = (lo, hi) => [Math.max(0, Math.round((COLS * Math.log(lo / F_LOW)) / Math.log(F_HIGH / F_LOW))), Math.min(COLS, Math.round((COLS * Math.log(hi / F_LOW)) / Math.log(F_HIGH / F_LOW)))];
  const LOWS = span(F_LOW, 160), MIDS = span(300, 3000), HIGHS = span(5000, F_HIGH);
  const mean = (a, b) => { let sum = 0, top = 0; for (let c = a; c < b; c++) { sum += raw[c]; top = Math.max(top, raw[c]); } return (0.5 * top + (0.5 * sum) / (b - a)) / ceiling; };
  const heard = {
    levels: new Float32Array(COLS), bands: new Float32Array(8), wave: new Float32Array(2 * WAVE), raw,
    low: 0, mid: 0, high: 0, loud: 0, peak: 0, bright: 0.4, lean: 0, kick: 0, spark: 0, beat: false,
  };
  // a band's level between its own recent quiet and loud: each band uses its whole range, whatever the mix
  const quiet = new Float32Array(11), most = new Float32Array(11).fill(0.4), fresh = new Float32Array(2 * WAVE);
  const ranged = (b, x, dt) => {
    const drift = 1 - Math.exp(-dt / 6);
    quiet[b] = x < quiet[b] ? x : quiet[b] + (x - quiet[b]) * drift;
    most[b] = x > most[b] ? x : most[b] + (x - most[b]) * drift;
    const top = Math.max(most[b], 0.3), reach = Math.max(top - quiet[b], 0.3);  // (silence stays at zero)
    return Math.min(Math.max((x - top + reach) / reach, 0), 1) ** 1.6;
  };
  let ceiling = 0.3, lowWas = 0, highWas = 0, lowFlux = 0, highFlux = 0, sinceKick = 1, sinceSpark = 1;
  const start = (side) => {  // a rising crossing of zero to draw from, so the wave stands still
    for (let i = 1; i < side.length - 3 * WAVE; i++) if (side[i - 1] < 0 && side[i] >= 0) return i;
    return 0;
  };
  heard.listen = (dt) => {
    all.getFloatFrequencyData(dB);
    left.getFloatTimeDomainData(sideL);
    right.getFloatTimeDomainData(sideR);
    let top = 0, weight = 0, centre = 0;
    for (let c = 0; c < COLS; c++) {
      const a = from[c], b = to[c];
      let level = -200;
      if (b - a < 1) { const i = Math.min(Math.floor(0.5 * (a + b)), dB.length - 2), f = 0.5 * (a + b) - i; level = dB[i] + (dB[i + 1] - dB[i]) * f; }
      else for (let i = Math.floor(a); i < Math.min(Math.ceil(b), dB.length); i++) level = Math.max(level, dB[i]);
      raw[c] = Number.isFinite(level) ? Math.min(Math.max((level + tilt[c] - FLOOR) / RANGE, 0), 1.2) : 0;
      top = Math.max(top, raw[c]);
    }
    ceiling = Math.max(ceiling * Math.exp(-dt / 8), top, 0.3);  // a quiet song fills the picture too
    for (let c = 0; c < COLS; c++) {
      const level = Math.min((0.25 * raw[Math.max(c - 1, 0)] + 0.5 * raw[c] + 0.25 * raw[Math.min(c + 1, COLS - 1)]) / ceiling, 1);
      heard.levels[c] = follow(heard.levels[c], level * level, dt, 0.018, 0.16);
      weight += level;
      centre += level * c;
    }
    for (let b = 0; b < 8; b++) heard.bands[b] = follow(heard.bands[b], ranged(b, mean(b * (COLS / 8), (b + 1) * (COLS / 8)), dt), dt, 0.02, 0.22);
    const low = ranged(8, mean(...LOWS), dt), mid = ranged(9, mean(...MIDS), dt), high = ranged(10, mean(...HIGHS), dt);
    heard.low = follow(heard.low, low, dt, 0.012, 0.2);
    heard.mid = follow(heard.mid, mid, dt, 0.05, 0.3);
    heard.high = follow(heard.high, high, dt, 0.01, 0.1);
    if (weight > 0.5) heard.bright = follow(heard.bright, centre / weight / COLS, dt, 0.4, 0.4);
    // a beat: the lows jump well above what they just were (and above their usual jumps)
    const jump = Math.max(low - lowWas, 0), hiss = Math.max(high - highWas, 0);
    sinceKick += dt;
    sinceSpark += dt;
    heard.beat = jump > 0.14 + 1.5 * lowFlux && sinceKick > 0.18;
    if (heard.beat) { heard.kick = 1; sinceKick = 0; }
    if (hiss > 0.14 + 1.5 * highFlux && sinceSpark > 0.08) { heard.spark = 1; sinceSpark = 0; }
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
    const l = start(sideL), r = start(sideR), gain = 0.3 / Math.max(heard.peak, 0.25);  // (a quiet wave still swings)
    for (let i = 0; i < WAVE; i++) {
      const a = l + 3 * i, b = r + 3 * i;
      fresh[2 * i] = (sideL[a] + sideL[a + 1] + sideL[a + 2]) * gain;
      fresh[2 * i + 1] = (sideR[b] + sideR[b + 1] + sideR[b + 2]) * gain;
    }
    for (let i = 0; i < 2 * WAVE; i++) {  // (each point with its neighbours: the wave's body, without its hiss)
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
const lookAt = (out, e, c) => {  // (up is +y)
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
const place = (out, at, x, y, z, rx, ry, rz, size) => {  // a cube's matrix: turned (y, then x, then z), sized, put there
  const cx = Math.cos(rx), sx = Math.sin(rx), cy = Math.cos(ry), sy = Math.sin(ry), cz = Math.cos(rz), sz = Math.sin(rz);
  out.set([
    size * (cy * cz + sy * sx * sz), size * cx * sz, size * (-sy * cz + cy * sx * sz), 0,
    size * (-cy * sz + sy * sx * cz), size * cx * cz, size * (sy * sz + cy * sx * cz), 0,
    size * sy * cx, size * -sx, size * cy * cx, 0, x, y, z, 1,
  ], 16 * at);
};

export function create(canvas, ears) {
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: "high-performance" });
  if (!gl) return null;
  const heard = listener(ears), calm = matchMedia("(prefers-reduced-motion: reduce)");
  const style = getComputedStyle(canvas), BLUE = hex(style.getPropertyValue("--accent"), [0.42, 0.66, 0.95]), TEAL = hex(style.getPropertyValue("--accent-2"), [0.25, 0.76, 0.79]);
  const tone = (f, by = 1) => BLUE.map((v, i) => (v + (TEAL[i] - v) * f) * by);
  const proj = new Float32Array(16), cam = new Float32Array(16), view = new Float32Array(16), boxes = new Float32Array(16 * CUBES), tints = new Float32Array(4 * CUBES);
  const ring = new Float32Array(2 * (COLS + 1));
  let draws = null, frame = 0, last = 0, time = 0, head = 0, scroll = 0, ping = 0, scale = 1, slow = 0, quick = 0, hold = 0, spent = 16;
  let orbit = 0, around = 0.6, knock = 0, speed = 0, close = 0;
  const turn = [0.4, 0, 0.2], inner = [0, 0.7, 0], eye = [0, 0, 0], AIM = [0, 1.05, 0], shade = [0, 0, 0];
  const light = (box, f, by, white, width) => {  // a cube's light: blue (f 0) to teal (1), `by` bright, whitened, its lines' width
    for (let i = 0; i < 3; i++) tints[4 * box + i] = (BLUE[i] + (TEAL[i] - BLUE[i]) * f) * by + white;
    tints[4 * box + 3] = width;
  };
  const mixed = (f, by, white) => { for (let i = 0; i < 3; i++) shade[i] = (BLUE[i] + (TEAL[i] - BLUE[i]) * f) * by + white; return shade; };
  const cover = { now: tone(0.5), to: null };

  const build = () => {
    const program = (vertex, light) => {
      const p = gl.createProgram();
      for (const [type, text] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, light]]) {
        const s = gl.createShader(type);
        gl.shaderSource(s, text);
        gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
        gl.attachShader(p, s);
      }
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      const at = {};
      for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const name = gl.getActiveUniform(p, i).name.replace("[0]", ""); at[name] = gl.getUniformLocation(p, name); }
      return { p, at };
    };
    const buffer = (data) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW); return b; };
    const strip = buffer(new Float32Array([0, -1, 1, -1, 1, 1, 0, -1, 1, 1, 0, 1]));
    const shape = (prog, fields, data, each) => {  // a vertex array: the strip's corners, and `data` once per segment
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
      buffer(data);
      const stride = 4 * fields.reduce((sum, [, size]) => sum + size, 0);
      let offset = 0;
      for (const [name, size] of fields) { feed(name, size, stride, offset, each); offset += 4 * size; }
      gl.bindVertexArray(null);
      return vao;
    };
    const texture = (width, height, unit) => {
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, width, height, 0, gl.RG, gl.FLOAT, new Float32Array(2 * width * height));
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      return t;
    };
    const rings = program(RINGS, LINE_LIGHT), waves = program(WAVES, LINE_LIGHT), cubes = program(BOXES, LINE_LIGHT);
    const specks = program(SPECK, SPECK_LIGHT), water = program(WATER, WATER_LIGHT);
    const sheet = () => ({ texture: gl.createTexture(), buffer: gl.createFramebuffer(), w: 0, h: 0 });
    const places = new Float32Array(2 * ROWS * SEGS), segments = Float32Array.from({ length: 2 * WAVE }, (_, i) => i);
    for (let r = 0; r < ROWS; r++) for (let s = 0; s < SEGS; s++) places.set([s, r], 2 * (r * SEGS + s));
    const edges = new Float32Array(7 * 12 * CUBES), seeds = Float32Array.from({ length: 4 * SPECKS }, Math.random);
    for (let b = 0; b < CUBES; b++) EDGES.forEach(([i, j], e) => edges.set([...corner(i), ...corner(j), b], 7 * (12 * b + e)));
    draws = {
      rings, waves, cubes, specks, water, shrink: program(WATER, SHRINK), blur: program(WATER, BLUR), show: program(WATER, SHOW),
      whole: sheet(), small: sheet(), other: sheet(),
      ringShape: shape(rings, [["a_place", 2]], places, 1), waveShape: shape(waves, [["a_seg", 1]], segments, 1),
      cubeShape: shape(cubes, [["a_from", 3], ["a_to", 3], ["a_box", 1]], edges, 1), speckShape: shape(specks, [["a_seed", 4]], seeds, 0),
      history: texture(COLS + 1, ROWS, 0), wave: texture(WAVE, 1, 1),
    };
    gl.disable(gl.DEPTH_TEST);
    gl.blendFunc(gl.ONE, gl.ONE);
  };

  const fit = () => {  // the drawing's size: the canvas's, in device pixels (two a point at most), times the quality's scale
    const dpr = Math.min(devicePixelRatio || 1, 2), w = canvas.clientWidth, h = canvas.clientHeight;
    const most = Math.min(1, Math.sqrt(QUALITY.pixels / Math.max(w * h * dpr * dpr, 1)));
    const W = Math.max(1, Math.round(w * dpr * most * scale)), H = Math.max(1, Math.round(h * dpr * most * scale));
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    const sized = (sheet, width, height) => {  // a sheet to draw into, of this size
      if (sheet.w === width && sheet.h === height) return;
      Object.assign(sheet, { w: width, h: height });
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, sheet.texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      gl.bindFramebuffer(gl.FRAMEBUFFER, sheet.buffer);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, sheet.texture, 0);
    };
    if (!draws) return;
    sized(draws.whole, W, H);
    sized(draws.small, Math.ceil(W / 4), Math.ceil(H / 4));
    sized(draws.other, Math.ceil(W / 4), Math.ceil(H / 4));
  };
  const pass = (prog, to, from, stepX = 0, stepY = 0) => {  // one of the glow's steps: `from` drawn through `prog` into `to` (null: the screen)
    const w = to ? to.w : canvas.width, h = to ? to.h : canvas.height;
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
  const pace = (ms) => {  // frames that come late: a smaller drawing. Back up once they are quick for a while
    spent += (ms - spent) * 0.05;
    slow = spent > QUALITY.late ? slow + 1 : 0;
    quick = spent < QUALITY.fine ? quick + 1 : 0;
    hold = Math.max(0, hold - 1);
    if (slow > 45 && scale > QUALITY.least) { scale = Math.max(QUALITY.least, scale * QUALITY.step); slow = 0; hold = 1800; }
    else if (quick > 600 && scale < 1 && !hold) { scale = Math.min(1, scale / QUALITY.step); quick = 0; }
  };

  const draw = (now) => {
    frame = requestAnimationFrame(draw);
    const ms = last ? now - last : 16.7, dt = Math.min(ms / 1000, 0.1), still = calm.matches ? 0.25 : 1;
    last = now;
    time += dt;
    pace(ms);
    fit();
    heard.listen(dt);
    const { low, mid, high, loud, kick, spark, bands } = heard, W = canvas.width, H = canvas.height, aspect = W / H;

    // the floor's newest ring, ROW_S apart: the levels, and whether a beat fell into it
    ping = Math.max(ping, heard.beat ? 1 : 0);
    scroll += dt / ROW_S;
    gl.activeTexture(gl.TEXTURE0);
    while (scroll >= 1) {
      scroll -= 1;
      head = (head + 1) % ROWS;
      for (let c = 0; c < COLS; c++) { ring[2 * c] = heard.levels[c]; ring[2 * c + 1] = 0; }
      ring[2 * COLS] = ping * still;
      ring[2 * COLS + 1] = loud;
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, COLS + 1, 1, gl.RG, gl.FLOAT, ring);
      ping = 0;
    }
    gl.activeTexture(gl.TEXTURE1);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, WAVE, 1, gl.RG, gl.FLOAT, heard.wave);

    // the view: circling slowly (faster with the mids), nearer when it is loud, further back on a tall screen
    speed = follow(speed, 0.04 + 0.11 * mid, dt, 0.6, 0.6);
    around += dt * speed * still;
    close = follow(close, loud, dt, 0.8, 1.6);
    const tall = 1 + 0.6 * Math.max(1 / aspect - 1, 0), far = (9.6 - 1.1 * close) * tall;
    eye[0] = Math.sin(around) * far; eye[1] = (4.1 + 0.3 * Math.sin(time * 0.13)) * tall; eye[2] = Math.cos(around) * far;
    perspective(proj, 0.8, aspect, 0.1, 80);
    lookAt(cam, eye, AIM);
    multiply(view, proj, cam);
    const middle = (0.5 + (0.5 * (view[5] * CUBE_Y + view[13])) / (view[7] * CUBE_Y + view[15])) * H;  // (the cubes' height on the screen)

    // the cubes: the big one swells with the lows and takes each beat's knock, the inner one and the eight
    // around turn and light up with their bands
    knock = Math.max(knock * Math.exp(-dt / 0.16), heard.beat ? 1 : 0);
    const spin = (0.16 + 1.5 * mid) * dt * still, whirl = (0.3 + 2.8 * high) * dt * still;
    turn[0] += spin * 0.7; turn[1] += spin + 0.4 * low * dt * still; turn[2] += spin * 0.3;
    inner[0] -= whirl * 0.8; inner[1] -= whirl * 1.1; inner[2] -= whirl * 0.5;
    orbit += dt * (0.08 + 0.22 * loud) * still;
    place(boxes, 0, 0, CUBE_Y, 0, turn[0], turn[1], turn[2], 0.5 * (1 + 0.34 * low + 0.2 * knock * still));
    place(boxes, 1, 0, CUBE_Y, 0, inner[0], inner[1], inner[2], 0.23 * (1 + 0.5 * high + 0.12 * low));
    light(0, 0.8, 0.3 + 0.7 * low + 0.6 * knock, 0.3 * knock, 3.4 + 1.2 * knock);
    light(1, 0.05, 0.25 + 1.4 * high, 0.15 * high, 2.8);
    for (let b = 0; b < 8; b++) {
      const a = orbit + (b * Math.PI) / 4, level = bands[b], size = 0.055 + 0.15 * level;
      place(boxes, 2 + b, Math.sin(a) * 3.1, CUBE_Y + Math.cos(a) * 0.4 + 0.35 * level, Math.cos(a) * 3.1, time * (0.3 + 0.05 * b) + 2 * level, a + time * 0.2, b, size);
      light(2 + b, b / 7, 0.16 + 1.2 * level, 0, 2.6);
      for (let i = 0; i < 3; i++) tints[4 * (2 + b) + i] += 0.35 * cover.now[i] * level;  // (a touch of the cover's colour)
    }
    if (cover.to) for (let i = 0; i < 3; i++) cover.now[i] = follow(cover.now[i], cover.to[i], dt, 0.7, 0.7);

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
    gl.disable(gl.BLEND);
    let u = use(draws.water, null);
    gl.uniform2f(u.u_middle, W / 2, middle);
    gl.uniform3fv(u.u_tone, cover.now);
    gl.uniform1f(u.u_glow, 0.03 + 0.09 * close + 0.07 * low);
    gl.uniform1f(u.u_time, time);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.BLEND);
    u = use(draws.rings, draws.ringShape);
    gl.uniform1i(u.u_history, 0);
    gl.uniform1f(u.u_head, head);
    gl.uniform1f(u.u_scroll, scroll);
    gl.uniform1f(u.u_bright, Math.min(Math.max((heard.bright - 0.3) * 2.5, 0), 0.6));
    gl.uniform3fv(u.u_blue, BLUE);
    gl.uniform3fv(u.u_teal, TEAL);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, ROWS * SEGS);
    u = use(draws.specks, draws.speckShape);
    gl.uniform1f(u.u_time, time * still);
    gl.uniform1f(u.u_high, high);
    gl.uniform1f(u.u_spark, spark * still);
    gl.uniform3fv(u.u_tone, mixed(0.6, 0.9, 0.1));
    gl.drawArrays(gl.POINTS, 0, SPECKS);
    u = use(draws.waves, draws.waveShape);
    gl.uniform1i(u.u_wave, 1);
    gl.uniform1f(u.u_radius, 1.5 + 0.14 * close);
    gl.uniform1f(u.u_swing, 0.5 * (0.2 + 0.8 * Math.min(heard.peak * 1.6, 1)));
    gl.uniform3fv(u.u_tone, mixed(0.9, 0.25 + 0.6 * heard.peak, 0.3 * heard.peak));
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, 2 * WAVE);
    u = use(draws.cubes, draws.cubeShape);
    gl.uniformMatrix4fv(u.u_box, false, boxes);
    gl.uniform4fv(u.u_tint, tints);
    gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, 12 * CUBES);
    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
    pass(draws.shrink, draws.small, draws.whole);
    pass(draws.blur, draws.other, draws.small, 1, 0);
    pass(draws.blur, draws.small, draws.other, 0, 1);
    pass(draws.blur, draws.other, draws.small, 2.4, 0);  // (a second, wider turn: a soft halo)
    pass(draws.blur, draws.small, draws.other, 0, 2.4);
    gl.useProgram(draws.show.p);
    gl.activeTexture(gl.TEXTURE3);
    gl.bindTexture(gl.TEXTURE_2D, draws.small.texture);
    gl.uniform1i(draws.show.at.u_glow, 3);
    gl.uniform1f(draws.show.at.u_much, 0.95 + 0.45 * close);
    pass(draws.show, null, draws.whole);
  };

  const start = () => {
    if (frame) return;
    try { if (!draws) build(); } catch (e) { console.error(e); draws = null; return; }
    last = 0;
    frame = requestAnimationFrame(draw);
  };
  const stop = () => { cancelAnimationFrame(frame); frame = 0; };
  canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); stop(); draws = null; });
  canvas.addEventListener("webglcontextrestored", start);
  return {
    start, stop,
    // the cover's colour for the glow: kept vivid, never darker than the water needs
    tint(rgb) {
      const top = rgb ? Math.max(...rgb, 0.01) : 0;
      cover.to = rgb ? rgb.map((v, i) => 0.7 * (v / top) + 0.3 * tone(0.5)[i]) : tone(0.5);
    },
    stats: () => ({ scale, ms: spent, width: canvas.width, height: canvas.height, heard }),
  };
}
