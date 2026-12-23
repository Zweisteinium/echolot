// The festival theme for the stage (static/visualizer.js): you stand in the crowd at night before a vast stage, and
// each part of the sound has a part of the show. Loaded the first time it is chosen (static/player.js), it hears the
// same sound and feels the same song (static/feel.js) as the other themes, and its light gets the same glow.
// - the kick: the crowd lands on it, the lamps punch, and a ring of light runs outwards over the stage's blades
// - the snare and claps: the strobes, one group after the other, faster as a roll builds, and the lasers turn
// - the hi-hats: the lasers' steps, the light tubes around the stage, glitter on the blades and in the dust, the wristbands
// - the bass line: the floor's lamps, the haze over the stage and the figure's turn through the fourth dimension
// - the melody or a voice: a curtain of light in the sky behind the stage, as high as the note
// - the spectrum: the blades, bass at the bottom to treble at the top, each ring a moment later. The wave: the screens
// - left and right: the blades and lamps of that side
// Above the stage hangs a true four-dimensional figure (FIGURES), turned in 4D and projected into the room. A break
// draws you into it, a build pulls it together, and the drop breaks it open. A light operator (operate) phrases it
// all in 4, 8 and 16 bars, and the song's kind says what sort of show it is (SHOWS)
//
// A frame: the haze is marched at a quarter of the size, the beams, smoke and glow are drawn at half of it (the
// "air"), and the sky, stage, lines and crowd at full size over it. Everything is drawn from back to front, without
// a depth buffer, as light that adds up or shapes that cover

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const frac = (x) => x - Math.floor(x);
const follow = (now, to, dt, rise, fall = rise) => now + (to - now) * (1 - Math.exp(-dt / (to > now ? rise : fall)));
const pick = (seed, n) => (Math.imul((seed ^ (seed >>> 15)) + 0x9e3779b9, 0x85ebca6b) >>> 8) % n;  // one of n, the same for the same seed
const kicked = (heard, now) => (now.beat.lock > 0.5 ? now.beat.hit && (now.hush < 0.3 || heard.kick > 0.5) : heard.beat);

// Flashes over a large part of the picture (a kick's light, the haze lit white, the whole rig at once): never closer
// than this, so at most three a second, and never brighter than FLASH_MOST, so never a white screen. The limits for people with
// photosensitive epilepsy (WCAG 2.3.1). The strobes in a roll go faster only from place to place, each a small one
const FLASH_GAP = 0.334, FLASH_MOST = 0.75;

const STAGE = 46;                    // metres from the crowd's middle to the stage
const ROWS = 128, WIDTH = 66;        // the sound's last two seconds: a row each 1/60 s, 64 columns and two for the hits and the melody
const RINGS = 7, BLADES = 34;        // the stage's rings of blades
const EDGES = 1200, PIECES = 6, ECHOES = 10;  // the figure's edges, the pieces each bends in, and how many of its last moments show
const DUST = 1800, CONFETTI = 1100, SPARKS = 1152, SPOTS = 12, JETS = 8, PUFFS = 26;
const LAMPS = 48, LASERS = 72, SHEETS = 6;

const FRAME = ["eye", "right", "up", "ahead", "size", "beat", "sound", "mood", "show", "rig", "a", "b", "c", "hot", "lead", "below", "above"];
const HEAD = `#version 300 es
precision highp float;
precision highp sampler3D;
layout(std140) uniform Frame {
  mat4 view;
  vec4 eye;                     // w: the time
  vec4 right, up, ahead;        // the view's directions. w: half its width and height at one metre, and pixels a point
  vec4 size;                    // the picture's width and height, how much may move (1, or 0.25 for reduced motion), the sound's newest row
  vec4 beat;                    // where in the beats, the kick, the snare, the hats
  vec4 sound;                   // lows, mids, highs, loudness
  vec4 mood;                    // how strong, how far a build is, the drop, how quiet
  vec4 show;                    // inside the figure, still water before the stage, hands in the air, how high they jump
  vec4 rig;                     // the stage's light, a flash, the left side's share, the right side's
  vec4 a, b, c, hot, lead, below, above;
};
float hash(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
vec3 shade(float k) { k = clamp(k, 0.0, 1.0) * 2.0; return k < 1.0 ? mix(a.rgb, b.rgb, smoothstep(0.2, 0.8, k)) : mix(b.rgb, c.rgb, smoothstep(0.2, 0.8, k - 1.0)); }
`;
const SOUND = `
uniform sampler2D u_sound;
int row(float ago) { return (int(size.w) - int(ago) + ${2 * ROWS}) % ${ROWS}; }
vec4 told(float at, float ago) {  // a place in the spectrum (0 to 1) some rows ago: its level, how much of it struck
  float c = clamp(at, 0.0, 1.0) * 63.0;
  int i = int(c), r = row(ago);
  return mix(texelFetch(u_sound, ivec2(i, r), 0), texelFetch(u_sound, ivec2(min(i + 1, 63), r), 0), fract(c));
}
vec4 hits(float ago) { return texelFetch(u_sound, ivec2(64, row(ago)), 0); }   // the kick, snare, hats and loudness
vec4 voice(float ago) { return texelFetch(u_sound, ivec2(65, row(ago)), 0); }  // the melody: its pitch, how clear, then the lows and mids
`;
const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
// a line from p to q as a strip facing the view, so many metres to each side but never thinner than `least` pixels (it
// gets dimmer instead: v_thin), cut where it passes behind the eye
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

// ---- the haze: marched at a quarter of the size, rolling smoke lit by a few large lights
const MARCH = 12, GLOWS = 5;
const HAZE = `${HEAD}
uniform vec2 u_sheet;
uniform sampler3D u_smoke;
uniform vec4 u_from[${GLOWS}], u_glow[${GLOWS}];  // where each light is and how far it reaches, its colour
out vec4 o;
void main() {
  vec2 p = gl_FragCoord.xy / u_sheet * 2.0 - 1.0;
  vec3 d = normalize(ahead.xyz + right.xyz * p.x * right.w + up.xyz * p.y * up.w), sum = vec3(0.0);
  float seen = 1.0, t = 3.0, last = 0.0, end = d.y < -0.001 ? eye.y / -d.y : 200.0;
  for (int i = 0; i < ${MARCH}; i++) {
    float step_ = t - last;
    if (t > end) break;
    vec3 at = eye.xyz + d * t, drift = vec3(eye.w * 0.35, -eye.w * 0.1, eye.w * 0.2);
    float cloud = textureLod(u_smoke, (at + drift) * 0.031, 0.0).r * 0.65 + textureLod(u_smoke, (at + drift * 1.7) * 0.083, 0.0).r * 0.35;
    float dense = (0.10 + 2.4 * smoothstep(0.45, 0.85, cloud)) * exp(-max(at.y, 0.0) / 11.0) * 0.014;
    vec3 light = vec3(0.0);
    for (int k = 0; k < ${GLOWS}; k++) { vec3 to = u_from[k].xyz - at; light += u_glow[k].rgb / (1.0 + dot(to, to) / (u_from[k].w * u_from[k].w)); }
    sum += light * dense * step_ * seen;
    seen *= exp(-dense * step_ * 0.5);
    last = t;
    t = t * 1.3 + 0.6;
  }
  o = vec4(sum, 1.0);
}`;
const COPY = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_sheet;
uniform float u_grain, u_much;
out vec4 o;
void main() {  // a smaller sheet drawn larger, with a grain that hides its gradients' steps
  vec2 uv = gl_FragCoord.xy / u_sheet;
  vec3 c = textureLod(u_src, uv, 0.0).rgb * u_much;
  o = vec4(max(c + (fract(sin(dot(gl_FragCoord.xy + u_grain, vec2(12.9898, 78.233))) * 43758.5453) - 0.5) / 170.0, 0.0), 0.0);
}`;

// ---- the sky and the ground: stars, and the ground as wet as the show wants it, with the stage's light in it
const SKY = `${HEAD}
uniform sampler2D u_mirror;       // what the ground shows: the air, over still water with all that hangs in the sky
uniform sampler3D u_smoke;
out vec4 o;
float starry(vec3 d, float n, float much) {
  vec2 q = d.xz / (d.y + 0.45) * n, id = floor(q), f = fract(q) - 0.5;
  float h = hash(id), own = hash(id + 7.3);
  if (h > much) return 0.0;
  vec2 off = f - 0.7 * (vec2(hash(id + 1.7), hash(id + 3.1)) - 0.5);
  float px = max(n * up.w * 2.0 / size.y * 1.1, 0.03);
  return exp(-dot(off, off) / (px * px)) * (0.25 + own * own * own) * (0.75 + 0.25 * sin(eye.w * (0.5 + own) + h * 90.0));
}
void main() {
  vec2 p = gl_FragCoord.xy / size.xy * 2.0 - 1.0;
  vec3 d = normalize(ahead.xyz + right.xyz * p.x * right.w + up.xyz * p.y * up.w), c;
  float turn = atan(d.x, -d.z), hill = 0.02 + 0.05 * textureLod(u_smoke, vec3(turn * 0.35, 0.2, 0.7), 0.0).r + 0.010 * textureLod(u_smoke, vec3(turn * 2.1, 0.4, 0.1), 0.0).r;
  if (d.y > 0.0) {
    c = mix(above.rgb * 0.9, below.rgb * 0.55, smoothstep(0.0, 0.7, d.y));
    float band = d.x * 0.62 + d.y * 0.7 + d.z * 0.35, way = exp(-band * band * 14.0);
    float milk = textureLod(u_smoke, d * 1.3, 0.0).r * 0.6 + textureLod(u_smoke, d * 3.1, 0.0).r * 0.4;
    float clear = mix(0.35, 1.3, max(max(show.x, show.y), mood.w)) * (1.0 - 0.6 * mood.x * (1.0 - show.x));  // (a bright show outshines the stars)
    c += (way * smoothstep(0.35, 0.8, milk) * 0.14 * mix(above.rgb * 4.0, hot.rgb, 0.4)) * clear;
    c += hot.rgb * (starry(d, 30.0, 0.04 + 0.12 * way) + 0.55 * starry(d, 67.0, 0.06 + 0.3 * way)) * clear * smoothstep(0.02, 0.2, d.y);
    c = mix(c, below.rgb * 0.55 + above.rgb * 0.22 * exp(-d.y * 60.0), smoothstep(0.0015, -0.0015, d.y - hill));  // (hills far off, mist at their feet)
  } else {
    float k = eye.y / max(-d.y, 1e-3);
    vec3 g = eye.xyz + d * k;
    float w1 = textureLod(u_smoke, vec3(g.xz * vec2(0.10, 0.21), eye.w * 0.05), 0.0).r, w2 = textureLod(u_smoke, vec3(g.zx * vec2(0.42, 0.33), eye.w * 0.09), 0.0).r;
    vec2 ripple = (vec2(w1, w2) - 0.5) * mix(0.5, (0.10 + 0.22 * sound.x) * smoothstep(0.0, 0.25, -d.y) + 0.02, show.y);
    vec3 r = normalize(vec3(d.x + ripple.x * 0.4, -d.y + abs(ripple.y) * 0.5, d.z));
    float far = max((-${STAGE}.0 - g.z) / min(r.z, -0.05), 1.0);
    vec4 P = view * vec4(g + r * far, 1.0);
    vec2 at = P.xy / max(P.w, 0.1) * 0.5 + 0.5;
    vec3 seen = textureLod(u_mirror, at, 0.7).rgb * 0.6 + textureLod(u_mirror, at + vec2(0.0, 0.025), 2.5).rgb * 0.4;
    float grazing = mix(mix(0.10, 0.62, show.y), 1.0, pow(1.0 - clamp(-d.y, 0.0, 1.0), 4.0));
    seen *= mix(smoothstep(-${STAGE + 4}.0, -${STAGE - 8}.0, g.z), 1.0, show.y);
    c = mix(above.rgb * 0.8, below.rgb * 0.5, smoothstep(0.0, 0.12, -d.y)) + seen * grazing * mix(0.35 + 0.5 * smoothstep(0.5, 0.6, w1), 0.85 + 0.3 * w2, show.y) * step(0.0, at.y);
  }
  o = vec4(c, 1.0);
}`;

// ---- the stage's surfaces: blades, screens, the desk, speakers and strobes, each a rectangle in the room
const BLADE = 0, SCREEN = 1, DARK = 2, STROBE = 3, FRONT = 4, TUBE = 5;
const PANEL = `${HEAD}${SOUND}
in vec2 a_corner;
in vec4 a_at, a_u, a_v;         // its middle and kind, half its width and its number, half its height and its place in the spectrum
uniform vec3 u_shape;           // the blades' formation, the one they fly to, and how far they are
out vec2 v_uv;
flat out vec4 v_is;             // kind, number, place, metres a pixel
flat out vec2 v_half;
// the blades hang on motors and fly from one formation to the next: where blade j (from the middle or the bottom) of a
// ring is. A ring further on is always nearer to you, so that drawing them in turn covers right
void formed(float kind, float ring, float j, float side, float level, out vec3 at, out vec3 u, out vec3 v) {
  float k = j / 16.0, back = -${STAGE}.0;
  if (kind < 0.5) { at = a_at.xyz; u = a_u.xyz; v = a_v.xyz; }                                  // arches around the figure
  else if (kind < 1.5) {                                                                      // a tunnel that reaches out over the crowd
    float t = mix(-0.02, 1.5, k), c = side * cos(t), s = sin(t);
    at = vec3(17.0 * c, 9.5 + 15.0 * s, back + 3.0 + ring * 6.4); u = vec3(-s, c, 0.0) * 0.72; v = normalize(vec3(c, s, 0.9)) * 1.25;
  } else if (kind < 2.5) {                                                                    // two walls beside the figure
    at = vec3(side * (7.4 + 1.02 * j), 5.6 + ring * 2.95, back + 2.0 + 0.25 * j); u = vec3(0.40, 0.0, side * 0.1); v = vec3(0.0, 1.32, 0.0);
  } else if (kind < 3.5) {                                                                    // a ceiling of waves over the crowd
    float x = side * (0.95 + 1.9 * j);
    at = vec3(x, 29.0 - 0.010 * x * x - 1.1 * ring + 1.3 * sin(x * 0.22 + ring * 0.8 + eye.w * 0.7 * size.z) - 2.5 * level, back + 2.0 + ring * 5.6); u = vec3(0.72, 0.0, 0.0); v = vec3(0.0, 0.62, -0.95);
  } else if (kind < 4.5) {                                                                    // wings that beat
    float flap = 0.10 * sin(beat.x * 0.7854 * size.z) + 0.05 * beat.y, t = 1.15 - 1.25 * k + flap * k, out_ = 6.2 + 1.18 * j;
    vec2 dir = vec2(side * cos(t + 0.35), sin(t + 0.35));
    at = vec3(side * out_, 9.0 + 11.0 * sin(1.7 * k) + 22.0 * flap * k * k, back + 1.0 + ring * 0.9) + vec3(dir, 0.0) * ring * (0.75 + 0.95 * k); u = vec3(-dir.y, dir.x, 0.0) * 0.46; v = vec3(dir, 0.0) * 0.86;
  } else {                                                                                    // a galaxy that turns
    float t = 1.5708 - side * (k + 0.03) * 3.05 + ring * 0.34 + eye.w * 0.11 * size.z, r = 7.6 + ring * 2.35, c = cos(t), s = sin(t);
    at = vec3(r * c, 14.4 + 0.55 * r * s, back + 1.0 + ring * 1.2 - 2.5 * s); u = vec3(-s, 0.62 * c, 0.0) * (0.09 * r); v = vec3(c, 0.62 * s, 0.0) * 0.95;
  }
}
void main() {
  vec3 u = a_u.xyz, v = a_v.xyz, at = a_at.xyz;
  vec2 q = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
  if (a_at.w < 0.5) {  // (a blade tips with its band and opens with the drop)
    float ring = floor(a_u.w / 64.0), i = mod(a_u.w, 64.0), side = i < ${BLADES / 2}.0 ? -1.0 : 1.0, j = mod(i, ${BLADES / 2}.0), level = told(a_v.w, ring * 4.0).r;
    float own = hash(vec2(a_u.w, 5.0)), go = smoothstep(own * 0.55, own * 0.55 + 0.45, u_shape.z);
    formed(u_shape.x, ring, j, side, level, at, u, v);
    if (go > 0.0) {
      vec3 at2, u2, v2;
      formed(u_shape.y, ring, j, side, level, at2, u2, v2);
      at = mix(at, at2, go) + vec3(0.0, 0.0, 3.0 * go * (1.0 - go)); u = mix(u, u2, go); v = mix(v, v2, go);
    }
    float tip = (0.5 * sin(eye.w * 0.31 * size.z + ring * 0.9) - 0.7 * level + 0.5 * mood.y) * (0.4 + 0.6 * size.z);
    v = v * cos(tip) + normalize(cross(u, v)) * length(v) * sin(tip);
    v *= 0.86 + 0.3 * level + 0.25 * mood.z;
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
uniform vec4 u_film;            // the blades' pattern, the screens', how far into the phrase, how sharp the show is
uniform vec4 u_strobe;          // which strobes are lit, of how many groups, how bright, all of them
uniform vec3 u_shape;           // (z: how far the blades are on their way to the next formation)
uniform float u_only;           // (above 0: only its light, this strong, for the air)
in vec2 v_uv;
flat in vec4 v_is;
flat in vec2 v_half;
out vec4 o;
float line(float d, float wide) { return exp(-d * d / (wide * wide)); }
vec3 blade(float ring, float at, float side) {
  float ago = ring * 2.0, v = v_uv.y * 0.5 + 0.5, k = ring / ${RINGS - 1}.0;
  vec4 s = told(at, ago), h = hits(ago);
  s = mix(s, 0.34 * told(at, ago + 5.0) + 0.33 * told(at, ago + 10.0) + 0.33 * told(at, ago + 15.0), 0.55 + 0.4 * mood.y);  // (its large light moves slowly, above all in a roll: the kick's ring is what hits)
  float level = s.r * mix(1.0, 2.0 * (side < 0.0 ? rig.z : rig.w), 0.7);
  float meter = smoothstep(level + 0.05, level - 0.05, v) * (0.35 + 0.65 * v), rim = line(v - level, 0.09) * smoothstep(0.03, 0.15, level);
  vec3 tone = shade(fract(0.75 * k + 0.35 * at + 0.02 * beat.x)), c;
  if (u_film.x < 0.5) c = tone * meter * 1.1 + mix(tone, hot.rgb, 0.6) * rim;                              // the spectrum, each blade a meter
  else if (u_film.x < 1.5) {                                                                                 // spokes that turn
    float turn = at * 6.0 * side + ring * 0.35 - beat.x * 0.25;
    c = tone * pow(0.5 + 0.5 * cos(turn * 6.2832), 6.0) * (0.35 + 1.1 * level) + tone * 0.25 * meter;
  } else if (u_film.x < 2.5) {                                                                               // bars that climb, hard and few
    float own = beat.x + 1.0 - 0.03 * ring, on = step(0.62, fract(sin((floor(at * 9.0) + ring * 3.0 + floor(own) * 7.0) * 12.99) * 43758.5)) * (0.25 + 0.75 * exp(-2.5 * fract(own) * size.z));
    c = mix(tone, hot.rgb, 0.25) * on * (0.4 + 0.8 * sound.x) + tone * rim * 0.6;
  } else {                                                                                                   // waves of light rolling over the rings
    float wave = 0.5 + 0.5 * sin(6.2832 * (k * 1.2 - beat.x * 0.125 + 0.35 * sin(at * 5.0 + eye.w * 0.3)));
    c = shade(fract(k * 0.6 + at * 0.5 + beat.x * 0.03)) * (0.15 + 0.85 * wave * wave * wave) * (0.3 + 0.9 * level) ;
  }
  c += mix(tone, hot.rgb, 0.45) * h.x * h.x * 0.8 * (1.0 - 0.75 * k) * (0.4 + 0.6 * v);                     // the kick runs outwards, ring by ring
  float cell = hash(vec2(at * 977.0 + ring, floor(v * 9.0) + floor(eye.w * 14.0)));
  c += hot.rgb * step(0.91, cell) * beat.w * 1.5 * (1.0 - 0.7 * mood.y) * smoothstep(0.1, 0.8, at);                                 // the hats glitter high up
  return c;
}
vec3 film(vec2 p, float side) {  // what the screens show (p: -1 to 1, side: which of the two)
  vec3 c = vec3(0.0);
  float x = side < 0.0 ? 0.5 - 0.5 * p.x : 0.5 + 0.5 * p.x, y = 0.5 + 0.5 * p.y;  // (x from the stage's side outwards)
  if (u_film.y < 0.5) {        // the spectrum as columns
    float n = 26.0, at = (floor(x * n) + 0.5) / n, level = told(at, 0.0).r, in_ = abs(fract(x * n) - 0.5);
    c = shade(y * 0.8 + 0.2 * at) * smoothstep(0.44, 0.36, in_) * (smoothstep(level * 0.92 + 0.01, level * 0.92 - 0.01, y) + 0.06) + hot.rgb * line(y - level * 0.92 - 0.02, 0.015) * smoothstep(0.44, 0.36, in_);
  } else if (u_film.y < 1.5) {  // the wave of this side
    float w = side < 0.0 ? texelFetch(u_wave, ivec2(int(x * 255.0), 0), 0).r : texelFetch(u_wave, ivec2(int(x * 255.0), 0), 0).g, off = y - 0.5 - 0.42 * w * (0.4 + 0.6 * sound.w);
    c = shade(0.5 + w) * (line(off, 0.02) * 1.3 + 0.35 * line(off, 0.11)) + b.rgb * 0.10 * line(y - 0.5, 0.4) * sound.x;
  } else if (u_film.y < 2.5) {  // the last seconds as ridges, one behind the other
    for (int i = 9; i >= 0; i--) {
      float f = float(i) / 9.0, base = 0.06 + 0.72 * f, level = told(abs(x * 2.0 - 1.0), float(i) * 7.0).r, top = base + level * 0.24 * (1.0 - 0.4 * f);
      if (y < top) c *= 0.12;
      c += mix(shade(1.0 - f), hot.rgb, 0.3 * level) * line(y - top, 0.010 + 0.004 * f) * (1.1 - 0.7 * f);
    }
  } else if (u_film.y < 3.5) {  // rings from the middle, one a beat
    vec2 q = p * vec2(v_half.x / v_half.y, 1.0);
    float r = length(q), ago = r * 62.0;
    c = shade(fract(r * 0.5 - beat.x * 0.06)) * (hits(ago).x * hits(ago).x * 1.5 + told(abs(atan(q.x, q.y)) / 3.1416, ago * 0.5).r * 0.55) * exp(-r * 0.6);
  } else {                      // smoke in the song's colours
    float n = textureLod(u_smoke, vec3(p * vec2(0.42, 0.25), eye.w * 0.05), 0.0).r, m = textureLod(u_smoke, vec3(p.yx * 0.35 + n * 0.55, eye.w * 0.04 + side), 0.0).r;
    c = shade(smoothstep(0.3, 0.7, m)) * smoothstep(0.36, 0.72, n) * (0.35 + 0.9 * sound.y) + hot.rgb * smoothstep(0.66, 0.9, m * (0.8 + 0.4 * sound.x)) * 0.3;
  }
  return c;
}
void main() {
  float px = v_is.w, there = 1.0 - smoothstep(0.35, 0.65, show.y);                          // (over still water only the blades' light is left of it)
  vec2 q = abs(v_uv) * v_half, edge = v_half - q;
  float cover = clamp(min(edge.x, edge.y) / px + 0.5, 0.0, 1.0), on = rig.x;
  vec2 uv = gl_FragCoord.xy / size.xy;
  vec3 light = vec3(0.0), body = below.rgb * 0.35;
  if (v_is.x < 0.5) {
    float ring = floor(v_is.y / 64.0), side = mod(v_is.y, 64.0) < ${BLADES / 2}.0 ? -1.0 : 1.0;
    light = blade(ring, v_is.z, side) * on * (1.0 - 0.8 * sin(3.1416 * u_shape.z)) * smoothstep(0.0, 0.05, min(edge.x, edge.y) - 0.02);
  } else if (v_is.x < 1.5) {
    light = film(v_uv, v_is.y) * on * 0.9 * smoothstep(0.0, 0.1, min(edge.x, edge.y) - 0.1);
    light += mix(shade(0.3), hot.rgb, 0.6 * beat.w) * (0.5 + 2.0 * beat.w) * on * line(min(edge.x, edge.y) - 0.05, 0.05 + 0.07 * beat.w);
  } else if (v_is.x < 2.5) body = below.rgb * 0.22 + (u_only > 0.0 ? vec3(0.0) : textureLod(u_air, uv, 5.0).rgb * 0.05 * (0.3 + 0.7 * step(0.45, fract(v_uv.y * v_is.z * 0.5 + 0.5))));
  else if (v_is.x < 3.5) {
    float group = mod(v_is.y, u_strobe.y), lit = max(u_strobe.w, group == u_strobe.x ? u_strobe.z : 0.0);
    light = mix(hot.rgb, vec3(1.0), 0.5) * lit * 3.2 * (0.6 + 0.4 * step(0.3, fract(v_uv.x * 6.0)));
  } else if (v_is.x < 4.5) {
    float x = abs(v_uv.x), level = told(x * 0.35, x * 12.0).r;
    light = shade(x) * (0.08 + 0.8 * level * smoothstep(level + 0.2, level - 0.1, v_uv.y * 0.5 + 0.5)) * on;
  } else {
    float run = fract(v_uv.x * 1.5 * sign(v_is.y) - beat.x * 0.25);
    light = shade(v_is.z) * on * (0.10 + 0.7 * sound.x * pow(run, 5.0) + 0.7 * hits(8.0 + 18.0 * abs(v_uv.x)).x) + hot.rgb * rig.x * 2.2 * beat.w * step(mod(abs(v_is.y) + floor(beat.x * 4.0 + 0.1), 3.0), 0.5);  // (every third with each hat)
  }
  if (v_is.x < 1.5) {  // (the light's own pixels, where they are large enough to see)
    float pitch = v_is.x < 0.5 ? 0.16 : 0.22, seen = smoothstep(2.2, 5.0, pitch / px);
    vec2 dot_ = fract(v_uv * v_half / pitch) - 0.5;
    light *= mix(1.0, 1.5 * smoothstep(0.52, 0.22, length(dot_)), seen);
  }
  light = min(light, 2.6) * (v_is.x < 0.5 ? 0.35 + 0.65 * there : there);
  o = u_only > 0.0 ? vec4(light * cover * u_only, 0.0) : vec4((body * there + light) * cover, cover * there);
}`;

// ---- the lamps' beams through the haze: a strip along each, brighter where it points at you
const BEAM = `${HEAD}
in vec2 a_corner;               // x: 0 to 1 along it, y: across
in vec4 a_from, a_way, a_light; // its lamp and first radius, its way and how fast it widens, its light and length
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
  float body = exp(-2.6 * r * r) * pow(v_form.x / wide, 0.62) * smoothstep(v_form.z, v_form.z * 0.45, s) * smoothstep(-0.2, 0.2, s);
  o = vec4(v_light * body * (0.30 + 1.9 * toward * toward * toward) * (0.42 + 1.1 * smoothstep(0.35, 0.85, smoke)) * smoothstep(2.0, 11.0, near), 0.0);
}`;
// each lamp's own light: small from the side, a star when it looks at you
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
  v_light = vec4(mix(a_light.rgb, vec3(much), 0.35) * 0.6 * (0.5 + 1.5 * glare), glare);
  gl_Position = P;
}`;
const LENS_LIGHT = `#version 300 es
precision highp float;
in vec2 v_uv;
flat in vec4 v_light;
out vec4 o;
void main() {  // a hot core, a halo, and thin rays while it looks at you
  float r = length(v_uv), core = exp(-r * r * mix(9.0, 160.0, v_light.w)), halo = exp(-r * 5.0) * 0.35 * v_light.w;
  float ray = exp(-abs(v_uv.y) * 70.0) * exp(-abs(v_uv.x) * 3.2) * 0.5 * v_light.w;
  o = vec4(v_light.rgb * (core * 1.6 + halo + ray) * smoothstep(1.0, 0.8, r), 0.0);
}`;
// lasers: thin lines, the haze's grain running along them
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
  gl_Position = dot(a_light.rgb, vec3(1.0)) < 0.01 ? vec4(2.0, 2.0, 2.0, 1.0) : ribbon(a_from.xyz, end, vec2(a_corner.x, a_corner.y), 0.05, 1.5 * ahead.w);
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
  o = vec4((v_light * core + vec3(0.35) * dot(v_light, vec3(0.33)) * core * core) * sqrt(v_thin) * v_near * (0.25 + 1.5 * smoothstep(0.35, 0.75, smoke)) * exp(-v_along * 0.016), 0.0);
}`;
// a laser spread into a sheet: you look up into a slice of the smoke
const SHEET = `${HEAD}
in vec2 a_corner;               // x: across the fan, y: from the laser to its far end
in vec4 a_from, a_one, a_two, a_light;  // the laser and its seed, the fan's two sides (w: its length), its light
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
  o = vec4(v_light.rgb * (0.10 + 1.25 * wisp * wisp) * rays * side * (1.0 - v_fan.y) / (0.25 + 2.5 * v_fan.y) * smoothstep(1.0, 9.0, near), 0.0);
}`;
// the melody as a curtain of light in the sky: its lower edge as high as the note, older notes further out
const CURTAIN = 160;
const AURORA = `${HEAD}${SOUND}
in vec2 a_corner;
in float a_piece;
uniform float u_much;
uniform sampler3D u_smoke;
out vec3 v_at;                  // along, up, how strong
flat out float v_side;
void main() {
  float k = (floor(a_piece * 0.5) + a_corner.x) / ${CURTAIN / 2}.0, side = mod(a_piece, 2.0) * 2.0 - 1.0;
  vec4 v = vec4(0.0);
  for (int i = 0; i < 9; i++) v += voice(k * 100.0 + float(i) * 2.0) / 9.0;                 // (each note glides into the next)
  float x = side * (3.0 + 95.0 * k), fold = textureLod(u_smoke, vec3(x * 0.011, eye.w * 0.012, 0.3), 0.0).r - 0.5;
  float foot = 25.0 + 15.0 * v.r + 14.0 * fold + 9.0 * k, tall = 17.0 + 15.0 * v.g;
  float high = a_corner.y * 0.5 + 0.5;
  v_at = vec3(x, high, u_much * (0.10 + 0.75 * v.g) * smoothstep(-0.02, 0.10, k) * smoothstep(1.0, 0.55, k));
  v_side = side;
  gl_Position = view * vec4(x, foot + high * tall, -${STAGE + 34}.0 - 30.0 * fold + 18.0 * k * k, 1.0);
}`;
const AURORA_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec3 v_at;
flat in float v_side;
out vec4 o;
void main() {
  float ray = textureLod(u_smoke, vec3(v_at.x * 0.09, v_at.y * 0.05, eye.w * 0.06 + v_side), 0.0).r, fine = textureLod(u_smoke, vec3(v_at.x * 0.33, 0.2, eye.w * 0.1), 0.0).r;
  float up_ = smoothstep(0.0, 0.16, v_at.y) * exp(-v_at.y * 2.6) * smoothstep(1.0, 0.6, v_at.y);
  o = vec4(mix(lead.rgb, a.rgb, smoothstep(0.05, 0.75, v_at.y)) * up_ * (0.25 + 1.0 * smoothstep(0.3, 0.8, 0.6 * ray + 0.4 * fine)) * v_at.z, 0.0);
}`;

// ---- the figure in four dimensions: its edges lie on the hypersphere, are turned there and projected into the room
const EDGE = `${HEAD}${RIBBON}
uniform highp sampler2D u_cells;    // two rows a figure: where each edge begins and ends
uniform mat4 u_turns[${ECHOES}];    // the figure's turn now, and a moment ago, and before that…
uniform vec4 u_kind;            // the figure's row and its edges, those of the one it turns into
uniform vec4 u_form;            // how far it has turned into that, how round, how near the eye of the fourth dimension is, how far it has burst
uniform vec4 u_place;           // where it hangs and its size
uniform vec4 u_look;            // its light, its lines' width, how far its echoes show, how white
in vec2 a_corner, a_place;      // (place: the edge, and the piece of it)
flat out vec3 v_light;
vec4 on(float row, float count, float s, out float echo) {
  float e = mod(a_place.x, count);
  echo = floor(a_place.x / count);
  vec4 p = texelFetch(u_cells, ivec2(int(e), int(row) * 2), 0), q = texelFetch(u_cells, ivec2(int(e), int(row) * 2 + 1), 0), m = mix(p, q, s);
  return mix(m, normalize(m), u_form.y);
}
vec3 flat_(vec4 p, vec4 middle, out float w) {
  w = p.w;
  vec3 at = p.xyz / max(u_form.z - p.w, 0.02), out_ = middle.xyz / max(u_form.z - middle.w, 0.05);
  return u_place.xyz + u_place.w * (at + out_ * u_form.w);
}
void main() {
  float ea, eb, own = hash(vec2(a_place.x, 3.0)), go = smoothstep(own * 0.6, own * 0.6 + 0.4, u_form.x), wa, wb;
  float gap = 0.5 * u_form.w / (1.0 + u_form.w), s0 = mix(gap, 1.0 - gap, a_place.y / ${PIECES}.0), s1 = mix(gap, 1.0 - gap, (a_place.y + 1.0) / ${PIECES}.0);
  vec4 p = on(u_kind.x, u_kind.y, s0, ea), q = on(u_kind.x, u_kind.y, s1, ea), m = on(u_kind.x, u_kind.y, 0.5, ea);
  if (go > 0.0) {
    p = mix(p, on(u_kind.z, u_kind.w, s0, eb), go); q = mix(q, on(u_kind.z, u_kind.w, s1, eb), go); m = mix(m, on(u_kind.z, u_kind.w, 0.5, eb), go);
    ea = mix(ea, eb, step(0.5, go));
  }
  if (ea > ${ECHOES - 1}.0 || (ea > 0.5 && u_look.z < 0.01)) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  mat4 turn = u_turns[int(ea)];
  p = turn * p; q = turn * q; m = turn * m;
  vec3 from = flat_(p, m, wa), to = flat_(q, m, wb);
  float w = 0.5 * (wa + wb), deep = 1.0 / max(u_form.z - w, 0.12), fade = ea < 0.5 ? 1.0 : u_look.z * exp(-0.42 * ea);
  gl_Position = ribbon(from, to, a_corner, u_look.y * clamp(deep, 0.35, 3.0) * u_place.w * 0.01, 1.3 * ahead.w);
  v_light = mix(shade(0.5 + 0.5 * w), hot.rgb, clamp(u_look.w + 0.25 * smoothstep(0.5, 1.0, w), 0.0, 1.0)) * u_look.x * fade * clamp(0.35 + 0.4 * deep, 0.3, 1.5);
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
// dust that flows on the same hypersphere (each speck along a circle of the Hopf fibration), around the figure and out
// over the crowd
const MOTE = `${HEAD}
uniform vec4 u_place, u_flow;   // where and how large. The two circles' angles, how near the fourth eye is, how bright
in vec4 a_seed;
out vec3 v_light;
void main() {
  float ca = cos(u_flow.x), sa = sin(u_flow.x), cb = cos(u_flow.y), sb = sin(u_flow.y), own = fract(a_seed.x * 57.3 + a_seed.w * 31.7);
  vec4 q = vec4(a_seed.x * ca - a_seed.y * sa, a_seed.x * sa + a_seed.y * ca, a_seed.z * cb - a_seed.w * sb, a_seed.z * sb + a_seed.w * cb);
  vec3 at = u_place.xyz + u_place.w * q.xzy / max(u_flow.z - q.w, 0.03);
  vec4 P = view * vec4(at, 1.0);
  float far = max(P.w, 0.1), glint = pow(0.5 + 0.5 * sin(eye.w * (1.0 + 3.0 * own) + own * 70.0), 6.0);
  v_light = mix(shade(0.5 + 0.5 * q.w), hot.rgb, 0.3 * glint) * u_flow.w * (0.25 + 0.9 * glint + 2.2 * beat.w * step(0.7, own)) * smoothstep(0.6, 4.0, far);
  gl_PointSize = clamp((0.05 + 0.09 * own) * size.y * 0.5 / (up.w * far) * 2.0, 1.6 * ahead.w, 14.0 * ahead.w);
  gl_Position = P;
}`;
const MOTE_LIGHT = `#version 300 es
precision highp float;
in vec3 v_light;
out vec4 o;
void main() { vec2 p = gl_PointCoord * 2.0 - 1.0; o = vec4(v_light * exp(-dot(p, p) * 3.5), 0.0); }`;

// ---- the crowd: each a silhouette that lands on the beat, hands up as the song asks for them, lit from the stage
const CROWD = `${HEAD}
in vec2 a_corner;
in vec4 a_who;                  // where they stand (x, z), how tall, their seed
out vec2 v_p;
flat out vec4 v_left, v_right;  // elbow and hand
flat out vec4 v_is;             // their seed, how far, metres a pixel, how much of them shows
flat out vec4 v_glow;           // a wristband's light, a phone's
void main() {
  float s = a_who.w, r1 = fract(s * 17.31), r2 = fract(s * 91.7), r3 = fract(s * 47.93), r4 = fract(s * 133.1);
  bool plays = a_who.z > 2.0;                                                               // (the one on the stage)
  vec3 foot = vec3(a_who.x, plays ? 4.1 : 0.0, a_who.y);
  float far = -(foot.z - eye.z), at = beat.x + (r1 - 0.5) * 0.16, ph = fract(at), air_ = 4.0 * ph * (1.0 - ph), lively = clamp(show.w * 4.0, 0.0, 1.0);
  if (far < 1.5 || foot.z < mix(-90.0, -7.0 - 4.0 * r3, smoothstep(0.3, 0.6, show.y))) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float hop = show.w * (0.45 + 0.75 * r2) * air_, sway = sin(eye.w * 0.7 + foot.x * 0.13 + r1 * 2.0) * 0.07 * (1.0 - lively) + sin((at + floor(r4 * 2.0)) * 3.1416) * 0.05 * lively;
  float up_ = smoothstep(r3 - 0.08, r3 + 0.08, show.z * 1.16 - 0.08), pump = (0.10 * exp(-5.0 * ph) - 0.05 * air_) * lively, wave = sin(eye.w * 0.9 + foot.x * 0.15 + r2) * 0.16 * (1.0 - lively);
  float two = step(0.42, r1), clap = step(0.86, r4) * lively, reach = 1.88 + 0.22 * r2 + pump;
  vec2 restL = vec2(-0.12 - 0.09 * r1, 1.06 + 0.10 * r2 + 0.05 * air_), restR = vec2(0.10 + 0.11 * r4, 1.08 + 0.14 * r3 - 0.04 * air_);
  vec2 highL = mix(vec2(-0.20 - 0.22 * r4 + wave, reach - 0.06 * r1), vec2(-0.03 - 0.12 * air_, 1.93), clap), highR = mix(vec2(0.20 + 0.20 * r2 + wave, reach), vec2(0.03 + 0.12 * air_, 1.93), clap);
  vec2 hl = mix(restL, highL, up_ * two), hr = mix(restR, highR, up_);
  vec2 sl = vec2(-0.18, 1.39), sr = vec2(0.18, 1.39);
  vec2 el = mix(sl, hl, 0.5) + vec2(-0.075, -0.03), er = mix(sr, hr, 0.5) + vec2(0.075, -0.03);
  v_left = vec4(el, hl); v_right = vec4(er, hr);
  float foot_ = (0.75 * smoothstep(9.0, 14.0, far) + 0.40 * smoothstep(15.0, 22.0, far) * smoothstep(5.0, 2.8, eye.y)) * (1.0 - show.y);  // (no larger than what others leave to see)
  vec2 q = vec2((a_corner.x * 2.0 - 1.0) * mix(0.38, 0.66, up_), mix(foot_, mix(1.90, 2.32, up_), a_corner.y * 0.5 + 0.5));
  float shoulders = step(0.988, r2) * step(9.0, far) * 0.72;  // (a few sit on a friend's shoulders)
  vec3 at_ = foot + vec3(right.x, 0.0, right.z) * (q.x + sway * (q.y - 0.6)) + vec3(0.0, q.y * (plays ? 1.1 : a_who.z) + (plays ? 0.2 * hop : hop) + shoulders, 0.0);
  v_p = q;
  v_is = vec4(s, far, far * up.w * 2.0 / size.y, smoothstep(1.5, 2.6, far));
  float ripple = 0.5 + 0.5 * sin(far * 0.35 - beat.x * 1.5708 + foot.x * 0.05);
  v_glow = vec4(step(r4, 0.4) * (0.10 + 3.0 * beat.w * step(0.5, fract(r4 * 9.0 + floor(beat.x * 2.0) * 0.37)) + 0.9 * beat.y * ripple) * (0.35 + 0.65 * mood.x), step(r4, 0.34) * up_ * (1.0 - lively), r1, 0.0);
  vec2 pool = 0.5 + 0.5 * sin(vec2(foot.x * 0.15 + 2.5 * sin(beat.x * 0.196), foot.z * 0.24 + beat.x * 0.39));
  v_glow.w = 0.55 + 4.0 * pool.x * pool.x * pool.x * pool.y * pool.y;                       // (pools of light wander over them)
  gl_Position = view * vec4(at_, 1.0);
}`;
const CROWD_LIGHT = `${HEAD}
uniform sampler2D u_air;
in vec2 v_p;
flat in vec4 v_left, v_right, v_is, v_glow;
out vec4 o;
float both(float d, float e) { float h = clamp(0.5 + (d - e) / 0.08, 0.0, 1.0); return mix(d, e, h) - 0.04 * h * (1.0 - h); }  // (two shapes as one, without a seam)
float bone(vec2 p, vec2 a_, vec2 b_, float r0, float r1) { vec2 pa = p - a_, ba = b_ - a_; float h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0); return length(pa - ba * h) - mix(r0, r1, h); }
void main() {
  vec2 p = v_p, uv = gl_FragCoord.xy / size.xy;
  float s = v_is.x, hair = fract(s * 7.77), px = v_is.z, wide_ = abs(p.x) - 2.5 * px;
  if (wide_ > 0.34 && p.y < 1.0 || min(length(p - v_right.zw), length(p - vec2(0.0, 1.45))) > 0.62 && length(p - v_left.zw) > 0.5 && p.y > 1.0) discard;  // (nothing of them here)
  vec2 h = p - vec2(0.0, 1.635);
  float d = length(h * vec2(1.14, 0.90)) - 0.100;                                          // the head
  d += 0.005 * sin(h.x * 95.0 + s * 40.0) * sin(h.y * 80.0 + s * 70.0) * step(-0.02, h.y);
  if (hair < 0.3) d = min(d, bone(p, vec2(0.0, 1.69), vec2(0.0, 1.47), 0.108, 0.125));       // long hair
  else if (hair < 0.42) d = min(d, length(h - vec2(0.03, 0.135)) - 0.05);                  // a bun
  else if (hair < 0.55) d = min(d, max(abs(h.x - 0.05) - 0.13, abs(h.y - 0.045) - 0.012));  // a cap
  d = both(d, bone(p, vec2(0.0, 1.58), vec2(0.0, 1.44), 0.050, 0.075));
  float body = max(abs(p.x) - mix(0.14, 0.185, smoothstep(0.95, 1.38, p.y)), p.y - 1.42 + 0.5 * p.x * p.x) - 0.035;
  d = both(d, max(body, length(p - vec2(0.0, 1.13)) - 0.40));
  if (p.y < 1.0) d = min(d, min(bone(p, vec2(-0.09, 0.85), vec2(-0.10, 0.05), 0.10, 0.06), bone(p, vec2(0.09, 0.85), vec2(0.11, 0.05), 0.10, 0.06)));
  d = both(d, both(bone(p, vec2(-0.18, 1.39), v_left.xy, 0.058, 0.043), bone(p, v_left.xy, v_left.zw, 0.043, 0.031)));
  d = both(d, both(bone(p, vec2(0.18, 1.39), v_right.xy, 0.058, 0.043), bone(p, v_right.xy, v_right.zw, 0.043, 0.031)));
  d = both(d, min(length((p - v_left.zw) * vec2(1.25, 0.85)) - 0.045, length((p - v_right.zw) * vec2(1.25, 0.85)) - 0.045));
  float cover = clamp(0.5 - d / px, 0.0, 1.0) * v_is.w;
  vec2 n = vec2(dFdx(d), dFdy(d));
  n /= max(length(n), 1e-5);
  vec3 behind = textureLod(u_air, uv + n * 0.03, 3.5).rgb, wide = textureLod(u_air, uv + vec2(0.0, 0.06), 6.0).rgb;
  float edge = exp(min(d, 0.0) / max(0.013, 1.1 * px)), away = 1.0 - exp(-v_is.y * 0.024);
  vec3 stage_ = mix(shade(0.5 + 0.5 * sin(uv.x * 5.0 + beat.x * 0.2)), hot.rgb, 0.15) * rig.x * (0.16 + 0.55 * beat.y + 0.3 * sound.x) + hot.rgb * rig.y * 0.9;  // (what the stage throws at them)
  vec3 c = below.rgb * 0.30 + (behind * 1.1 + stage_ * v_glow.w * (0.45 + 0.55 * exp(-v_is.y * 0.03))) * edge * (0.08 + 0.92 * max(n.y, 0.0) * max(n.y, 0.0)) + wide * 0.06;
  c = mix(c, wide * 0.55 + below.rgb * 0.4, away * 0.72);                                   // (the haze between you and them)
  vec2 t = p - v_right.zw;
  float reach = max(0.022, 1.1 * px);
  vec3 glow = shade(fract(s * 3.7)) * v_glow.x * exp(-dot(t + vec2(0.0, 0.05), t + vec2(0.0, 0.05)) / (reach * reach)) * 1.4;
  vec2 ph = abs(t - vec2(0.0, 0.06)) - vec2(0.030, 0.055);
  glow += mix(hot.rgb, vec3(1.0, 0.9, 0.75), 0.5) * v_glow.y * (1.1 * clamp(0.5 - max(ph.x, ph.y) / px, 0.0, 1.0) + 0.35 * exp(-length(t - vec2(0.0, 0.06)) * 16.0));
  o = vec4(c * cover + glow * v_is.w, cover);
}`;

// ---- what is thrown into the air: smoke and flame jets (into the air), sparks and fireworks, confetti
const PUFF = `${HEAD}
uniform vec4 u_jets[${JETS}];   // where each stands, and the seconds since it was fired
uniform vec4 u_jet;             // flames (1) or cold smoke (0), its strength, its height, its side drift
in vec2 a_corner;
in vec4 a_seed;                 // its jet, its place in the jet, two of chance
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
  vec3 fire = mix(vec3(1.0, 0.52, 0.16), vec3(0.85, 0.13, 0.02), smoothstep(0.05, 0.7, k)) * 1.1, cold = mix(vec3(0.8), shade(a_seed.w), 0.35) * (0.25 + 0.75 * exp(-rise * 0.07));
  v_light = mix(cold * 0.75, fire * 1.3, u_jet.x) * u_jet.y * (1.0 - k) * (1.0 - k) * smoothstep(0.0, 0.05, k);
  v_uv = q;
  gl_Position = view * vec4(at + right.xyz * e.x + up.xyz * e.y, 1.0);
}`;
const PUFF_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in vec2 v_uv;
flat in vec3 v_light;
out vec4 o;
void main() {
  float r = dot(v_uv, v_uv), n = textureLod(u_smoke, vec3(v_uv * 0.23, v_light.r + eye.w * 0.2), 0.0).r;
  o = vec4(v_light * max(1.0 - r, 0.0) * smoothstep(0.25, 0.7, n + 0.25 * (1.0 - r)), 0.0);
}`;
const SPARK = `${HEAD}${RIBBON}
uniform vec4 u_spots[${SPOTS}], u_tints[${SPOTS}];  // where each is, the seconds since it burst, its light and size
uniform float u_shells;         // fireworks (1) or fountains of sparks (0)
in vec2 a_corner;
in vec4 a_seed;                 // three of chance, and its spot
flat out vec3 v_light;
vec3 there(vec4 spot, float big, float age) {
  float turn = a_seed.x * 6.2832, high = a_seed.y * 2.0 - 1.0;
  if (u_shells > 0.5) return spot.xyz + vec3(cos(turn) * sqrt(1.0 - high * high), high, sin(turn) * sqrt(1.0 - high * high)) * big * (0.86 + 0.14 * a_seed.z) * (1.0 - exp(-2.4 * age)) - vec3(0.0, 1.1 * age * age, 0.0);
  float out_ = 1.9 * a_seed.y;
  return spot.xyz + vec3(cos(turn) * out_, big * (0.7 + 0.3 * a_seed.z), sin(turn) * out_) * age - vec3(0.0, 4.9 * age * age, 0.0);
}
void main() {
  vec4 spot = u_spots[int(a_seed.w)], tint = u_tints[int(a_seed.w)];
  float life = u_shells > 0.5 ? 2.6 : 0.95 + 0.5 * a_seed.z, age = u_shells > 0.5 ? spot.w - 0.05 * a_seed.z : fract(eye.w / life + a_seed.x * 7.1 + a_seed.z) * life, k = age / life;
  if (age < 0.0 || k > 1.0 || dot(tint.rgb, vec3(1.0)) < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float back = u_shells > 0.5 ? 0.05 + 0.10 * k : 0.035, crackle = u_shells > 0.5 ? mix(1.0, 0.3 + 1.4 * step(0.5, fract(a_seed.z * 31.0 + eye.w * 7.0)), smoothstep(0.45, 0.7, k)) : 1.0;
  gl_Position = ribbon(there(spot, tint.w, max(age - back, 0.0)), there(spot, tint.w, age), a_corner, u_shells > 0.5 ? 0.32 : 0.05, 1.3 * ahead.w);
  v_light = mix(tint.rgb, hot.rgb, 0.8 * exp(-k * 9.0)) * pow(1.0 - k, 1.4) * crackle * 1.5 * (0.4 + 0.6 * a_corner.x);
}`;
const PAPER = `${HEAD}
uniform float u_age;            // since it was shot into the air. Below 0: lanterns instead, rising from the shore
in vec2 a_corner;
in vec4 a_seed;
out vec2 v_uv;
flat out vec4 v_light;
void main() {
  float fall = 1.5 + 1.1 * a_seed.w, top = 10.0 + 15.0 * a_seed.y, own = fract(a_seed.x * 31.7 + a_seed.z * 17.3), age = u_age - 0.25 * own;
  if (u_age < 0.0) {
    float k = fract(a_seed.w + eye.w * (0.010 + 0.006 * own));
    vec3 at = vec3((a_seed.x * 2.0 - 1.0) * 46.0 + 1.5 * sin(eye.w * 0.2 + own * 30.0), 0.5 + 40.0 * k, -14.0 - 50.0 * a_seed.z);
    vec4 P = view * vec4(at, 1.0);
    P.xy += vec2(a_corner.x * 2.0 - 1.0, a_corner.y) * vec2(size.y / size.x, 1.0) / up.w * 1.1;
    v_uv = vec2(a_corner.x * 2.0 - 1.0, a_corner.y);
    v_light = vec4(mix(vec3(1.0, 0.62, 0.28), a.rgb, 0.35) * -u_age * (0.75 + 0.25 * sin(eye.w * (1.5 + own) + own * 60.0)) * smoothstep(0.0, 0.05, k) * smoothstep(1.0, 0.7, k), 0.0);
    gl_Position = P;
    return;
  }
  float side = a_seed.x < 0.5 ? -1.0 : 1.0, shot = 1.0 - exp(-2.6 * max(age, 0.0)), falling = max(age - 0.9, 0.0);
  vec3 from = vec3(side * 15.0, 3.0, -${STAGE - 7}.0), to = vec3((a_seed.x * 2.0 - 1.0) * 30.0, top, mix(-${STAGE - 8}.0, 3.0, a_seed.z));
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

// ---- the figures: regular bodies of the fourth dimension, with their corners on the hypersphere, and two families of
// circles on it. Each is EDGES long: one with fewer edges repeats, and the repeats show it as it was a moment ago
function* corners(n) { for (let i = 0; i < 2 ** n; i++) yield Array.from({ length: n }, (_, k) => (i >> k) & 1 ? 1 : -1); }
const dot = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2] + p[3] * q[3];
const unit = (p) => { const l = Math.hypot(...p); return p.map((x) => x / l); };
const joined = (points, near) => {  // the pairs of corners this close (by their dot product)
  const pairs = [];
  for (let i = 0; i < points.length; i++) for (let j = i + 1; j < points.length; j++) if (Math.abs(dot(points[i], points[j]) - near) < 0.01) pairs.push([points[i], points[j]]);
  return pairs;
};
export const FIGURES = {
  tesseract: () => joined([...corners(4)].map(unit), 0.5),                                   // 32 edges, 8 cubes
  cross: () => joined([0, 1, 2, 3].flatMap((k) => [1, -1].map((s) => [0, 1, 2, 3].map((i) => (i === k ? s : 0)))), 0),  // 24 edges, 16 cells
  octaplex: () => joined(twentyfour(), 0.5),                                                 // 96 edges, 24 octahedra: only the fourth dimension has it
  tetraplex: () => joined(sixhundred(), (1 + Math.sqrt(5)) / 4),                            // 720 edges, 600 cells
  dodecaplex: () => {                                                                       // 1200 edges, 120 dodecahedra: the other's cells are its corners
    const points = sixhundred(), near = points.map((p, i) => points.flatMap((q, j) => (j !== i && dot(p, q) > 0.8 ? [j] : []))), faces = new Map(), pairs = [];
    points.forEach((p, i) => { for (const j of near[i]) if (j > i) for (const k of near[j]) if (k > j && near[i].includes(k)) for (const l of near[k]) if (l > k && near[i].includes(l) && near[j].includes(l)) {
      const cell = [i, j, k, l], middle = unit([0, 1, 2, 3].map((c) => cell.reduce((sum, n) => sum + points[n][c], 0)));
      for (const out of cell) { const face = cell.filter((n) => n !== out).join(); if (faces.has(face)) pairs.push([faces.get(face), middle]); else faces.set(face, middle); }
    } });
    return pairs;
  },
  hopf: () => circles(60, 20, (i, t) => {                                                    // 60 linked circles, each touching every other's ring once
    const ring = i % 4, turn = ((i - ring) / 60 + ring / 16) * TAU, high = [0.28, 0.6, 0.97, 1.29][ring];
    return [Math.cos(high) * Math.cos(t + turn), Math.cos(high) * Math.sin(t + turn), Math.sin(high) * Math.cos(t), Math.sin(high) * Math.sin(t)];
  }),
  torus: () => [...circles(24, 25, (i, t) => [Math.cos((i / 24) * TAU), Math.sin((i / 24) * TAU), Math.cos(t), Math.sin(t)].map((x) => x * Math.SQRT1_2)),  // the flat torus: a sheet without a bend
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

// ---- what sort of show it is, by the song's kinds and moods: how much of each effect, how sharply it all moves, how
// the crowd behaves, and which figures and screens suit it. Songs between two kinds get a show between them
const SHAPE = { arches: 0, tunnel: 1, walls: 2, ceiling: 3, wings: 4, galaxy: 5 };  // (PANEL, formed())
export const SHOWS = {
  hard: { lamps: 1, lasers: 0.45, strobes: 1, flames: 1, smoke: 0.6, sparks: 0.3, paper: 0, shells: 0.2, sheets: 0.3, aurora: 0.15, water: 0, jump: 0.34, hands: 0.55, sharp: 1, pale: 0.35, quick: 1.35, figures: ["tesseract", "cross", "octaplex"], blades: [2, 0, 2, 1], films: [2, 0, 1], shapes: [SHAPE.arches, SHAPE.walls, SHAPE.tunnel, SHAPE.wings] },
  rave: { lamps: 1, lasers: 1, strobes: 0.7, flames: 0, smoke: 0.7, sparks: 0.6, paper: 1, shells: 1, sheets: 1, aurora: 0.7, water: 0, jump: 0.32, hands: 0.85, sharp: 0.6, pale: 0, quick: 1.1, figures: ["dodecaplex", "hopf", "tetraplex"], blades: [0, 3, 1, 0], films: [3, 0, 4], shapes: [SHAPE.arches, SHAPE.wings, SHAPE.ceiling, SHAPE.galaxy, SHAPE.tunnel] },
  techno: { lamps: 0.85, lasers: 0.55, strobes: 0.6, flames: 0, smoke: 0.35, sparks: 0, paper: 0, shells: 0, sheets: 0.6, aurora: 0.15, water: 0, jump: 0.15, hands: 0.3, sharp: 0.8, pale: 0.4, quick: 0.9, figures: ["octaplex", "tesseract", "torus"], blades: [2, 1, 0, 2], films: [2, 1, 3], shapes: [SHAPE.walls, SHAPE.ceiling, SHAPE.tunnel, SHAPE.arches] },
  psy: { lamps: 0.8, lasers: 0.9, strobes: 0.4, flames: 0.3, smoke: 0.4, sparks: 0.3, paper: 0.3, shells: 0.2, sheets: 0.8, aurora: 0.6, water: 0, jump: 0.24, hands: 0.55, sharp: 0.4, pale: 0, quick: 1.15, figures: ["torus", "tetraplex", "hopf"], blades: [1, 3, 1, 0], films: [4, 3, 0], shapes: [SHAPE.galaxy, SHAPE.tunnel, SHAPE.arches, SHAPE.wings] },
  dance: { lamps: 0.95, lasers: 0.45, strobes: 0.4, flames: 0.1, smoke: 0.6, sparks: 0.7, paper: 1, shells: 0.5, sheets: 0.45, aurora: 0.45, water: 0, jump: 0.24, hands: 0.7, sharp: 0.45, pale: 0, quick: 1, figures: ["hopf", "octaplex", "dodecaplex"], blades: [0, 3, 0, 1], films: [0, 4, 3], shapes: [SHAPE.arches, SHAPE.ceiling, SHAPE.wings, SHAPE.galaxy] },
  bass: { lamps: 0.95, lasers: 0.6, strobes: 0.7, flames: 0.7, smoke: 1, sparks: 0.3, paper: 0.2, shells: 0.2, sheets: 0.4, aurora: 0.2, water: 0, jump: 0.3, hands: 0.55, sharp: 0.9, pale: 0.15, quick: 1, figures: ["octaplex", "torus", "tesseract"], blades: [0, 2, 1, 0], films: [1, 3, 0], shapes: [SHAPE.wings, SHAPE.arches, SHAPE.walls, SHAPE.tunnel] },
  rock: { lamps: 1, lasers: 0.1, strobes: 0.5, flames: 0.8, smoke: 0.4, sparks: 0.8, paper: 0.3, shells: 0.3, sheets: 0, aurora: 0.3, water: 0, jump: 0.2, hands: 0.6, sharp: 0.6, pale: 0.25, quick: 0.9, figures: ["cross", "tesseract", "octaplex"], blades: [0, 1, 3, 0], films: [1, 0, 2], shapes: [SHAPE.arches, SHAPE.walls, SHAPE.wings] },
  calm: { lamps: 0.4, lasers: 0, strobes: 0, flames: 0, smoke: 0, sparks: 0, paper: 0, shells: 0, sheets: 0.12, aurora: 1.1, water: 1, jump: 0, hands: 0.3, sharp: 0, pale: 0, quick: 0.45, figures: ["hopf", "dodecaplex", "torus"], blades: [3, 3, 3, 3], films: [4, 1, 4], shapes: [SHAPE.galaxy, SHAPE.arches, SHAPE.ceiling] },
};
const KNOBS = Object.keys(SHOWS.calm).filter((k) => typeof SHOWS.calm[k] === "number");
// how much of each show a song wants (0-1 each)
export function suits(kinds, m) {
  const of = (name) => kinds[name] || 0, still = clamp(m.relaxed * 1.25 - 0.9 * m.party - 0.4 * m.dance);
  return {
    hard: of("hard"), rave: of("rave") * (1 - 0.4 * of("hard")), techno: of("techno") * (1 - 0.3 * of("rave")), psy: 1.1 * of("psy"),
    dance: 0.12 + 0.8 * Math.max(of("dance"), of("disco"), of("chip")), bass: 0.95 * Math.max(of("bass"), 0.85 * of("hiphop")),
    rock: Math.max(of("rock"), of("metal")), calm: Math.max(still, of("calm") * (1 - m.party)),
  };
}

// where the lamps hang: over the blades, along the floor, on the two wings, and on two towers in the crowd
const lamps = () => {
  const list = [], add = (group, u, x, y, z) => list.push({ group, u, x, y, z });
  for (let i = 0; i < 16; i++) { const u = (i / 15) * 2 - 1, t = Math.PI / 2 - u * 1.22; add(0, u, 20.6 * Math.cos(t), 13 + 20.6 * Math.sin(t), -STAGE + 10); }
  for (let i = 0; i < 14; i++) { const u = (i / 13) * 2 - 1; add(1, u, 21 * u, 3.6, -STAGE + 7); }
  for (let i = 0; i < 10; i++) add(2, (i % 5) / 2 - 1, i < 5 ? -41 : 41, 6 + (i % 5) * 3.8, -STAGE + 9);
  for (let i = 0; i < 8; i++) add(3, (i % 4) / 1.5 - 1, i < 4 ? -21 : 21, 8 + (i % 4) * 1.1, -20);
  return list;
};
// where the lasers stand
const PROJECTORS = [[-19, 3.8], [19, 3.8], [-8, 3.8], [8, 3.8], [-13, 28], [13, 28]];
// the stage, from back to front: kind and number, its middle, half its width and half its height as arrows, its place
const stage = () => {
  const list = [], add = (kind, id, at, u, v, place = 0) => list.push(...at, kind, ...u, id, ...v, place);
  for (let i = 0; i < 18; i++) {  // rays of light around it all
    const t = Math.PI / 2 - ((i / 17) * 2 - 1) * 1.75, c = Math.cos(t), s = Math.sin(t), r = 24.6 + (i % 2) * 1.6;
    add(TUBE, i + 1, [r * c, 13 + r * s, -STAGE + 9], [(2.6 + (i % 2) * 1.6) * c, (2.6 + (i % 2) * 1.6) * s, 0], [-0.11 * s, 0.11 * c, 0], i % 2);
  }
  for (let ring = 0; ring < RINGS; ring++) for (let i = 0; i < BLADES; i++) {
    const half = BLADES / 2, left = i < half, j = i % half, place = (j + 0.5) / half, t = -0.42 + place * (Math.PI / 2 + 0.42), c = (left ? -1 : 1) * Math.cos(t), s = Math.sin(t);
    const r = 7.4 + ring * 1.95, wide = (r * (Math.PI / 2 + 0.42)) / half / 2 * 0.8;
    add(BLADE, ring * 64 + i, [r * c, 13 + r * s, -STAGE + ring * 1.4], [-s * wide, c * wide, 0], [0.84 * c, 0.84 * s, 0], place);
  }
  for (const side of [-1, 1]) {
    add(SCREEN, side, [side * 31.6, 11.8, -STAGE + 9], [6.6, 0, side * 2.6], [0, 5.0, 0]);
    for (let k = 0; k < 7; k++) add(DARK, k, [side * 22.6, 23 - k * 1.35, -STAGE + 9.5 + 0.02 * k * k], [0.95, 0, 0], [0, 0.6, 0], 3);
    add(DARK, 9, [side * 41, 13, -STAGE + 9], [0.35, 0, 0], [0, 13, 0], 40);
    add(TUBE, side, [side * 41.9, 13, -STAGE + 9], [0, 11, 0], [0.09, 0, 0], 0.5);
  }
  add(FRONT, 0, [0, 2.75, -STAGE + 8], [24, 0, 0], [0, 0.42, 0]);
  add(FRONT, 1, [0, 4.35, -STAGE + 7], [3.1, 0, 0], [0, 0.95, 0]);
  for (let i = 0; i < 12; i++) { const u = (i / 11) * 2 - 1; add(STROBE, i, [u * 20.5, 3.75, -STAGE + 7.5], [0.85, 0, 0], [0, 0.17, 0]); }
  for (let i = 0; i < 12; i++) { const t = Math.PI / 2 - ((i / 11) * 2 - 1) * 1.3, c = Math.cos(t), s = Math.sin(t); add(STROBE, i + 2, [21.7 * c, 13 + 21.7 * s, -STAGE + 10], [-0.9 * s, 0.9 * c, 0], [0.17 * c, 0.17 * s, 0]); }
  for (const side of [-1, 1]) { add(DARK, 9, [side * 21, 5.5, -20], [0.16, 0, 0], [0, 6.2, 0], 30); }
  return new Float32Array(list);
};
// the crowd, the farthest first: closer together than a crowd is up front, thinning towards the shore of a calm show
const crowd = () => {
  const list = [0.3, -STAGE + 6.2, 9, 0.62];  // (and before them all, on the stage, whoever plays)
  for (let row = 0; row < 38; row++) {
    const z = -37 + row * 0.92 + 0.004 * row * row, far = Math.max(1.5 - z, 2), side = Math.min(5 + far * 1.35, 46), gap = 0.66 + 0.006 * far;
    for (let x = -side; x < side; x += gap) list.push(x + (Math.random() - 0.5) * 0.5, z + (Math.random() - 0.5) * 0.7, 0.93 + 0.17 * Math.random(), Math.random());
  }
  return new Float32Array(list);
};
// where you may stand and look: in the crowd, off to a side, near the stage, or up on a crane. The view drifts from one
// to the next over some bars, never faster: the beat moves the lights, not your head
const VIEWS = [[0, 2.0, 2, 0, 12.5], [-8, 2.05, -5, 2.5, 12.5], [4, 7, 5, 0, 11.5], [6, 2.05, -13, -1.5, 14], [12, 2.6, 0, -3, 12], [-3, 12, 4, 0, 9.5], [-13, 4.5, 3, 3, 12], [1, 2.0, -8, 0, 14]];

// turns in the plane of two of the four axes, one after the other, into `out`
const turned = (out, by) => {
  out.fill(0);
  out[0] = out[5] = out[10] = out[15] = 1;
  const PLANES = turned.planes;
  for (let k = 0; k < 6; k++) {
    const c = Math.cos(by[k]), s = Math.sin(by[k]), i = PLANES[2 * k], j = PLANES[2 * k + 1];
    for (let col = 0; col < 4; col++) { const p = out[4 * col + i], q = out[4 * col + j]; out[4 * col + i] = c * p - s * q; out[4 * col + j] = s * p + c * q; }
  }
};
turned.planes = [0, 3, 1, 2, 1, 3, 2, 3, 0, 2, 0, 1];  // (xw, yz, yw, zw, xz: the upright's own turn, xy)

const AIM = { fan: 0, cross: 1, rise: 2, meet: 3, wave: 4, roll: 5, crowd: 6, split: 7 };
const GATE = { hold: 0, pump: 1, odds: 2, run: 3, sides: 4, out: 5, chance: 6, breathe: 7 };
// what the operator plays when: calm stretches, a groove, the peak
const CUES = {
  low: { aims: [AIM.rise, AIM.fan, AIM.split, AIM.cross], gates: [GATE.breathe, GATE.breathe, GATE.hold], lasers: [3, 0] },
  mid: { aims: [AIM.fan, AIM.cross, AIM.wave, AIM.rise, AIM.split, AIM.roll], gates: [GATE.pump, GATE.odds, GATE.out, GATE.sides, GATE.run], lasers: [0, 1, 2, 3] },
  high: { aims: [AIM.wave, AIM.roll, AIM.cross, AIM.crowd, AIM.fan, AIM.split], gates: [GATE.pump, GATE.run, GATE.odds, GATE.sides, GATE.out, GATE.chance], lasers: [0, 1, 2, 4, 1] },
};

function festival(kit) {
  const { gl, heard, now } = kit;
  // ---- the drawing's parts
  const grid = (n) => { const list = []; for (let i = 0; i < n; i++) { const a = i / n, b = (i + 1) / n; list.push(a, -1, b, -1, b, 1, a, -1, b, 1, a, 1); } return new Float32Array(list); };
  const frame = new Float32Array(16 + 4 * FRAME.length), block = gl.createBuffer(), slot = Object.fromEntries(FRAME.map((name, i) => [name, 16 + 4 * i]));
  gl.bindBuffer(gl.UNIFORM_BUFFER, block);
  gl.bufferData(gl.UNIFORM_BUFFER, frame.byteLength, gl.DYNAMIC_DRAW);
  const UNITS = { u_smoke: 6, u_sound: 7, u_wave: 8, u_cells: 9, u_air: 10, u_src: 11, u_mirror: 12 };  // (each texture keeps its unit)
  const program = (vertex, light) => {
    const prog = kit.program(vertex, light), at = gl.getUniformBlockIndex(prog.p, "Frame");
    if (at !== gl.INVALID_INDEX) gl.uniformBlockBinding(prog.p, at, 0);
    gl.useProgram(prog.p);
    for (const [name, unit_] of Object.entries(UNITS)) if (prog.at[name]) gl.uniform1i(prog.at[name], unit_);
    return prog;
  };
  // a drawing: its program, a shape of `n` pieces that each instance draws, and the instances' own values
  const mesh = (vertex, light, n, fields, data, moving = false) => {
    const prog = program(vertex, light), vao = gl.createVertexArray(), shape = grid(n), size = fields.reduce((sum, [, k]) => sum + k, 0), buffers = [gl.createBuffer(), gl.createBuffer()];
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
    return { ...prog, vao, data, buffer: buffers[1], corners: 6 * n, count: data.length / size };
  };
  const texture = (unit_, kind, make, filter, wrap) => {
    const t = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit_);
    gl.bindTexture(kind, t);
    make();
    for (const key of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(kind, key, filter);
    for (const key of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, ...(kind === gl.TEXTURE_3D ? [gl.TEXTURE_WRAP_R] : [])]) gl.texParameteri(kind, key, wrap);
    return t;
  };
  const sheet = (unit_, mips) => {  // to draw into and read from (light past full where the card can hold it)
    const s = { texture: gl.createTexture(), buffer: gl.createFramebuffer(), unit: unit_, w: 0, h: 0 };
    s.size = (w, h) => {
      if (s.w === w && s.h === h) return;
      Object.assign(s, { w, h });
      gl.activeTexture(gl.TEXTURE0 + unit_);
      gl.bindTexture(gl.TEXTURE_2D, s.texture);
      if (kit.wide()) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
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
  for (let e = 0; e < EDGES; e++) for (let k = 0; k < PIECES; k++) places.set([e, k], 2 * (e * PIECES + k));
  const D = {
    haze: program(FULL, HAZE), copy: program(FULL, COPY), sky: program(FULL, SKY),
    panel: mesh(PANEL, PANEL_LIGHT, 1, [["a_at", 4], ["a_u", 4], ["a_v", 4]], stage()),
    beam: mesh(BEAM, BEAM_LIGHT, 10, HUNG, beams, true), lens: mesh(LENS, LENS_LIGHT, 1, HUNG, beams, true),
    laser: mesh(LASER, LASER_LIGHT, 1, HUNG, lines, true), sheet: mesh(SHEET, SHEET_LIGHT, 12, [["a_from", 4], ["a_one", 4], ["a_two", 4], ["a_light", 4]], fans, true),
    aurora: mesh(AURORA, AURORA_LIGHT, 1, [["a_piece", 1]], Float32Array.from({ length: CURTAIN }, (_, i) => i)),
    edge: mesh(EDGE, EDGE_LIGHT, 1, [["a_place", 2]], places), crowd: mesh(CROWD, CROWD_LIGHT, 1, [["a_who", 4]], crowd()),
    puff: mesh(PUFF, PUFF_LIGHT, 1, [["a_seed", 4]], seeds(JETS * PUFFS, (i) => [i % JETS, Math.floor(i / JETS) / PUFFS, chance(), chance()])),
    spark: mesh(SPARK, EDGE_LIGHT, 1, [["a_seed", 4]], seeds(SPARKS, (i) => [chance(), chance(), chance(), i % SPOTS])),
    paper: mesh(PAPER, PAPER_LIGHT, 1, [["a_seed", 4]], seeds(CONFETTI, () => [chance(), chance(), chance(), chance()])),
  };
  D.mote = { ...program(MOTE, MOTE_LIGHT), vao: gl.createVertexArray() };
  gl.bindVertexArray(D.mote.vao);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, seeds(DUST, sphere), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(gl.getAttribLocation(D.mote.p, "a_seed"));
  gl.vertexAttribPointer(gl.getAttribLocation(D.mote.p, "a_seed"), 4, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);
  const air = sheet(10, true), haze = sheet(11, false), mirror = sheet(12, true);
  texture(6, gl.TEXTURE_3D, () => { gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1); gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8, SMOKE, SMOKE, SMOKE, 0, gl.RED, gl.UNSIGNED_BYTE, smoke()); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4); }, gl.LINEAR, gl.REPEAT);
  const soundSheet = texture(7, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, WIDTH, ROWS, 0, gl.RGBA, gl.FLOAT, new Float32Array(4 * WIDTH * ROWS)), gl.NEAREST, gl.CLAMP_TO_EDGE);
  const waveSheet = texture(8, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, 256, 1, 0, gl.RG, gl.FLOAT, null), gl.NEAREST, gl.CLAMP_TO_EDGE);
  const names = Object.keys(FIGURES), counts = [], cells = new Float32Array(4 * EDGES * 2 * names.length);
  names.forEach((name, k) => { const pairs = FIGURES[name](); counts.push(pairs.length); pairs.forEach(([p, q], e) => { cells.set(p, 4 * (2 * k * EDGES + e)); cells.set(q, 4 * ((2 * k + 1) * EDGES + e)); }); });
  texture(9, gl.TEXTURE_2D, () => gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, EDGES, 2 * names.length, 0, gl.RGBA, gl.FLOAT, cells), gl.NEAREST, gl.CLAMP_TO_EDGE);

  // ---- what the show is doing
  const LAMP = lamps(), rows = new Float32Array(4 * WIDTH), show = Object.fromEntries(KNOBS.map((k) => [k, 0]));
  const way = new Float32Array(3 * LAMPS), speed = new Float32Array(3 * LAMPS), lit = new Float32Array(LAMPS), power = new Float32Array(4), laserLit = new Float32Array(LASERS);
  const tones = ["a", "b", "c", "hot", "lead"].map(() => new Float32Array(3)), from = new Float32Array(4 * GLOWS), glow = new Float32Array(4 * GLOWS);
  const jets = [new Float32Array(4 * JETS).fill(-1), new Float32Array(4 * JETS).fill(-1)], spots = new Float32Array(4 * SPOTS).fill(-1), tints = new Float32Array(4 * SPOTS), shells = new Float32Array(4 * SPOTS).fill(99), shellTints = new Float32Array(4 * SPOTS);
  const turns = new Float32Array(16 * ECHOES), past = new Float32Array(16 * 64), planes = new Float32Array(6), eye = [0, 2.5, 2], look = [0, 13, -STAGE], begun = [0, 2.5, 2, 0, 13], view = new Float32Array(16), proj = new Float32Array(16), cam = new Float32Array(16);
  for (let i = 0; i < JETS; i++) for (const set of jets) set.set([(i / (JETS - 1) - 0.5) * 38, 3.2, -STAGE + 8], 4 * i);
  let head = 0, scroll = 0, time = 0, pos = 0, pace = 2, bar = 0, section = 0, part = -1, song = null, cue = "", play = { aim: 0, gate: 7, laser: 3, paint: 0, blades: 0, film: 0, view: 0 }, sweep = 0, turnAt = 0, pastAt = 0, pastRow = 0;
  let kick = 0, snare = 0, hat = 0, flash = 0, flashed = 9, midWas = 0, midLately = 0, sinceSnare = 9, sinceDrop = 99, step = 0, strobe = 0, open = 0.6, inside = 0, black = 0, burst = 0, paperAge = 99, shellNext = 0, shellAt = 0;
  let kindA = 0, kindB = 0, morph = 0, peaks = 0.1, hands = 0.2, jump = 0, close = 0, moved = 1, lead = "dance", seen = false, blinked = 9, quake = 0, roll = 0, building = 0, sinceBeat = 0, time_ = 0;  // (sinceBeat: in bars. time_: since the song began)
  const vec = (name, x, y, z, w) => { const o = slot[name]; frame[o] = x; frame[o + 1] = y; frame[o + 2] = z; frame[o + 3] = w; };
  const spring = (i, to, dt, took) => {  // critically damped, as a lamp's motors move it: it never overshoots
    const w = 2 / took, k = w * dt, e = 1 / (1 + k + 0.48 * k * k + 0.235 * k * k * k), off = way[i] - to, t = (speed[i] + w * off) * dt;
    speed[i] = (speed[i] - w * t) * e;
    way[i] = to + (off + t) * e;
  };

  // the song's show, and the operator's next cue: each phrase of eight bars another, chosen by the song and the place in it
  const operate = (dt, f) => {
    const { beat } = now, sure = beat.lock > 0.5, t = now.traits, still = f.still < 1;
    const wants = suits(now.kinds, t);
    let sum = 0, top = "dance";
    for (const k in wants) { wants[k] *= wants[k]; sum += wants[k]; if (wants[k] > wants[top]) top = k; }
    if (!seen || wants[top] > 1.3 * wants[lead]) lead = top;
    for (const knob of KNOBS) { let to = 0; for (const k in wants) to += (wants[k] / sum) * SHOWS[k][knob]; show[knob] = seen ? follow(show[knob], to, dt, 1.5) : to; }
    // the beats: on the clock while it is sure, else on at a pace of their own
    const was = pos;
    pace = follow(pace, sure ? 1 / beat.period : 0.9 + 0.7 * show.quick, dt, 0.4);
    if (!f.clock.paused) pos += dt * pace;
    if (sure) { const first = beat.pos - beat.inBar - beat.phase, on = beat.pos - first, off = on - (pos % beat.bar); pos += (off - beat.bar * Math.round(off / beat.bar)) * (1 - Math.exp(-dt / 0.15)); }
    const passed = clamp(pos - was, 0, 0.5), newBar = Math.floor(pos / 4) !== Math.floor(was / 4);
    if (newBar) bar += 1;
    if (song !== now.song) { song = now.song; bar = 0; section = 0; part = now.part; cue = ""; sinceDrop = 99; paperAge = 99; kindA = kindB = names.indexOf(SHOWS[lead].figures[now.seed % 3]); morph = 0; seen = false; }
    if (now.part !== part) { part = now.part; section += 1; bar = 0; }
    if (now.dropped) { section += 1; bar = 0; }
    const I = now.intensity, T = building, phrase = Math.floor(bar / 8), mood = now.hush > 0.5 || I < 0.34 ? "low" : I < 0.72 && sinceDrop > 32 ? "mid" : "high";
    const wanted = `${section}.${phrase}.${mood}`;
    if (wanted !== cue) {
      const seed = now.seed * 31 + section * 101 + phrase * 7, set = CUES[mood], shown = SHOWS[lead], fresh = cue.slice(0, cue.lastIndexOf(".")) !== wanted.slice(0, wanted.lastIndexOf("."));
      cue = wanted;
      play.aim = set.aims[pick(seed + 1, set.aims.length)]; play.gate = set.gates[pick(seed + 2, set.gates.length)];
      play.laser = set.lasers[pick(seed + 3, set.lasers.length)]; play.paint = pick(seed + 4, 5);
      if (fresh || !seen) {
        const nth = opened++;
        play.blades = shown.blades[pick(seed + 5, shown.blades.length)]; play.film = shown.films[(now.seed + nth) % shown.films.length];
        const next = pick(seed + 8, VIEWS.length);
        if (next !== play.view) { play.view = next; moved = seen ? 0 : 1; for (let i = 0; i < 3; i++) begun[i] = eye[i]; begun[3] = look[0]; begun[4] = look[1]; }
        const figure = names.indexOf(shown.figures[(now.seed + nth) % shown.figures.length]);
        const formed = shown.shapes[((now.seed >>> 3) + nth) % shown.shapes.length];
        if (formed !== shapeB && reshape === 0) { shapeA = shapeB; shapeB = formed; reshape = 0.001; }
        if (figure !== kindB && (morph <= 0 || morph >= 1)) { kindA = kindB; kindB = figure; morph = 0.001; }
      }
      if (!seen) kindA = kindB, morph = 0;
      seen = true;
    }
    if (reshape > 0) { reshape += (dt * pace) / (sinceDrop < 4 ? 2 : 7); if (reshape >= 1) { shapeA = shapeB; reshape = 0; } }
    sinceDrop = now.dropped ? 0 : sinceDrop + passed;
    // the hits: each lands at once and fades by itself. A kick and the big flashes keep their distance (FLASH_GAP)
    flashed += dt; blinked += dt; sinceSnare += dt;
    if (kicked(heard, now) && heard.loud > 0.03) { const hard = clamp(0.35 + 0.8 * heard.low); if (blinked >= FLASH_GAP) { kick = Math.max(kick, hard); blinked = 0; } }
    let crack = 0;
    for (let c = 40; c < 52; c++) crack += heard.struck[c] / 12;  // (1.5 to 5 kHz: a chord that beats has nothing new up there)
    const mid = 0.5 * (heard.bands[4] + heard.bands[5]), rise = Math.max(mid - midWas, 0), hit = rise > 0.09 + 1.4 * midLately && crack > 0.4 && sinceSnare > 0.055 && heard.loud > 0.03;
    midLately = follow(midLately, rise, dt, 1.2);
    midWas = follow(midWas, mid, dt, 0.045);
    if (hit) { snare = clamp(rise * 4); sinceSnare = 0; roll += 0.7; }
    // the build: feel.js tells that one goes on (tension), a roll of snares and the drop's nearness how far it is
    roll *= Math.exp(-dt / 1.4);
    const next = now.info?.parts?.[now.part + 1]?.[0], left = next == null ? 99 : next - (f.clock.time || 0), rolls = clamp((roll * 0.7 * beat.period - 0.35) / 0.9);
    building = follow(building, now.tension * Math.max(0.22 + 0.78 * rolls, left < 8 * beat.period ? 1 - left / (16 * beat.period) : 0, building * 0.96), dt, 0.5, 0.35);
    if (now.dropped || sinceDrop < 4) building = 0;  // (the drop lets go of it all at once)
    if (heard.sparked) { hat = clamp(0.4 + heard.high) * (blinked < FLASH_GAP ? 0.35 : 1); hats += 1; }  // (soon after a kick only the small lights: together they would be a flash more)
    kick *= Math.exp(-dt / 0.17); snare *= Math.exp(-dt / 0.12); hat *= Math.exp(-dt / 0.07);
    // the strobes: a group of them with each snare, from place to place. While a build grows they run by themselves,
    // on the beat, then twice, four and eight times in it
    const runs = T > 0.3 ? 2 ** Math.min(Math.floor((T - 0.3) * 5.5), 3) : 0, ran = runs && Math.floor(pos * runs) !== Math.floor(was * runs);
    if (hit || ran) { step += 1; strobe = Math.max(strobe, (hit ? 0.5 + 0.5 * snare : 0.35 + 0.65 * T) * (0.35 + 0.65 * I)); }
    strobe *= Math.exp(-dt / 0.06);
    // the dark before a drop: the last beat before a saved part that a build leads to, or a sudden quiet in a build
    sinceBeat = heard.kick > 0.6 && now.hush < 0.8 ? 0 : sinceBeat + dt / (4 * beat.period);
    time_ = song === now.song ? time_ + dt : 0;
    peaks = Math.max(peaks * Math.exp(-dt / 3), heard.peak);
    const dark = T > 0.45 && ((left > 0 && left < 1.02 * beat.period) || heard.peak < 0.3 * peaks) ? 1 : 0;
    black = follow(black, dark, dt, 0.05, 0.02);
    // the drop: all of it at once, as big as it is heard
    if (now.dropped) {
      const d = 0.6 + 0.4 * now.drop;
      building = 0; burst = d; quake = d; kick = 1; blinked = 0;
      if (!still) { flash = Math.max(flash, d * FLASH_MOST * clamp(0.4 + 0.6 * now.temper.hits)); flashed = 0; }
      for (let i = 0; i < LAMPS; i++) lit[i] = 1;
      if (show.smoke > 0.25) for (let i = 0; i < JETS; i++) jets[0][4 * i + 3] = 0;
      if (show.flames > 0.25) for (let i = 0; i < JETS; i++) jets[1][4 * i + 3] = -0.05 * Math.abs(i - 3.5);
      if (show.paper > 0.25) paperAge = 0;
      shellNext = 0;
    } else if (!still && flashed > FLASH_GAP && (blinked < 0.04 || blinked >= FLASH_GAP) && hit && I > 0.75 && sinceDrop < 32 && show.strobes > 0.45 && Math.floor(pos) % 4 === 3) { flash = Math.max(flash, 0.3 * show.strobes * clamp(now.temper.hits)); flashed = blinked = 0; }  // (the bar's last snare lights the haze)
    flash *= Math.exp(-dt / 0.11);
    burst *= Math.exp(-dt / 0.55);
    // the jets again in the peak: smoke on every fourth bar, flames on a bar's first beat, two at a time
    if (newBar && I > 0.7 && !still) {
      if (show.smoke > 0.4 && bar % 4 === 0 && sinceDrop > 4) for (let i = bar % 8 ? 0 : 1; i < JETS; i += 2) jets[0][4 * i + 3] = 0;
      if (show.flames > 0.4) { const i = pick(now.seed + bar, 4); jets[1][4 * i + 3] = 0; jets[1][4 * (7 - i) + 3] = 0; }
    }
    for (let i = 0; i < JETS; i++) for (const set of jets) if (set[4 * i + 3] > -1 && set[4 * i + 3] < 50) set[4 * i + 3] += dt;
    paperAge += dt;
    // fireworks behind the stage: a volley after a drop, and all through New Year's Eve
    shellNext -= dt;
    const volley = (sinceDrop < 24 && show.shells * (0.4 + 0.6 * now.drop) > 0.3 && I > 0.5) || now.fireworks;
    for (let i = 0; i < SPOTS; i++) shells[4 * i + 3] += dt;
    if (volley && shellNext <= 0 && !still) {
      const i = shellAt++ % SPOTS, tone = tones[i % 3];
      shells.set([(chance() * 2 - 1) * 60, 44 + 20 * chance(), -STAGE - 34 - 14 * chance(), 0], 4 * i);
      shellTints.set([tone[0] * 1.2, tone[1] * 1.2, tone[2] * 1.2, 13 + 10 * chance()], 4 * i);
      shellNext = sinceDrop < 2 ? 0.16 : pace > 0 ? 1 / pace : 0.5;
    }
    // the picture as a whole: into the figure in a break, back out as a build grows. Hands go up for both, and the drop
    const lively = clamp(1.4 * show.jump * 3), away = clamp(Math.max((now.hush - 0.35) * 2.2, sinceBeat - 1.5)) * (1 - ease(T * 1.7)) * clamp(time_ / 12);
    const journey = mood === "mid" && phrase % 4 === 3 ? 0.55 * ease(((bar % 8) + frac(pos / 4)) * 0.5) * ease((8 - (bar % 8) - frac(pos / 4)) * 0.7) : 0;
    inside = follow(inside, Math.max(away * (0.55 + 0.45 * lively), journey, 0.28 * show.water) * (1 - black), dt, 2.6, T > 0.3 || now.dropped ? 0.7 : 2.2);
    hands = follow(hands, clamp((0.10 + 0.5 * I * I + 0.55 * T + 0.8 * Math.exp(-sinceDrop / 24) + 0.3 * now.hush * lively) * show.hands * (1 + 0.15 * Math.sin(pos * 0.196))), dt, 0.35, 1.8);
    const kicks = sure && now.hush < 0.4 ? 1 : 0.15;
    jump = follow(jump, show.jump * kicks * clamp(1.3 * I - 0.25) * (1 - 0.8 * T) * (1 + 0.5 * Math.exp(-sinceDrop / 16)) * f.still * now.temper.swing, dt, 0.25, 0.8);
    sweep += (passed * TAU / 16) * (1 + 1.5 * T) * now.temper.speed;
    turnAt += dt * (1 - 0.6 * inside) * (0.2 + 0.5 * heard.mid + 1.4 * T) * show.quick * f.still;
    open = follow(open, (0.45 + 0.35 * Math.sin(sweep * 0.5) + 0.35 * heard.low + 0.5 * burst) * (1 - 0.75 * T), dt, 0.3);
    return { I, T, mood, still, passed };
  };

  // the lamps: where each points and how bright it is, by the cue
  const light = (dt, f, s) => {
    const { I, T, still } = s, n = Math.floor(pos), master = (1 - black) * (1 - 0.8 * inside) * (1 - 0.35 * T * T), rising = T > 0.35, after = sinceDrop < 8, glare = now.temper.glow;
    const aim = rising ? AIM.meet : after ? (sinceDrop < 4 ? AIM.wave : AIM.roll) : play.aim, gate = still ? GATE.hold : rising ? GATE.run : after ? GATE.pump : now.beat.lock > 0.5 ? play.gate : sinceBeat < 1 ? GATE.pump : GATE.breathe;
    const wants = [clamp((I - 0.25) * 3), clamp(0.25 + 1.2 * I), clamp((I - 0.45) * 3.5), clamp((I - 0.6) * 4)], runs = rising ? 2 ** (1 + Math.floor(T * 2.4)) : 2;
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
      if (group === 2) x -= side * 0.45;  // (the wings lean in over the crowd)
      const d = Math.hypot(x, y, z) || 1, k = 3 * i;
      spring(k, x / d, dt, glide); spring(k + 1, y / d, dt, glide); spring(k + 2, z / d, dt, glide);
      // when it shines
      let on = 1;
      const low = 0.26, late = (delay) => { const p = frac(pos - delay); return low + (1 - low) * Math.exp(-3.2 * p); };
      if (gate === GATE.pump) on = Math.max(low, kick);
      else if (gate === GATE.odds) on = (i + n) & 1 ? late(0) : low;
      else if (gate === GATE.run) { const p = 0.5 + 0.5 * Math.cos(TAU * (i / 8 - 0.5 * pos)); on = mix(low, 1, rising ? 0.45 + 0.55 * p : p * p); }  // (a wave that runs along them, each lamp once in two beats)
      else if (gate === GATE.sides) on = (side > 0) === !!(n & 1) ? late(0) : low;
      else if (gate === GATE.out) on = late(0.45 * Math.abs(u));
      else if (gate === GATE.chance) on = pick(Math.floor(pos + 0.5 * (i & 1)) + i * 57, 3) === 0 ? 1 : low;
      else if (gate === GATE.breathe) on = 0.45 + 0.4 * Math.sin(sweep * 2 + 2.6 * u + group);
      if (group === 1) on = Math.max(on * 0.75, 0.9 * heard.bands[1] * heard.low);  // (the floor's lamps follow the bass line)
      on = Math.max(on, flash) * power[group] * (0.7 + 0.6 * (side < 0 ? sides[0] : sides[1]));
      lit[i] = follow(lit[i], on, dt, 0.012, 0.13 * (gate === GATE.breathe ? 3 : 1));
      // what colour: one, two by turns, two by sides, along the row, or one with white
      const paint = play.paint, one = paint === 0 ? 0 : paint === 1 ? i & 1 : paint === 2 ? (side > 0 ? 1 : 0) : paint === 3 ? Math.min(Math.floor((u * 0.5 + 0.5) * 3), 2) : group === 0 ? 3 : 0, tone = tones[one];
      const l = Math.hypot(way[k], way[k + 1], way[k + 2]) || 1, dx = way[k] / l, dy = way[k + 1] / l, dz = way[k + 2] / l, much = lit[i] * master * 1.7 * glare * (1 - 0.75 * burst);  // (dim while they swing out over you after a drop)
      beams[o] = L.x; beams[o + 1] = L.y; beams[o + 2] = L.z; beams[o + 3] = 0.3;
      beams[o + 4] = dx; beams[o + 5] = dy; beams[o + 6] = dz; beams[o + 7] = group === 3 ? 0.02 : 0.026 + 0.05 * show.water;
      beams[o + 8] = tone[0] * much; beams[o + 9] = tone[1] * much; beams[o + 10] = tone[2] * much; beams[o + 11] = dy < -0.01 ? Math.min(60, L.y / -dy) : 62;
    }
    // the lasers: fans of twelve from six places
    const most = show.lasers * (after ? 1 : rising ? 0.35 + 0.65 * T : clamp((I - 0.3) * 2.2)) * master * (1 - 0.3 * now.hush), tick = rising ? Math.floor(pos * runs) : hats, kindL = rising ? 1 : play.laser;
    for (let i = 0; i < LASERS; i++) {
      const p = Math.floor(i / 12), j = i % 12, u = j / 5.5 - 1, [px, py] = PROJECTORS[p], side = Math.sign(px), o = 12 * i, high = py > 10;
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
    // the sheets of light over the crowd: in the quieter stretches, and with some peaks
    const calmly = clamp(now.hush * 1.3) * (1 - T), wide = show.sheets * (1 - black) * Math.max(calmly * 0.9, rising ? 0.25 * (1 - T) : 0, play.laser === 0 && s.mood !== "low" ? 0.5 : 0, after ? 0.6 : 0) * f.still;
    for (let p = 0; p < SHEETS; p++) {
      const [px, py] = PROJECTORS[p], side = Math.sign(px), high = py > 10, o = 16 * p, tilt = (high ? -0.26 : 0.10) + 0.085 * Math.sin(sweep + p * 1.7), mid = -side * (0.3 + 0.25 * Math.sin(sweep * 0.7 + p)), half = 0.3 + 0.35 * open, tone = tones[(p >> 1) % 3];
      const on = wide * (p < 2 ? 1 : p < 4 ? clamp(2 * I - 0.4) : clamp(calmly * 1.5)) * 0.34 * (0.7 + 0.5 * heard.mid + 0.4 * kick);
      fans[o] = px; fans[o + 1] = py; fans[o + 2] = -STAGE + 8; fans[o + 3] = p;
      fans[o + 4] = Math.sin(mid - half); fans[o + 5] = tilt; fans[o + 6] = Math.cos(mid - half); fans[o + 7] = 68;
      fans[o + 8] = Math.sin(mid + half); fans[o + 9] = tilt + 0.02; fans[o + 10] = Math.cos(mid + half); fans[o + 11] = 0;
      fans[o + 12] = tone[0] * on; fans[o + 13] = tone[1] * on; fans[o + 14] = tone[2] * on; fans[o + 15] = 0;
    }
  };
  const frameAt = [0, 13, -STAGE + 1, 4], sides = [0.5, 0.5];
  let hats = 0, opened = 0, snareFlip = 0, shapeA = 0, shapeB = 0, reshape = 0;

  // where you are: the view glides between places in the crowd, a little closer when it is loud
  const stand = (dt, f, s) => {
    const { I, T, still } = s, [x, y, z, ax, ay] = VIEWS[still ? 0 : play.view], aspect = f.W / f.H, tall = Math.max(1 / aspect - 0.75, 0);
    moved = Math.min(moved + (dt * f.turn * 0.5 + dt * 0.5) / (9 / show.quick), 1);
    const k = ease(ease(moved)), shore = show.water;
    close = follow(close, 0.6 * I + 1.2 * T, dt, 2.5);
    const sway = still ? 0 : f.turn;
    eye[0] = mix(begun[0], x, k) + sway * 0.7 * Math.sin(time * 0.11);
    eye[1] = mix(begun[1], mix(y, 4.2 + 0.2 * y, shore), k) + sway * (0.10 * Math.sin(time * 0.17) + 0.06 * (y - 2) * Math.sin(time * 0.09)) - 0.03 * quake * Math.sin(Math.min(quake * 9, 3.14));
    eye[2] = mix(begun[2], mix(z, 1.5 + 0.2 * z, shore), k) - 2.2 * close;
    look[0] = mix(begun[3], ax, k) + sway * 1.3 * Math.sin(time * 0.083 + 1);
    look[1] = mix(begun[4], mix(ay, 0.6 * ay, shore), k) + 0.8 * Math.sin(time * 0.07) + 2.5 * inside + 2.5 * tall;
    quake *= Math.exp(-dt / 0.4);
    const half = Math.min(Math.max(0.56, 0.60 / aspect), 1.15) * (1 - 0.05 * T + 0.05 * burst);
    kit.perspective(proj, 2 * Math.atan(half), aspect, 0.3, 400);
    kit.lookAt(cam, eye, look);
    kit.multiply(view, proj, cam);
    vec("eye", eye[0], eye[1], eye[2], time);
    vec("right", cam[0], cam[4], cam[8], half * aspect);
    vec("up", cam[1], cam[5], cam[9], half);
    vec("ahead", -cam[2], -cam[6], -cam[10], f.W / Math.max(kit.canvas.clientWidth, 1));
  };

  // the figure: how it is turned (the music drives the planes that hold the fourth axis), where it hangs, how near
  const form = new Float32Array(4), place = new Float32Array(4), drawn = new Float32Array(4), kinds = new Float32Array(4);
  const shape = (dt, f, s) => {
    const { I, T } = s, calmer = 1 - 0.72 * ease(inside), twist = f.spiral * calmer, quick = show.quick * now.temper.speed;  // (from inside it, a slow turn is fast enough)
    planes[0] += dt * twist * quick * (0.10 + 0.55 * heard.bands[1] * heard.low + 0.9 * snare * show.sharp * (1 - T) + 0.9 * burst + 0.6 * T);   // (xw: inside out, with the bass)
    planes[1] += dt * twist * quick * (0.07 + 0.35 * heard.mid + 0.6 * burst);                                                         // (yz, with it: a double turn)
    planes[2] += dt * twist * quick * (0.05 + 0.40 * heard.lead);                                                                      // (yw: the melody)
    planes[3] += dt * twist * quick * 0.06 * (1 + 3 * T);
    planes[4] += dt * f.turn * calmer * quick * (0.10 + 0.25 * heard.mid + 0.4 * T);
    if (morph > 0 && morph < 1) { morph = Math.min(morph + (dt * pace) / 6, 1); if (morph >= 1) { kindA = kindB; morph = 0; } }
    turned(turnNow, planes);
    // its last moments, a fortieth of a second apart
    pastRow += dt * 40;
    while (pastRow >= 1) { pastRow -= 1; pastAt = (pastAt + 1) % 64; past.set(turnNow, 16 * pastAt); }
    turns.set(turnNow, 0);
    const gap = 1 + Math.round(2 * show.sharp + 2 * burst);
    for (let j = 1; j < ECHOES; j++) turns.set(past.subarray(16 * ((pastAt - j * gap + 640) % 64), 16 * ((pastAt - j * gap + 640) % 64) + 16), 16 * j);
    const d = ease(inside), size = 4.7 * (1 + 0.10 * kick * (1 - T) * now.temper.swing + 0.08 * heard.low) * (1 - 0.62 * ease(T)) * (1 + 0.35 * now.drop + 1.5 * burst * burst);
    frameAt[0] = mix(0, eye[0] + 0.25 * (look[0] - eye[0]), d); frameAt[1] = mix(13, eye[1] + 6.5, d); frameAt[2] = mix(-STAGE + 1, eye[2] - 14, d); frameAt[3] = mix(size, 7.5, d);
    place.set(frameAt);
    form[0] = morph; form[1] = clamp(1.1 - 1.2 * show.sharp * (0.5 + 0.5 * Math.sin(sweep)) + d); form[2] = mix(1.30 - 0.10 * heard.low - 0.15 * burst + 0.3 * T, 1.10, d); form[3] = 2.4 * burst * burst + 0.05 * snare * (1 - T);
    drawn[0] = (0.75 + 0.45 * I + 0.25 * kick * (1 - T)) * (1 - black) * now.temper.glow; drawn[1] = mix(1.6, 0.55, Math.sqrt(clamp(counts[kindB] / 700))) * (1 + 0.4 * kick * (1 - T)); drawn[2] = clamp(0.35 + 0.5 * I + burst); drawn[3] = clamp(0.15 * snare * (1 - T) + 0.55 * T + 0.6 * burst);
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
  // the song's colours as light: purer than on the page, whiter while a build drains them or the show is a pale one
  const colour = () => {
    const p = now.palette, drain = clamp(0.75 * building * building + 0.25 * show.pale);
    [p.a, p.b, p.c, p.hot, p.lead].forEach((c, k) => {
      const grey = 0.3 * c[0] + 0.55 * c[1] + 0.15 * c[2], pure = k === 3 ? 1 : 1.35, gold = clamp(1.4 * (Math.min(c[0], c[1]) - c[2]));  // (a yellow leans to gold: a purer one turns to lime)
      for (let i = 0; i < 3; i++) tones[k][i] = Math.max(mix((grey + pure * (c[i] - grey)) * (i === 1 && k !== 3 ? 1 - 0.22 * gold : 1), grey * 0.9 + 0.1 * p.hot[i], k === 0 ? 0.6 * drain : drain), 0);
    });
    const bright = (t) => 0.21 * t[0] + 0.72 * t[1] + 0.07 * t[2], pale = clamp((Math.min(bright(tones[0]), bright(tones[1])) - 0.5) * 3);
    for (let k = 0; k < 5; k++) for (let i = 0; i < 3; i++) tones[k][i] *= 1 - 0.4 * pale;  // (all in white: every beat would be a flash)
    for (let k = 0; k < 3; k++) {  // (a pale colour lights more than a deep one: as much dimmer, so that no beat of it glares)
      const t = tones[k], much = Math.min(1, (0.45 - 0.17 * pale) / Math.max(bright(t), 1e-3));
      for (let i = 0; i < 3; i++) t[i] *= much;
    }
    ["a", "b", "c", "hot", "lead"].forEach((name, k) => vec(name, tones[k][0], tones[k][1], tones[k][2], 1));
    const night = 1 - 0.65 * black;
    vec("below", p.below[0] * night, p.below[1] * night, p.below[2] * night, 1); vec("above", p.above[0] * night, p.above[1] * night, p.above[2] * night, 1);
  };

  const use = (d) => { gl.useProgram(d.p); if (d.vao) gl.bindVertexArray(d.vao); return d.at; };
  const put = (d, count = d.count) => gl.drawArraysInstanced(gl.TRIANGLES, 0, d.corners, count);
  const feed = (d, data) => { gl.bindBuffer(gl.ARRAY_BUFFER, d.buffer); gl.bufferSubData(gl.ARRAY_BUFFER, 0, data); };
  const into = (s) => { gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer); gl.viewport(0, 0, s.w, s.h); };
  const full = () => { gl.bindVertexArray(null); gl.drawArrays(gl.TRIANGLES, 0, 3); };
  const figure = (W, H, wide, much) => {
    const u = use(D.edge);
    gl.uniform2f(u.u_sheet, W, H);
    gl.uniformMatrix4fv(u.u_turns, false, turns);
    gl.uniform4fv(u.u_kind, kinds); gl.uniform4fv(u.u_form, form); gl.uniform4fv(u.u_place, place);
    gl.uniform4f(u.u_look, drawn[0] * much, drawn[1] * wide, wide > 2 ? 0 : drawn[2], drawn[3]);
    put(D.edge);
  };
  const panels = (only) => {
    const u = use(D.panel);
    gl.uniform4f(u.u_film, play.blades, play.film, 0, show.sharp);
    gl.uniform4f(u.u_strobe, step % 4, 4, strobe * show.strobes * (1 - black) * clamp(now.temper.hits), flash * 0.8);
    gl.uniform1f(u.u_only, only);
    gl.uniform3f(u.u_shape, shapeA, shapeB, reshape);
    put(D.panel);
  };
  const curtain = (much) => { if (much > 0.02) { gl.uniform1f(use(D.aurora).u_much, much); put(D.aurora); } };
  const lanterns = () => { if (show.water > 0.3) { gl.uniform1f(use(D.paper).u_age, -show.water); put(D.paper, 110); } };
  const sparks = (W, H, at, light_, kind) => {
    const u = use(D.spark);
    gl.uniform2f(u.u_sheet, W, H); gl.uniform1f(u.u_shells, kind); gl.uniform4fv(u.u_spots, at); gl.uniform4fv(u.u_tints, light_);
    put(D.spark);
  };

  return {
    draw(f) {
      const { W, H } = f, dt = Math.min(f.real, 0.05), paused = f.clock.paused;
      time += dt * (paused ? 0.3 : 1) * (0.4 + 0.6 * f.still);
      const s = operate(dt, f), { I, T } = s;
      if (snare > 0.3 && sinceSnare === 0 && Math.floor(pos) % 4 === 3) snareFlip += 1;
      colour();
      stand(dt, f, s);
      shape(dt, f, s);
      light(dt, f, s);
      hear(dt);
      const lights = (1 - black) * (1 - 0.62 * T * T) * (1 - 0.9 * ease(inside * 1.25)) * (0.4 + 0.6 * clamp(I * 1.6 + kick * 0.3)) * now.temper.glow;
      frame.set(view, 0);
      vec("size", W, H, f.still, head);
      vec("beat", ((pos % 256) + 256) % 256, kick * f.still, snare * f.still, hat * f.still);
      vec("sound", heard.low, heard.mid, heard.high, heard.loud);
      vec("mood", I, T, now.drop, now.hush);
      vec("show", inside, show.water, hands, jump);
      vec("rig", lights, flash, sides[0], sides[1]);
      gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, block);
      gl.bufferSubData(gl.UNIFORM_BUFFER, 0, frame);

      // the haze and its lights: the figure, the floor left and right, the rig above, and the strobes over the crowd
      const g = (k, x, y, z, reach, tone, much) => { from[4 * k] = x; from[4 * k + 1] = y; from[4 * k + 2] = z; from[4 * k + 3] = reach; for (let i = 0; i < 3; i++) glow[4 * k + i] = tone[i] * much; };
      const wash = (1 - black) * (1 - 0.85 * inside) * now.temper.glow, bass = heard.bands[1] * heard.low;
      g(0, frameAt[0], frameAt[1], frameAt[2], 7, tones[1], (1 - black) * (0.40 + 0.6 * kick + 0.5 * T + 0.7 * burst));
      g(1, -15, 3, -STAGE + 9, 9, tones[0], wash * (0.25 + 1.9 * bass) * (0.6 + 0.8 * sides[0]));
      g(2, 15, 3, -STAGE + 9, 9, tones[play.paint === 0 ? 0 : 1], wash * (0.25 + 1.9 * bass) * (0.6 + 0.8 * sides[1]));
      g(3, 0, 33, -STAGE + 6, 13, tones[2], wash * (0.15 + 0.9 * I * heard.mid));
      g(4, 0, 9, -24, 16, tones[3], (1 - black) * (1.7 * flash + (T > 0.3 || sinceDrop < 4 ? 0 : 0.25) * strobe * show.strobes * I * clamp(now.temper.hits)));
      haze.size(Math.ceil(W / 4), Math.ceil(H / 4));
      air.size(Math.ceil(W / 2), Math.ceil(H / 2));
      gl.activeTexture(gl.TEXTURE11);
      gl.bindTexture(gl.TEXTURE_2D, null);
      gl.disable(gl.BLEND);
      into(haze);
      let u = use(D.haze);
      gl.uniform2f(u.u_sheet, haze.w, haze.h); gl.uniform4fv(u.u_from, from); gl.uniform4fv(u.u_glow, glow);
      full();

      // the air: the haze, then all that shines in it
      gl.activeTexture(gl.TEXTURE10);
      gl.bindTexture(gl.TEXTURE_2D, null);
      gl.activeTexture(gl.TEXTURE11);
      gl.bindTexture(gl.TEXTURE_2D, haze.texture);
      into(air);
      u = use(D.copy);
      gl.uniform2f(u.u_sheet, air.w, air.h); gl.uniform1f(u.u_grain, frac(time) * 61); gl.uniform1f(u.u_much, 1);
      full();
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      const melody = show.aurora * (1 - black) * (0.55 + 0.6 * Math.max(now.hush, show.water, inside)) * (1 - 0.4 * T);
      panels(0.10);
      figure(air.w, air.h, 7, 0.05);
      use(D.beam); feed(D.beam, beams); put(D.beam);
      use(D.sheet); feed(D.sheet, fans); put(D.sheet);
      for (let k = 0; k < 2; k++) if ((k ? show.flames : show.smoke) > 0.2) {
        u = use(D.puff);
        gl.uniform4fv(u.u_jets, jets[k]); gl.uniform4f(u.u_jet, k, k ? show.flames : 0.5 + 0.5 * show.smoke, k ? 9 : 15, 0.4);
        put(D.puff);
      }
      gl.activeTexture(gl.TEXTURE10);
      gl.bindTexture(gl.TEXTURE_2D, air.texture);
      gl.generateMipmap(gl.TEXTURE_2D);

      const still = show.water > 0.05;  // (still water shows all of the sky: drawn once more, small)
      if (still) {
        mirror.size(Math.ceil(W / 4), Math.ceil(H / 4));
        gl.activeTexture(gl.TEXTURE11);
        gl.bindTexture(gl.TEXTURE_2D, air.texture);
        into(mirror);
        gl.disable(gl.BLEND);
        u = use(D.copy);
        gl.uniform2f(u.u_sheet, mirror.w, mirror.h);
        full();
        gl.enable(gl.BLEND);
        curtain(melody); panels(0.6); figure(mirror.w, mirror.h, 2, 0.8); lanterns();
      }
      gl.activeTexture(gl.TEXTURE12);
      gl.bindTexture(gl.TEXTURE_2D, still ? mirror.texture : air.texture);
      if (still) gl.generateMipmap(gl.TEXTURE_2D);

      // the picture: the sky and ground, fireworks, the stage, the air over them, then the lines and the crowd
      kit.screen();
      gl.disable(gl.BLEND);
      use(D.sky);
      full();
      gl.enable(gl.BLEND);
      curtain(melody);
      if (sinceDrop < 40 || now.fireworks) sparks(W, H, shells, shellTints, 1);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      if (inside < 0.97) panels(0);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.activeTexture(gl.TEXTURE11);
      gl.bindTexture(gl.TEXTURE_2D, air.texture);
      u = use(D.copy);
      gl.uniform2f(u.u_sheet, W, H); gl.uniform1f(u.u_grain, 7 + frac(time) * 83);
      full();
      figure(W, H, 1, 1);
      u = use(D.mote);
      gl.uniform4f(u.u_place, frameAt[0], frameAt[1], frameAt[2], mix(6.5, 9, inside) * (1 + 0.5 * burst - 0.4 * T));
      gl.uniform4f(u.u_flow, turnAt * 0.5 * f.spiral + planes[0], turnAt * 0.31 + planes[1], 1.06, (0.25 + 0.5 * I + 0.6 * inside) * (1 - black) * f.still);
      gl.drawArrays(gl.POINTS, 0, DUST);
      lanterns();
      use(D.laser); feed(D.laser, lines); gl.uniform2f(D.laser.at.u_sheet, W, H); put(D.laser);
      use(D.lens); feed(D.lens, beams); put(D.lens);
      const fountains = show.sparks * (1 - black) * f.still * clamp(Math.exp(-sinceDrop / 6) * 1.6 + (s.mood === "high" && bar % 8 >= 6 ? 0.8 : 0));
      if (fountains > 0.05) {
        for (let i = 0; i < SPOTS; i++) { spots.set([((i / (SPOTS - 1)) * 2 - 1) * 20, 3.4, -STAGE + 8, 0], 4 * i); tints[4 * i] = 1.0 * fountains; tints[4 * i + 1] = 0.72 * fountains; tints[4 * i + 2] = 0.42 * fountains; tints[4 * i + 3] = 9 + 5 * fountains; }
        sparks(W, H, spots, tints, 0);
      }
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      use(D.crowd);
      put(D.crowd);
      if (paperAge < 14 && !s.still) { u = use(D.paper); gl.uniform1f(u.u_age, paperAge); put(D.paper); }
      gl.blendFunc(gl.ONE, gl.ONE);  // (as the fountain and its glow expect it)
      gl.bindVertexArray(null);
      return (0.55 + 0.3 * I + 0.25 * flash) * now.temper.glow;
    },
    hide() { haze.size(1, 1); air.size(1, 1); mirror.size(1, 1); },  // (the big sheets' memory, while another theme shows)
  };
}

const SMOKE = 32;
// the haze's grain: a cube of smooth noise in four sizes that repeats without a seam
const smoke = () => {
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

export const THEMES = { festival };
