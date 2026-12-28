// Where the festival is: nine places.
// Too costly to work out every frame, and you only drift a few metres, so each is made once over a second or two and
// kept as two wide pictures: the land far off and, on a cylinder, what grows near by. They hold no light but what
// relighting needs (colour, normal, the sun height that reaches it, sky seen, air before it), so the sun can rise over
// a song for a few lookups a pixel.
// LAND: heights over a fan of directions and distances. VISTA: that relief from the crowd. PLANT: bent blades for trees
// and plants. FALL: the scattered sky light, when the sun moved. HEAVEN: aurora, clouds, nebulae. SKY: all of it
// together.

const TAU = 2 * Math.PI, clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi), mix = (a, b, f) => a + (b - a) * f;
const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const ROUND = 1.75;
const LOW = -0.10, HIGH = 0.80;
const NEAR = 90, FAR = 14000;
const RING = 82, RING_AT = -12, TALL = 0.62;
const EYE = 8;

const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
const BARE = `#version 300 es
precision highp float;
precision highp sampler2D;  // (the heights need it: phones read coarsely by default, in steps)
precision highp sampler3D;
const float ROUND = ${ROUND}, LOW = ${LOW.toFixed(3)}, HIGH = ${HIGH.toFixed(3)}, NEAR = ${NEAR}.0, SPAN = ${Math.log(FAR / NEAR).toFixed(5)};
`;
const NOISE = `
uniform int u_more;             // always 0: a loop with an unforeseeable length is not unrolled and builds in a tenth of the time
float rnd(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
vec2 rnd2(vec2 p) { vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973)); q += dot(q, q.yzx + 33.33); return fract((q.xx + q.yz) * q.zy); }
vec3 noised(vec2 p) {
  vec2 i = floor(p), f = p - i, u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0), du = 30.0 * f * f * (f * (f - 2.0) + 1.0);
  float a = rnd(i), b = rnd(i + vec2(1.0, 0.0)), c = rnd(i + vec2(0.0, 1.0)), d = rnd(i + vec2(1.0)), k = a - b - c + d;
  return vec3(a + (b - a) * u.x + (c - a) * u.y + k * u.x * u.y, du * (vec2(b - a, c - a) + k * u.yx));
}
const mat2 TWIST = mat2(0.8, -0.6, 0.6, 0.8);
float fbm(vec2 p, int n) { float s = 0.0, b = 0.5; for (int i = 0; i < n + u_more; i++) { s += b * noised(p).x; p = TWIST * p * 2.03; b *= 0.5; } return s; }
`;

// ---- the grain: noise that repeats without a seam, for water, sand, snow and clouds: its slope, its height, another one
const GRAIN = `${BARE}${NOISE}
out vec4 o;
float knot(vec2 i, float n, float s) { return rnd(mod(i, n) + s * 17.3); }
float soft(vec2 p, float n, float s) { vec2 i = floor(p), f = p - i; f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0); return mix(mix(knot(i, n, s), knot(i + vec2(1.0, 0.0), n, s), f.x), mix(knot(i + vec2(0.0, 1.0), n, s), knot(i + vec2(1.0), n, s), f.x), f.y); }
float all_(vec2 p, float s) { float v = 0.0, b = 0.5, n = 6.0; for (int i = 0; i < 6; i++) { v += b * soft(p * n, n, s + float(i)); n *= 2.0; b *= 0.52; } return v; }
void main() {
  vec2 p = gl_FragCoord.xy / 512.0;
  float e = 1.0 / 512.0, h = all_(p, 1.0);
  o = vec4(vec2(all_(p + vec2(e, 0.0), 1.0) - h, all_(p + vec2(0.0, e), 1.0) - h) * 9.0 + 0.5, h, all_(p.yx, 9.0));
}`;

// ---- the relief: height at a place (metres, x right, z towards you)
const LANDS = { meadow: 0, alps: 1, jungle: 2, isles: 3, desert: 4, winter: 5, moon: 6, none: 7 };
const LAND = (kind) => `${BARE}#define KIND ${kind}
${NOISE}uniform vec4 u_tile;
out vec4 o;
float crown;                    // (0 bare, up to 1 in the middle of a tree)
// finer noise is weaker on steep slopes, as on worn rock
float worn(vec2 p, int n) { float s = 0.0, b = 0.5; vec2 d = vec2(0.0); for (int i = 0; i < n + u_more; i++) { vec3 v = noised(p); d += v.yz; s += b * v.x / (1.0 + dot(d, d) * 0.75); p = TWIST * p * 2.0; b *= 0.5; } return s; }
float ridge(vec2 p, int n) { float s = 0.0, b = 0.5, last = 1.0; for (int i = 0; i < n + u_more; i++) { float v = 1.0 - abs(noised(p).x * 2.0 - 1.0); v *= v; s += v * b * last; last = clamp(v * 1.6, 0.0, 1.0); p = TWIST * p * 2.07; b *= 0.5; } return s; }
// trees over the land: one in each cell, a cone or a dome
float trees(vec2 p, float size, float tall, float cone, float much) {
  vec2 q = p / size, i = floor(q); float best = 0.0;
  for (int y = -1; y <= 1 + u_more; y++) for (int x = -1; x <= 1 + u_more; x++) {
    vec2 c = i + vec2(x, y), r = rnd2(c); float own = rnd(c + 5.1);
    if (own > much) continue;
    float d = length(q - c - 0.2 - 0.6 * r) / (0.55 + 0.25 * r.x), h = (0.6 + 0.4 * fract(own * 7.7)) * mix(sqrt(max(1.0 - d * d, 0.0)), max(1.0 - d, 0.0), cone);
    best = max(best, h);
  }
  if (best > 0.0) best = clamp(best + 0.55 * (noised(p / size * 4.3).x - 0.5) * best + 0.30 * (noised(p / size * 9.7).x - 0.5) * best, 0.0, 1.2);
  crown = max(crown, best);
  return best * tall;
}
float tower(vec2 p, vec2 at, float wide, float tall) {  // a rock with steep walls
  vec2 v = p - at; v = mat2(0.8, 0.6, -0.6, 0.8) * v; float d = length(v * vec2(1.0, 0.62)) / wide + 1.15 * (fbm(v / wide * 1.15 + at, 6) - 0.48);
  return tall * (smoothstep(1.0, 0.80, d) * 0.38 + smoothstep(0.86, 0.50, d) * 0.30 + smoothstep(0.62, -0.1, d) * 0.32) * (0.62 + 0.72 * fbm(v / wide * 2.6 + 3.0, 5));
}
float height(vec2 g) {
  float r = length(g) + 1e-3, t = atan(g.x, -g.y), side = smoothstep(0.12, 0.85, abs(t));
  vec2 q = g / 1000.0;
  crown = 0.0;
#if KIND == 0
  {
    float h = (14.0 + 70.0 * smoothstep(400.0, 3200.0, r)) * smoothstep(110.0, 900.0, r) * fbm(q * 1.3 + 3.0, 5) + 190.0 * smoothstep(2500.0, 9000.0, r) * worn(q * 0.35 + 7.0, 6);
    float wood = smoothstep(0.42, 0.56, fbm(q * 2.6 + 11.0, 3)) * smoothstep(300.0, 480.0, r);
    return h + (wood > 0.05 ? trees(g, 9.0 + 0.004 * r, (13.0 + 5.0 * wood) * wood, 0.25, 0.9) : 0.0);
  }
#elif KIND == 1
  {
    float open = smoothstep(260.0, 3600.0, r), wall = mix(0.62, 1.15, side), pass_ = 1.0 - 0.80 * exp(-pow((t - 0.52) / 0.17, 2.0));
    float h = open * (ridge(q * 0.42 + vec2(1.7, 4.2), 9) * 1500.0 + worn(q * 0.8 + 2.0, 9) * 620.0) * wall;
    vec2 v = q - vec2(-2.55, -5.6); float d = length(v) + 0.45 * (worn(q * 1.9, 6) - 0.4);
    h = max(h, 2650.0 * pow(max(1.0 - d / 2.5, 0.0), 1.15) + 260.0 * ridge(q * 2.2, 6) * smoothstep(2.5, 1.0, d));
    h *= pass_; v = q - vec2(5.6, -4.1); d = length(v * vec2(0.8, 1.0)) + 0.5 * (worn(q * 1.6 + 5.0, 6) - 0.4);
    h = max(h, 1950.0 * pow(max(1.0 - d / 2.4, 0.0), 1.05) + 240.0 * ridge(q * 2.4 + 9.0, 6) * smoothstep(2.4, 1.0, d));
    h = max(h - 60.0, 0.0) + 5.0 * fbm(q * 9.0, 4) * smoothstep(90.0, 400.0, r);
    float wood = smoothstep(760.0, 420.0, h + 260.0 * fbm(q * 3.1, 3)) * smoothstep(300.0, 520.0, r) * smoothstep(0.30, 0.42, fbm(q * 2.3 + 4.0, 3) + 0.15 * side);
    return h + (wood > 0.05 ? trees(g, 8.0 + 0.0045 * r, 24.0 * wood, 0.9, 0.95) : 0.0);
  }
#elif KIND == 2
  {                                                               // hills full of trees, steep cones of rock in the mist, and a temple
    float h = smoothstep(130.0, 1500.0, r) * (190.0 * worn(q * 1.1 + 5.0, 6) + 170.0 * side * fbm(q * 0.9, 4));
    for (int i = 0; i < 9 + u_more; i++) { vec2 c = rnd2(vec2(i, 4.0)); float a = (float(i) + 0.5 * c.x) / 9.0 * 2.9 - 1.42, far = 900.0 + 3600.0 * c.y; h = max(h, tower(g, far * vec2(sin(a), -cos(a)), 170.0 + 0.085 * far, 0.26 * far + 130.0)); }
    vec2 v = abs(g - 760.0 * vec2(sin(0.60), -cos(0.60))); v = mat2(0.9, 0.44, -0.44, 0.9) * v; float d = max(v.x, v.y);
    float temple = d < 95.0 ? 38.0 + 13.0 * floor((95.0 - d) / 13.0) + (d < 14.0 ? 24.0 : 0.0) : 0.0;
    float t_ = trees(g, 13.0 + 0.004 * r, 21.0, 0.0, 1.0) + 0.35 * trees(g + 7.0, 6.0 + 0.004 * r, 12.0, 0.0, 0.9);
    if (temple > h + 8.0) { crown = -1.0; return temple; }
    return h + t_ * smoothstep(240.0, 420.0, r);
  }
#elif KIND == 3
  {
    float h = -30.0;
    for (int i = 0; i < 12 + u_more; i++) { vec2 c = rnd2(vec2(i, 21.0)), w = rnd2(vec2(i, 33.0)); float a = (float(i) + 0.7 * c.x) / 12.0 * 3.2 - 1.6, far = 700.0 + 5200.0 * c.y * c.y; h = max(h, -30.0 + tower(g, far * vec2(sin(a), -cos(a)), (0.045 + 0.05 * w.x) * far + 40.0, (0.09 + 0.13 * w.y) * far + 60.0)); }
    float far_ = 420.0 * smoothstep(7000.0, 10500.0, r) * (worn(q * 0.45 + 3.0, 7) - 0.22);
    h = max(h, far_);
    return h > 12.0 ? h + trees(g, 9.0 + 0.004 * r, 11.0, 0.0, 0.95) * smoothstep(0.62, 0.4, fbm(q * 30.0, 3)) : h;
  }
#elif KIND == 4
  {
    vec2 w = g / 210.0 + 0.9 * vec2(fbm(q * 2.2, 3), fbm(q * 2.2 + 9.0, 3)); float x = w.x * 0.55 - w.y, k = fract(x), big = fbm(q * 1.4 + 2.0, 3);
    float dune = (k < 0.72 ? pow(k / 0.72, 1.35) : 1.0 - smoothstep(0.0, 1.0, (k - 0.72) / 0.28)) * rnd(vec2(floor(x), 3.0)) + 0.35 * big;
    float h = smoothstep(95.0, 420.0, r) * dune * 46.0 * smoothstep(5200.0, 1500.0, r) * (0.55 + side);
    float table = 0.0;
    for (int i = 0; i < 9 + u_more; i++) {
      vec2 c = rnd2(vec2(i, 13.0)), w = rnd2(vec2(i, 29.0)); float a = (float(i) + 0.15 + 0.7 * c.x) / 9.0 * 2.9 - 1.45, far = 1500.0 + 4200.0 * c.y, wide = far * (0.035 + 0.095 * w.x * w.x), tall = far * (0.15 + 0.10 * w.y);
      vec2 v = g - far * vec2(sin(a), -cos(a)); v = mat2(cos(a), sin(a), -sin(a), cos(a)) * v; vec2 u = abs(v) * vec2(1.0, 0.75) / wide; float d = pow(u.x * u.x * u.x + u.y * u.y * u.y, 0.3333) + 0.95 * (fbm(v / wide * 1.6 + float(i) * 3.0, 6) - 0.48) + 0.10 * (noised(v / wide * 7.0).x - 0.5);
      table = max(table, tall * (smoothstep(1.0, 0.93, d) * 0.60 + smoothstep(2.3, 0.95, d) * 0.40 * (1.0 - 0.0) - smoothstep(0.6, 0.0, d) * 0.02));
    }
    table += 260.0 * smoothstep(7000.0, 10500.0, r) * smoothstep(0.42, 0.50, fbm(q * 0.33 + 4.0, 5));
    crown = table > h + 5.0 ? -1.0 : 0.0;
    return max(h, table);
  }
#elif KIND == 5
  {
    float h = smoothstep(260.0, 3600.0, r) * (ridge(q * 0.45 + vec2(6.1, 2.4), 9) * 1350.0 + worn(q * 0.85 + 8.0, 9) * 640.0) * mix(0.50, 1.10, side);
    vec2 v = q - vec2(3.1, -5.2); float d = length(v) + 0.5 * (worn(q * 1.8, 7) - 0.4); h = max(h, 2150.0 * pow(max(1.0 - d / 2.4, 0.0), 1.1) + 280.0 * ridge(q * 2.3 + 3.0, 6) * smoothstep(2.4, 1.0, d));
    v = q - vec2(-3.6, -4.4); d = length(v * vec2(1.0, 0.8)) + 0.5 * (worn(q * 1.7 + 6.0, 7) - 0.4); h = max(h, 1800.0 * pow(max(1.0 - d / 2.2, 0.0), 1.1) + 260.0 * ridge(q * 2.5 + 7.0, 6) * smoothstep(2.2, 0.9, d));
    float wood = smoothstep(420.0, 160.0, h + 150.0 * fbm(q * 3.0, 3)) * smoothstep(300.0, 480.0, r) * smoothstep(0.36, 0.46, fbm(q * 2.7 + 1.0, 3) + 0.12 * side);
    return h + 5.0 * fbm(q * 12.0, 4) + (wood > 0.05 ? trees(g, 8.5 + 0.0045 * r, 23.0 * wood, 0.9, 0.9) : 0.0);
  }
#elif KIND == 7
  return -9000.0;                 // (open space: nothing to stand on)
#else
  float h = smoothstep(120.0, 2400.0, r) * (worn(q * 0.9 + 4.0, 9) * 330.0 + ridge(q * 0.55 + 2.0, 8) * 720.0 * side), scale = 620.0;
  for (int n = 0; n < 4 + u_more; n++) { vec2 p = g / scale, i = floor(p); for (int y = -1; y <= 1 + u_more; y++) for (int x = -1; x <= 1 + u_more; x++) { vec2 c = i + vec2(x, y), w = rnd2(c + float(n) * 9.0); if (w.x > 0.62) continue; float d = length(p - c - w) / (0.16 + 0.26 * w.y); if (d < 1.8) h += scale * 0.10 * (0.3 + w.y) * (d < 1.0 ? -0.8 + 1.8 * d * d * d : exp(-(d - 1.0) * 5.0)) * smoothstep(110.0, 260.0, r); } scale *= 0.36; }
  return h;
#endif
}
void main() {
  vec2 uv = (gl_FragCoord.xy + u_tile.xy) / u_tile.zw;
  float t = (uv.x * 2.0 - 1.0) * ROUND, r = NEAR * exp(uv.y * SPAN), h = height(r * vec2(sin(t), -cos(t)));
  o = vec4(h, crown, 0.0, 1.0);
}`;
const SLOPE = `${BARE}${NOISE}
uniform sampler2D u_one;        // the heights
uniform vec3 u_carved;          // what running water cut into it: how deep, how wide the largest gullies are (metres), from which slope on
out vec4 o;
// waves across the slope, each cell with its own: ridges and gullies that run downhill (after Clay John's erosion noise).
// Its height and its slope
vec3 gullies(vec2 p, vec2 across) {
  vec2 i = floor(p), f = p - i; vec3 sum = vec3(0.0); float all_ = 0.0;
  for (int y = -2; y <= 1 + u_more; y++) for (int x = -2; x <= 1 + u_more; x++) {
    vec2 c = vec2(x, y), v = f + c - 0.5 * rnd2(i - c); float w = exp(-2.0 * dot(v, v)), a = 6.2832 * dot(v, across);
    sum += vec3(cos(a), -6.2832 * sin(a) * across) * w; all_ += w;
  }
  return sum / all_;
}
float there(ivec2 i, ivec2 n) { return texelFetch(u_one, clamp(i, ivec2(0), n), 0).x; }
void main() {
  ivec2 i = ivec2(gl_FragCoord.xy), n = textureSize(u_one, 0) - 1; vec2 uv = gl_FragCoord.xy / vec2(n + 1);
  float t = (uv.x * 2.0 - 1.0) * ROUND, r = NEAR * exp(uv.y * SPAN);
  vec4 here = texelFetch(u_one, i, 0);
  float round_ = (texelFetch(u_one, ivec2(min(i.x + 1, n.x), i.y), 0).x - texelFetch(u_one, ivec2(max(i.x - 1, 0), i.y), 0).x) / (4.0 * ROUND / float(n.x + 1) * r);
  float out_ = (texelFetch(u_one, ivec2(i.x, min(i.y + 1, n.y)), 0).x - texelFetch(u_one, ivec2(i.x, max(i.y - 1, 0)), 0).x) / (2.0 * SPAN / float(n.y + 1) * r);
  vec2 way = vec2(sin(t), -cos(t)), turn = vec2(cos(t), sin(t)), down = way * out_ + turn * round_;
  if (u_carved.x > 0.0 && here.y < 0.02) {
    float a = (there(i + ivec2(5, 0), n) - there(i - ivec2(5, 0), n)) / (20.0 * ROUND / float(n.x + 1) * r), b = (there(i + ivec2(0, 3), n) - there(i - ivec2(0, 3), n)) / (6.0 * SPAN / float(n.y + 1) * r);
    vec2 broad = way * b + turn * a; float steep = length(broad), much = u_carved.x * smoothstep(u_carved.z, u_carved.z + 0.45, steep) * smoothstep(140.0, 500.0, r), wide = u_carved.y, size = 0.5;
    vec2 across = vec2(-broad.y, broad.x) / max(steep, 0.05) * min(0.5 + steep, 1.3), g = r * way; vec3 cut = vec3(0.0);
    for (int k = 0; k < 4 + u_more; k++) { vec3 v = gullies(g / wide, across + vec2(-cut.z, cut.y) * u_carved.y * 0.12); cut += size * vec3(v.x, v.yz / wide); size *= 0.52; wide *= 0.48; }
    here.x += much * (cut.x - 0.5); down += much * cut.yz;
  }
  o = vec4(here.x, down, here.y);
}`;

// ---- that relief as it is seen: along each direction outwards until the ground is met
const VISTA = `${BARE}${NOISE}
uniform sampler2D u_land_;
uniform vec4 u_tile, u_mist;    // (the mist: how thick at the ground, over how many metres it thins out, how far you see, how deep the snow lies)
uniform float u_land;
uniform vec4 u_ways;            // (where the sun sets, and where it stands by day)
layout(location = 0) out vec4 o_skin;   // the ground's own colour (its root), and how much of the pixel is land
layout(location = 1) out vec4 o_lit;    // how high the sun must stand where it sets, the same by day, how much sky it sees, how much air is before it
layout(location = 2) out vec4 o_lie;    // which way it faces: to the side, up. How much of it lets light through
vec4 at(float t, float r) { return textureLod(u_land_, vec2(t / (2.0 * ROUND) + 0.5, log(max(r, NEAR) / NEAR) / SPAN), 0.0); }
vec4 over(vec2 g) { return at(atan(g.x, -g.y), length(g)); }
float hidden(vec2 g, float h, float r, vec2 way) {  // how high the sun must stand to come over what is before it
  float edge = -0.2;
  for (int i = 1; i <= 56 + u_more; i++) { float d = (6.0 + 0.004 * r) * pow(1.13, float(i)); if (d > 9000.0) break; edge = max(edge, (over(g + way * d).x - h - 1.0) / d); }
  return edge;
}
float cut(float x, float at_, float soft) { return smoothstep(at_ - soft, at_ + soft, x); }
void main() {
  vec2 uv = (gl_FragCoord.xy + u_tile.xy) / u_tile.zw;
  float t = (uv.x * 2.0 - 1.0) * ROUND, much = 0.0, px = (HIGH - LOW) / u_tile.w;
  vec4 skin = vec4(0.0), lit = vec4(0.0), lie = vec4(0.0), skin_ = skin, lit_ = lit, lie_ = lie; float last = -1.0;
  for (int s = 0; s < 4 + u_more; s++) {
    float turn = t + (float(s & 1) - 0.5) * ROUND / u_tile.z, rise = mix(LOW, HIGH, uv.y) + (float(s >> 1) - 0.5 + 0.5 * (float(s & 1) - 0.5)) * 0.5 * px, k = 0.0, was = 0.0, hit = -1.0;
    const int STEPS = 420;
    for (int i = 0; i < STEPS; i++) {
      k = (float(i) + 0.5) / float(STEPS); float r = NEAR * exp(k * SPAN);
      if (at(turn, r).x > ${EYE}.0 + rise * r) { hit = k; break; }
      was = k;
    }
    if (hit < 0.0) continue;
    for (int i = 0; i < 6 + u_more; i++) { float m = 0.5 * (was + hit), r = NEAR * exp(m * SPAN); if (at(turn, r).x > ${EYE}.0 + rise * r) hit = m; else was = m; }
    if (last >= 0.0 && abs(hit - last) < 0.006) { skin += skin_; lit += lit_; lie += lie_; continue; }  // (the same ground as the last look: only an edge needs all four)
    last = -1.0;
    float r = NEAR * exp(hit * SPAN);
    vec2 way = vec2(sin(turn), -cos(turn)), g = r * way; vec4 here = at(turn, r); float h = here.x;
    if (u_land > 2.5 && u_land < 3.5 && h < 0.5) continue;
    // roughness down to the size of a pixel (its height moves the noise, else steep walls show streaks)
    float metre = 0.00086 * r, tree = max(here.w, 0.0), grit = 0.0, all_ = 0.0, wide = 160.0; vec2 rough = vec2(0.0), q = g + vec2(0.62, -0.78) * h * 1.3;
    for (int i = 0; i < 9 + u_more; i++) { float show = smoothstep(1.6, 4.0, wide / metre); if (show <= 0.0) break; vec3 v = noised(q / wide + float(i) * 7.1); rough += show * v.yz; grit += show * (v.x - 0.5); all_ += show; wide *= 0.46; }
    grit /= sqrt(max(all_, 1.0));
    float bumpy = u_land < 0.5 || u_land > 1.5 && u_land < 3.0 ? 0.10 : u_land > 5.5 ? 0.13 : 0.20;
    vec2 lean = here.yz * (tree > 0.02 ? 0.7 : 1.0) + rough * (tree > 0.02 ? 0.42 : bumpy);
    vec3 n = normalize(vec3(-lean.x, 1.0, -lean.y));
    float steep = 1.0 - n.y, broad = 1.0 - 1.0 / sqrt(1.0 + dot(here.yz, here.yz)), patchy = fbm(g * 0.012, 5), through = 0.0;
    vec3 c;
    float strata = noised(vec2(h * 0.055 + 2.0 * patchy, 1.7)).x, stone = 0.72 + 0.9 * grit + 0.35 * (strata - 0.5);
    if (u_land < 0.5) c = mix(vec3(0.050, 0.075, 0.026), vec3(0.105, 0.100, 0.042), patchy + 0.5 * grit);
    else if (u_land < 1.5) {
      c = mix(vec3(0.045, 0.076, 0.024) * (1.0 + grit), vec3(0.15, 0.135, 0.118) * stone, cut(broad + 0.20 * grit, 0.24, 0.05));
      c = mix(c, vec3(0.17, 0.155, 0.14) * stone, cut(h + 260.0 * (patchy - 0.5) + 160.0 * grit, 700.0, 70.0));
      c = mix(c, vec3(0.80, 0.84, 0.90), cut(h + 420.0 * (patchy - 0.5) + 240.0 * grit, 800.0, 60.0) * cut(-broad - 0.22 * grit, -0.44, 0.04));
    } else if (u_land < 2.5) c = mix(vec3(0.030, 0.060, 0.016), vec3(0.075, 0.105, 0.030), patchy);
    else if (u_land < 3.5) c = mix(vec3(0.05, 0.085, 0.026) * (1.0 + grit), vec3(0.30, 0.265, 0.22) * stone * (0.75 + 0.5 * noised(vec2(turn * r * 0.09, h * 0.012)).x), cut(broad + 0.2 * grit, 0.34, 0.05));
    else if (u_land < 4.5) c = here.w < -0.5 ? mix(vec3(0.33, 0.13, 0.065), vec3(0.47, 0.27, 0.15), smoothstep(0.35, 0.6, noised(vec2(h * 0.09 + 0.6 * patchy, 0.3)).x * 0.6 + strata * 0.4)) * (0.35 + 0.9 * stone) : vec3(0.44, 0.27, 0.14) * (0.94 + 0.3 * grit);
    else if (u_land < 5.5) c = mix(vec3(0.76, 0.82, 0.90), vec3(0.13, 0.135, 0.15) * stone, cut(0.5 * (steep + broad) + 0.16 * grit, 0.50, 0.04));
    else c = vec3(0.17, 0.165, 0.16) * (0.65 + 0.7 * patchy + 0.5 * grit);
    if (here.w < -0.5 && u_land < 2.6) c = vec3(0.20, 0.185, 0.15) * (0.75 + 0.8 * grit);
    tree *= 1.0 - cut(broad, 0.66, 0.08);
    if (tree > 0.02) {
      float own = rnd(floor(g / (7.0 + 0.004 * r))); vec3 leaf = u_land < 1.5 && u_land > 0.5 || u_land > 4.6 ? vec3(0.020, 0.042, 0.022) : mix(vec3(0.030, 0.062, 0.016), vec3(0.085, 0.105, 0.024), own);
      c = mix(c, leaf * (0.18 + 1.6 * tree * tree) * (0.75 + 0.5 * own + 1.5 * grit), 0.97); through = 0.5 * tree;
      if (u_land > 4.6) c = mix(c, vec3(0.74, 0.80, 0.88), cut(n.y * 0.6 + 0.45 * tree + 0.35 * grit, 0.66, 0.09) * 0.85);
    }
    float open = 0.0;
    for (int i = 0; i < 7 + u_more; i++) { float a = 0.8976 * float(i); vec2 w = vec2(cos(a), sin(a)); float e = max(max((over(g + w * 0.012 * r).x - h) / (0.012 * r), (over(g + w * 0.05 * r).x - h) / (0.05 * r)), 0.8 * (over(g + w * 0.004 * r).x - h) / (0.004 * r)); open += 1.0 - clamp(e / sqrt(1.0 + e * e), 0.0, 1.0); }
    open = open / 7.0 * (0.60 + 0.40 * n.y) * (tree > 0.02 ? 0.30 + 0.70 * tree : clamp(0.92 + 0.9 * grit, 0.4, 1.0));
    // the air before it: thick near the ground, thin above
    float up_ = (h - ${EYE}.0) / r, thick = u_mist.x * (abs(h - ${EYE}.0) < 0.5 ? exp(-h / u_mist.y) : (exp(-${EYE}.0 / u_mist.y) - exp(-max(h, 0.0) / u_mist.y)) * u_mist.y / (h - ${EYE}.0));
    float air = 1.0 - exp(-r * (thick * (0.65 + 0.7 * fbm(vec2(turn * 7.0, h * 0.006 + log(r)), 4)) + 1.0 / u_mist.z));
    last = hit;
    skin_ = vec4(sqrt(max(c, 0.0)), 1.0);
    lit_ = vec4(sqrt(clamp(hidden(g, h, r, u_ways.xy) + 0.2, 0.0, 1.0)), sqrt(clamp(hidden(g, h, r, u_ways.zw) + 0.2, 0.0, 1.0)), open, air);
    lie_ = vec4(0.5 + 0.5 * dot(n.xz, vec2(-way.y, way.x)), 0.5 + 0.5 * n.y, through, 0.0);
    skin += skin_; lit += lit_; lie += lie_;
  }
  o_skin = skin * 0.25; o_lit = lit * 0.25; o_lie = lie * 0.25;
}`;

// ---- what grows near by: everything is a blade from a root, bent by its weight, flat or round, whole or feathered (a
// palm's trunk and leaves, a fir's branches)
const WHOLE = 0, ROUNDED = 1, FEATHER = 2, NEEDLES = 3, LEAVES = 4, GLOWING = 5, FROST = 6, CRYSTAL = 7;
const PIECES = 7;
const PLANT = `${BARE}
in vec2 a_corner;
in vec4 a_root, a_way;
in vec4 a_skin, a_out;          // its colour and what it is, which way that side of the plant looks and how open it is there
uniform vec4 u_part;
out vec3 v_skin, v_norm, v_at, v_along;
out vec2 v_uv;
flat out vec4 v_is;             // (what it is, how open, a number of its own, how many metres long)
void main() {
  float k = a_corner.x, kind = floor(a_skin.w), long_ = length(a_way.xyz);
  vec3 at = a_root.xyz + a_way.xyz * k - vec3(0.0, a_way.w * long_ * k * k, 0.0), along = normalize(a_way.xyz - vec3(0.0, 2.0 * a_way.w * long_ * k, 0.0) + 1e-5);
  vec3 to = normalize(vec3(0.0, 7.0, ${RING_AT}.0) - at), flat_ = normalize(cross(along, abs(along.y) > 0.95 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0))), side = normalize(cross(along, to));
  if (kind == ${FEATHER}.0 || kind == ${NEEDLES}.0 || kind == ${FROST}.0) side = normalize(mix(flat_ * sign(dot(flat_, side) + 1e-4), side, 0.55));
  float wide = a_root.w * (kind == ${CRYSTAL}.0 ? (k < 0.68 ? 0.86 + 0.2 * k : 3.1 * (1.0 - k)) : kind == ${ROUNDED}.0 ? (1.0 - 0.45 * k) * (1.0 + 0.7 * exp(-k * long_ * 1.6)) : kind == ${GLOWING}.0 ? (k < 0.75 ? 1.0 : 4.0 * (1.0 - k)) : kind == ${WHOLE}.0 ? 1.0 - k * k : 1.0);
  at += side * a_corner.y * wide;
  vec3 face = normalize(cross(side, along)); if (dot(face, to) < 0.0) face = -face;
  v_norm = kind == ${ROUNDED}.0 || kind == ${GLOWING}.0 || kind == ${CRYSTAL}.0 ? normalize(face + side * a_corner.y * 1.2) : normalize(face * (kind == ${LEAVES}.0 ? 0.25 : 0.6) + a_out.xyz);
  v_skin = a_skin.rgb; v_uv = vec2(k, a_corner.y); v_is = vec4(kind, a_out.w, fract(float(gl_InstanceID) * 0.61803), long_); v_at = at; v_along = side;
  vec2 g = at.xz - vec2(0.0, ${RING_AT}.0); float far = length(g);
  vec2 p = vec2(atan(g.x, -g.y) / (2.0 * ROUND) + 0.5, ((at.y - 7.0) * ${RING}.0 / far + 7.0) / ${(RING * TALL).toFixed(2)} + 0.02);
  p = (p - u_part.xy) / u_part.zw;
  gl_Position = vec4(p * 2.0 - 1.0, clamp((far - 30.0) / 400.0, 0.0, 1.0) * 2.0 - 1.0, 1.0);
}`;
const PLANT_LIGHT = `${BARE}${NOISE}
in vec3 v_skin, v_norm, v_at, v_along;
in vec2 v_uv;
flat in vec4 v_is;
uniform float u_aired;            // how much air is before what stands 100 metres off
layout(location = 0) out vec4 o_skin;
layout(location = 1) out vec4 o_lit;
layout(location = 2) out vec4 o_lie;
void main() {
  float k = v_uv.x, x = abs(v_uv.y), dim = 1.0, open = v_is.y, through = 0.0; vec3 n = v_norm;
  if (v_is.x == ${FEATHER}.0) {                                                             // a palm's leaf: its rib, and leaflets that point forward
    float reach = pow(max(sin(3.1416 * pow(k * 0.97 + 0.03, 0.75)), 0.0), 0.55) * (0.86 + 0.14 * rnd(vec2(floor((k - x * 0.12) * 42.0), v_is.z))), saw = fract((k - x * 0.12) * 42.0 + (v_uv.y > 0.0 ? 0.4 : 0.0));
    if (x > 0.05 && (x > reach || abs(saw - 0.5) > 0.40 * (1.0 - 0.80 * x / max(reach, 0.01)) + 0.03)) discard;
    dim = x < 0.05 ? 1.1 : 0.55 + 0.6 * saw; n += v_along * sign(v_uv.y) * 0.45 * (saw - 0.3); open *= 0.65 + 0.35 * k; through = 0.45;
  } else if (v_is.x == ${NEEDLES}.0) {                                                      // a fir's branch: twigs that point outwards, thick with needles, dark near the trunk
    float n_ = max(v_is.w * 2.6, 5.0), along = k - 0.32 * x, id = floor(along * n_ + (v_uv.y > 0.0 ? 0.5 : 0.0)), saw = fract(along * n_ + (v_uv.y > 0.0 ? 0.5 : 0.0)), own = rnd(vec2(id, v_is.z * 91.0 + step(0.0, v_uv.y)));
    float reach = pow(1.0 - k, 0.75) * min(k * 5.0 + 0.25, 1.0) * (0.60 + 0.40 * own), out_ = x / max(reach, 0.01), fuzz = rnd(floor(vec2(k * v_is.w, v_uv.y) * 22.0) + v_is.z * 37.0);
    if (x > 0.06 && (out_ > 1.0 || abs(saw - 0.5) > 0.50 - 0.34 * out_ - 0.20 * fuzz)) discard;
    dim = (0.55 + 0.55 * max(out_, k) + 0.30 * (fuzz - 0.5)) * (0.85 + 0.3 * own); n += v_along * v_uv.y * 0.5 + vec3(0.0, 0.7 * (0.5 - abs(saw - 0.5)), 0.0); open *= 0.22 + 0.78 * k; through = 0.35;
  } else if (v_is.x == ${FROST}.0) {                                                        // the snow that lies on it, in pads
    float pads = noised(vec2(k * v_is.w * 1.5 + v_is.z * 50.0, v_uv.y * 1.3 + v_is.z * 9.0)).x, edge = rnd(floor(vec2(k * v_is.w, v_uv.y) * 14.0));
    if (x > pow(1.0 - k, 0.7) * (0.55 + 0.75 * pads) - 0.16 * edge || pads < 0.26 + 0.16 * k) discard;
    dim = 0.90 + 0.2 * pads; n += vec3(0.0, 1.0, 0.0) + v_along * v_uv.y * 0.6; open *= 0.55 + 0.45 * k; through = 0.25;
  } else if (v_is.x == ${LEAVES}.0) {                                                       // a spray of leaves: two layers, each leaf with a tilt and a shade of its own
    vec2 q = vec2(k * 2.0 - 1.0, v_uv.y); bool found = false;
    for (int i = 0; i < 2 + u_more && !found; i++) {
      float turn = v_is.z * 40.0 + float(i) * 0.9, c = cos(turn), s = sin(turn); vec2 p = mat2(c, s, -s, c) * q * 2.6 + float(i) * 0.5 + v_is.z * 19.0, id = floor(p), r = rnd2(id + float(i) * 31.0); float a = 6.28 * r.x;
      vec2 f = p - id - 0.5 - 0.22 * (r - 0.5), mid = mat2(c, -s, s, c) * ((id + 0.5 - float(i) * 0.5 - v_is.z * 19.0) / 2.6); f = mat2(cos(a), sin(a), -sin(a), cos(a)) * f;
      float half_ = 0.27 * sqrt(max(1.0 - pow(abs(f.x) / 0.52, 2.0), 0.0)) * (1.0 - 0.5 * f.x);
      if (length(mid) < 0.98 && rnd(id + 3.3) < 0.90 && abs(f.y) < half_) { found = true; dim = (0.70 + 0.6 * r.y) * (abs(f.y) < 0.03 ? 1.15 : 1.0) * (i > 0 ? 0.7 : 1.0); n += 0.55 * vec3(r.x - 0.5, 0.6 * (r.y - 0.3), rnd(id) - 0.5); }
    }
    if (!found) discard;
    through = 0.75;
  } else if (v_is.x == ${ROUNDED}.0) {                                                      // bark: ridges along it
    float ridge = noised(vec2(v_uv.y * 5.0 + v_is.z * 40.0, k * v_is.w * 0.9)).x * 0.6 + noised(vec2(v_uv.y * 11.0 + v_is.z * 90.0, k * v_is.w * 2.6)).x * 0.4;
    dim = 0.40 + 1.15 * ridge; n += v_along * (ridge - 0.5) * 1.2;
  }
  if (v_is.x == ${CRYSTAL}.0) {                                                             // three faces with bright edges, veils and cracks inside, dark at the root
    float y = v_uv.y + 0.18 * (v_is.z - 0.5), side_ = y < -0.34 ? -1.0 : y > 0.30 ? 1.0 : 0.0, edge = min(abs(y + 0.34), abs(y - 0.30)), tip = k > 0.68 ? 1.0 : 0.0, metre = k * v_is.w;
    float veil = fbm(vec2(y * 2.2 + v_is.z * 60.0, metre * 1.7), 4), crack = noised(vec2(y * 3.0 + metre * 2.2 + v_is.z * 30.0, metre * 5.0 - y * 4.0)).x, band = noised(vec2(v_is.z * 80.0, metre * 9.0)).x;
    dim = (side_ < 0.0 ? 0.40 : side_ > 0.0 ? 0.62 : 0.95) * (tip > 0.5 ? 1.25 : 1.0) * (0.35 + 1.1 * veil) * (0.82 + 0.3 * band) + 0.9 * smoothstep(0.05, 0.0, edge) + 0.7 * smoothstep(0.05, 0.0, abs(crack - 0.5)) * veil + 0.6 * smoothstep(0.03, 0.0, abs(k - 0.68));
    dim *= 0.12 + 0.88 * smoothstep(0.0, 0.55, k); n += v_along * side_ * 0.9; through = 1.0;
  }
  n = normalize(n);
  vec2 g = v_at.xz - vec2(0.0, ${RING_AT}.0); float far = length(g); g /= far;
  o_skin = v_is.x == ${CRYSTAL}.0 ? vec4(v_skin.r, clamp(dim * 0.55, 0.0, 1.0), 0.0, 1.0) : vec4(sqrt(v_skin * dim), 1.0);  // (a crystal: where in the show's colours it lies, and how bright)
  o_lit = vec4(0.4, 0.4, v_is.x == ${GLOWING}.0 || v_is.x == ${CRYSTAL}.0 ? 1.0 : clamp(open, 0.0, 1.0) * 0.97, 1.0 - exp(-(far < 100.0 ? far * far * 1e-4 : 0.4 + 0.006 * far) * u_aired));
  o_lie = vec4(0.5 + 0.5 * dot(n.xz, vec2(-g.y, g.x)), clamp(0.5 + 0.5 * n.y, 0.0, 1.0), through, 0.0);
}`;
const HALVE = `${BARE}
uniform sampler2D u_one, u_two, u_three;
uniform vec4 u_tile;
layout(location = 0) out vec4 o_skin;
layout(location = 1) out vec4 o_lit;
layout(location = 2) out vec4 o_lie;
void main() { vec2 uv = (gl_FragCoord.xy - u_tile.xy) / u_tile.zw; o_skin = textureLod(u_one, uv, 0.0); o_lit = textureLod(u_two, uv, 0.0); o_lie = textureLod(u_three, uv, 0.0); }`;

// ---- the sky's light: sunlight scattered once on its way to you (plus a share for the rest), none in the earth's
// shadow
const FALL = `${BARE}
uniform vec4 u_sun;
uniform vec4 u_tint;            // what the air is like: its blue's share for each colour, how bright
uniform vec2 u_size;
out vec4 o;
const float EARTH = 6360.0, AIR = 6440.0;
const vec3 RAY = vec3(5.8e-3, 13.5e-3, 33.1e-3), OZONE = vec3(0.65e-3, 1.88e-3, 0.085e-3);
float leaves(vec3 p, vec3 d, float r) { float b = dot(p, d), c = dot(p, p) - r * r, h = b * b - c; return h < 0.0 ? -1.0 : -b + sqrt(h); }
vec3 dense(float h) { return vec3(exp(-h / 8.0), exp(-h / 1.2), max(1.0 - abs(h - 25.0) / 15.0, 0.0)); }
vec3 left(vec3 p, vec3 d) {     // how much of the sun's light comes through to there
  float b = dot(p, d), low = dot(p, p) - b * b; if (b < 0.0 && low < EARTH * EARTH) return vec3(0.0);
  float far = leaves(p, d, AIR), s = far / 10.0; vec3 sum = vec3(0.0);
  for (int i = 0; i < 10; i++) sum += dense(length(p + d * (float(i) + 0.5) * s) - EARTH) * s;
  return exp(-(RAY * u_tint.rgb * sum.x + 4.4e-3 * u_sun.w * sum.y + OZONE * sum.z));
}
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  float t = (uv.x - 0.5) * 6.2832, e = uv.y * uv.y * 1.5708;
  vec3 d = vec3(sin(t) * cos(e), sin(e), -cos(t) * cos(e)), p = vec3(0.0, EARTH + 0.6, 0.0), sum = vec3(0.0), gone = vec3(0.0);
  float far = leaves(p, d, AIR), mu = dot(d, u_sun.xyz), was = 0.0, g = 0.76;
  float ray = 0.0597 * (1.0 + mu * mu), mie = 0.1194 * (1.0 - g * g) * (1.0 + mu * mu) / ((2.0 + g * g) * pow(1.0 + g * g - 2.0 * g * mu, 1.5));
  for (int i = 0; i < 30; i++) {
    float k = (float(i) + 0.5) / 30.0, at = far * k * k, step_ = far * (2.0 * k) / 30.0; vec3 q = p + d * at, m = dense(length(q) - EARTH);
    vec3 now = (RAY * u_tint.rgb * m.x + 4.4e-3 * u_sun.w * m.y + OZONE * m.z) * step_, seen = exp(-gone - 0.5 * now), sun = left(q, u_sun.xyz);
    sum += seen * step_ * (sun * (RAY * u_tint.rgb * m.x * ray + 4.0e-3 * u_sun.w * m.y * mie) + (sun + 0.02 * smoothstep(-0.16, 0.10, u_sun.y)) * (RAY * u_tint.rgb * m.x + 4.0e-3 * u_sun.w * m.y) * 0.030);
    gone += now;
  }
  o = vec4(sum * u_tint.w, 1.0);
}`;


// ---- drawn every frame
const ROOF = 1.25;
export const SKY = [ROUND, ROOF];  // (how far to both sides and how high the painted sky reaches)
const live = (HEAD, SOUND, POOLED, STAGE) => {
  const HEAVEN = `${HEAD}${SOUND}
uniform sampler2D u_grain, u_fall;
uniform vec4 u_sun, u_day, u_over;  // (over: how strong the polar lights are, how many clouds, how much nebula, the wind)
uniform vec2 u_size;
uniform float u_low;            // (the lowest direction in the picture: below the horizon in space)
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  float t = (uv.x * 2.0 - 1.0) * ${ROUND}, e = u_low + uv.y * (${ROOF} - u_low) + 0.001, time = eye.w;
  vec2 way = vec2(sin(t), -cos(t)); vec3 d = vec3(way.x * cos(e), sin(e), way.y * cos(e)), light = vec3(0.0);
  float cover = 0.0;
  if (u_over.z > 0.01) {                                                                    // (a nebula: gas in the show's colours, torn by dark lanes)
    vec2 q = vec2(t * 0.16, e * 0.20) + vec2(0.13, 0.31); vec2 w = textureLod(u_grain, q * 0.9 + time * 0.0004, 1.0).ba - 0.5;
    float n1 = textureLod(u_grain, q * 1.1 + w * 0.22, 0.0).b, n2 = textureLod(u_grain, q * 2.3 - w * 0.35, 0.0).a, n3 = textureLod(u_grain, q * 5.1 + w * 0.5, 0.0).b, band = exp(-pow((e - 0.42 - 0.30 * sin(t * 1.1 + 0.6)) * 2.3, 2.0));
    float gas = smoothstep(0.40, 0.78, n1 * 0.62 + n3 * 0.38) * (0.25 + band), core = smoothstep(0.52, 0.80, n2 * 0.6 + n1 * 0.4) * band, lane = smoothstep(0.50, 0.66, n2 * 0.55 + n3 * 0.45);
    light += u_over.z * (mix(b.rgb, vec3(0.10, 0.18, 0.42), 0.22) * gas * 0.62 + mix(a.rgb, vec3(0.80, 0.30, 0.34), 0.15) * core * 0.85 + mix(vec3(1.0, 0.88, 0.76), c.rgb, 0.3) * core * core * 0.7) * (1.0 - 0.75 * lane) * (0.85 + 0.25 * sound.x);
  }
  if (u_low < -0.01) {                                                                      // a galaxy, seen aslant: a bright heart, arms with dark lanes and young stars
    vec2 q = vec2((t + 0.62) * cos(e), e - 0.60); q = mat2(0.88, 0.47, -0.47, 0.88) * q; q.y *= 2.5; q *= 2.3;
    float r = length(q), turn = atan(q.y, q.x), arm = cos(2.0 * (turn - 2.7 * log(r + 0.07)) + time * 0.010), n1 = textureLod(u_grain, q * 0.55 + 0.3, 0.0).b, n2 = textureLod(u_grain, q * 1.7, 0.0).a, n3 = textureLod(u_grain, q * 4.7, 0.0).b;
    float body = exp(-r * 2.6), arms = smoothstep(-0.25, 0.95, arm + 1.4 * (n1 - 0.5)) * exp(-r * 1.9) * smoothstep(1.55, 0.5, r), dust = smoothstep(0.47, 0.62, n2 * 0.6 + n1 * 0.4) * smoothstep(0.06, 0.25, r) * (0.5 + 0.5 * arm), knots = smoothstep(0.60, 0.74, n3 * 0.6 + n2 * 0.4) * arms;
    light += (mix(vec3(1.0, 0.80, 0.56), hot.rgb, 0.25) * (1.6 * exp(-r * 9.0) + 0.45 * body) + mix(b.rgb * 1.3, vec3(0.45, 0.58, 1.0), 0.35) * arms * (0.35 + 0.9 * n2) + mix(a.rgb * 2.0, vec3(1.0, 0.45, 0.55), 0.3) * knots * 0.7) * (1.0 - 0.72 * dust) * 0.75;
  }
  if (u_over.x > 0.01) {                                                                    // the polar lights: curtains over a winding line far below, seen through all their height
    float cote = cos(e) / (sin(e) + 0.07), grain_ = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715)))), k = abs(t) / ${ROUND} * 100.0;
    vec4 v = vec4(0.0); for (int i = 0; i < 5; i++) v += voice(k + float(i) * 3.0) / 5.0;    // (the melody runs outwards along them)
    vec2 warp = (textureLod(u_grain, way * cote * 0.016 + vec2(time * 0.0011, 0.2), 1.0).ba - 0.5) * 3.4;
    vec3 low_ = mix(vec3(0.05, 1.0, 0.42), mix(b.rgb, lead.rgb, 0.35) * 1.8, 0.82), top_ = mix(vec3(0.42, 0.10, 0.95), a.rgb * 1.7, 0.82), glow = vec3(0.0);
    const int STEPS = 44;
    float here_ = smoothstep(0.32, 0.52, textureLod(u_grain, vec2(t * 0.09 + time * 0.0007, 0.62 + e * 0.05), 2.0).b);
    for (int i = 0; i < STEPS; i++) {
      float h = (float(i) + grain_) / float(STEPS), alt = 1.0 + 1.9 * h * (0.45 + 0.55 * h) + 0.10 * v.r;
      vec2 p = way * cote * alt, q = p + warp;
      vec4 n = textureLod(u_grain, q * vec2(0.021, 0.034) + vec2(time * 0.0014, -time * 0.0008), 0.0);
      float fine = textureLod(u_grain, q * vec2(0.42, 0.37) + vec2(time * 0.007, 0.0), 0.0).a, wide = 0.0075 + 0.0035 * cote;
      float line = exp(-pow((n.b - 0.475) / wide, 2.0)) + 0.75 * exp(-pow((n.a - 0.55) / wide, 2.0)) + 0.10 * exp(-pow((n.b - 0.475) / (wide * 6.0), 2.0)), rays = smoothstep(0.34, 0.68, fine);
      float shine = smoothstep(0.0, 0.035, h) * (1.5 * exp(-h * 11.0) + (0.12 + 1.0 * rays) * exp(-h * (4.4 - 2.7 * rays)));
      glow += mix(low_, top_, smoothstep(0.08, 0.58, h)) * line * shine;
    }
    glow *= 7.5 / float(STEPS); glow /= 1.0 + 0.55 * max(glow.r, max(glow.g, glow.b));
    light += glow * 1.15 * u_over.x * (0.25 + 0.75 * here_) * (0.60 + 1.0 * v.g + 0.22 * sound.x) * smoothstep(0.02, 0.20, e) * smoothstep(${ROOF}, 0.75, e);
  }
  if (u_over.y > 0.01) {                                                                    // the clouds: drifting, with the light from below or behind them
    float cote = cos(e) / (sin(e) + 0.09); vec2 p = way * cote * 0.075 + vec2(time * 0.0011 * u_over.w, 0.0), s = normalize(vec2(u_sun.x, u_sun.z)) * 0.02;
    vec2 w = (textureLod(u_grain, p * 0.7, 1.0).ba - 0.5) * 0.10;
    float n = textureLod(u_grain, p * vec2(0.9, 1.7) + w, 0.0).b * 0.54 + textureLod(u_grain, p * vec2(2.6, 4.9) + w * 2.0, 0.0).a * 0.28 + textureLod(u_grain, p * vec2(6.1, 12.0) + w * 4.0, 0.0).b * 0.18;
    float m = textureLod(u_grain, (p + s) * vec2(0.9, 1.7) + w, 0.0).b * 0.54 + textureLod(u_grain, (p + s) * vec2(2.6, 4.9) + w * 2.0, 0.0).a * 0.28 + 0.09;
    float body = smoothstep(0.62 - 0.26 * u_over.y, 0.76 - 0.22 * u_over.y, n), thin = exp(-3.0 * body), to = max(dot(d, u_sun.xyz), 0.0);
    vec3 here = textureLod(u_fall, vec2(t / 6.2832 + 0.5, sqrt(e / 1.5708)), 0.0).rgb, glow = textureLod(u_fall, vec2(atan(u_sun.x, -u_sun.z) / 6.2832 + 0.5, 0.30), 2.0).rgb * mix(vec3(1.05, 0.72, 0.74), vec3(1.0), u_day.w);
    vec3 c = here * 0.55 + glow * (0.25 + 0.65 * pow(to, 5.0)) * (0.45 + 1.1 * clamp((n - m) * 6.0 + 0.45, 0.0, 1.0)) + u_day.rgb * (0.05 + 0.6 * pow(to, 24.0)) * thin + above.rgb * 0.8;
    float low = (1.0 - u_day.w) * smoothstep(-0.085, -0.01, u_sun.y) * smoothstep(0.24, 0.05, u_sun.y), side = 0.5 + 0.5 * dot(d, u_sun.xyz);
    c += mix(vec3(0.86, 0.25, 0.30), vec3(1.0, 0.52, 0.38), smoothstep(-0.05, 0.09, u_sun.y + 0.05 * (side - 0.5))) * low * pow(side, 2.0) * (0.05 + 0.50 * clamp((n - m) * 7.0 + 0.5, 0.0, 1.0)) * mix(0.55, 1.0, thin);  // (a sun at the earth's edge sets them on fire)
    c = mix(c, u_day.rgb * (0.62 + 0.55 * clamp((n - m) * 5.0 + 0.5, 0.0, 1.0)) * mix(0.80, 1.05, thin) + here * 0.25, show.z);
    cover = body * smoothstep(0.012, 0.10, e) * 0.88;
    light = light * (1.0 - cover) + c * cover;
  }
  o = vec4(light, cover);
}`;
  const SKY = `${HEAD}${POOLED}
uniform sampler2D u_mirror, u_grain, u_fall, u_heaven, u_far, u_farlit, u_farlie, u_near, u_nearlit, u_nearlie;
uniform sampler3D u_smoke;
uniform vec4 u_sun, u_day;      // which way the sun or the moon is, how large it looks. Its light, and whether it is a moon
uniform vec4 u_ways;            // how much mist hides the land, the ground's kind, the water's, how much stars there are
uniform vec4 u_soil, u_deep;    // the ground's colour and how wet it is, the water's and how rough
uniform vec4 u_orb, u_orblit;   // a planet: where and how large. Its colour, and its ring
uniform float u_round;          // how far the sun has gone from where it sets to where it stands by day
uniform float u_low;            // the lowest direction of what is above: below 0 there is nothing to stand on around you
uniform sampler2D u_before;     // the place before this one, as it was last seen
uniform mat3 u_seen;            // (to your right, up and ahead, as it was seen then)
uniform vec4 u_turn;            // how far this place has come over it, that picture's width and height
uniform vec4 u_fell;            // a falling star: where it is (turn, height), which way, how bright
out vec4 o;
float told_(float k) { return 0.5 * (sound.x + (k > 0.5 ? sound.z : sound.y)); }
float starry(vec3 d, float n, float much) {
  vec2 q = vec2(atan(d.x, -d.z), asin(clamp(d.y, -1.0, 1.0))) * n, id = floor(q), f = fract(q) - 0.5;
  float h = hash(id), own = hash(id + 7.3), round_ = max(length(d.xz), 0.2);           // (high up the cells grow narrow: fewer of them hold a star, and it stays round)
  if (h > much * round_) return 0.0;
  vec2 off = f - 0.7 * (vec2(hash(id + 1.7), hash(id + 3.1)) - 0.5);
  off.x *= round_; float wide = up.w * 2.0 / size.y, px = max(n * wide * 0.8, 0.022);  // (a pixel wide. Where pixels are coarse it is fainter for that)
  return exp(-dot(off, off) / (px * px)) * clamp(0.0012 / wide, 0.3, 1.0) * (0.15 + 1.6 * own * own * own * own) * (0.75 + 0.25 * sin(eye.w * (0.5 + own) + h * 90.0));
}
vec3 rich(vec3 c) { return max(mix(vec3(dot(c, vec3(0.35, 0.5, 0.15))), c * vec3(1.02, 0.92, 1.16), 1.24), 0.0); }  // (the eye sees a low sun's colours stronger than they are)
vec3 air(float t, float e) { return rich(textureLod(u_fall, vec2(t / 6.2832 + 0.5, sqrt(clamp(e, 0.0, 1.5708) / 1.5708)), 0.0).rgb); }
vec3 dome() { return 0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb + 0.30 * textureLod(u_fall, vec2(0.5, 0.45), 6.0).rgb; }  // (what the sky sends down)
vec3 stagelight(float x) { return (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(x + beat.x * 0.2)) * (0.75 + 0.45 * beat.y + 0.5 * sound.x) * rig.x + hot.rgb * rig.y * 0.9); }  // (a soft pulse: snow and sand throw it back over much of the picture)
vec3 faced(vec4 lie, float t) {  // the way a surface of the pictures looks: they only hold what faces you
  float side = lie.x * 2.0 - 1.0, up_ = lie.y * 2.0 - 1.0, toward = sqrt(max(1.0 - side * side - up_ * up_, 0.0)); vec2 way = vec2(sin(t), -cos(t));
  return vec3(vec2(-way.y, way.x) * side - way * toward, up_).xzy;
}
float sunny(vec4 lie, vec3 n) { float f = dot(n, u_sun.xyz); return max(f, 0.0) + 0.55 * lie.z * max(-f, 0.0); }  // (leaves glow with the light behind them)
vec3 filled() { return dome() * 1.3 + above.rgb * 1.6 + below.rgb * 0.6 + lead.rgb * 0.012 * sound.w; }
vec3 shone() { return u_day.rgb * mix(3.0, 2.3, u_day.w); }
float foot = 0.0;               // (above 0: only the painted land's tone is wanted, blurred)
float fineness() { return foot + max(log2(float(textureSize(u_far, 0).x) * 2.0 * up.w / (${(2 * ROUND).toFixed(2)} * size.y)) - 0.35, 0.0); }  // (which picture size: chosen here as neighbouring pixels may see other things)
vec3 hazy(vec3 d, float t) { return mix(air(t, 0.05), air(t, 0.22), 0.35) + above.rgb * 0.7 + a.rgb * 0.006 * rig.x + u_day.rgb * vec3(0.55, 0.85, 1.20) * u_day.w * (0.07 + 0.34 * pow(max(dot(d, u_sun.xyz), 0.0), 9.0)); }
// what grows near by, before what is behind it
vec3 grown(vec3 c, vec3 d, vec3 from) {
  float fine_ = fineness(); vec3 sky_ = filled(), sun_ = shone();
  vec2 w = from.xz - vec2(0.0, ${RING_AT}.0), g = d.xz; float A = dot(g, g), B = dot(w, g), k = (-B + sqrt(max(B * B - A * (dot(w, w) - ${RING * RING}.0), 0.0))) / A; vec3 at = from + d * k;
  float high = at.y / ${(RING * TALL).toFixed(2)}, turn = atan(at.x, -(at.z - ${RING_AT}.0));
  if (high > -0.02 && high < 0.98) {
    vec2 q = vec2(turn / ${2 * ROUND} + 0.5, high + 0.02); q.x += (textureLod(u_smoke, vec3(turn * 1.7, high * 0.9, eye.w * 0.045), 0.0).r - 0.5) * 0.0042 * smoothstep(0.02, 0.5, high) * size.z;
    vec4 skin = textureLod(u_near, q, fine_), lit = textureLod(u_nearlit, q, fine_), lie = textureLod(u_nearlie, q, fine_);
    if (skin.a > 0.004) {
      skin.rgb /= skin.a; lit /= skin.a; lie /= skin.a; vec3 root = skin.rgb * skin.rgb, n = faced(lie, turn); float sees = smoothstep(-0.01, 0.05, u_sun.y + 0.02 * high), foot = exp(-high * 2.2);
      vec3 grows = root * (sun_ * sunny(lie, n) * sees * 1.2 * smoothstep(0.10, 0.75, lit.b) + sky_ * lit.b * (1.1 + 0.5 * n.y) + stagelight(turn * 6.0) * clamp(0.5 - 0.5 * n.x * sign(at.x), 0.0, 1.0) * lit.b * (0.40 + 0.9 * foot)) + (lit.b > 0.985 ? (lie.z > 0.8 ? vec3(0.0) : root * 1.6 * (0.35 + 1.4 * beat.y + 0.8 * sound.x)) : vec3(0.0));
      if (lit.b > 0.985 && lie.z > 0.8) { float shine = skin.g * skin.g; grows = mix(vec3(0.20), shade(skin.r) / max(max(shade(skin.r).r, max(shade(skin.r).g, shade(skin.r).b)), 0.05) * 0.5, 0.65) * shine * (sun_ * (0.10 + 0.5 * sunny(lie, n)) * sees + sky_ * 1.2) + shade(skin.r) * shine * (0.55 + 1.2 * beat.y + 0.8 * told_(skin.r)) * 1.5; }
      c = mix(c, mix(grows, hazy(d, atan(d.x, -d.z)), lit.a * (1.0 - 0.45 * show.z)), skin.a * (1.0 - u_ways.x));
    }
  }
  return c;
}
// all that is above the ground in a direction, without what grows near by. (Windows' compiler copies a function to every
// place that calls it: this one and grown() are called once, and what differs is worked out before)
vec3 world(vec3 d) {
  float t = atan(d.x, -d.z), flat_ = max(length(d.xz), 1e-4), e = asin(clamp(d.y, -1.0, 1.0)), night = exp(-28.0 * dot(textureLod(u_fall, vec2(t / 6.2832 + 0.5, 0.5), 3.0).rgb, vec3(0.3, 0.6, 0.1)));
  vec3 c = air(t, e) + mix(above.rgb * 1.2, below.rgb * 0.6, smoothstep(0.0, 0.6, d.y)) * (0.35 + 0.65 * night), haze = hazy(d, t);
  float stars = u_ways.w * night * mix(0.45, 1.3, max(max(show.x, show.y), mood.w)) * (1.0 - 0.5 * mood.x * (1.0 - show.x)), orb = 0.0;
  if (u_orb.w > 0.0) {
    float b_ = dot(d, u_orb.xyz), q = b_ * b_ - 1.0 + u_orb.w * u_orb.w; vec3 pole = normalize(vec3(0.34, 0.90, 0.26));
    if (b_ > 0.0 && q > 0.0) {
      vec3 n = (d * (b_ - sqrt(q)) - u_orb.xyz) / u_orb.w, x_ = normalize(cross(pole, u_orb.xyz)); float lat = dot(n, pole), lon = atan(dot(n, x_), dot(n, cross(pole, x_))) + eye.w * 0.004, edge = smoothstep(0.0, 0.0012, q);
      vec2 w = textureLod(u_grain, vec2(lon * 0.16, lat * 0.5), 1.0).ba - 0.5; float bands = textureLod(u_grain, vec2(lon * 0.02 + w.x * 0.06, lat * 0.62 + w.y * 0.05), 0.0).b, storm = textureLod(u_grain, vec2(lon * 0.32, lat * 1.4) + w * 0.12, 0.0).a;
      float day_ = dot(n, u_sun.xyz), shade_ = smoothstep(-0.10, 0.55, day_), rim = pow(1.0 - max(-dot(n, d), 0.0), 3.0);
      vec3 skin = mix(u_orblit.rgb, mix(vec3(0.95, 0.85, 0.72), a.rgb, 0.35), smoothstep(0.30, 0.68, bands * 0.75 + storm * 0.25)) * (0.55 + 0.9 * storm);
      vec3 globe = skin * u_day.rgb * shade_ * 0.42 + mix(b.rgb, vec3(0.25, 0.5, 1.0), 0.5) * rim * (0.10 + 1.1 * smoothstep(-0.35, 0.4, day_));
      float polar = smoothstep(0.80, 0.86, abs(lat)) * smoothstep(0.97, 0.90, abs(lat)); globe += mix(vec3(0.05, 1.0, 0.45), mix(b.rgb, lead.rgb, 0.4) * 1.6, 0.8) * polar * (0.4 + storm) * smoothstep(0.35, -0.15, day_) * 0.9;
      c = mix(c, globe, edge); orb = edge;
    }
    float down = dot(d, pole); vec3 at = d * (dot(u_orb.xyz, pole) / (abs(down) < 1e-4 ? 1e-4 : down)); float r = length(at - u_orb.xyz) / u_orb.w;
    if (u_orblit.w > 0.0 && dot(at, d) > 0.0 && r > 1.28 && r < 2.35 && (orb < 0.5 || dot(at, d) < b_)) {
      float bands = textureLod(u_grain, vec2(r * 0.55, 0.37), 0.0).b, gap = smoothstep(1.28, 1.36, r) * smoothstep(2.35, 2.2, r) * (1.0 - 0.85 * smoothstep(0.03, 0.0, abs(r - 1.95))), much = gap * smoothstep(0.28, 0.72, bands) * 0.85;
      vec3 off = at - u_orb.xyz; float away = dot(off, u_sun.xyz), dark = away < 0.0 && length(off - u_sun.xyz * away) < u_orb.w ? 0.06 : 1.0;
      c = mix(c, (mix(u_orblit.rgb, vec3(0.9, 0.82, 0.7), 0.5) * u_day.rgb * 0.30 + hot.rgb * 0.02) * dark, much); orb = max(orb, much);
    }
  }
  if ((e > 0.0 || u_low < 0.0) && stars > 0.01) {
    float band = d.x * 0.62 + d.y * 0.7 + d.z * 0.35, milky = exp(-band * band * 14.0);
    float milk = textureLod(u_smoke, d * 1.3, 0.0).r * 0.6 + textureLod(u_smoke, d * 3.1, 0.0).r * 0.4;
    vec3 s = (milky * smoothstep(0.35, 0.8, milk) * 0.05 * mix(above.rgb * 8.0, hot.rgb, 0.4));
    s += mix(vec3(1.0, 0.86, 0.70), vec3(0.72, 0.84, 1.0), fract(milk * 23.0)) * (starry(d, 27.0, 0.035 + 0.05 * milky) + 0.50 * starry(d, 67.0, 0.04 + 0.16 * milky) + 0.30 * starry(d, 131.0, 0.03 + 0.42 * milky));
    if (u_fell.w > 0.0) { vec2 v = vec2(t, e) - u_fell.xy, w = vec2(0.93, -0.37) * sign(u_fell.z); float k = dot(v, -w), x = abs(dot(v, vec2(w.y, -w.x))); s += vec3(0.8, 0.92, 1.0) * u_fell.w * 3.0 * exp(-x * x * 1.2e6) * step(0.0, k) * exp(-k * 16.0); }
    c += s * stars * (1.0 - orb) * (u_low < 0.0 ? 1.0 : smoothstep(0.02, 0.2, d.y));
  }
  float to = dot(d, u_sun.xyz), off = acos(clamp(to, -1.0, 1.0)) / max(u_sun.w, 1e-3);
  if (u_day.w > 0.5) { if (off < 1.0) { float relief = textureLod(u_smoke, d * 21.0, 0.0).r; c += u_day.rgb * 5.0 * smoothstep(1.0, 0.94, off) * (0.55 + 0.75 * smoothstep(0.3, 0.7, relief)); } c += u_day.rgb * (0.9 * exp(-off * 0.55) + 0.10 * exp(-off * 0.10)) * step(1.0, off); }
  else c += u_day.rgb * (24.0 * smoothstep(1.0, 0.85, off) + 0.65 * exp(-max(off - 1.0, 0.0) * 0.55) + 0.12 * exp(-off * 0.09));
  vec4 over = textureLod(u_heaven, vec2(t / ${2 * ROUND} + 0.5, (max(e, u_low + 0.002) - u_low) / (${ROOF} - u_low)), 0.0) * (u_low < 0.0 ? smoothstep(u_low, u_low + 0.25, e) : 1.0) * smoothstep(${ROOF}, ${(ROOF - 0.25).toFixed(2)}, e);  // (it ends below the zenith, softly)
  c = c * (1.0 - over.a) + over.rgb * (1.0 - 0.9 * orb);
  // the far land in the light of now
  float fine_ = fineness(), shown = 1.0 - u_ways.x, rise = d.y / flat_;
  vec3 sky_ = filled(), sun_ = shone();
  vec2 uv = vec2(t / ${2 * ROUND} + 0.5, (rise - ${LOW.toFixed(3)}) / ${(HIGH - LOW).toFixed(3)});
  if (uv.y < 1.0) {
    vec4 lit = textureLod(u_farlit, uv, fine_); float top_ = smoothstep(1.0, 0.97, uv.y);
    float soft_ = fine_ + 1.1 * smoothstep(0.25, 0.85, lit.a);  // (what lies far off in the haze gets softer)
    vec4 skin = textureLod(u_far, uv, soft_) * top_, lie = textureLod(u_farlie, uv, soft_) * top_; lit *= top_;
    if (skin.a > 0.004) {
      skin.rgb /= skin.a; lit /= skin.a; lie /= skin.a; float edge = mix(lit.r * lit.r, lit.g * lit.g, u_round) - 0.2, sees = smoothstep(edge - 0.006, edge + 0.022, u_sun.y / max(length(u_sun.xz), 0.05));
      vec3 n = faced(lie, t), root = skin.rgb * skin.rgb; float lies = sunny(lie, n);
      vec3 lands = root * (sun_ * lies * sees + sky_ * lit.b * (1.1 + 0.6 * n.y) + stagelight(t * 5.0) * 0.05 * lit.b * exp(-lit.a * 3.0));
      lands += root * vec3(1.0, 0.36, 0.30) * (1.0 - u_day.w) * u_ways.w * 0.55 * smoothstep(-0.06, 0.0, u_sun.y) * smoothstep(0.17, 0.05, u_sun.y) * smoothstep(0.10, 0.42, rise) * lit.b * (0.25 + lies);  // (the high snow glows before the sun reaches it)
      c = mix(c, mix(lands, haze, lit.a * (1.0 - 0.45 * show.z)), skin.a * shown);
    }
  }
  return mix(c, mix(c, haze, exp(-max(e, 0.0) * 7.0)), u_ways.x);
}
float spread;                   // (how many metres of ground a pixel covers)
vec4 grains(vec2 q, float scale) { return textureLod(u_grain, q, log2(max(spread * scale * 512.0, 1e-4))); }
float bow(float z) { return 54.0 - max(z + 10.0, 0.0) * 0.61; }  // (ships.js, DECK: how wide a ship's deck is)
float near_to(float s, float wide) { s = (s - 0.05) / wide; return exp(-s * s); }
float wavy(float k) { return 1.0 / (1.0 + k * 0.012); }
void main() {
  vec2 p = gl_FragCoord.xy / size.xy * 2.0 - 1.0;
  vec3 d = normalize(ahead.xyz + right.xyz * p.x * right.w + up.xyz * p.y * up.w), c;
  if (eye.y < 0.0) d.y = max(abs(d.y), 1e-3);                                               // (seen in the floor there is only what is above it)
  // another place comes like a wave that starts behind the stage: before it the old one, bent, behind it the new one
  float come = 1.0, crest = 0.0, tint = 0.0; vec3 before = vec3(0.0);
  if (u_turn.x < 1.0) {
    vec3 q = d * vec3(1.0, 1.5, 1.0); float n = textureLod(u_smoke, q * 0.42 + eye.w * 0.012, 0.0).r, m = textureLod(u_smoke, q.zxy * 0.95 - eye.w * 0.02, 0.0).r;
    float s = u_turn.x * 1.62 - 0.22 - 0.72 * acos(clamp(dot(d, vec3(0.0, 0.19, -0.98)), -1.0, 1.0)) / 1.9 - 0.95 * (n - 0.5) - 0.28 * (m - 0.5);
    come = smoothstep(0.0, 0.17, s); crest = near_to(s, 0.045) + 0.30 * near_to(s, 0.15); tint = fract(n * 1.6 + 0.1);
    vec3 bend = vec3(n - 0.5, m - 0.5, 0.5 - n) * near_to(s, 0.22) * (d.y < 0.0 ? 0.25 : 1.0), w = d + 0.55 * bend, at = w * u_seen;
    before = textureLod(u_before, clamp(at.xy / max(at.z, 0.05) / u_turn.yz * 0.5 + 0.5, 0.002, 0.998), 0.0).rgb;
    vec3 glow = shade(tint) * crest * (0.16 + 0.10 * beat.y) * (1.0 - 0.5 * show.z);
    if (come <= 0.0) { o = vec4(before + glow, 1.0); return; }
    d = normalize(d - 0.40 * bend); if (eye.y < 0.0) d.y = max(abs(d.y), 1e-3); before += glow;
  }
  float k = d.y < -1e-3 ? eye.y / -d.y : 1e5;
  vec3 g = eye.xyz + d * k;
  spread = k * 2.0 * up.w / size.y / sqrt(max(abs(d.y), 0.03));
  float kind = u_ways.y, calm = kind > 4.5 || kind > 2.5 && kind < 3.5 ? 0.0 : show.y, shore = -1.0, water = u_ways.z, foam = 0.0, wetted = 0.0;
  if (k < 1e4 && water > 0.5) {
    if (water < 1.5) { float n = textureLod(u_grain, g.xz * 0.006, 0.0).b - 0.5, run = sin(eye.w * 0.42 + 7.0 * n) * 1.6 + sin(eye.w * 0.27 + 2.0) * 1.0; shore = -g.z * 0.80 + g.x * 0.46 - 53.0 + 16.0 * n; wetted = smoothstep(-6.5, -1.0, shore); shore += run; }
    else shore = length(vec2(g.x, (g.z + 14.0) * 1.04)) - 53.0;  // (a round deck)
    shore = clamp(shore, -40.0, 400.0);
  }
  float off_by = max(length(eye.xz - vec2(0.0, -20.0)) - 42.0, 0.0);                       // (seen from far off the floor reaches as far as from near by)
  bool wet_ = shore > 0.0, off_ = u_low < 0.0 && (abs(g.x) > bow(g.z) || g.z < -60.0 || g.z > 62.0 || k > 190.0 + off_by);
  // (the painted land begins a little below the horizon: from high up the floor goes on to there)
  float steep = u_low < 0.0 ? 0.0 : smoothstep(-0.045, -0.098, d.y / max(length(d.xz), 1e-4)) * smoothstep(10.0, 22.0, eye.y), begun = smoothstep(62.0, 150.0, k - off_by) * (1.0 - steep);
  // what of the world above shows here, in which direction, and what grows before it
  vec3 way = d; float shows = 1.0, grows = 1.0, rough_ = 1.0; c = vec3(0.0);
  if (!(off_ || k > 190.0 + off_by && !wet_ && steep <= 0.0)) {
    shows = grows = 0.0;
    vec4 g1 = grains(g.xz * 0.043, 0.043), g2 = grains(g.xz * vec2(0.29, 0.31) + 0.37, 0.29);
    float flood = wet_ ? 1.0 : smoothstep(0.0, 0.14, calm * 2.2 + mix(g1.b, 0.51, smoothstep(90.0, 300.0, k)) - 1.2), s = wavy(k);  // (in a calm part water rises over the floor, out of its puddles)
    vec2 uv = gl_FragCoord.xy / size.xy, slope;
    if (flood > 0.0) {                                                                      // (water: three sizes of waves that cross)
      float rough = wet_ ? u_deep.w : 0.25 + 0.5 * sound.x;
      slope = (grains(g.xz * 0.021 + vec2(eye.w * 0.0065, eye.w * 0.004), 0.021).rg + grains(g.zx * 0.067 + vec2(-eye.w * 0.012, eye.w * 0.009), 0.067).rg + 0.8 * grains(g.xz * 0.23 + vec2(eye.w * 0.031, -eye.w * 0.024), 0.23).rg - 1.4) * rough;
      vec2 bend = slope * vec2(0.05, 0.16) * smoothstep(0.0, 0.10, -d.y) * mix(1.0, 0.35, 1.0 - s);
      vec3 seen = vec3(0.0); for (int i = -2; i <= 2; i++) seen += textureLod(u_mirror, uv + bend + vec2(0.0, float(i) * 0.016 * rough), 1.0 + rough).rgb * (3.0 - abs(float(i))) / 9.0;
      vec3 n = normalize(vec3(-slope.x * 0.55, 1.0, -slope.y * 0.55)), away = reflect(d, n); float grazing = 0.03 + 0.97 * pow(1.0 - clamp(dot(-d, n), 0.0, 1.0), 4.0);
      vec2 tiny = grains(g.xz * 0.9 + vec2(-eye.w * 0.05, eye.w * 0.04), 0.9).rg - 0.5; vec3 n2 = normalize(vec3(-(slope.x * 0.9 + tiny.x * 1.3), 1.0, -(slope.y * 0.9 + tiny.y * 1.3)));
      float glint = pow(max(dot(reflect(d, n2), normalize(u_sun.xyz + vec3(0.0, 0.03, 0.0))), 0.0), 320.0);
      vec3 sky_ = dome() + above.rgb;
      c = u_deep.rgb * (sky_ * 1.6 + u_day.rgb * 0.10 + stagelight(g.x * 0.05) * 0.10 * exp(-k * 0.012)) * (1.0 + 2.2 * max(slope.y, 0.0)) + seen * mix(1.0, 0.92, s) * mix(grazing, 1.0, 0.35 + 0.35 * calm) * 1.15 + u_day.rgb * glint * 16.0 * smoothstep(-0.02, 0.02, u_sun.y);
      if (wet_ && water < 1.5) {
        float lace = grains(g.xz * 0.35 + slope * 0.1, 0.35).b, wave_ = fract(shore * 0.085 + eye.w * 0.05 + 0.5 * grains(g.xz * 0.008, 0.008).a), crest = smoothstep(0.86, 0.99, wave_) * smoothstep(34.0, 6.0, shore) * smoothstep(0.40, 0.62, grains(g.xz * 0.02, 0.02).a);
        foam = smoothstep(2.4, 0.0, shore) * smoothstep(0.36, 0.60, lace + 0.25 * smoothstep(1.0, 0.0, shore)) + crest * smoothstep(0.30, 0.55, lace);
        c = mix(c, vec3(0.75) * (sky_ * 2.0 + u_day.rgb * 0.35 + stagelight(g.x * 0.09) * 0.30 * exp(-k * 0.01)), clamp(foam, 0.0, 1.0) * 0.8);
        c = mix(seen * 0.6 + u_soil.rgb * 0.25 * sky_, c, smoothstep(0.0, 3.5, shore) * 0.75 + 0.25);
      }
      if (wet_ && water > 1.5) { float lip = smoothstep(0.9, 0.0, shore); c *= 1.0 - 0.85 * lip * (1.0 - calm); c += stagelight(g.x * 0.09) * 0.9 * (1.0 - calm) * exp(-pow((shore - 0.25) * 6.0, 2.0)); }
    }
    if (flood < 1.0) {
      vec3 over = c;
      // the ground, by its kind: how it lies, what it is like, where it is wet
      float near_ = exp(-k * 0.03), puddle, bump = 0.5, spark = 0.0; vec3 root = u_soil.rgb, lamps_ = vec3(0.0);
      slope = (g1.rg + 0.7 * near_ * g2.rg - 0.5 - 0.35 * near_) * 1.6;
      if (kind < 0.5) { float blades = grains(g.xz * vec2(1.9, 0.8), 1.9).a, worn = smoothstep(0.36, 0.60, g1.a + 0.25 * (g2.b - 0.5)); root *= 0.55 + 0.9 * g2.b; root = mix(root * mix(1.0, 1.5, show.z), vec3(0.062, 0.086, 0.017) * (0.45 + 1.1 * mix(0.5, blades, near_)) * (0.7 + 0.6 * g2.a), worn * 0.85); puddle = smoothstep(0.50, 0.60, g1.b + 0.10 * (g2.a - 0.5)); }
      else if (kind < 1.5) { float wind = g.x * 0.5 + g.z * 0.9 + 7.0 * g1.b, r_ = cos(wind * 7.0) * near_ * smoothstep(0.38, 0.55, g1.a); slope += vec2(0.30, 0.55) * r_; slope += (grains(g.xz * 1.3, 1.3).rg - 0.5) * 2.2 * near_; root *= 0.80 + 0.35 * g2.b; puddle = wetted; root *= 1.0 - 0.45 * wetted; }
      else if (kind < 2.5) { slope += (grains(g.xz * 0.8, 0.8).rg - 0.5) * 2.0 * near_; root *= 0.86 + 0.24 * g2.b; puddle = smoothstep(0.58, 0.66, g1.b) * 0.8; root = mix(root, vec3(0.08, 0.13, 0.17), puddle); spark = step(0.9965, hash(floor(g.xz * 26.0))) * near_ * smoothstep(0.0, 0.5, sin(hash(floor(g.xz * 26.0) + 3.0) * 60.0 + eye.x * 9.0 + eye.z * 7.0)); }
      else if (kind < 3.5) { vec2 cell = g.xz * 0.17, i_ = floor(cell), f_ = fract(cell) - 0.5; float w_ = 0.12 + 0.30 * hash(i_), r_ = length(f_ - 0.3 * (vec2(hash(i_ + 2.0), hash(i_ + 5.0)) - 0.5)) / w_; if (hash(i_ + 9.0) < 0.55 && r_ < 1.6) { float h_ = r_ < 1.0 ? 1.1 * r_ : -1.4 * exp(-(r_ - 1.0) * 6.0); slope += normalize(f_ + 1e-4) * h_ * 0.9; root *= r_ < 1.0 ? 0.80 : 1.12; } root *= 0.7 + 0.6 * g2.b; puddle = 0.0; slope += (grains(g.xz * 0.9, 0.9).rg - 0.5) * 1.8 * near_; }
      else if (kind > 4.5) {                                                                // a ship's deck: plates with seams and bolts, worn lanes, lines of light that run to the stage
        vec2 q = g.xz * vec2(0.25, 0.166), id = floor(q + vec2(0.0, 0.5 * mod(floor(q.x), 2.0))), f = fract(q + vec2(0.0, 0.5 * mod(floor(q.x), 2.0))); vec2 e = min(f, 1.0 - f) * vec2(4.0, 6.0), w = vec2(spread * 1.2 + 0.018), bolt = abs(e - 0.22); float seam = smoothstep(0.0, 1.0, min(e.x / w.x, e.y / w.y)), h = hash(id), sub_ = h > 0.55 ? smoothstep(0.0, 1.0, abs(f.y - 0.5) * 6.0 / w.y) : 1.0;
        root *= (0.72 + 0.5 * h) * mix(1.0, (0.35 + 0.65 * seam) * (0.6 + 0.4 * sub_) * (1.0 - 0.5 * smoothstep(0.05, 0.03, max(bolt.x, bolt.y))), near_ + 0.25) * (0.8 + 0.4 * g2.b);
        puddle = 0.42 + 0.35 * h * smoothstep(0.42, 0.60, g1.b) + 0.20 * show.y; slope *= 0.10 + 0.10 * h;
        float lane = min(abs(abs(g.x) - 13.0), abs(bow(g.z) - 3.0 - abs(g.x))), run = fract(g.z * 0.045 + beat.x * 0.25); // painted marks: a round landing field, lifts with striped edges, a striped rim, all of it worn
        float w_ = spread * 0.8 + 0.03, far_ = length(vec2(g.x, g.z - 24.0)), a_ = atan(g.x, g.z - 24.0), old = 0.55 + 0.45 * smoothstep(0.25, 0.55, g2.b), edge_ = bow(g.z) - abs(g.x), run2 = fract(g.z * 0.028 - beat.x * 0.125); vec2 lift = abs(vec2(abs(g.x) - 33.0, g.z + 6.0)) - vec2(8.5, 11.0); float box_ = max(lift.x, lift.y), slant = smoothstep(-w_, w_, abs(fract((g.x + g.z) * 0.42) - 0.5) * 2.4 - 0.6);
        float mark = max(smoothstep(0.35 + w_, 0.35, abs(far_ - 19.0)) * step(0.10, fract(a_ * 3.8197 + 0.05)), max(smoothstep(0.14 + w_, 0.14, abs(far_ - 17.8)), smoothstep(0.22 + w_, 0.22, abs(far_ - 8.0)) * step(0.25, fract(a_ * 1.2732 + 0.125))));
        mark = max(mark, max(smoothstep(0.7 + w_, 0.7, abs(box_ + 0.9)) * slant, smoothstep(1.0 + w_, 1.0, abs(edge_ - 1.2)) * slant)); vec2 tip_ = vec2(abs(g.x), mod(g.z, 7.0) - 3.5 + abs(g.x) * 0.8); mark = max(mark, smoothstep(0.55 + w_, 0.55, abs(tip_.y)) * step(tip_.x, 3.6) * step(45.0, g.z) * step(g.z, 60.0));
        root = mix(root, vec3(0.200, 0.205, 0.215), 0.75 * mark * old); root *= 1.0 - 0.5 * smoothstep(0.10 + w_, 0.04, abs(box_)); if (far_ < 17.6) root *= 0.72;
        lamps_ = shade(0.35) * rig.x * (smoothstep(0.10 + spread, 0.03, abs(far_ - 18.35)) * (0.35 + 0.5 * beat.y) + 0.10 * exp(-abs(far_ - 18.35) * 1.5) + smoothstep(0.09 + spread, 0.03, abs(box_ + 0.1)) * 0.35) + shade(0.1) * rig.x * mark * step(45.0, g.z) * pow(run2, 5.0) * 0.8;
        lamps_ += shade(abs(g.x) > 20.0 ? 0.8 : 0.1) * (smoothstep(0.10 + spread, 0.04, lane) * step(0.18, fract(g.z * 0.5)) * (0.25 + 1.7 * pow(run, 6.0)) + 0.05 * exp(-lane * 1.6)) * rig.x;
      }
      else { float plank = fract(g.x * 1.6), row_ = floor(g.x * 1.6), seam = smoothstep(0.0, 0.05, plank) * smoothstep(1.0, 0.95, plank), end_ = fract(g.z * 0.22 + hash(vec2(row_, 1.0))); root *= (0.65 + 0.7 * hash(vec2(row_, floor(g.z * 0.22 + hash(vec2(row_, 1.0)))))) * (0.75 + 0.5 * grains(vec2(g.x * 1.1, g.z * 0.05), 1.1).b) * mix(1.0, seam * smoothstep(0.0, 0.012, end_), near_); puddle = smoothstep(0.45, 0.62, g1.b) * 0.8 + 0.2; slope *= 0.25; }
      puddle = mix(puddle, 0.4 * u_soil.w, smoothstep(30.0, 60.0, k)) * u_soil.w * (1.0 - 0.8 * show.z);
      vec3 n = normalize(vec3(-slope.x, 1.6, -slope.y) * vec3(1.0 - 0.9 * puddle, 1.0, 1.0 - 0.9 * puddle)), toward = normalize(vec3(-g.x * 0.5, 9.0, -${STAGE}.0 - g.z));
      vec2 bend = slope * vec2(0.010, 0.03) * (1.15 - puddle) * smoothstep(0.0, 0.10, -d.y);
      vec3 seen = vec3(0.0); for (int i = -2; i <= 2; i++) seen += textureLod(u_mirror, uv + bend + vec2(0.0, float(i) * mix(0.030, 0.006, puddle)), mix(3.6, 0.6, puddle)).rgb * (3.0 - abs(float(i))) / 9.0;  // (rough ground stretches what it mirrors)
      float grazing = mix(0.10, 1.0, pow(1.0 - clamp(-d.y, 0.0, 1.0), 4.0)), front = exp(-max(g.z + ${STAGE - 4}.0, 0.0) * 0.045) * smoothstep(-${STAGE + 14}.0, -${STAGE - 2}.0, g.z) * exp(-g.x * g.x * 0.0006), lies = clamp(dot(n, toward) * 1.5, 0.0, 1.6);
      vec3 sky_ = dome() * 1.3 + above.rgb * 2.0;
      vec3 sunlit = u_day.rgb * (1.0 + 1.8 * show.z) * clamp(dot(n, normalize(vec3(u_sun.x, max(u_sun.y, 0.03) + 0.05, u_sun.z))) * 1.3, 0.0, 1.0) * smoothstep(0.0, 0.05, u_sun.y);
      float pale_ = smoothstep(0.08, 0.30, u_soil.g); vec3 wash_ = stagelight(g.x * 0.09); wash_ = mix(wash_, vec3(dot(wash_, vec3(0.3, 0.55, 0.15))) * vec3(1.05, 1.0, 0.92), 0.38 * pale_);
      vec3 lit = wash_ * front * lies * mix(0.27, 0.13, pale_) + pooled(g, n) * mix(2.2, 0.60, pale_) + sky_ * (0.6 + 0.4 * n.y) + sunlit;
      c = root * (1.0 - 0.45 * puddle) * lit + seen * grazing * mix(0.5 * (0.4 + u_soil.w) * (1.0 - 0.85 * show.z), mix(1.6, 0.95, pale_), puddle) + spark * (stagelight(g.x * 0.09) + sky_ * 6.0 + u_day.rgb) * 1.5 + lamps_;
      if (begun <= 0.0 || u_low < 0.0) c = mix(c, air(atan(d.x, -d.z), 0.08) + above.rgb * 0.7 + a.rgb * 0.006 * rig.x, 1.0 - exp(-(u_low < 0.0 ? k : min(k, 62.0 + off_by)) * 0.0035));
      c = mix(c, over, flood);
    }
    if (wet_) { way = vec3(d.x, 0.004, d.z); shows = smoothstep(250.0, 1500.0, k) * 0.85; grows = k > 66.0 && water < 1.5 ? 1.0 : 0.0; }  // (the palms on the beach stand before the water)
    else if (u_low > -0.01 && k > 62.0) {  // (seen steeply the land goes on in the tone of its foot)
      way = mix(d, normalize(vec3(d.x, -0.09 * length(d.xz), d.z)), steep); foot = 6.0 * steep;
      shows = mix(begun, 0.9 * smoothstep(50.0, 220.0, k - off_by), steep); grows = max(begun, steep); rough_ = mix(1.0, 0.72 + 0.56 * g2.b, steep);
    }
  }
  if (shows > 0.0) c = mix(c, world(way) * rough_, shows);
  foot = 0.0;
  if (grows > 0.0) c = mix(c, grown(c, d, eye.xyz), grows);
  if (come < 1.0 || crest > 0.0) c = mix(before, max(c, 0.0) + shade(tint) * crest * (0.16 + 0.10 * beat.y) * (1.0 - 0.5 * show.z), come);
  o = vec4(max(c, 0.0), 1.0);
}`;
  // what floats in the air near you: fireflies, snow, dust in the light
  const MOTE = `${HEAD}
uniform vec4 u_mote;            // its kind (1 fireflies, 2 snow, 3 dust), how many of them show, the wind
uniform vec4 u_day;
out vec3 v_light;
float own(float k) { return fract(sin(float(gl_VertexID) * 12.9898 + k * 78.233) * 43758.5453); }
void main() {
  vec3 r = vec3(own(1.0), own(2.0), own(3.0)); float s = own(4.0), t = eye.w; vec3 box = u_mote.x > 1.5 ? vec3(36.0, 18.0, 36.0) : vec3(70.0, 9.0, 60.0), wind = u_mote.x < 1.5 ? vec3(0.0) : u_mote.x < 2.5 ? vec3(0.8 * u_mote.z, -1.1 - 0.7 * s, 0.35) : vec3(0.9 * u_mote.z, 0.05, 0.3);
  vec3 mid = eye.xyz + ahead.xyz * box.z * 0.42, at = r * box + wind * t + vec3(sin(t * (0.5 + s) + s * 40.0), 0.6 * sin(t * (0.7 + 0.6 * s) + s * 70.0), cos(t * (0.4 + s) + s * 20.0)) * (u_mote.x < 1.5 ? 1.6 : 0.5);
  at.xz = mod(at.xz - mid.xz, box.xz) + mid.xz - 0.5 * box.xz; at.y = mod(at.y, box.y) + 0.3;
  vec4 P = view * vec4(at, 1.0); float far = max(P.w, 0.1), metres = u_mote.x < 1.5 ? 0.07 : u_mote.x < 2.5 ? 0.035 + 0.03 * s : 0.022, px = metres * size.y / (up.w * far), least = 1.4 * ahead.w, much = min(px * px / (least * least), 1.0) * smoothstep(0.6, 3.0, far) * smoothstep(box.z, box.z * 0.6, far);
  vec3 wash = mix(a.rgb, b.rgb, s) * (0.65 + 0.2 * beat.y + 0.4 * sound.x) * rig.x + hot.rgb * rig.y * 0.4 + above.rgb * 3.0;
  v_light = (u_mote.x < 1.5 ? mix(vec3(0.75, 1.0, 0.25), mix(b.rgb, lead.rgb, 0.5) * 1.6, 0.6) * 2.2 * pow(max(sin(t * (0.5 + 0.9 * s) + s * 90.0), 0.0), 6.0) : u_mote.x < 2.5 ? (wash * 0.5 + u_day.rgb * 0.5 + 0.05) : (wash * 0.35 + u_day.rgb * 0.9) * (0.5 + 0.5 * sin(t * (1.0 + 2.0 * s) + s * 50.0))) * much * u_mote.y;
  gl_PointSize = clamp(px, least, 9.0 * ahead.w) * 1.8; gl_Position = P;
}`;
  const MOTE_LIGHT = `#version 300 es
precision highp float;
in vec3 v_light;
out vec4 o;
void main() { vec2 p = gl_PointCoord * 2.0 - 1.0; float r = dot(p, p); o = vec4(v_light * smoothstep(1.0, 0.0, r), 0.0); }`;
  return { heaven: [FULL, HEAVEN], sky: [FULL, SKY], mote: [MOTE, MOTE_LIGHT] };
};

// ---- what grows where. A garden is a list of blades, long ones (many pieces) and small ones (few)
const garden = (chance) => {
  const long_ = [], small = [], between = (a, b) => a + (b - a) * chance(), one = (v) => { const l = Math.hypot(...v) || 1; return v.map((x) => x / l); };
  const blade = (list, at, wide, way, droop, skin, kind, out = [0, 1, 0], open = 1) => list.push(at[0], at[1], at[2], wide, way[0], way[1], way[2], droop, skin[0], skin[1], skin[2], kind + 0.25, out[0], out[1], out[2], open);
  const tint = (c, by) => { const k = 1 + by * (chance() * 2 - 1); return c.map((v) => v * k * (1 + 0.5 * by * (chance() * 2 - 1))); };
  const end = (at, way, droop, k = 1) => { const l = Math.hypot(...way); return [at[0] + way[0] * k, at[1] + way[1] * k - droop * l * k * k, at[2] + way[2] * k]; };
  const tuft = (at, r, n, size, skin, { flat = 0.8, dark = 0.22, shade = 1 } = {}) => {  // sprays of leaves around a middle, dark below and inside
    for (let i = 0; i < n; i++) {
      const a = chance() * TAU, y = chance() * 1.75 - 0.75, w = Math.sqrt(Math.max(1 - Math.min(y * y, 1), 0)), n_ = one([Math.cos(a) * w, y, Math.sin(a) * w]), d = r * (0.55 + 0.45 * Math.sqrt(chance()));
      const way = one([between(-1, 1), between(-0.5, 1), between(-1, 1)]).map((v) => v * size * between(1.4, 2.4)), p = [at[0] + n_[0] * d, at[1] + n_[1] * d * flat, at[2] + n_[2] * d].map((v, k) => v - way[k] / 2);
      blade(small, p, size * between(0.7, 1.2), way, 0, tint(skin, 0.14), LEAVES, n_, shade * mix(dark, 1, clamp(0.45 + 0.5 * n_[1] + 0.9 * (d / r - 0.75))));
    }
  };
  const palm = (x, z, h, lean, skin = [0.085, 0.125, 0.030]) => {
    const root = [x, -0.3, z], way = [lean, h * 1.12, between(-0.12, 0.12) * h], top = end(root, way, 0.10);
    blade(long_, root, 0.27 + 0.006 * h, way, 0.10, tint([0.20, 0.15, 0.105], 0.2), ROUNDED, [0, 0, 1], 0.8);
    const n = 20 + Math.floor(chance() * 7);
    for (let i = 0; i < n; i++) {
      const a = (i * 2.399 + chance() * 0.5), up = mix(1.25, -0.55, i / n) + between(-0.12, 0.12), l = between(0.30, 0.37) * Math.min(h, 15 + 0.25 * h) * (i / n > 0.85 ? 0.8 : 1), c = Math.cos(up);
      blade(long_, top, 0.17 * l, [Math.cos(a) * c * l, Math.sin(up) * l, Math.sin(a) * c * l], mix(0.22, 0.42, chance()) + 0.18 * Math.max(up, 0), i / n > 0.88 ? tint([0.16, 0.12, 0.05], 0.3) : tint(skin, 0.3), FEATHER, [Math.cos(a) * 0.4, 0.7, Math.sin(a) * 0.4], mix(1, 0.45, i / n));
    }
    if (chance() < 0.7) tuft([top[0], top[1] - 0.35, top[2]], 0.45, 9, 0.35, [0.10, 0.075, 0.03]);
  };
  const fir = (x, z, h, snow = 0) => {
    const lean = between(-0.012, 0.012) * h, skin = tint([0.024, 0.050, 0.026], 0.25), rows_ = Math.round(13 + h * 1.05), wide = between(0.155, 0.225) * h, bare = between(0.03, 0.12), full = between(0.75, 1);
    blade(long_, [x, -0.3, z], 0.014 * h, [lean, h * 0.93, 0], 0, [0.075, 0.055, 0.042], ROUNDED, [0, 0, 1], 0.45);
    for (let r = 0; r < rows_; r++) {
      const k = 1 - (1 - r / rows_) ** 1.25, y = h * mix(bare, 0.985, k), l_ = Math.max(wide * (1 - k) ** full, 0.026 * h), n = k > 0.85 ? 5 : 7;
      for (let i = 0; i < n; i++) {
        const a = r * 2.4 + (i / n) * TAU + between(-0.35, 0.35), l = l_ * between(0.68, 1.16), from = [x + lean * k, y + between(-0.012, 0.012) * h, z], way = [Math.cos(a) * l, l * (mix(-0.10, 0.80, k ** 3) + between(-0.10, 0.08)), Math.sin(a) * l], out = [Math.cos(a) * 0.8, 0.45, Math.sin(a) * 0.8], open = mix(0.55, 1, k), list = l > 1.6 ? long_ : small;
        blade(list, from, 0.27 * l + 0.10, way, 0.20, tint(skin, 0.16), NEEDLES, out, open);
        if (chance() < snow) blade(list, [from[0], from[1] + 0.10 + 0.02 * l, from[2]], 0.20 * l + 0.10, way.map((v) => v * 0.97), 0.19, [0.70, 0.77, 0.86], FROST, out, open);
      }
    }
    blade(small, [x + lean * 0.86, h * 0.88, z], 0.007 * h, [lean * 0.14, h * 0.15, 0], 0, skin, WHOLE, [0, 1, 0], 1);
  };
  const tree = (x, z, h, r, skin, { leaves = 700, size = 0.8, vines = 0, bare = 0.42 } = {}) => {
    const lean = [between(-0.08, 0.08) * h, h * 0.74, between(-0.06, 0.06) * h], bark = tint([0.085, 0.066, 0.050], 0.25), own = tint(skin, 0.22), round_ = between(0.75, 1.15);
    blade(long_, [x, -0.4, z], 0.020 * h, lean, between(-0.02, 0.02), bark, ROUNDED, [0, 0, 1], 0.6);
    const clumps = 10 + Math.floor(chance() * 6), turn = chance() * TAU;
    for (let i = 0; i < clumps; i++) {
      const far = Math.sqrt((i + 0.3) / clumps), a = turn + i * 2.4 + between(-0.4, 0.4), d = r * far * between(0.62, 0.92), big = r * between(0.27, 0.44), high = h * (0.60 + 0.34 * round_ * (1 - far * far)) + between(-0.05, 0.05) * h;
      const from = [x + lean[0] * bare, h * 0.74 * between(bare, 0.85), z + lean[2] * bare], at = [x + lean[0] + Math.cos(a) * d, high, z + lean[2] + Math.sin(a) * d];
      blade(long_, from, 0.007 * h, at.map((v, k) => v - from[k]), -0.08, bark, ROUNDED, [0, 0, 1], 0.4);
      tuft(at, big, Math.round((leaves / clumps) * (big / (0.36 * r)) ** 2), size, own, { flat: 0.72, shade: mix(0.55, 1, clamp((high / h - 0.55) / 0.35)) });
      for (let v = 0; v < vines; v++) { const b = chance() * TAU, w = r * between(0.1, 0.4), long = between(0.25, 0.62) * h; blade(long_, [at[0] + Math.cos(b) * w, at[1], at[2] + Math.sin(b) * w], 0.045, [between(-0.6, 0.6), -long, between(-0.6, 0.6)], 0, [0.05, 0.075, 0.025], ROUNDED, [0, 0, 1], 0.7); for (let l = 0; l < 5; l++) blade(small, [at[0] + Math.cos(b) * w, at[1] - long * chance(), at[2] + Math.sin(b) * w], 0.4, [between(-0.4, 0.4), -0.9, between(-0.4, 0.4)], 0, tint(skin, 0.3), LEAVES, [0, 0.4, 0.6], 0.7); }
    }
  };
  const pine = (x, z, h, snow = 0) => {
    const skin = tint([0.022, 0.046, 0.025], 0.3), wide = between(0.15, 0.22) * h, rows_ = 15;
    blade(small, [x, 0, z], 0.013 * h, [0, h, 0], 0, [0.06, 0.045, 0.035], WHOLE, [0, 0, 1], 0.5);
    for (let r = 0; r < rows_; r++) for (let i = 0; i < 4; i++) {
      const k = r / rows_, a = r * 2.4 + i * 1.57 + between(-0.3, 0.3), l = Math.max(wide * (1 - k) ** 0.85, 0.04 * h) * between(0.7, 1.15), way = [Math.cos(a) * l, l * mix(-0.25, 0.5, k ** 3), Math.sin(a) * l], from = [x, h * mix(0.06, 0.97, k), z];
      blade(small, from, 0.45 * l, way, 0, tint(skin, 0.2), NEEDLES, [Math.cos(a) * 0.8, 0.45, Math.sin(a) * 0.8], mix(0.5, 1, k));
      if (chance() < snow) blade(small, [x, from[1] + 0.04 * h * (1 - k) + 0.1, z], 0.33 * l, way, 0, [0.70, 0.77, 0.86], FROST, [Math.cos(a), 0.5, Math.sin(a)], 0.9);
    }
  };
  const oak = (x, z, h, skin) => {
    const own = tint(skin, 0.28), r = h * between(0.30, 0.42);
    blade(small, [x, 0, z], 0.03 * h, [0, 0.6 * h, 0], 0, [0.07, 0.055, 0.042], WHOLE, [0, 0, 1], 0.5);
    for (let i = 0; i < 4; i++) { const a = i * 2.4 + chance(), d = i ? 0.5 * r : 0; tuft([x + Math.cos(a) * d, h * (i ? between(0.42, 0.66) : 0.74), z + Math.sin(a) * d], r * between(0.5, 0.7), 16, 1.7, own, { shade: i ? 0.8 : 1 }); }
  };
  const fern = (x, z, size, skin = [0.050, 0.095, 0.022]) => { for (let i = 0; i < 11; i++) { const a = i * 2.4, l = size * between(0.8, 1.2), up = between(0.5, 1.15); blade(long_, [x, 0, z], 0.20 * l, [Math.cos(a) * Math.cos(up) * l, Math.sin(up) * l, Math.sin(a) * Math.cos(up) * l], 0.42, tint(skin, 0.35), FEATHER, [0, 0.8, 0.3], 0.75); } };
  const grass = (x, z, size, skin, n = 14) => { for (let i = 0; i < n; i++) blade(small, [x + between(-0.6, 0.6) * size, -0.1, z + between(-0.6, 0.6) * size], 0.035 * size, [between(-0.5, 0.5) * size, size * between(0.6, 1.2), between(-0.5, 0.5) * size], 0.25, tint(skin, 0.3), WHOLE, [0, 0.7, 0.5], 0.8); };
  const cactus = (x, z, h) => {
    const skin = tint([0.075, 0.115, 0.055], 0.2), column = (at, r, way) => { for (const k of [-1, 0, 1]) blade(long_, [at[0] + k * r * 0.45, at[1], at[2] + (k ? 0 : 0.1)], r * (k ? 0.55 : 0.75), way, 0, skin.map((v) => v * (k ? 0.82 : 1.1)), ROUNDED, [k * 0.5, 0, 1], 0.9); };
    column([x, -0.2, z], 0.42, [0, h, 0]);
    for (let i = 0, n = Math.floor(chance() * 3.6); i < n; i++) { const s = i % 2 ? 1 : -1, y = h * between(0.35, 0.6), out = between(0.9, 1.4); blade(long_, [x, y, z], 0.30, [s * out, 0.35, 0], 0.1, skin, ROUNDED, [0, 0, 1], 0.8); column([x + s * out, y + 0.05, z], 0.30, [0, h * between(0.22, 0.42), 0]); }
  };
  const crystal = (x, z, h) => { const tone = chance(); for (let i = 0, n = 5 + Math.floor(chance() * 6); i < n; i++) { const a = chance() * TAU, w = (i ? between(0.10, 0.42) : 0.03) * h, l = h * (i ? between(0.25, 0.7) : 1); blade(long_, [x + Math.cos(a) * w, -0.15, z + Math.sin(a) * w], between(0.09, 0.14) * l, [Math.cos(a) * l * between(0.1, 0.5), l, Math.sin(a) * l * 0.25], 0, [clamp(tone + between(-0.12, 0.12)), 0, 0], CRYSTAL); } };
  const lamp = (x, z, h, skin) => { blade(long_, [x, 0, z], 0.05, [0, h, 0], 0, [0.06, 0.045, 0.035], ROUNDED, [0, 0, 1], 0.9); blade(small, [x, h, z], 0.16, [0, 0.65, 0], 0, skin, GLOWING); };
  // places around the crowd, never among it or before the stage: `n` of them between two distances from the ring's middle
  const around = function* (n, near, far, plant, { from = -1.55, to = 1.55, gap = 0 } = {}) { for (let i = 0; i < n; i++) { if (i % 5 === 4) yield; const a = mix(from, to, (i + chance()) / n); if (Math.abs(a) < gap) continue; const d = mix(near, far, chance()) + (Math.abs(a) < 0.62 ? 6 : 0); plant(Math.sin(a) * d, RING_AT - Math.cos(a) * d, a, d); } };
  return { long_, small, between, palm, fir, pine, oak, tree, tuft, fern, grass, cactus, crystal, lamp, around, chance };
};

// ---- the places. mist: thickness at the ground, height it thins over, sight. Sun or moon: direction (radians right of
// the stage) and height (degrees) at the song's start and end. air: scattering per colour, brightness, haze
const SAND = 1, SNOW = 2, DUST = 3, DECK = 4, HULL = 5;
export const PLACES = {
  meadow: { land: "meadow", carved: [16, 260, 0.10], mist: [0.0011, 26, 9000], air: 0.35, sun: { way: 0.62, from: 15, to: 21, moon: true, light: [0.13, 0.155, 0.20], size: 0.020 }, sky: [1, 1, 1, 1.5, 1.2], stars: 1, aurora: 0.75, clouds: 0.30, soil: [0.040, 0.047, 0.030, 1], mote: [1, 0.55, 0.3],
    grow: function* (g, much) { yield* g.around(Math.round(230 * much), 150, 380, (x, z) => g.oak(x, z, g.between(11, 21), [0.050, 0.074, 0.022])); yield; yield* g.around(Math.round(46 * much), 66, 112, (x, z) => g.tree(x, z, g.between(15, 27), g.between(6, 10), [0.052, 0.078, 0.022], { leaves: Math.round(760 * much), size: 0.8 }), { gap: 0.10 }); yield; yield* g.around(Math.round(60 * much), 62, 80, (x, z) => g.tuft([x, 0.7, z], g.between(1.2, 2.4), 36, 0.6, [0.050, 0.070, 0.022])); } },
  mountains: { land: "alps", carved: [95, 230, 0.22], mist: [0.00022, 170, 26000], air: 0.08, sun: { way: 0.52, from: 2.4, to: -9.0, light: [1.0, 0.94, 0.86], size: 0.011 }, sky: [1, 1, 1, 7.5, 1.4], stars: 1, aurora: 0.85, clouds: 0.50, soil: [0.045, 0.052, 0.030, 0.8], mote: [3, 0.5, 0.5],
    grow: function* (g, much) { yield* g.around(Math.round(300 * much), 150, 400, (x, z) => g.pine(x, z, g.between(12, 27))); yield; yield* g.around(Math.round(44 * much), 60, 104, (x, z) => g.fir(x, z, g.between(20, 42)), { gap: 0.40 }); yield; yield* g.around(Math.round(30 * much), 62, 80, (x, z) => g.fir(x, z, g.between(7, 16)), { gap: 0.36 }); } },
  jungle: { land: "jungle", mist: [0.0034, 60, 7000], air: 0.75, sun: { way: -0.58, from: 13, to: 22, moon: true, light: [0.19, 0.23, 0.24], size: 0.030 }, sky: [0.8, 1.05, 0.95, 2.4, 1.8], stars: 0.9, aurora: 0.65, clouds: 0.34, soil: [0.032, 0.040, 0.020, 1], mote: [1, 1, 0.2],
    grow: function* (g, much) {
      yield* g.around(Math.round(210 * much), 130, 330, (x, z) => g.oak(x, z, g.between(14, 30), [0.040, 0.076, 0.020])); yield;
      yield* g.around(Math.round(26 * much), 72, 108, (x, z) => g.tree(x, z, g.between(28, 47), g.between(9, 15), [0.040, 0.078, 0.020], { leaves: Math.round(1200 * much), size: 1.1, vines: 1, bare: 0.55 }), { gap: 0.12 }); yield;
      yield* g.around(Math.round(30 * much), 62, 92, (x, z) => g.palm(x, z, g.between(14, 29), g.between(-4, 4), [0.050, 0.105, 0.028]), { gap: 0.3 }); yield;
      yield* g.around(Math.round(90 * much), 60, 82, (x, z) => g.fern(x, z, g.between(2, 4.6))); yield;
      yield* g.around(Math.round(70 * much), 61, 84, (x, z) => g.tuft([x, 1.2, z], g.between(1.6, 3.6), 50, 0.8, [0.036, 0.074, 0.018])); yield;
      yield* g.around(Math.round(40 * much), 58, 66, (x, z) => { for (let i = 0; i < 4; i++) g.lamp(x + g.between(-1, 1), z + g.between(-1, 1), g.between(0.15, 0.7), [0.10, 0.85, 0.62]); });
    } },
  beach: { land: "isles", carved: [26, 90, 0.5], mist: [0.00016, 160, 24000], air: 0.12, sun: { way: 0.52, from: 3.2, to: -9.5, light: [1.0, 0.92, 0.82], size: 0.012 }, sky: [1.0, 0.92, 0.95, 7.0, 2.6], stars: 1, aurora: 0.60, clouds: 0.48, water: 1, soil: [0.27, 0.20, 0.135, 0.55], deep: [0.010, 0.055, 0.065, 0.55], ground: SAND, mote: [0, 0, 0],
    grow: function* (g, much) {
      yield* g.around(Math.round(26 * much), 58, 100, (x, z) => g.palm(x, z, g.between(14, 31), g.between(1, 9)), { from: -1.6, to: -0.46 }); yield;
      yield* g.around(7, 60, 74, (x, z) => g.palm(x, z, g.between(14, 25), g.between(-8, -2)), { from: 0.92, to: 1.65 }); yield;
      yield* g.around(Math.round(40 * much), 60, 96, (x, z) => g.fern(x, z, g.between(1.6, 3.4), [0.07, 0.11, 0.035]), { from: -1.6, to: -0.60 });
      yield* g.around(Math.round(46 * much), 64, 100, (x, z) => g.tuft([x, 0.8, z], g.between(1.2, 2.6), 40, 0.7, [0.055, 0.090, 0.028]), { from: -1.6, to: -0.62 }); yield;
      yield* g.around(12, 57, 61, (x, z) => g.lamp(x, z, g.between(1.9, 2.4), [1.0, 0.42, 0.10]), { from: -1.5, to: -0.56 });
    } },
  ocean: { land: "isles", carved: [26, 90, 0.5], mist: [0.00032, 200, 22000], air: 0.18, sun: { way: -0.55, from: 9, to: 17, moon: true, light: [0.18, 0.21, 0.26], size: 0.028 }, sky: [0.9, 1, 1.05, 2.0, 1.3], stars: 1, aurora: 0.95, clouds: 0.46, water: 2, soil: [0.115, 0.080, 0.055, 0.85], deep: [0.006, 0.030, 0.048, 1.0], ground: DECK, mote: [0, 0, 0] },
  desert: { land: "desert", carved: [20, 120, 0.8], mist: [0.00007, 150, 38000], air: 0.06, sun: { way: -0.66, from: 2.2, to: -10, light: [1.0, 0.90, 0.78], size: 0.011 }, sky: [1.0, 0.95, 0.9, 7.0, 2.4], stars: 1.25, aurora: 0.55, clouds: 0.30, soil: [0.27, 0.165, 0.090, 0.06], ground: SAND, mote: [3, 0.8, 1.4],
    grow: function* (g, much) { yield* g.around(Math.round(26 * much), 58, 104, (x, z) => g.cactus(x, z, g.between(5, 15)), { gap: 0.40 }); yield; yield* g.around(Math.round(120 * much), 56, 92, (x, z) => g.grass(x, z, g.between(0.7, 1.7), [0.22, 0.17, 0.075], 18)); yield; yield* g.around(Math.round(40 * much), 58, 90, (x, z) => g.tuft([x, 0.5, z], g.between(0.7, 1.4), 26, 0.45, [0.13, 0.125, 0.065])); } },
  winter: { land: "winter", carved: [95, 240, 0.22], mist: [0.00070, 140, 24000], air: 0.35, sun: { way: 0.66, from: 11, to: 19, moon: true, light: [0.21, 0.25, 0.32], size: 0.021 }, sky: [1, 1, 1.05, 2.0, 1.0], stars: 1.15, aurora: 1.35, clouds: 0.20, soil: [0.34, 0.385, 0.45, 0.4], ground: SNOW, mote: [2, 1, 0.7],
    grow: function* (g, much) { yield* g.around(Math.round(280 * much), 150, 400, (x, z) => g.pine(x, z, g.between(12, 26), 0.75)); yield; yield* g.around(Math.round(52 * much), 58, 106, (x, z) => g.fir(x, z, g.between(18, 40), 0.62), { gap: 0.40 }); yield; yield* g.around(Math.round(34 * much), 57, 76, (x, z) => g.fir(x, z, g.between(6, 15), 0.75), { gap: 0.36 }); } },
  moon: { land: "moon", things: "moon", mist: [0, 100, 1e7], air: 0, sun: { way: -0.95, from: 21, to: 27, light: [0.72, 0.70, 0.68], size: 0.008 }, sky: [1, 1, 1, 0, 0], stars: 2.4, aurora: 0.30, clouds: 0, nebula: 0.40, orb: { way: 0.60, high: 23, size: 0.23, skin: [0.62, 0.42, 0.30], ring: 1 }, soil: [0.100, 0.098, 0.100, 0.25], ground: DUST, mote: [0, 0, 0],
    grow: function* (g, much) { yield* g.around(Math.round(64 * much), 57, 84, (x, z) => g.crystal(x, z, g.between(0.7, 2.9)), { gap: 0.30 }); } },
  space: { land: "none", things: "ship", low: -0.55, mist: [0, 100, 1e7], air: 0, sun: { way: 0.98, from: 16, to: 22, light: [0.60, 0.62, 0.70], size: 0.007 }, sky: [1, 1, 1, 0, 0], stars: 2.8, aurora: 0, clouds: 0, nebula: 0.75, orb: { way: 0.30, high: 7, size: 0.30, skin: [0.16, 0.26, 0.42], ring: 0 }, from: { x: 1.5, y: [30, 0.6], z: [46, 0.4], up: 19 }, soil: [0.075, 0.078, 0.088, 0.9], ground: HULL, mote: [0, 0, 0] },
};
// where a song is danced to when nobody chose a place, by the kind of show it wants
export const SUITS = {
  hard: ["desert", "space", "winter", "moon", "meadow", "mountains"], rave: ["mountains", "beach", "space", "winter", "meadow", "moon"], techno: ["ocean", "space", "moon", "desert", "meadow", "winter"], psy: ["jungle", "moon", "desert", "space", "mountains", "jungle"],
  dance: ["beach", "mountains", "jungle", "ocean", "meadow"], bass: ["jungle", "space", "winter", "moon", "desert", "ocean"], rock: ["meadow", "desert", "mountains", "winter", "ocean"], calm: ["mountains", "winter", "ocean", "beach", "jungle"],
};

export const dressed = (HEAD, SOUND, POOLED, STAGE) => { const { heaven, sky, mote } = live(HEAD, SOUND, POOLED, STAGE); return { heaven, sky, mote, grain: [FULL, GRAIN], slope: [FULL, SLOPE], vista: [FULL, VISTA], plant: [PLANT, PLANT_LIGHT], halve: [FULL, HALVE], fall: [FULL, FALL] }; };

// a place's garden, for a worker to grow beside the picture (beside.js)
export const HOME = import.meta.url;
export const grown = (name, much) => { const g = garden(Math.random); for (const _ of PLACES[name].grow(g, much)); return [new Float32Array(g.long_), new Float32Array(g.small)]; };
const GROWN = { HOME, grown }, WAIT = Infinity, FINE = 16, MANY = [2000, 8000];  // (how much smaller the tiny picture is, how many long and small blades a step plants)
const UNITS = { u_land_: 16, u_fall: 17, u_heaven: 18, u_far: 19, u_farlit: 20, u_near: 21, u_nearlit: 22, u_grain: 23, u_one: 24, u_two: 25, u_three: 26, u_farlie: 27, u_nearlie: 28, u_before: 30 };
export const landing = (id) => [FULL, LAND(id)];
// the scenery: it makes the places' pictures and hands them to the shaders. program: the festival's own
export const scenery = (kit, program, SHADERS, beside) => {
  const { gl } = kit, D = Object.fromEntries(Object.entries(SHADERS).map(([name, code]) => { const d = program(...code); for (const [u, unit] of Object.entries(UNITS)) if (d.at[u]) gl.uniform1i(d.at[u], unit); return [name, d]; }));
  const WIDE = kit.canvas.clientWidth * Math.min(Math.max(globalThis.devicePixelRatio || 1, 1.4), 2) > 1500 ? 4096 : 2048, MOST = gl.getParameter(gl.MAX_TEXTURE_SIZE);
  let light = false;
  const lands = {}, landed = (id) => (lands[id] ??= (() => { const code = landing(id); if (!kit.begin(...code)) return null; return program(...code); })() || undefined);  // (each land's program is built when it is needed, beside the picture)
  // (round: beyond its left and right end, seen only aslant in a very wide window, a picture goes on mirrored)
  const sheet = (unit, w, h, { wide = false, mips = false, depth = false, repeat = false, round = false, full: exact = false } = {}) => {
    const s = { unit, w, h, texture: gl.createTexture(), buffer: gl.createFramebuffer(), depth: null };
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, s.texture);
    gl.texStorage2D(gl.TEXTURE_2D, mips ? Math.floor(Math.log2(Math.max(w, h))) + 1 : 1, exact ? gl.RGBA32F : wide && kit.wide() ? gl.RGBA16F : gl.RGBA8, w, h);
    for (const [key, value] of exact ? [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST]] : [[gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, repeat ? gl.REPEAT : round ? gl.MIRRORED_REPEAT : gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, s.texture, 0);
    if (depth) { s.depth = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, s.depth); gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, s.depth); }
    return s;
  };
  // three pictures at once: the colours, the light that reaches them, the way they face
  const onto = (all) => { gl.bindFramebuffer(gl.FRAMEBUFFER, all[0].buffer); all.forEach((s, i) => i && gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + i, gl.TEXTURE_2D, s.texture, 0)); gl.drawBuffers(all.map((_, i) => gl.COLOR_ATTACHMENT0 + i)); };
  const wipe = (all) => all.forEach((_, i) => gl.clearBufferfv(gl.COLOR, i, [0, 0, 0, 0]));
  const away = (s) => { if (!s) return; gl.deleteTexture(s.texture); gl.deleteFramebuffer(s.buffer); if (s.depth) gl.deleteRenderbuffer(s.depth); };
  const bind = (s, t = s.texture) => { gl.activeTexture(gl.TEXTURE0 + s.unit); gl.bindTexture(gl.TEXTURE_2D, t); };
  const full = () => { gl.bindVertexArray(null); gl.drawArrays(gl.TRIANGLES, 0, 3); };
  const fall = sheet(17, 256, 96, { wide: true, mips: true }), heaven = sheet(18, 1024, 320, { wide: true, round: true }), grain = sheet(23, 512, 512, { mips: true, repeat: true });
  let far = null, near = null, before = null;  // (each three pictures. The last: what was seen of the place before)
  gl.disable(gl.BLEND);
  gl.bindFramebuffer(gl.FRAMEBUFFER, grain.buffer); gl.viewport(0, 0, 512, 512); gl.useProgram(D.grain.p); full(); bind(grain); gl.generateMipmap(gl.TEXTURE_2D);
  const grids = {}, corners = (n) => (grids[n] ??= (() => { const list = []; for (let i = 0; i < n; i++) { const a = i / n, b = (i + 1) / n; list.push(a, -1, b, -1, b, 1, a, -1, b, 1, a, 1); } const buffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(list), gl.STATIC_DRAW); return { buffer, n: 6 * n }; })());
  const planted = (list, pieces) => {
    const vao = gl.createVertexArray(), buffer = gl.createBuffer(), shape = corners(pieces), p = D.plant.p;
    gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, shape.buffer); const at = gl.getAttribLocation(p, "a_corner"); gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, list, gl.STATIC_DRAW);
    const from = (first) => { gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); ["a_root", "a_way", "a_skin", "a_out"].forEach((name, k) => { const loc = gl.getAttribLocation(p, name); if (loc < 0) return; gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 4, gl.FLOAT, false, 64, 64 * first + 16 * k); gl.vertexAttribDivisor(loc, 1); }); };
    from(0); gl.bindVertexArray(null);
    return { vao, buffer, from, n: shape.n, count: list.length / 16 };
  };
  // makes a place's pictures: one step per call, none longer than a few ms. The ones you see stay as they are. A step tells
  // about how many ms a middling graphics card takes for it, or that there is something to WAIT for
  function* make(place, much, made) {
    const { mist, sun, land } = place, id = LANDS[land], ways = [sun.way, noon(sun.way)].flatMap((a) => [Math.sin(a), -Math.cos(a)]);
    const { brief } = made, [far, near] = (made.both = [[], []]), empty = land === "none", across = empty ? 4 : Math.min(light ? 2048 : WIDE, MOST), tall = across / 4;
    for (const [all, units] of [[far, [19, 20, 27]], [near, [21, 22, 28]]]) for (const unit of units) {
      all.push(sheet(unit, across, tall, { mips: true, round: true })); gl.viewport(0, 0, across, tall); wipe([0]);
      if (!empty) yield 2;
    }
    if (empty) return;
    const work = place.grow && (made.work = beside(GROWN, [["", "grown", made.name, much]]));
    let land_; while (!(land_ = landed(id))) yield WAIT;
    const heights = brief[0] = sheet(24, across / 2, 1024, { full: !!gl.getExtension("EXT_color_buffer_float"), wide: true }), relief = brief[1] = sheet(16, across / 2, 1024, { wide: true }), ROWS = 64;
    yield 1;
    for (let y = 0; y < 1024; y += ROWS) { gl.bindFramebuffer(gl.FRAMEBUFFER, heights.buffer); gl.viewport(0, y, relief.w, ROWS); gl.useProgram(land_.p); gl.uniform4f(land_.at.u_tile, 0, 0, relief.w, 1024); full(); yield 1; }
    bind(heights); for (const x of [0, 1]) { gl.bindFramebuffer(gl.FRAMEBUFFER, relief.buffer); gl.viewport(x * relief.w / 2, 0, relief.w / 2, 1024); gl.useProgram(D.slope.p); gl.uniform3f(D.slope.at.u_carved, ...(place.carved || [0, 1, 0])); full(); yield 1.5; }
    away(heights);
    bind(relief);
    const vista = (x, y, w, h, W, H) => { gl.viewport(x, y, w, h); gl.useProgram(D.vista.p); bind(relief); gl.uniform1f(D.vista.at.u_land, id); gl.uniform4f(D.vista.at.u_tile, 0, 0, W, H); gl.uniform4f(D.vista.at.u_mist, ...mist, 0); gl.uniform4f(D.vista.at.u_ways, ...ways); full(); };
    // a tiny one first: most of the picture is sky, which costs the most to look through and stays as empty as it is
    const [w, h] = [across / FINE, tall / FINE], tiny = brief[2] = sheet(24, w, h), pack = made.pack = gl.createBuffer(), seen = new Uint8Array(4 * w * h);
    gl.bindFramebuffer(gl.FRAMEBUFFER, tiny.buffer); vista(0, 0, w, h, w, h);
    gl.bindBuffer(gl.PIXEL_PACK_BUFFER, pack); gl.bufferData(gl.PIXEL_PACK_BUFFER, seen.length, gl.STREAM_READ); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, 0); gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
    const read = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0); gl.flush();
    do yield WAIT; while (gl.clientWaitSync(read, 0, 0) === gl.TIMEOUT_EXPIRED);
    gl.deleteSync(read); away(tiny); gl.bindBuffer(gl.PIXEL_PACK_BUFFER, pack); gl.getBufferSubData(gl.PIXEL_PACK_BUFFER, 0, seen); gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
    const TILE = across / 32, n = TILE / FINE, land_at = (x, y) => { for (let j = Math.max(y * n - 1, 0); j < (y + 1) * n; j++) for (let i = x * n - 1; i <= (x + 1) * n; i++) if (i >= 0 && i < w && seen[4 * (j * w + i) + 3]) return true; return false; };
    for (let x = 0; x < 32; x++) for (let y = 0; y < 8; y++) {
      if (y && !land_at(x, y)) continue;                      // (the lowest hold the horizon, where a flat shore could be missed)
      onto(far); vista(x * TILE, y * TILE, TILE, TILE, across, tall); yield 1;
    }
    away(relief);
    if (work) {
      let grown_; while (!(grown_ = work.take(""))) yield WAIT;
      const parts = []; for (const [k, list] of grown_.entries()) { parts.push(planted(list, k ? 2 : PIECES)); yield 1; }
      const TILE = tall, big = [];
      for (const [i, unit] of [24, 25, 26].entries()) { big.push(brief[3 + i] = sheet(unit, 2 * TILE, 2 * TILE, { depth: !i })); yield 1.5; }
      for (let i = 0; i < 4; i++) {
        for (let k = 0; k < 2; k++) for (let first = 0; first < Math.max(parts[k].count, 1); first += MANY[k]) {
          onto(big); gl.viewport(0, 0, 2 * TILE, 2 * TILE);
          if (!k && !first) { wipe(big); gl.clearBufferfv(gl.DEPTH, 0, [1]); }
          gl.enable(gl.DEPTH_TEST); gl.useProgram(D.plant.p); gl.uniform4f(D.plant.at.u_part, i / 4, 0, 1 / 4, 1); gl.uniform1f(D.plant.at.u_aired, place.air);
          parts[k].from(first); gl.drawArraysInstanced(gl.TRIANGLES, 0, parts[k].n, Math.min(MANY[k], parts[k].count - first));
          gl.disable(gl.DEPTH_TEST); gl.bindVertexArray(null); yield 1.2;
        }
        onto(near); gl.viewport(i * TILE, 0, TILE, TILE); gl.useProgram(D.halve.p); big.forEach((s) => bind(s)); gl.uniform4f(D.halve.at.u_tile, i * TILE, 0, TILE, TILE); full(); yield 1;
      }
      big.forEach(away); for (const part of parts) { gl.deleteVertexArray(part.vao); gl.deleteBuffer(part.buffer); }
    }
    for (const s of [...far, ...near]) { bind(s); gl.generateMipmap(gl.TEXTURE_2D); yield 1; }
  }
  // `has`: whose pictures stand. ready: the next ones, waiting to be shown. came: how far the last change has come
  let part = 0, name = "", place = PLACES.meadow, next = "", has = "", making = null, ready = null, came = 1, left = null, veil = 1, high = 0, fell = -9, fellAt = [0, 0, 1], nextFall = 6, aurora = 0;
  const sun = new Float32Array(4), day = new Float32Array(4), own = new Float32Array(4), over = new Float32Array(4), last = [99, "", 0, 0];
  let hour = null, sky_ = null, round_ = 0, bright = 0;
  const drop = (made) => { made?.work?.stop(); if (made?.pack) { gl.deleteBuffer(made.pack); made.pack = null; } if (made) for (const s of [...(made.both || []).flat(), ...made.brief]) away(s); };
  const hold = () => { if (far) for (const s of [...far, ...near]) bind(s); };
  const seen_ = new Float32Array(9), span = [1, 1], dayWas = new Float32Array(3); let brightWas = 0, goal_ = 0;
  const enter = (to) => { name = to; place = PLACES[to]; last[0] = 99; sky_ = null; high = goal_; };
  const take = () => { drop({ both: far && [far, near], brief: [] }); [far, near] = ready.both || [null, null]; has = ready.name; if (name !== has) enter(has); ready = null; hold(); };
  const set = (at) => {
    const p = place, soil = p.soil, deep = p.deep || [0.01, 0.02, 0.03, 0.5], orb = p.orb;
    if (at.u_round) gl.uniform1f(at.u_round, round_); if (at.u_sun) gl.uniform4fv(at.u_sun, sun); if (at.u_day) gl.uniform4fv(at.u_day, at === D.sky.at || at === D.heaven.at ? own : day);
    if (at.u_ways) gl.uniform4f(at.u_ways, far ? ease(veil) : 1, p.ground || 0, p.water || 0, p.stars);
    if (at.u_low) gl.uniform1f(at.u_low, p.low || 0);
    if (at.u_turn) { gl.uniform4f(at.u_turn, before ? came : 1, ...span, 0); gl.uniformMatrix3fv(at.u_seen, false, seen_); }
    if (at.u_soil) gl.uniform4fv(at.u_soil, soil); if (at.u_deep) gl.uniform4fv(at.u_deep, deep);
    if (at.u_orb) { const h = orb ? (orb.high * Math.PI) / 180 : 0; gl.uniform4f(at.u_orb, orb ? Math.sin(orb.way) * Math.cos(h) : 0, Math.sin(h), orb ? -Math.cos(orb.way) * Math.cos(h) : 1, orb ? orb.size : 0); gl.uniform4f(at.u_orblit, ...(orb ? orb.skin : [0, 0, 0]), orb ? orb.ring : 0); }
    if (at.u_fell) { const k = fell / 0.9, on = k > 0 && k < 1; gl.uniform4f(at.u_fell, fellAt[0] + fellAt[2] * 0.42 * k, fellAt[1] - 0.167 * k, fellAt[2], on ? Math.sin(Math.PI * k) : 0); }
  };
  return {
    D, sun, day, set,
    get name() { return name; }, get place() { return place; }, get shown() { return 1 - ease(veil); }, get bright() { return bright; }, get busy() { return !!making || !!ready || came < 1 || next !== name; },
    get came() { return came; }, get left() { return left; }, get ready() { return !!ready && came >= 1; },
    want(to) { if (PLACES[to]) next = to; }, get next() { return PLACES[next]; },
    rest() { drop({ both: far && [far, near], brief: [] }); drop(making); drop(ready); away(before); far = near = making = ready = before = left = null; name = has = ""; veil = came = 1; },  // (the large pictures' memory, while another theme shows)
    // the next place comes: `paint` draws the one that stands once more, to be kept while the new one spreads over it
    change(w, h, eyes, paint) {
      away(before); before = sheet(30, w, h, { wide: true });
      gl.bindFramebuffer(gl.FRAMEBUFFER, before.buffer); gl.viewport(0, 0, w, h); bind(before, null); paint(); bind(before);
      seen_.set([...eyes.right.slice(0, 3), ...eyes.up.slice(0, 3), ...eyes.ahead.slice(0, 3)]); span[0] = eyes.right[3]; span[1] = eyes.up[3];
      left = place; came = 0; dayWas.set(day.subarray(0, 3)); brightWas = bright; take();
    },
    // a step of all that. done: the song's progress (0 to 1). room: how many ms a frame has for a place's pictures
    step(dt, { done, lights, much, still, light: low, hour: to = null, room = has ? (much < 1 ? 4 : 8) : 16 }) {
      light = !!low; hour = to;
      gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST);
      goal_ = done;
      if (!name) enter(next);  // (the first place: its sky at once, its land out of the mist)
      if (making && making.name !== next) { drop(making); making = null; hold(); }
      if (ready && ready.name !== next) { drop(ready); ready = null; }
      if (!making && !ready && next !== has) { making = { name: next, both: null, brief: [] }; making.run = kit.wide() ? make(PLACES[next], much, making) : [].values(); }
      if (making) { while (making && room > 0) { const { done: whole, value } = making.run.next(); room -= value; if (whole) { ready = making; making = null; gl.deleteBuffer(ready.pack); } } hold(); }
      if (ready && !has) take();
      if (has) veil = Math.max(veil - dt / 1.0, 0);
      if (came < 1) { came = Math.min(came + dt / 1.8, 1); if (came >= 1) { away(before); before = left = null; } }
      high += (done - high) * Math.min(dt * 0.5, 1);
      // the hour: the place's own over the song, or the chosen one. Sun and moon keep to one side, so that both light the
      // land the same way, and the light of one is gone before the other's comes
      const s = place.sun, goal = hour === null ? (s.moon ? [-20, mix(s.from, s.to, high), 1, 0] : [mix(s.from, s.to, high), s.from, 0, 0]) : [...at_(hour, s), 1], fast = 1 - Math.exp(-dt * 2.2);
      if (veil >= 1 || !sky_) sky_ = goal; else sky_ = sky_.map((v, i) => (Math.abs(goal[i] - v) < 0.003 ? goal[i] : v + (goal[i] - v) * fast));
      const [deg, up_, moonlit, chosen] = sky_, moon = moonlit > 0 && deg < -3, wanes = ease((-3 - deg) / 6), stands = moon ? up_ : deg, e = (stands * Math.PI) / 180, thick = place.sky[3] > 0;
      round_ = moon ? 0 : chosen * ease((deg - 6) / 32); bright = (thick ? 1 : chosen) * ease((deg - 5) / 22);
      const way = mix(s.way, noon(s.way), round_);
      sun.set([Math.sin(way) * Math.cos(e), Math.sin(e), -Math.cos(way) * Math.cos(e), moon ? (s.moon ? s.size : 0.022) : s.moon ? 0.011 : s.size]);
      // its light once it is through the air: redder the lower it stands, and none from below the earth's edge
      const mass = 1 / (Math.sin(Math.max(e, 0)) + 0.15 * (Math.max(deg, 0) + 3.885) ** -1.253), up = thick ? ease((deg + 2.2) / 3.4) : ease((deg + 1) / 2), day_ = s.moon ? DAY : place.sky, white = s.moon ? [1, 0.94, 0.86] : s.light, cold = s.moon ? s.light : MOON;
      [0.049, 0.112, 0.275].forEach((k, i) => { day[i] = moon ? cold[i] * moonlit * wanes : white[i] * up * (thick ? Math.exp(-(k * day_[i] * 0.62 + 0.012 * day_[4]) * mass) * 0.75 : 1 - 0.45 * bright); });
      day[3] = moon ? 1 : 0; own.set(day);  // (the new land has its own light at once, stage and crowd come over to it)
      if (came < 1) { const k = ease(came); for (let i = 0; i < 3; i++) day[i] = mix(dayWas[i], day[i], k); bright = mix(brightWas, bright, k); }
      if (Math.abs(deg - last[0]) > 0.04 || Math.abs(up_ - last[2]) > 0.04 || Math.abs(moonlit - last[3]) > 0.01 || last[1] !== name) {
        last.splice(0, 4, deg, name, up_, moonlit);
        const night_ = s.moon ? place.sky : [1, 1, 1, thick ? 2 : 0, 1.2], h = (up_ * Math.PI) / 180;
        gl.bindFramebuffer(gl.FRAMEBUFFER, fall.buffer); gl.viewport(0, 0, fall.w, fall.h); gl.useProgram(D.fall.p); gl.uniform2f(D.fall.at.u_size, fall.w, fall.h);
        const lit = (a, h, air, see) => { gl.uniform4f(D.fall.at.u_sun, Math.sin(a) * Math.cos(h), Math.sin(h), -Math.cos(a) * Math.cos(h), air[4]); gl.uniform4f(D.fall.at.u_tint, air[0], air[1], air[2], thick ? air[3] * see : 0); full(); };
        lit(mix(s.way, noon(s.way), chosen * ease((deg - 6) / 32)), (deg * Math.PI) / 180, day_, deg > -16 ? exposure(deg) * mix(1, 2.6, chosen * ease((-1 - deg) / 5)) : 0);
        if (moonlit > 0) { gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); lit(s.way, h, night_, 0.055 * moonlit); gl.disable(gl.BLEND); }
        bind(fall); gl.generateMipmap(gl.TEXTURE_2D);
      }
      aurora += (lights * place.aurora - aurora) * Math.min(dt * 1.5, 1);
      over.set([aurora * (!thick ? 1 : clamp((3 - deg) / 6, 0.12, 1) * (1 - ease((deg - 5) / 8))), place.clouds, place.nebula || 0, 1]);
      gl.bindFramebuffer(gl.FRAMEBUFFER, heaven.buffer); gl.viewport(0, 0, heaven.w, heaven.h); gl.useProgram(D.heaven.p); set(D.heaven.at);
      gl.uniform4fv(D.heaven.at.u_over, over); gl.uniform2f(D.heaven.at.u_size, heaven.w, heaven.h); bind(fall); bind(grain);
      const parts = 4, wide = heaven.w / parts;
      if (veil < 1 && (came >= 1 || came > 0.05)) { part = (part + 1) % parts; gl.enable(gl.SCISSOR_TEST); gl.scissor(part * wide, 0, wide, heaven.h); }  // (it moves slowly: a quarter per frame will do)
      full(); gl.disable(gl.SCISSOR_TEST);
      nextFall -= dt; fell += dt;
      if (nextFall < 0 && !still) { nextFall = 7 + 16 * Math.random(); fell = 0; fellAt = [Math.random() * 1.6 - 0.8, 0.42 + 0.3 * Math.random(), Math.random() < 0.5 ? 1 : -1]; }
    },
    motes(much) {
      const [kind, n, wind] = place.mote || [0]; if (kind === 1) much *= 1 - bright; if (!kind || !(much > 0.02)) return;
      gl.useProgram(D.mote.p); set(D.mote.at); gl.uniform4f(D.mote.at.u_mote, kind, much, wind, 0); gl.bindVertexArray(null); gl.drawArrays(gl.POINTS, 0, Math.round((kind === 2 ? 1500 : kind === 1 ? 340 : 420) * n));
    },
  };
};
// ---- the hour, 0 (high noon) to 1 (deep night): how high the sun stands, how high the moon, how much of its light there is
const HOURS = [[0, 34], [0.12, 14], [0.24, 5], [0.36, 0.5], [0.52, -4.5], [0.68, -8.5], [0.84, -13], [1, -20]];
const DAY = [1, 1, 1, 7.2, 1.5], MOON = [0.16, 0.19, 0.25];
const at_ = (hour, s) => {
  const i = Math.max(HOURS.findIndex(([h]) => h >= hour), 1), [a, from] = HOURS[i - 1], [b, to] = HOURS[i];
  return [mix(from, to, (hour - a) / (b - a)), s.moon ? mix(s.from, s.to, 0.5) : 17, ease((hour - 0.62) / 0.24)];
};
const noon = (way) => way + Math.sign(way) * 2.1;  // (by day it stands behind you and lights what you see)
// how much light the eye takes: by day the sky is some thousand times as bright as late in the dusk
const exposure = (deg) => 0.46 * 10 ** (0.42 * clamp((3 - deg) / 4.2, -0.6, 2.2)) * mix(0.78, 2.7, ease((deg - 7) / 24));
