// The festival theme: you float over the crowd at night before a vast stage, and each part of the sound has a part of
// the show. A four-dimensional figure hangs above the stage. A light operator phrases it all in 4, 8 and 16 bars, and
// the song's kind picks the show (SHOWS). What stands, flies and is worn is in gear.js, the land around in places.js, the ship
// and what else is out in space in ships.js.
// A frame, in linear light: the haze is marched at a quarter size and kept over frames, the air (beams, smoke, glow) at
// half size, a small mirrored pass feeds the floor, and sky, stage, lines and crowd are drawn at the picture's size, which
// FILM enlarges to the canvas. A slow card gets a smaller picture first, coarser air and fewer dancers last (f.fine)

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const frac = (x) => x - Math.floor(x);
const follow = (now, to, dt, rise, fall = rise) => now + (to - now) * (1 - Math.exp(-dt / (to > now ? rise : fall)));
const pick = (seed, n) => (Math.imul((seed ^ (seed >>> 15)) + 0x9e3779b9, 0x85ebca6b) >>> 8) % n;
const kicked = (heard, now) => (now.beat.lock > 0.5 ? now.beat.hit && (now.hush < 0.3 || heard.kick > 0.5) : heard.beat);

// Large flashes: never closer than this (at most three a second) and never brighter than FLASH_MOST, the photosensitive
// epilepsy limits of WCAG 2.3.1. A roll's strobes go faster only from place to place, each small
const FLASH_GAP = 0.334, FLASH_MOST = 0.75;
const FLIGHT = 24;  // seconds the view stays with the figure in a break
const HARD = 0.75;                   // (now.drop, feel.js: 0 to 1)

const STAGE = 46;                    // metres
const ROWS = 128, WIDTH = 66;        // the last two seconds of sound: a row each 1/60 s, 64 columns plus two for hits and melody
const RINGS = 7, BLADES = 34;
const EDGES = 1200, PIECES = 10, ECHOES = 10;  // the figure's edges, pieces per edge, moments of echo
const SOFT = 1.6;  // the sky's and the far land's pixels per point of the screen, at most
const DRONES = 4608, CONFETTI = 1100, SPARKS = 1152, SPOTS = 12, JETS = 8, PUFFS = 26;
const LAMPS = 48, LASERS = 72, SHEETS = 6, POOLS = 8;  // (lamps wandering over the crowd)
const JOINTS = 21, FRAMES = 128, COUNT = 8;  // (a dance: its points, 17 of the body and 4 of a toy, how finely its beats are cut, and how many there are)

const FRAME = { view: 4, was: 4, eye: 1, right: 1, up: 1, ahead: 1, size: 1, beat: 1, sound: 1, mood: 1, show: 1, rig: 1, a: 1, b: 1, c: 1, hot: 1, lead: 1, below: 1, above: 1, pool: POOLS, aim: POOLS, tint: POOLS };  // (how many vec4 each)
const HEAD = `#version 300 es
precision highp float;
precision highp sampler3D;
layout(std140) uniform Frame {
  mat4 view, was;
  vec4 eye;
  vec4 right, up, ahead;
  vec4 size;
  vec4 beat;
  vec4 sound;
  vec4 mood;
  vec4 show;
  vec4 rig;
  vec4 a, b, c, hot, lead, below, above;
  vec4 pool[${POOLS}], aim[${POOLS}], tint[${POOLS}];
};
float hash(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
vec3 shade(float k) { k = clamp(k, 0.0, 1.0) * 2.0; return k < 1.0 ? mix(a.rgb, b.rgb, smoothstep(0.2, 0.8, k)) : mix(b.rgb, c.rgb, smoothstep(0.2, 0.8, k - 1.0)); }
`;
const SOUND = `
uniform sampler2D u_sound;
int row(float ago) { return (int(size.w) - int(ago) + ${2 * ROWS}) % ${ROWS}; }
vec4 told(float at, float ago) {
  float c = clamp(at, 0.0, 1.0) * 63.0;
  int i = int(c), r = row(ago);
  return mix(texelFetch(u_sound, ivec2(i, r), 0), texelFetch(u_sound, ivec2(min(i + 1, 63), r), 0), fract(c));
}
vec4 hits(float ago) { return texelFetch(u_sound, ivec2(64, row(ago)), 0); }
vec4 voice(float ago) { return texelFetch(u_sound, ivec2(65, row(ago)), 0); }
`;
const POOLED = `
vec3 pooled(vec3 at, vec3 n) {  // the light of the wandering lamps on a surface
  vec3 sum = vec3(0.0);
  for (int i = 0; i < ${POOLS}; i++) {
    vec3 v = at - pool[i].xyz;
    float s = dot(v, aim[i].xyz), r = length(v - s * aim[i].xyz) / (0.3 + s * pool[i].w);
    if (s > 0.0 && r < 1.0 && s < 60.0) sum += tint[i].rgb * smoothstep(1.0, 0.72, r) * (0.75 + 0.35 * sin(r * 9.0)) * max(dot(n, -aim[i].xyz) * 0.85 + 0.15, 0.0);
  }
  return sum;
}
`;
const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
// a line from p to q as a strip facing the view, never thinner than `least` pixels (it gets dimmer instead), cut where
// it passes behind the eye
const RIBBON = `
uniform vec2 u_sheet;
out float v_across, v_thin, v_near;
vec4 ribbon(vec3 p, vec3 q, vec2 corner, float metres, float least) {
  vec4 A = view * vec4(p, 1.0), B = view * vec4(q, 1.0);
  const float NEAR = 0.4;
  if (A.w < NEAR && B.w < NEAR) return vec4(2.0, 2.0, 2.0, 1.0);
  if (A.w < NEAR) A = mix(A, B, (NEAR - A.w) / (B.w - A.w));
  else if (B.w < NEAR) B = mix(B, A, (NEAR - B.w) / (A.w - B.w));
  vec2 d = (B.xy / B.w - A.xy / A.w) * u_sheet;
  float len = length(d);
  vec2 n = len > 1e-4 ? vec2(-d.y, d.x) / len : vec2(0.0, 1.0);
  vec4 P = mix(A, B, corner.x);
  float wide = metres * u_sheet.y * 0.5 / (up.w * P.w), px = clamp(wide, least, 0.05 * u_sheet.y);
  P.xy += (n * corner.y + (len > 1e-4 ? d / len : vec2(0.0)) * (corner.x * 2.0 - 1.0) * 0.15) * px * 2.0 / u_sheet * P.w;
  v_across = corner.y;
  v_thin = min(wide / px, 1.0);
  v_near = smoothstep(0.5, 3.0, P.w);
  return P;
}`;

// ---- the haze, marched at a quarter size. Each frame samples other depths and keeps most of the last ones, so a few
// steps look like a hundred
const MARCH = 14, GLOWS = 5;
const HAZE = `${HEAD}
uniform vec2 u_sheet, u_keep;     // (share of the last picture kept, this frame's shift)
uniform sampler3D u_smoke;
uniform sampler2D u_was;
uniform vec4 u_from[${GLOWS}], u_glow[${GLOWS}];
uniform vec4 u_sun, u_day;
out vec4 o;
void main() {
  vec2 p = gl_FragCoord.xy / u_sheet * 2.0 - 1.0;
  vec3 d = normalize(ahead.xyz + right.xyz * p.x * right.w + up.xyz * p.y * up.w), sum = vec3(0.0);
  float seen = 1.0, end = min(d.y < -0.001 ? eye.y / -d.y : 90.0, 90.0), shift = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))) + u_keep.y), last = 1.0;
  float to = max(dot(d, u_sun.xyz), 0.0); vec3 dawn = u_day.rgb * (0.10 + 0.9 * pow(to, 6.0) + 3.0 * pow(to, 40.0)) * smoothstep(-0.02, 0.05, u_sun.y);
  for (int i = 0; i < ${MARCH}; i++) {
    float k = (float(i) + shift) / ${MARCH}.0, t = 1.0 + (end - 1.0) * k * (0.4 + 0.6 * k), step_ = t - last;
    vec3 at = eye.xyz + d * t, drift = vec3(eye.w * 0.35, -eye.w * 0.1, eye.w * 0.2);
    float cloud = textureLod(u_smoke, (at + drift) * 0.031, 0.0).r * 0.65 + textureLod(u_smoke, (at + drift * 1.7) * 0.083, 0.0).r * 0.35;
    float dense = (0.35 + 1.3 * smoothstep(0.42, 0.80, cloud)) * exp(-max(at.y, 0.0) / 9.0) * 0.0034;
    vec3 light = dawn;
    for (int k2 = 0; k2 < ${GLOWS}; k2++) { vec3 to = u_from[k2].xyz - at; light += u_glow[k2].rgb * (1.0 - 0.75 * show.z) / (1.0 + dot(to, to) / (u_from[k2].w * u_from[k2].w)); }
    if (show.w > 0.01) {          // (the machines' fog: low, it rolls from the stage over the floor and takes the show's light)
      float roll = textureLod(u_smoke, (at + vec3(eye.w * 0.25, 0.0, eye.w * 0.9)) * vec3(0.055, 0.11, 0.055), 0.0).r, out_ = at.z + ${STAGE}.0, low = show.w * exp(-max(at.y, 0.0) * 0.62) * smoothstep(0.30, 0.68, roll * 0.7 + cloud * 0.3) * smoothstep(-14.0, 2.0, out_) * smoothstep(20.0 + 60.0 * show.w, 10.0, out_) * 0.055;
      dense += low; light += (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(at.x * 0.07 + beat.x * 0.1)) * (0.30 + 0.35 * beat.y + 0.3 * sound.x) * rig.x * exp(-max(out_, 0.0) * 0.030) + above.rgb * 1.5) * low / max(dense, 1e-5);
    }
    light = mix(light, vec3(dot(light, vec3(0.3, 0.55, 0.15))), 0.18) * mix(1.0, 0.60, clamp(a.r * 1.4 - a.g * 3.0 - a.b * 1.5, 0.0, 1.0));  // (deep red fog is heavy)
    sum += light * dense * step_ * seen;
    seen *= exp(-dense * step_ * 0.5);
    last = t;
  }
  vec4 P = was * vec4(eye.xyz + d * min(end, 32.0), 1.0);
  vec2 uv = P.xy / max(P.w, 0.1) * 0.5 + 0.5;
  float keep = P.w > 0.1 && all(greaterThan(uv, vec2(0.0))) && all(lessThan(uv, vec2(1.0))) ? u_keep.x : 0.0;
  o = vec4(mix(sum, textureLod(u_was, uv, 0.0).rgb, keep), 1.0);
}`;
const COPY = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_sheet;
uniform float u_grain, u_much;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_sheet;
  vec3 c = textureLod(u_src, uv, 0.0).rgb * u_much;
  o = vec4(max(c + (fract(sin(dot(gl_FragCoord.xy + u_grain, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 170.0, 0.0), 0.0);
}`;

// ---- the stage's surfaces, each a rectangle in the room
const BLADE = 0, SCREEN = 1, DARK = 2, STROBE = 3, FRONT = 4, TUBE = 5, TRUSS = 6, WALL = 7;
const PANEL = `${HEAD}${SOUND}
in vec2 a_corner;
in vec4 a_at, a_u, a_v;
uniform vec3 u_shape;
uniform vec2 u_come;            // how far the stage stands (0 to 1), and whether it is the one that leaves
out vec2 v_uv;
flat out float v_come;
flat out vec4 v_is;             // kind, number, place, metres a pixel
flat out vec2 v_half;
void formed(float kind, float ring, float j, float side, float level, out vec3 at, out vec3 u, out vec3 v) {
  float k = j / 16.0, back = -${STAGE}.0;
  if (kind < 0.5) { at = a_at.xyz; u = a_u.xyz; v = a_v.xyz; }
  else if (kind < 1.5) {
    float t = mix(-0.02, 1.5, k), c = side * cos(t), s = sin(t);
    at = vec3(17.0 * c, 9.5 + 15.0 * s, back + 3.0 + ring * 6.4); u = vec3(-s, c, 0.0) * 0.72; v = normalize(vec3(c, s, 0.9)) * 1.25;
  } else if (kind < 2.5) {
    at = vec3(side * (7.4 + 1.02 * j), 5.6 + ring * 2.95, back + 2.0 + 0.25 * j); u = vec3(0.40, 0.0, side * 0.1); v = vec3(0.0, 1.32, 0.0);
  } else if (kind < 3.5) {
    float x = side * (0.95 + 1.9 * j);
    at = vec3(x, 29.0 - 0.010 * x * x - 1.1 * ring + 1.3 * sin(x * 0.22 + ring * 0.8 + eye.w * 0.5 * size.z) - 0.8 * level, back + 2.0 + ring * 5.6); u = vec3(0.72, 0.0, 0.0); v = vec3(0.0, 0.62, -0.95);
  } else if (kind < 4.5) {
    float flap = 0.09 * sin(eye.w * 0.9 * size.z), t = 1.15 - 1.25 * k + flap * k, out_ = 6.2 + 1.18 * j;
    vec2 dir = vec2(side * cos(t + 0.35), sin(t + 0.35));
    at = vec3(side * out_, 9.0 + 11.0 * sin(1.7 * k) + 22.0 * flap * k * k, back + 1.0 + ring * 0.9) + vec3(dir, 0.0) * ring * (0.75 + 0.95 * k); u = vec3(-dir.y, dir.x, 0.0) * 0.46; v = vec3(dir, 0.0) * 0.86;
  } else if (kind > 5.5 && kind < 6.5) {                          // columns, the tallest at the gate
    at = vec3(side * (12.6 + 2.05 * ring), 5.4 + (1.52 - 0.11 * ring) * j, back + 1.0 + 1.1 * ring); u = vec3(0.84, 0.0, side * 0.12); v = vec3(0.0, 0.64 - 0.045 * ring, 0.0);
  } else if (kind > 5.5 && kind < 7.5) {                          // gables, one before the other
    vec2 low = vec2(12.0 + 2.2 * ring, 5.0), high = vec2(0.9, 28.0 + 1.9 * ring), way = normalize(high - low), p = mix(low, high, k + 0.03);
    at = vec3(side * p.x, p.y, back + 1.4 + 1.5 * ring); u = vec3(side * way.x, way.y, 0.0) * (0.70 + 0.03 * ring); v = vec3(side * way.y, -way.x, 0.0) * 0.62;
  } else if (kind > 5.5 && kind < 8.5) {                          // a bird's long feathers, each ring one of them
    float t = mix(1.18, -0.02, ring / 6.0) + 0.045 * sin(eye.w * 0.8 * size.z - 0.5 * k), long_ = 1.52 - 0.13 * abs(ring - 2.0), r = 3.2 + long_ * j, droop = 0.010 * r * r; vec2 dir = normalize(vec2(cos(t), sin(t) - 0.018 * r));
    at = vec3(side * (5.2 + r * cos(t)), 13.2 + 0.7 * ring * 0.4 + r * sin(t) - droop, back + 3.6 - 0.45 * ring); u = vec3(-side * dir.y, dir.x, 0.0) * (0.86 - 0.42 * k); v = vec3(side * dir.x, dir.y, 0.0) * (long_ * 0.43);
  } else if (kind > 5.5 && kind < 9.5) {                          // squares on their corners, one in the other
    float R = 7.6 + 2.15 * ring, from = 0.5 - 0.5 * min(1.0, 11.0 / R), q = mix(from, 1.0, (j + 0.5) / 17.0), x = R * (1.0 - abs(2.0 * q - 1.0)), up_ = q < 0.5 ? 1.0 : -1.0;
    at = vec3(side * x, 15.6 + R * (2.0 * q - 1.0) * 0.94, back + 0.6 + ring * 1.5); u = vec3(side * up_, 1.0, 0.0) * R * (1.0 - from) * 0.045; v = vec3(side, -up_, 0.0) * 0.60;
  } else if (kind > 5.5 && kind < 10.5) {                         // a curtain in long waves
    float x = side * (0.95 + 1.85 * j), w = x * 0.16 + 0.55 * ring - eye.w * 0.45 * size.z;
    at = vec3(x, 15.0 + 2.3 * ring + 1.4 * sin(w), back + 2.0 + 0.4 * ring + 1.6 * cos(w)); u = vec3(0.74, 0.18 * cos(w), 0.0); v = vec3(0.0, 1.06, 0.30 * sin(w));
  } else if (kind > 5.5) {                                        // a barrel that turns over the stage
    float t = 6.2832 * ring / 7.0 + eye.w * 0.22 * size.z + 0.10 * j, c = cos(t), s = sin(t), r = 8.0 + 0.17 * j;
    at = vec3(side * (0.95 + 1.85 * j), 16.5 + r * c, back + 9.0 + r * s * 0.8); u = vec3(0.74, 0.0, 0.0); v = vec3(0.0, -s, c * 0.8) * 1.45;
  } else {
    float t = 1.5708 - side * (k + 0.03) * 3.05 + ring * 0.34 + eye.w * 0.11 * size.z, r = 7.6 + ring * 2.35, c = cos(t), s = sin(t);
    at = vec3(r * c, 14.4 + 0.55 * r * s, back + 1.0 + ring * 1.2 - 2.5 * s); u = vec3(-s, 0.62 * c, 0.0) * (0.09 * r); v = vec3(c, 0.62 * s, 0.0) * 0.95;
  }
}
void main() {
  vec3 u = a_u.xyz, v = a_v.xyz, at = a_at.xyz;
  vec2 q = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
  v_come = 1.0;
  if (a_at.w > 0.5 && u_come.x < 1.0) {                         // (screens and tubes unfold one after the other)
    float own = 0.55 * hash(vec2(a_u.w * 0.37 + a_at.w * 7.0, a_v.w + 3.0)), go = smoothstep(own, own + 0.45, u_come.x);
    v_come = go; at = mix(vec3(0.0, 13.0, at.z), at, mix(u_come.y > 0.5 ? 1.30 : 0.62, 1.0, go)); u *= go; v *= go * go;
  } else if (a_at.w < 0.5 && u_come.y > 0.5) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }  // (its blades have gone over to the new one)
  if (a_at.w < 0.5) {
    float ring = floor(a_u.w / 64.0), i = mod(a_u.w, 64.0), side = i < ${BLADES / 2}.0 ? -1.0 : 1.0, j = mod(i, ${BLADES / 2}.0), ago = ring * 4.0, level = 0.25 * (told(a_v.w, ago).r + told(a_v.w, ago + 9.0).r + told(a_v.w, ago + 18.0).r + told(a_v.w, ago + 27.0).r);  // (where they stand never jumps: only their light does)
    float own = hash(vec2(a_u.w, 5.0)), go = smoothstep(own * 0.35, own * 0.35 + 0.65, u_shape.z);
    formed(u_shape.x, ring, j, side, level, at, u, v);
    if (go > 0.0) {
      vec3 at2, u2, v2;
      formed(u_shape.y, ring, j, side, level, at2, u2, v2);
      at = mix(at, at2, go) + vec3(0.0, 0.0, 3.0 * go * (1.0 - go)); if (dot(u, u2) < 0.0) u2 = -u2;
      float lu = mix(length(u), length(u2), go), lv = mix(length(v), length(v2), go); u = normalize(mix(normalize(u), normalize(u2), go) + 1e-4) * lu; v = mix(normalize(v), normalize(v2), go); v = normalize(v - normalize(u) * dot(v, normalize(u)) + vec3(0.0, 0.0, 2e-3)) * lv;
    }
    float tip = (0.34 * sin(eye.w * 0.31 * size.z + ring * 0.9) - 0.30 * level) * (0.4 + 0.6 * size.z);
    v = v * cos(tip) + normalize(cross(u, v)) * length(v) * sin(tip);
    v *= 0.92 + 0.12 * level;
  }
  vec4 P = view * vec4(at + u * q.x + v * q.y, 1.0);
  v_uv = q;
  v_half = vec2(length(u), length(v));
  v_is = vec4(a_at.w, a_u.w, a_v.w, max((view * vec4(at, 1.0)).w, 0.5) * up.w * 2.0 / size.y);
  gl_Position = P.w < 0.3 ? vec4(2.0, 2.0, 2.0, 1.0) : P;
}`;
const PANEL_LIGHT = `${HEAD}${SOUND}
uniform sampler2D u_air, u_wave;
uniform sampler3D u_smoke;
uniform vec4 u_film;            // (the blades' pattern, the screens', the phrase's progress, the show's sharpness)
uniform vec4 u_strobe;
uniform vec3 u_shape;
uniform float u_only;
uniform vec4 u_pulse;           // (the figure's and screens' jolt on the beat, a build, the wall's outline, how far the stage has faded in)
in vec2 v_uv;
flat in vec4 v_is;
flat in vec2 v_half;
flat in float v_come;
out vec4 o;
float line(float d, float wide) { return exp(-d * d / (wide * wide)); }
// the great screen behind the figure (p: metres from its middle)
vec3 wall(vec2 p) {
  p *= 1.0 - 0.07 * u_pulse.x;
  float r = length(p), k = r / 21.0, turn = atan(p.x, p.y);
  if (u_film.z < 0.5) {
    float n = 12.0, fold = abs(fract(turn * n / 6.2832 + 0.02 * beat.x + 0.10 * sin(r * 0.35 - beat.x * 0.4)) - 0.5) * 2.0, deep = log(r + 0.6) * 3.2 - beat.x * 0.25, cell = fract(deep), id = floor(deep);
    vec4 s = told(fold * 0.7 + 0.1, 5.0 + k * 34.0);
    float line_ = smoothstep(0.10, 0.02, abs(cell - 0.5 - 0.34 * (fold - 0.5) * sin(id * 1.7 + beat.x * 0.3))) + 0.6 * smoothstep(0.05, 0.01, abs(fold - 0.5) * r * 0.10);
    return shade(fract(id * 0.23 + 0.03 * beat.x)) * (line_ * (0.12 + 1.5 * s.r * s.r) + 0.10 * s.r * cell) + hot.rgb * hits(k * 50.0).x * hits(k * 50.0).x * line_ * 0.2;
  } else if (u_film.z < 1.5) {
    vec2 q = p * vec2(1.0, 1.1547) * 0.55, ip = floor(vec2(q.x + 0.5 * mod(floor(q.y), 2.0), q.y)), f = vec2(fract(q.x + 0.5 * mod(floor(q.y), 2.0)), fract(q.y)) - 0.5;
    float far = length(ip) / 13.0, own = hash(ip), level = told(clamp(far * 0.9 + 0.1 * own, 0.0, 1.0), far * 26.0).r, hex = max(abs(f.x), abs(f.x) * 0.5 + abs(f.y) * 0.87), in_ = smoothstep(0.47, 0.42, hex);
    return shade(fract(far * 0.8 + 0.25 * own + beat.x * 0.02)) * in_ * (0.04 + 1.7 * level * level * smoothstep(0.10, 0.40, hex) + 0.5 * level * step(0.86, own)) + hot.rgb * in_ * step(0.93, hash(ip + floor(beat.x * 2.0))) * beat.w * 0.8;
  } else if (u_film.z < 2.5) {
    vec2 q = p * 0.05;
    float t = eye.w * 0.05, w1 = textureLod(u_smoke, vec3(q * 0.55, t), 0.0).r, w2 = textureLod(u_smoke, vec3(q.yx * 0.7 + w1 * 0.8, t * 1.3), 0.0).r, f = (w2 * 9.0 + q.y * 2.0 + w1 * 3.0 - beat.x * 0.12) * 3.0, d = abs(fract(f) - 0.5);
    float level = told(clamp(w2 * 1.4 - 0.2, 0.0, 1.0), 4.0).r;
    return shade(w2 * 1.3 - 0.1) * (smoothstep(0.5, 0.0, d) * 0.10 + pow(1.0 - 2.0 * d, 14.0) * (0.25 + 1.6 * level)) * (0.6 + 0.6 * sound.y);
  }
  vec3 c = vec3(0.0);
  float x = p.x / 21.0, y = (p.y + 8.4) / 29.0;
  for (int i = 15; i >= 0; i--) {
    float f = (float(i) + 1.0 - fract(beat.x * 0.5)) / 16.0, w = 1.0 / (0.25 + 1.5 * f), level = told(abs(x) / w * 0.62 + 0.02, float(i) * 6.0).r, top = 0.03 + 0.50 * (1.0 - w * 0.42) + level * level * 0.30 * w;
    if (y < top) c *= 0.04;
    c += mix(shade(1.0 - f), hot.rgb, 0.35 * level) * line(y - top, 0.0035 + 0.006 * w * 0.4) * (1.0 - f) * (0.4 + 2.0 * level);
  }
  return c;
}
vec3 blade(float ring, float at, float side) {
  float ago = ring * 2.0, v = v_uv.y * 0.5 + 0.5, k = ring / ${RINGS - 1}.0;
  vec4 s = told(at, ago), h = hits(ago);
  s = mix(s, 0.34 * told(at, ago + 5.0) + 0.33 * told(at, ago + 10.0) + 0.33 * told(at, ago + 15.0), 0.55 + 0.4 * mood.y);
  float level = s.r * mix(1.0, 2.0 * (side < 0.0 ? rig.z : rig.w), 0.7);
  float meter = smoothstep(level + 0.05, level - 0.05, v) * (0.35 + 0.65 * v), rim = line(v - level, 0.09) * smoothstep(0.03, 0.15, level);
  vec3 tone = shade(fract(0.75 * k + 0.35 * at + 0.02 * beat.x)), c;
  if (u_film.x < 0.5) c = tone * meter * 1.1 + mix(tone, hot.rgb, 0.35) * rim;
  else if (u_film.x < 1.5) {
    float turn = at * 6.0 * side + ring * 0.35 - beat.x * 0.25;
    c = tone * pow(0.5 + 0.5 * cos(turn * 6.2832), 6.0) * (0.35 + 1.1 * level) + tone * 0.25 * meter;
  } else if (u_film.x < 2.5) {
    float own = beat.x + 1.0 - 0.03 * ring, on = step(0.62, fract(sin((floor(at * 9.0) + ring * 3.0 + floor(own) * 7.0) * 12.99) * 43758.5)) * (0.25 + 0.75 * exp(-2.5 * fract(own) * size.z));
    c = mix(tone, hot.rgb, 0.25) * on * (0.4 + 0.8 * sound.x) + tone * rim * 0.6;
  } else if (u_film.x > 3.5 && u_film.x < 4.5) {                // a ring runs outwards with every beat
    float run = fract(beat.x) * 9.0 - ring, on = exp(-run * run * 0.9) + 0.35 * exp(-(run + 9.0) * (run + 9.0) * 0.5);
    c = mix(tone, hot.rgb, 0.12) * on * (0.40 + 0.55 * sound.x) + tone * (0.16 + 0.40 * level * meter);
  } else if (u_film.x > 3.5 && u_film.x < 5.5) {                  // black and white of a chessboard change places on the beat
    float own = mod(ring + floor(at * 17.0) + floor(beat.x), 2.0), old = exp(-3.0 * fract(beat.x));
    c = tone * mix(0.17, 0.40 + 0.36 * old, own);
  } else if (u_film.x > 3.5) {                                    // a bar sweeps across, there and back over four beats
    float to = abs(fract(beat.x * 0.25) * 2.0 - 1.0), d = (side < 0.0 ? 1.0 - at : 1.0 + at) * 0.5 - to, on = exp(-d * d * 60.0);
    c = mix(tone, hot.rgb, 0.12 * on) * (0.24 + 0.55 * on + 0.20 * exp(-abs(d) * 5.0)) + tone * 0.22 * level * meter;
  } else {
    float wave = 0.5 + 0.5 * sin(6.2832 * (k * 1.2 - beat.x * 0.125 + 0.35 * sin(at * 5.0 + eye.w * 0.3)));
    c = shade(fract(k * 0.6 + at * 0.5 + beat.x * 0.03)) * (0.15 + 0.85 * wave * wave * wave) * (0.3 + 0.9 * level) ;
  }
  c += mix(tone, hot.rgb, 0.12) * h.x * h.x * 1.1 * (1.0 - 0.75 * k) * (0.4 + 0.6 * v);
  float cell = hash(vec2(at * 977.0 + ring, floor(v * 9.0) + floor(eye.w * 14.0)));
  c += hot.rgb * step(0.91, cell) * beat.w * 1.5 * (1.0 - 0.7 * mood.y) * smoothstep(0.1, 0.8, at);
  return c;
}
vec3 film(vec2 p, float side) {
  vec3 c = vec3(0.0);
  float torn = hash(vec2(floor(p.y * 9.0), floor(beat.x * 4.0))) - 0.5;
  p *= 1.0 - 0.16 * u_pulse.x; p.x += torn * step(0.30, abs(torn)) * (0.9 * u_pulse.y * u_pulse.x + 0.10 * u_pulse.x);  // (they jolt on the beat and tear in a build)
  float x = side < 0.0 ? 0.5 - 0.5 * p.x : 0.5 + 0.5 * p.x, y = 0.5 + 0.5 * p.y;
  if (u_film.y < 0.5) {
    float n = 26.0, at = (floor(x * n) + 0.5) / n, level = told(at, 0.0).r, in_ = abs(fract(x * n) - 0.5);
    c = shade(y * 0.8 + 0.2 * at) * smoothstep(0.44, 0.36, in_) * (smoothstep(level * 0.92 + 0.01, level * 0.92 - 0.01, y) + 0.06) + hot.rgb * line(y - level * 0.92 - 0.02, 0.015) * smoothstep(0.44, 0.36, in_);
  } else if (u_film.y < 1.5) {
    float w = side < 0.0 ? texelFetch(u_wave, ivec2(int(x * 255.0), 0), 0).r : texelFetch(u_wave, ivec2(int(x * 255.0), 0), 0).g, off = y - 0.5 - 0.42 * w * (0.4 + 0.6 * sound.w);
    c = shade(0.5 + w) * (line(off, 0.02) * 1.3 + 0.35 * line(off, 0.11)) + b.rgb * 0.10 * line(y - 0.5, 0.4) * sound.x;
  } else if (u_film.y < 2.5) {
    for (int i = 9; i >= 0; i--) {
      float f = float(i) / 9.0, base = 0.06 + 0.72 * f, level = told(abs(x * 2.0 - 1.0), float(i) * 7.0).r, top = base + level * 0.24 * (1.0 - 0.4 * f);
      if (y < top) c *= 0.12;
      c += mix(shade(1.0 - f), hot.rgb, 0.3 * level) * line(y - top, 0.010 + 0.004 * f) * (1.1 - 0.7 * f);
    }
  } else if (u_film.y < 3.5) {
    vec2 q = p * vec2(v_half.x / v_half.y, 1.0);
    float r = length(q), ago = r * 62.0;
    c = shade(fract(r * 0.5 - beat.x * 0.06)) * (hits(ago).x * hits(ago).x * 1.5 + told(abs(atan(q.x, q.y)) / 3.1416, ago * 0.5).r * 0.55) * exp(-r * 0.6);
  } else if (u_film.y > 4.5 && u_film.y < 5.5) {                // shapes in shapes, a step further on every beat
    vec2 q = p * vec2(v_half.x / v_half.y, 1.0); float step_ = floor(beat.x) + smoothstep(0.0, 0.25, fract(beat.x)), t = step_ * 0.3927, n = 3.0 + mod(floor(beat.x / 16.0), 4.0), seg = 6.2832 / n, turn = atan(q.x, q.y) + t;
    float r = length(q) * cos(mod(turn, seg) - 0.5 * seg) / cos(0.5 * seg), f = r * 4.2 - step_ * 0.5, d = abs(fract(f) - 0.5), level = told(clamp(r * 0.55, 0.0, 1.0), 10.0 * r).r;
    c = mix(shade(fract(floor(f) * 0.31)), hot.rgb, 0.25 * u_pulse.x) * (smoothstep(0.24, 0.16, d) * (0.18 + 1.1 * level + 0.5 * u_pulse.x));
  } else if (u_film.y > 5.5) {                                    // the spectrum as a sun
    vec2 q = p * vec2(v_half.x / v_half.y, 1.0); float turn = abs(atan(q.x, q.y)) / 3.1416, n = 30.0, at = (floor(turn * n) + 0.5) / n, level = told(at, 2.0).r, r = length(q), in_ = smoothstep(0.42, 0.30, abs(fract(turn * n) - 0.5)), low = 0.30 + 0.10 * u_pulse.x;
    c = shade(at) * in_ * smoothstep(low, low + 0.02, r) * smoothstep(low + 0.05 + 0.75 * level, low + 0.03 + 0.75 * level, r) * 1.1 + mix(shade(0.5), hot.rgb, 0.4) * (line(r - low + 0.05, 0.02) + 0.5 * u_pulse.x * smoothstep(low - 0.06, 0.0, r));
  } else {
    float n = textureLod(u_smoke, vec3(p * vec2(0.42, 0.25), eye.w * 0.05), 0.0).r, m = textureLod(u_smoke, vec3(p.yx * 0.35 + n * 0.55, eye.w * 0.04 + side), 0.0).r;
    c = shade(smoothstep(0.3, 0.7, m)) * smoothstep(0.36, 0.72, n) * (0.35 + 0.9 * sound.y) + hot.rgb * smoothstep(0.66, 0.9, m * (0.8 + 0.4 * sound.x)) * 0.3;
  }
  return c;
}
void main() {
  if (v_is.x > 5.5 && v_is.x < 6.5) {
    float along = v_uv.y * v_half.y, w = v_half.x, x = v_uv.x * w, px = v_is.w * 0.7, zig = abs(fract(along / (3.2 * w)) * 2.0 - 1.0) * 2.0 - 1.0, tube = max(0.055, px);
    float d = min(abs(abs(x) - w + 0.06), abs(x - zig * (w - 0.06)) * 0.72), cover = smoothstep(tube + px, tube - px, d) * min(0.055 / tube + 0.15, 1.0) * (1.0 - smoothstep(0.35, 0.65, show.y));
    vec3 steel = below.rgb * 0.4 + show.z * vec3(0.26, 0.27, 0.29) * (0.45 + 0.55 * smoothstep(tube, 0.0, d)) + mix(shade(0.5 + 0.5 * v_uv.y), hot.rgb, 0.2) * rig.x * (0.02 + 0.10 * beat.y) * (0.4 + 0.6 * smoothstep(tube, 0.0, d)) + hot.rgb * rig.y * 0.2;
    o = (u_only > 0.0 ? vec4(0.0) : vec4(steel * cover, cover)) * u_pulse.w * v_come;
    return;
  }
  float px = v_is.w, there = 1.0 - smoothstep(0.35, 0.65, show.y);
  vec2 q = abs(v_uv) * v_half, edge = v_half - q;
  float cover = clamp(min(edge.x, edge.y) / px + 0.5, 0.0, 1.0), on = rig.x * (1.0 + 1.3 * show.z);
  vec2 uv = gl_FragCoord.xy / size.xy;
  vec3 light = vec3(0.0), body = below.rgb * 0.5 + show.z * vec3(0.040, 0.042, 0.046);
  if (v_is.x < 0.5) {
    float ring = floor(v_is.y / 64.0), side = mod(v_is.y, 64.0) < ${BLADES / 2}.0 ? -1.0 : 1.0;
    vec2 corner = max(0.22 - edge, 0.0);
    float round_ = 0.22 - length(corner) - max(-min(edge.x, edge.y), 0.0), level = told(v_is.z, ring * 2.0).r;
    cover = clamp(round_ / px + 0.5, 0.0, 1.0);
    if (min(edge.x, edge.y) > 0.22) round_ = min(edge.x, edge.y);
    vec3 full = blade(ring, v_is.z, side); full /= 1.0 + 0.40 * max(full.r, max(full.g, full.b));  // (they fill half the picture: no beat of theirs may be a flash)
    vec3 tone = shade(fract(0.75 * ring / ${RINGS - 1}.0 + 0.35 * v_is.z + 0.02 * beat.x));
    light = (1.1 * full * smoothstep(0.06, 0.16, round_) * (0.55 + 0.45 * smoothstep(0.0, 0.6, round_)) + (tone * (0.10 + 1.5 * level) + 0.6 * full) * line(round_ - max(0.045, px), max(0.035, 0.8 * px))) * on * (1.0 - 0.25 * sin(3.1416 * u_shape.z));
  } else if (v_is.x < 1.5) {
    light = film(v_uv, v_is.y) * on * 0.8 * smoothstep(0.0, 0.1, min(edge.x, edge.y) - 0.1);
    light += mix(shade(0.3), hot.rgb, 0.6 * beat.w) * (0.8 + 2.2 * u_pulse.x + 1.5 * beat.w) * on * line(min(edge.x, edge.y) - 0.05, 0.05 + 0.09 * u_pulse.x);
  } else if (v_is.x < 2.5) body = below.rgb * 0.22 + show.z * vec3(0.030, 0.031, 0.034) + (u_only > 0.0 ? vec3(0.0) : textureLod(u_air, uv, 5.0).rgb * 0.12 * (0.3 + 0.7 * step(0.45, fract(v_uv.y * v_is.z * 0.5 + 0.5))));
  else if (v_is.x < 3.5) {
    float group = mod(v_is.y, u_strobe.y), lit = max(u_strobe.w, group == u_strobe.x ? u_strobe.z : 0.0);
    light = mix(hot.rgb, vec3(1.0), 0.5) * lit * 9.0 * (0.6 + 0.4 * step(0.3, fract(v_uv.x * 6.0)));
  } else if (v_is.x < 4.5) {
    float x = abs(v_uv.x), level = told(x * 0.35, x * 12.0).r;
    float cell = floor(x * 48.0) / 48.0;
    level = told(cell, x * 12.0).r;
    light = shade(cell) * (0.05 + 2.2 * level * level * smoothstep(0.8 * level + 0.08, 0.8 * level - 0.02, abs(v_uv.y)) * smoothstep(0.5, 0.38, abs(fract(x * 48.0) - 0.5))) * on;
  } else {
    float run = fract(v_uv.x * 1.5 * sign(v_is.y) - beat.x * 0.25);
    light = shade(v_is.z) * on * (0.25 + 2.4 * sound.x * pow(run, 5.0) + 2.4 * hits(8.0 + 18.0 * abs(v_uv.x)).x) + hot.rgb * rig.x * 6.0 * beat.w * step(mod(abs(v_is.y) + floor(beat.x * 4.0 + 0.1), 3.0), 0.5);
  }
  if (v_is.x > 6.5) {
    vec2 at = v_uv * v_half;
    vec2 aside = vec2(abs(at.x), at.y); float gate = v_half.x < 15.0 ? 0.0 : dot(vec2(v_half.x, -v_half.y) - aside, normalize(vec2(2.0 * v_half.y, v_half.x)));
    float dome = u_pulse.z > 0.5 && u_pulse.z < 1.5 ? min(gate, at.y + v_half.y) : v_half.x - length(at);
    cover *= clamp(dome / px + 0.5, 0.0, 1.0) * (u_pulse.z < 0.5 ? clamp((at.y + 9.2) / px + 0.5, 0.0, 1.0) : 1.0);
    light = wall(at * 21.0 / v_half.x) * on * 0.6 * u_film.w * smoothstep(0.0, 0.25, dome) + shade(0.5 + 0.5 * v_uv.x) * line(dome - 0.12, 0.10) * on * (1.2 + 3.0 * beat.y);
    body = below.rgb * 0.4 + show.z * vec3(0.035, 0.037, 0.042);
  }
  if (v_is.x < 1.5 || v_is.x > 6.5) {
    float pitch = v_is.x < 0.5 ? 0.12 : 0.16, seen = smoothstep(2.2, 5.0, pitch / px);
    vec2 dot_ = fract(v_uv * v_half / pitch) - 0.5;
    light *= mix(1.0, 1.5 * smoothstep(0.52, 0.22, length(dot_)), seen);
  }
  light = min(light, v_is.x > 2.5 && v_is.x < 3.5 ? 12.0 : 5.0) * (v_is.x < 0.5 ? 0.35 + 0.65 * there : there);
  if (v_is.x > 0.5 && v_is.x < 1.5 || v_is.x > 6.5) there *= mix(mix(v_is.x > 6.5 ? 0.42 : 0.30, 0.92, show.z), 1.0, smoothstep(0.0, 0.45, dot(light, vec3(0.3, 0.55, 0.15))));
  o = (u_only > 0.0 ? vec4(light * cover * u_only, 0.0) : vec4((body * there + light) * cover, cover * there)) * v_come;
  o *= u_pulse.w;
}`;

// ---- the lamps' beams through the haze, brighter where pointing at you
const BEAM = `${HEAD}
in vec2 a_corner;
in vec4 a_from, a_way, a_light;
out vec3 v_at;
flat out vec3 v_from, v_way, v_light;
flat out vec3 v_form;
void main() {
  if (dot(a_light.rgb, vec3(1.0)) < 0.004) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float along = a_corner.x * a_corner.x * a_light.w, wide = (a_from.w + along * a_way.w) * 1.7;
  vec3 at = a_from.xyz + a_way.xyz * along, across = cross(a_way.xyz, at - eye.xyz);
  at += across / max(length(across), 1e-3) * a_corner.y * wide;
  v_at = at; v_from = a_from.xyz; v_way = a_way.xyz; v_light = a_light.rgb; v_form = vec3(a_from.w, a_way.w, a_light.w);
  gl_Position = view * vec4(at, 1.0);
}`;
const BEAM_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec3 v_at;
flat in vec3 v_from, v_way, v_light, v_form;
out vec4 o;
void main() {
  vec3 q = v_at - v_from, look = eye.xyz - v_at;
  float s = dot(q, v_way), wide = v_form.x + max(s, 0.0) * v_form.y, r = length(q - s * v_way) / wide, near = length(look);
  float smoke = textureLod(u_smoke, (v_at + vec3(eye.w * 0.8, -eye.w * 0.2, eye.w * 0.3)) * 0.075, 0.0).r;
  float toward = max(dot(v_way, look / near), 0.0);
  float turn = atan(dot(q, vec3(v_way.z, 0.0, -v_way.x)), dot(q, vec3(0.0, 1.0, 0.0)) + 1e-4), gobo = 0.80 + 0.20 * sin(r * 11.0 + turn * 2.0 + eye.w * 0.6);
  float body = (0.55 * sqrt(max(1.0 - r * r, 0.0)) + 0.45 * exp(-5.0 * r * r)) * gobo * pow(v_form.x / wide, 0.72) * smoothstep(v_form.z, v_form.z * 0.45, s) * smoothstep(-0.2, 0.2, s);
  o = vec4(v_light * (1.0 - 0.80 * show.z) * body * (0.22 + 1.5 * toward * toward * toward) * (0.60 + 0.7 * smoothstep(0.35, 0.85, smoke)) * smoothstep(2.0, 11.0, near), 0.0);
}`;
const LENS = `${HEAD}
in vec2 a_corner;
in vec4 a_from, a_way, a_light;
out vec2 v_uv;
flat out vec4 v_light;
void main() {
  vec3 look = eye.xyz - a_from.xyz;
  float far = length(look), toward = max(dot(a_way.xyz, look / far), 0.0), glare = pow(toward, 14.0);
  vec4 P = view * vec4(a_from.xyz + a_way.xyz * 0.3, 1.0);
  vec2 q = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
  float much = dot(a_light.rgb, vec3(0.4));
  if (P.w < 1.0 || much < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  P.xy += q * vec2(size.y / size.x, 1.0) / up.w * (0.55 + 5.5 * glare * min(much, 1.2));
  v_uv = q;
  v_light = vec4(mix(a_light.rgb, vec3(much), 0.25) * 2.4 * (0.5 + 1.5 * glare) * (1.0 - 0.5 * show.z), glare);
  gl_Position = P;
}`;
const LENS_LIGHT = `#version 300 es
precision highp float;
in vec2 v_uv;
flat in vec4 v_light;
out vec4 o;
void main() {
  float r = length(v_uv), core = exp(-r * r * mix(9.0, 160.0, v_light.w)), halo = exp(-r * 5.0) * 0.35 * v_light.w;
  float ray = exp(-abs(v_uv.y) * 70.0) * exp(-abs(v_uv.x) * 3.2) * 0.5 * v_light.w;
  o = vec4(v_light.rgb * (core * 1.8 + 0.35 * halo + 0.5 * ray) * smoothstep(1.0, 0.8, r), 0.0);
}`;
// lasers: thin lines with the haze's grain running along them
const LASER = `${HEAD}${RIBBON}
in vec2 a_corner;
in vec4 a_from, a_way, a_light;
out vec3 v_at;
flat out vec3 v_light;
out float v_along;
void main() {
  vec3 end = a_from.xyz + a_way.xyz * a_light.w;
  v_light = a_light.rgb;
  v_along = a_corner.x * a_light.w;
  v_at = mix(a_from.xyz, end, a_corner.x);
  gl_Position = dot(a_light.rgb, vec3(1.0)) < 0.01 ? vec4(2.0, 2.0, 2.0, 1.0) : ribbon(a_from.xyz, end, vec2(a_corner.x, a_corner.y), 0.035, 1.2 * ahead.w);
}`;
const LASER_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec3 v_at;
in float v_across, v_thin, v_near, v_along;
flat in vec3 v_light;
out vec4 o;
void main() {
  float d = abs(v_across), smoke = textureLod(u_smoke, (v_at + vec3(eye.w * 1.4, 0.0, eye.w * 0.6)) * 0.11, 0.0).r;
  float core = smoothstep(1.0, 0.1, d);
  o = vec4((v_light * core + vec3(0.35) * dot(v_light, vec3(0.33)) * core * core) * sqrt(v_thin) * v_near * (0.45 + 1.3 * smoothstep(0.35, 0.75, smoke)) * exp(-v_along * 0.016) * 1.5 * (1.0 - 0.65 * show.z), 0.0);
}`;
// a laser spread into a sheet: a slice of the smoke
const SHEET = `${HEAD}
in vec2 a_corner;
in vec4 a_from, a_one, a_two, a_light;
out vec3 v_at;
out vec2 v_fan;
flat out vec4 v_light;
void main() {
  if (dot(a_light.rgb, vec3(1.0)) < 0.004) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  v_fan = vec2(a_corner.x, a_corner.y * 0.5 + 0.5);
  v_at = a_from.xyz + normalize(mix(a_one.xyz, a_two.xyz, v_fan.x)) * v_fan.y * a_one.w;
  v_light = vec4(a_light.rgb, a_from.w);
  gl_Position = view * vec4(v_at, 1.0);
}`;
const SHEET_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec3 v_at;
in vec2 v_fan;
flat in vec4 v_light;
out vec4 o;
void main() {
  vec3 flow = v_at + vec3(eye.w * 0.9, -eye.w * 0.5, eye.w * 1.3);
  float one = textureLod(u_smoke, flow * 0.045, 0.0).r, two = textureLod(u_smoke, flow * 0.13 + one * 0.4, 0.0).r;
  float wisp = smoothstep(0.32, 0.72, one * 0.55 + two * 0.45), rays = 0.75 + 0.25 * sin(v_fan.x * 190.0 + v_light.a * 9.0);
  float side = smoothstep(0.0, 0.03, v_fan.x) * smoothstep(1.0, 0.97, v_fan.x), near = length(v_at - eye.xyz);
  o = vec4(v_light.rgb * (0.10 + 1.25 * wisp * wisp) * rays * side * (1.0 - v_fan.y) / (0.25 + 2.5 * v_fan.y) * smoothstep(1.0, 9.0, near) * (1.0 - 0.75 * show.z), 0.0);
}`;
const EDGE = `${HEAD}${RIBBON}
uniform highp sampler2D u_cells;
uniform mat4 u_turns[${ECHOES}];
uniform vec4 u_kind;
uniform vec4 u_form;
uniform vec4 u_place;
uniform vec4 u_look;
uniform float u_pieces;
in vec2 a_corner, a_place;
flat out vec3 v_light;
vec4 on(float row, float count, float s, out float echo) {
  float e = mod(a_place.x, count);
  echo = floor(a_place.x / count);
  vec4 p = texelFetch(u_cells, ivec2(int(e), int(row) * 2), 0), q = texelFetch(u_cells, ivec2(int(e), int(row) * 2 + 1), 0), m = mix(p, q, s);
  return mix(m, normalize(m), u_form.y);
}
vec3 flat_(vec4 p, vec4 middle, out float w) {
  w = p.w;
  vec3 at = p.xyz / max(u_form.z - p.w, 0.02), out_ = middle.xyz / max(u_form.z - middle.w, 0.05); at += out_ * u_form.w;
  float r = length(at) / 1.9; r *= r;                             // (never more than 1.9 times its size, however near a corner comes)
  return u_place.xyz + u_place.w * at / sqrt(sqrt(1.0 + r * r));
}
void main() {
  float ea, eb, own = hash(vec2(a_place.x, 3.0)), go = smoothstep(own * 0.6, own * 0.6 + 0.4, u_form.x), wa, wb;
  float gap = 0.5 * u_form.w / (1.0 + u_form.w), s0 = mix(gap, 1.0 - gap, a_place.y / u_pieces), s1 = mix(gap, 1.0 - gap, (a_place.y + 1.0) / u_pieces);
  vec4 p = on(u_kind.x, u_kind.y, s0, ea), q = on(u_kind.x, u_kind.y, s1, ea), m = on(u_kind.x, u_kind.y, 0.5, ea);
  if (go > 0.0) {
    p = mix(p, on(u_kind.z, u_kind.w, s0, eb), go); q = mix(q, on(u_kind.z, u_kind.w, s1, eb), go); m = mix(m, on(u_kind.z, u_kind.w, 0.5, eb), go);
    ea = mix(ea, eb, step(0.5, go));
  }
  if (ea > ${ECHOES - 1}.0 || (ea > 0.5 && u_look.z < 0.01)) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  mat4 turn = u_turns[int(ea)];
  p = turn * p; q = turn * q; m = turn * m;
  vec3 from = flat_(p, m, wa), to = flat_(q, m, wb);
  from.y = max(from.y, 0.15); to.y = max(to.y, 0.15);
  float w = 0.5 * (wa + wb), deep = 1.0 / max(u_form.z - w, 0.12), fade = ea < 0.5 ? 1.0 : u_look.z * exp(-0.42 * ea);
  gl_Position = ribbon(from, to, a_corner, u_look.y * clamp(deep, 0.35, 1.5) * u_place.w * 0.01, 1.3 * ahead.w);
  v_light = mix(shade(0.5 + 0.5 * w), hot.rgb, clamp(u_look.w + 0.25 * smoothstep(0.5, 1.0, w), 0.0, 1.0)) * 0.9 * u_look.x * fade * clamp(0.35 + 0.4 * deep, 0.3, 1.5) * smoothstep(0.3, 3.0, 0.5 * (from.y + to.y));
}`;
const EDGE_LIGHT = `#version 300 es
precision highp float;
in float v_across, v_thin, v_near;
flat in vec3 v_light;
out vec4 o;
void main() {
  float d = abs(v_across);
  o = vec4(v_light * v_thin * v_near * (smoothstep(0.55, 0.1, d) + 0.25 * exp(-d * d * 5.0) * (1.0 - d)), 0.0);
}`;
// the swarm: thousands of small lights flying from one form to the next, each moved by its part of the sound
const FORMS = 6;
const SWARM = `${HEAD}${SOUND}
uniform vec4 u_form, u_place;
uniform vec3 u_much;            // (how bright, how far apart, 1: half of them to the other side)
in vec4 a_seed;
out vec3 v_light;
vec3 form(float kind, float n, vec3 r, float level, float t) {
  float turn = r.x * 6.2832;
  if (kind < 0.5) {
    if (r.z < 0.38) { float y = r.y * 2.0 - 1.0, w = sqrt(1.0 - y * y); turn += t; return vec3(cos(turn) * w, y, sin(turn) * w) * (0.86 + 0.16 * level); }
    float ring = floor(r.y * 5.0) / 5.0, out_ = 1.25 + 0.75 * ring + 0.03 * r.z;
    turn += t * (1.3 - 0.6 * ring); vec3 p = vec3(cos(turn) * out_, 0.10 * level * sin(turn * 8.0), sin(turn) * out_);
    return vec3(p.x, p.y * 0.94 + p.z * 0.34, p.z * 0.94 - p.y * 0.34);
  } else if (kind < 1.5) {
    float k = n * 6.2832, w = 1.0 + 0.42 * cos(3.0 * k), tube = (0.07 + 0.16 * level) * sqrt(r.y);
    vec3 p = vec3(w * cos(2.0 * k + t * 0.6), 0.62 * sin(3.0 * k), w * sin(2.0 * k + t * 0.6)) * 1.25;
    return p + tube * vec3(cos(turn), sin(turn), cos(turn * 1.7));
  } else if (kind < 2.5) {
    float x = n * 2.0 - 1.0, two = step(0.5, r.z), k = x * 9.0 + t * 1.6 + two * 3.1416, w = 0.34 + 0.34 * level;
    if (r.y > 0.82) { float rung = floor(x * 22.0) / 22.0, k2 = rung * 9.0 + t * 1.6; return vec3(rung * 2.9, 0.25 + (r.x * 2.0 - 1.0) * w * sin(k2), (r.x * 2.0 - 1.0) * w * cos(k2)); }
    return vec3(x * 2.9, 0.25 + w * sin(k), w * cos(k)) + 0.03 * (r - 0.5);
  } else if (kind < 3.5) {
    vec2 q = vec2(floor(n * 96.0) / 95.0, floor(fract(n * 96.0) * 48.0) / 47.0) * 2.0 - 1.0;
    return vec3(q.x * 2.3, 0.75 + 0.13 * sin(q.x * 5.0 + t * 2.0) + 0.10 * sin(q.y * 6.0 - t * 1.7) + 0.42 * level - 0.12 * q.x * q.x, q.y * 1.6 + 1.3);
  } else if (kind < 4.5) {
    float out_ = 0.18 + 1.95 * r.y * r.y + 0.25 * r.y, arm = floor(r.z * 3.0) * 2.0944, k = arm + 2.6 * log(out_ + 0.35) - t * 0.9 + (r.x - 0.5) * 0.9 / (0.6 + out_);
    vec3 p = vec3(cos(k) * out_, (fract(r.x * 37.0) - 0.5) * 0.30 * exp(-out_) + 0.12 * level * sin(k * 5.0), sin(k) * out_);
    return vec3(p.x, p.y * 0.90 + p.z * 0.44, p.z * 0.90 - p.y * 0.44);
  }
  float layer = (floor(r.y * 3.0) + 1.0) / 3.0, petal = 0.45 + 0.55 * abs(cos(3.0 * turn + 1.5 * layer)), vein = r.z < 0.55 ? 1.0 - 0.05 * r.z : floor(r.z * 9.0) / 9.0, out_ = (0.25 + 1.45 * layer) * petal * vein * (0.9 + 0.35 * level);
  turn += t * 0.35 * (layer - 0.5);
  return vec3(cos(turn) * out_, sin(turn) * out_ * 0.92, 0.55 * out_ * out_ - 0.35 * layer);
}
void main() {
  float n = a_seed.w, own = fract(a_seed.x * 57.3 + n * 31.7);
  vec4 s = told(0.04 + 0.92 * fract(a_seed.y * 0.5 + a_seed.x * 0.5), 6.0 * a_seed.z);
  float go = smoothstep(own * 0.6, own * 0.6 + 0.4, u_form.z), level = s.r * size.z;
  vec3 p = form(u_form.x, n, a_seed.xyz, level, u_form.w);
  if (go > 0.0) { vec3 q = form(u_form.y, n, a_seed.xyz, level, u_form.w), m = q - p; p = mix(p, q, go) + 0.35 * sin(3.1416 * go) * vec3(sin(own * 40.0), cos(own * 31.0), sin(own * 23.0)); }
  p *= 1.0 + u_much.y * (0.4 + own);
  vec3 at = u_place.xyz + p * u_place.w;
  if (u_much.z > 0.5 && fract(own * 91.7) < 0.5) at.x = -at.x;
  at.y = max(at.y, 0.4 + 2.5 * own);
  vec4 P = view * vec4(at, 1.0);
  float far = max(P.w, 0.1), metres = 0.035 + 0.03 * own + 0.06 * level, px = metres * size.y / (up.w * far), least = 1.5 * ahead.w, twinkle = 0.65 + 0.35 * sin(eye.w * (1.0 + 2.0 * own) + own * 70.0);
  v_light = mix(shade(fract(a_seed.y * 0.6 + a_seed.z * 0.4 + 0.02 * beat.x)), hot.rgb, 0.25 * s.g) * u_much.x * twinkle * (0.45 + 1.6 * level * level + 1.8 * beat.w * step(0.78, own)) * min(px * px / (least * least), 1.0) * smoothstep(1.0, 5.0, far);
  gl_PointSize = clamp(px, least, 5.0 * ahead.w) * 1.8;
  gl_Position = P;
}`;
const SWARM_LIGHT = `#version 300 es
precision highp float;
in vec3 v_light;
out vec4 o;
void main() { vec2 p = gl_PointCoord * 2.0 - 1.0; float r = dot(p, p); o = vec4(v_light * (smoothstep(0.42, 0.10, r) + 0.18 * max(1.0 - r, 0.0)), 0.0); }`;
// ---- the crowd: skins of rings around the bones of each dance, lit by the stage, the wandering lamps (pool) and the
// haze
const SKIN = 0, TOP = 1, LEGS = 2, SHOES = 3, FACE = 4, HAIR = 5, HAT = 6, SLEEVE = 7, SHIN = 8, BAND = 9, STICK = 10;
const GLOW = 11, CLOTH = 12, CORD = 13, TRAIL = 14, WORN = 20;  // (from WORN on: what they wear, gear.js)
// each dancer's joints in this frame, between two dances, worked out once into a small sheet (a row per dancer, then a
// toy's recent positions). Per vertex this was the costliest part of the picture and too much for some drivers
const LAGS = 15, LAG = 0.05, POINTS = JOINTS + 2 * LAGS, FINE = 8192;  // (LAG: beats. FINE: sheet steps per metre)
const POSE = `#version 300 es
precision highp float;
uniform float u_rows;
in vec2 a_corner;
in vec4 a_who, a_now, a_move;
in vec2 a_turn;
in float a_row;
flat out vec4 v_now;
flat out float v_seed, v_next;
void main() {
  v_now = a_now; v_seed = a_who.w; v_next = a_move.w;
  gl_Position = a_turn.y < -1.0 ? vec4(2.0, 2.0, 2.0, 1.0) : vec4(a_corner.x * 2.0 - 1.0, (a_row + 0.5 + 0.5 * a_corner.y) / u_rows * 2.0 - 1.0, 0.0, 1.0);
}`;
const POSE_LIGHT = `#version 300 es
precision highp float;
flat in vec4 v_now;
flat in float v_seed, v_next;
uniform sampler2D u_dance;
uniform vec2 u_dances;
out highp ivec4 o;
vec2 one, two;                  // (where this moment of the two dances is in the sheet)
vec2 place(float dance, float beat_) {
  float wide = floor(1.0 / (u_dances.x * ${JOINTS}.0) + 0.5), left = floor((dance + 0.5) / wide);  // (half on: 89 / 89 may come out just below 1)
  return vec2((dance - left * wide) * ${JOINTS}.0 + 0.5, mod(beat_, ${COUNT}.0) * ${FRAMES / COUNT}.0 + 0.5 + left * ${FRAMES + 1}.0);
}
vec3 now_(float j) { return textureLod(u_dance, (two + vec2(j, 0.0)) * u_dances, 0.0).xyz; }
vec3 both(float j, float f) { return mix(textureLod(u_dance, (one + vec2(j, 0.0)) * u_dances, 0.0).xyz, now_(j), f); }
// from one dance into the next a foot steps over at a time, and no limb gets shorter
vec3 joint(float j) {
  if (v_now.z >= 1.0) return now_(j);
  if (j < 3.5 || j == 6.0 || j == 9.0 || j == 12.0 || j > 16.5) return both(j, v_now.z);
  bool leg = j > 8.5, left_ = leg ? j < 11.5 || j == 15.0 : j < 5.5;
  float root = leg ? (left_ ? 9.0 : 12.0) : left_ ? 3.0 : 6.0, f = v_now.z;
  if (leg) f = left_ == fract(v_seed * 7.3) > 0.5 ? smoothstep(0.0, 0.6, f) : smoothstep(0.4, 1.0, f);
  vec3 p = both(root, v_now.z), was_ = textureLod(u_dance, (one + vec2(root + 2.0, 0.0)) * u_dances, 0.0).xyz, will = now_(root + 2.0), to = mix(was_, will, f);
  if (leg) to.y += 0.11 * sin(3.14159 * f) * min(length(was_.xz - will.xz) * 5.0, 1.0);
  vec2 bones = leg ? vec2(0.43, 0.425) : vec2(0.285, 0.265);
  vec3 way = to - p;
  float far = clamp(length(way), 0.05, bones.x + bones.y - 0.004);
  way = normalize(way + 1e-5);
  if (j > 14.5) return p + way * far + both(j, f) - to + vec3(0.0, to.y - mix(was_.y, will.y, f), 0.0);
  if (j == root + 2.0) return p + way * far;
  vec3 bend = both(root + 1.0, v_now.z) - p;
  float along = (bones.x * bones.x - bones.y * bones.y + far * far) / (2.0 * far);
  return p + way * along + normalize(bend - way * dot(bend, way) + 1e-5) * sqrt(max(bones.x * bones.x - along * along, 0.0));
}
void main() {
  float j = floor(gl_FragCoord.x), ago = 0.0;
  if (j >= ${JOINTS}.0) { float k = j - ${JOINTS}.0; j = k < ${LAGS}.0 ? 17.0 : 18.0; ago = mod(k, ${LAGS}.0) * ${LAG}; }
  one = place(v_now.x, v_now.w - ago); two = place(v_now.y, v_next - ago);
  o = ivec4(round(clamp(joint(j), -3.99, 3.99) * ${FINE}.0), 0);
}`;
const CROWD = `${HEAD}${POOLED}
in vec4 a_bone;
in vec3 a_off;
in vec3 a_norm;
in vec4 a_who;
in vec2 a_turn;
in vec4 a_move;
uniform highp isampler2D u_pose;
in float a_row;
uniform vec4 u_sun, u_day;
uniform sampler2D u_fall;
centroid out vec3 v_norm, v_look, v_own, v_lit;  // (centroid: never worked out beside the triangle, which made dots of light along the edges)
centroid out vec4 v_rim;        // (the light from behind, and how much of its line the picture can show)
centroid out vec4 v_air;                 // (the haze before them, and how much is seen through it)
flat out vec4 v_one, v_two;     // (the two colours of a piece, what it is, whether it is striped)
vec3 pure(vec3 t) { return t / max(max(t.r, max(t.g, t.b)), 0.02); }
vec3 dyed(float k) { vec3 t = pure(shade(k)); return mix(vec3(dot(t, vec3(0.3, 0.55, 0.15))), t, 0.62) * 0.42; }
vec3 made(float cloth) {        // (gear.js, CLOTHS)
  return cloth < 2.5 ? pure(shade(cloth * 0.5)) * 0.50 : cloth < 3.5 ? pure(hot.rgb) * 0.62 : cloth < 4.5 ? vec3(0.62) : cloth < 5.5 ? vec3(0.025) : cloth < 6.5 ? vec3(0.72, 0.50, 0.05) : cloth < 7.5 ? vec3(0.65, 0.22, 0.36) : cloth < 8.5 ? vec3(0.11, 0.06, 0.03) : vec3(0.40);
}
vec3 joint(float j) { return vec3(texelFetch(u_pose, ivec2(int(j), int(a_row)), 0).xyz) / ${FINE}.0; }
vec3 trailed(float j, float ago) {
  float k = ago / ${LAG}, at = ${JOINTS}.0 + (j > 17.5 ? ${LAGS}.0 : 0.0) + floor(k);
  return mix(joint(at), joint(at + 1.0), fract(k));
}
void main() {
  float s = a_who.w, kind = a_off.z, own = fract(s * 41.3);
  bool gone = kind == ${HAIR}.0 && own > 0.4 || kind == ${HAT}.0 && own < 0.8 || kind == ${STICK}.0 && (fract(s * 23.9) > 0.022 || a_move.z > 0.02) || kind == ${BAND}.0 && fract(s * 23.9) > 0.34;
  bool toy = kind > ${STICK}.5 && kind < ${WORN}.0, worn = kind >= ${WORN}.0, trail = kind == ${TRAIL}.0;
  if (gone || a_turn.y < -1.0 || toy && a_move.z < 0.02) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float ago = trail ? a_bone.z : 0.0;
  vec3 p = trail ? trailed(a_bone.x, ago) : joint(a_bone.x), q = trail ? trailed(a_bone.y, ago + ${LAG}) : joint(a_bone.y), along = normalize(q - p + 1e-5);
  bool leg = a_bone.x > 8.5 && !toy;
  bool back = a_bone.x < 0.5, head = kind >= ${FACE}.0 && kind <= ${HAT}.0 || worn && !back;
  vec3 hip = leg || back || head ? joint(12.0) - joint(9.0) : vec3(0.0), chest = leg ? vec3(0.0) : (toy ? joint(19.0) - joint(17.0) : joint(6.0) - joint(3.0)) + 1e-5;  // (never a choice inside joint(): it crashed Direct3D's compiler, and the browser took the whole drawing away)
  vec3 aside = leg ? hip : back ? mix(hip * 2.0, chest, clamp(a_bone.z, 0.0, 1.0)) : head ? chest + hip * 3.0 : chest;
  if (abs(dot(normalize(aside), along)) > 0.95) aside = abs(along.z) > 0.8 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 0.3, 1.0);
  aside = normalize(aside - along * dot(aside, along));
  vec3 front = cross(aside, along);
  float girth = toy ? a_move.z : 0.92 + 0.22 * fract(s * 77.7);
  vec3 at = mix(p, q, trail ? 0.0 : a_bone.z) + along * a_bone.w + (aside * a_off.x + front * a_off.y) * girth, n = aside * a_norm.x + front * a_norm.y + along * a_norm.z;
  if (back) {  // (the back bends: it leaves the hips upright to them, and goes on into the neck)
    vec3 h = normalize(hip), c_ = normalize(chest), up_ = normalize(joint(2.0) - q);
    float t = clamp(a_bone.z, 0.0, 1.0), u = 1.0 - t;
    at += 0.5 * (t * u * u * -h * dot(along, h) - t * t * u * (0.6 * (up_ - along) - c_ * dot(along, c_)));
  }
  at.xz += at.y * at.y * (0.045 * vec2(fract(s * 31.7) - 0.5, fract(s * 57.1) - 0.45) + 0.012 * sin(eye.w * vec2(0.53, 0.41) + s * 60.0));
  float c = cos(a_turn.x), d = sin(a_turn.x);
  at = vec3(c * at.x + d * at.z, at.y, -d * at.x + c * at.z) * a_who.z + vec3(a_who.x + a_move.x, a_turn.y, a_who.y + a_move.y);
  n = normalize(vec3(c * n.x + d * n.z, n.y, -d * n.x + c * n.z));
  if (a_turn.y > 3.0 && at.y < 5.35) at = vec3(a_who.x + a_move.x, 5.35, a_who.y + a_move.y);  // (who plays stands behind a desk)
  gl_Position = view * vec4(at, 1.0);
  v_norm = n; v_own = vec3(a_norm.yz, kind == ${CLOTH}.0 ? length(a_off.xy) / 0.37 : a_bone.z);
  // what they have on. Most wear plain things, the rest the show's own colours, washed out: nothing fights the lights
  float r1 = fract(s * 17.31), r2 = fract(s * 91.7), r3 = fract(s * 47.93), r4 = fract(s * 133.1), high = at.y - a_turn.y;
  vec3 skin = mix(vec3(0.62, 0.36, 0.23), vec3(0.13, 0.06, 0.035), r1 * r1), hair = mix(vec3(0.02, 0.013, 0.01), vec3(0.32, 0.17, 0.06), step(0.72, r2) * r3), one = skin, two = vec3(0.0);
  vec3 plain = r4 < 0.30 ? vec3(0.50, 0.49, 0.47) : r4 < 0.62 ? vec3(0.028, 0.028, 0.034) : r4 < 0.80 ? vec3(0.20, 0.20, 0.21) : vec3(0.36, 0.29, 0.21), top_ = r3 < 0.62 ? plain : dyed(r4), legs = r4 < 0.45 ? vec3(0.050, 0.068, 0.115) : r4 < 0.8 ? vec3(0.036) : vec3(0.30, 0.27, 0.22);
  float how = 0.0;  // (1 striped, 2 a face, 3 it shines, 4 a toy's cloth, 5 a trail)
  if (kind == ${TOP}.0) { one = top_; how = r2 > 0.7 ? 1.0 : 0.0; }
  else if (kind == ${LEGS}.0) one = legs;
  else if (kind == ${SHOES}.0) one = r1 > 0.5 ? vec3(0.6) : vec3(0.05);
  else if (kind == ${FACE}.0) { two = hair; how = 2.0; }
  else if (kind == ${HAIR}.0) one = hair;
  else if (kind == ${HAT}.0) one = r1 < 0.5 ? plain : dyed(r1);
  else if (kind == ${SLEEVE}.0) one = r2 < 0.35 ? top_ : skin;
  else if (kind == ${SHIN}.0) one = r2 < 0.45 ? skin : legs;
  else if (kind >= ${WORN}.0) one = made(floor(fract(kind) * 16.0 + 0.5));
  // the light, per corner: a dancer's triangles are only a few pixels large
  vec3 look = eye.xyz - at, stage_ = normalize(vec3(-at.x * 0.6, 11.0, -${STAGE}.0 - at.z));
  float far = length(look), near = clamp(1.0 - (at.z + ${STAGE}.0) / 60.0, 0.15, 1.0), low = smoothstep(0.0, 1.1, high), faces = max(dot(n, look) / far, 0.0), to_ = dot(n, stage_);
  v_look = look;
  vec3 tint_ = mix(a.rgb, b.rgb, 0.5), wash = (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(at.x * 0.09 + beat.x * 0.2)) * (0.5 + 1.3 * beat.y + 0.8 * sound.x) + hot.rgb * 0.12) * rig.x + hot.rgb * rig.y * 2.0;
  vec3 light = wash * near * max(to_ * 0.85 + 0.15, 0.0) * 1.5 + (tint_ * 0.10 + hot.rgb * 0.045) * rig.x * (0.4 + 0.6 * faces) + pooled(at, n) + (below.rgb * 2.0 + above.rgb) * (0.35 + 0.35 * n.y) + lead.rgb * 0.05 * max(n.y, 0.0) * sound.w;
  vec3 open_ = 0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb + 0.30 * textureLod(u_fall, vec2(0.5, 0.45), 6.0).rgb, sun_ = u_day.rgb * smoothstep(-0.02, 0.05, u_sun.y);
  light += open_ * (1.7 + 0.9 * n.y) + sun_ * (1.0 + 1.2 * show.z) * max(dot(n, u_sun.xyz) * 0.8 + 0.2, 0.0) * low + tint_ * 0.14 * rig.x * faces;
  v_lit = light * mix(0.35, 1.0, low);
  v_rim = vec4((wash * near + sun_ * 1.6) * smoothstep(-0.3, 0.5, to_ + 0.4 * n.y) * 1.1, smoothstep(3.0, 14.0, 0.05 * size.y / (up.w * gl_Position.w)));
  if (kind == ${BAND}.0) { one = shade(fract(r1 * 3.7)) * (0.5 + 5.0 * beat.w * step(0.5, fract(r4 * 9.0 + floor(beat.x * 2.0) * 0.37)) + 2.5 * beat.y); how = 3.0; }
  if (kind == ${STICK}.0) { one = mix(shade(r3), hot.rgb, 0.25) * (1.6 + 2.2 * beat.y); how = 3.0; }
  if (kind >= ${WORN + 1}.0) { two = one * (1.5 + 1.8 * beat.y); one *= 0.4; how = 6.0; }
  else if (toy) {
    vec3 own_ = mix(pure(shade(r3)), pure(hot.rgb), 0.12);
    if (kind == ${GLOW}.0) { one = own_ * (2.4 + 1.6 * beat.y) + 0.35; how = 3.0; }
    else if (kind == ${TRAIL}.0) { one = own_ * 1.9; two = wash * near * 0.25; how = 5.0; }
    else if (kind == ${CLOTH}.0) { how = 4.0; }
    else { one = vec3(0.35) * light + 0.05 * own_; how = 3.0; }
  }
  v_one = vec4(one, how); v_two = vec4(two, r3);
  float thick = exp(-far * 0.010);
  v_air = vec4((below.rgb + tint_ * 0.015 * rig.x) * (1.0 - thick), thick);
  if (show.w > 0.01) {
    float fog_ = clamp(show.w * 0.85 * exp(-max(high, 0.0) * 1.7) * (1.0 - exp(-far * 0.035)) * smoothstep(20.0 + 60.0 * show.w, 10.0, at.z + ${STAGE}.0), 0.0, 0.9);
    v_air = vec4(mix(v_air.rgb, mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(at.x * 0.07 + beat.x * 0.1)) * (0.10 + 0.14 * beat.y + 0.12 * sound.x) * rig.x * near + above.rgb * 0.7, fog_), v_air.a * (1.0 - fog_));
  }
}`;
const CROWD_LIGHT = `${HEAD}
centroid in vec3 v_norm, v_look, v_own, v_lit;
centroid in vec4 v_rim, v_air;
flat in vec4 v_one, v_two;
out vec4 o;
vec3 pure(vec3 t) { return t / max(max(t.r, max(t.g, t.b)), 0.02); }
void main() {
  vec3 c = v_one.rgb; float how = v_one.a, face_ = max(dot(normalize(v_norm), normalize(v_look)), 0.0), rim = 1.0 - face_;
  if (how < 2.5 || how > 5.5) {
    if (how == 1.0) { if (fract(v_own.z * 3.5) > 0.5) c *= 0.35; }
    else if (how == 2.0 && !(v_own.x > 0.30 && v_own.y < 0.62)) c = v_two.rgb;
    c = c * v_lit + (0.25 + 0.75 * c) * v_rim.rgb * mix(0.10, min(rim * rim * rim, 0.7), v_rim.a);  // (a line thinner than a pixel is spread over the whole)
    if (how > 5.5) c += v_two.rgb;
  } else if (how == 4.0) {
    vec3 tone = pure(shade(fract(v_two.a + 0.33 * floor(v_own.z * 3.0))));
    c = tone * (0.75 + 0.5 * beat.y) * (0.6 + 0.4 * abs(normalize(v_norm).y)) * (fract(v_own.z * 6.0) < 0.22 ? 0.25 : 1.0) + tone * v_lit;
  } else if (how == 5.0) c = c * pow(max(1.0 - v_own.z / 0.62, 0.0), 1.4) + v_two.rgb;
  o = vec4(c * v_air.a + v_air.rgb, 1.0);
}`;
// the dark each leaves on the floor
const SHADOW = `${HEAD}
uniform vec4 u_sun;
in vec2 a_corner;
in vec4 a_who;
in vec2 a_turn;
in vec3 a_move;
out vec2 v_uv;
flat out vec2 v_much;           // (how dark, how firm)
void main() {
  vec3 foot = vec3(a_who.x + a_move.x, 0.02, a_who.y + a_move.y);
  vec2 away = normalize(mix(normalize(foot.xz - vec2(0.0, -${STAGE}.0)), -normalize(u_sun.xz + 1e-4), show.z) + 1e-4), aside = vec2(-away.y, away.x);  // (from the stage by night, from the sun by day)
  float k = a_corner.x, long_ = mix(2.6, min(1.7 * length(u_sun.xz) / max(u_sun.y, 0.1), 7.0), show.z);
  vec2 at = foot.xz + away * mix(-0.45, long_, k) + aside * a_corner.y * mix(0.42, 0.62, k);
  v_uv = vec2(k, a_corner.y);
  v_much = vec2(a_turn.y < -1.0 || a_turn.y > 1.0 ? 0.0 : 0.72, show.z);
  gl_Position = view * vec4(at.x, 0.02, at.y, 1.0);
}`;
const SHADOW_LIGHT = `#version 300 es
precision highp float;
in vec2 v_uv;
flat in vec2 v_much;
out vec4 o;
void main() { float k = max((v_uv.x - 0.15) / 0.85, 0.0), e = length(vec2(min(v_uv.x - 0.15, 0.0) / 0.15, v_uv.y)); o = vec4(0.0, 0.0, 0.0, v_much.x * smoothstep(1.0, mix(0.25, 0.70, v_much.y), e) * mix((1.0 - k) * (1.0 - k), smoothstep(1.0, 0.75, k), v_much.y)); }`;

const skin = (sides, plain) => {
  const list = [], index = [];
  let n = 0;
  const loft = (from, to, kind, all) => {
    const ends = [all[1], all[all.length >> 1], all[all.length - 2]], bulge = Math.abs(ends[1][2] - (ends[0][2] + ends[2][2]) / 2) > 0.02;  // (the plainest: open tubes, bent only where they bulge)
    const rings = plain > 1 && all.length > 4 ? ends.filter((_, i) => i !== 1 || bulge) : plain && all.length > 4 ? all.filter((_, i) => i === 0 || i === all.length - 1 || i % 2 === (all.length > 6 ? 0 : 1)) : all;
    rings.forEach(([t, past, wide, deep, ahead = 0, aside = 0], r) => {
      const [, p0, w0] = rings[Math.max(r - 1, 0)], [, p1, w1] = rings[Math.min(r + 1, rings.length - 1)], along = (rings[Math.min(r + 1, rings.length - 1)][0] - rings[Math.max(r - 1, 0)][0]) * 0.4 + p1 - p0;
      const slope = r === 0 ? -1 : r === rings.length - 1 ? 1 : clamp((w0 - w1) / Math.max(Math.hypot(along, w0 - w1), 1e-3), -1, 1), flat_ = Math.sqrt(1 - slope * slope * 0.98);
      for (let k = 0; k < sides; k++) { const a = (k / sides) * TAU, c = Math.cos(a), s = Math.sin(a); list.push(from, to, t, past, c * wide + aside, s * deep + ahead, kind, c * flat_, s * flat_, slope); }
      if (r) for (let k = 0; k < sides; k++) { const a = n + (r - 1) * sides + k, b = n + (r - 1) * sides + ((k + 1) % sides); index.push(a, b, a + sides, b, b + sides, a + sides); }
    });
    n += rings.length * sides;
  };
  // a sheet on the back: rows of points [along the back, to the side, behind it]
  const spread_ = (kind, rows) => {
    const wide = rows[0].length;
    rows.forEach((row, r) => row.forEach(([t, x, behind], k) => {
      list.push(0, 1, t, 0, x, -behind, kind, 0.25 * Math.sign(x), -0.95, 0.1);
      if (r && k) { const p = n + r * wide + k; index.push(p - wide - 1, p - wide, p - 1, p - wide, p, p - 1); }
    }));
    n += rows.length * wide;
  };
  const wings = (light_, rim) => { for (const s of [-1, 1]) for (const [kind, big, behind] of [[rim, 1, 0.17], [light_, 0.80, 0.19]]) for (const [low, high, out] of [[0.75, 1.65, 0.62], [-0.05, 0.72, 0.42]]) spread_(kind, [0, 0.25, 0.5, 0.75, 1].map((f) => { const w = out * big * Math.sin(Math.PI * (0.16 + 0.72 * f)) ** 0.8, y = mix(low, high, 0.5 + (f - 0.5) * big); return [[y * 0.75 + 0.18, 0.02 * s, behind], [y, s * w * 0.6, behind + 0.05], [y + 0.08 * (f - 0.5), s * w, behind + 0.12]]; })); };
  const cape = (kind) => spread_(kind, [0, 0.25, 0.5, 0.75, 1].map((f) => [-1, -0.5, 0, 0.5, 1].map((k) => [mix(0.98, -0.75, f), k * mix(0.17, 0.36, f), 0.13 + 0.16 * f + 0.03 * Math.cos(k * 7) * f])));
  return { loft, wings, cape, done: () => ({ list: new Float32Array(list), index: new Uint16Array(index) }) };
};
const body = (sides, plain) => {
  const { loft, done } = skin(sides, plain);
  const limb = (from, to, kind, r0, r1) => loft(from, to, kind, [[0, -0.95 * r0, 0.02 * r0, 0.02 * r0], [0, -0.55 * r0, 0.82 * r0, 0.82 * r0], [0, 0, r0, r0], [0.35, 0, mix(r0, r1, 0.15), mix(r0, r1, 0.15)], [1, 0, r1, r1], [1, 0.55 * r1, 0.82 * r1, 0.82 * r1], [1, 0.95 * r1, 0.02 * r1, 0.02 * r1]]);
  loft(0, 1, TOP, [[0.02, 0, 0.120, 0.085], [0.12, 0, 0.140, 0.104], [0.35, 0, 0.128, 0.092], [0.72, 0, 0.165, 0.112], [0.92, 0, 0.175, 0.100], [1.02, 0, 0.115, 0.075], [1.10, 0, 0.03, 0.03]]);
  loft(0, 1, LEGS, [[-0.20, 0, 0.05, 0.05], [-0.10, 0, 0.150, 0.115], [0.0, 0, 0.160, 0.120], [0.10, 0, 0.148, 0.111], [0.12, 0, 0.128, 0.092]]);
  limb(1, 2, SKIN, 0.056, 0.050);
  loft(1, 2, FACE, [[1, -0.125, 0.02, 0.02, 0.02], [1, -0.095, 0.055, 0.065, 0.012], [1, -0.04, 0.075, 0.092, 0.004], [1, 0.03, 0.082, 0.100], [1, 0.085, 0.066, 0.082, -0.004], [1, 0.115, 0.036, 0.046, -0.006], [1, 0.128, 0.006, 0.006, -0.006]]);
  loft(1, 2, HAIR, [[1, -0.34, 0.03, 0.02, -0.12], [1, -0.27, 0.070, 0.035, -0.110], [1, -0.10, 0.076, 0.050, -0.070], [1, 0.03, 0.092, 0.075, -0.035], [1, 0.10, 0.065, 0.075, -0.015], [1, 0.14, 0.01, 0.01, -0.01]]);
  loft(1, 2, HAT, [[1, 0.035, 0.155, 0.170], [1, 0.045, 0.158, 0.172], [1, 0.055, 0.095, 0.110], [1, 0.135, 0.080, 0.092], [1, 0.150, 0.01, 0.01]]);
  for (const o of [3, 6]) {
    limb(o, o + 1, SLEEVE, 0.056, 0.041); limb(o + 1, o + 2, SKIN, 0.040, 0.028);
    loft(o + 1, o + 2, SKIN, [[1, -0.01, 0.024, 0.022], [1, 0.035, 0.041, 0.022], [1, 0.090, 0.035, 0.020], [1, 0.115, 0.010, 0.008]]);
    if (o === 6) { loft(o + 1, o + 2, BAND, [[0.84, 0, 0.012, 0.012], [0.84, 0, 0.037, 0.037], [0.95, 0, 0.036, 0.036], [0.95, 0, 0.012, 0.012]]); loft(o + 1, o + 2, STICK, [[1, 0.06, 0.004, 0.004], [1, 0.07, 0.018, 0.018], [1, 0.44, 0.018, 0.018], [1, 0.455, 0.004, 0.004]]); }
  }
  for (const [o, toe] of [[9, 15], [12, 16]]) { limb(o, o + 1, LEGS, 0.094, 0.062); limb(o + 1, o + 2, SHIN, 0.062, 0.041); loft(o + 2, toe, SHOES, [[-0.35, 0, 0.01, 0.01], [-0.3, 0, 0.040, 0.045], [0.35, 0, 0.048, 0.045], [0.95, 0, 0.045, 0.030], [1.1, 0, 0.01, 0.01]]); }
  return done();
};
const toys = {
  bar: (loft, a, b, r) => loft(a, b, GLOW, [[0, -0.02, 0.002, 0.002], [0, 0, r, r], [1, 0, r, r], [1, 0.02, 0.002, 0.002]]),
  trail: (loft, j, r, long) => loft(j, j, TRAIL, Array.from({ length: 13 }, (_, k) => [(k / 12) * long, 0, r * (1 - k / 12.5), r * (1 - k / 12.5)])),
  cord: (loft, a, b, r) => loft(a, b, CORD, [[0, 0, r, r], [1, 0, r, r]]),
  stick: () => {
    const { loft, done } = skin(6);
    loft(17, 18, CORD, [[0, 0, 0.018, 0.018], [1, 0, 0.018, 0.018]]);
    for (const end of [0, 1]) loft(17, 18, GLOW, [[end, -0.055, 0.045, 0.045], [end, -0.02, 0.060, 0.060], [end, 0, 0.020, 0.020], [end, 0.02, 0.060, 0.060], [end, 0.055, 0.045, 0.045]]);  // (flowers)
    loft(17, 18, GLOW, [[0.38, 0, 0.022, 0.022], [0.62, 0, 0.022, 0.022]]);
    toys.cord(loft, 5, 19, 0.011); toys.cord(loft, 8, 20, 0.011);
    toys.trail(loft, 17, 0.030, 0.4); toys.trail(loft, 18, 0.030, 0.4);
    return done();
  },
  star: () => {
    const list = [], index = [];
    for (const [side, lift] of [[1, 0.008], [-1, -0.008]]) for (const wide of [0, 0.5, 1]) for (let k = 0; k < 20; k++) {
      const a = (k / 20) * TAU, arm = 0.5 + 0.5 * Math.cos(5 * a), r = wide * mix(0.17, 0.40, arm ** 1.5), at = a - 0.5 * wide * arm;
      list.push(17, 18, 0, lift + 0.03 * wide * Math.sin(5 * a), r * Math.cos(at), r * Math.sin(at), CLOTH, 0.3 * Math.cos(at), 0.3 * Math.sin(at), side);
    }
    for (const base of [0, 60]) for (const ring of [0, 1]) for (let k = 0; k < 20; k++) { const p = base + ring * 20 + k, q = base + ring * 20 + ((k + 1) % 20); index.push(p, q, p + 20, q, q + 20, p + 20); }
    return { list: new Float32Array(list), index: new Uint16Array(index) };
  },
  poi: () => {
    const { loft, done } = skin(6);
    for (const [hand, ball] of [[5, 17], [8, 18]]) {
      toys.cord(loft, hand, ball, 0.007);
      loft(hand, ball, GLOW, [[1, -0.07, 0.004, 0.004], [1, -0.045, 0.050, 0.050], [1, 0, 0.068, 0.068], [1, 0.045, 0.050, 0.050], [1, 0.07, 0.004, 0.004]]);
      toys.trail(loft, ball, 0.055, 0.6);
    }
    return done();
  },
  wand: () => { const { loft, done } = skin(6); toys.bar(loft, 17, 18, 0.022); toys.cord(loft, 8, 19, 0.005); toys.trail(loft, 17, 0.026, 0.45); toys.trail(loft, 18, 0.026, 0.45); return done(); },
  staff: () => {
    const { loft, done } = skin(6);
    toys.cord(loft, 17, 18, 0.016);
    for (const [from, to] of [[0, 0.20], [0.80, 1]]) loft(17, 18, GLOW, [[from, -0.01, 0.004, 0.004], [from, 0, 0.030, 0.030], [to, 0, 0.030, 0.030], [to, 0.01, 0.004, 0.004]]);
    toys.trail(loft, 17, 0.038, 0.5); toys.trail(loft, 18, 0.038, 0.5);
    return done();
  },
  hoop: () => { const { loft, done } = skin(28); loft(17, 18, GLOW, [[0, -0.022, 0.45, 0.45], [0, 0, 0.472, 0.472], [0, 0.022, 0.45, 0.45], [0, 0, 0.428, 0.428], [0, -0.022, 0.45, 0.45]]); return done(); },
};
// where they stand, nearest first (they hide the ones behind), closer together up front. The first plays
export const crowd = () => {
  // Everyone keeps as far from the others as people do there: close before the stage, looser to the sides and the back,
  // in groups of friends with room between them, and two ways that nobody closes. The edge is ragged
  const list = [], cells = new Map(), key = (x, z) => 1000 * Math.floor(x / 4) + Math.floor(z / 4), waves = Array.from({ length: 4 }, (_, k) => [Math.random() * TAU, 0.13 / (1 + 0.5 * k)]);
  const rough = (x, z) => 0.5 + 0.25 * (Math.sin(x * 0.31 + waves[0][0]) * Math.cos(z * 0.27 + waves[1][0]) + Math.sin(x * 0.17 - z * 0.21 + waves[2][0]));
  const room = (x, z) => {
    const a = Math.atan2(x / 43, (z + 19) / 34), out = Math.hypot(x / 43, (z + 19) / 34) / (1 + waves.reduce((sum, [at, much], k) => sum + much * Math.sin((k + 2) * a + at), 0)), off = Math.hypot(x / 34, (z + 37) / 46);
    if (z < -36.6 || z > 14 || Math.abs(x) > 44 || Math.hypot(Math.abs(x) - 24, z + 21.2) < 1.6 || out > 1.25 || (out > 1 && Math.random() < 0.985)) return 0;
    const lane = Math.min(Math.abs(x - 13 - 2.5 * Math.sin(z * 0.16 + waves[3][0])), Math.abs(x + 15 + 2.5 * Math.sin(z * 0.14 + waves[2][0])));
    return (1.35 + 1.75 * Math.min(off, 1.2) ** 1.4 + 1.5 * rough(x, z) ** 2) * (lane < 1.1 && z > -31 ? 1.7 : 1) * (0.8 + 0.4 * Math.random());
  };
  for (let i = 0; i < 16000 && list.length < 600; i++) {
    const near = list.length > 40 && Math.random() < 0.30 ? list[Math.floor(Math.random() * list.length)] : null;  // (a friend stands by)
    const a = Math.random() * TAU, far = near ? 1.1 + 0.5 * Math.random() : 0, x = near ? near[0] + far * Math.cos(a) : (Math.random() - 0.5) * 90, z = near ? near[1] + far * Math.sin(a) : -37 + 52 * Math.random(), own = room(x, z);
    if (!own || (near && near[4] > 3)) continue;
    const cx = Math.floor(x / 4), cz = Math.floor(z / 4); let free = true;
    for (let j = -1; j < 2 && free; j++) for (let k = -1; k < 2 && free; k++) for (const p of cells.get(1000 * (cx + j) + cz + k) || []) if (Math.hypot(p[0] - x, p[1] - z) < (near && p[5] === near[5] ? 1.05 : own)) { free = false; break; }
    if (!free) continue;
    const one = [x, z, 0.92 + 0.15 * Math.random(), Math.random(), 1, near ? near[5] : i]; if (near) near[4] += 1;
    list.push(one); const at = key(x, z); if (!cells.has(at)) cells.set(at, []); cells.get(at).push(one);
  }
  list.sort((p, q) => q[1] - p[1]);
  return new Float32Array([0.3, -STAGE + 6.2, 1.05, 0.62, ...list.flatMap((p) => p.slice(0, 4))]);
};
// ---- smoke and flame jets, sparks, fireworks, confetti
const PUFF = `${HEAD}
uniform vec4 u_jets[${JETS}];
uniform vec4 u_jet;
in vec2 a_corner;
in vec4 a_seed;
out vec2 v_uv;
flat out vec3 v_light;
void main() {
  vec4 jet = u_jets[int(a_seed.x)];
  float life = mix(1.9, 0.62, u_jet.x), age = jet.w - a_seed.y * mix(0.55, 0.5, u_jet.x), k = age / life;
  vec2 q = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
  if (age < 0.0 || k > 1.0 || u_jet.y < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float rise = u_jet.z * (1.0 - exp(-age * mix(3.2, 4.0, u_jet.x))), r = mix(0.5 + 2.8 * k, 0.55 + 1.1 * k, u_jet.x);
  vec3 at = jet.xyz + vec3((a_seed.z - 0.5) * r * 1.4 + u_jet.w * age, rise, (a_seed.w - 0.5) * r);
  float turn = a_seed.z * 6.28 + age * (a_seed.w - 0.5) * 3.0;
  vec2 e = mat2(cos(turn), sin(turn), -sin(turn), cos(turn)) * q * r;
  vec3 fire = mix(mix(vec3(1.0, 0.42, 0.09), vec3(0.75, 0.07, 0.006), smoothstep(0.0, 0.55, k)), a.rgb * 1.2, 0.22), cold = mix(vec3(0.7), shade(a_seed.w), 0.75) * exp(-rise * 0.16);
  v_light = mix(cold * 0.95, fire * 1.7, u_jet.x) * u_jet.y * (1.0 - k) * (1.0 - k) * smoothstep(0.0, 0.05, k);
  v_uv = q;
  gl_Position = view * vec4(at + right.xyz * e.x + up.xyz * e.y, 1.0);
}`;
const PUFF_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec2 v_uv;
flat in vec3 v_light;
out vec4 o;
void main() {
  float r = dot(v_uv, v_uv), n = textureLod(u_smoke, vec3(v_uv * 0.23, v_light.r + eye.w * 0.2), 0.0).r * 0.6 + textureLod(u_smoke, vec3(v_uv * 0.61, v_light.g + eye.w * 0.5), 0.0).r * 0.4;
  float body = max(1.0 - r, 0.0) * smoothstep(0.38, 0.62, n + 0.22 * (1.0 - r));
  o = vec4(v_light * body * (0.35 + 1.3 * body), 0.0);
}`;
const SPARK = `${HEAD}${RIBBON}
uniform vec4 u_spots[${SPOTS}], u_tints[${SPOTS}];
in vec2 a_corner;
in vec4 a_seed;                 // (three random numbers, and its spot)
flat out vec3 v_light;
vec3 there(vec4 spot, float big, float age) {
  float turn = a_seed.x * 6.2832, out_ = 1.5 * a_seed.y;
  return spot.xyz + vec3(cos(turn) * out_, big * (0.55 + 0.45 * a_seed.z), sin(turn) * out_) * age - vec3(0.0, 4.9 * age * age, 0.0);
}
void main() {
  vec4 spot = u_spots[int(a_seed.w)], tint = u_tints[int(a_seed.w)];
  float life = 0.95 + 0.5 * a_seed.z, age = fract(eye.w / life + a_seed.x * 7.1 + a_seed.z) * life, k = age / life;
  if (dot(tint.rgb, vec3(1.0)) < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  gl_Position = ribbon(there(spot, tint.w, max(age - 0.035, 0.0)), there(spot, tint.w, age), a_corner, 0.06, 1.4 * ahead.w);
  v_light = mix(tint.rgb, hot.rgb, 0.5 * exp(-k * 12.0)) * pow(1.0 - k, 1.1) * 3.2 * (0.4 + 0.6 * a_corner.x);
}`;
const PAPER = `${HEAD}
uniform float u_age;
in vec2 a_corner;
in vec4 a_seed;
out vec2 v_uv;
flat out vec4 v_light;
void main() {
  float fall = 1.5 + 1.1 * a_seed.w, top = 12.0 + 17.0 * a_seed.y, own = fract(a_seed.x * 31.7 + a_seed.z * 17.3), age = u_age - 0.25 * own;
  if (u_age < 0.0) {
    float k = fract(a_seed.w + eye.w * (0.010 + 0.006 * own));
    vec3 at = vec3((a_seed.x * 2.0 - 1.0) * 46.0 + 1.5 * sin(eye.w * 0.2 + own * 30.0), 0.5 + 40.0 * k, -14.0 - 50.0 * a_seed.z);
    vec4 P = view * vec4(at, 1.0);
    P.xy += vec2(a_corner.x * 2.0 - 1.0, a_corner.y) * vec2(size.y / size.x, 1.0) / up.w * 1.1;
    v_uv = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
    v_light = vec4(mix(vec3(1.0, 0.62, 0.28), a.rgb * 1.5, 0.55) * -u_age * (0.75 + 0.25 * sin(eye.w * (1.5 + own) + own * 60.0)) * smoothstep(0.0, 0.05, k) * smoothstep(1.0, 0.7, k), 0.0);
    gl_Position = P;
    return;
  }
  float side = a_seed.x < 0.5 ? -1.0 : 1.0, shot = 1.0 - exp(-2.6 * max(age, 0.0)), falling = max(age - 0.9, 0.0);
  vec3 from = vec3(side * 15.0, 3.0, -${STAGE - 7}.0), to = vec3(side * (5.0 + 31.0 * sqrt(fract(a_seed.x * 2.0))), top, mix(-${STAGE - 8}.0, -6.0, a_seed.z));  // (over the crowd to both sides, the middle stays free)
  vec3 at = mix(from, to, shot) + vec3(sin(age * (1.1 + own) + own * 40.0) * 0.7, -falling * fall, cos(age * (0.9 + own) + own * 20.0) * 0.6);
  vec4 P = view * vec4(at, 1.0);
  if (age < 0.0 || at.y < 0.2 || P.w < 0.8) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float a1 = age * (3.0 + 5.0 * own) + own * 50.0, a2 = age * (2.0 + 3.0 * a_seed.w) + a_seed.z * 50.0;
  vec3 u = vec3(cos(a1), sin(a1) * sin(a2), sin(a1) * cos(a2)), v = vec3(0.0, cos(a2), -sin(a2)), n = cross(u, v);
  vec2 q = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
  float big = max(0.055 + 0.04 * own, P.w * up.w * 2.2 * ahead.w / size.y);
  v_uv = q;
  v_light = vec4(mix(shade(own), hot.rgb, step(0.8, a_seed.w)) * (0.16 + 0.75 * pow(abs(n.z), 3.0) * (0.5 + 0.5 * mood.x) + 0.6 * rig.y), smoothstep(0.8, 2.5, P.w));
  gl_Position = view * vec4(at + (u * q.x + v * q.y * 0.6) * big, 1.0);
}`;
const PAPER_LIGHT = `#version 300 es
precision highp float;
in vec2 v_uv;
flat in vec4 v_light;
out vec4 o;
void main() {
  vec2 q = v_uv * vec2(3.4, 2.7);
  float body = smoothstep(1.0, 0.75, max(abs(q.x) - 0.2 * q.y, abs(q.y)));                    // (a lantern: its paper, brighter below, and its glow)
  o = v_light.a > 0.0 ? vec4(v_light.rgb, 1.0) * v_light.a : vec4(v_light.rgb * (body * (0.75 - 0.35 * q.y) + 0.30 * exp(-dot(v_uv, v_uv) * 7.0)) * smoothstep(1.0, 0.7, length(v_uv)), 0.0);
}`;

// ---- the lens: bloom over six sizes, and film tone mapping that keeps bright colours and lets only the core go white
const SHRINK = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_sheet;
uniform float u_first;
out vec4 o;
vec3 at(vec2 p) { return min(textureLod(u_src, p, 0.0).rgb, vec3(24.0)); }
vec3 calm(vec3 c) { return c / (1.0 + u_first * max(c.r, max(c.g, c.b))); }  // (so a single bright pixel does not flicker)
void main() {
  vec2 uv = gl_FragCoord.xy / u_sheet, d = 0.5 / u_sheet;
  vec3 mid = calm(at(uv + d * vec2(-0.5, -0.5))) + calm(at(uv + d * vec2(0.5, -0.5))) + calm(at(uv + d * vec2(-0.5, 0.5))) + calm(at(uv + d * vec2(0.5, 0.5)));
  vec3 out_ = calm(at(uv + d * vec2(-1.5, -1.5))) + calm(at(uv + d * vec2(1.5, -1.5))) + calm(at(uv + d * vec2(-1.5, 1.5))) + calm(at(uv + d * vec2(1.5, 1.5)));
  vec3 c = mid * 0.15 + out_ * 0.10;
  o = vec4(c / max(1.0 - u_first * max(c.r, max(c.g, c.b)), 0.04), 1.0);
}`;
const GROW = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_sheet;
uniform float u_much;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_sheet, d = 1.0 / vec2(textureSize(u_src, 0));
  vec3 c = textureLod(u_src, uv, 0.0).rgb * 4.0;
  c += (textureLod(u_src, uv + vec2(d.x, 0.0), 0.0).rgb + textureLod(u_src, uv - vec2(d.x, 0.0), 0.0).rgb + textureLod(u_src, uv + vec2(0.0, d.y), 0.0).rgb + textureLod(u_src, uv - vec2(0.0, d.y), 0.0).rgb) * 2.0;
  c += textureLod(u_src, uv + d, 0.0).rgb + textureLod(u_src, uv - d, 0.0).rgb + textureLod(u_src, uv + vec2(d.x, -d.y), 0.0).rgb + textureLod(u_src, uv + vec2(-d.x, d.y), 0.0).rgb;
  o = vec4(c * u_much / 16.0, 1.0);
}`;
// a smaller picture enlarged with sharp edges
const ENLARGED = `uniform sampler2D u_src;
uniform vec2 u_sheet, u_from;   // (the size it gets and the one it has)
vec3 seen(vec2 p) { vec3 c = textureLod(u_src, p / u_from, 0.0).rgb; return c / (1.0 + max(c.r, max(c.g, c.b))); }
// a smaller picture enlarged with sharp edges: Catmull and Rom's curve in five looks, kept within what is around
vec3 enlarged(vec2 uv) {
  vec2 p = uv * u_from, m = floor(p - 0.5) + 0.5, f = p - m, w0 = f * (-0.5 + f * (1.0 - 0.5 * f)), w1 = 1.0 + f * f * (-2.5 + 1.5 * f), w2 = f * (0.5 + f * (2.0 - 1.5 * f)), w3 = f * f * (-0.5 + 0.5 * f), w = w1 + w2, at = m + w2 / w;
  vec3 mid = seen(at), l = seen(vec2(m.x - 1.0, at.y)), r = seen(vec2(m.x + 2.0, at.y)), d = seen(vec2(at.x, m.y - 1.0)), u = seen(vec2(at.x, m.y + 2.0));
  float a_ = w.x * w.y, b_ = w0.x * w.y, c_ = w3.x * w.y, d_ = w.x * w0.y, e_ = w.x * w3.y;
  vec3 c = (mid * a_ + l * b_ + r * c_ + d * d_ + u * e_) / (a_ + b_ + c_ + d_ + e_), p0 = seen(m), p1 = seen(m + vec2(1.0, 0.0)), p2 = seen(m + vec2(0.0, 1.0)), p3 = seen(m + 1.0);
  c = clamp(c, min(min(p0, p1), min(p2, p3)), max(max(p0, p1), max(p2, p3)));
  return c / max(1.0 - max(c.r, max(c.g, c.b)), 0.01);
}
`;
const LIFT = `#version 300 es
precision highp float;
${ENLARGED}
out vec4 o;
void main() { o = vec4(enlarged(gl_FragCoord.xy / u_sheet), 1.0); }`;
const FILM = `#version 300 es
precision highp float;
${ENLARGED}
uniform sampler2D u_bloom;
uniform vec3 u_look, u_grade;   // (grade: contrast, colour, how much its edges darken)
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_sheet;
  vec3 c = ((u_from.x < u_sheet.x - 0.5 ? enlarged(uv) : textureLod(u_src, uv, 0.0).rgb) + textureLod(u_bloom, uv, 0.0).rgb * u_look.y) * u_look.x;
  c *= 1.0 - u_grade.z * dot(uv - 0.5, uv - 0.5);
  float most = max(c.r, max(c.g, c.b));
  c = mix(c, vec3(most), 0.45 * smoothstep(2.5, 12.0, most));
  c = clamp(c * (2.51 * c + 0.03) / (c * (2.43 * c + 0.59) + 0.14), 0.0, 1.0);
  c = mix(12.92 * c, 1.055 * pow(max(c, 1e-5), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
  c = clamp(mix(vec3(dot(c, vec3(0.3, 0.55, 0.15))), c, u_grade.y), 0.0, 1.0);
  c = mix(c, c * c * (3.0 - 2.0 * c), u_grade.x);
  float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy + u_look.z, vec2(0.06711056, 0.00583715))));
  o = vec4(c + (n - 0.5) / 255.0, 1.0);
}`;

// ---- regular 4D bodies with corners on the hypersphere, and two families of circles on it. Each is EDGES long: one
// with fewer repeats, shown as it was a moment ago
function* corners(n) { for (let i = 0; i < 2 ** n; i++) yield Array.from({ length: n }, (_, k) => (i >> k) & 1 ? 1 : -1); }
const dot = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2] + p[3] * q[3];
const unit = (p) => { const l = Math.hypot(...p); return p.map((x) => x / l); };
const joined = (points, near) => {
  const pairs = [];
  for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) if (Math.abs(dot(points[i], points[j]) - near) < 0.01) pairs.push([points[i], points[j]]);
  return pairs;
};
export const FIGURES = {
  tesseract: () => joined([...corners(4)].map(unit), 0.5),
  cross: () => joined([0, 1, 2, 3].flatMap((k) => [1, -1].map((s) => [0, 1, 2, 3].map((i) => (i === k ? s : 0)))), 0),
  octaplex: () => joined(twentyfour(), 0.5),
  tetraplex: () => joined(sixhundred(), (1 + Math.sqrt(5)) / 4),
  dodecaplex: () => {
    const points = sixhundred(), near = points.map((p, i) => points.flatMap((q, j) => (j !== i && dot(p, q) > 0.8 ? [j] : []))), faces = new Map(), pairs = [];
    points.forEach((p, i) => { for (const j of near[i]) if (j > i) for (const k of near[j]) if (k > j && near[i].includes(k)) for (const l of near[k]) if (l > k && near[i].includes(l) && near[j].includes(l)) {
      const cell = [i, j, k, l], middle = unit([0, 1, 2, 3].map((c) => cell.reduce((sum, n) => sum + points[n][c], 0)));
      for (const out of cell) { const face = cell.filter((n) => n !== out).join(); if (faces.has(face)) pairs.push([faces.get(face), middle]); else faces.set(face, middle); }
    } });
    return pairs;
  },
  hopf: () => circles(60, 20, (i, t) => {                                                    // 60 linked circles, each linked once with every other
    const ring = i % 4, turn = ((i - ring) / 60 + ring / 16) * TAU, high = [0.28, 0.6, 0.97, 1.29][ring];
    return [Math.cos(high) * Math.cos(t + turn), Math.cos(high) * Math.sin(t + turn), Math.sin(high) * Math.cos(t), Math.sin(high) * Math.sin(t)];
  }),
  torus: () => [...circles(24, 25, (i, t) => [Math.cos((i / 24) * TAU), Math.sin((i / 24) * TAU), Math.cos(t), Math.sin(t)].map((x) => x * Math.SQRT1_2)),
    ...circles(24, 25, (i, t) => [Math.cos(t), Math.sin(t), Math.cos((i / 24) * TAU), Math.sin((i / 24) * TAU)].map((x) => x * Math.SQRT1_2))],
};
const circles = (n, parts, at) => Array.from({ length: n * parts }, (_, k) => { const i = Math.floor(k / parts), j = k % parts; return [at(i, (j / parts) * TAU), at(i, ((j + 1) / parts) * TAU)]; });
const twentyfour = () => [0, 1, 2, 3].flatMap((i) => [0, 1, 2, 3].filter((j) => j > i).flatMap((j) => [...corners(2)].map((s) => unit([0, 1, 2, 3].map((k) => (k === i ? s[0] : k === j ? s[1] : 0))))));
const sixhundred = () => {
  const gold = (1 + Math.sqrt(5)) / 2, EVEN = [[0, 1, 2, 3], [0, 2, 3, 1], [0, 3, 1, 2], [1, 0, 3, 2], [1, 2, 0, 3], [1, 3, 2, 0], [2, 0, 1, 3], [2, 1, 3, 0], [2, 3, 0, 1], [3, 0, 2, 1], [3, 1, 0, 2], [3, 2, 1, 0]];
  const axes = [0, 1, 2, 3].flatMap((k) => [1, -1].map((s) => [0, 1, 2, 3].map((i) => (i === k ? s : 0))));
  const rest = EVEN.flatMap((order) => [...corners(3)].map((s) => { const p = []; [(s[0] * gold) / 2, s[1] / 2, s[2] / (2 * gold), 0].forEach((x, i) => { p[order[i]] = x; }); return p; }));
  return [...axes, ...[...corners(4)].map(unit), ...rest];
};

// ---- the show by the song's kinds and moods: effects, sharpness, crowd, figures and screens. Songs between two kinds
// get a show between them
export const SHOWS = {
  hard: { lamps: 1, lasers: 0.45, strobes: 1, flames: 1, smoke: 0.6, sparks: 0.4, paper: 0, shells: 0.35, sheets: 0.3, aurora: 0.15, water: 0, jump: 0.34, hands: 0.55, sharp: 1, pale: 0.35, quick: 1.35, figures: ["tesseract", "cross", "octaplex"], blades: [2, 5, 4, 0, 1], films: [2, 5, 0, 1] },
  rave: { lamps: 1, lasers: 1, strobes: 0.7, flames: 0, smoke: 0.7, sparks: 0.6, paper: 1, shells: 1, sheets: 1, aurora: 0.7, water: 0, jump: 0.32, hands: 0.85, sharp: 0.6, pale: 0, quick: 1.1, figures: ["dodecaplex", "hopf", "tetraplex"], blades: [4, 0, 6, 3, 1], films: [5, 6, 3, 0] },
  techno: { lamps: 0.85, lasers: 0.55, strobes: 0.6, flames: 0, smoke: 0.7, sparks: 0.35, paper: 0, shells: 0.15, sheets: 0.6, aurora: 0.15, water: 0, jump: 0.15, hands: 0.3, sharp: 0.8, pale: 0.4, quick: 0.9, figures: ["octaplex", "tesseract", "torus"], blades: [5, 6, 2, 1], films: [5, 1, 2, 3] },
  psy: { lamps: 0.8, lasers: 0.9, strobes: 0.4, flames: 0.3, smoke: 0.4, sparks: 0.3, paper: 0.3, shells: 0.2, sheets: 0.8, aurora: 0.6, water: 0, jump: 0.24, hands: 0.55, sharp: 0.4, pale: 0, quick: 1.15, figures: ["torus", "tetraplex", "hopf"], blades: [1, 4, 3, 6], films: [4, 5, 3, 6] },
  dance: { lamps: 0.95, lasers: 0.45, strobes: 0.4, flames: 0.1, smoke: 0.6, sparks: 0.7, paper: 1, shells: 0.5, sheets: 0.45, aurora: 0.45, water: 0, jump: 0.24, hands: 0.7, sharp: 0.45, pale: 0, quick: 1, figures: ["hopf", "octaplex", "dodecaplex"], blades: [4, 0, 5, 3, 1], films: [6, 0, 5, 4] },
  bass: { lamps: 0.95, lasers: 0.6, strobes: 0.7, flames: 0.7, smoke: 1, sparks: 0.3, paper: 0.2, shells: 0.2, sheets: 0.4, aurora: 0.2, water: 0, jump: 0.3, hands: 0.55, sharp: 0.9, pale: 0.15, quick: 1, figures: ["octaplex", "torus", "tesseract"], blades: [4, 2, 0, 5, 1], films: [5, 1, 6, 0] },
  rock: { lamps: 1, lasers: 0.1, strobes: 0.5, flames: 0.8, smoke: 0.4, sparks: 0.8, paper: 0.3, shells: 0.3, sheets: 0, aurora: 0.3, water: 0, jump: 0.2, hands: 0.6, sharp: 0.6, pale: 0.25, quick: 0.9, figures: ["cross", "tesseract", "octaplex"], blades: [0, 6, 1, 5], films: [1, 0, 2, 6] },
  calm: { lamps: 0.4, lasers: 0, strobes: 0, flames: 0, smoke: 0, sparks: 0, paper: 0, shells: 0, sheets: 0.12, aurora: 1.1, water: 1, jump: 0, hands: 0.3, sharp: 0, pale: 0, quick: 0.45, figures: ["hopf", "dodecaplex", "torus"], blades: [3, 3, 6], films: [4, 1, 4] },
};
// what Style makes of each part of a show: calm, lively, intense (now.temper lies between them for a song's own)
const STYLED = { lamps: [0.75, 1, 1.1], lasers: [0.10, 1, 1.3], strobes: [0, 1, 1.4], flames: [0, 0.9, 1.6], smoke: [0.5, 1, 1.3], sparks: [0.6, 1.2, 1.1], paper: [0.3, 1.5, 0.9], shells: [0.7, 1.2, 1.3], sheets: [1.8, 1, 0.8], aurora: [1.4, 1, 0.7], jump: [0.3, 1, 1.3], sharp: [0.3, 1, 1.4], pale: [0.4, 0.8, 1.6], quick: [0.7, 1, 1.18], water: [1.2, 1, 0.5] };
// (what the blades and films show and from where you look, if the style asks for its own)
const STYLE_CUES = [{ blades: [3, 2, 3], films: [3, 0, 4], views: [0, 2, 4, 5, 6], aims: 0 }, null, { blades: [5, 6, 4, 0, 1], films: [5, 2, 1, 5], views: [3, 7, 8, 9, 1, 0] }];
const styled = (knob, w) => { const [a, b, c] = STYLED[knob] || [1, 1, 1]; return w < 0.5 ? mix(a, b, 2 * w) : mix(b, c, 2 * w - 1); };
// ---- the dancers: dances of eight beats, posed once into a sheet the shader reads. Hands are measured from the
// shoulders' middle, feet from the floor under the hips, both [out to its side, up, forward]. x y z: hips off their
// spot. turn, twist: body, and chest against hips. lean, side. hlAt, hrAt: a hand from the floor, for held things.
// elbows: how far out. loose: feet go with the body. toy: its four points.
// A dance is baked for the song's tempo, so nobody falls faster or hangs in the air. `took`: seconds per beat of it
const GRAVITY = 9.81, TOES = 0.07;
let took = 0.47;
const wave = (b, n, at = 0) => Math.sin(TAU * (b / n + at)), hop = (b) => 4 * frac(b) * (1 - frac(b)), land = (b) => (0.5 + 0.5 * Math.cos(TAU * b)) ** 3;
const flip = (b, n, at = 0) => { const w = 2.6 * wave(b, n, at); return w / Math.sqrt(1 + w * w); };
const toward = (f, a, b) => a.map((x, i) => mix(x, b[i], f)), half = (x) => 0.5 + 0.5 * x;
const pulse = (b, n, at) => { const d = frac((b - at) / n) * n; return d < 1 ? Math.sin(Math.PI * d) ** 2 : 0; };
// a pose held as the beat falls: 0 to 1 by the next. keyed: keys[k] on beat k. rest: 1 and -1 on alternate beats
const arrive = (b, from = 0.4) => ease((frac(b) - from) / (1 - from)), rest = (b) => { const c = Math.cos(Math.PI * b); return c * (1.4 - 0.4 * c * c); };
const keyed = (b, keys, from) => { const n = keys.length, at = ((Math.floor(b) % n) + n) % n; return mix(keys[at], keys[(at + 1) % n], arrive(b, from)); };
const along = (b, side, path, every, at, high, z = 0) => { const u = (b - at) / every, k = Math.floor(u), f = clamp((u - k - 0.45) / 0.55), there = (i) => path(at + (i + 0.22) * every); return [0.12 + side * mix(there(k), there(k + 1), ease(f)), high * Math.sin(Math.PI * f), z]; };
// up between beats, only as much as a body on its feet has time for
const lift = (b, high, n = 1) => Math.min(high, 1.5 * GRAVITY * ((n * took) / TAU) ** 2) * (0.5 - 0.5 * Math.cos((TAU * b) / n)), sink = (b, deep) => -Math.min(deep, 1.35 * GRAVITY * (took / TAU) ** 2) * land(b);
// a jump every n beats, as high as time allows: down on the beat, off the toes, then only gravity. y: hips, up: feet,
// fly: 1 mid-air, gone: share of flight over
const jump = (b, n, high, tuck = 0.03) => {
  const all = n * took, air = Math.max(Math.min(Math.sqrt((8 * high) / GRAVITY), 0.54 * all, all - 0.2), 0.02), down = all - air, off = (GRAVITY * air) / 2;
  const t = frac(b / n + (0.5 * down) / all) * all, deep = (off * down) / Math.PI, one = Math.max(Math.min(deep, 0.24), 0.75 * deep - 0.23 * GRAVITY * (down / Math.PI) ** 2), k = (Math.PI * t) / down;
  if (t < down) return { y: TOES - one * Math.sin(k) - ((deep - one) / 3) * Math.sin(3 * k), up: 0, fly: 0, gone: 0 };
  const s = t - down, rise = off * s - (GRAVITY * s * s) / 2, fly = Math.sin((Math.PI * s) / air) ** 2;
  return { y: TOES + rise, up: rise + tuck * fly, fly, gone: s / air };
};
const swung = (b, n) => 0.5 - 0.5 * Math.cos((TAU * b) / n + 0.6);
// from foot to foot. A turn (`turn`) sets each foot where it will carry them
const tread = (b, high, turn = () => 0) => {
  const s = wave(b, 2), foot = (at) => { const u = b / 2 + at, k = Math.floor(u), f = ease(2 * (u - k)), a = mix(turn(2 * (k - at) - 0.5), turn(2 * (k - at) + 1.5), f) - turn(b), up = high * Math.max(at ? -s : s, 0), side = at ? 1 : -1, x = 0.13 * side, z = 0.4 * up; return [side * (x * Math.cos(a) + z * Math.sin(a)), up, z * Math.cos(a) - x * Math.sin(a), a]; };
  return { x: 0.10 * s, y: -0.06 + sink(b, 0.05), turn: turn(b), fl: foot(0), fr: foot(0.5) };
};
// a walker's foot: `long` metres back while it carries, then forward
const stride = (u, long, high, stands) => { const k = frac(u), f = clamp((k - stands) / (1 - stands)); return [k < stands ? 0 : high * Math.sin(Math.PI * f) ** 1.5, long * (k < stands ? 0.5 - k / stands : ease(f) - 0.5)]; };
const GAITS = { walk: { long: 0.78, stands: 0.6, beat: 0.5 }, dash: { long: 0.84, stands: 0.38, beat: 0.34 }, stagger: { long: 0.52, stands: 0.56, beat: 0.40 }, swing: { long: 0.25, stands: 0.6 } };
// for the toys
const X = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], tock = (b) => Math.cos(Math.PI * b);
const on = (c, r, a, u = X, v = Y) => c.map((p, i) => p + r * (Math.cos(a) * u[i] + Math.sin(a) * v[i])), bar = (c, r, a, u, v) => [on(c, r, a, u, v), on(c, -r, a, u, v)], balls = (l, r) => [l, r, l, r];
const sticks = (b, c, a, free = 0) => { const s = tock(b), l = half(s) ** 2 * (1 - free), r = half(-s) ** 2 * (1 - free); return { ...tread(b, 0.06), twist: 0.12 * s, hlAt: [-0.32 + 0.05 * l, 1.04 + 0.05 * hop(b), 0.18], hrAt: [0.32 - 0.05 * r, 1.04 + 0.05 * hop(b), 0.18], toy: [...bar(c, 0.33, a), toward(l, [-0.22, 1.14, 0.44], on([c[0], 1.12, c[2]], 0.10, a)), toward(r, [0.22, 1.14, 0.44], on([c[0], 1.12, c[2]], 0.10, a))] }; };
const thrown = (b) => { const n = took < 0.62 ? 2 : 1, f = clamp((b - 5) / n); return [f, 0.5 * GRAVITY * (n * took) ** 2 * f * (1 - f)]; };
export const DANCES = {
  sway: (b) => ({ x: 0.07 * wave(b, 4), y: -0.02 + sink(b, 0.05), side: 0.10 * wave(b, 4), twist: 0.12 * wave(b, 4, 0.1), nod: 0.16 * land(b), hl: [0.16, -0.40 + 0.04 * wave(b, 4), 0.14], hr: [0.16, -0.40 - 0.04 * wave(b, 4), 0.14] }),
  float: (b) => ({ x: 0.08 * wave(b, 8), y: -0.02 + sink(b, 0.05), side: 0.14 * wave(b, 8), twist: 0.25 * wave(b, 8, 0.1), nod: -0.25 + 0.10 * land(b), hl: [0.34 - 0.18 * wave(b, 8), 0.38 + 0.12 * wave(b, 8, 0.2), 0.10], hr: [0.34 + 0.18 * wave(b, 8), 0.38 - 0.12 * wave(b, 8, 0.2), 0.10] }),
  touch: (b) => { const c = land(b / 2 + 0.5), left = ((Math.floor(b) % 4) + 4) % 4 < 2, up = 0.08 * Math.sin(Math.PI * arrive(b)), w = Math.sin((Math.PI * (b - 0.05)) / 2); return { x: 0.17 * w, y: -0.05 + sink(b, 0.04), side: -0.08 * w, twist: 0.2 * w, fl: [keyed(b, [0.25, -0.02, 0.25, 0.25]), left ? up : 0, 0], fr: [keyed(b, [0.25, 0.25, 0.25, -0.02]), left ? 0 : up, 0], hl: [mix(0.30, 0.02, c), -0.12, 0.32], hr: [mix(0.30, 0.02, c), -0.12, 0.32] }; },
  wave: (b) => { const s = wave(b, 4); return { x: 0.10 * s, y: -0.02 + sink(b, 0.06), side: 0.20 * s, nod: -0.1 + 0.12 * land(b), hl: [0.20 - 0.26 * s, 0.56 - 0.05 * s, 0.04], hr: [0.20 + 0.26 * s, 0.56 + 0.05 * s, 0.04] }; },
  roll: (b) => { const s = wave(b, 2), c = Math.cos(Math.PI * b); return { z: 0.10 * s, y: -0.10 - 0.06 * c, lean: -0.26 * s, nod: 0.3 * c, twist: 0.3 * wave(b, 4), fl: [0.18, 0, 0.05], fr: [0.18, 0, -0.05], hl: [0.12, 0.06 + 0.16 * wave(b, 2, 0.1), 0.34 + 0.10 * c], hr: [0.12, 0.06 + 0.16 * wave(b, 2, 0.6), 0.34 - 0.10 * c] }; },
  disco: (b) => { const s = half(rest(b)), k = flip(b, 8, 0.125), up = toward(s, [-0.06, -0.42, 0.22], [0.40, 0.58, 0.06]), hip = [0.22, -0.40, -0.02]; return { x: 0.08 * k * (1 - 2 * s), y: -0.03 + sink(b, 0.05), side: 0.14 * k * (2 * s - 1), twist: 0.3 * k * (0.5 - s), nod: -0.2 * s, fl: [0.22, 0, 0], fr: [0.22, 0, 0.04], hl: toward(half(k), up, hip), hr: toward(half(k), hip, up) }; },
  floss: (b) => { const s = wave(b, 1, 0.25), zl = 0.24 * flip(b, 2, 0.25), zr = 0.24 * flip(b, 2); return { x: -0.16 * s, y: -0.03 + sink(b, 0.04), side: 0.10 * s, elbows: 0.5, fl: [0.17, 0, 0], fr: [0.17, 0, 0], hl: [0.18 - 0.36 * s, -0.40, zl], hr: [0.18 + 0.36 * s, -0.40, zr] }; },
  robot: (b) => { const at = Math.floor(b), f = arrive(b, 0.55), k = (i) => ((i % 8) + 8) % 8, L = [[0.20, 0.10, 0.25], [0.30, 0.40, 0.05], [0.30, -0.20, 0.25], [0.05, 0.05, 0.36], [0.48, 0, 0.05], [0.30, 0.42, 0.02], [0.10, -0.3, 0.3], [0.45, -0.1, 0.1]], T = [0.5, 0, -0.5, 0, 0.6, 0.2, -0.6, -0.2]; return { y: -0.03, twist: mix(T[k(at)], T[k(at + 1)], f), nod: 0.12 * mix(at & 1, 1 - (at & 1), f), side: 0.06 * (at & 2 ? 1 : -1) * f * (1 - f) * 4, hl: toward(f, L[k(at)], L[k(at + 1)]), hr: toward(f, L[k(at + 4)], L[k(at + 5)]) }; },
  shuffle: (b) => { const s = wave(b, 2), l = Math.max(s, 0), r = Math.max(-s, 0); return { x: 0.09 * s, y: -0.05 + lift(b, 0.06), lean: 0.14, twist: 0.35 * s, fl: [0.10, 0.34 * l, 0.26 * wave(b, 2, 0.12)], fr: [0.10, 0.34 * r, -0.26 * wave(b, 2, 0.12)], hl: [0.16, -0.10 - 0.16 * s, 0.26 - 0.22 * s], hr: [0.16, -0.10 + 0.16 * s, 0.26 + 0.22 * s] }; },
  slide: (b) => { const path = (at) => 0.34 * wave(at, 8), k = wave(b, 1, 0.25); return { x: path(b) - 0.04 * wave(b, 1), y: -0.07 + lift(b, 0.04, 0.5), side: 0.12 * wave(b, 8, 0.25), twist: 0.2 * k, fl: along(b, -1, path, 1, 0, 0.10, 0.05), fr: along(b, 1, path, 1, 0.5, 0.10, -0.05), hl: [0.44 + 0.1 * k, 0.02 + 0.22 * k, 0.1], hr: [0.44 - 0.1 * k, 0.02 - 0.22 * k, 0.1] }; },
  stomp: (b) => { const s = wave(b, 2), l = Math.max(s, 0), r = Math.max(-s, 0); return { x: 0.08 * s, y: -0.08 + lift(b, 0.10), lean: 0.10, twist: -0.55 * s, fl: [0.10 + 0.05 * l, 0.40 * l, 0.42 * l], fr: [0.10 + 0.05 * r, 0.40 * r, 0.42 * r], hl: [0.14 + 0.10 * r, -0.06 + 0.22 * r, 0.30], hr: [0.14 + 0.10 * l, -0.06 + 0.22 * l, 0.30] }; },
  pump: (b) => { const s = flip(b, 2), j = jump(b, 1, 0.12); return { y: j.y, lean: 0.06, twist: 0.25 * s, nod: -0.15, fl: [0.12, j.up, -0.04 * j.fly], fr: [0.12, j.up, -0.04 * j.fly], hl: toward(half(s), [0.18, 0.10, 0.20], [0.14, 0.62, 0.10]), hr: toward(half(-s), [0.18, 0.10, 0.20], [0.14, 0.62, 0.10]) }; },
  pogo: (b) => { const j = jump(b, 1, 0.12), s = 0.04 * wave(b, 4), u = swung(b, 1); return { y: j.y, nod: -0.22, side: 0.06 * wave(b, 4), fl: [0.11, j.up, 0], fr: [0.11, j.up, 0], hl: [0.18 - s, 0.40 + 0.20 * u, 0.14 - 0.06 * u], hr: [0.18 + s, 0.40 + 0.20 * u, 0.14 - 0.06 * u] }; },
  hopper: (b) => { const j = jump(b, 1, 0.10), s = wave(b, 8), c = wave(b, 2, 0.25); return { y: j.y, lean: 0.10, nod: 0.12 * land(b), twist: 0.25 * s + 0.14 * c, fl: [0.12, j.up, 0], fr: [0.12, j.up, 0], hl: [0.15, -0.14 - 0.12 * c, 0.24 - 0.08 * c], hr: [0.15, -0.14 + 0.12 * c, 0.24 + 0.08 * c] }; },
  leap: (b) => { const j = jump(b, 2, 0.32, 0.12), u = swung(b, 2), hand = toward(u, [0.24, -0.26, 0.06], [0.16, 0.62, 0.08]); hand[2] += 0.22 * Math.sin(Math.PI * u); return { y: j.y, lean: 0.20 * (1 - u), nod: 0.10 - 0.35 * u, fl: [0.12 + 0.03 * j.fly, j.up, -0.10 * j.fly], fr: [0.12 + 0.03 * j.fly, j.up, -0.10 * j.fly], hl: hand, hr: hand }; },
  star: (b) => { const j = jump(b, 2, 0.34, 0.10), o = j.fly, u = swung(b, 2); return { y: j.y, lean: 0.16 * (1 - u), nod: -0.2 * o, fl: [0.12 + 0.34 * o, j.up, 0], fr: [0.12 + 0.34 * o, j.up, 0], hl: toward(u, [0.18, -0.38, 0.10], [0.44, 0.42, 0]), hr: toward(u, [0.18, -0.38, 0.10], [0.44, 0.42, 0]) }; },
  spin: (b) => { const round = (at) => TAU * ease(clamp((at - 0.2) / 4)), t = tread(b, 0.12, round), out = ease(b * 1.2) * ease((4.6 - b) * 1.2), c = land(b) * ease((b - 4) * 2) * ease((8 - b) * 2); return { ...t, nod: -0.15 * c, hl: toward(out, [0.20 - 0.17 * c, 0.30, 0.24], [0.44, 0.04, 0.06]), hr: toward(out, [0.20 - 0.17 * c, 0.30, 0.24], [0.44, 0.04, 0.06]) }; },
  windmill: (b) => { const t = Math.PI * b; return { x: 0.08 * wave(b, 4), y: -0.10 + lift(b, 0.06), twist: 0.4 * Math.sin(t), fl: [0.20, 0, 0], fr: [0.20, 0, 0], hl: [0.22, 0.46 * Math.cos(t), 0.40 * Math.sin(t)], hr: [0.22, -0.46 * Math.cos(t), -0.40 * Math.sin(t)] }; },
  kicks: (b) => { const s = wave(b, 2), l = Math.max(s, 0), r = Math.max(-s, 0), o = half(wave(b, 8)); return { x: 0.12 * s, twist: -0.18 * s, y: -0.40 + lift(b, 0.10), lean: 0.05, fl: [0.12 + 0.06 * l, 0.30 * l, 0.66 * l], fr: [0.12 + 0.06 * r, 0.30 * r, 0.66 * r], hl: [0.10 + 0.40 * o, -0.08 + 0.16 * o + 0.14 * r, 0.30 - 0.14 * o], hr: [0.10 + 0.40 * o, -0.08 + 0.16 * o + 0.14 * l, 0.30 - 0.14 * o] }; },
  headbang: (b) => { const s = Math.cos(TAU * b); return { y: -0.09 + sink(b, 0.05), z: -0.04 * s, lean: 0.28 + 0.15 * s, nod: 0.10 + 0.55 * s, fl: [0.26, 0, 0.14], fr: [0.26, 0, -0.14], hl: [0.36, 0.06, 0.30], hr: [0.04, -0.34 + 0.10 * wave(b, 0.5), 0.24] }; },
  horns: (b) => { const s = land(b); return { y: -0.05 + lift(b, 0.08), lean: 0.10 * s, nod: 0.4 * s, fl: [0.18, 0, 0.05], fr: [0.18, 0, -0.05], hl: [0.18, -0.02, 0.28], hr: [0.16, 0.60 - 0.14 * s, 0.10 + 0.08 * s] }; },
  running: (b) => { const s = wave(b, 1), l = Math.max(s, 0), r = Math.max(-s, 0), c = wave(b, 1, 0.25); return { x: 0.03 * s, y: -0.06 + lift(b, 0.06, 0.5), lean: 0.08, twist: 0.25 * c, fl: [0.10, 0.46 * l, 0.30 * l], fr: [0.10, 0.46 * r, 0.30 * r], hl: [0.24, 0.52 + 0.08 * c, 0.10], hr: [0.24, 0.52 - 0.08 * c, 0.10] }; },
  charge: (b) => { const s = wave(b, 1, 0.25), k = wave(b, 4); return { y: -0.17 + sink(b, 0.08), lean: 0.16 - 0.05 * s, nod: -0.35, x: 0.06 * k, twist: 0.12 * wave(b, 2, 0.25), fl: [0.20, 0, 0.05], fr: [0.20, 0, -0.05], hl: [0.20, 0.36 + 0.13 * s, 0.24 - 0.06 * s], hr: [0.20, 0.36 + 0.13 * s, 0.24 - 0.06 * s] }; },
  // more of what people do at a festival
  clap: (b) => { const c = land(b), h = [mix(0.18, -0.165, c), 0.50 + 0.04 * c, 0.14]; return { x: 0.06 * wave(b, 4), y: -0.02 + sink(b, 0.06), nod: -0.15, hl: h, hr: h }; },
  fist: (b) => { const c = land(b); return { y: -0.06 + lift(b, 0.09), lean: 0.10 * c, twist: 0.2, nod: -0.1, fl: [0.15, 0, 0.10], fr: [0.15, 0, -0.06], hl: [0.12, -0.24, 0.26], hr: toward(c, [0.18, 0.24, 0.20], [0.10, 0.64, 0.14]) }; },
  point: (b) => { const s = half(flip(b, 4)), c = 0.7 + 0.3 * land(b), out = [0.02, 0.10 + 0.24 * c, 0.46 * c], in_ = [0.12, -0.26, 0.22]; return { x: 0.08 * wave(b, 4), y: -0.02 + sink(b, 0.05), lean: 0.08, twist: 0.3 - 0.6 * s, hl: toward(s, in_, out), hr: toward(s, out, in_) }; },
  hype: (b) => { const u = half(wave(b, 1, 0.25)), h = [0.24, -0.10 + 0.42 * u, 0.30]; return { y: -0.10 + lift(b, 0.10), lean: 0.12, nod: -0.2, twist: 0.4 * wave(b, 8), fl: [0.2, 0, 0.06], fr: [0.2, 0, -0.06], hl: h, hr: h }; },
  tipsy: (b) => ({ x: 0.10 * wave(b, 8), y: -0.02 + sink(b, 0.045), z: 0.08 * wave(b, 4, 0.2), side: 0.20 * wave(b, 8, 0.08), lean: 0.08 * wave(b, 4), nod: 0.2 * wave(b, 8, 0.3), twist: 0.3 * wave(b, 8, 0.4), fl: [0.16, 0, 0.05], fr: [0.16, 0, -0.05], hl: [0.26, -0.30 + 0.08 * wave(b, 4), 0.10], hr: [0.18, 0.36 + 0.10 * wave(b, 8, 0.2), 0.20] }),
  walk: (b) => { const [lu, lz] = stride(b / 2, GAITS.walk.long, 0.09, GAITS.walk.stands), [ru, rz] = stride(b / 2 + 0.5, GAITS.walk.long, 0.09, GAITS.walk.stands), c = wave(b, 2, 0.20), s = wave(b, 2, -0.05); return { x: -0.035 * s, y: -0.05 + 0.015 * wave(b, 1, -0.35), lean: 0.06, twist: 0.16 * c, nod: 0, fl: [0.09, lu, lz], fr: [0.09, ru, rz], hl: [0.05, -0.47, 0.05 - 0.17 * c], hr: [0.05, -0.47, 0.05 + 0.17 * c] }; },
  twist: (b) => { const s = wave(b, 1, 0.25), low = half(wave(b, 8)); return { y: -0.06 - 0.24 * low, turn: 0.30 * s, twist: -0.65 * s, lean: 0.12 * low, fl: [0.14, 0, 0.04], fr: [0.14, 0, -0.04], hl: [0.10, -0.22, 0.24 + 0.14 * s], hr: [0.10, -0.22, 0.24 - 0.14 * s] }; },
  charleston: (b) => { const s = wave(b, 4), l = Math.max(s, 0), r = Math.max(-s, 0); return { x: 0.05 * s, y: -0.06 + lift(b, 0.05), z: -0.06 * s, lean: -0.10 * s, twist: 0.25 * s, fl: [0.10, 0.18 * l, 0.48 * l], fr: [0.10, 0.16 * r, -0.44 * r], hl: [0.14, -0.14, 0.22 - 0.20 * s], hr: [0.14, -0.14, 0.22 + 0.20 * s] }; },
  grapevine: (b) => { const path = (at) => 0.34 * wave(at, 8), c = wave(b, 2), k = pulse(b, 4, 2.5), h = toward(k, [0.24, -0.20, 0.18], [-0.165, 0.10, 0.34]); return { x: path(b) + 0.07 * c, y: -0.06 + sink(b, 0.04), side: -0.06 * wave(b, 8), twist: 0.2 * c, fl: along(b, -1, path, 2, 1, 0.08, -0.07), fr: along(b, 1, path, 2, 0, 0.08, 0.07), hl: h, hr: h }; },
  sprinkler: (b) => { const a = ((b % 8) + 8) % 8, f = a < 6 ? (Math.floor(a) + arrive(a, 0.45)) / 6 : 1 - ease((a - 6) / 2); return { y: -0.02 + sink(b, 0.05), twist: -0.7 + 1.4 * f, fl: [0.18, 0, 0], fr: [0.18, 0, 0], hl: [-0.08, 0.20, -0.02], hr: [0.10, 0.03, 0.50] }; },
  shimmy: (b) => ({ y: -0.09 - 0.05 * wave(b, 4) + sink(b, 0.04), lean: 0.16 * wave(b, 4, 0.25), twist: 0.30 * wave(b, 0.5), nod: -0.1, fl: [0.16, 0, 0.06], fr: [0.16, 0, -0.06], hl: [0.30, -0.24, 0.16], hr: [0.30, -0.24, 0.16] }),
  heeltoe: (b) => { const s = wave(b, 2), k = wave(b, 1, 0.25); return { x: 0.09 * s, y: -0.05 + lift(b, 0.04), twist: 0.2 * s, fl: [0.12 + 0.06 * Math.max(s, 0), 0.09 * Math.max(s, 0), 0.24 * Math.max(s, 0)], fr: [0.12 + 0.06 * Math.max(-s, 0), 0.09 * Math.max(-s, 0), 0.24 * Math.max(-s, 0)], hl: [0.20, -0.14 + 0.08 * k, 0.20 - 0.10 * s], hr: [0.20, -0.14 - 0.08 * k, 0.20 + 0.10 * s] }; },
  jack: (b) => { const s = wave(b, 1, 0.14), c = wave(b, 1, 0.25); return { z: -0.07 * s, y: -0.15 + lift(b, 0.10), lean: 0.10 + 0.24 * s, nod: -0.25 * c, fl: [0.16, 0, 0.10], fr: [0.16, 0, -0.10], hl: [0.10, -0.06 + 0.06 * c, 0.34 - 0.06 * c], hr: [0.10, -0.06 + 0.06 * c, 0.34 - 0.06 * c] }; },
  vogue: (b) => { const at = Math.floor(b), f = arrive(b, 0.35), k = (i) => ((i % 8) + 8) % 8, L = [[-0.08, 0.34, 0.08], [0.48, 0.10, 0.06], [-0.10, 0.10, 0.22], [0.10, 0.58, 0], [-0.08, 0.34, 0.08], [0.26, -0.40, 0], [0.42, 0.34, 0.06], [-0.05, 0.02, 0.30]], past = (g, p, q) => toward(g, p, q).map((v, i) => v + (i === 2 ? 0.16 * Math.sin(Math.PI * g) : 0)), S = [0.16, -0.12, 0.1, -0.16, 0.16, 0.05, -0.16, 0.08]; return { side: mix(S[k(at)], S[k(at + 1)], f), y: -0.02 + sink(b, 0.04), twist: 0.4 * mix(S[k(at + 1)], S[k(at + 2)], f), nod: -0.15, fl: [0.13, 0, 0.14], fr: [0.13, 0, 0], hl: past(f, L[k(at)], L[k(at + 1)]), hr: past(f, L[k(at + 3)], L[k(at + 4)]) }; },
  glide: (b) => { const s = wave(b, 2), c = wave(b, 2, 0.25), z = 0.30 * wave(b, 8); return { z, y: -0.05, lean: 0.10, twist: 0.12 * s, nod: 0.15, fl: [0.09, 0.05 * Math.max(s, 0), z + 0.18 * c], fr: [0.09, 0.05 * Math.max(-s, 0), z - 0.18 * c], hl: [0.10, -0.40, 0.12 - 0.14 * c], hr: [0.10, -0.40, 0.12 + 0.14 * c] }; },
  bounce: (b) => { const c = land(b), s = wave(b, 4); return { x: 0.10 * s, y: -0.08 + sink(b, 0.10), side: 0.12 * s, lean: 0.14, nod: 0.25 * c, fl: [0.18, 0, 0.08], fr: [0.18, 0, -0.04], hl: [0.16, -0.34, 0.18], hr: [0.20 + 0.06 * s, 0.22 - 0.20 * c, 0.34] }; },
  skank: (b) => { const s = wave(b, 2), l = Math.max(s, 0), r = Math.max(-s, 0); return { x: 0.09 * s, y: -0.04 + lift(b, 0.08), lean: 0.20, twist: 0.5 * s, elbows: 1, fl: [0.12, 0.30 * l, 0.34 * l], fr: [0.12, 0.30 * r, 0.34 * r], hl: [0.10 - 0.14 * s, -0.04 + 0.12 * s, 0.30], hr: [0.10 + 0.14 * s, -0.04 - 0.12 * s, 0.30] }; },
  hakken: (b) => { const s = wave(b, 2), l = Math.max(s, 0), r = Math.max(-s, 0); return { x: 0.08 * s, y: -0.08 + lift(b, 0.08), lean: -0.04, twist: -0.45 * s, fl: [0.10, 0.20 * l, 0.50 * l], fr: [0.10, 0.20 * r, 0.50 * r], hl: [0.02, -0.12 - 0.16 * s, 0.32 + 0.08 * s], hr: [0.02, -0.12 + 0.16 * s, 0.32 - 0.08 * s] }; },
  jumpstyle: (b) => { const j = jump(b, 1, 0.08), k = pulse(b, 4, 0) - pulse(b, 4, 1) - pulse(b, 4, 2) + pulse(b, 4, 3), leg = (at) => [0.10, j.up + 0.14 * pulse(b, 4, at) + 0.24 * pulse(b, 4, at + 1), 0.56 * pulse(b, 4, at) - 0.42 * pulse(b, 4, at + 1)]; return { x: 0.07 * wave(b, 4), y: j.y, lean: 0.06 - 0.12 * pulse(b, 2, 0), twist: 0.3 * k, fl: leg(0), fr: leg(2), hl: [0.20, -0.22, 0.14 - 0.22 * k], hr: [0.20, -0.22, 0.14 + 0.22 * k] }; },
  whip: (b) => { const s = wave(b, 2), c = wave(b, 2, 0.25); return { y: -0.22, lean: 0.55 + 0.30 * c, side: 0.35 * s, nod: 0.6 * c, fl: [0.28, 0, 0.06], fr: [0.28, 0, 0.06], hl: [0.06, -0.44, 0.24], hr: [0.06, -0.44, 0.24] }; },
  airguitar: (b) => { const c = land(b); return { y: -0.16 - 0.04 * c, lean: -0.22 + 0.10 * wave(b, 4), side: 0.12 * wave(b, 8), twist: -0.35, nod: 0.5 * c, fl: [0.30, 0, 0.16], fr: [0.28, 0, -0.10], hl: [0.32 + 0.09 * wave(b, 4), 0.02 + 0.07 * wave(b, 4), 0.30], hr: [-0.02 + 0.05 * wave(b, 1), -0.30 - 0.16 * wave(b, 1), 0.25] }; },
  airdrums: (b) => { const s = half(wave(b, 1, 0.25)); return { x: -0.12, z: 0.05, y: -0.14, lean: 0.12, nod: 0.45 * land(b), twist: 0.2 * wave(b, 4), fl: [0.20, 0, 0.14], fr: [0.20, 0.05 * hop(b), 0.14], hl: [0.12, -0.20 + 0.34 * s, 0.34 - 0.10 * s], hr: [0.12, -0.20 + 0.34 * (1 - s), 0.34 - 0.10 * (1 - s)] }; },
  flip: (b) => {  // (backwards about the hips in the time gravity leaves, landing before the fourth beat)
    const air = 0.66, t = (b - 3.7) * took + air, off = (GRAVITY * air) / 2, near = (at, w) => Math.exp(-(((t - at) / w) ** 2)), set = 0.5;  // (t: since they left the floor)
    if (t > 0 && t < air) {
      const f = t / air, tuck = Math.sin(Math.PI * f) ** 1.2, a = -TAU * mix(f, ease(f), 0.8), y = TOES + off * t - (GRAVITY * t * t) / 2, L = mix(0.846, 0.52, tuck), foot = [0.11, 0.825 + y - L * Math.cos(a), -L * Math.sin(a)], hand = toward(tuck, [0.10, 0.56, 0.10], [0.08, -0.30, 0.34]);
      return { y, lean: a, loose: true, nod: 0, side: 0, fl: foot, fr: foot, hl: hand, hr: hand };
    }
    // down and arms up before it, deep landing after. Speed matches the jump at both ends
    const c = t <= 0 ? clamp(-t / set) : clamp((t - air) / set), deep = off * set * c * (1 - c) ** 2, up = t <= 0 ? near(0, 0.16) : near(air, 0.16), back = t <= 0 ? near(-0.36, 0.13) : 0, hand = toward(up, toward(back, [0.18, -0.40, 0.12], [0.16, -0.40, -0.22]), [0.10, 0.56, 0.10]);
    return { y: mix(TOES, -0.02, ease(c)) - deep + sink(b, 0.05) * ease(2 * c - 1), lean: 1.4 * deep, side: 0, nod: 0, fl: [0.11, 0, 0], fr: [0.11, 0, 0], hl: hand, hr: hand };
  },
  headspin: (b) => { const a = TAU * b / 4, w = 0.10 * wave(b, 2); return { loose: true, y: 0.0, turn: a, lean: Math.PI, fl: [0.42 + w, 1.28, 0.22], fr: [0.42 - w, 1.28, -0.22], hlAt: [-0.34, 0.05, 0.16], hrAt: [0.34, 0.05, 0.16] }; },
  crouch: (b) => ({ x: 0.03 * wave(b, 4), y: -0.47 + sink(b, 0.05), lean: 0.42, nod: -0.55 + 0.2 * land(b), twist: 0.22 * wave(b, 4), fl: [0.15, 0, 0.12], fr: [0.15, 0.06, -0.16], hl: [0.08, -0.30 + 0.05 * wave(b, 1, 0.25), 0.28], hr: [0.08, -0.40 + 0.14 * wave(b, 1, 0.25), 0.30] }),
  goa: (b) => { const s = wave(b, 2); return { ...tread(b, 0.24), lean: 0.30, nod: 0.25, twist: 0.24 * s, hl: [0.08, -0.28 - 0.12 * s, 0.24 + 0.12 * s], hr: [0.08, -0.28 + 0.12 * s, 0.24 - 0.12 * s] }; },
  goahands: (b) => ({ ...tread(b, 0.14), lean: 0.14, nod: 0.15, twist: 0.2 * wave(b, 4), hl: [0.02 + 0.16 * wave(b, 4), 0.02 + 0.18 * wave(b, 4, 0.25), 0.36], hr: [0.02 + 0.16 * wave(b, 4, 0.5), 0.02 + 0.18 * wave(b, 4, 0.75), 0.36] }),
  goareach: (b) => { const k = half(flip(b, 8)), up = [0.14 + 0.14 * wave(b, 4), 0.52, 0.18 + 0.10 * wave(b, 4, 0.25)], down = [0.16, -0.14 + 0.06 * wave(b, 2), 0.32]; return { ...tread(b, 0.12), side: 0.18 * (1 - 2 * k), nod: -0.2, hl: toward(k, down, up), hr: toward(k, up, down) }; },
  goasnake: (b) => ({ ...tread(b, 0.08), side: 0.14 * wave(b, 4), twist: 0.3 * wave(b, 8), hl: [0.36, 0.06 + 0.20 * wave(b, 2), 0.10 + 0.08 * wave(b, 2, 0.25)], hr: [0.36, 0.06 + 0.20 * wave(b, 2, 0.5), 0.10 + 0.08 * wave(b, 2, 0.75)] }),
  goaspring: (b) => { const s = wave(b, 1), l = Math.max(s, 0), r = Math.max(-s, 0), c = wave(b, 1, 0.25); return { x: 0.03 * s, y: -0.06 + lift(b, 0.06, 0.5), lean: 0.10, turn: 0.2 * wave(b, 8), fl: [0.12, 0.34 * l, 0.20 * l], fr: [0.12, 0.34 * r, 0.20 * r], hl: [0.12 + 0.05 * c, 0.20, 0.24], hr: [0.12 - 0.05 * c, 0.20, 0.24] }; },
  five: (b) => { const at = (k) => ease(1 - Math.abs(b - k) / 0.75), one = at(1) + at(3), two = at(5) + at(7), down = [0.14, -0.16, 0.22], up = lift(b, 0.05) * two; return { side: 0, x: 0.04 * wave(b, 4), y: sink(b, 0.03) + up, fl: [0.12, 0, 0], fr: [0.12, 0, 0], hl: toward(two, down, [0, 0.20, 0.46]), hr: toward(two, toward(one, down, [-0.185, 0.24, 0.46]), [0, 0.20, 0.46]) }; },
  swing: (b) => { const [lu, lz] = stride(b, GAITS.swing.long, 0.12, GAITS.swing.stands), [ru, rz] = stride(b + 0.5, GAITS.swing.long, 0.12, GAITS.swing.stands); return { x: -0.04 * wave(b, 1, -0.05), y: -0.05 + 0.008 * wave(b, 0.5, -0.1), side: 0.14, lean: 0.06, fl: [0.10, lu, lz], fr: [0.10, ru, rz], hl: [0.28, 0.46 + 0.06 * wave(b, 1, 0.25), 0.04], hr: [0.16, -0.10, 0.16] }; },
  // arm in arm: jumping, swaying or kicking. At the row's end one arm is free (AROUND: over the neighbour's shoulders)
  arms: (b) => { const j = jump(b, 1, 0.08); return { side: 0, y: j.y, nod: -0.15 + 0.16 * land(b), fl: [0.10, j.up, 0], fr: [0.10, j.up, 0], hl: AROUND, hr: AROUND }; },
  armsway: (b) => ({ x: 0.10 * wave(b, 4), y: -0.02 + sink(b, 0.05), side: 0.12 * wave(b, 4), nod: -0.1 + 0.10 * land(b), hl: AROUND, hr: AROUND }),
  armskick: (b) => { const at = ((b % 4) + 4) % 4, up = (from_) => Math.sin(Math.PI * clamp(at - from_)); return { side: 0, y: -0.02 + sink(b, 0.03), nod: -0.08 + 0.08 * land(b), lean: -0.04, fl: [0.10, 0.26 * up(0), 0.40 * up(0)], fr: [0.10, 0.26 * up(2), 0.40 * up(2)], hl: AROUND, hr: AROUND }; },
  armsend: (b) => ({ ...DANCES.arms(b), hr: [0.14, 0.50 + 0.08 * land(b), 0.10] }),
  armswayend: (b) => ({ ...DANCES.armsway(b), hr: [0.20 + 0.12 * wave(b, 4), 0.52, 0.04] }),
  armskickend: (b) => ({ ...DANCES.armskick(b), hr: [0.26, 0.40 + 0.10 * land(b), 0.10] }),
  cheer: (b) => { const h = toward(land(b), [0.12, -0.04, 0.30], [-0.165, 0.02, 0.34]); return { x: 0.05 * wave(b, 4), y: -0.02 + sink(b, 0.06), lean: 0.06, hl: h, hr: h }; },
  ride: (b) => ({ x: 0.03 * wave(b, 4), y: -0.03 + sink(b, 0.03), side: 0.10 * wave(b, 4), nod: -0.2, fl: [0.17, 0.375, 0.36], fr: [0.17, 0.375, 0.36], hl: [0.22 - 0.16 * wave(b, 4), 0.54, 0.06], hr: [0.22 + 0.16 * wave(b, 4), 0.54, 0.06] }),
  bear: (b) => ({ x: 0.05 * wave(b, 4), side: 0, y: -0.03 + sink(b, 0.03), fl: [0.17, 0.02 * Math.max(wave(b, 2), 0), 0.03], fr: [0.17, 0.02 * Math.max(-wave(b, 2), 0), -0.03], hl: [-0.03, -0.20, 0.24], hr: [-0.03, -0.20, 0.24] }),
  surf: (b) => ({ y: 0.02 * wave(b, 2), lean: -1.46, loose: true, nod: 0.3, side: 0.10 * wave(b, 4), fl: [0.18, 0.80 + 0.12 * wave(b, 2), 0.74], fr: [0.18, 0.80 - 0.12 * wave(b, 2), 0.74], hl: [0.42, 0.24, 0.10 + 0.10 * wave(b, 2)], hr: [0.42, 0.24, 0.10 - 0.10 * wave(b, 2)] }),
  carry: (b) => { const h = [0.02, 0.60 + 0.03 * wave(b, 2), 0.06]; return { side: 0, y: -0.02 + sink(b, 0.03), nod: -0.35 + 0.12 * land(b), fl: [0.16, 0, 0.08], fr: [0.16, 0, -0.08], hl: h, hr: h }; },
  mosh: (b) => { const s = wave(b, 1), l = Math.max(s, 0), r = Math.max(-s, 0), c = wave(b, 1, 0.25); return { x: 0.05 * s, y: -0.08 + lift(b, 0.08, 0.5), lean: 0.24, twist: 0.8 * c, nod: 0.3 * land(b), elbows: 1.6, fl: [0.18, 0.24 * l, 0.22 * l], fr: [0.18, 0.24 * r, 0.22 * r], hl: [0.10, 0.02 + 0.14 * c, 0.22], hr: [0.10, 0.02 - 0.14 * c, 0.22] }; },
  slam: (b) => { const j = jump(b, 1, 0.12), k = Math.round(b - 0.5 * ease(j.gone * 9)), way = (k & 1 ? -1 : 1) * (1 - 2 * ease(j.gone)); return { y: j.y, side: 0.22 * tock(b), turn: 0.35 * way, lean: 0.12, elbows: 1.4, fl: [0.14, j.up, -0.04], fr: [0.14, j.up, 0.04], hl: [0.06, 0.10, 0.18], hr: [0.06, 0.10, 0.18] }; },
  shove: (b) => { const c = half(tock(2 * b)) ** 2, h = [0.04, 0.02, 0.18 + 0.34 * c]; return { y: -0.12, z: 0.07 * c, lean: 0.10 + 0.13 * c, fl: [0.14, 0, 0.22], fr: [0.14, 0, -0.24], hl: h, hr: h }; },
  dash: (b) => { const [lu, lz] = stride(b / 2, GAITS.dash.long, 0.26, GAITS.dash.stands), [ru, rz] = stride(b / 2 + 0.5, GAITS.dash.long, 0.26, GAITS.dash.stands), c = wave(b, 2, 0.22); return { y: -0.05 + 0.03 * wave(b, 1, -0.02), lean: 0.24, twist: 0.30 * c, nod: -0.1, fl: [0.09, lu, lz - 0.06], fr: [0.09, ru, rz - 0.06], hl: [0.06, -0.22 - 0.08 * c, 0.14 - 0.24 * c], hr: [0.06, -0.22 + 0.08 * c, 0.14 + 0.24 * c] }; },
  stagger: (b) => { const { long, stands } = GAITS.stagger, [lu, lz] = stride(b / 2, long, 0.16, stands), [ru, rz] = stride(b / 2 + 0.5, long, 0.16, stands), c = wave(b, 2, 0.22); return { x: -0.05 * wave(b, 2, -0.05), y: -0.08 + 0.02 * wave(b, 1, -0.2), lean: 0.20, twist: 0.45 * c, elbows: 1.3, fl: [0.15, lu, lz], fr: [0.15, ru, rz], hl: [0.10, 0.04 + 0.08 * c, 0.24], hr: [0.10, 0.04 - 0.08 * c, 0.24] }; },
  sticktock: (b) => sticks(b, [-0.05 * tock(b), 1.12 + 0.05 * hop(b), 0.42], Math.PI / 2 + 0.75 * tock(b)),
  stickwheel: (b) => { const c = [0.10 * wave(b, 4), 1.18, 0.48], a = -TAU * b, tip = on(c, 0.05, a), out = [-0.56, 1.24 + 0.08 * wave(b, 4), 0.20]; return { ...tread(b, 0.08), twist: 0.15 * wave(b, 4), hlAt: out, hrAt: on([0.24, 1.06, 0.18], 0.05, a), toy: [...bar(c, 0.33, a), [out[0] - 0.10, out[1] + 0.26, out[2] + 0.12], tip] }; },
  stickflat: (b) => { const c = [0.06 * wave(b, 8), 1.34, 0.48], a = TAU * b; return { ...tread(b, 0.05), y: -0.16, hlAt: on([-0.16, 1.10, 0.24], 0.05, a, X, Z), hrAt: on([0.16, 1.10, 0.24], 0.05, a, X, Z), toy: [...bar(c, 0.33, a, X, Z), on(c, 0.04, a, X, Z), on(c, -0.04, a, X, Z)] }; },
  stickthrow: (b) => { const [f, h] = thrown(b), k = Math.min(h, 1), c = [-0.05 * tock(b) * (1 - k), 1.12 + 0.05 * hop(b) + h, 0.44]; return { ...sticks(b, c, Math.PI / 2 + 0.75 * tock(b) + 2 * TAU * f, k), nod: -0.5 * k }; },
  starhigh: (b) => { const c = [0.20 + 0.08 * wave(b, 4), 1.98 + 0.04 * hop(b), 0.14]; return { ...tread(b, 0.12), side: 0.10 * wave(b, 4), nod: -0.35, hlAt: [-0.52, 1.20 + 0.12 * wave(b, 4), 0.18], hrAt: [c[0], c[1] - 0.05, c[2]], toy: [c, [c[0] + 0.03 * wave(b, 2), c[1] + 0.1, c[2] - 0.03 * wave(b, 2, 0.25)], on(c, 0.3, TAU * b, X, Z), c] }; },
  starpass: (b) => { const s = wave(b, 4), c = [0.44 * s, 1.24 + 0.22 * wave(b, 2), 0.44], k = half(1.5 * s / Math.sqrt(0.4 + s * s)); return { ...tread(b, 0.06), twist: 0.4 * s, side: 0.10 * s, hlAt: toward(clamp(1 - k), [-0.50, 1.02, 0.18], c), hrAt: toward(clamp(k), [0.50, 1.02, 0.18], c), toy: [c, [c[0], c[1], c[2] + 0.1], on(c, 0.3, -TAU * b), c] }; },
  starthrow: (b) => { const h = thrown(b)[1], k = Math.min(h, 1), c = [0.10 * wave(b, 4), 1.38 + h, 0.42]; return { ...tread(b, 0.10), nod: -0.6 * k, hlAt: [-0.26, 1.05 + 0.14 * k, 0.32], hrAt: [c[0] + 0.02, 1.33 + 0.10 * k, 0.40], toy: [c, [c[0], c[1] + 0.1, c[2]], on(c, 0.3, TAU * b, X, Z), c] }; },
  starturn: (b) => { const c = [0.66, 1.44 + 0.10 * wave(b, 4), 0.12]; return { ...tread(b, 0.12, (at) => (TAU * at) / 8), side: -0.08, hlAt: [-0.62, 1.42 - 0.10 * wave(b, 4), 0.10], hrAt: c, toy: [c, [c[0] + 0.1, c[1], c[2]], on(c, 0.3, TAU * b, Z, Y), c] }; },
  poiweave: (b) => { const s = 0.26 * wave(b, 2), l = [-0.10 + s, 1.10, 0.30], r = [0.10 + s, 1.17, 0.30]; return { ...tread(b, 0.08), twist: 1.1 * s, hlAt: l, hrAt: r, toy: balls(on(l, 0.5, TAU * b, Z, Y), on(r, 0.5, TAU * b + Math.PI, Z, Y)) }; },
  poibutterfly: (b) => { const l = [-0.07, 1.16, 0.44], r = [0.07, 1.16, 0.48]; return { ...tread(b, 0.06), lean: -0.05, hlAt: l, hrAt: r, toy: balls(on(l, 0.5, TAU * b), on(r, 0.5, Math.PI - TAU * b)) }; },
  poiflower: (b) => { const a = (TAU * b) / 4, l = on([-0.08, 1.34, 0.28], 0.40, a), r = on([0.08, 1.34, 0.28], 0.40, a + Math.PI); return { ...tread(b, 0.10), side: -0.08 * Math.sin(a), hlAt: l, hrAt: r, toy: balls(on(l, 0.48, -3 * a), on(r, 0.48, -3 * a + Math.PI)) }; },
  poihalo: (b) => { const l = [-0.10, 1.84, 0.08], r = [0.10, 1.88, 0.08]; return { ...tread(b, 0.14, (at) => 0.4 * wave(at, 8)), nod: -0.2, hlAt: l, hrAt: r, toy: balls(on(l, 0.52, TAU * b, X, Z), on(r, 0.52, TAU * b + Math.PI, X, Z)) }; },
  wandfloat: (b) => { const s = wave(b, 8), h = [0.10 + 0.24 * s, 1.64 + 0.06 * wave(b, 4), 0.38], c = [0.10 + 0.30 * wave(b, 8, -0.05), 1.22 + 0.06 * wave(b, 4, -0.1), 0.46], a = Math.PI / 2 + 0.7 * wave(b, 8, 0.12); return { ...tread(b, 0.04), side: 0.10 * s, hlAt: [-0.34 + 0.10 * s, 1.30 + 0.12 * wave(b, 8, 0.2), 0.32], hrAt: h, toy: [...bar(c, 0.36, a), on(c, 0.12, a), h] }; },
  wandwheel: (b) => { const a = (TAU * b) / 2, c = [0.06 * wave(b, 4), 1.36, 0.50]; return { ...tread(b, 0.06), nod: -0.1, hlAt: [-0.46, 1.10, 0.20], hrAt: on([0.08, 1.46, 0.40], 0.09, a), toy: [...bar(c, 0.36, a), on(c, 0.10, a), c] }; },
  wandturn: (b) => { const c = [0.16, 1.24 + 0.08 * wave(b, 4), 0.62], a = Math.PI / 2 - 0.5 + 0.25 * wave(b, 4); return { ...tread(b, 0.12, (at) => (-TAU * at) / 8), hlAt: [-0.56, 1.46, 0.02], hrAt: [0.14, 1.60, 0.46], toy: [...bar(c, 0.36, a), on(c, 0.12, a), c] }; },
  staffwheel: (b) => { const c = [0, 1.16, 0.46], a = (TAU * b) / 2; return { ...tread(b, 0.08), twist: 0.2 * Math.cos(a), hlAt: on(c, -0.10, a), hrAt: on(c, 0.10, a), toy: [...bar(c, 0.70, a), c, c] }; },
  staffhalo: (b) => { const c = [0.08, 1.96, 0.06], a = (TAU * b) / 2; return { ...tread(b, 0.12), nod: -0.2, y: -0.10, hlAt: [-0.58, 1.34, 0.10], hrAt: [c[0], c[1] - 0.04, c[2]], toy: [...bar(c, 0.70, a, X, Z), c, c] }; },
  staffeight: (b) => { const s = wave(b, 4), c = [0.40 * s, 1.14, 0.32], a = (-TAU * b) / 2, u = [0.35 * s, 0, 0.94]; return { ...tread(b, 0.10), twist: 0.7 * s, hlAt: on(c, -0.12, a, u, Y), hrAt: on(c, 0.12, a, u, Y), toy: [...bar(c, 0.70, a, u, Y), c, c] }; },
  hoopwaist: (b) => { const a = TAU * b, c = on([0, 1.02, 0], 0.28, a, X, Z); return { x: -0.05 * Math.cos(a), z: -0.05 * Math.sin(a), y: -0.03, fl: [0.14, 0, 0.08], fr: [0.14, 0, -0.08], hl: [0.24, 0.42 + 0.08 * wave(b, 4), 0.06], hr: [0.24, 0.42 - 0.08 * wave(b, 4), 0.06], toy: [c, [c[0] + 0.02 * Math.cos(a), c[1] + 0.1, c[2] + 0.02 * Math.sin(a)], on(c, 0.4, 0, X, Z), c] }; },
  hooparm: (b) => { const h = [0.50, 1.46 + 0.05 * wave(b, 4), 0.26], a = -TAU * b, c = on(h, 0.42, a); return { ...tread(b, 0.10), side: -0.06, hlAt: [-0.56, 1.26, 0.12], hrAt: h, toy: [c, [c[0], c[1], c[2] + 0.1], on(c, 0.4, 0), c] }; },
  hoophigh: (b) => { const h = [0.10, 1.90, 0.08], a = TAU * b, c = on(h, 0.42, a, X, Z); return { ...tread(b, 0.14, (at) => 0.5 * wave(at, 8)), nod: -0.25, hlAt: [-0.54, 1.22, 0.14], hrAt: h, toy: [c, [c[0], c[1] + 0.1, c[2]], on(c, 0.4, 0, X, Z), c] }; },
  sign: (b) => { const h = [-0.13, 0.56 + 0.05 * half(wave(b, 2)), 0.12]; return { x: 0.09 * wave(b, 4), y: -0.02 + sink(b, 0.06), side: 0.10 * wave(b, 4), nod: -0.15 + 0.12 * land(b), hl: h, hr: h }; },
  sit: (b) => ({ y: 0.03 * wave(b, 2), loose: true, lean: -0.10, side: 0.14 * wave(b, 4), twist: 0.35 * wave(b, 8), fl: [0.17, 0.74, 0.62], fr: [0.17, 0.74, 0.62], hl: [0.30 - 0.12 * wave(b, 4), 0.50, 0.06], hr: [0.24 + 0.14 * wave(b, 4), 0.52, 0.08] }),
  mix: (b) => ({ x: 0.05 * wave(b, 4), y: -0.02 + sink(b, 0.04), lean: 0.16, twist: 0.15 * wave(b, 8), nod: 0.3 * land(b), hl: [0.16 + 0.06 * wave(b, 8), -0.20, 0.36], hr: b % 8 < 5 ? [0.16, -0.20, 0.36] : toward(ease((b % 8) - 5) * ease(8 - (b % 8)), [0.16, -0.20, 0.36], [0.22, 0.58 + 0.05 * land(b), 0.05]) }),
};
// where a dance says nothing of neck and back: a nod and a knee bend on the beat, a sway over the bar
for (const name in DANCES) { const own = DANCES[name]; DANCES[name] = (b) => ({ nod: 0.14 * land(b), side: 0.05 * wave(b, 4), y: -0.02 + sink(b, 0.05), ...own(b) }); }
// who dances what: quiet, groove, peak. During a build all charge up, then leap
const STEPS = {
  low: ["sway", "float", "wave", "touch", "tipsy", "sway"], mid: ["touch", "roll", "disco", "shuffle", "slide", "wave", "robot", "floss", "point", "grapevine", "jack", "heeltoe", "shimmy", "bounce", "glide", "clap"],
  high: ["pump", "pogo", "hopper", "leap", "shuffle", "running", "star", "spin", "windmill", "slide", "kicks", "disco", "fist", "clap", "hype", "skank", "jumpstyle", "point"],
  hard: ["pogo", "stomp", "hakken", "hakken", "running", "pump", "kicks", "headbang", "shuffle", "star", "jumpstyle", "fist", "skank"], rock: ["headbang", "horns", "pogo", "leap", "windmill", "pump", "airguitar", "airdrums", "whip", "fist", "clap"], bass: ["hopper", "pogo", "leap", "headbang", "stomp", "pump", "windmill", "star", "skank", "bounce", "bounce", "fist", "whip"],
  techno: ["hopper", "shuffle", "roll", "slide", "running", "robot", "stomp", "jack", "heeltoe", "point", "goaspring", "fist"], psy: ["goa", "goa", "goahands", "goahands", "goareach", "goasnake", "goaspring", "shuffle", "roll", "leap"], rave: ["pogo", "pogo", "leap", "pump", "shuffle", "running", "clap", "fist", "hype", "star", "jumpstyle", "slide", "windmill", "spin"],
  dance: ["disco", "twist", "charleston", "grapevine", "clap", "sprinkler", "heeltoe", "floss", "shimmy", "vogue", "jack", "star", "spin", "pogo", "hopper", "running", "point", "glide", "hype"],
  build: ["charge", "charge", "wave", "horns", "clap", "hype"], crouch: ["crouch"], drop: ["pogo", "pogo", "pogo", "pump", "pump", "leap", "star", "fist"],
  wild: ["flip", "whip", "windmill", "leap", "star", "hakken", "jumpstyle", "headbang", "kicks", "fist", "pump", "stomp", "skank", "spin"], solo: ["headspin", "flip", "spin", "robot", "vogue", "windmill", "kicks", "charleston", "glide", "whip"], crew: ["shuffle", "running", "charleston", "jumpstyle", "slide", "twist", "windmill", "grapevine", "kicks", "floss", "hakken", "skank"],
  held: ["sign", "sit"], pit: ["mosh", "mosh", "slam", "mosh", "windmill", "slam"], rim: ["shove", "shove", "fist", "hype", "cheer", "pump", "pogo"],
};
// goa toys: how many have which
const TOYS = { stick: [0.26, ["sticktock", "sticktock", "stickwheel", "stickflat", "stickthrow"]], star: [0.24, ["starhigh", "starpass", "starthrow", "starturn"]], poi: [0.18, ["poiweave", "poiweave", "poibutterfly", "poiflower", "poihalo"]], wand: [0.12, ["wandfloat", "wandwheel", "wandturn"]], staff: [0.10, ["staffwheel", "staffhalo", "staffeight"]], hoop: [0.10, ["hoopwaist", "hoopwaist", "hooparm", "hoophigh"]] };
// a dance at a beat as JOINTS points: hips, chest, head, each side's shoulder, elbow, hand, then hip, knee, ankle, then
// toes and a toy's four points (the right hand without one). Faces +z
export function posed(at) {
  const { x = 0, y = 0, z = 0, turn = 0, twist = 0, lean = 0, side = 0, nod = 0, fl = [0.12, 0, 0], fr = [0.12, 0, 0], hl, hr, hlAt, hrAt, elbows = 0, loose = false, toy, roll = 0, yaw = 0, tilt = 0, heels = [0, 0] } = at, out = [];
  const add = (p, q, k = 1) => p.map((v, i) => v + k * q[i]), from = (p, q) => p.map((v, i) => v - q[i]), size = (p) => Math.hypot(...p), one = (p) => { const l = size(p) || 1; return p.map((v) => v / l); };
  const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]], inner = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2];
  const facing = (a) => [[Math.cos(a), 0, -Math.sin(a)], [Math.sin(a), 0, Math.cos(a)]];
  const [right0, ahead0] = facing(turn), [right1, ahead1] = facing(turn + twist), pelvis = one(add(facing(turn + yaw)[0], [0, 1, 0], Math.tan(roll)));
  const local = (o, u, f, p) => [0, 1, 2].map((i) => o[i] + u[i] * p[0] + f[i] * p[2] + (i === 1 ? p[1] : 0));
  const hips = local([0, 0.90 + (loose ? 0 : 0.03 * ease((TOES - y) / TOES)), 0], right0, ahead0, [x, y, z]), up = one(local([0, 0, 0], right0, ahead0, [Math.sin(side), Math.cos(side) * Math.cos(lean), Math.sin(lean)]));
  const chest = add(hips, up, 0.50), flat_ = one(from(right1, up.map((v) => v * inner(right1, up)))), front = cross(flat_, up), flatter = one(add(flat_, up, Math.tan(tilt)));
  const head = add(chest, one(add(loose ? up : one(add(up, [0, 1, 0], 0.6)), front, Math.sin(nod))), 0.215);
  // a limb of two bones from p towards q, joint bent towards `to`, ending where it can reach
  const limb = (p, q, one_, two, to) => {
    const d = from(q, p), far = clamp(size(d), Math.abs(one_ - two) + 0.02, one_ + two - 0.004), dir = one(d), along = (one_ * one_ - two * two + far * far) / (2 * far), off = Math.sqrt(Math.max(one_ * one_ - along * along, 0));
    const bend = one(from(to, dir.map((v) => v * inner(to, dir))));
    return [add(add(p, dir, along), bend, off), add(p, dir, far)];
  };
  out.push(hips, chest, head);
  const stands = (p) => local([0, 0, 0], right0, ahead0, p);
  for (const [s, hand_, held] of [[-1, hl, hlAt], [1, hr, hrAt]]) {
    const hand = hand_ || [0, held[1] - chest[1], 0];
    const shoulder = add(add(add(chest, flatter, 0.185 * s), up, 0.055 * ease((hand[1] + 0.05) / 0.55) - 0.035), front, 0.04 * clamp(hand[2] / 0.4, -1, 1)), to = held ? stands(held) : add(add(add(chest, flatter, (0.185 + hand[0]) * s), up, hand[1] - 0.045), front, hand[2]);
    const high = ease((hand[1] - 0.15) * 5), elbow = add(add(flatter.map((v) => v * s * (mix(held ? 0.7 : 0.3, 0.8, high) + elbows)), up, mix(-0.8, 0.1, high) + 0.6 * Math.min(elbows, 1)), front, mix(-0.5, 0.25, high));
    out.push(shoulder, ...limb(shoulder, to, 0.285, 0.265, elbow));
  }
  const toes = [];
  for (const [s, foot, heel] of [[-1, fl, heels[0]], [1, fr, heels[1]]]) {
    // it points down in the air, and the heel leaves the floor if the hips are too high for the leg
    const hip = add(hips, pelvis, 0.095 * s), to = local([0, 0.075, 0], right0, ahead0, [foot[0] * s, foot[1], foot[2]]), [side_, front_] = loose ? [right0, cross(right0, up)] : facing(turn + (foot[3] || 0)), down = loose ? up : [0, 1, 0], way = one(add(front_, side_, 0.22 * s));
    const least = Math.atan(0.244 + 0.586 * clamp(foot[1] * 2.2)), toe = (a) => way.map((v, i) => 0.17 * (v * Math.cos(a) - down[i] * Math.sin(a))), ball = add(to, toe(least)), far = from(ball, hip);
    const flat = far[0] * way[0] + far[2] * way[2], need = (inner(far, far) + 0.17 ** 2 - LEG ** 2) / 0.34, most_ = Math.hypot(flat, far[1]), tip = loose ? least : clamp(Math.atan2(-far[1], flat) - Math.acos(clamp(need / most_, -1, 1)), least + heel, Math.max(least + heel, 1.2));
    const [knee, ankle] = limb(hip, from(ball, toe(tip)), 0.43, 0.425, add(loose ? front_ : ahead0, right0, (0.28 - 0.7 * heel) * s));
    out.push(hip, knee, ankle);
    toes.push(add(ankle, toe(tip)));
  }
  return [...out, ...toes, ...(toy ? toy.map(stands) : [0, 0, 0, 0].map(() => out[8]))];
}
// life beyond the dance: weight from foot to foot with the hip up over the carrying one, chest following late,
// shoulders against hips, back giving on landing. Those holding others keep the chest still
const carried = (at, step, push, free) => {
  const n = at.length, of = (list, f) => { const k = Math.floor(f), a = list[((k % n) + n) % n]; return mix(a, list[(((k + 1) % n) + n) % n], f - k); }, foot = (p, side) => p[side] || [0.12, 0, 0];
  const soft = (list, time) => { const r = Math.ceil((2 * time) / step), w = Array.from({ length: 2 * r + 1 }, (_, i) => Math.exp(-0.5 * (((i - r) * step) / time) ** 2)), sum = w.reduce((a, b) => a + b); return list.map((_, f) => w.reduce((all, v, i) => all + v * of(list, f + i - r), 0) / sum); };
  const x = at.map((p) => p.x || 0), z = at.map((p) => p.z || 0), twist = at.map((p) => p.twist || 0), late = 0.09 / step;
  const load = soft(at.map((p, f) => { const [lx, lu] = foot(p, "fl"), [rx, ru] = foot(p, "fr"), over = clamp((x[f] + lx) / Math.max(lx + rx, 0.1)), up = clamp((lu - ru) / 0.05, -1, 1); return (2 * mix(over, up > 0 ? 1 : 0, Math.abs(up)) - 1) * (1 - ease(Math.min(lu, ru) / 0.05)); }), 0.05), give = soft(push, 0.04);
  at.forEach((p, f) => {
    if (p.loose) return;
    const s = load[f], [, lu, lz = 0] = foot(p, "fl"), [, ru, rz = 0] = foot(p, "fr"), heel = (v, up) => 0.7 * ease((v - 0.15) / 0.65) * (1 - ease(up / 0.06));
    Object.assign(p, { roll: 0.20 * s, yaw: clamp(-0.55 * (rz - lz) - 0.25 * twist[f], -0.4, 0.4), heels: [heel(s, lu), heel(-s, ru)] });
    if (!free) return;
    Object.assign(p, { tilt: -0.12 * s, side: p.side + clamp(1.5 * (of(x, f - late) - x[f]), -0.2, 0.2), lean: (p.lean || 0) + clamp(1.2 * (of(z, f - late) - z[f]), -0.15, 0.15) + 0.006 * give[f], twist: of(twist, f - 0.5 * late) });
  });
};
const LEG = 0.846;  // (as long as it gets without locking the knee)
const HANDS = { sign: 0, sit: 0, clap: 34, cheer: 34, robot: 40, vogue: 36, five: 0, swing: 0, arms: 0, armsway: 0, armskick: 0, armsend: 0, armswayend: 0, armskickend: 0, bear: 0, ride: 0, carry: 0, surf: 0, flip: 0, headspin: 0, spin: 26 };
const AROUND = [0.46, 0.05, -0.08];
export const bake = (name, beat) => {
  took = beat;
  const at = Array.from({ length: FRAMES }, (_, f) => DANCES[name]((f / FRAMES) * COUNT)), step = (COUNT * beat) / FRAMES, stiff = HANDS[name] ?? 18;
  const of = (k) => at[((k % FRAMES) + FRAMES) % FRAMES], push = at.map((_, f) => clamp((of(f + 1).y - 2 * of(f).y + of(f - 1).y) / step ** 2, -GRAVITY, 24));
  const swing = (want, set, w, weight) => {
    const damp = 0.6, ahead = (2 * damp) / w / step, n = Math.ceil(w * step * 4), dt = step / n, list = new Float32Array(FRAMES);
    let x = want(at[0]), v = 0;
    for (let f = -Math.min(FRAMES, Math.ceil(5 / (damp * w * step))); f < FRAMES; f++) {
      if (f >= 0) list[f] = x;
      for (let i = 0; i < n; i++) { const u = f + i / n + ahead, k = Math.floor(u), to = mix(want(of(k)), want(of(k + 1)), u - k); v += (w * w * (to - x) - 2 * damp * w * v - weight * push[((f % FRAMES) + FRAMES) % FRAMES]) * dt; x += v * dt; }
    }
    at.forEach((p, f) => set(p, list[f]));
  };
  if (stiff) {
    for (const p of at) for (const hand of ["hl", "hr"]) if (p[hand]) p[hand] = [...p[hand]];  // (some dances give both the same)
    for (const hand of ["hl", "hr"]) if (at[0][hand]) for (const i of [0, 1, 2]) swing((p) => p[hand][i], (p, v) => { p[hand][i] = v; }, stiff, i === 1 ? 0.9 : 0);
    swing((p) => p.nod, (p, v) => { p.nod = v; }, 20, -1.2);
  }
  carried(at, step, push, stiff > 0);
  const poses = at.map(posed);
  return [...poses, poses[0]];
};
const NEEDS = { running: 0.56, goaspring: 0.50, floss: 0.42, swing: 0.42, mosh: 0.44, headbang: 0.40, kicks: 0.42, twist: 0.42, shimmy: 0.42, jack: 0.38, pogo: 0.33, hopper: 0.33, pump: 0.34, arms: 0.33, slam: 0.34, shuffle: 0.33, hakken: 0.29, stomp: 0.36, skank: 0.32, heeltoe: 0.32, jumpstyle: 0.33, goa: 0.32, goahands: 0.32, goareach: 0.32, goasnake: 0.32, leap: 0.32, star: 0.32, vogue: 0.50, robot: 0.50 };
export const rate = (name, beat, was = 1) => { const least = (NEEDS[name] ?? 0.35) * (was < 1 ? 1.05 : 1); return beat < least ? 0.5 : beat > 1.02 ? 2 : 1; };
const KNOBS = Object.keys(SHOWS.calm).filter((k) => typeof SHOWS.calm[k] === "number");
// how much of each show a song wants (0-1)
export function suits(kinds, m) {
  const of = (name) => kinds[name] || 0, still = clamp(m.relaxed * 1.25 - 0.9 * m.party - 0.4 * m.dance);
  return {
    hard: of("hard"), rave: of("rave") * (1 - 0.4 * of("hard")), techno: of("techno") * (1 - 0.3 * of("rave")), psy: 1.1 * of("psy"),
    dance: 0.12 + 0.8 * Math.max(of("dance"), of("disco"), of("chip")), bass: 0.95 * Math.max(of("bass"), 0.85 * of("hiphop")),
    rock: Math.max(of("rock"), of("metal")), calm: Math.max(still, of("calm") * (1 - m.party)),
  };
}

// where you may float and look: always above the heads. Glides between them in some twelve seconds: the beat moves the
// lights, not your head
const VIEWS = [[0, 8.4, 16, 0, 16.5], [-12, 7, 13, 3, 16.5], [8, 12, 18, 0, 15.5], [9, 5.2, -1, -2, 17], [18, 8.5, 12, -4, 16.5], [-4, 15, 17, 0, 14.5], [-19, 9, 14, 4, 17], [2, 5, 6, 0, 17], [-5, 4.4, -3, 3, 11.5], [8, 5.2, -6, -2, 11]];

// turns in the planes of two of the four axes into `out`
const turned = (out, by) => {
  out.fill(0);
  out[0] = out[5] = out[10] = out[15] = 1;
  const PLANES = turned.planes;
  for (let k = 0; k < 6; k++) {
    const c = Math.cos(by[k]), s = Math.sin(by[k]), i = PLANES[2 * k], j = PLANES[2 * k + 1];
    for (let col = 0; col < 4; col++) { const p = out[4 * col + i], q = out[4 * col + j]; out[4 * col + i] = c * p - s * q; out[4 * col + j] = s * p + c * q; }
  }
};
turned.planes = [0, 3, 1, 2, 1, 3, 2, 3, 0, 2, 0, 1];

const AIM = { fan: 0, cross: 1, rise: 2, meet: 3, wave: 4, roll: 5, crowd: 6, split: 7 };
const GATE = { hold: 0, pump: 1, odds: 2, run: 3, sides: 4, out: 5, chance: 6, breathe: 7 };
// what the operator plays when: calm stretches, a groove, the peak
const CUES = {
  low: { aims: [AIM.rise, AIM.fan, AIM.split, AIM.cross], gates: [GATE.breathe, GATE.breathe, GATE.hold], lasers: [3, 0] },
  mid: { aims: [AIM.fan, AIM.cross, AIM.wave, AIM.rise, AIM.split, AIM.roll], gates: [GATE.pump, GATE.odds, GATE.out, GATE.sides, GATE.run], lasers: [0, 1, 2, 3] },
  high: { aims: [AIM.wave, AIM.roll, AIM.cross, AIM.crowd, AIM.fan, AIM.split], gates: [GATE.pump, GATE.run, GATE.odds, GATE.sides, GATE.out, GATE.chance], lasers: [0, 1, 2, 4, 1] },
};

function festival(kit, LAND, SHADES, GEAR, MADE, SHIPS, HULLS, beside, early, ship, pen) {
  const { gl, heard, now } = kit;
  const grid = (n) => { const list = []; for (let i = 0; i < n; i++) { const a = i / n, b = (i + 1) / n; list.push(a, -1, b, -1, b, 1, a, -1, b, 1, a, 1); } return new Float32Array(list); };
  const slot = {}, frame = new Float32Array(4 * Object.entries(FRAME).reduce((at, [name, n]) => { slot[name] = 4 * at; return at + n; }, 0)), below = new Float32Array(frame.length), blocks = [gl.createBuffer(), gl.createBuffer()];
  for (const block of blocks) { gl.bindBuffer(gl.UNIFORM_BUFFER, block); gl.bufferData(gl.UNIFORM_BUFFER, frame.byteLength, gl.DYNAMIC_DRAW); }
  const UNITS = { u_was: 5, u_smoke: 6, u_sound: 7, u_wave: 8, u_cells: 9, u_air: 10, u_src: 11, u_mirror: 12, u_dance: 13, u_bloom: 14, u_pose: 15, u_fall: 17, u_signs: 29 };
  const program = (vertex, light) => {
    const prog = kit.program(vertex, light), at = gl.getUniformBlockIndex(prog.p, "Frame");
    if (at !== gl.INVALID_INDEX) gl.uniformBlockBinding(prog.p, at, 0);
    gl.useProgram(prog.p);
    for (const [name, unit_] of Object.entries(UNITS)) if (prog.at[name]) gl.uniform1i(prog.at[name], unit_);
    return prog;
  };
  const mesh = (vertex, light, n, fields, data, moving = false) => { const prog = program(vertex, light); return { ...prog, ...laid(prog, n, fields, data, moving) }; };
  const laid = (prog, n, fields, data, moving) => {
    const vao = gl.createVertexArray(), shape = grid(n), size = fields.reduce((sum, [, k]) => sum + k, 0), buffers = [gl.createBuffer(), gl.createBuffer()];
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[0]);
    gl.bufferData(gl.ARRAY_BUFFER, shape, gl.STATIC_DRAW);
    const corner = gl.getAttribLocation(prog.p, "a_corner");
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[1]);
    gl.bufferData(gl.ARRAY_BUFFER, data, moving ? gl.DYNAMIC_DRAW : gl.STATIC_DRAW);
    let offset = 0;
    for (const [name, k] of fields) {
      const loc = gl.getAttribLocation(prog.p, name);
      if (loc >= 0) { gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, k, gl.FLOAT, false, 4 * size, 4 * offset); gl.vertexAttribDivisor(loc, 1); }
      offset += k;
    }
    gl.bindVertexArray(null);
    return { vao, data, buffer: buffers[1], corners: 6 * n, count: data.length / size };
  };
  // the crowd: bodies plainer with the distance (BODIES: sides, whether plain, from how many pixels of height on) and
  // per-frame data for each
  const EACH = 11, SAIL = 1.93, BODIES = [[12, 0, 300], [8, 0, 190], [6, 0, 90], [4, 1, 26], [3, 1, 18], [3, 2, 0]], people = () => {
    const who = early.take("crowd", true), count = who.length / 4, moving = new Float32Array(EACH * count), prog = program(CROWD, CROWD_LIGHT), shade_ = program(SHADOW, SHADOW_LIGHT), posed = program(POSE, POSE_LIGHT);
    for (let i = 0; i < count; i++) moving[EACH * i + 10] = i;
    const [still, live] = [who, moving].map((data, i) => { const b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, data, i ? gl.DYNAMIC_DRAW : gl.STATIC_DRAW); return b; });
    const point = (p, name, size, stride, offset, each) => { const loc = gl.getAttribLocation(p, name); if (loc < 0) return; gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, 4 * stride, 4 * offset); gl.vertexAttribDivisor(loc, each); };
    const theirs = (p, first, stands = still, moves = live) => {
      gl.bindBuffer(gl.ARRAY_BUFFER, stands); point(p, "a_who", 4, 4, 4 * first, 1);
      gl.bindBuffer(gl.ARRAY_BUFFER, moves); point(p, "a_now", 4, EACH, EACH * first, 1); point(p, "a_turn", 2, EACH, EACH * first + 4, 1); point(p, "a_move", 4, EACH, EACH * first + 6, 1); point(p, "a_row", 1, EACH, EACH * first + 10, 1);
    };
    const made = ({ list, index }) => {
      const corners = gl.createBuffer(), order = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, corners); gl.bufferData(gl.ARRAY_BUFFER, list, gl.STATIC_DRAW);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, order); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, index, gl.STATIC_DRAW);
      return { corners, order, n: index.length };
    }, skins = BODIES.map(([sides, plain]) => made(body(sides, plain)));
    const group = (skin, first, n, stands, moves) => {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, skin.corners);
      point(prog.p, "a_bone", 4, 10, 0, 0); point(prog.p, "a_off", 3, 10, 4, 0); point(prog.p, "a_norm", 3, 10, 7, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, skin.order);
      theirs(prog.p, first, stands, moves);
      gl.bindVertexArray(null);
      return { vao, first, indices: skin.n, count: n };
    };
    const bodies = skins.map((skin, i) => group(skin, 0, i ? 0 : count));
    const mirrored_ = group(skins[4], 0, count);  // (those near enough, plain, as the floor mirrors them)
    // who gets which body, by how high they stand in the picture (each body's own way is handed over anew only when needed)
    const share = (tall) => {
      let i = 0;
      bodies.forEach((g, k) => {
        const from_ = i, least = BODIES[k][2]; if (k === bodies.length - 1) i = count; else while (i < count && (i === 0 || tall(who[4 * i + 1]) >= least)) i += 8;
        i = Math.min(i, count); g.count = i - from_;
        if (k === 3) mirrored_.count = i;
        if (g.count && g.first !== from_) { g.first = from_; gl.bindVertexArray(g.vao); theirs(prog.p, from_); gl.bindVertexArray(null); }
      });
    };
    // who has a toy: more of those near you, each with room around
    const kinds_ = Object.keys(TOYS), has = new Map();
    for (let i = 1; i < count; i++) if (chance() < (who[4 * i + 1] > -26 ? 0.26 : 0.12)) { let k = 0; for (let c = chance() * Object.values(TOYS).reduce((sum, [part]) => sum + part, 0); k < kinds_.length - 1 && (c -= TOYS[kinds_[k]][0]) > 0;) k += 1; has.set(i, k); }
    // whatever some of them wear or hold: [what, its skin, who]
    const carriers = (things) => {
      const places_ = gl.createBuffer(), moves = gl.createBuffer(), all_ = things.flatMap(([, , list]) => list), data = new Float32Array(EACH * all_.length);
      gl.bindBuffer(gl.ARRAY_BUFFER, places_); gl.bufferData(gl.ARRAY_BUFFER, Float32Array.from(all_.flatMap((i) => [...who.subarray(4 * i, 4 * i + 4)])), gl.STATIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, moves); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
      let first = 0;
      return { holders: all_, moving: data, live: moves, places: places_, groups: things.map(([, shape, list]) => { const g = shape && list.length ? group(made(shape), first, list.length, places_, moves) : { count: 0 }; first += list.length; return g; }) };
    };
    const props = { ...carriers(kinds_.map((name, k) => [name, toys[name](), [...has].filter(([, kind]) => kind === k).map(([i]) => i)])), has };
    // some hold up a sign, near enough to be read and, on a phone held upright, closer together. The rest may wear something (gear.js, WEAR: how many of a hundred)
    const taken = new Set([0, ...has.keys()]), signers = (kit.canvas.clientHeight > kit.canvas.clientWidth ? [[2.2, -9.5], [-4, -6.5], [7, -13.5], [-8.4, -17], [-2, -22], [7.2, -27]] : [[2.5, -11], [-10, -5], [10, -6], [-5, -18], [13, -17], [-16, -14]]).map(([x, z]) => { let best = 1; for (let i = 1; i < count; i++) if (!taken.has(i) && Math.hypot(who[4 * i] - x, who[4 * i + 1] - z) < Math.hypot(who[4 * best] - x, who[4 * best + 1] - z)) best = i; taken.add(best); return best; });
    const bare = (i) => { const own = frac(who[4 * i + 3] * 41.3); return own > 0.4 && own < 0.8; }, order_ = Array.from({ length: count - 1 }, (_, i) => i + 1).map((i) => [chance(), i]).sort((p, q) => p[0] - q[0]).map(([, i]) => i);
    const wear = carriers(Object.entries(GEAR.WEAR).map(([name, [share, make]]) => {
      const { loft, wings, cape, done } = skin(8), list = [];
      make(loft, { wings, cape });
      for (const i of order_) { if (list.length >= share * count / 100) break; if (!taken.has(i) && (["lei", "necklace", "wings", "cape"].includes(name) || bare(i))) { list.push(i); taken.add(i); } }
      return [name, done(), list];
    }));
    const signs = carriers([["sign", null, signers]]), boards = gl.createVertexArray(), sign = store.D.sign.p;
    gl.bindVertexArray(boards); theirs(sign, 0, signs.places, signs.live); gl.bindVertexArray(null);
    Object.assign(signs, { vao: boards, signers });
    const corner = gl.createBuffer(), flat = (p) => {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, corner); point(p, "a_corner", 2, 2, 0, 0);
      theirs(p, 0);
      gl.bindVertexArray(null);
      return vao;
    };
    gl.bindBuffer(gl.ARRAY_BUFFER, corner); gl.bufferData(gl.ARRAY_BUFFER, grid(1), gl.STATIC_DRAW);
    return { crowd: { ...prog, who, moving, live, count, props, wear, signs, groups: bodies, share, mirrored: mirrored_ }, shadow: { ...shade_, vao: flat(shade_.p), corners: 6, count }, pose: { ...posed, vao: flat(posed.p), corners: 6, count } };
  };
  // (light needs no alpha in the large pictures: half the memory to move, which counts most on a phone)
  const slim_ = !!gl.getExtension("EXT_color_buffer_float");
  const texture = (unit_, kind, make, filter, wrap) => {
    const t = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit_);
    gl.bindTexture(kind, t);
    make();
    for (const key of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(kind, key, filter);
    for (const key of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, ...(kind === gl.TEXTURE_3D ? [gl.TEXTURE_WRAP_R] : [])]) gl.texParameteri(kind, key, wrap);
    return t;
  };
  const sheet = (unit_, mips, slim = false) => {
    const s = { texture: gl.createTexture(), buffer: gl.createFramebuffer(), unit: unit_, w: 0, h: 0 };
    s.size = (w, h) => {
      if (s.w === w && s.h === h) return;
      Object.assign(s, { w, h });
      gl.activeTexture(gl.TEXTURE0 + unit_);
      gl.bindTexture(gl.TEXTURE_2D, s.texture);
      if (slim_ && slim) gl.texImage2D(gl.TEXTURE_2D, 0, gl.R11F_G11F_B10F, w, h, 0, gl.RGB, gl.HALF_FLOAT, null);
      else if (kit.wide()) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
      else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
      gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, s.texture, 0);
    };
    return s;
  };
  const seeds = (n, make) => { const out = new Float32Array(4 * n); for (let i = 0; i < n; i++) out.set(make(i), 4 * i); return out; }, chance = Math.random;
  const sphere = () => { for (;;) { const p = [0, 0, 0, 0].map(() => chance() * 2 - 1), l = Math.hypot(...p); if (l > 0.1 && l < 1) return p.map((x) => x / l); } };
  const HUNG = [["a_from", 4], ["a_way", 4], ["a_light", 4]], beams = new Float32Array(12 * LAMPS), lines = new Float32Array(12 * LASERS), fans = new Float32Array(16 * SHEETS);
  const places = new Float32Array(2 * EDGES * PIECES);
  for (let k = 0; k < PIECES; k++) for (let e = 0; e < EDGES; e++) places.set([e, k], 2 * (k * EDGES + e));  // (all first pieces then all second ones, so fewer still make a first part)
  const store = GEAR.store(kit, program, MADE), built = {}, stage = (name) => (built[name] ??= GEAR.STAGES[name](STAGE)), STAGES = Object.keys(GEAR.STAGES);
  let standing = "", S = stage(STAGES[0]), curtain = 0;  // (the stage that stands, and how far its lights are up)
  const D = {
    haze: program(FULL, HAZE), copy: program(FULL, COPY), shrink: program(FULL, SHRINK), grow: program(FULL, GROW), lift: program(FULL, LIFT), film: program(FULL, FILM),
    panel: mesh(PANEL, PANEL_LIGHT, 1, [["a_at", 4], ["a_u", 4], ["a_v", 4]], S.panels, true),
    beam: mesh(BEAM, BEAM_LIGHT, 10, HUNG, beams, true), lens: mesh(LENS, LENS_LIGHT, 1, HUNG, beams, true),
    laser: mesh(LASER, LASER_LIGHT, 1, HUNG, lines, true), sheet: mesh(SHEET, SHEET_LIGHT, 12, [["a_from", 4], ["a_one", 4], ["a_two", 4], ["a_light", 4]], fans, true),
    edge: mesh(EDGE, EDGE_LIGHT, 1, [["a_place", 2]], places), ...people(),
    puff: mesh(PUFF, PUFF_LIGHT, 1, [["a_seed", 4]], seeds(JETS * PUFFS, (i) => [i % JETS, Math.floor(i / JETS) / PUFFS, chance(), chance()])),
    spark: mesh(SPARK, EDGE_LIGHT, 1, [["a_seed", 4]], seeds(SPARKS, (i) => [chance(), chance(), chance(), i % SPOTS])),
    paper: mesh(PAPER, PAPER_LIGHT, 1, [["a_seed", 4]], seeds(CONFETTI, () => [chance(), chance(), chance(), chance()])),
  };
  { const { vao, buffer } = laid(D.panel, 1, [["a_at", 4], ["a_u", 4], ["a_v", 4]], S.panels, true); Object.assign(D.panel, { vao2: vao, buffer2: buffer, count2: 0 }); }  // (for the stage that leaves)
  const scene_ = LAND.scenery(kit, program, SHADES, beside);
  D.swarm = { ...program(SWARM, SWARM_LIGHT), vao: gl.createVertexArray() };
  gl.bindVertexArray(D.swarm.vao);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, seeds(DRONES, (i) => [chance(), chance(), chance(), ((i * 0.61803398875) % 1)]), gl.STATIC_DRAW);  // (any first part of them is spread evenly)
  gl.enableVertexAttribArray(gl.getAttribLocation(D.swarm.p, "a_seed"));
  gl.vertexAttribPointer(gl.getAttribLocation(D.swarm.p, "a_seed"), 4, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);
  const deep = gl.createRenderbuffer(), under_ = [0, 0];  // (the mirror's depth)
  const air = sheet(10, true), hazes = [sheet(5, false), sheet(5, false)], mirror = sheet(12, true), scene = sheet(11, false, true), distance = sheet(11, false, true), blooms = Array.from({ length: 6 }, () => sheet(11, false, true));
  texture(6, gl.TEXTURE_3D, () => { gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1); gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8, SMOKE, SMOKE, SMOKE, 0, gl.RED, gl.UNSIGNED_BYTE, early.take("smoke", true)); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4); }, gl.LINEAR, gl.REPEAT);
  const soundSheet = texture(7, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, WIDTH, ROWS, 0, gl.RGBA, gl.FLOAT, new Float32Array(4 * WIDTH * ROWS)), gl.NEAREST, gl.CLAMP_TO_EDGE);
  const waveSheet = texture(8, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, 256, 1, 0, gl.RG, gl.FLOAT, null), gl.NEAREST, gl.CLAMP_TO_EDGE);
  const names = Object.keys(FIGURES), [counts, cells] = early.take("figures", true);
  texture(9, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, EDGES, 2 * names.length, 0, gl.RGBA, gl.FLOAT, cells), gl.NEAREST, gl.CLAMP_TO_EDGE);

  // the sheet of all dances, mirrored above: the first few at once, the rest over the next frames. Another tempo bakes
  // them anew
  const dances = Object.keys(DANCES);
  const sheetOfDances = texture(13, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, JOINTS * dances.length, 2 * (FRAMES + 1), 0, gl.RGBA, gl.FLOAT, null), gl.LINEAR, gl.CLAMP_TO_EDGE);
  const rates = new Float32Array(dances.length).fill(1);
  let ready = 0, known_ = 0, taught = TAUGHT, lessons = early;
  const learn = (n, must) => {
    gl.activeTexture(gl.TEXTURE13);
    gl.bindTexture(gl.TEXTURE_2D, sheetOfDances);
    for (; n > 0 && ready < dances.length; n--, ready++) {
      const lesson = lessons.take(dances[ready], must); if (!lesson) break;
      const [fast, ...both] = lesson; rates[ready] = fast;
      both.forEach((data, k) => gl.texSubImage2D(gl.TEXTURE_2D, 0, JOINTS * ready, k * (FRAMES + 1), JOINTS, FRAMES + 1, gl.RGBA, gl.FLOAT, data));
    }
    known_ = Math.max(known_, ready);
  };
  learn(8, true);
  const poses = { buffer: gl.createFramebuffer(), w: POINTS, h: D.pose.count };
  const poseSheet = texture(15, gl.TEXTURE_2D, () => gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA16I, poses.w, poses.h), gl.NEAREST, gl.CLAMP_TO_EDGE);
  gl.bindFramebuffer(gl.FRAMEBUFFER, poses.buffer);
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, poseSheet, 0);
  // the picture, multisampled, with the crowd's depth
  const whole = { buffer: gl.createFramebuffer(), light: gl.createRenderbuffer(), depth: gl.createRenderbuffer(), w: 0, h: 0, samples: -1 };
  whole.size = (w, h, samples) => {
    if (whole.w === w && whole.h === h && whole.samples === samples) return;
    Object.assign(whole, { w, h, samples });
    gl.bindFramebuffer(gl.FRAMEBUFFER, whole.buffer);
    for (const [part, format, at] of [[whole.light, slim_ ? gl.R11F_G11F_B10F : kit.wide() ? gl.RGBA16F : gl.RGBA8, gl.COLOR_ATTACHMENT0], [whole.depth, gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT]]) {
      gl.bindRenderbuffer(gl.RENDERBUFFER, part);
      gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, format, w, h);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, at, gl.RENDERBUFFER, part);
    }
  };
  const most = Math.min(4, gl.getParameter(gl.MAX_SAMPLES), ...(gl.getInternalformatParameter(gl.RENDERBUFFER, slim_ ? gl.R11F_G11F_B10F : kit.wide() ? gl.RGBA16F : gl.RGBA8, gl.SAMPLES) || [4]).slice(0, 1));

  const rows = new Float32Array(4 * WIDTH), show = Object.fromEntries(KNOBS.map((k) => [k, 0]));
  const way = new Float32Array(3 * LAMPS), speed = new Float32Array(3 * LAMPS), lit = new Float32Array(LAMPS), power = new Float32Array(4), laserLit = new Float32Array(LASERS);
  const tones = ["a", "b", "c", "hot", "lead"].map(() => new Float32Array(3)), from = new Float32Array(4 * GLOWS), glow = new Float32Array(4 * GLOWS);
  const jets = [new Float32Array(4 * JETS).fill(-1), new Float32Array(4 * JETS).fill(-1)], spots = new Float32Array(4 * SPOTS).fill(-1), tints = new Float32Array(4 * SPOTS), plain = { ...show };
  const turns = new Float32Array(16 * ECHOES), past = new Float32Array(16 * 64), planes = new Float32Array(6), eye = [0, 7, 8], look = [0, 15, -STAGE], view = new Float32Array(16), proj = new Float32Array(16), cam = new Float32Array(16);
  // Another stage: the blades sail over to how the new one holds them, with its lamps and its figure, while what is solid
  // sinks and grows. crossed: how far (0 to 1)
  let crossed = 1, gone = null, goes = "";
  const lie = (one, two, k) => ({ ...two, x: mix(one.x, two.x, k), y: mix(one.y, two.y, k), z: mix(one.z, two.z, k) }), blend = (one, two, k) => one.map((v, i) => mix(v, two[i], k));
  const between = () => {
    const new_ = stage(standing), k = ease(crossed);
    S = crossed >= 1 ? new_ : { ...new_, figure: blend(gone.figure, new_.figure, k), lamps: new_.lamps.map((lamp, i) => lie(gone.lamps[i], lamp, k)), projectors: new_.projectors.map((p, i) => blend(gone.projectors[i], p, k)), swarm: { at: blend(gone.swarm.at, new_.swarm.at, k), size: mix(gone.swarm.size, new_.swarm.size, k), split: mix(gone.swarm.split, new_.swarm.split, k) } };
    if (crossed >= 1) gone = null;
  };
  const raise = (name) => {
    goes = standing; gone = goes ? stage(goes) : null; crossed = goes ? 0 : 1;
    standing = name; S = stage(name);
    if (gone) [D.panel.vao, D.panel.buffer, D.panel.vao2, D.panel.buffer2, D.panel.count2] = [D.panel.vao2, D.panel.buffer2, D.panel.vao, D.panel.buffer, D.panel.count];
    gl.bindBuffer(gl.ARRAY_BUFFER, D.panel.buffer); gl.bufferData(gl.ARRAY_BUFFER, S.panels, gl.STATIC_DRAW); D.panel.count = S.panels.length / 12;
    shapeB = S.shapes[now.seed % S.shapes.length]; if (!gone) shapeA = shapeB; reshape = 0; stood_ = 0;
    if (gone) between();
  };
  let head = 0, scroll = 0, time = 0, pos = 0, pace = 2, held = 0, bar = 0, section = 0, part = -1, song = null, cue = "", play = { aim: 0, gate: 7, laser: 3, paint: 0, blades: 0, film: 0, wall: 0, view: 0 }, sweep = 0, turnAt = 0, pastAt = 0, pastRow = 0;
  let kick = 0, snare = 0, hat = 0, flash = 0, flashed = 9, midWas = 0, midLately = 0, sinceSnare = 9, sinceDrop = 99, step = 0, strobe = 0, open = 0.6, inside = 0, black = 0, burst = 0, paperAge = 99, jolt = 0, jolted = 0, turnedBy = 0, lastTick = 0, fog = 0, spray = 0, wildness = 0.5, stood_ = 0;
  let kindA = 0, kindB = 0, morph = 0, peaks = 0.1, drawnIn = 0, close = 0, viewed = 99, lead = "dance", seen = false, blinked = 9, roll = 0, building = 0, sinceBeat = 0, lull = 0, time_ = 0;
  const vec = (name, x, y, z, w) => { const o = slot[name]; frame[o] = x; frame[o + 1] = y; frame[o + 2] = z; frame[o + 3] = w; };
  const spring = (i, to, dt, took) => {  // critically damped like a lamp's motors: no overshoot
    const w = 2 / took, k = w * dt, e = 1 / (1 + k + 0.48 * k * k + 0.235 * k * k * k), off = way[i] - to, t = (speed[i] + w * off) * dt;
    speed[i] = (speed[i] - w * t) * e;
    way[i] = to + (off + t) * e;
  };

  // the effects: one main one at a time, a second only with a hard drop. Then they rest
  const fx = { main: "", second: "", from: 0, until: 0, done: 0, rest: 24, gala: 0 }, rockets = [];
  let leads = "figure";
  const effect = (seed, not = "") => {
    const list = ["flames", "smoke", "sparks", "paper"].filter((k) => k !== not && show[k] > 0.22), all_ = list.reduce((sum, k) => sum + show[k], 0);
    let at = (pick(seed * 7 + 3, 1000) / 1000) * all_;
    return list.find((k) => (at -= show[k]) <= 0) || "";
  };
  const begin = (seed, n, beats) => { const main = effect(seed); Object.assign(fx, { main, second: "", from: n, until: n + beats, done: -1 }); };
  const launch = (kind, x, y, beats, size) => { const a = beats ? pick(rockets.length + Math.round(pos), 3) : 0, tint = (k) => Array.from(tones[k], (v) => 1.25 * v + 0.02); rockets.push({ kind: GEAR.SHELL[kind], x, y, z: -STAGE - 30 - 22 * chance(), climb: Math.max(beats * now.beat.period, 0.01), age: -beats * now.beat.period, size, own: chance(), one: tint(a), two: tint((a + 1 + pick(now.seed, 2)) % 3) }); };
  // the signs' boards, written anew for each song
  const boards = gl.createTexture();
  let sizes = new Float32Array(4 * GEAR.SIGNS);
  const signed = () => {
    const drawn_ = GEAR.signs(now.song?.artist, now.seed, ["a", "b", "c"].map((k) => now.palette[k]), (now.kinds.calm || 0) > 0.5);
    sizes = drawn_.sizes;
    gl.activeTexture(gl.TEXTURE29); gl.bindTexture(gl.TEXTURE_2D, boards);
    for (const [key, on] of [[gl.UNPACK_FLIP_Y_WEBGL, false], [gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true]]) gl.pixelStorei(key, on);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, drawn_.box); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false); gl.generateMipmap(gl.TEXTURE_2D);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
  };
  let written = true;
  pen().then(() => { written = !song; }, () => {});  // (it comes a moment later: once more, then)
  // how large they are held up: one far off is larger than it would be, so that it can be read (as part of the picture's width)
  const held_ = new Float32Array(4 * GEAR.SIGNS), raised = () => {
    held_.set(sizes);
    D.crowd.signs.signers.forEach((i, k) => {
      const across = 2 * frame[slot.right + 3] * Math.max((D.crowd.who[4 * i + 1] - eye[2]) * frame[slot.ahead + 2] - eye[1] * frame[slot.ahead + 1], 3);
      held_[4 * k] *= clamp((mix(0.07, 0.155, upright) * across) / Math.max(sizes[4 * k], 0.1), 1, mix(1.8, 2.8, upright));
    });
    return held_;
  };
  const star = { figure: 1, wall: 1, swarm: 0.3, lasers: 1 }, BACK = { figure: 0.62, wall: 0.55, swarm: 0.20, lasers: 0.32 };

  // the song's show and the operator's next cue, one per phrase of eight bars, chosen by song and place
  const operate = (dt, f) => {
    const { beat } = now, sure = beat.lock > 0.5, t = now.traits, still = f.still < 1;
    const wants = suits(now.kinds, t);
    wildness = follow(wildness, clamp(now.temper.speed - 0.5), dt, 0.6);
    let sum = 0, top = "dance";
    for (const k in wants) { wants[k] *= wants[k]; sum += wants[k]; if (wants[k] > wants[top]) top = k; }
    if (!seen || wants[top] > 1.3 * wants[lead]) lead = top;
    for (const knob of KNOBS) { let to = 0; for (const k in wants) to += (wants[k] / sum) * SHOWS[k][knob]; plain[knob] = seen ? follow(plain[knob], to, dt, 1.5) : to; show[knob] = plain[knob] * styled(knob, wildness); }
    // the beats: the clock's while it is sure, else at its last pace
    const was = pos;
    if (sure) held = 1 / beat.period;
    pace = follow(pace, held || 0.9 + 0.7 * show.quick, dt, 0.4);
    if (!f.clock.paused) pos += dt * pace;
    if (sure) { const first = beat.pos - beat.inBar - beat.phase, on = beat.pos - first, off = on - (pos % beat.bar); pos += (off - beat.bar * Math.round(off / beat.bar)) * (1 - Math.exp(-dt / 0.15)); }
    const passed = clamp(pos - was, 0, 0.5), newBar = Math.floor(pos / 4) !== Math.floor(was / 4);
    if (newBar) bar += 1;
    if (!written) { written = true; signed(); }
    if (song !== now.song) { song = now.song; held = sure ? held : 0; bar = 0; section = 0; part = now.part; cue = ""; sinceDrop = 99; Object.assign(fx, { main: "", second: "", until: 0, rest: 24, gala: 0 }); signed(); kindA = kindB = names.indexOf(SHOWS[lead].figures[now.seed % 3]); morph = 0; seen = false; }
    if (now.part !== part) { part = now.part; section += 1; bar = 0; }
    if (now.dropped) { section += 1; bar = 0; }
    const I = now.intensity, T = building, phrase = Math.floor(bar / 8), mood = now.hush > 0.5 || I < 0.34 ? "low" : I < 0.72 && sinceDrop > 32 ? "mid" : "high";
    const manner = wildness < 0.15 ? 0 : wildness > 0.85 ? 2 : 1, wanted = `${section}.${phrase}.${manner}.${mood}`;
    if (wanted !== cue) {
      const seed = now.seed * 31 + section * 101 + phrase * 7, set = CUES[manner === 0 ? "low" : mood], shown = { ...SHOWS[lead], ...STYLE_CUES[manner] }, may_ = shown.views || VIEWS.map((_, i) => i), fresh = cue.slice(0, cue.lastIndexOf(".")) !== wanted.slice(0, wanted.lastIndexOf("."));
      cue = wanted;
      play.aim = set.aims[pick(seed + 1, set.aims.length)]; play.gate = set.gates[pick(seed + 2, set.gates.length)];
      play.laser = set.lasers[pick(seed + 3, set.lasers.length)]; play.paint = pick(seed + 4, 5);
      if (fresh || !seen) {
        const nth = opened++;
        play.blades = shown.blades[pick(seed + 5, shown.blades.length)]; play.film = shown.films[(now.seed + nth) % shown.films.length];
        play.wall = pick(seed + 9, 4);
        const next = may_[pick(seed + 8, may_.length)], swarmed = pick(seed + 10, FORMS);
        if (next !== play.view && (viewed > 20 || !seen || !may_.includes(play.view))) { play.view = next; viewed = 0; }  // (a flight is long: never another right after it)
        if (swarmed !== swarmB && gather === 0) { swarmA = swarmB; swarmB = swarmed; gather = 0.001; }
        // one of them leads for a while, the others step back
        const may = ["figure", "wall", "swarm", ...(show.lasers > 0.3 ? ["lasers", "lasers"] : ["figure"])].filter((x) => x !== leads);
        leads = may[pick(seed + 11, may.length)];
        const figure = names.indexOf(shown.figures[(now.seed + nth) % shown.figures.length]);
        const formed = S.shapes[((now.seed >>> 3) + nth) % S.shapes.length];
        if (formed !== shapeB && reshape === 0 && stood_ > 40) { stood_ = 0; shapeA = shapeB; shapeB = formed; reshape = 0.001; }
        if (figure !== kindB && (morph <= 0 || morph >= 1)) { kindA = kindB; kindB = figure; morph = 0.001; }
      }
      if (!seen) kindA = kindB, morph = 0;
      seen = true;
    }
    if (gather > 0) { gather += (dt * pace) / (sinceDrop < 4 ? 4 : 10); if (gather >= 1) { swarmA = swarmB; gather = 0; } }
    if (gone) reshape = Math.min(Math.max(crossed, 0.001), 0.999);
    else if (reshape > 0) { reshape += which(f) !== standing ? dt / 0.25 : (dt * pace) / 14; if (reshape >= 1) { shapeA = shapeB; reshape = 0; } }
    sinceDrop = now.dropped ? 0 : sinceDrop + passed;
    // hits land at once and fade. Kick and big flashes keep FLASH_GAP
    flashed += dt; blinked += dt; sinceSnare += dt;
    if (kicked(heard, now) && heard.loud > 0.03) { const hard = clamp(0.35 + 0.8 * heard.low); if (blinked >= FLASH_GAP) { kick = Math.max(kick, hard); blinked = 0; } }
    let crack = 0;
    for (let c = 40; c < 52; c++) crack += heard.struck[c] / 12;
    const mid = 0.5 * (heard.bands[4] + heard.bands[5]), rise = Math.max(mid - midWas, 0), hit = rise > 0.09 + 1.4 * midLately && crack > 0.4 && sinceSnare > 0.055 && heard.loud > 0.03;
    midLately = follow(midLately, rise, dt, 1.2);
    midWas = follow(midWas, mid, dt, 0.045);
    if (hit) { snare = clamp(rise * 4); sinceSnare = 0; roll += 0.7; }
    // the build (feel.js: tension), a roll of snares and the drop's nearness
    roll *= Math.exp(-dt / 1.4);
    const next = now.info?.parts?.[now.part + 1]?.[0], left = next == null ? 99 : next - (f.clock.time || 0), rolls = clamp((roll * 0.7 * beat.period - 0.35) / 0.9);
    building = follow(building, f.clock.paused ? 0 : now.tension * Math.max(0.22 + 0.78 * rolls, left < 8 * beat.period ? 1 - left / (16 * beat.period) : 0, building * 0.96), dt, 0.5, 0.35);
    if (now.dropped || sinceDrop < 4) building = 0;
    if (heard.sparked) { hat = clamp(0.4 + heard.high) * (blinked < FLASH_GAP ? 0.35 : 1); hats += 1; }  // (soon after a kick only small lights: together they would be one more flash)
    kick *= Math.exp(-dt / 0.17); snare *= Math.exp(-dt / 0.12); hat *= Math.exp(-dt / 0.07);
    // strobes: a group per snare. In a build they run by themselves, on the beat, then 2, 4 and 8 times in it
    const runs = T > 0.3 ? 2 ** Math.min(Math.floor((T - 0.3) * 5.5), 3) : 0, ran = runs && Math.floor(pos * runs) !== Math.floor(was * runs);
    if (hit || ran) { step += 1; strobe = Math.max(strobe, (hit ? 0.5 + 0.5 * snare : 0.35 + 0.65 * T) * (0.35 + 0.65 * I)); }
    strobe *= Math.exp(-dt / 0.06);
    // the dark before a drop: the last beat before a saved part that a build leads to, or a sudden quiet in a build
    sinceBeat = (heard.kick > 0.6 && now.hush < 0.8) || f.clock.paused ? 0 : sinceBeat + dt / (4 * beat.period);
    time_ = song === now.song ? time_ + dt : 0;
    peaks = Math.max(peaks * Math.exp(-dt / 3), heard.peak);
    const dark = T > 0.45 && !f.clock.paused && ((left > 0 && left < 1.02 * beat.period) || heard.peak < 0.3 * peaks) ? 1 : 0;
    black = follow(black, dark, dt, 0.05, 0.02);
    // the figure and the screens jolt with every beat, in a build faster and faster
    const n = Math.floor(pos), tick = !f.clock.paused && (n > lastTick || n < lastTick - 1), beats_ = sure ? tick : kicked(heard, now);
    if (tick || n < lastTick - 1) lastTick = n;
    stood_ += dt;
    if ((beats_ || ran) && heard.loud > 0.02 && !still) { const hard = (ran ? 0.45 + 0.55 * T : clamp(0.35 + 0.8 * heard.low)) * (I < 0.3 ? 0.5 : 1); jolt = Math.max(jolt, hard * clamp(now.temper.hits, 0.3, 1.25)); jolted += (ran ? 0.16 : 0.34) * jolt * (snareFlip & 1 ? -1 : 1); }
    jolt *= Math.exp(-dt / 0.11);
    // the drop: the lights all at once, as big as it is heard, and one effect that stays for some bars
    if (now.dropped) {
      const d = 0.6 + 0.4 * now.drop, hard = now.drop > HARD;
      building = 0; burst = d; kick = 1; blinked = 0; jolt = 1.2;
      if (!still) { flash = Math.max(flash, d * FLASH_MOST * clamp(0.4 + 0.6 * now.temper.hits)); flashed = 0; }
      for (let i = 0; i < LAMPS; i++) lit[i] = 1;
      begin(now.seed + section, n, hard ? 32 : 16);
      if (hard) { fx.second = effect(now.seed + section + 5, fx.main); if (show.shells > 0.25 && !still) { fx.gala = n + 16; for (const x of [-1, 1]) for (const k of [0, 1]) launch(k ? "mine" : "peony", x * (34 + 16 * k), k ? 3 : 52, 0, k ? 22 : 19); } }
    } else if (!still && flashed > FLASH_GAP && (blinked < 0.04 || blinked >= FLASH_GAP) && hit && I > 0.75 && sinceDrop < 32 && show.strobes > 0.45 && n % 4 === 3) { flash = Math.max(flash, 0.3 * show.strobes * clamp(now.temper.hits)); flashed = blinked = 0; }
    flash *= Math.exp(-dt / 0.11);
    burst *= Math.exp(-dt / 0.55);
    // between drops they rest for long, then one of them has four bars of the peak
    if (tick && fx.rest > 0) fx.rest -= 1;
    if (newBar && bar % 8 === 0 && I > 0.72 && fx.rest <= 0 && !fx.main && !still && T < 0.2) begin(now.seed + bar + section * 7, n, 16);
    if (fx.main && (n >= fx.until || n < fx.from || building > 0.3 || I < 0.35)) Object.assign(fx, { main: "", second: "", rest: 48 - Math.round(24 * wildness) });
    if (n - fx.from > fx.done && !still) { fx.done = n - fx.from; for (const name of [fx.main, fx.second]) {
      const b = fx.done, jet = (k, i) => { jets[k].set([...S.jets[i], 0], 4 * i); };
      if (name === "flames") { const at = b % 8; if (at === 0) for (let i = 0; i < JETS; i++) jet(1, i); else if (at > 1 && at < 7) { const i = [0, 2, 1, 3][at & 3]; jet(1, i); jet(1, 7 - i); } }  // (a jet needs a second to burn out)
      if (name === "smoke" && b % 4 === 0) for (let i = 0; i < JETS; i++) if (b % 32 === 0 || (i + (b >> 2)) % 2 === 0) jet(0, i);
      if (name === "paper" && b % 32 === 0) paperAge = 0;
    } }
    for (let i = 0; i < JETS; i++) for (const set of jets) if (set[4 * i + 3] > -1 && set[4 * i + 3] < 50) set[4 * i + 3] += dt;
    paperAge += dt;
    // fountains of sparks: with a drop, and growing towards one
    spray = follow(spray, still ? 0 : fx.main === "sparks" || fx.second === "sparks" ? 0.75 + 0.45 * kick : show.sparks > 0.3 && T > 0.45 ? 0.55 * T : 0, dt, 0.05, 0.18) * (1 - black);
    // the fog machines: in breaks, through a build, and for eight bars now and then. A drop's lights cut through it
    const foggy = still ? 0.25 : Math.max(mood === "low" ? 0.85 : 0, T > 0.15 ? 1 : 0, bar % 32 > 23 ? 0.75 : 0, sinceDrop < 12 ? 0.8 : 0, 0.22 + 0.25 * (1 - wildness)) * (1 - 0.6 * scene_.bright);
    fog = follow(fog, foggy, dt, 2.2, 5);
    // fireworks: a rocket climbs for whole beats and bursts as one falls. After a hard drop, at the song's end, and all
    // through New Year's Eve
    const length = f.clock.length || 0, last = length > 90 ? length - (f.clock.time || 0) : 99, gala = now.fireworks || last < 16 || n < fx.gala;
    for (const r of rockets) r.age += f.clock.paused ? 0 : dt;
    while (rockets.length && rockets[0].age > 5) rockets.shift();
    if (tick && gala && !still && rockets.length < 14) {
      const ends = last < 16, soft = show.jump < 0.12, every = soft ? 4 : beat.period < FLASH_GAP ? 2 : ends && last < 6 ? 1 : 2, up = Math.max(Math.round(1.7 / beat.period), 2), side = (n / every) & 1 ? 1 : -1;
      if (n % every === 0 && (!ends || last > up * beat.period - 0.5)) {
        const r = pick(now.seed + n, 7), kind = soft ? ["willow", "chrysanthemum", "palm"][r % 3] : ["peony", "chrysanthemum", "willow", "ring", "palm", "double", "peony"][r], far = 26 + 34 * chance(), high = 46 + 22 * chance(), big = (soft ? 17 : 19) + 8 * chance();
        launch(kind, side * far, high, up, big);
        if (!soft && (ends || n % 8 === 0)) launch(kind, -side * far, high, up, big);
        if (ends && last < 8 && n % 4 === 0) launch("willow", 0, 74, up, 30);
      }
    }
    // into the figure in a break, out as a build grows. A long break returns to the stage in between, a paused song is
    // none
    const lively = clamp(1.4 * show.jump * 3), quiet = clamp(Math.max((now.hush - 0.35) * 2.2, sinceBeat - 1.5));
    lull = quiet > 0.1 && !f.clock.paused ? lull + dt : 0;
    const away = lull % (FLIGHT + 40) < FLIGHT && !f.clock.paused ? quiet * (1 - ease(T * 1.7)) * clamp(time_ / 12) : 0;
    const journey = mood === "mid" && phrase % 4 === 3 ? 0.55 * ease(((bar % 8) + frac(pos / 4)) * 0.5) * ease((8 - (bar % 8) - frac(pos / 4)) * 0.7) : 0;
    drawnIn = follow(drawnIn, Math.max(away * (0.55 + 0.45 * lively), journey, 0.28 * show.water) * (1 - black), dt, 1.6, T > 0.3 || now.dropped ? 0.8 : 1.5);
    inside = follow(inside, drawnIn, dt, 1.6, T > 0.3 || now.dropped ? 0.8 : 1.5);  // (two steps, so it never starts at once)
    sweep += (passed * TAU / 16) * (1 + 1.5 * T) * now.temper.speed;
    turnAt += dt * (1 - 0.6 * inside) * (0.2 + 0.5 * heard.mid + 1.4 * T) * show.quick * f.still;
    open = follow(open, (0.45 + 0.35 * Math.sin(sweep * 0.5) + 0.35 * heard.low + 0.5 * burst) * (1 - 0.75 * T), dt, 0.3);
    for (const k in star) star[k] = follow(star[k], k === leads || (sinceDrop < 16 && k !== "swarm") ? 1 : BACK[k], dt, 1.2);
    return { I, T, mood, still, passed };
  };

  const light = (dt, f, s) => {
    const { I, T, still } = s, LAMP = S.lamps, twice = wildness > 0.85 && now.beat.period > 2 * FLASH_GAP ? 2 : 1, n = Math.floor(pos * twice), master = (1 - black) * curtain * (1 - 0.8 * inside) * (1 - 0.35 * T * T), rising = T > 0.35, after = sinceDrop < 8, glare = now.temper.glow;
    const aim = rising ? AIM.meet : after ? (sinceDrop < 4 ? AIM.wave : AIM.roll) : play.aim, gate = still ? GATE.hold : wildness < 0.15 ? (after ? GATE.out : GATE.breathe) : rising ? GATE.run : after ? GATE.pump : now.beat.lock > 0.5 ? play.gate : sinceBeat < 1 ? GATE.pump : GATE.breathe;
    const wants = [clamp((I - 0.25) * 3), clamp(0.25 + 1.2 * I), clamp((I - 0.45) * 3.5), clamp(0.3 + 1.1 * I)], runs = rising ? 2 ** (1 + Math.floor(T * 2.4)) : 2;
    for (let g = 0; g < 4; g++) power[g] = follow(power[g], Math.max(wants[g], after ? 1 : 0, rising ? T * (g < 2 ? 1 : 0.6) : 0) * show.lamps, dt, 0.25, 1.2);
    const glide = (rising ? 0.5 : after ? 0.28 : 0.55) / show.quick * Math.sqrt(now.temper.lag);
    const hub = [frameAt[0], frameAt[1], frameAt[2]];
    for (let i = 0; i < LAMPS; i++) {
      const L = LAMP[i], side = Math.sign(L.x) || 1, { u, group } = L, o = 12 * i;
      let x = 0, y = 1, z = 0.4;
      if (aim === AIM.fan) { x = 1.5 * u * open * (group === 2 ? -side * Math.sign(u || 1) : 1); z = 0.4 + 0.3 * Math.sin(sweep + 2 * u); }
      else if (aim === AIM.cross) { x = -side * (0.35 + 0.55 * (0.5 + 0.5 * Math.sin(sweep * 2))) * (0.6 + 0.4 * Math.abs(u)); z = 0.35; }
      else if (aim === AIM.rise) { x = 0.22 * Math.sin(sweep + 0.6 * u); z = 0.1 + 0.25 * Math.sin(sweep * 0.5); }
      else if (aim === AIM.meet) { x = hub[0] - L.x; y = hub[1] - L.y + 3 * T; z = hub[2] - L.z + 0.5; const d = Math.hypot(x, y, z) || 1; x /= d; y /= d; z /= d; }
      else if (aim === AIM.wave) { x = 0.55 * u; y = 0.2 + 0.5 * (0.5 + 0.5 * Math.sin(sweep * 4 + 3.5 * u)); z = 1; }
      else if (aim === AIM.roll) { const a = sweep * 3 + i * 2.4; x = 0.75 * Math.cos(a); y = 0.75; z = 0.45 + 0.7 * Math.sin(a); }
      else if (aim === AIM.crowd) { x = 0.75 * u + 0.35 * Math.sin(sweep * 2); y = 0.02 + 0.16 * Math.sin(sweep * 3 + i); z = 1; }
      else { x = side * (0.15 + 0.9 * open); y = 0.9; z = 0.4 * Math.cos(sweep); }
      if (group === 3) { const a = i - LAMPS + POOLS, t = sweep * 1.3 + a * 2.4, gx = (12 + 6 * Math.sin(t * 0.37 + a)) * Math.sin(t) - L.x, gz = -14 + 13 * Math.sin(t * 0.71 + a * 1.7) - L.z, d = Math.hypot(gx, L.y, gz); x = gx / d; y = -L.y / d; z = gz / d; }
      if (group === 2) x -= side * 0.45;
      const d = Math.hypot(x, y, z) || 1, k = 3 * i;
      spring(k, x / d, dt, glide); spring(k + 1, y / d, dt, glide); spring(k + 2, z / d, dt, glide);
      let on = 1;
      const low = 0.26, late = (delay) => { const p = frac(pos * twice - delay); return low + (1 - low) * Math.exp(-3.2 * p); };
      if (gate === GATE.pump) on = Math.max(low, kick);
      else if (gate === GATE.odds) on = (i + n) & 1 ? late(0) : low;
      else if (gate === GATE.run) { const p = 0.5 + 0.5 * Math.cos(TAU * (i / 8 - 0.5 * pos)); on = mix(low, 1, rising ? 0.45 + 0.55 * p : p * p); }
      else if (gate === GATE.sides) on = (side > 0) === !!(n & 1) ? late(0) : low;
      else if (gate === GATE.out) on = late(0.45 * Math.abs(u));
      else if (gate === GATE.chance) on = pick(Math.floor(pos + 0.5 * (i & 1)) + i * 57, 3) === 0 ? 1 : low;
      else if (gate === GATE.breathe) on = 0.45 + 0.4 * Math.sin(sweep * 2 + 2.6 * u + group);
      if (group === 1) on = Math.max(on * 0.75, 0.9 * heard.bands[1] * heard.low);
      on = Math.max(on, flash) * power[group] * (0.7 + 0.6 * (side < 0 ? sides[0] : sides[1]));
      lit[i] = follow(lit[i], on, dt, 0.012, 0.13 * (gate === GATE.breathe ? 3 : 1));
      // what colour: one, two by turns, two by sides, along the row, or one with white
      const paint = play.paint, one = paint === 0 ? 0 : paint === 1 ? i & 1 : paint === 2 ? (side > 0 ? 1 : 0) : paint === 3 ? Math.min(Math.floor((u * 0.5 + 0.5) * 3), 2) : group === 0 ? 3 : 0, tone = tones[one];
      const l = Math.hypot(way[k], way[k + 1], way[k + 2]) || 1, dx = way[k] / l, dy = way[k + 1] / l, dz = way[k + 2] / l, much = lit[i] * master * (group === 3 ? 0.35 : 0.9) * glare * (group === 3 ? 1 : 1 - 0.75 * burst);  // (dim while they swing out over you after a drop)
      if (group === 3) {
        const k3 = 4 * (i - LAMPS + POOLS), bright = lit[i] * master * glare * 2.6;
        frame.set([L.x, L.y, L.z, 0.085], slot.pool + k3); frame.set([dx, dy, dz, 0], slot.aim + k3); frame.set([tone[0] * bright, tone[1] * bright, tone[2] * bright, 0], slot.tint + k3);
      }
      beams[o] = L.x; beams[o + 1] = L.y; beams[o + 2] = L.z; beams[o + 3] = 0.3;
      beams[o + 4] = dx; beams[o + 5] = dy; beams[o + 6] = dz; beams[o + 7] = group === 3 ? 0.085 / 1.7 : 0.020 + 0.05 * show.water;
      beams[o + 8] = tone[0] * much; beams[o + 9] = tone[1] * much; beams[o + 10] = tone[2] * much; beams[o + 11] = dy < -0.01 ? Math.min(60, L.y / -dy) : 62;
    }
    const most = show.lasers * (after ? 1 : rising ? 0.35 + 0.65 * T : clamp((I - 0.3) * 2.2)) * master * (1 - 0.3 * now.hush) * star.lasers, tick = rising ? Math.floor(pos * runs) : hats, kindL = rising ? 1 : play.laser;
    for (let i = 0; i < LASERS; i++) {
      const p = Math.floor(i / 12), j = i % 12, u = j / 5.5 - 1, [px, py] = S.projectors[p], side = Math.sign(px), o = 12 * i, high = py > 10;
      let x = 0, y = 0.2, z = 1, on = 1;
      if (kindL === 0) { x = u * (0.35 + 0.65 * open) - side * 0.22; y = (high ? -0.30 : 0.17) + 0.09 * Math.sin(sweep * 2 + p); on = 0.5 + 0.5 * ((j + tick) & 1); }
      else if (kindL === 1) { const a = turnAt * 1.6 * side + (j / 12) * TAU, r = (0.13 + 0.16 * open + 0.10 * kick) * (1 - 0.55 * T); x = -side * 0.12 + r * Math.cos(a) * 1.5; y = (high ? -0.22 : 0.30) + r * Math.sin(a); }
      else if (kindL === 2) { x = -side * (0.25 + 0.75 * Math.sin(sweep * 2 + p * 0.4)); y = (high ? -0.42 : 0.08) + 0.05 * j; on = (j + tick) % 3 ? 0.55 : 1; }
      else if (kindL === 3) { x = u * 1.7 * open; y = high ? 0.55 : 1; z = 0.35 + 0.3 * Math.sin(sweep + p); }
      else { const a = pick(tick * 13 + p, 5) - 2; x = 0.28 * a + 0.035 * u * 6 * open; y = (high ? -0.3 : 0.12) + 0.045 * pick(tick * 7 + p, 5); on = (tick + p) % 3 ? 0.12 : 1; }
      const d = Math.hypot(x, y, z), tone = tones[(p + (snareFlip & 1) + play.paint) % (play.paint === 0 ? 1 : 3)];
      laserLit[i] = follow(laserLit[i], still ? 0.6 : on, dt, 0.01, 0.09);
      const much = most * laserLit[i] * (0.55 + 0.35 * heard.bands[Math.min(Math.floor(Math.abs(u) * 8), 7)] + 1.3 * hat * f.still * ((j + tick) & 1) + 0.3 * snare) * glare;
      lines[o] = px; lines[o + 1] = py; lines[o + 2] = -STAGE + (high ? 9 : 7); lines[o + 3] = 0;
      lines[o + 4] = x / d; lines[o + 5] = y / d; lines[o + 6] = z / d; lines[o + 7] = 0;
      lines[o + 8] = tone[0] * much; lines[o + 9] = tone[1] * much; lines[o + 10] = tone[2] * much; lines[o + 11] = y < 0 ? Math.min(110, (py / -y) * d) : 110;
    }
    const calmly = clamp(now.hush * 1.3) * (1 - T), wide = show.sheets * (1 - black) * curtain * Math.max(calmly * 0.9, rising ? 0.25 * (1 - T) : 0, play.laser === 0 && s.mood !== "low" ? 0.5 : 0, after ? 0.6 : 0) * f.still;
    for (let p = 0; p < SHEETS; p++) {
      const [px, py] = S.projectors[p], side = Math.sign(px), high = py > 10, o = 16 * p, tilt = (high ? -0.26 : 0.10) + 0.085 * Math.sin(sweep + p * 1.7), mid = -side * (0.3 + 0.25 * Math.sin(sweep * 0.7 + p)), half = 0.3 + 0.35 * open, tone = tones[(p >> 1) % 3];
      const on = wide * (p < 2 ? 1 : p < 4 ? clamp(2 * I - 0.4) : clamp(calmly * 1.5)) * 0.34 * (0.7 + 0.5 * heard.mid + 0.4 * kick);
      fans[o] = px; fans[o + 1] = py; fans[o + 2] = -STAGE + 8; fans[o + 3] = p;
      fans[o + 4] = Math.sin(mid - half); fans[o + 5] = tilt; fans[o + 6] = Math.cos(mid - half); fans[o + 7] = 68;
      fans[o + 8] = Math.sin(mid + half); fans[o + 9] = tilt + 0.02; fans[o + 10] = Math.cos(mid + half); fans[o + 11] = 0;
      fans[o + 12] = tone[0] * on; fans[o + 13] = tone[1] * on; fans[o + 14] = tone[2] * on; fans[o + 15] = 0;
    }
  };
  const frameAt = [0, 13, -STAGE + 1, 4], sides = [0.5, 0.5];
  let swarmA = 3, swarmB = 3, gather = 0;
  let hats = 0, opened = 0, snareFlip = 0, shapeA = 0, shapeB = 0, reshape = 0;

  // where you are: every change goes through three slow steps, so the view never jumps or jerks
  const wanted = new Float32Array(5), steps = [0, 1, 2].map(() => new Float32Array(5));
  let roam = 0, roaming = 0, arrived = false;
  // You may take the view into your hand: it circles the middle of the floor and looks at the stage, as far to one side
  // as to the other. Left alone it glides back
  const AROUND_ = [0, 8, -24], SIDE = 0.95, HIGH = 0.80, BACK_S = 5, HOME_S = 4.5, hand = { mode: 0, t: 0, alone: 0, held: false, far: 0, goal: [0, 0], at: [0, 0], mid: [0, 0], aim: [0, 0, 0], eye: [0, 0, 0], look: [0, 0, 0] };  // (mode: 0 by itself, 1 in your hand, 2 on its way back)
  // The wheel's distance is yours alone and stays: 0 (near) to 1 (as far as it goes), kept from place to place
  // (wide: 0 on the ground to 1 out in space, where you may be farther off. It glides, as the place changes at once)
  const zoom = { on: false, goal: 0, mid: 0, at: 0 }, wide = [0, 0, 0], reach_ = () => [mix(18, 38, wide[2]), mix(92, 165, wide[2])], lowest = () => mix(2.6, 8, wide[2]);  // (over the heads, and over the ship's claws)
  const steer = (around_, up_, near_, holding) => {
    const h = hand, v = [0, 1, 2].map((k) => eye[k] - AROUND_[k]), far = Math.hypot(...v), [near, most] = reach_();
    if (near_) {
      if (!zoom.on) { const own = clamp(Math.log(far / near) / Math.log(most / near)); Object.assign(zoom, { on: true, goal: own, mid: own, at: own }); }
      zoom.goal = clamp(zoom.goal - (1.5 * near_) / Math.log(most / near));
    }
    if (h.mode !== 1) {
      if (!around_ && !up_) return true;
      const now_ = [Math.atan2(v[0], v[2]), Math.asin(clamp(v[1] / far, -1, 1))];
      Object.assign(h, { mode: 1, t: 0, far, goal: [...now_], mid: [...now_], at: [...now_], look: Array.from(look), aim: [0, clamp(look[1], 9, 20), -STAGE + 6] });
    }
    const g = h.goal;
    g[0] = clamp(g[0] + around_, -SIDE, SIDE); g[1] = clamp(g[1] + up_, Math.asin(clamp((lowest() + 0.4 - AROUND_[1]) / apart(h.far), -1, 1)), HIGH);
    h.held = holding; h.alone = 0;
    return true;
  };
  const apart = (own) => { const [near, most] = reach_(); return zoom.on ? near * (most / near) ** zoom.at : own; };
  // (within the ring of land that is painted around you)
  const within = () => { const x = eye[0], z = eye[2] + 12, k = mix(73, 180, wide[2]) / Math.hypot(x, z); if (k < 1) { eye[0] = x * k; eye[2] = z * k - 12; } };
  const steered = (dt) => {
    const h = hand;
    if (zoom.on) {
      zoom.mid = follow(zoom.mid, zoom.goal, dt, 0.08); zoom.at = follow(zoom.at, zoom.mid, dt, 0.08);
      const v = [0, 1, 2].map((k) => eye[k] - AROUND_[k]), k = apart(0) / Math.hypot(...v);
      for (let i = 0; i < 3; i++) eye[i] = AROUND_[i] + v[i] * k;
      const out = apart(0); eye[1] += (1 - wide[2]) * 0.36 * Math.max(out - 42, 0) * ease((out - 42) / 30);  // (from far off you look down on the crowd)
      eye[1] = Math.max(eye[1], lowest()); within();
    }
    if (!h.mode) return;
    h.t += dt;
    if (h.mode === 1) {
      h.goal.forEach((v, k) => { h.mid[k] = follow(h.mid[k], v, dt, 0.08); h.at[k] = follow(h.at[k], h.mid[k], dt, 0.08); });
      const [a, b] = h.at, far = apart(h.far), k = ease(h.t / 0.9);
      eye[0] = AROUND_[0] + far * Math.sin(a) * Math.cos(b); eye[1] = Math.max(AROUND_[1] + far * Math.sin(b), lowest()); eye[2] = AROUND_[2] + far * Math.cos(a) * Math.cos(b); within();
      for (let i = 0; i < 3; i++) look[i] = mix(h.look[i], h.aim[i], k);
      h.alone = h.held ? 0 : h.alone + dt;
      if (h.alone > BACK_S) Object.assign(h, { mode: 2, t: 0, eye: Array.from(eye), look: Array.from(look) });
      return;
    }
    const k = ease(ease(h.t / HOME_S));
    for (let i = 0; i < 3; i++) { eye[i] = mix(h.eye[i], eye[i], k); look[i] = mix(h.look[i], look[i], k); }
    if (h.t >= HOME_S) h.mode = 0;
  };
  const stand = (dt, f, s) => {
    const { I, T, still } = s, [x, y, z, side, ay] = VIEWS[still ? 0 : play.view], ax = 0.4 * side, aspect = f.W / f.H, tall = Math.max(1 / aspect - 0.75, 0), back = scene_.place?.from, shore = back ? 0 : 0.55 * show.water;  // (a place may be seen from farther off)
    viewed += dt * Math.min(f.turn, 1);
    close = follow(close, 0.6 * I + 1.2 * T, dt, 2);
    const X = back ? back.x * x : 0.9 * x, Y = back ? back.y[0] + back.y[1] * y : y + 1.8, Z = back ? back.z[0] + back.z[1] * z : 0.8 * z + 10, up_ = back ? back.up + 0.3 * (ay - 16) : ay;
    wanted.set([X, mix(Y, 4.2 + 0.2 * y, shore), mix(Z, 1.5 + 0.2 * z, shore) - 1.8 * close + mix(4, -3, wildness), ax, mix(up_, 0.62 * ay, shore) + 2 * inside + 2.5 * tall + (rockets.length > 2 ? 3 : 0)]);
    for (let k = 0; k < 3; k++) for (let i = 0; i < 5; i++) steps[k][i] = arrived ? follow(steps[k][i], k ? steps[k - 1][i] : wanted[i], dt, 2.6) : wanted[i];
    for (let k = 0; k < 3; k++) { const to = k ? wide[k - 1] : back ? 1 : 0; wide[k] = arrived ? follow(wide[k], to, dt, 1.2) : to; }
    arrived ||= !!scene_.name;  // (it stands where the first place wants it from the start)
    roaming = follow(roaming, still ? 0 : f.turn * (f.clock.paused ? 0.3 : 1), dt, 2);
    roam += dt * roaming * mix(0.65, 1.3, wildness);
    const at = steps[2], much = Math.min(roaming, 1);
    eye[0] = at[0] + much * (3.2 * Math.sin(roam * 0.121) + 0.6 * Math.sin(roam * 0.257 + 2)); eye[1] = at[1] + much * (0.8 * Math.sin(roam * 0.143 + 1) + 0.15 * Math.sin(roam * 0.31)); eye[2] = at[2] + much * 1.7 * Math.sin(roam * 0.097 + 3);
    look[0] = at[3] + much * 1.6 * Math.sin(roam * 0.089 + 1); look[1] = at[4] + much * 0.5 * Math.sin(roam * 0.083);
    steered(dt);
    const half = Math.min(Math.max(0.56, 0.60 / aspect), 1.15);
    kit.perspective(proj, 2 * Math.atan(half), aspect, 0.3, 400);
    kit.lookAt(cam, eye, look);
    frame.copyWithin(slot.was, slot.view, slot.view + 16);
    kit.multiply(view, proj, cam);
    frame.set(view, slot.view);
    vec("eye", eye[0], eye[1], eye[2], time);
    vec("right", cam[0], cam[4], cam[8], half * aspect);
    vec("up", cam[1], cam[5], cam[9], half);
    vec("ahead", -cam[2], -cam[6], -cam[10], f.W / Math.max(kit.canvas.clientWidth, 1));
  };

  // the crowd: each dances eight beats of one thing then another, all answer a build and a drop. Some join for a while
  // (BANDS), a hard drop may open a pit, in goa some play with toys
  const { signs, wear } = D.crowd;
  const dancers = Array.from({ length: D.crowd.count }, (_, i) => {
    const x = D.crowd.who[4 * i], z = D.crowd.who[4 * i + 1], toy = D.crowd.props.has.get(i), face = i ? (chance() < 0.16 ? chance() * TAU : Math.atan2(-0.8 * x, -STAGE - z) + (chance() - 0.5) * 1.3) : 0;
    return { from: 0, to: 0, on: 1, rate: [1, 1], shift_: [0, 0], walked: 0, walks: false, next: 0, face, at: face, late: (chance() - 0.5) * 0.10, own: chance() * 60, shift: Math.floor(chance() * 16), room: null, home: { x: 0, z: 0 }, hand: i && toy === undefined && chance() < 0.5 ? -1 : 1,
      wild: i > 0 && (z < -33.5 || (z > -11 && chance() < 0.45) || chance() < 0.06), toy: toy === undefined ? null : Object.values(TOYS)[toy][1].map((name) => dances.indexOf(name)), out: 0, stays: frac(0.618034 * i),
      x: 0, z: 0, vx: 0, vz: 0, high: 0, behind: 0, tied: 0, band: null, role: null, want: -1, sign: signs.signers.indexOf(i) + 1 };
  });
  const numbered = Object.fromEntries(Object.entries(STEPS).map(([name, list]) => [name, list.map((step_) => dances.indexOf(step_))])), known = (name) => dances.indexOf(name), MIX = known("mix"), WALK = known("walk"), DASH = known("dash"), STAGGER = known("stagger"), GAIT = { [WALK]: GAITS.walk, [DASH]: GAITS.dash, [STAGGER]: GAITS.stagger }, SWING = known("swing"), LONG = ["flip", "spin", "headspin"].map(known);
  const { who, moving, props } = D.crowd, any = (list) => list[Math.floor(chance() * list.length)], turnBy = (from_, to) => { const d = (to - from_) / TAU; return (d - Math.round(d)) * TAU; };
  let thin = 0, danced = 0, danceTo = null, bars = 0, stepping = 2, step_s = 0, fold = 1, called = "", meant = "", meantAt = 0, squat = false, bands = [], nextBand = 0, nextSail = 40 + 90 * Math.random(), playing = 0, pit = null, pitAgain = 0, asked = 0, rough = 0;
  const px = (i) => who[4 * i] + dancers[i].x, pz = (i) => who[4 * i + 1] + dancers[i].z;
  const seen_ = (i, room = 0) => { const x = px(i), z = pz(i), away = view[3] * x + view[7] * 1.2 + view[11] * z + view[15]; return away > 1 && Math.abs(view[0] * x + view[4] * 1.2 + view[8] * z + view[12]) < away + 2.5 - room; };
  const free = (i) => i > 0 && !dancers[i].band && !dancers[i].sign && !(dancers[i].toy && playing > 0) && moving[EACH * i + 5] > -1;
  const nearest = (x, z, reach, n) => { const list = []; for (let i = 1; i < dancers.length; i++) { const d = Math.hypot(px(i) - x, pz(i) - z); if (d < reach && free(i)) list.push([d, i]); } return list.sort((p, q) => p[0] - q[0]).slice(0, n).map(([, i]) => i); };
  // dancing together: how many, how far off they come from, how long. A role: where (from the middle), facing, dance,
  // height
  const BANDS = {
    five: { most: 2, reach: 3.0, beats: 16, role: (k) => ({ x: 0, z: k ? 0.47 : -0.47, face: k ? Math.PI : 0, dance: "five", hand: 1 }) },
    swing: { most: 2, reach: 3.0, beats: 16, role: (k, n, beat) => { const a = (TAU * beat) / 4 + k * Math.PI; return { x: 0.27 * Math.cos(a), z: -0.27 * Math.sin(a), face: a + Math.PI, dance: "swing", hand: 1, tied: true }; } },
    ring: { most: 9, least: 5, reach: 5.2, beats: 32, role: (k, n, beat) => { const a = (TAU * (k - 1)) / (n - 1); return k ? { x: 1.75 * Math.sin(a), z: 1.75 * Math.cos(a), face: a + Math.PI, dance: "cheer" } : { x: 0, z: 0, face: Math.PI + 0.5 * Math.sin(beat * 0.2), list: "solo" }; } },
    crew: { most: 5, least: 3, reach: 3.8, beats: 32, role: (k) => ({ x: [0, -1.1, 1.1, -2.1, 2.1][k], z: [0, 0.7, 0.7, 1.4, 1.4][k], face: Math.PI, list: "crew", hand: 1, same: true }) },
    // (row: whoever stands beside them decides how they hold on. on: what carries them, so their height follows its size.
    // behind: how far behind their place they climb up and get down)
    arms: { most: 6, least: 3, reach: 4.2, beats: 30, row: true, role: (k, n, beat, age, sails, own) => { const u = k - (n - 1) / 2; return { x: 0.60 * u + 0.02 * Math.sin(own * 9 + k * 2.3), z: 0.10 * Math.sin(own * 40) * u * u * (4 / n) + 0.04 * Math.sin(own * 7 + k * 1.9), face: Math.PI + 0.06 * Math.sin(own * 5 + k * 3.1), hand: 1 }; } },
    ride: { most: 2, least: 2, reach: 3.0, beats: 44, top: 1, role: (k) => ({ x: 0, z: k ? 0.10 : 0, face: Math.PI, dance: k ? "ride" : "bear", hand: 1, on: k ? "shoulders" : "", behind: k ? 0.6 : 0, same: true }) },
    surf: { most: 7, least: 7, reach: 6.0, beats: 32, top: 0, role: (k, n, beat, age) => (k ? { x: (k % 2 ? -1 : 1) * 0.40, z: 0.72 - 0.72 * Math.floor((k - 1) / 2), face: Math.PI, dance: "carry", same: true } : { x: 0, z: 0.05 + 0.22 * Math.sin(age * 0.22), face: 0, dance: "surf", hand: 1, on: "hands", same: true }) },
    // (someone in a blown-up boat or on a unicorn, over the others' hands)
    sail: { most: 7, least: 7, reach: 7.5, beats: 56, top: 0, role: (k, n, beat, age, sails) => (k ? { x: (k % 2 ? -1 : 1) * 0.52, z: 1.05 - 1.05 * Math.floor((k - 1) / 2), face: Math.PI, dance: "carry" } : { x: 0, z: sails === "unicorn" ? 0.85 : 0.25, face: Math.PI, dance: sails === "unicorn" ? "ride" : "sit", hand: 1, high: SAIL - (sails === "unicorn" ? 0.03 : 0.42) }) },
  };
  const near_ = (spots, x, z, reach) => spots.some((spot) => Math.hypot(spot[0] - x, spot[1] - z) < reach);
  const together = (call) => {
    if (danced < nextBand) return;
    nextBand = danced + 1;
    const lively = call !== "low" && call !== "build", most = Math.round((lively ? 16 : 7) * mix(0.5, 1, fine));
    const sails = lively && danced > nextSail && show.water < 0.4 && fine > 0.45;
    if ((bands.length >= most && !sails) || pit) return;
    const i = 1 + Math.floor(chance() * (dancers.length - 1));
    if (!free(i) || !seen_(i, 3) || (sails && Math.abs(px(i)) > 12) || pz(i) < (sails ? -20 : -34) || Math.min(eye[2], 16) - pz(i) > (sails ? 24 : 34)) return;
    const name = sails ? "sail" : !lively ? any(["arms", "arms", "ride"]) : any(["five", "five", "swing", "ring", "crew", "crew", "arms", "arms", "ride", ...(rough > 0.4 && call !== "mid" ? ["surf", "surf"] : [])]), kind = BANDS[name];
    const list = nearest(px(i), pz(i), kind.reach, (kind.least || 2) + Math.floor(chance() * (kind.most - (kind.least || 2) + 1)));
    if (list.length < (kind.least || 2)) return;
    if (sails) nextSail = danced + 260 + 200 * chance();
    const band = { kind, list, x: list.reduce((sum, m) => sum + px(m), 0) / list.length, z: list.reduce((sum, m) => sum + pz(m), 0) / list.length, from: danced, until: danced + kind.beats * (sails ? 1 : 0.75 + 0.5 * chance()), own: chance(), hold: known(any(lively ? ["arms", "armskick", "armsway"] : ["armsway"])), turn: name === "five" || name === "swing" ? Math.atan2(px(list[1]) - px(list[0]), pz(list[1]) - pz(list[0])) : 0, step: -1, next: 0, sails: sails ? (chance() < 0.5 ? "unicorn" : "dinghy") : "" };
    const c = Math.cos(band.turn), d = Math.sin(band.turn), spots = list.map((_, k) => { const { x, z, behind = 0 } = kind.role(k, list.length, 0, 0, "", band.own); return [band.x + c * x + d * (z + behind), band.z - d * x + c * (z + behind)]; });
    if (bands.some((other) => other.spots.some((spot) => near_(spots, ...spot, 0.8))) || dancers.some((_, j) => j && !dancers[j].band && !free(j) && near_(spots, px(j), pz(j), 0.8))) return;  // (no group dances in another, nor around a sign)
    band.spots = spots;
    if (name === "arms") list.sort((p, q) => px(p) - px(q));
    list.forEach((m, k) => { Object.assign(dancers[m], { band, role: k, next: danced }); });
    bands.push(band);
    for (let i = 1; i < dancers.length; i++) if (free(i) && near_(spots, px(i), pz(i), 0.85)) {  // (whoever stands where they will dance makes room)
      const away = Math.atan2(px(i) - band.x, pz(i) - band.z), ex = Math.sin(away), ez = Math.cos(away); let out = 0.1;
      while (near_(spots, px(i) + ex * out, pz(i) + ez * out, 0.9)) out += 0.1;
      dancers[i].room = { x: dancers[i].x + ex * out, z: dancers[i].z + ez * out, until: band.until };
    }
  };
  // Nobody leaves on a common beat: each lets go in their own time, dances on where they are and walks home later. A row
  // opens from its ends, who is carried comes down first
  const let_go = (i, stay) => { const p = dancers[i]; Object.assign(p, { band: null, role: null, there: false, tied: 0, next: danced + 0.4 * chance(), room: { x: p.x, z: p.z + p.behind, until: danced + stay } }); };
  const leave = (band) => { for (const i of band.list) if (dancers[i].band === band) let_go(i, 0.5 + 9 * chance()); };
  const ending = (band, soon) => {
    const { kind, list } = band, pace_ = soon ? 0.4 : 1;
    if (!band.goes) {
      band.goes = new Map(); let at = danced; if (band.up) band.until = Math.min(band.until, danced + 3);  // (the boat sinks as they get out)
      if (kind.row) { let a = 0, b = list.length - 1; while (b - a > 1) { band.goes.set(chance() < 0.5 ? list[a++] : list[b--], at); at += (0.8 + 3.2 * chance()) * pace_; } for (; a <= b; a++) band.goes.set(list[a], at); }
      else if (kind.top !== undefined) list.forEach((m, k) => band.goes.set(m, k === kind.top ? at : at + 3.6 + 5 * chance() * pace_));
      else { const both = list.length < 3 ? 0.3 : 7; for (const m of list) band.goes.set(m, at + both * chance() * pace_); }
    }
    for (const [m, at] of band.goes) if (danced >= at && dancers[m].band === band) let_go(m, 0.5 + 9 * chance());
    return list.some((m) => dancers[m].band === band);
  };
  // the pit: a hard build makes room, a drop as hard as promised sends them into each other and round in a circle
  const PIT = 3.5, HELD = 1.97;  // (metres. HELD: how high hands hold someone)
  const open_ = () => {
    const place_ = () => { const z = clamp(Math.min(eye[2], 16) - 17 - 5 * chance(), -30, -8); return [clamp(eye[0] + ((look[0] - eye[0]) * (eye[2] - z)) / Math.max(eye[2] - look[2], 1) + (chance() - 0.5) * 8, -18, 18), z]; };
    const at = Array.from({ length: 12 }, place_).find(([x, z]) => signs.signers.every((i) => Math.hypot(px(i) - x, pz(i) - z) > PIT + 1.2) && bands.every((band) => !band.sails || Math.hypot(band.x - x, band.z - z) > 12));  // (not around a sign, nor under a boat)
    if (!at) return;
    const [x, z] = at;
    for (const band of bands) if (band.list.some((i) => Math.hypot(px(i) - x, pz(i) - z) < 10)) { leave(band); band.until = 0; }
    const list = nearest(x, z, 11, 52);
    if (list.length < 24) return;
    pit = { list, x, z, inner: Math.min(24, Math.round(list.length * 0.5)), rage: false, until: danced + 40, way: chance() < 0.5 ? -1 : 1 };
    list.forEach((m, k) => { Object.assign(dancers[m], { band: pit, role: k, next: danced, goal: 0, gx: 0, gz: 0 }); });
  };
  const inPit = (p, i, dt) => {
    const k = p.role, ox = px(i) - pit.x, oz = pz(i) - pit.z, r_ = Math.hypot(ox, oz) || 0.01, ux = ox / r_, uz = oz / r_;
    if (!pit.rage || k >= pit.inner) {
      const want = PIT + 0.55 + (k < pit.inner ? 0.25 : 0.75) * (1 + 0.6 * Math.sin(p.own)), go = Math.abs(want - r_) < 0.12 ? 0 : clamp((want - r_) * 2.5, -2, 2);
      p.vx = follow(p.vx, ux * go, dt, 0.15); p.vz = follow(p.vz, uz * go, dt, 0.15);
      p.aim = Math.atan2(-ux, -uz);
      return;
    }
    const round = Math.floor((danced - pit.from) / 8) % 3 === 1;
    if (round) {
      const go = 3.3, in_ = (2.1 + 0.5 * Math.sin(p.own) - r_) * 2;
      p.vx = follow(p.vx, pit.way * -uz * go + ux * in_, dt, 0.25); p.vz = follow(p.vz, pit.way * ux * go + uz * in_, dt, 0.25);
      p.aim = Math.atan2(p.vx, p.vz);
    } else {
      if (danced >= p.goal) { const a = chance() * TAU, d = 2.7 * Math.sqrt(chance()); p.gx = d * Math.cos(a); p.gz = d * Math.sin(a); p.goal = Math.floor(danced) + 1 + Math.floor(chance() * 2); p.vx += (p.gx - ox) * 1.1; p.vz += (p.gz - oz) * 1.1; }
      p.vx = follow(p.vx, (p.gx - ox) * 1.4, dt, 0.35); p.vz = follow(p.vz, (p.gz - oz) * 1.4, dt, 0.35);
      if (Math.hypot(p.vx, p.vz) > 0.5) p.aim = Math.atan2(p.vx, p.vz) + (Math.cos(Math.atan2(p.vx, p.vz) - p.at) < -0.5 ? Math.PI : 0);
    }
    if (r_ > PIT) { const out = p.vx * ux + p.vz * uz; if (out > 0) { p.vx -= 1.7 * out * ux; p.vz -= 1.7 * out * uz; } p.vx -= ux * (r_ - PIT) * 6 * dt; p.vz -= uz * (r_ - PIT) * 6 * dt; }
    const v = Math.hypot(p.vx, p.vz); if (v > 4) { p.vx *= 4 / v; p.vz *= 4 / v; }
  };
  const collide = () => {  // no two in one place: those who meet bounce off
    const { list } = pit;
    for (let a = 0; a < list.length; a++) for (let b = a + 1; b < list.length; b++) {
      const p = dancers[list[a]], q = dancers[list[b]], dx = px(list[b]) - px(list[a]), dz = pz(list[b]) - pz(list[a]), d = Math.hypot(dx, dz) || 0.01;
      if (d > 0.68) continue;
      const ux = dx / d, uz = dz / d, push = 0.25 * (0.68 - d), hit = (p.vx - q.vx) * ux + (p.vz - q.vz) * uz;
      p.x -= ux * push; p.z -= uz * push; q.x += ux * push; q.z += uz * push;
      if (hit > 0 && pit.rage) { p.vx -= 0.85 * hit * ux; p.vz -= 0.85 * hit * uz; q.vx += 0.85 * hit * ux; q.vz += 0.85 * hit * uz; }
    }
  };
  const beat_ = (p, k, late) => { const at = p.rate[k] ? (danced + late + p.shift_[k]) * p.rate[k] : p.walked; return ((at % COUNT) + COUNT) % COUNT; };
  const dance = (dt, f, s) => {
    const { I, T, still } = s, mood = wildness < 0.15 && s.mood === "high" ? "mid" : s.mood, paused = f.clock.paused, asked_ = held || pace;
    // their own clock: it runs evenly and only leans towards the beat, so nobody jumps when the ear changes its mind
    // about bar or tempo. `bars`: from it to the bar
    if (danceTo !== song) { danceTo = song; step_s = 0; }
    fold = step_s && step_s < 3.05 && Math.abs((2 * asked_) / step_s - 1) < 0.08 ? 2 : 1;
    if (fold === 1) step_s = asked_;
    stepping = follow(stepping, paused ? 0.5 : step_s, dt, 0.4);
    const beats = dt * stepping, off = pos * fold + 0.035 * stepping - danced;  // (a pose lands as its beat sounds: feel.js, LAG)
    danced += beats + (paused ? 0 : clamp((off - Math.round(off)) * (1 - Math.exp(-dt / 0.2)), -0.35 * beats, 0.35 * beats));
    if (!paused) bars = ((Math.round(off) % 16) + 16) % 16;
    if (held && ready >= dances.length && Math.abs(step_s * taught - 1) > 0.05) { taught = 1 / step_s; ready = 0; lessons.stop(); lessons = beside(FESTIVAL, dances.map((name, i) => [name, "lesson", name, taught, rates[i]])); }
    const heard_ = paused || still ? "low" : wildness < 0.15 ? (I < 0.5 || now.hush > 0.4 ? "low" : "mid") : now.dropped || (sinceDrop < 7 && show.jump > 0.1) ? "drop" : T > (called === "build" ? 0.2 : 0.35) ? "build" : I < (called === "low" ? 0.34 : 0.28) || now.hush > (called === "low" ? 0.42 : 0.55) || show.water > 0.5 ? "low" : mood === "mid" ? "mid" : "high";
    if (heard_ !== meant) { meant = heard_; meantAt = danced; }
    const call = !called || heard_ === "drop" || heard_ === "build" || paused || still || Math.abs(danced - meantAt) > 4 ? heard_ : called;  // (one loud bar in a quiet part changes nobody's mind)
    const rush = call !== called && (call === "drop" || called === "low" || call === "low"), turnOff = show.water > 0.45, own = numbered[lead] && show.jump > 0.1 ? numbered[lead] : null, barred = danced + bars;
    called = call;
    rough = follow(rough, { hard: 1, rock: 1, bass: 0.9, rave: 0.7, techno: 0.35 }[lead] || 0, dt, 1);
    playing = follow(playing, lead === "psy" && !still && !turnOff ? 1.02 : -0.02, dt, 0.8);
    // everybody down near the end of some builds, up with the drop
    if (call !== "build") squat = false; else if (!squat && T > 0.6 && show.jump > 0.2 && pick(now.seed + section, 3) === 0) { squat = true; for (const p of dancers) p.next = Math.min(p.next, danced + chance()); }
    if (!still && !paused) together(call);
    if (rough > 0.5 && !still) {
      if (T < 0.2 && sinceDrop > 4) asked = 0;
      if (!pit && danced > pitAgain && T > 0.5 && asked < 1) { asked = 1; if (chance() < 0.5) open_(); }
      if (sinceDrop < 1.5 && now.drop > HARD && I > 0.6 && (!pit || !pit.rage)) {
        if (!pit && danced > pitAgain && asked < 2) { asked = 2; if (chance() < 0.6) open_(); }
        if (pit) Object.assign(pit, { rage: true, from: Math.floor(danced), until: danced + 40 });
      }
    }
    if (pit && (danced > pit.until || pit.until - danced > 60 || call === "low" || turnOff || (!pit.rage && sinceDrop > 1.5 && call === "drop"))) { leave(pit); pitAgain = danced + 160; pit = null; }
    bands = bands.filter((band) => (band.goes || danced >= band.until - (band.up ? 3 : 0) || band.until - danced > 60 || squat ? ending(band, squat) : true));
    for (const band of bands) if (danced >= band.next) { band.next = (Math.floor(danced / 8) + 1) * 8; band.step = any(numbered.crew); band.solo = any(numbered.solo); }
    if (pit) collide();
    if (fine < 0.5 || light_) thin = Math.min(thin + dt * 0.03, Math.max(thin, light_ ? 0.5 : 0.33));  // (on a slow card some leave, one by one. They do not come back, or the crowd would blink with its speed)
    for (let i = 0; i < dancers.length; i++) {
      const p = dancers[i], o = EACH * i, { band } = p;
      let step_ = -1, aim = p.face + (i ? 0.35 * Math.sin(roam * 0.23 + p.own) + 0.15 * Math.sin(roam * 0.51 + p.own * 2) : 0), hand = p.hand, high = 0, late = p.late, quickly = false;
      const toyful = p.toy && playing > 0.5 && !band;
      if (rush) p.next = Math.min(p.next, danced + (call === "drop" ? 0 : call === "low" ? 1 + 13 * chance() : 1 + 7 * chance()));
      const over = danced >= p.next || p.next - danced > 24, own_ = (p.wild || (wildness > 0.85 && i % 3 === 0 && i > 0)) && call !== "low" && call !== "build";
      const long = (own_ ? 8 : 16) * (stepping < 1.7 ? 0.5 : 1);  // (they stay with a dance for four seconds or more, and no two rows change together)
      if (over) p.next = (Math.floor((barred - p.shift) / long) + 1) * long + p.shift - bars;
      if (band && band === pit) {
        inPit(p, i, dt);
        p.x += p.vx * dt; p.z += p.vz * dt;
        aim = p.aim; quickly = true;
        const inner = pit.rage && p.role < pit.inner, runs = inner && Math.floor((danced - pit.from) / 8) % 3 === 1;
        const v = Math.hypot(p.vx, p.vz);
        if (runs || v > (inner ? 0.6 : 0.35) * (p.walks ? 0.6 : 1)) { step_ = !inner ? WALK : v > (p.want % dances.length === DASH ? 1.9 : 2.4) ? DASH : STAGGER; p.walks = true; } else if (over || p.want < 0 || p.walks) { step_ = any(numbered[inner ? "pit" : "rim"]); p.walks = false; }
      } else {
        if (p.room && (danced > p.room.until || p.room.until - danced > 60)) { const taken = band ? null : bands.find((other) => danced < other.until && near_(other.spots, who[4 * i], who[4 * i + 1], 0.7)); if (taken) p.room.until = taken.until; else p.room = null; }  // (who comes home to a group waits)
        let { x: gx, z: gz } = p.room || p.home;
        if (band) {
          const { kind, list } = band, role = kind.role(p.role, list.length, (danced - band.from) * rates[SWING], danced - band.from, band.sails, band.own), c = Math.cos(band.turn), d = Math.sin(band.turn);
          gx = band.x + c * role.x + d * role.z - who[4 * i]; gz = band.z - d * role.x + c * role.z - who[4 * i + 1];
          aim = role.face + band.turn; hand = role.hand || hand; high = role.high || 0; if (role.same) late = 0;
          step_ = kind.row ? -1 : role.list === "crew" ? band.step : role.list ? band.solo : known(role.dance);
          p.there = !p.walks && Math.hypot(gx - p.x, gz - p.z) < 0.3;
          if (kind.row) {
            const by = (k) => k >= 0 && k < list.length && dancers[list[k]].band === band && dancers[list[k]].there, more = by(p.role + 1), less = by(p.role - 1);
            step_ = !p.there || !(more || less) ? known("cheer") : more && less ? band.hold : known(`${dances[band.hold]}end`);
            if (more !== less) hand = more ? 1 : -1;
            late *= 0.5;
          }
          if (role.on === "hands") { let sum = 0; for (const m of list) if (m !== i) sum += who[4 * m + 2]; high = (HELD * sum) / (list.length - 1) - 0.81 * who[4 * i + 2]; }
          else if (role.on) high = 1.435 * who[4 * list[0] + 2] + 0.10 - 0.885 * who[4 * i + 2];
          if (role.tied) {  // (they take each other by the arm, then hold on)
            p.tied = Math.hypot(gx - p.x, gz - p.z) < 0.5 ? Math.min(p.tied + dt / 1.2, 1) : 0;
            if (p.tied) { const slow = 0.06 / ease(0.3 + 0.7 * p.tied); p.x = follow(p.x, gx, dt, slow); p.z = follow(p.z, gz, dt, slow); }
          }
          if (high) {  // (who is carried walks there, climbs up once the others stand, and only then takes the pose)
            const up_ = clamp(p.high / high) ** 2; p.behind = role.behind || 0;
            gx += d * p.behind * (1 - up_); gz += c * p.behind * (1 - up_);
            if (p.high < 0.02 && (Math.hypot(gx - p.x, gz - p.z) > 0.3 || (band.sails ? !(danced > band.up + 3) : list.some((m) => m !== i && !dancers[m].there)))) { high = 0; step_ = known("cheer"); }
          }
        } else if (over) step_ = i === 0 ? MIX : toyful ? any(p.toy) : any(squat ? numbered.crouch : call === "build" || call === "drop" || call === "low" ? (own_ && call === "drop" ? numbered.wild : numbered[call]) : own_ ? numbered.wild : own && (call === "high" || chance() < 0.5) ? own : numbered[call]);
        if (!band && p.behind) { if (p.high < 0.02) p.behind = 0; else if (Math.hypot(gx - p.x, gz - p.z) > 0.25) high = p.high; }  // (off the shoulders to behind them, then down)
        // they walk and look where they go
        const dx = gx - p.x, dz = gz - p.z, far = Math.hypot(dx, dz), walks = i > 0 && far > (p.walks ? 0.06 : 0.3) && p.high < 0.02 && !high, go = walks || high || p.high > 0.02 ? Math.min(far * 2.2 + (walks ? 0.15 : 0), 1.5) : 0;  // (nobody slides: a small side step is not worth it)
        let tx = far > 1e-3 ? (dx / far) * go : 0, tz = far > 1e-3 ? (dz / far) * go : 0;
        if (walks) {
          const ux = dx / far, uz = dz / far;
          let aside = 0;
          if (far > 0.8) for (let j = 1; j < dancers.length; j++) { const ex = px(j) - px(i), ez = pz(j) - pz(i), ahead = ex * ux + ez * uz, off = ex * uz - ez * ux; if (ahead > 0.02 && ahead < 1 && Math.abs(off) < 0.6) aside += (off > 0.05 ? -1 : 1) * (0.65 - Math.abs(off)) * 3; }
          aside = clamp(aside, -1.6, 1.6) * go; tx += aside * uz; tz -= aside * ux;
          const v = Math.hypot(tx, tz) || 1, slow = Math.min(go / v, 1) * clamp(Math.cos(Math.atan2(tx, tz) - p.at) * 1.4 - 0.3);
          aim = Math.atan2(tx, tz); tx *= slow; tz *= slow;
        }
        p.vx = follow(p.vx, tx, dt, 0.2); p.vz = follow(p.vz, tz, dt, 0.2);
        p.x += p.vx * dt; p.z += p.vz * dt;
        if (walks) { step_ = WALK; quickly = true; p.walks = true; }
        else if (p.walks) { p.walks = false; if (step_ < 0) step_ = any(numbered[call] || numbered.mid); }
        if (band?.sails) { if (!band.up && (danced - band.from > 14 || (danced - band.from > 2 && band.list.every((m) => m === i || !dancers[m].walks)))) { band.up = danced; band.until = danced + 52; } }
      }
      if (p.sign && sizes[4 * p.sign - 4] > 0) step_ = known("sign");
      if (step_ >= 0) { p.want = (step_ < known_ ? step_ : Math.floor(chance() * 8)) + (hand < 0 ? dances.length : 0); if (own_ && over && LONG.includes(step_)) p.next += 4; }
      if (p.want >= 0 && p.on >= 1 && p.want !== p.to) {
        p.from = p.to; p.to = p.want; p.on = 0;
        p.rate[0] = p.rate[1]; p.shift_[0] = p.shift_[1];
        const next = p.to % dances.length;
        p.rate[1] = GAIT[next] ? 0 : rates[next]; p.shift_[1] = band || call === "drop" ? bars : -Math.round(danced);
      }
      p.on = Math.min(p.on + dt / (call === "drop" || quickly ? 0.28 : 0.55), 1);
      const gait = GAIT[p.want % dances.length] || GAITS.walk;
      p.walked = (p.walked + (2 * dt * gait.stands * (p.vx * Math.sin(p.at) + p.vz * Math.cos(p.at))) / gait.long / who[4 * i + 2] + 80) % 8;
      p.high = follow(p.high, high, dt, 0.35);
      p.at += turnBy(p.at, aim) * (1 - Math.exp(-dt / (quickly ? 0.14 : 0.3)));
      p.out = p.toy ? follow(p.out, toyful ? 1 : 0, dt, 0.25) : 0;
      const unseen = !seen_(i) || (i > 0 && !band && !p.sign && p.stays < thin);  // (no work for whom the picture does not show)
      moving[o] = p.from; moving[o + 1] = p.to; moving[o + 2] = ease(p.on); moving[o + 3] = beat_(p, 0, late); moving[o + 9] = beat_(p, 1, late);
      moving[o + 4] = p.at; moving[o + 5] = unseen ? -99 : i ? p.high : 4.1;
      moving[o + 6] = p.x; moving[o + 7] = p.z; moving[o + 8] = p.out;
    }
    for (const some of [...(playing > 0 ? [props] : []), wear, signs]) some.holders.forEach((i, k) => some.moving.set(moving.subarray(EACH * i, EACH * (i + 1)), EACH * k));
  };

  const form = new Float32Array(4), place = new Float32Array(4), drawn = new Float32Array(4), kinds = new Float32Array(4);
  const shape = (dt, f, s) => {
    const { I, T } = s, calmer = 1 - 0.72 * ease(inside), twist = f.spiral * calmer, quick = show.quick * now.temper.speed;
    planes[0] += dt * twist * quick * (0.10 + 0.55 * heard.bands[1] * heard.low + 0.45 * snare * show.sharp * (1 - T) + 0.9 * burst + 0.6 * T);
    planes[1] += dt * twist * quick * (0.07 + 0.35 * heard.mid + 0.6 * burst);
    planes[2] += dt * twist * quick * (0.05 + 0.40 * heard.lead);
    planes[3] += dt * twist * quick * 0.06 * (1 + 3 * T);
    planes[4] += dt * f.turn * calmer * quick * (0.10 + 0.25 * heard.mid + 0.4 * T);
    { const to = (jolted - turnedBy) * (1 - Math.exp(-dt / 0.045)); turnedBy += to; planes[0] += to * f.spiral; planes[3] += 0.5 * to * f.spiral; }  // (a step on every beat)
    if (morph > 0 && morph < 1) { morph = Math.min(morph + (dt * pace) / 6, 1); if (morph >= 1) { kindA = kindB; morph = 0; } }
    turned(turnNow, planes);
    pastRow += dt * 40;
    while (pastRow >= 1) { pastRow -= 1; pastAt = (pastAt + 1) % 64; past.set(turnNow, 16 * pastAt); }
    turns.set(turnNow, 0);
    const gap = 1 + Math.round(2 * show.sharp + 2 * burst);
    for (let j = 1; j < ECHOES; j++) turns.set(past.subarray(16 * ((pastAt - j * gap + 640) % 64), 16 * ((pastAt - j * gap + 640) % 64) + 16), 16 * j);
    const d = ease(inside), [hx, hy, hz, big] = S.figure, size = big * (1 + 0.17 * jolt * (1 - 0.4 * T) + 0.05 * heard.low) * (1 - 0.34 * ease(T)) * (1 + 0.10 * now.drop + 0.22 * burst), far = Math.hypot(look[0] - eye[0], look[1] - eye[1], look[2] - eye[2]) || 1, ahead_ = [0, 1, 2].map((i) => eye[i] + (24 * (look[i] - eye[i])) / far);
    frameAt[0] = mix(hx, ahead_[0], d); frameAt[1] = mix(hy, Math.max(ahead_[1], 9), d); frameAt[2] = mix(hz, ahead_[2], d); frameAt[3] = mix(size, 4.1 * (1 + 0.08 * jolt), d);  // (in a break it comes near, but never over the whole picture)
    place.set(frameAt);
    form[0] = morph; form[1] = clamp(1.1 - 1.2 * show.sharp * (0.5 + 0.5 * Math.sin(sweep)) + d); form[2] = mix(1.36 - 0.08 * heard.low - 0.06 * burst + 0.3 * T, 1.26, d); form[3] = 0.6 * burst * burst + 0.12 * jolt * (1 - T);
    drawn[0] = (0.75 + 0.45 * I + 0.35 * jolt) * (1 - black) * mix(star.figure, 1, d) * now.temper.glow; drawn[1] = mix(1.6, 0.55, Math.sqrt(clamp(counts[kindB] / 700))) * (1 + 0.4 * kick * (1 - T)); drawn[2] = clamp(0.35 + 0.5 * I + burst); drawn[3] = clamp(0.15 * snare * (1 - T) + 0.55 * T + 0.6 * burst);
    kinds[0] = kindA; kinds[1] = counts[kindA]; kinds[2] = kindB; kinds[3] = counts[kindB];
  };
  const turnNow = new Float32Array(16);

  // the sound as the shaders read it: a row each 1/60 s
  const hear = (dt) => {
    scroll = Math.min(scroll + dt * 60, 8);
    let l = 0, r = 0;
    for (let i = 0; i < heard.left.length; i += 4) { l += heard.left[i] * heard.left[i]; r += heard.right[i] * heard.right[i]; }
    const both = l + r;
    sides[0] = follow(sides[0], both > 1e-7 ? l / both : 0.5, dt, 0.15); sides[1] = 1 - sides[0];
    for (let c = 0; c < 64; c++) { rows[4 * c] = heard.levels[c]; rows[4 * c + 1] = heard.struck[c]; }
    rows.set([kick, snare, hat, heard.loud, clamp((heard.leadAt - 20) / 34), heard.lead * (1 - black), heard.low, heard.mid], 256);
    gl.activeTexture(gl.TEXTURE7);
    gl.bindTexture(gl.TEXTURE_2D, soundSheet);
    while (scroll >= 1) { scroll -= 1; head = (head + 1) % ROWS; gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, WIDTH, 1, gl.RGBA, gl.FLOAT, rows); }
    gl.activeTexture(gl.TEXTURE8);
    gl.bindTexture(gl.TEXTURE_2D, waveSheet);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, 256, 1, gl.RG, gl.FLOAT, heard.wave);
  };
  // the song's colours as light: purer than on the page, whiter in a build or a pale show
  const colour = () => {
    const p = now.palette, drain = clamp(0.75 * building * building + 0.25 * show.pale);
    [p.a, p.b, p.c, p.hot, p.lead].forEach((c, k) => {
      const grey = 0.3 * c[0] + 0.55 * c[1] + 0.15 * c[2], pure = k === 3 ? 1 : 1.35, gold = clamp(1.4 * (Math.min(c[0], c[1]) - c[2]));  // (a yellow leans to gold, a purer one turns lime)
      for (let i = 0; i < 3; i++) tones[k][i] = Math.max(mix((grey + pure * (c[i] - grey)) * (i === 1 && k !== 3 ? 1 - 0.22 * gold : 1), grey * 0.9 + 0.1 * p.hot[i], k === 0 ? 0.6 * drain : drain), 0);
    });
    const bright = (t) => 0.21 * t[0] + 0.72 * t[1] + 0.07 * t[2], pale = clamp((Math.min(bright(tones[0]), bright(tones[1])) - 0.5) * 3);
    for (let k = 0; k < 5; k++) for (let i = 0; i < 3; i++) tones[k][i] *= 1 - 0.4 * pale;  // (every beat all in white would be a flash)
    for (let k = 0; k < 3; k++) {  // (a pale colour lights more than a deep one, so it is dimmed)
      const t = tones[k], much = Math.min(1, (0.45 - 0.17 * pale) / Math.max(bright(t), 1e-3));
      for (let i = 0; i < 3; i++) t[i] *= much;
    }
    // colours that lie close together get company that suits them: the second a step towards blue and deeper, the third
    // pale. So one hue still has depth, and stays what the show is about
    const hue = (t) => Math.atan2(1.732 * (t[1] - t[2]), 2 * t[0] - t[1] - t[2]), away = (k) => Math.abs(Math.atan2(Math.sin(hue(tones[k]) - hue(tones[0])), Math.cos(hue(tones[k]) - hue(tones[0])))), alike = clamp((0.85 - Math.max(away(1), away(2))) / 0.45);
    if (alike > 0) {
      const h = hue(tones[0]), way_ = Math.max(0.55 - away(1), 0) * alike * (Math.sin(hue(tones[1]) - h || Math.sin(4.19 - h)) >= 0 ? 1 : -1), t = [...tones[1]], grey = (t[0] + t[1] + t[2]) / 3, c = Math.cos(way_), s = Math.sin(way_) / 1.732;
      for (let i = 0; i < 3; i++) tones[1][i] = Math.max(grey + (t[i] - grey) * c + (t[(i + 2) % 3] - t[(i + 1) % 3]) * s, 0) * (1 - 0.18 * alike);
      for (let i = 0; i < 3; i++) tones[2][i] = mix(tones[2][i], 0.62 * tones[3][i] * mix(1, tones[0][i] / Math.max(...tones[0]), 0.45), 0.42 * alike);
    }
    // calm is pastel and warm, intense deep
    const soft = clamp(1 - 2.6 * wildness), deep_ = clamp(2 * wildness - 1);
    for (let k = 0; k < 3; k++) { const t = tones[k], m = Math.max(...t); for (let i = 0; i < 3; i++) t[i] = Math.max(mix(t[i], m * [1, 0.90, 0.80][i], 0.30 * soft) - 0.10 * deep_ * (m - t[i]), 0); }
    const night = 1 - 0.65 * black, light_ = (x) => Math.max(x, 0) ** 2.2;  // (from here on it is light, not the screen's numbers)
    ["a", "b", "c", "hot", "lead"].forEach((name, k) => {
      const t = tones[k].map(light_), grey = bright(t), pure = k === 3 ? 1 : 1.5;
      for (let i = 0; i < 3; i++) tones[k][i] = Math.max(grey + pure * (t[i] - grey), 0) * (k < 3 ? 1.35 : 1);
      // (no light is quite pure, and a deep one is no brighter than it looks: else red burns out into one flat red)
      const top = Math.max(...tones[k]);
      if (k !== 3) for (let i = 0; i < 3; i++) tones[k][i] = Math.max(tones[k][i], 0.045 * top) * Math.min(1, mix(1, 0.78 / Math.max(top, 0.01), clamp(1 - 2.2 * bright(tones[k]) / Math.max(top, 0.01))));
      vec(name, tones[k][0], tones[k][1], tones[k][2], 1);
    });
    for (const name of ["below", "above"]) {  // (the night around a warm show leans to blue)
      const t = p[name].map(light_), much = bright(t), warm = 0.6 * clamp((t[0] - t[2]) / Math.max(t[0], 1e-5));
      vec(name, ...[0.75, 0.95, 1.9].map((cool, i) => mix(t[i], much * cool, warm) * night), 1);
    }
  };

  const use = (d) => { gl.useProgram(d.p); if (d.vao) gl.bindVertexArray(d.vao); return d.at; };
  const put = (d, count = d.count) => gl.drawArraysInstanced(gl.TRIANGLES, 0, d.corners, count);
  const feed = (d, data) => { gl.bindBuffer(gl.ARRAY_BUFFER, d.buffer); gl.bufferSubData(gl.ARRAY_BUFFER, 0, data); };
  const into = (s) => { gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer); gl.viewport(0, 0, s.w, s.h); };
  const full = () => { gl.bindVertexArray(null); gl.drawArrays(gl.TRIANGLES, 0, 3); };
  const figure = (W, H, wide, much, pieces) => {
    const u = use(D.edge);
    gl.uniform2f(u.u_sheet, W, H);
    gl.uniformMatrix4fv(u.u_turns, false, turns);
    gl.uniform4fv(u.u_kind, kinds); gl.uniform4fv(u.u_form, form); gl.uniform4fv(u.u_place, place);
    gl.uniform4f(u.u_look, drawn[0] * much, drawn[1] * wide, wide > 2 ? 0 : drawn[2], drawn[3]);
    gl.uniform1f(u.u_pieces, pieces);
    put(D.edge, EDGES * pieces);
  };
  const panels = (only) => {
    const u = use(D.panel);
    gl.uniform4f(u.u_film, play.blades, play.film, play.wall, star.wall); gl.uniform4f(u.u_pulse, jolt, building, S.wall, ease(curtain));
    gl.uniform4f(u.u_strobe, step % 4, 4, strobe * show.strobes * (1 - black) * clamp(now.temper.hits), flash * 0.8);
    gl.uniform1f(u.u_only, only);
    gl.uniform3f(u.u_shape, shapeA, shapeB, reshape);
    gl.uniform2f(u.u_come, gone ? clamp(crossed * 1.2 - 0.2) : 1, 0);
    put(D.panel);
    if (gone && crossed < 0.65) { gl.uniform4f(u.u_pulse, jolt, building, gone.wall, ease(curtain)); gl.uniform2f(u.u_come, 1 - crossed / 0.65, 1); gl.bindVertexArray(D.panel.vao2); put(D.panel, D.panel.count2); }
  };
  const sky = () => { scene_.set(use(scene_.D.sky)); full(); };
  const lanterns = () => { const calm = clamp(1 - 4 * wildness) * (1 - scene_.bright) * 0.8, much = Math.max(show.water, calm); if (much > 0.3) { gl.uniform1f(use(D.paper).u_age, -much); put(D.paper, show.water > 0.3 ? 110 : 60); } };

  const read = (unit_, t) => { gl.activeTexture(gl.TEXTURE0 + unit_); gl.bindTexture(gl.TEXTURE_2D, t); };
  const swarm = (much) => {
    const u = use(D.swarm), { I, T } = shown;
    gl.uniform4f(u.u_form, swarmA, swarmB, gather, turnAt * 0.55);
    const [x, y, z] = S.swarm.at, { size, split } = S.swarm;  // (on a phone held upright there is much sky above the stage, and nothing beside it)
    gl.uniform4f(u.u_place, mix(x, 0.42 * x, upright), y + upright * (split > 0.5 ? 24 : 9), z, size * (1 + 0.3 * upright) * (1 - 0.25 * ease(T)) * (1 + 0.05 * jolt));
    gl.uniform3f(u.u_much, much * star.swarm * (0.7 + 0.9 * I) * (1 - black) * curtain * now.temper.glow, 0.30 * burst, split);
    gl.drawArrays(gl.POINTS, 0, Math.round(DRONES * (light_ ? 0.4 : mix(0.5, 1, fine))));
  };
  // the chosen place, else one that suits the song: the same each time, never the last one again
  let home = "", homeOf = null;
  const where = (f) => {
    if (f.place in LAND.PLACES) { homeOf = null; return f.place; }
    if (homeOf !== now.song || !home) { const all = LAND.SUITS[lead], first = all[now.seed % all.length]; home = first === scene_.name && homeOf ? all[(now.seed + 1) % all.length] : first; homeOf = now.song; }
    return home;
  };
  // the time a new place's pictures may take in a frame: what this card has left, the slower it is the less it does in it
  const painting = ({ room, cost }) => (room === undefined || !scene_.shown ? undefined : clamp((0.7 * room) / clamp(cost / (8 * Math.max(fine, 0.5) ** 1.5), 0.4, 4), 1, 16));
  const which = (f) => (f.stage in GEAR.STAGES ? f.stage : STAGES[(now.seed >>> 2) % STAGES.length]);
  // what stands or moves around, by place: a rover on its round, the ship and its company
  const matrix = new Float32Array(16);
  let driven = 0, warmed = 0, fleet = null;
  const around = (dt, set) => {
    if (scene_.left) stands(0, set, scene_.left.things, clamp(1 - scene_.came * 1.5));
    if (scene_.name) stands(dt, set, scene_.place.things, scene_.came < 1 ? clamp(scene_.came * 1.5 - 0.5) : 1, scene_.shown);
  };
  const stands = (dt, set, things, grown, there = 1) => {
    if (!things || there <= 0.01 || (grown <= 0 && things !== "ship")) return;
    if (things === "moon") {
      store.solids(set, 1, 0, there, 1, grown, -1, 16);
      store.draw(store.mesh("moonbase", GEAR.moonbase));
      const at = (a) => [70 * Math.cos(a) + 6 * Math.sin(3 * a), -76 + 23 * Math.sin(a)], a = driven, [x, z] = at(a), [x2, z2] = at(a + 0.02);
      driven += (dt * 2.4) / 52;
      store.draw(store.mesh("rover", GEAR.rover), GEAR.stood(matrix, [x, 0.05 * Math.sin(a * 90), z], Math.atan2(x2 - x, z2 - z), 1.35, 0.02 * Math.sin(a * 70), 0.03 * Math.sin(a * 53)));
    } else {
      fleet?.draw(set, dt, eye, view, { there, grown, light: light_ });
    }
  };
  let shown = { I: 0, T: 0 }, upright = 0, fine = 1, light_ = false, turnAbout = 0, fresh = true, frames = 0;
  return {
    get busy() { return scene_.busy; },
    steer,
    draw(f) {
      const { W, H } = f, dt = Math.min(f.real, 0.05);
      fine = f.fine ?? 1; light_ = !!f.light; upright = clamp(H / W - 0.9);
      time += dt * (f.clock.paused ? 0.3 : 1) * (0.4 + 0.6 * f.still);
      // another stage
      const next = which(f);
      if (next !== standing && !gone && !(reshape > 0)) raise(next);
      curtain = Math.min(curtain + dt / 0.35, 1);
      if (gone) { crossed = Math.min(crossed + dt / 1.5, 1); between(); if (!gone) { shapeA = shapeB; reshape = 0; } }
      const s = operate(dt, f), { I, T } = s;
      shown = s;
      if (snare > 0.3 && sinceSnare === 0 && Math.floor(pos) % 4 === 3) snareFlip += 1;
      colour();
      stand(dt, f, s);
      if (ready < dances.length) learn(known_ < dances.length ? 3 : 1);
      dance(dt, f, s);
      shape(dt, f, s);
      light(dt, f, s);
      hear(dt);
      const lights = (1 - black) * curtain * (1 - 0.40 * Math.sin(Math.PI * crossed)) * (1 - 0.62 * T * T) * (1 - 0.9 * ease(inside * 1.25)) * (0.4 + 0.6 * clamp(I * 1.6 + kick * 0.3)) * now.temper.glow * (1 - 0.45 * scene_.bright);
      vec("size", W, H, f.still, head);
      vec("beat", ((pos % 256) + 256) % 256, kick * f.still, snare * f.still, hat * f.still);
      vec("sound", heard.low, heard.mid, heard.high, heard.loud);
      vec("mood", I, T, now.drop, now.hush);
      vec("show", inside, show.water, scene_.bright, light_ ? 0 : fog);  // (the third: how bright the day is, the fourth: the machines' fog)
      vec("rig", lights, flash, sides[0], sides[1]);
      const across = Math.ceil(W / (fine > 0.55 ? 2 : 3)), up = Math.ceil(H / (fine > 0.55 ? 2 : 3)), small = [Math.ceil(W / 4), Math.ceil(H / 4)], under = [Math.ceil(W / 3), Math.ceil(H / 3)];
      // the same from below the floor: the world upside down, as the floor mirrors it
      below.set(frame);
      for (let c = 0; c < 4; c++) below[slot.view + 4 + c] *= -1;
      for (const name of ["eye", "right", "up", "ahead"]) below[slot[name] + 1] *= -1;
      below[slot.size] = under[0]; below[slot.size + 1] = under[1]; below[slot.ahead + 3] *= 0.5;
      blocks.forEach((block, i) => { gl.bindBuffer(gl.UNIFORM_BUFFER, block); gl.bufferSubData(gl.UNIFORM_BUFFER, 0, i ? below : frame); });
      gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, blocks[0]);

      const length = f.clock.length || 0, melody = (0.55 + 0.45 * Math.min(show.aurora, 1)) * (1 - 0.6 * black) * (0.80 + 0.6 * Math.max(now.hush, show.water, inside)) * (1 - 0.3 * T);
      scene_.want(where(f)); scene_.step(dt, { done: length > 1 ? clamp((f.clock.time || 0) / length) : 0.4, lights: melody, much: fine > 0.6 ? 1 : 0.6, light: light_, still: s.still, hour: f.hour, room: painting(f) });

      if ([scene_.place, scene_.left, scene_.next].some((place) => place?.things === "ship")) (fleet ??= SHIPS.fleet(kit, program, HULLS, beside(SHIPS, SHIPS.BUILT), ship())).prepare(scene_.sun, light_);

      const g = (k, x, y, z, reach, tone, much) => { from[4 * k] = x; from[4 * k + 1] = y; from[4 * k + 2] = z; from[4 * k + 3] = reach; for (let i = 0; i < 3; i++) glow[4 * k + i] = tone[i] * much; };
      const wash = 0.6 * (1 - black) * (1 - 0.85 * inside) * now.temper.glow, bass = heard.bands[1] * heard.low;
      g(0, frameAt[0], frameAt[1], frameAt[2], 7, tones[1], 2 * (1 - black) * (0.40 + 0.6 * kick + 0.5 * T + 0.7 * burst));
      g(1, -15, 3, -STAGE + 9, 9, tones[0], wash * (0.25 + 1.9 * bass) * (0.6 + 0.8 * sides[0]));
      g(2, 15, 3, -STAGE + 9, 9, tones[play.paint === 0 ? 0 : 1], wash * (0.25 + 1.9 * bass) * (0.6 + 0.8 * sides[1]));
      g(3, 0, 33, -STAGE + 6, 13, tones[2], wash * (0.15 + 0.9 * I * heard.mid));
      g(4, 0, 9, -24, 16, tones[3], 3 * (1 - black) * (1.7 * flash + (T > 0.3 || sinceDrop < 4 ? 0 : 0.25) * strobe * show.strobes * I * clamp(now.temper.hits)));
      turnAbout = 1 - turnAbout; frames = (frames + 1) % 64;
      const haze = hazes[turnAbout], lately = hazes[1 - turnAbout];
      if (haze.w !== small[0] || haze.h !== small[1]) fresh = true;
      haze.size(...small); lately.size(...small); air.size(across, up); mirror.size(...under); scene.size(W, H);
      if (under_[0] !== mirror.w || under_[1] !== mirror.h) {
        under_.splice(0, 2, mirror.w, mirror.h); gl.bindRenderbuffer(gl.RENDERBUFFER, deep); gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, mirror.w, mirror.h);
        gl.bindFramebuffer(gl.FRAMEBUFFER, mirror.buffer); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, deep);
      }
      whole.size(W, H, W * H > 3.1e6 || fine < 0.55 || light_ ? Math.min(most, 2) : most);
      read(11, null); read(10, null); read(12, null); read(5, lately.texture);
      gl.disable(gl.BLEND);
      gl.bindBuffer(gl.ARRAY_BUFFER, D.crowd.live); gl.bufferSubData(gl.ARRAY_BUFFER, 0, D.crowd.moving);
      into(poses);
      let u = use(D.pose);
      gl.uniform1f(u.u_rows, poses.h); gl.uniform2f(u.u_dances, 1 / (JOINTS * dances.length), 1 / (2 * (FRAMES + 1)));
      put(D.pose);
      into(haze);
      u = use(D.haze);
      gl.uniform2f(u.u_sheet, haze.w, haze.h); gl.uniform2f(u.u_keep, fresh ? 0 : 0.88, frac(frames * 0.61803398875)); gl.uniform4fv(u.u_from, from); gl.uniform4fv(u.u_glow, glow);
      scene_.set(u);
      if (scene_.place && !scene_.place.air) { const { sun, day } = scene_; gl.uniform4f(u.u_day, ...[0, 1, 2].map((i) => day[i] * mix(0.12, 1, ease(sun[1] / 0.3))), day[3]); }  // (where there is no air a low sun lights only the machines' fog)
      full();
      fresh = false;

      read(11, haze.texture);
      into(air);
      u = use(D.copy);
      gl.uniform2f(u.u_sheet, air.w, air.h); gl.uniform1f(u.u_grain, 0); gl.uniform1f(u.u_much, 1);
      full();
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      use(D.beam); feed(D.beam, beams); put(D.beam);
      use(D.sheet); feed(D.sheet, fans); put(D.sheet);
      for (let k = 0; k < 2; k++) if (jets[k].some((v, i) => i % 4 === 3 && v > -1 && v < 3)) {
        u = use(D.puff);
        gl.uniform4fv(u.u_jets, jets[k]); gl.uniform4f(u.u_jet, k, k ? 0.9 : 0.8, k ? 9 : 15, 0.4);
        put(D.puff);
      }
      read(10, air.texture);
      gl.generateMipmap(gl.TEXTURE_2D);

      gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, blocks[1]);
      into(mirror);
      gl.disable(gl.BLEND);
      sky();
      gl.enable(gl.BLEND);
      if (inside < 0.97) { gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); panels(0); gl.blendFunc(gl.ONE, gl.ONE); }
      if (rockets.length) store.fireworks(rockets, mirror.w, mirror.h, 0.35);
      figure(mirror.w, mirror.h, 1, 0.8, PIECES / 2);
      use(D.beam); put(D.beam);
      if (!light_) swarm(0.8);
      lanterns();
      if (!light_ && fine > 0.8) {  // (whoever dances stands in the wet floor too, upside down: the faces turn the other way)
        gl.clear(gl.DEPTH_BUFFER_BIT); gl.disable(gl.BLEND); gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);
        scene_.set(use(D.crowd));
        const { vao, indices, count } = D.crowd.mirrored; gl.bindVertexArray(vao); gl.drawElementsInstanced(gl.TRIANGLES, indices, gl.UNSIGNED_SHORT, 0, count);
        gl.disable(gl.CULL_FACE); gl.disable(gl.DEPTH_TEST);
      }
      gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, blocks[0]);
      read(12, mirror.texture);
      gl.generateMipmap(gl.TEXTURE_2D);

      // the next place's pictures are ready: this one is seen once more, then they come over it
      if (scene_.ready) { gl.disable(gl.BLEND); const own = (name) => Array.from(frame.subarray(slot[name], slot[name] + 4)); scene_.change(W, H, { right: own("right"), up: own("up"), ahead: own("ahead") }, sky); }
      // what is far is soft and costs the most: on a fine screen it is drawn coarser than people, stage and signs
      const dots = W / Math.max(kit.canvas.clientWidth, 1), coarse = Math.min(globalThis.devicePixelRatio >= 2 ? 0.72 : 1, SOFT / dots), apart = coarse < 0.92;
      gl.disable(gl.BLEND);
      if (apart) {
        distance.size(Math.ceil(W * coarse), Math.ceil(H * coarse));
        const [w, h] = [distance.w, distance.h];
        gl.bindBuffer(gl.UNIFORM_BUFFER, blocks[0]); gl.bufferSubData(gl.UNIFORM_BUFFER, 4 * slot.size, new Float32Array([w, h]));
        read(11, null); into(distance); sky();
        gl.bufferSubData(gl.UNIFORM_BUFFER, 4 * slot.size, new Float32Array([W, H]));
      }
      into(whole);
      gl.clear(gl.DEPTH_BUFFER_BIT);
      if (apart) { read(11, distance.texture); u = use(D.lift); gl.uniform2f(u.u_sheet, W, H); gl.uniform2f(u.u_from, distance.w, distance.h); full(); read(11, null); } else sky();
      gl.enable(gl.BLEND);
      if (rockets.length) store.fireworks(rockets, W, H, light_ ? 0.4 : mix(0.6, 1, fine));
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      scene_.set(use(D.shadow));
      put(D.shadow);
      // what is solid comes first, with its depth: the stage's lights stand before and behind it
      gl.enable(gl.DEPTH_TEST);
      around(dt, scene_.set);
      if (ready >= dances.length && warmed < STAGES.length) {  // (the first look at a solid stage takes a card long: here nobody sees it)
        const name = STAGES[warmed++], { solids } = stage(name);
        if (solids) { store.solids(scene_.set, 1, 1, 1, 1, 0.001, -900); store.draw(store.mesh(`stage ${name}`, () => solids)); }
      }
      for (const [name, from_, grown] of [[goes, gone, clamp(1 - crossed * 1.7)], [standing, S, gone ? clamp(crossed * 1.25 - 0.25) : 1]]) {
        if (!from_?.solids || grown <= 0 || curtain <= 0.01 || inside >= 0.97) continue;
        store.solids(scene_.set, 1, 1, ease(curtain) * (1 - ease((inside - 0.35) / 0.3)), 1, grown); store.draw(store.mesh(`stage ${name}`, () => from_.solids));
      }
      gl.depthMask(false);
      if (inside < 0.97) panels(0);
      gl.disable(gl.DEPTH_TEST); gl.depthMask(true);
      gl.blendFunc(gl.ONE, gl.ONE);
      read(11, air.texture);
      u = use(D.copy);
      gl.uniform2f(u.u_sheet, W, H); gl.uniform1f(u.u_grain, 0); gl.uniform1f(u.u_much, 1);
      full();
      figure(W, H, 1, 1, fine > 0.6 ? PIECES : 6);
      swarm(1);
      lanterns();
      use(D.laser); feed(D.laser, lines); gl.uniform2f(D.laser.at.u_sheet, W, H); put(D.laser);
      use(D.lens); feed(D.lens, beams); put(D.lens);
      if (spray > 0.05) {
        for (let i = 0; i < SPOTS; i++) { const [x, y, z] = S.jets[i % JETS], on = i < JETS ? spray : 0; spots.set([x, y, z, 0], 4 * i); for (let k = 0; k < 3; k++) tints[4 * i + k] = on * mix([1.0, 0.52, 0.17][k], 1.4 * tones[3][k], 0.15); tints[4 * i + 3] = 6 + 9 * spray; }
        u = use(D.spark);
        gl.uniform2f(u.u_sheet, W, H); gl.uniform4fv(u.u_spots, spots); gl.uniform4fv(u.u_tints, tints);
        put(D.spark);
      }
      gl.disable(gl.BLEND);
      gl.enable(gl.DEPTH_TEST);
      gl.clear(gl.DEPTH_BUFFER_BIT);  // (the crowd is before all of that)
      for (const band of bands) if (band.up) {
        const big = ease((danced - band.up) / 4) * ease((band.until - danced) / 3), beat_ = Math.sin(Math.PI * danced);
        if (big > 0.02) { store.solids(scene_.set, 1); store.draw(store.mesh(band.sails, GEAR[band.sails]), GEAR.stood(matrix, [band.x, mix(1.2, SAIL, big) + 0.05 * beat_, band.z], 0, big, 0.05 * beat_, 0.07 * Math.sin(Math.PI * danced * 0.5))); }
      }
      u = use(D.crowd);
      scene_.set(u);
      const each = ({ vao, indices, count }) => { if (count) { gl.bindVertexArray(vao); gl.drawElementsInstanced(gl.TRIANGLES, indices, gl.UNSIGNED_SHORT, 0, count); } };
      const points = kit.canvas.clientHeight * clamp(globalThis.devicePixelRatio || 1, 1, 2);
      D.crowd.share((z) => (1.75 * points * mix(0.6, 1, fine)) / (2 * frame[slot.up + 3] * Math.max((z - eye[2]) * frame[slot.ahead + 2] - eye[1] * frame[slot.ahead + 1], 1)));
      gl.enable(gl.CULL_FACE); gl.cullFace(gl.FRONT); D.crowd.groups.forEach(each); gl.cullFace(gl.BACK); gl.disable(gl.CULL_FACE);  // (their faces wind the other way)
      if (playing > 0) { const { props } = D.crowd; gl.bindBuffer(gl.ARRAY_BUFFER, props.live); gl.bufferSubData(gl.ARRAY_BUFFER, 0, props.moving); props.groups.forEach(each); }
      gl.bindBuffer(gl.ARRAY_BUFFER, wear.live); gl.bufferSubData(gl.ARRAY_BUFFER, 0, wear.moving);
      if (!light_) wear.groups.forEach(each);
      gl.bindBuffer(gl.ARRAY_BUFFER, signs.live); gl.bufferSubData(gl.ARRAY_BUFFER, 0, signs.moving);
      gl.useProgram(store.D.sign.p); scene_.set(store.D.sign.at); gl.uniform4fv(store.D.sign.at.u_boards, raised()); gl.bindVertexArray(signs.vao);
      gl.enable(gl.SAMPLE_ALPHA_TO_COVERAGE); gl.drawArraysInstanced(gl.TRIANGLES, 0, 12, signs.holders.length); gl.disable(gl.SAMPLE_ALPHA_TO_COVERAGE);  // (smooth edges for boards cut out by their picture)
      gl.disable(gl.DEPTH_TEST);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      scene_.motes(scene_.shown * ease(scene_.came * 2 - 1) * f.still * (1 - 0.7 * black));
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      if (paperAge < 21 && !s.still) { u = use(D.paper); gl.uniform1f(u.u_age, paperAge); put(D.paper); }

      read(11, null);
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, whole.buffer);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, scene.buffer);
      gl.blitFramebuffer(0, 0, W, H, 0, 0, W, H, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      gl.invalidateFramebuffer(gl.READ_FRAMEBUFFER, [gl.COLOR_ATTACHMENT0, gl.DEPTH_ATTACHMENT]);  // (a phone need not write it out)
      gl.disable(gl.BLEND);
      u = use(D.shrink);
      gl.bindVertexArray(null);
      blooms.forEach((b, i) => {
        const w = Math.max(2, Math.ceil(W / 2 ** (i + 1))), h = Math.max(2, Math.ceil(H / 2 ** (i + 1)));
        read(11, null); b.size(w, h);
        read(11, i ? blooms[i - 1].texture : scene.texture);
        into(b);
        gl.uniform2f(u.u_sheet, w, h); gl.uniform1f(u.u_first, i ? 0 : 1);
        full();
      });
      u = use(D.grow);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      for (let i = blooms.length - 2; i >= 0; i--) {
        read(11, blooms[i + 1].texture);
        into(blooms[i]);
        gl.uniform2f(u.u_sheet, blooms[i].w, blooms[i].h); gl.uniform1f(u.u_much, 0.85);
        full();
      }
      gl.disable(gl.BLEND);
      read(11, scene.texture); read(14, blooms[0].texture);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, kit.canvas.width, kit.canvas.height);
      u = use(D.film);
      gl.uniform2f(u.u_sheet, kit.canvas.width, kit.canvas.height); gl.uniform2f(u.u_from, W, H); gl.uniform3f(u.u_look, 0.92 * now.temper.glow ** 0.5, 0.05, 17 * (frames % 8)); gl.uniform3f(u.u_grade, mix(0, 0.20, wildness), mix(0.88, 1.10, wildness), mix(0.35, 0.80, wildness));
      full();
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.bindVertexArray(null);
      return null;
    },
    hide() { for (const s of [...hazes, air, mirror, scene, distance, ...blooms]) s.size(1, 1); whole.size(1, 1, 0); scene_.rest(); fresh = true; },
  };
}

// what a worker works out beside the picture (beside.js), for its textures: how fast a dance goes at a tempo with all its
// poses and those mirrored, and the figures' edges, with how many each has
export const HOME = import.meta.url;
const TAUGHT = 0.47, OTHER = [0, 1, 2, 6, 7, 8, 3, 4, 5, 12, 13, 14, 9, 10, 11, 16, 15, 17, 18, 19, 20];
export const lesson = (name, taught, was) => {
  const fast = GAITS[name]?.beat ? 1 : rate(name, taught, was), column = new Float32Array(4 * JOINTS * (FRAMES + 1)), mirrored = new Float32Array(column.length);
  bake(name, GAITS[name]?.beat ?? taught / fast).forEach((pose, f) => pose.forEach((p, j) => { column.set(p, 4 * (f * JOINTS + j)); mirrored.set([-p[0], p[1], p[2]], 4 * (f * JOINTS + OTHER[j])); }));
  return [fast, column, mirrored];
};
export const figures = () => {
  const names = Object.keys(FIGURES), counts = [], cells = new Float32Array(4 * EDGES * 2 * names.length);
  names.forEach((name, k) => { const pairs = FIGURES[name](); counts.push(pairs.length); pairs.forEach(([p, q], e) => { cells.set(p, 4 * (2 * k * EDGES + e)); cells.set(q, 4 * ((2 * k + 1) * EDGES + e)); }); });
  return [counts, cells];
};
const SMOKE = 32;
// the haze's grain: a tiling cube of smooth noise in four sizes
export const smoke = () => {
  const n = SMOKE, out = new Uint8Array(n ** 3), sum = new Float32Array(n ** 3);
  for (const [cells, much] of [[4, 0.5], [8, 0.27], [16, 0.15], [32, 0.08]]) {
    const grid = Float32Array.from({ length: cells ** 3 }, Math.random), at = (x, y, z) => grid[((z % cells) * cells + (y % cells)) * cells + (x % cells)], by = cells / n;
    for (let z = 0, i = 0; z < n; z++) for (let y = 0; y < n; y++) for (let x = 0; x < n; x++, i++) {
      const X = Math.floor(x * by), Y = Math.floor(y * by), Z = Math.floor(z * by), a = ease(x * by - X), b = ease(y * by - Y), c = ease(z * by - Z);
      const low = mix(mix(at(X, Y, Z), at(X + 1, Y, Z), a), mix(at(X, Y + 1, Z), at(X + 1, Y + 1, Z), a), b), high = mix(mix(at(X, Y, Z + 1), at(X + 1, Y, Z + 1), a), mix(at(X, Y + 1, Z + 1), at(X + 1, Y + 1, Z + 1), a), b);
      sum[i] += much * mix(low, high, c);
    }
  }
  let least = 1, most = 0;
  for (const v of sum) { least = Math.min(least, v); most = Math.max(most, v); }
  sum.forEach((v, i) => { out[i] = Math.round((255 * (v - least)) / (most - least)); });
  return out;
};

// Has a worker do `jobs` of a module, in their order: [key, function, what it is given]. take() hands a result over once,
// and nothing while it is not there. If the worker does not start, fails or falls silent (or `must`), it is worked out here
const SILENT = 300;  // (asked in vain so many frames in a row)
const helper = (address) => (home, jobs) => {
  const made = new Map(); let worker = null, vain = 0;
  const stop = () => { worker?.terminate(); worker = null; };
  try {
    worker = new Worker(address, { type: "module" });
    worker.onmessage = ({ data }) => { vain = 0; if (data.failed) return stop(); made.set(data.key, data.made); if (made.size === jobs.length) stop(); };
    worker.onerror = worker.onmessageerror = stop;
    worker.postMessage({ home: home.HOME, jobs });
  } catch (e) { stop(); }
  return {
    stop,
    take(key, must = false) {
      let found = made.get(key);
      if (!found && worker && (vain += 1) > SILENT) stop();
      if (!found && (must || !worker)) { const [, name, ...given] = jobs.find(([own]) => own === key); found = home[name](...given); }
      if (found) made.set(key, null);
      return found;
    },
  };
};
const FESTIVAL = { HOME, lesson, figures, crowd, smoke };
let early;  // (worked out while the programs are built, for the first time it opens)
// the theme with its places and programs, for visualizer.js to build before it opens. files: the addresses of beside.js
// and ships.bin
export const dressed = (places, gear, ships, files = {}) => {
  const near = (name) => new URL(name, HOME).href, beside = helper(files.beside || near("beside.js"));
  const begin = () => beside(FESTIVAL, [["smoke", "smoke"], ["figures", "figures"], ["crowd", "crowd"], ...Object.keys(DANCES).map((name) => [name, "lesson", name, TAUGHT, 1])]);
  const pen = () => gear.pen(files.pen || near("marker.woff2"));
  const ship = () => fetch(files.ship || near("ships.bin")).then((answer) => (answer.ok ? answer.arrayBuffer() : null));
  if (early === undefined) early = begin();
  const shades = places.dressed(HEAD, SOUND, POOLED, STAGE), made = gear.dressed(HEAD, SOUND, POOLED, RIBBON, STAGE, { fine: FINE }), hulls = ships.dressed(HEAD, STAGE, places.SKY);
  return { THEMES: { festival: (kit) => { const first = early || begin(); early = null; return festival(kit, places, shades, gear, made, ships, hulls, beside, first, ship, pen); } }, SHADERS: [...SHADERS, ...Object.values(shades), ...Object.values(made), ...Object.values(hulls)] };
};
const SHADERS = [
  [FULL, HAZE], [FULL, COPY], [FULL, SHRINK], [FULL, GROW], [FULL, LIFT], [FULL, FILM], [PANEL, PANEL_LIGHT], [BEAM, BEAM_LIGHT], [LENS, LENS_LIGHT], [LASER, LASER_LIGHT],
  [SHEET, SHEET_LIGHT], [EDGE, EDGE_LIGHT], [CROWD, CROWD_LIGHT], [SHADOW, SHADOW_LIGHT], [PUFF, PUFF_LIGHT], [SPARK, EDGE_LIGHT], [PAPER, PAPER_LIGHT], [SWARM, SWARM_LIGHT], [POSE, POSE_LIGHT],
];
