// Where the festival is (static/festival.js): a night meadow, mountains at sunrise, a jungle, a beach, the open sea, the
// desert, a winter valley under polar lights, or a moon in space. Loaded together with the festival.
//
// A place as rich as this would cost far too much to work out in every frame. But you only drift a few metres over the
// crowd, and all of it is far away. So each place is made once, in small steps over the frames of a second or two, and
// kept as two wide pictures around you: the land far off, and what grows near by, on a cylinder around the crowd. These
// pictures hold no light but what light needs: the colour of the ground, which way it faces, how high the sun must stand
// to reach it, how much sky it sees and how much air is before it. So the sun can rise over a song, its light creep down
// the slopes, and the stage light up the trees, for no more than a few lookups a pixel.
// - LAND: the relief, as heights over a fan of directions and distances (fine near by, coarse far off)
// - VISTA: that relief seen from the crowd, into the far picture
// - PLANT: trees, palms, ferns, cacti: thousands of bent blades, drawn once into the near picture
// - FALL: the sky's own light, scattered in the air (Rayleigh, Mie, ozone and the earth's shadow), whenever the sun moved
// - HEAVEN: what moves up there, each frame but small: polar lights, clouds, nebulae
// - SKY: all of it together, with the stars, the sun or moon, a planet, and the ground under the crowd

const TAU = 2 * Math.PI, clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi), mix = (a, b, f) => a + (b - a) * f;
const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const ROUND = 1.75;                                  // how far the pictures reach to each side (radians)
const LOW = -0.10, HIGH = 0.80;                      // from where to where the far one goes, as rise over run
const NEAR = 90, FAR = 14000;                        // the relief's first and last metre
const RING = 82, RING_AT = -12, TALL = 0.62;         // the near one's cylinder: its radius, its middle (z), its height over its radius
const EYE = 8;                                       // from how high the far one is seen

const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
const BARE = `#version 300 es
precision highp float;
precision highp sampler3D;
const float ROUND = ${ROUND}, LOW = ${LOW.toFixed(3)}, HIGH = ${HIGH.toFixed(3)}, NEAR = ${NEAR}.0, SPAN = ${Math.log(FAR / NEAR).toFixed(5)};
`;
const NOISE = `
uniform int u_more;             // always 0: a loop whose length nobody can foresee is not written out, and builds in a tenth of the time
float rnd(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
vec2 rnd2(vec2 p) { vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973)); q += dot(q, q.yzx + 33.33); return fract((q.xx + q.yz) * q.zy); }
vec3 noised(vec2 p) {  // smooth noise (0 to 1) and its slope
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

// ---- the relief. Each kind of land is a height at a place (metres, x to the right, z towards you)
const LANDS = { meadow: 0, alps: 1, jungle: 2, isles: 3, desert: 4, winter: 5, moon: 6 };
const LAND = (kind) => `${BARE}#define KIND ${kind}
${NOISE}uniform vec4 u_tile;            // where this piece begins (pixels), and the whole sheet's size
out vec4 o;                     // the height, and what stands on it
float crown;                    // (what stands on it: 0 bare, up to 1 in the middle of a tree)
// steep valleys and ridges: finer noise is weaker where the slope is steep already, as worn rock is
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
  {                                                                      // low hills, a wood along them
    float h = (14.0 + 70.0 * smoothstep(400.0, 3200.0, r)) * smoothstep(110.0, 900.0, r) * fbm(q * 1.3 + 3.0, 5) + 190.0 * smoothstep(2500.0, 9000.0, r) * worn(q * 0.35 + 7.0, 6);
    float wood = smoothstep(0.42, 0.56, fbm(q * 2.6 + 11.0, 3)) * smoothstep(150.0, 260.0, r);
    return h + (wood > 0.05 ? trees(g, 9.0 + 0.004 * r, (13.0 + 5.0 * wood) * wood, 0.25, 0.9) : 0.0);
  }
#elif KIND == 1
  {                                                               // the alps: a valley between walls of rock
    float open = smoothstep(260.0, 3600.0, r), wall = mix(0.62, 1.15, side), pass_ = 1.0 - 0.80 * exp(-pow((t - 0.52) / 0.17, 2.0));
    float h = open * (ridge(q * 0.42 + vec2(1.7, 4.2), 9) * 1500.0 + worn(q * 0.8 + 2.0, 9) * 620.0) * wall;
    vec2 v = q - vec2(-2.55, -5.6); float d = length(v) + 0.45 * (worn(q * 1.9, 6) - 0.4);                            // (the great one, left of the stage)
    h = max(h, 2650.0 * pow(max(1.0 - d / 2.5, 0.0), 1.15) + 260.0 * ridge(q * 2.2, 6) * smoothstep(2.5, 1.0, d));
    h *= pass_; v = q - vec2(5.6, -4.1); d = length(v * vec2(0.8, 1.0)) + 0.5 * (worn(q * 1.6 + 5.0, 6) - 0.4);
    h = max(h, 1950.0 * pow(max(1.0 - d / 2.4, 0.0), 1.05) + 240.0 * ridge(q * 2.4 + 9.0, 6) * smoothstep(2.4, 1.0, d));
    h = max(h - 60.0, 0.0) + 5.0 * fbm(q * 9.0, 4) * smoothstep(90.0, 400.0, r);
    float wood = smoothstep(760.0, 420.0, h + 260.0 * fbm(q * 3.1, 3)) * smoothstep(180.0, 420.0, r) * smoothstep(0.30, 0.42, fbm(q * 2.3 + 4.0, 3) + 0.15 * side);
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
    return h + t_ * smoothstep(120.0, 200.0, r);
  }
#elif KIND == 3
  {                                                               // rocks that rise from the sea
    float h = -30.0;
    for (int i = 0; i < 12 + u_more; i++) { vec2 c = rnd2(vec2(i, 21.0)), w = rnd2(vec2(i, 33.0)); float a = (float(i) + 0.7 * c.x) / 12.0 * 3.2 - 1.6, far = 700.0 + 5200.0 * c.y * c.y; h = max(h, -30.0 + tower(g, far * vec2(sin(a), -cos(a)), (0.045 + 0.05 * w.x) * far + 40.0, (0.09 + 0.13 * w.y) * far + 60.0)); }
    float far_ = 420.0 * smoothstep(7000.0, 10500.0, r) * (worn(q * 0.45 + 3.0, 7) - 0.22);
    h = max(h, far_);
    return h > 12.0 ? h + trees(g, 9.0 + 0.004 * r, 11.0, 0.0, 0.95) * smoothstep(0.62, 0.4, fbm(q * 30.0, 3)) : h;
  }
#elif KIND == 4
  {                                                               // dunes with sharp crests, table mountains behind
    vec2 w = g / 210.0 + 0.9 * vec2(fbm(q * 2.2, 3), fbm(q * 2.2 + 9.0, 3)); float x = w.x * 0.55 - w.y, k = fract(x), big = fbm(q * 1.4 + 2.0, 3);
    float dune = (k < 0.72 ? pow(k / 0.72, 1.35) : 1.0 - smoothstep(0.0, 1.0, (k - 0.72) / 0.28)) * rnd(vec2(floor(x), 3.0)) + 0.35 * big;
    float h = smoothstep(95.0, 420.0, r) * dune * 46.0 * smoothstep(5200.0, 1500.0, r) * (0.55 + side);
    float table = 0.0;
    for (int i = 0; i < 9 + u_more; i++) {
      vec2 c = rnd2(vec2(i, 13.0)), w = rnd2(vec2(i, 29.0)); float a = (float(i) + 0.15 + 0.7 * c.x) / 9.0 * 2.9 - 1.45, far = 1500.0 + 4200.0 * c.y, wide = far * (0.035 + 0.095 * w.x * w.x), tall = far * (0.15 + 0.10 * w.y);
      vec2 v = g - far * vec2(sin(a), -cos(a)); float d = max(abs(v.x), abs(v.y) * 0.8) / wide + 0.5 * (fbm(g * 0.004 + float(i) * 3.0, 6) - 0.5);
      table = max(table, tall * (smoothstep(1.0, 0.93, d) * 0.60 + smoothstep(2.3, 0.95, d) * 0.40 * (1.0 - 0.0) - smoothstep(0.6, 0.0, d) * 0.02));
    }
    table += 260.0 * smoothstep(7000.0, 10500.0, r) * smoothstep(0.42, 0.50, fbm(q * 0.33 + 4.0, 5));
    crown = table > h + 5.0 ? -1.0 : 0.0;
    return max(h, table);
  }
#elif KIND == 5
  {                                                               // mountains deep in snow
    float h = smoothstep(260.0, 3600.0, r) * (ridge(q * 0.45 + vec2(6.1, 2.4), 9) * 1350.0 + worn(q * 0.85 + 8.0, 9) * 640.0) * mix(0.50, 1.10, side);
    vec2 v = q - vec2(3.1, -5.2); float d = length(v) + 0.5 * (worn(q * 1.8, 7) - 0.4); h = max(h, 2150.0 * pow(max(1.0 - d / 2.4, 0.0), 1.1) + 280.0 * ridge(q * 2.3 + 3.0, 6) * smoothstep(2.4, 1.0, d));
    v = q - vec2(-3.6, -4.4); d = length(v * vec2(1.0, 0.8)) + 0.5 * (worn(q * 1.7 + 6.0, 7) - 0.4); h = max(h, 1800.0 * pow(max(1.0 - d / 2.2, 0.0), 1.1) + 260.0 * ridge(q * 2.5 + 7.0, 6) * smoothstep(2.2, 0.9, d));
    float wood = smoothstep(420.0, 160.0, h + 150.0 * fbm(q * 3.0, 3)) * smoothstep(170.0, 330.0, r) * smoothstep(0.36, 0.46, fbm(q * 2.7 + 1.0, 3) + 0.12 * side);
    return h + 5.0 * fbm(q * 12.0, 4) + (wood > 0.05 ? trees(g, 8.5 + 0.0045 * r, 23.0 * wood, 0.9, 0.9) : 0.0);
  }
#else
  float h = smoothstep(120.0, 2400.0, r) * (worn(q * 0.9 + 4.0, 9) * 330.0 + ridge(q * 0.55 + 2.0, 8) * 720.0 * side), scale = 620.0;                                   // a moon: jagged rims and craters
  for (int n = 0; n < 4 + u_more; n++) { vec2 p = g / scale, i = floor(p); for (int y = -1; y <= 1 + u_more; y++) for (int x = -1; x <= 1 + u_more; x++) { vec2 c = i + vec2(x, y), w = rnd2(c + float(n) * 9.0); if (w.x > 0.62) continue; float d = length(p - c - w) / (0.16 + 0.26 * w.y); if (d < 1.8) h += scale * 0.10 * (0.3 + w.y) * (d < 1.0 ? -0.8 + 1.8 * d * d * d : exp(-(d - 1.0) * 5.0)) * smoothstep(110.0, 260.0, r); } scale *= 0.36; }
  return h;
#endif
}
void main() {
  vec2 uv = (gl_FragCoord.xy + u_tile.xy) / u_tile.zw;
  float t = (uv.x * 2.0 - 1.0) * ROUND, r = NEAR * exp(uv.y * SPAN), h = height(r * vec2(sin(t), -cos(t)));
  o = vec4(h, crown, 0.0, 1.0);
}`;
const SLOPE = `${BARE}
uniform sampler2D u_one;        // the heights
out vec4 o;                     // the height, its slope to x and z, what stands on it
void main() {
  ivec2 i = ivec2(gl_FragCoord.xy), n = textureSize(u_one, 0) - 1; vec2 uv = gl_FragCoord.xy / vec2(n + 1);
  float t = (uv.x * 2.0 - 1.0) * ROUND, r = NEAR * exp(uv.y * SPAN);
  vec4 here = texelFetch(u_one, i, 0);
  float round_ = (texelFetch(u_one, ivec2(min(i.x + 1, n.x), i.y), 0).x - texelFetch(u_one, ivec2(max(i.x - 1, 0), i.y), 0).x) / (4.0 * ROUND / float(n.x + 1) * r);
  float out_ = (texelFetch(u_one, ivec2(i.x, min(i.y + 1, n.y)), 0).x - texelFetch(u_one, ivec2(i.x, max(i.y - 1, 0)), 0).x) / (2.0 * SPAN / float(n.y + 1) * r);
  o = vec4(here.x, out_ * sin(t) + round_ * cos(t), -out_ * cos(t) + round_ * sin(t), here.y);
}`;

// ---- that relief as it is seen: along each direction outwards until the ground is met
const VISTA = `${BARE}${NOISE}
uniform sampler2D u_land_;      // LAND
uniform vec4 u_tile, u_mist;    // (the mist: how thick at the ground, over how many metres it thins out, how far you see, how deep the snow lies)
uniform float u_land;
uniform vec2 u_sun;             // which way the sun is, over the ground
layout(location = 0) out vec4 o_skin;   // the ground's own colour (its root), and how much of the pixel is land
layout(location = 1) out vec4 o_lit;    // how high the sun must stand, how far it faces it, how much sky it sees, how much air is before it
vec4 at(float t, float r) { return textureLod(u_land_, vec2(t / (2.0 * ROUND) + 0.5, log(max(r, NEAR) / NEAR) / SPAN), 0.0); }
vec4 over(vec2 g) { return at(atan(g.x, -g.y), length(g)); }
void main() {
  vec2 uv = (gl_FragCoord.xy + u_tile.xy) / u_tile.zw;
  float t = (uv.x * 2.0 - 1.0) * ROUND, much = 0.0, px = (HIGH - LOW) / u_tile.w;
  vec4 skin = vec4(0.0), lit = vec4(0.0);
  for (int s = 0; s < 2; s++) {
    float rise = mix(LOW, HIGH, uv.y) + (float(s) - 0.5) * 0.5 * px, k = 0.0, was = 0.0, hit = -1.0;
    const int STEPS = 420;
    for (int i = 0; i < STEPS; i++) {
      k = (float(i) + 0.5) / float(STEPS); float r = NEAR * exp(k * SPAN);
      if (at(t, r).x > ${EYE}.0 + rise * r) { hit = k; break; }
      was = k;
    }
    if (hit < 0.0) continue;
    for (int i = 0; i < 6; i++) { float m = 0.5 * (was + hit), r = NEAR * exp(m * SPAN); if (at(t, r).x > ${EYE}.0 + rise * r) hit = m; else was = m; }
    float r = NEAR * exp(hit * SPAN);
    vec2 g = r * vec2(sin(t), -cos(t)); vec4 here = at(t, r); float h = here.x;
    if (u_land > 2.5 && u_land < 3.5 && h < 0.5) continue;                                  // (that is the sea)
    vec3 fine = noised(g * 0.09) + 0.6 * noised(g * 0.31) - vec3(0.8, 0.0, 0.0);
    vec3 n = normalize(vec3(-here.y - 0.22 * fine.y, 1.0, -here.z - 0.22 * fine.z));
    float steep = 1.0 - n.y, tree = max(here.w, 0.0), patchy = fbm(g * 0.012, 5), speck = fbm(g * 0.15, 3);
    vec3 c;
    if (u_land < 0.5) c = mix(vec3(0.055, 0.075, 0.030), vec3(0.09, 0.085, 0.04), patchy);
    else if (u_land < 1.5) {
      c = mix(vec3(0.050, 0.080, 0.028), vec3(0.13, 0.12, 0.10) * (0.7 + 0.8 * speck), smoothstep(0.16, 0.34, steep + 0.16 * (patchy - 0.5)));   // (grass, then rock)
      c = mix(c, vec3(0.15, 0.135, 0.12) * (0.6 + 0.9 * speck), smoothstep(520.0, 900.0, h + 300.0 * (patchy - 0.5)));
      c = mix(c, vec3(0.80, 0.84, 0.90), smoothstep(620.0, 980.0, h + 420.0 * (patchy - 0.5)) * smoothstep(0.62, 0.36, steep + 0.18 * (speck - 0.5)));
    } else if (u_land < 2.5) c = mix(vec3(0.030, 0.060, 0.016), vec3(0.075, 0.105, 0.030), patchy);
    else if (u_land < 3.5) c = mix(vec3(0.05, 0.085, 0.026), vec3(0.26, 0.23, 0.19) * (0.55 + 0.9 * fbm(vec2(t * r * 0.06, h * 0.02), 4)), smoothstep(0.30, 0.52, steep));
    else if (u_land < 4.5) { float band = fbm(vec2(h * 0.045, 0.3 + patchy * 0.6), 3); c = here.w < -0.5 ? mix(vec3(0.33, 0.13, 0.065), vec3(0.45, 0.25, 0.14), smoothstep(0.35, 0.6, band)) * (0.75 + 0.5 * speck) : vec3(0.44, 0.27, 0.14); }
    else if (u_land < 5.5) c = mix(vec3(0.76, 0.82, 0.90), vec3(0.12, 0.13, 0.15) * (0.6 + 0.9 * speck), smoothstep(0.56, 0.74, steep + 0.22 * (speck - 0.5)));
    else c = vec3(0.17, 0.165, 0.16) * (0.65 + 0.7 * patchy);
    if (here.w < -0.5 && u_land < 2.6) c = vec3(0.20, 0.185, 0.15) * (0.6 + 0.8 * speck);
    if (tree > 0.02) {                                                                      // (trees: dark below, their own green, and snow on them in winter)
      float own = rnd(floor(g / 9.0)); vec3 leaf = u_land < 1.5 && u_land > 0.5 || u_land > 4.6 ? vec3(0.020, 0.042, 0.022) : mix(vec3(0.030, 0.062, 0.016), vec3(0.075, 0.095, 0.022), own);
      c = mix(c, leaf * (0.35 + 1.5 * tree), 0.95);
      if (u_land > 4.6) c = mix(c, vec3(0.74, 0.80, 0.88), smoothstep(0.35, 0.75, n.y * 0.6 + 0.5 * tree + 0.3 * (speck - 0.5)) * 0.8);
    }
    // how high the sun must stand to come over what is before it
    float edge = -0.2;
    for (int i = 1; i <= 56; i++) { float d = (6.0 + 0.004 * r) * pow(1.13, float(i)); if (d > 9000.0) break; edge = max(edge, (over(g + u_sun * d).x - h - 1.0) / d); }
    float open = 0.0;
    for (int i = 0; i < 6; i++) { float a = 1.05 * float(i); vec2 w = vec2(cos(a), sin(a)); float e = max((over(g + w * 0.012 * r).x - h) / (0.012 * r), (over(g + w * 0.05 * r).x - h) / (0.05 * r)); open += 1.0 - clamp(e / sqrt(1.0 + e * e), 0.0, 1.0); }
    open = open / 6.0 * (0.55 + 0.45 * n.y) * (tree > 0.02 ? 0.35 + 0.65 * tree : 1.0);
    // the air before it: thick near the ground, thin above
    float up_ = (h - ${EYE}.0) / r, thick = u_mist.x * (abs(h - ${EYE}.0) < 0.5 ? exp(-h / u_mist.y) : (exp(-${EYE}.0 / u_mist.y) - exp(-max(h, 0.0) / u_mist.y)) * u_mist.y / (h - ${EYE}.0));
    float air = 1.0 - exp(-r * (thick * (0.65 + 0.7 * fbm(vec2(t * 7.0, h * 0.006 + log(r)), 4)) + 1.0 / u_mist.z));
    skin += vec4(sqrt(c), 1.0);
    lit += vec4(sqrt(clamp(edge + 0.2, 0.0, 1.0)), clamp(dot(n, normalize(vec3(u_sun.x, 0.10, u_sun.y))), 0.0, 1.0), open, air);
    much += 1.0;
  }
  o_skin = skin * 0.5; o_lit = lit * 0.5;
}`;

// ---- what grows near by. All of it is made of one thing: a blade from its root along its way, bent down by its weight,
// flat or round, whole or feathered. So a palm's trunk is one, each of its leaves, and each branch of a fir
const WHOLE = 0, ROUNDED = 1, FEATHER = 2, NEEDLES = 3, LEAF = 4, GLOWING = 5;
const PIECES = 7;
const PLANT = `${BARE}
in vec2 a_corner;               // along (0 to 1), and to its side (-1 or 1)
in vec4 a_root, a_way;          // where it begins and how wide it is, where it goes and how far it bends down
in vec4 a_skin, a_out;          // its colour and what it is, which way that side of the plant looks and how open it is there
uniform vec4 u_part;            // which part of the picture is drawn
out vec3 v_skin, v_norm, v_at;
out vec2 v_uv;
flat out vec2 v_is;
void main() {
  float k = a_corner.x, kind = floor(a_skin.w), long_ = length(a_way.xyz);
  vec3 at = a_root.xyz + a_way.xyz * k - vec3(0.0, a_way.w * long_ * k * k, 0.0), along = normalize(a_way.xyz - vec3(0.0, 2.0 * a_way.w * long_ * k, 0.0) + 1e-5);
  vec3 to = normalize(vec3(0.0, 7.0, ${RING_AT}.0) - at), flat_ = normalize(cross(along, abs(along.y) > 0.95 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0))), side = normalize(cross(along, to));
  if (kind == ${FEATHER}.0 || kind == ${NEEDLES}.0) side = normalize(mix(flat_ * sign(dot(flat_, side) + 1e-4), side, 0.55));
  float wide = a_root.w * (kind == ${LEAF}.0 ? pow(max(4.0 * k * (1.0 - k), 0.0), 0.7) : kind == ${ROUNDED}.0 ? 1.0 - 0.45 * k : kind == ${GLOWING}.0 ? (k < 0.75 ? 1.0 : 4.0 * (1.0 - k)) : kind == ${WHOLE}.0 ? 1.0 - k * k : 1.0);
  at += side * a_corner.y * wide;
  vec3 face = normalize(cross(side, along)); if (dot(face, to) < 0.0) face = -face;
  v_norm = kind == ${ROUNDED}.0 || kind == ${GLOWING}.0 ? normalize(face + side * a_corner.y * 1.2) : normalize(face * 0.6 + a_out.xyz);
  v_skin = a_skin.rgb; v_uv = vec2(k, a_corner.y); v_is = vec2(kind, a_out.w); v_at = at;
  vec2 g = at.xz - vec2(0.0, ${RING_AT}.0); float far = length(g);
  vec2 p = vec2(atan(g.x, -g.y) / (2.0 * ROUND) + 0.5, ((at.y - 7.0) * ${RING}.0 / far + 7.0) / ${(RING * TALL).toFixed(2)} + 0.02);
  p = (p - u_part.xy) / u_part.zw;
  gl_Position = vec4(p * 2.0 - 1.0, clamp((far - 30.0) / 200.0, 0.0, 1.0) * 2.0 - 1.0, 1.0);
}`;
const PLANT_LIGHT = `${BARE}${NOISE}
in vec3 v_skin, v_norm, v_at;
in vec2 v_uv;
flat in vec2 v_is;
uniform vec2 u_sun;
uniform float u_aired;            // how much air is before what stands 100 metres off
layout(location = 0) out vec4 o_skin;
layout(location = 1) out vec4 o_lit;
void main() {
  float k = v_uv.x, x = abs(v_uv.y), dim = 1.0;
  if (v_is.x == ${FEATHER}.0) {                                                             // a palm's leaf: its rib, and leaflets that point forward
    float reach = pow(max(sin(3.1416 * pow(k * 0.97 + 0.03, 0.75)), 0.0), 0.55), saw = fract((k - x * 0.10) * 34.0 + (v_uv.y > 0.0 ? 0.4 : 0.0));
    if (x > 0.05 && (x > reach || abs(saw - 0.5) > 0.36 * (1.0 - 0.75 * x / max(reach, 0.01)) + 0.04)) discard;
    dim = 0.65 + 0.5 * saw;
  } else if (v_is.x == ${NEEDLES}.0) {                                                      // a fir's branch: twigs with needles, longest near the trunk
    float reach = (1.0 - 0.80 * k) * (0.72 + 0.28 * fract(k * 11.0 + 0.37 * step(0.0, v_uv.y))), saw = fract((k * 1.0 - x * 0.22) * 26.0);
    if (x > reach || x > 0.12 && abs(saw - 0.5) > 0.34) discard;
    dim = 0.7 + 0.5 * x;
  }
  vec3 n = normalize(v_norm), s = normalize(vec3(u_sun.x, 0.12, u_sun.y));
  float to = dot(n, s), leafy = v_is.x == ${ROUNDED}.0 ? 0.0 : 0.55, far = length(v_at.xz - vec2(0.0, ${RING_AT}.0));
  o_skin = vec4(sqrt(v_skin * dim * (v_is.x == ${ROUNDED}.0 ? 0.6 + 0.7 * noised(vec2(v_uv.y * 3.0 + v_at.x, v_at.y * 5.0)).x : 1.0)), 1.0);
  o_lit = vec4(clamp(0.5 - 0.5 * n.x * sign(v_at.x), 0.0, 1.0), clamp(max(to, 0.0) + leafy * max(-to, 0.0), 0.0, 1.0), v_is.x == ${GLOWING}.0 ? 1.0 : v_is.y * 0.97, 1.0 - exp(-far * far * 1e-4 * u_aired));
}`;
const HALVE = `${BARE}
uniform sampler2D u_one, u_two;
uniform vec4 u_tile;
layout(location = 0) out vec4 o_skin;
layout(location = 1) out vec4 o_lit;
void main() { vec2 uv = (gl_FragCoord.xy - u_tile.xy) / u_tile.zw; o_skin = textureLod(u_one, uv, 0.0); o_lit = textureLod(u_two, uv, 0.0); }`;

// ---- the sky's own light: the sun's, scattered once in the air on its way to you, with a share for all it does after
// that, and none where the earth's shadow falls. That alone makes the blue, the red and the arch of a dawn
const FALL = `${BARE}
uniform vec4 u_sun;             // its direction, how hazy the air is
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


// ---- what is drawn in every frame. (HEAD, SOUND, POOLED: what the festival's own shaders begin with, STAGE: how far off it is)
const ROOF = 1.25;                                   // how high the sheet of what moves in the sky goes (radians)
const live = (HEAD, SOUND, POOLED, STAGE) => {
  const HEAVEN = `${HEAD}${SOUND}
uniform sampler2D u_grain, u_fall;
uniform vec4 u_sun, u_day, u_over;  // (over: how strong the polar lights are, how many clouds, how much nebula, the wind)
uniform vec2 u_size;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  float t = (uv.x * 2.0 - 1.0) * ${ROUND}, e = uv.y * ${ROOF} + 0.001, time = eye.w;
  vec2 way = vec2(sin(t), -cos(t)); vec3 d = vec3(way.x * cos(e), sin(e), way.y * cos(e)), light = vec3(0.0);
  float cover = 0.0;
  if (u_over.z > 0.01) {                                                                    // (a nebula: gas in the show's colours, torn by dark lanes)
    vec2 q = vec2(t * 0.16, e * 0.20) + vec2(0.13, 0.31); vec2 w = textureLod(u_grain, q * 0.9 + time * 0.0004, 1.0).ba - 0.5;
    float n1 = textureLod(u_grain, q * 1.1 + w * 0.22, 0.0).b, n2 = textureLod(u_grain, q * 2.3 - w * 0.35, 0.0).a, n3 = textureLod(u_grain, q * 5.1 + w * 0.5, 0.0).b, band = exp(-pow((e - 0.42 - 0.30 * sin(t * 1.1 + 0.6)) * 2.3, 2.0));
    float gas = smoothstep(0.40, 0.78, n1 * 0.62 + n3 * 0.38) * (0.25 + band), core = smoothstep(0.52, 0.80, n2 * 0.6 + n1 * 0.4) * band, lane = smoothstep(0.50, 0.66, n2 * 0.55 + n3 * 0.45);
    light += u_over.z * (mix(b.rgb, vec3(0.10, 0.22, 0.60), 0.45) * gas * 0.62 + mix(a.rgb, vec3(0.95, 0.22, 0.30), 0.45) * core * 0.85 + vec3(1.0, 0.85, 0.7) * core * core * 0.8) * (1.0 - 0.75 * lane) * (0.85 + 0.25 * sound.x);
  }
  if (u_over.x > 0.01) {                                                                    // the polar lights: curtains over a winding line far below, seen through all their height
    float cote = cos(e) / (sin(e) + 0.07), grain_ = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715)))), k = abs(t) / ${ROUND} * 100.0;
    vec4 v = vec4(0.0); for (int i = 0; i < 5; i++) v += voice(k + float(i) * 3.0) / 5.0;    // (the melody runs outwards along them)
    vec2 warp = (textureLod(u_grain, way * cote * 0.016 + vec2(time * 0.0011, 0.2), 1.0).ba - 0.5) * 3.4;
    vec3 low_ = mix(vec3(0.05, 1.0, 0.42), lead.rgb * 1.5, 0.45), top_ = mix(vec3(0.42, 0.10, 0.95), a.rgb * 1.4, 0.50), glow = vec3(0.0);
    const int STEPS = 44;
    float here_ = smoothstep(0.32, 0.52, textureLod(u_grain, vec2(t * 0.09 + time * 0.0007, 0.62 + e * 0.05), 2.0).b);  // (not everywhere, and it wanders)
    for (int i = 0; i < STEPS; i++) {
      float h = (float(i) + grain_) / float(STEPS), alt = 1.0 + 1.9 * h * (0.45 + 0.55 * h) + 0.10 * v.r;
      vec2 p = way * cote * alt, q = p + warp;
      vec4 n = textureLod(u_grain, q * vec2(0.021, 0.034) + vec2(time * 0.0014, -time * 0.0008), 0.0);
      float fine = textureLod(u_grain, q * vec2(0.42, 0.37) + vec2(time * 0.007, 0.0), 0.0).a, wide = 0.0075 + 0.0035 * cote;
      float line = exp(-pow((n.b - 0.475) / wide, 2.0)) + 0.75 * exp(-pow((n.a - 0.55) / wide, 2.0)) + 0.10 * exp(-pow((n.b - 0.475) / (wide * 6.0), 2.0)), rays = smoothstep(0.34, 0.68, fine);
      float shine = smoothstep(0.0, 0.035, h) * (1.5 * exp(-h * 11.0) + (0.12 + 1.0 * rays) * exp(-h * (4.4 - 2.7 * rays)));
      glow += mix(low_, top_, smoothstep(0.08, 0.58, h)) * line * shine;
    }
    glow *= 7.5 / float(STEPS); glow /= 1.0 + 0.55 * max(glow.r, max(glow.g, glow.b));    // (where they lie behind each other they keep their colour)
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
    c += mix(vec3(1.0, 0.20, 0.20), vec3(1.0, 0.50, 0.36), smoothstep(-0.05, 0.09, u_sun.y + 0.05 * (side - 0.5))) * low * pow(side, 2.0) * (0.08 + 0.75 * clamp((n - m) * 7.0 + 0.5, 0.0, 1.0)) * mix(0.55, 1.0, thin);  // (a sun at the earth's edge sets them on fire)
    cover = body * smoothstep(0.012, 0.10, e) * 0.88;
    light = light * (1.0 - cover) + c * cover;
  }
  o = vec4(light, cover);
}`;
  const SKY = `${HEAD}${POOLED}
uniform sampler2D u_mirror, u_grain, u_fall, u_heaven, u_far, u_farlit, u_near, u_nearlit;
uniform sampler3D u_smoke;
uniform vec4 u_sun, u_day;      // which way the sun or the moon is, how large it looks. Its light, and whether it is a moon
uniform vec4 u_ways;            // how much mist hides the land, the ground's kind, the water's, how much stars there are
uniform vec4 u_soil, u_deep;    // the ground's colour and how wet it is, the water's and how rough
uniform vec4 u_orb, u_orblit;   // a planet: where and how large. Its colour, and its ring
uniform vec4 u_fell;            // a falling star: where it is (turn, height), which way, how bright
out vec4 o;
float starry(vec3 d, float n, float much) {
  vec2 q = vec2(atan(d.x, -d.z), asin(clamp(d.y, -1.0, 1.0))) * n, id = floor(q), f = fract(q) - 0.5;
  float h = hash(id), own = hash(id + 7.3);
  if (h > much) return 0.0;
  vec2 off = f - 0.7 * (vec2(hash(id + 1.7), hash(id + 3.1)) - 0.5);
  float px = max(n * up.w * 2.0 / size.y * 0.9, 0.022);
  return exp(-dot(off, off) / (px * px)) * (0.15 + 1.6 * own * own * own * own) * (0.75 + 0.25 * sin(eye.w * (0.5 + own) + h * 90.0));
}
vec3 rich(vec3 c) { return max(mix(vec3(dot(c, vec3(0.35, 0.5, 0.15))), c * vec3(1.05, 0.90, 1.16), 1.38), 0.0); }  // (the eye sees a low sun's colours stronger than they are)
vec3 air(float t, float e) { return rich(textureLod(u_fall, vec2(t / 6.2832 + 0.5, sqrt(clamp(e, 0.0, 1.5708) / 1.5708)), 0.0).rgb); }
vec3 dome() { return 0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb + 0.30 * textureLod(u_fall, vec2(0.5, 0.45), 6.0).rgb; }  // (what the sky sends down)
vec3 stagelight(float x) { return (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(x + beat.x * 0.2)) * (0.75 + 0.45 * beat.y + 0.5 * sound.x) * rig.x + hot.rgb * rig.y * 0.9); }  // (a soft pulse: snow and sand throw it back over much of the picture)
// all that is above the ground in a direction: the air's light, stars, the planet, polar lights and clouds, the land and what grows
vec3 world(vec3 d, vec3 from) {
  float t = atan(d.x, -d.z), flat_ = max(length(d.xz), 1e-4), e = asin(clamp(d.y, -1.0, 1.0)), night = exp(-28.0 * dot(textureLod(u_fall, vec2(t / 6.2832 + 0.5, 0.5), 3.0).rgb, vec3(0.3, 0.6, 0.1)));
  vec3 c = air(t, e) + mix(above.rgb * 1.2, below.rgb * 0.6, smoothstep(0.0, 0.6, d.y)) * (0.35 + 0.65 * night), haze = mix(air(t, 0.05), air(t, 0.22), 0.35) + above.rgb * 0.7 + a.rgb * 0.006 * rig.x + u_day.rgb * vec3(0.55, 0.85, 1.20) * u_day.w * (0.07 + 0.34 * pow(max(dot(d, u_sun.xyz), 0.0), 9.0));
  float stars = u_ways.w * night * mix(0.45, 1.3, max(max(show.x, show.y), mood.w)) * (1.0 - 0.5 * mood.x * (1.0 - show.x)), orb = 0.0;
  // the planet
  if (u_orb.w > 0.0) {
    float b_ = dot(d, u_orb.xyz), q = b_ * b_ - 1.0 + u_orb.w * u_orb.w; vec3 pole = normalize(vec3(0.34, 0.90, 0.26));
    if (b_ > 0.0 && q > 0.0) {
      vec3 n = (d * (b_ - sqrt(q)) - u_orb.xyz) / u_orb.w, x_ = normalize(cross(pole, u_orb.xyz)); float lat = dot(n, pole), lon = atan(dot(n, x_), dot(n, cross(x_, pole))) + eye.w * 0.004, edge = smoothstep(0.0, 0.0012, q);
      vec2 w = textureLod(u_grain, vec2(lon * 0.16, lat * 0.5), 1.0).ba - 0.5; float bands = textureLod(u_grain, vec2(lon * 0.02 + w.x * 0.06, lat * 0.62 + w.y * 0.05), 0.0).b, storm = textureLod(u_grain, vec2(lon * 0.32, lat * 1.4) + w * 0.12, 0.0).a;
      float day_ = dot(n, u_sun.xyz), shade_ = smoothstep(-0.10, 0.55, day_), rim = pow(1.0 - max(-dot(n, d), 0.0), 3.0);
      vec3 skin = mix(u_orblit.rgb, mix(vec3(0.95, 0.85, 0.72), a.rgb, 0.35), smoothstep(0.30, 0.68, bands * 0.75 + storm * 0.25)) * (0.55 + 0.9 * storm);
      vec3 globe = skin * u_day.rgb * shade_ * 0.42 + mix(b.rgb, vec3(0.25, 0.5, 1.0), 0.5) * rim * (0.10 + 1.1 * smoothstep(-0.35, 0.4, day_));
      float polar = smoothstep(0.80, 0.86, abs(lat)) * smoothstep(0.97, 0.90, abs(lat)); globe += mix(vec3(0.05, 1.0, 0.45), lead.rgb, 0.4) * polar * (0.4 + storm) * smoothstep(0.35, -0.15, day_) * 0.9;  // (it has polar lights of its own)
      c = mix(c, globe, edge); orb = edge;
    }
    float down = dot(d, pole); vec3 at = d * (dot(u_orb.xyz, pole) / (abs(down) < 1e-4 ? 1e-4 : down)); float r = length(at - u_orb.xyz) / u_orb.w;
    if (u_orblit.w > 0.0 && dot(at, d) > 0.0 && r > 1.28 && r < 2.35 && (orb < 0.5 || dot(at, d) < b_)) {
      float bands = textureLod(u_grain, vec2(r * 0.55, 0.37), 0.0).b, gap = smoothstep(1.28, 1.36, r) * smoothstep(2.35, 2.2, r) * (1.0 - 0.85 * smoothstep(0.03, 0.0, abs(r - 1.95))), much = gap * smoothstep(0.28, 0.72, bands) * 0.85;
      vec3 off = at - u_orb.xyz; float away = dot(off, u_sun.xyz), dark = away < 0.0 && length(off - u_sun.xyz * away) < u_orb.w ? 0.06 : 1.0;
      c = mix(c, (mix(u_orblit.rgb, vec3(0.9, 0.82, 0.7), 0.5) * u_day.rgb * 0.30 + hot.rgb * 0.02) * dark, much); orb = max(orb, much);
    }
  }
  if (e > 0.0 && stars > 0.01) {
    float band = d.x * 0.62 + d.y * 0.7 + d.z * 0.35, milky = exp(-band * band * 14.0);
    float milk = textureLod(u_smoke, d * 1.3, 0.0).r * 0.6 + textureLod(u_smoke, d * 3.1, 0.0).r * 0.4;
    vec3 s = (milky * smoothstep(0.35, 0.8, milk) * 0.05 * mix(above.rgb * 8.0, hot.rgb, 0.4));
    s += mix(vec3(1.0, 0.86, 0.70), vec3(0.72, 0.84, 1.0), fract(milk * 23.0)) * (starry(d, 27.0, 0.035 + 0.05 * milky) + 0.50 * starry(d, 67.0, 0.04 + 0.16 * milky) + 0.30 * starry(d, 131.0, 0.03 + 0.42 * milky));
    if (u_fell.w > 0.0) { vec2 v = vec2(t, e) - u_fell.xy, w = vec2(0.93, -0.37) * sign(u_fell.z); float k = dot(v, -w), x = abs(dot(v, vec2(w.y, -w.x))); s += vec3(0.8, 0.92, 1.0) * u_fell.w * 3.0 * exp(-x * x * 1.2e6) * step(0.0, k) * exp(-k * 16.0); }
    c += s * stars * (1.0 - orb) * smoothstep(0.02, 0.2, d.y);
  }
  float to = dot(d, u_sun.xyz), off = acos(clamp(to, -1.0, 1.0)) / max(u_sun.w, 1e-3);
  if (u_day.w > 0.5) { if (off < 1.0) { float relief = textureLod(u_smoke, d * 21.0, 0.0).r; c += u_day.rgb * 5.0 * smoothstep(1.0, 0.94, off) * (0.55 + 0.75 * smoothstep(0.3, 0.7, relief)); } c += u_day.rgb * (0.9 * exp(-off * 0.55) + 0.10 * exp(-off * 0.10)) * step(1.0, off); }
  else c += u_day.rgb * (24.0 * smoothstep(1.0, 0.85, off) + 0.65 * exp(-max(off - 1.0, 0.0) * 0.55) + 0.12 * exp(-off * 0.09));
  vec4 over = textureLod(u_heaven, vec2(t / ${2 * ROUND} + 0.5, max(e, 0.002) / ${ROOF}), 0.0);
  if (e < ${ROOF}) c = c * (1.0 - over.a) + over.rgb * (1.0 - 0.9 * orb);
  // the land far off, in the light of now (fine_: which size of the pictures. Chosen here, as neighbours may see other things)
  float fine_ = max(log2(float(textureSize(u_far, 0).x) * 2.0 * up.w / (${(2 * ROUND).toFixed(2)} * size.y)), 0.0), shown = 1.0 - u_ways.x, rise = d.y / flat_;
  vec3 sky_ = dome() * 1.3 + above.rgb * 1.6 + below.rgb * 0.6 + lead.rgb * 0.012 * sound.w, sun_ = u_day.rgb * mix(3.0, 1.7, u_day.w);
  vec2 uv = vec2(t / ${2 * ROUND} + 0.5, (rise - ${LOW.toFixed(3)}) / ${(HIGH - LOW).toFixed(3)});
  if (uv.y < 1.0) {
    vec4 skin = textureLod(u_far, uv, fine_) * smoothstep(1.0, 0.97, uv.y), lit = textureLod(u_farlit, uv, fine_) * smoothstep(1.0, 0.97, uv.y);
    if (skin.a > 0.004) {
      skin.rgb /= skin.a; lit /= skin.a; float edge = lit.r * lit.r - 0.2, sees = smoothstep(edge - 0.006, edge + 0.022, u_sun.y / max(length(u_sun.xz), 0.05));
      vec3 lands = skin.rgb * skin.rgb * (sun_ * lit.g * sees + sky_ * lit.b * 1.5 + stagelight(t * 5.0) * 0.05 * lit.b * exp(-lit.a * 3.0));
      lands += skin.rgb * skin.rgb * vec3(1.0, 0.36, 0.30) * (1.0 - u_day.w) * u_ways.w * 0.55 * smoothstep(-0.06, 0.0, u_sun.y) * smoothstep(0.17, 0.05, u_sun.y) * smoothstep(0.10, 0.42, rise) * lit.b * (0.25 + lit.g);  // (the high snow glows before the sun reaches it)
      c = mix(c, mix(lands, haze, lit.a), skin.a * shown);
    }
  }
  // what grows near by, on its cylinder: the stage lights it from the middle, and the wind moves its tops
  vec2 w = from.xz - vec2(0.0, ${RING_AT}.0), g = d.xz; float A = dot(g, g), B = dot(w, g), k = (-B + sqrt(max(B * B - A * (dot(w, w) - ${RING * RING}.0), 0.0))) / A; vec3 at = from + d * k;
  float high = at.y / ${(RING * TALL).toFixed(2)}, turn = atan(at.x, -(at.z - ${RING_AT}.0));
  if (high > -0.02 && high < 0.98) {
    vec2 q = vec2(turn / ${2 * ROUND} + 0.5, high + 0.02); q.x += (textureLod(u_smoke, vec3(turn * 1.7, high * 0.9, eye.w * 0.045), 0.0).r - 0.5) * 0.0042 * smoothstep(0.02, 0.5, high) * size.z;
    vec4 skin = textureLod(u_near, q, fine_), lit = textureLod(u_nearlit, q, fine_);
    if (skin.a > 0.004) {
      skin.rgb /= skin.a; lit /= skin.a; vec3 root = skin.rgb * skin.rgb; float sees = smoothstep(-0.01, 0.05, u_sun.y + 0.02 * high), foot = exp(-high * 2.2);
      vec3 grows = root * (sun_ * lit.g * sees * 1.2 + sky_ * lit.b * 1.4 + stagelight(turn * 6.0) * lit.r * lit.b * (0.40 + 0.9 * foot)) + (lit.b > 0.985 ? root * 1.6 * (0.35 + 1.4 * beat.y + 0.8 * sound.x) : vec3(0.0));
      c = mix(c, mix(grows, haze, lit.a), skin.a * shown);
    }
  }
  return mix(c, mix(c, haze, exp(-max(e, 0.0) * 7.0)), u_ways.x);
}
float spread;                   // (how many metres of ground a pixel covers)
vec4 grains(vec2 q, float scale) { return textureLod(u_grain, q, log2(max(spread * scale * 512.0, 1e-4))); }
float wavy(float k) { return 1.0 / (1.0 + k * 0.012); }
void main() {
  vec2 p = gl_FragCoord.xy / size.xy * 2.0 - 1.0;
  vec3 d = normalize(ahead.xyz + right.xyz * p.x * right.w + up.xyz * p.y * up.w), c;
  if (eye.y < 0.0) d.y = max(abs(d.y), 1e-3);                                               // (seen in the floor there is only what is above it)
  float k = d.y < -1e-3 ? eye.y / -d.y : 1e5;
  vec3 g = eye.xyz + d * k;
  spread = k * 2.0 * up.w / size.y / sqrt(max(abs(d.y), 0.03));
  // where the ground ends and the water begins: a shore that waves run up, or the deck's edge
  float calm = show.y, shore = -1.0, kind = u_ways.y, water = u_ways.z, foam = 0.0, wetted = 0.0;
  if (k < 1e4 && water > 0.5) {
    if (water < 1.5) { float n = textureLod(u_grain, g.xz * 0.006, 0.0).b - 0.5, run = sin(eye.w * 0.42 + 7.0 * n) * 1.6 + sin(eye.w * 0.27 + 2.0) * 1.0; shore = -g.z * 0.80 + g.x * 0.46 - 53.0 + 16.0 * n; wetted = smoothstep(-6.5, -1.0, shore); shore += run; }
    else shore = max(abs(g.x) - 47.0, -g.z - 56.0);
    shore = clamp(shore, -40.0, 400.0);
  }
  bool wet_ = shore > 0.0;
  if (k > 190.0 && !wet_) c = world(d, eye.xyz);
  else {
    float mask = wet_ ? 1.0 : calm, s = wavy(k);
    vec4 g1 = grains(g.xz * 0.043, 0.043), g2 = grains(g.xz * vec2(0.29, 0.31) + 0.37, 0.29);
    vec2 uv = gl_FragCoord.xy / size.xy, slope;
    if (mask > 0.5) {                                                                       // (water: three sizes of waves that cross)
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
      c = mix(c, world(vec3(d.x, 0.004, d.z), eye.xyz), smoothstep(250.0, 1500.0, k) * 0.85);
    } else {
      // the ground, by its kind: how it lies, what it is like, where it is wet
      float near_ = exp(-k * 0.03), puddle, bump = 0.5, spark = 0.0; vec3 root = u_soil.rgb;
      slope = (g1.rg + 0.7 * near_ * g2.rg - 0.5 - 0.35 * near_) * 1.6;
      if (kind < 0.5) { root *= 0.55 + 0.9 * g2.b; puddle = smoothstep(0.50, 0.60, g1.b + 0.10 * (g2.a - 0.5)); }                                      // (trodden grass and earth)
      else if (kind < 1.5) { float wind = g.x * 0.5 + g.z * 0.9 + 7.0 * g1.b, r_ = cos(wind * 7.0) * near_ * smoothstep(0.38, 0.55, g1.a); slope += vec2(0.30, 0.55) * r_; slope += (grains(g.xz * 1.3, 1.3).rg - 0.5) * 2.2 * near_; root *= 0.80 + 0.35 * g2.b; puddle = wetted; root *= 1.0 - 0.45 * wetted; }   // (sand: ripples and footprints)
      else if (kind < 2.5) { slope += (grains(g.xz * 0.8, 0.8).rg - 0.5) * 2.0 * near_; root *= 0.86 + 0.24 * g2.b; puddle = smoothstep(0.58, 0.66, g1.b) * 0.8; root = mix(root, vec3(0.08, 0.13, 0.17), puddle); spark = step(0.9965, hash(floor(g.xz * 26.0))) * near_ * smoothstep(0.0, 0.5, sin(hash(floor(g.xz * 26.0) + 3.0) * 60.0 + eye.x * 9.0 + eye.z * 7.0)); }   // (snow, ice where it is blown clear)
      else if (kind < 3.5) { vec2 cell = g.xz * 0.17, i_ = floor(cell), f_ = fract(cell) - 0.5; float w_ = 0.12 + 0.30 * hash(i_), r_ = length(f_ - 0.3 * (vec2(hash(i_ + 2.0), hash(i_ + 5.0)) - 0.5)) / w_; if (hash(i_ + 9.0) < 0.55 && r_ < 1.6) { float h_ = r_ < 1.0 ? 1.1 * r_ : -1.4 * exp(-(r_ - 1.0) * 6.0); slope += normalize(f_ + 1e-4) * h_ * 0.9; root *= r_ < 1.0 ? 0.80 : 1.12; } root *= 0.7 + 0.6 * g2.b; puddle = 0.0; slope += (grains(g.xz * 0.9, 0.9).rg - 0.5) * 1.8 * near_; }   // (dust and small craters)
      else { float plank = fract(g.x * 1.6), row_ = floor(g.x * 1.6), seam = smoothstep(0.0, 0.05, plank) * smoothstep(1.0, 0.95, plank), end_ = fract(g.z * 0.22 + hash(vec2(row_, 1.0))); root *= (0.65 + 0.7 * hash(vec2(row_, floor(g.z * 0.22 + hash(vec2(row_, 1.0)))))) * (0.75 + 0.5 * grains(vec2(g.x * 1.1, g.z * 0.05), 1.1).b) * mix(1.0, seam * smoothstep(0.0, 0.012, end_), near_); puddle = smoothstep(0.45, 0.62, g1.b) * 0.8 + 0.2; slope *= 0.25; }   // (a deck of planks)
      puddle = mix(puddle, 0.4 * u_soil.w, smoothstep(30.0, 60.0, k)) * u_soil.w;
      vec3 n = normalize(vec3(-slope.x, 1.6, -slope.y) * vec3(1.0 - 0.9 * puddle, 1.0, 1.0 - 0.9 * puddle)), toward = normalize(vec3(-g.x * 0.5, 9.0, -${STAGE}.0 - g.z));
      vec2 bend = slope * vec2(0.010, 0.03) * (1.15 - puddle) * smoothstep(0.0, 0.10, -d.y);
      vec3 seen = vec3(0.0); for (int i = -2; i <= 2; i++) seen += textureLod(u_mirror, uv + bend + vec2(0.0, float(i) * mix(0.030, 0.006, puddle)), mix(3.6, 0.6, puddle)).rgb * (3.0 - abs(float(i))) / 9.0;  // (rough ground stretches what it mirrors)
      float grazing = mix(0.10, 1.0, pow(1.0 - clamp(-d.y, 0.0, 1.0), 4.0)), front = exp(-max(g.z + ${STAGE - 4}.0, 0.0) * 0.045) * smoothstep(-${STAGE + 14}.0, -${STAGE - 2}.0, g.z) * exp(-g.x * g.x * 0.0011), lies = clamp(dot(n, toward) * 1.5, 0.0, 1.6);
      vec3 sky_ = dome() * 1.3 + above.rgb * 2.0;
      vec3 sunny = u_day.rgb * clamp(dot(n, normalize(vec3(u_sun.x, max(u_sun.y, 0.03) + 0.05, u_sun.z))) * 1.3, 0.0, 1.0) * smoothstep(0.0, 0.05, u_sun.y);
      vec3 lit = stagelight(g.x * 0.09) * front * lies * 0.34 + pooled(g, n) * mix(2.2, 1.1, smoothstep(0.12, 0.45, u_soil.g)) + sky_ * (0.6 + 0.4 * n.y) + sunny;
      c = root * (1.0 - 0.45 * puddle) * lit + seen * grazing * mix(0.5 * (0.4 + u_soil.w), 1.6, puddle) + spark * (stagelight(g.x * 0.09) + sky_ * 6.0 + u_day.rgb) * 1.5;
      if (k > 62.0) c = mix(c, world(d, eye.xyz), smoothstep(62.0, 150.0, k));
      else c = mix(c, air(atan(d.x, -d.z), 0.08) + above.rgb * 0.7 + a.rgb * 0.006 * rig.x, 1.0 - exp(-k * 0.0035));
    }
  }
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
  v_light = (u_mote.x < 1.5 ? mix(vec3(0.75, 1.0, 0.25), lead.rgb, 0.25) * 2.2 * pow(max(sin(t * (0.5 + 0.9 * s) + s * 90.0), 0.0), 6.0) : u_mote.x < 2.5 ? (wash * 0.5 + u_day.rgb * 0.5 + 0.05) : (wash * 0.35 + u_day.rgb * 0.9) * (0.5 + 0.5 * sin(t * (1.0 + 2.0 * s) + s * 50.0))) * much * u_mote.y;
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
  const tuft = (at, r, n, size, skin, { flat = 0.8, dark = 0.35 } = {}) => {  // a cloud of leaves
    for (let i = 0; i < n; i++) {
      const a = chance() * TAU, y = chance() * 1.7 - 0.7, w = Math.sqrt(Math.max(1 - Math.min(y * y, 1), 0)), n_ = one([Math.cos(a) * w, y, Math.sin(a) * w]), d = r * (0.62 + 0.38 * Math.sqrt(chance()));
      const p = [at[0] + n_[0] * d, at[1] + n_[1] * d * flat, at[2] + n_[2] * d], way = one([n_[0] + between(-0.9, 0.9), n_[1] * 0.6 + between(-0.8, 0.4), n_[2] + between(-0.9, 0.9)]).map((v) => v * size * between(0.7, 1.4));
      blade(small, p, size * 0.30, way, 0.15, tint(skin, 0.35), LEAF, n_, mix(dark, 1, clamp(0.5 + 0.6 * n_[1] + 0.25 * (d / r - 0.8))));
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
    blade(long_, [x, -0.3, z], 0.014 * h, [0, h * 0.90, 0], 0, [0.075, 0.055, 0.042], ROUNDED, [0, 0, 1], 0.5);
    const rows_ = Math.round(12 + h * 0.95), wide = between(0.17, 0.24) * h, skin = [0.022, 0.048, 0.026];
    for (let r = 0; r < rows_; r++) {
      const k = 1 - (1 - r / rows_) ** 1.22, y = h * mix(0.07, 0.985, k), l = Math.max(wide * (1 - k) ** 0.90, 0.015 * h) * between(0.86, 1.1), n = k > 0.85 ? 5 : 8;
      for (let i = 0; i < n; i++) { const a = r * 2.4 + (i / n) * TAU + between(-0.2, 0.2), white = snow && chance() < snow ? between(0.45, 0.95) : 0, s = tint(skin, 0.3).map((v, c) => mix(v, [0.72, 0.79, 0.88][c], white)); blade(long_, [x, y, z], 0.34 * l + 0.05, [Math.cos(a) * l, l * mix(-0.12, 0.85, k ** 4), Math.sin(a) * l], 0.16, s, NEEDLES, [Math.cos(a) * 0.7, white ? 0.9 : 0.4, Math.sin(a) * 0.7], mix(0.55, 1, k)); }
    }
    blade(small, [x, h * 0.88, z], 0.007 * h, [0, h * 0.15, 0], 0, skin, WHOLE, [0, 1, 0], 1);
  };
  const tree = (x, z, h, r, skin, { leaves = 900, size = 0.75, vines = 0, bare = 0.42 } = {}) => {
    const lean = [between(-0.06, 0.06) * h, h * 0.78, between(-0.06, 0.06) * h], bark = tint([0.085, 0.066, 0.050], 0.25);
    blade(long_, [x, -0.4, z], 0.022 * h, lean, 0, bark, ROUNDED, [0, 0, 1], 0.7);
    const crowns = 6 + Math.floor(chance() * 4);
    for (let i = 0; i < crowns; i++) {
      const a = i * 2.4 + chance(), d = i ? r * between(0.38, 0.72) : 0, from = [x + lean[0] * bare, h * 0.78 * between(bare, 0.75), z + lean[2] * bare], at = [x + lean[0] + Math.cos(a) * d, h * mix(0.70, 0.90, i ? chance() : 1), z + lean[2] + Math.sin(a) * d];
      blade(long_, from, 0.010 * h, at.map((v, k) => v - from[k]), -0.06, bark, ROUNDED, [0, 0, 1], 0.5);
      tuft(at, r * between(0.36, 0.52), Math.round(leaves / crowns), size, skin, { flat: 0.68 });
      for (let v = 0; v < vines; v++) { const b = chance() * TAU, w = r * between(0.2, 0.45), long = between(0.25, 0.62) * h; blade(long_, [at[0] + Math.cos(b) * w, at[1], at[2] + Math.sin(b) * w], 0.045, [between(-0.6, 0.6), -long, between(-0.6, 0.6)], 0, [0.05, 0.075, 0.025], ROUNDED, [0, 0, 1], 0.7); for (let l = 0; l < 7; l++) blade(small, [at[0] + Math.cos(b) * w, at[1] - long * chance(), at[2] + Math.sin(b) * w], 0.12, [between(-0.4, 0.4), -0.35, between(-0.4, 0.4)], 0.2, tint(skin, 0.3), LEAF, [0, 0.4, 0.6], 0.8); }
    }
  };
  const fern = (x, z, size, skin = [0.050, 0.095, 0.022]) => { for (let i = 0; i < 11; i++) { const a = i * 2.4, l = size * between(0.8, 1.2), up = between(0.5, 1.15); blade(long_, [x, 0, z], 0.20 * l, [Math.cos(a) * Math.cos(up) * l, Math.sin(up) * l, Math.sin(a) * Math.cos(up) * l], 0.42, tint(skin, 0.35), FEATHER, [0, 0.8, 0.3], 0.75); } };
  const grass = (x, z, size, skin, n = 14) => { for (let i = 0; i < n; i++) blade(small, [x + between(-0.6, 0.6) * size, -0.1, z + between(-0.6, 0.6) * size], 0.035 * size, [between(-0.5, 0.5) * size, size * between(0.6, 1.2), between(-0.5, 0.5) * size], 0.25, tint(skin, 0.3), WHOLE, [0, 0.7, 0.5], 0.8); };
  const cactus = (x, z, h) => {
    const skin = tint([0.075, 0.115, 0.055], 0.2), column = (at, r, way) => { for (const k of [-1, 0, 1]) blade(long_, [at[0] + k * r * 0.45, at[1], at[2] + (k ? 0 : 0.1)], r * (k ? 0.55 : 0.75), way, 0, skin.map((v) => v * (k ? 0.82 : 1.1)), ROUNDED, [k * 0.5, 0, 1], 0.9); };
    column([x, -0.2, z], 0.42, [0, h, 0]);
    for (let i = 0, n = Math.floor(chance() * 3.6); i < n; i++) { const s = i % 2 ? 1 : -1, y = h * between(0.35, 0.6), out = between(0.9, 1.4); blade(long_, [x, y, z], 0.30, [s * out, 0.35, 0], 0.1, skin, ROUNDED, [0, 0, 1], 0.8); column([x + s * out, y + 0.05, z], 0.30, [0, h * between(0.22, 0.42), 0]); }
  };
  const crystal = (x, z, h) => { for (let i = 0, n = 4 + Math.floor(chance() * 5); i < n; i++) { const a = chance() * TAU, w = i ? between(0.2, 0.75) : 0.08, l = h * (i ? between(0.3, 0.75) : 1); blade(long_, [x + Math.cos(a) * w, -0.3, z + Math.sin(a) * w], 0.085 * l, [Math.cos(a) * w * l * 0.7, l, Math.sin(a) * w * l * 0.3], 0, [chance(), between(0.25, 0.9), 0.5], GLOWING); } };
  const lamp = (x, z, h, skin) => { blade(long_, [x, 0, z], 0.05, [0, h, 0], 0, [0.06, 0.045, 0.035], ROUNDED, [0, 0, 1], 0.9); blade(small, [x, h, z], 0.16, [0, 0.65, 0], 0, skin, GLOWING); };
  // places around the crowd, never among it or before the stage: `n` of them between two distances from the ring's middle
  const around = function* (n, near, far, plant, { from = -1.55, to = 1.55, gap = 0 } = {}) { for (let i = 0; i < n; i++) { if (i % 5 === 4) yield; const a = mix(from, to, (i + chance()) / n); if (Math.abs(a) < gap) continue; const d = mix(near, far, chance()) + (Math.abs(a) < 0.62 ? 6 : 0); plant(Math.sin(a) * d, RING_AT - Math.cos(a) * d, a, d); } };
  return { long_, small, between, palm, fir, tree, tuft, fern, grass, cactus, crystal, lamp, around, chance };
};

// ---- the places. land, mist (how thick at the ground, over how many metres it thins, how far you see), the sun's or
// moon's way (radians to the right of the stage) and height in degrees at the song's first and last moment, its light,
// the air (how much each colour is scattered, how bright, how hazy), and how much there is of what the sky holds
const SAND = 1, SNOW = 2, DUST = 3, DECK = 4;
export const PLACES = {
  meadow: { land: "meadow", mist: [0.0011, 26, 9000], air: 0.35, sun: { way: 0.62, from: 15, to: 21, moon: true, light: [0.13, 0.155, 0.20], size: 0.020 }, sky: [1, 1, 1, 1.5, 1.2], stars: 1, aurora: 0.75, clouds: 0.30, soil: [0.040, 0.047, 0.030, 1], mote: [1, 0.55, 0.3],
    grow: function* (g, much) { yield* g.around(Math.round(46 * much), 66, 112, (x, z) => g.tree(x, z, g.between(15, 27), g.between(6, 10), [0.052, 0.078, 0.022], { leaves: Math.round(620 * much), size: 0.85 }), { gap: 0.10 }); yield; yield* g.around(Math.round(60 * much), 62, 80, (x, z) => g.tuft([x, 0.7, z], g.between(1.2, 2.4), 90, 0.5, [0.050, 0.070, 0.022])); } },
  mountains: { land: "alps", mist: [0.00022, 170, 26000], air: 0.08, sun: { way: 0.52, from: -2.6, to: 8.0, light: [1.0, 0.94, 0.86], size: 0.011 }, sky: [1, 1, 1, 7.5, 1.4], stars: 1, aurora: 0.85, clouds: 0.50, soil: [0.045, 0.052, 0.030, 0.8], mote: [3, 0.5, 0.5],
    grow: function* (g, much) { yield* g.around(Math.round(44 * much), 60, 104, (x, z) => g.fir(x, z, g.between(20, 42)), { gap: 0.40 }); yield; yield* g.around(Math.round(30 * much), 62, 80, (x, z) => g.fir(x, z, g.between(7, 16)), { gap: 0.36 }); } },
  jungle: { land: "jungle", mist: [0.0034, 60, 7000], air: 0.75, sun: { way: -0.58, from: 13, to: 22, moon: true, light: [0.19, 0.23, 0.24], size: 0.030 }, sky: [0.8, 1.05, 0.95, 2.4, 1.8], stars: 0.9, aurora: 0.65, clouds: 0.34, soil: [0.032, 0.040, 0.020, 1], mote: [1, 1, 0.2],
    grow: function* (g, much) {
      yield* g.around(Math.round(26 * much), 72, 108, (x, z) => g.tree(x, z, g.between(28, 47), g.between(9, 15), [0.040, 0.078, 0.020], { leaves: Math.round(1300 * much), size: 1.15, vines: 3, bare: 0.55 }), { gap: 0.12 }); yield;
      yield* g.around(Math.round(30 * much), 62, 92, (x, z) => g.palm(x, z, g.between(14, 29), g.between(-4, 4), [0.050, 0.105, 0.028]), { gap: 0.3 }); yield;
      yield* g.around(Math.round(90 * much), 60, 82, (x, z) => g.fern(x, z, g.between(2, 4.6))); yield;
      yield* g.around(Math.round(70 * much), 61, 84, (x, z) => g.tuft([x, 1.2, z], g.between(1.6, 3.6), 110, 0.8, [0.036, 0.074, 0.018])); yield;
      yield* g.around(Math.round(40 * much), 58, 66, (x, z) => { for (let i = 0; i < 4; i++) g.lamp(x + g.between(-1, 1), z + g.between(-1, 1), g.between(0.15, 0.7), [0.10, 0.85, 0.62]); });
    } },
  beach: { land: "isles", mist: [0.00016, 160, 24000], air: 0.12, sun: { way: 0.52, from: 7.5, to: -4.2, light: [1.0, 0.92, 0.82], size: 0.012 }, sky: [1.0, 0.92, 0.95, 7.0, 2.6], stars: 1, aurora: 0.60, clouds: 0.48, water: 1, soil: [0.27, 0.20, 0.135, 0.55], deep: [0.010, 0.055, 0.065, 0.55], ground: SAND, mote: [0, 0, 0],
    grow: function* (g, much) {
      yield* g.around(Math.round(26 * much), 58, 100, (x, z) => g.palm(x, z, g.between(14, 31), g.between(1, 9)), { from: -1.6, to: -0.46 }); yield;
      yield* g.around(7, 60, 74, (x, z) => g.palm(x, z, g.between(14, 25), g.between(-8, -2)), { from: 0.92, to: 1.65 }); yield;
      yield* g.around(Math.round(40 * much), 60, 96, (x, z) => g.fern(x, z, g.between(1.6, 3.4), [0.07, 0.11, 0.035]), { from: -1.6, to: -0.60 });
      yield* g.around(Math.round(46 * much), 64, 100, (x, z) => g.tuft([x, 0.8, z], g.between(1.2, 2.6), 90, 0.6, [0.055, 0.090, 0.028]), { from: -1.6, to: -0.62 }); yield;
      yield* g.around(12, 57, 61, (x, z) => g.lamp(x, z, g.between(1.9, 2.4), [1.0, 0.42, 0.10]), { from: -1.5, to: -0.56 });
    } },
  ocean: { land: "isles", seed: 1, mist: [0.00032, 200, 22000], air: 0.18, sun: { way: -0.55, from: 9, to: 17, moon: true, light: [0.18, 0.21, 0.26], size: 0.028 }, sky: [0.9, 1, 1.05, 2.0, 1.3], stars: 1, aurora: 0.95, clouds: 0.46, water: 2, soil: [0.115, 0.080, 0.055, 0.85], deep: [0.006, 0.030, 0.048, 1.0], ground: DECK, mote: [0, 0, 0] },
  desert: { land: "desert", mist: [0.00007, 150, 38000], air: 0.06, sun: { way: -0.66, from: 4.2, to: -5.5, light: [1.0, 0.90, 0.78], size: 0.011 }, sky: [1.0, 0.95, 0.9, 7.0, 2.4], stars: 1.25, aurora: 0.55, clouds: 0.30, soil: [0.27, 0.165, 0.090, 0.06], ground: SAND, mote: [3, 0.8, 1.4],
    grow: function* (g, much) { yield* g.around(Math.round(26 * much), 58, 104, (x, z) => g.cactus(x, z, g.between(5, 15)), { gap: 0.40 }); yield; yield* g.around(Math.round(120 * much), 56, 92, (x, z) => g.grass(x, z, g.between(0.7, 1.7), [0.22, 0.17, 0.075], 18)); yield; yield* g.around(Math.round(40 * much), 58, 90, (x, z) => g.tuft([x, 0.5, z], g.between(0.7, 1.4), 70, 0.4, [0.13, 0.125, 0.065])); } },
  winter: { land: "winter", mist: [0.00070, 140, 24000], air: 0.35, sun: { way: 0.66, from: 11, to: 19, moon: true, light: [0.21, 0.25, 0.32], size: 0.021 }, sky: [1, 1, 1.05, 2.0, 1.0], stars: 1.15, aurora: 1.35, clouds: 0.20, soil: [0.34, 0.385, 0.45, 0.4], ground: SNOW, mote: [2, 1, 0.7],
    grow: function* (g, much) { yield* g.around(Math.round(52 * much), 58, 106, (x, z) => g.fir(x, z, g.between(18, 40), 0.62), { gap: 0.40 }); yield; yield* g.around(Math.round(34 * much), 57, 76, (x, z) => g.fir(x, z, g.between(6, 15), 0.75), { gap: 0.36 }); } },
  space: { land: "moon", mist: [0, 100, 1e7], air: 0, sun: { way: -0.95, from: 21, to: 27, light: [0.95, 0.92, 0.88], size: 0.008 }, sky: [1, 1, 1, 0, 0], stars: 2.4, aurora: 0.40, clouds: 0, nebula: 0.55, orb: { way: 0.60, high: 23, size: 0.23, skin: [0.62, 0.42, 0.30], ring: 1 }, soil: [0.115, 0.112, 0.112, 0.25], ground: DUST, mote: [0, 0, 0],
    grow: function* (g, much) { yield* g.around(Math.round(46 * much), 58, 100, (x, z) => g.crystal(x, z, g.between(1.6, 9.5)), { gap: 0.34 }); } },
};
// where a song is danced to when nobody chose a place, by the kind of show it wants
export const SUITS = {
  hard: ["desert", "winter", "space", "meadow", "mountains"], rave: ["mountains", "beach", "space", "winter", "meadow"], techno: ["ocean", "space", "desert", "meadow", "winter"], psy: ["jungle", "space", "desert", "mountains", "jungle"],
  dance: ["beach", "mountains", "jungle", "ocean", "meadow"], bass: ["jungle", "space", "winter", "desert", "ocean"], rock: ["meadow", "desert", "mountains", "winter", "ocean"], calm: ["mountains", "winter", "ocean", "beach", "jungle"],
};

export const dressed = (HEAD, SOUND, POOLED, STAGE) => { const { heaven, sky, mote } = live(HEAD, SOUND, POOLED, STAGE); return { heaven, sky, mote, grain: [FULL, GRAIN], slope: [FULL, SLOPE], vista: [FULL, VISTA], plant: [PLANT, PLANT_LIGHT], halve: [FULL, HALVE], fall: [FULL, FALL] }; };

const UNITS = { u_land_: 16, u_fall: 17, u_heaven: 18, u_far: 19, u_farlit: 20, u_near: 21, u_nearlit: 22, u_grain: 23, u_one: 24, u_two: 25 };
export const landing = (id) => [FULL, LAND(id)];  // (a land's program)
// the scenery: it makes the places' pictures and hands them to the shaders. program: the festival's own
export const scenery = (kit, program, SHADERS) => {
  const { gl } = kit, D = Object.fromEntries(Object.entries(SHADERS).map(([name, code]) => { const d = program(...code); for (const [u, unit] of Object.entries(UNITS)) if (d.at[u]) gl.uniform1i(d.at[u], unit); return [name, d]; }));
  const WIDE = kit.canvas.width * (globalThis.devicePixelRatio > 1.4 ? 1 : 1.4) > 1500 ? 4096 : 2048, MOST = gl.getParameter(gl.MAX_TEXTURE_SIZE);
  let across = Math.min(WIDE, MOST), tall = across / 4, light = false;  // (light: the low performance mode, for the next place that is made)
  const lands = {}, landed = (id) => (lands[id] ??= (() => { const code = landing(id); if (!kit.begin(...code)) return null; return program(...code); })() || undefined);  // (each land's program is built when it is needed, beside the picture)
  const sheet = (unit, w, h, { wide = false, mips = false, depth = false, repeat = false, full: exact = false } = {}) => {
    const s = { unit, w, h, texture: gl.createTexture(), buffer: gl.createFramebuffer(), depth: null };
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, s.texture);
    gl.texStorage2D(gl.TEXTURE_2D, mips ? Math.floor(Math.log2(Math.max(w, h))) + 1 : 1, exact ? gl.RGBA32F : wide && kit.wide() ? gl.RGBA16F : gl.RGBA8, w, h);
    for (const [key, value] of exact ? [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST]] : [[gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, repeat ? gl.REPEAT : gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, s.texture, 0);
    if (depth) { s.depth = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, s.depth); gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, s.depth); }
    return s;
  };
  const both = (one, two) => { gl.bindFramebuffer(gl.FRAMEBUFFER, one.buffer); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT1, gl.TEXTURE_2D, two.texture, 0); gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1]); return one; };
  const away = (s) => { if (!s) return; gl.deleteTexture(s.texture); gl.deleteFramebuffer(s.buffer); if (s.depth) gl.deleteRenderbuffer(s.depth); };
  const bind = (s, t = s.texture) => { gl.activeTexture(gl.TEXTURE0 + s.unit); gl.bindTexture(gl.TEXTURE_2D, t); };
  const full = () => { gl.bindVertexArray(null); gl.drawArrays(gl.TRIANGLES, 0, 3); };
  const fall = sheet(17, 256, 96, { wide: true, mips: true }), heaven = sheet(18, 1024, 320, { wide: true }), grain = sheet(23, 512, 512, { mips: true, repeat: true });
  let far = null, farLit = null, near = null, nearLit = null;
  gl.disable(gl.BLEND);
  gl.bindFramebuffer(gl.FRAMEBUFFER, grain.buffer); gl.viewport(0, 0, 512, 512); gl.useProgram(D.grain.p); full(); bind(grain); gl.generateMipmap(gl.TEXTURE_2D);
  const sheets = () => {
    const width = Math.min(light ? 2048 : WIDE, MOST);
    if (far && width !== across) { for (const s of [far, farLit, near, nearLit]) away(s); far = null; }
    if (far) return;
    across = width; tall = across / 4;
    far = sheet(19, across, tall, { mips: true }); farLit = sheet(20, across, tall, { mips: true }); near = sheet(21, across, tall, { mips: true }); nearLit = sheet(22, across, tall, { mips: true });
    for (const [one, two] of [[far, farLit], [near, nearLit]]) { gl.viewport(0, 0, across, tall); both(one, two); gl.clearBufferfv(gl.COLOR, 0, [0, 0, 0, 0]); gl.clearBufferfv(gl.COLOR, 1, [0, 0, 0, 0]); }
  };
  const grids = {}, corners = (n) => (grids[n] ??= (() => { const list = []; for (let i = 0; i < n; i++) { const a = i / n, b = (i + 1) / n; list.push(a, -1, b, -1, b, 1, a, -1, b, 1, a, 1); } const buffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(list), gl.STATIC_DRAW); return { buffer, n: 6 * n }; })());
  const planted = (list, pieces) => {
    const vao = gl.createVertexArray(), buffer = gl.createBuffer(), shape = corners(pieces), p = D.plant.p;
    gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, shape.buffer); const at = gl.getAttribLocation(p, "a_corner"); gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(list), gl.STATIC_DRAW);
    ["a_root", "a_way", "a_skin", "a_out"].forEach((name, k) => { const loc = gl.getAttribLocation(p, name); if (loc < 0) return; gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 4, gl.FLOAT, false, 64, 16 * k); gl.vertexAttribDivisor(loc, 1); });
    gl.bindVertexArray(null);
    return { vao, buffer, n: shape.n, count: list.length / 16 };
  };
  // makes a place's pictures: one step each time it is asked, none longer than a few milliseconds
  const brief = [];  // (the sheets that only the making needs)
  function* make(place, much) {
    const { mist, sun, land } = place, id = LANDS[land], ways = [Math.sin(sun.way), -Math.cos(sun.way)];
    sheets();
    yield;
    let land_; while (!(land_ = landed(id))) yield;
    const heights = brief[0] = sheet(24, across / 2, 1024, { full: !!gl.getExtension("EXT_color_buffer_float"), wide: true }), relief = brief[1] = sheet(16, across / 2, 1024, { wide: true }), ROWS = 64;
    for (let y = 0; y < 1024; y += ROWS) { gl.bindFramebuffer(gl.FRAMEBUFFER, heights.buffer); gl.viewport(0, y, relief.w, ROWS); gl.useProgram(land_.p); gl.uniform4f(land_.at.u_tile, 0, 0, relief.w, 1024); full(); yield; }
    bind(heights); gl.bindFramebuffer(gl.FRAMEBUFFER, relief.buffer); gl.viewport(0, 0, relief.w, 1024); gl.useProgram(D.slope.p); full(); yield;
    away(heights);
    bind(relief);
    const COLS = across / 32;
    for (let x = 0; x < across; x += COLS) for (let y = 0; y < 2; y++) {
      both(far, farLit); gl.viewport(x, y * tall / 2, COLS, tall / 2); gl.useProgram(D.vista.p); bind(relief);
      gl.uniform1f(D.vista.at.u_land, id); gl.uniform4f(D.vista.at.u_tile, 0, 0, across, tall); gl.uniform4f(D.vista.at.u_mist, ...mist, 0); gl.uniform2f(D.vista.at.u_sun, ...ways);
      full(); yield;
    }
    away(relief);
    both(near, nearLit); gl.viewport(0, 0, across, tall); gl.clearBufferfv(gl.COLOR, 0, [0, 0, 0, 0]); gl.clearBufferfv(gl.COLOR, 1, [0, 0, 0, 0]);
    if (place.grow) {
      const g = garden(Math.random);
      for (const _ of place.grow(g, much)) yield;
      const parts = [planted(g.long_, PIECES), planted(g.small, 2)]; yield;
      const TILE = tall, big = brief[2] = sheet(24, 2 * TILE, 2 * TILE, { mips: false, depth: true }), bigLit = brief[3] = sheet(25, 2 * TILE, 2 * TILE, {});
      for (let i = 0; i < 4; i++) {
        for (let k = 0; k < 2; k++) {
          both(big, bigLit); gl.viewport(0, 0, 2 * TILE, 2 * TILE);
          if (!k) { gl.clearBufferfv(gl.COLOR, 0, [0, 0, 0, 0]); gl.clearBufferfv(gl.COLOR, 1, [0, 0, 0, 0]); gl.clearBufferfv(gl.DEPTH, 0, [1]); }
          gl.enable(gl.DEPTH_TEST); gl.useProgram(D.plant.p); gl.uniform4f(D.plant.at.u_part, i / 4, 0, 1 / 4, 1); gl.uniform2f(D.plant.at.u_sun, ...ways); gl.uniform1f(D.plant.at.u_aired, place.air);
          gl.bindVertexArray(parts[k].vao); if (parts[k].count) gl.drawArraysInstanced(gl.TRIANGLES, 0, parts[k].n, parts[k].count);
          gl.disable(gl.DEPTH_TEST); gl.bindVertexArray(null); yield;
        }
        both(near, nearLit); gl.viewport(i * TILE, 0, TILE, TILE); gl.useProgram(D.halve.p); bind(big); bind(bigLit); gl.uniform4f(D.halve.at.u_tile, i * TILE, 0, TILE, TILE); full(); yield;
      }
      away(big); away(bigLit); for (const part of parts) { gl.deleteVertexArray(part.vao); gl.deleteBuffer(part.buffer); }
    }
    for (const s of [far, farLit, near, nearLit]) { bind(s); gl.generateMipmap(gl.TEXTURE_2D); yield; }
  }
  let part = 0, name = "", place = PLACES.meadow, next = "", making = null, veil = 1, high = 0, fell = -9, fellAt = [0, 0, 1], nextFall = 6, aurora = 0;
  const sun = new Float32Array(4), day = new Float32Array(4), over = new Float32Array(4), last = [9, ""];
  const set = (at) => {
    const p = place, soil = p.soil, deep = p.deep || [0.01, 0.02, 0.03, 0.5], orb = p.orb;
    if (at.u_sun) gl.uniform4fv(at.u_sun, sun); if (at.u_day) gl.uniform4fv(at.u_day, day);
    if (at.u_ways) gl.uniform4f(at.u_ways, far ? ease(veil) : 1, p.ground || 0, p.water || 0, p.stars);
    if (at.u_soil) gl.uniform4fv(at.u_soil, soil); if (at.u_deep) gl.uniform4fv(at.u_deep, deep);
    if (at.u_orb) { const h = orb ? (orb.high * Math.PI) / 180 : 0; gl.uniform4f(at.u_orb, orb ? Math.sin(orb.way) * Math.cos(h) : 0, Math.sin(h), orb ? -Math.cos(orb.way) * Math.cos(h) : 1, orb ? orb.size : 0); gl.uniform4f(at.u_orblit, ...(orb ? orb.skin : [0, 0, 0]), orb ? orb.ring : 0); }
    if (at.u_fell) { const k = fell / 0.9, on = k > 0 && k < 1; gl.uniform4f(at.u_fell, fellAt[0] + fellAt[2] * 0.42 * k, fellAt[1] - 0.167 * k, fellAt[2], on ? Math.sin(Math.PI * k) : 0); }
  };
  return {
    D, sun, day, set,
    get name() { return name; }, get place() { return place; }, get shown() { return 1 - ease(veil); }, get busy() { return !!making || next !== name; },
    want(to) { if (PLACES[to]) next = to; },
    rest() { for (const s of [far, farLit, near, nearLit, ...(making ? brief : [])]) away(s); far = farLit = near = nearLit = making = null; name = ""; veil = 1; },  // (the large pictures' memory, while another theme shows)
    // a step of all that. done: how far the song is (0 to 1), lights: how strong its polar lights are, wind, much: how fine
    step(dt, { done, lights, much, still, light: low }) {
      light = !!low;
      gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST);
      if (next !== name && !making) {  // the mist comes, behind it the place changes, and it lifts again
        veil = name ? Math.min(veil + dt / 1.6, 1) : 1;
        if (veil >= 1) { name = next; place = PLACES[name]; last[0] = 9; high = done; making = kit.wide() ? make(place, much) : null; }
      } else if (making) { if (making.next().done) making = null; }
      else veil = Math.max(veil - dt / 3.5, 0);
      high += (done - high) * Math.min(dt * 0.5, 1);
      const s = place.sun, deg = mix(s.from, s.to, high), e = (deg * Math.PI) / 180;
      sun.set([Math.sin(s.way) * Math.cos(e), Math.sin(e), -Math.cos(s.way) * Math.cos(e), s.size]);
      // its light once it is through the air: redder the lower it stands, and none from below the earth's edge
      const mass = 1 / (Math.sin(Math.max(e, 0)) + 0.15 * (Math.max(deg, 0) + 3.885) ** -1.253), thick = place.sky[3] ? place.sky[4] : 0, up = s.moon || !thick ? 1 : ease((deg + 2.2) / 3.4);
      [0.049, 0.112, 0.275].forEach((k, i) => { day[i] = s.light[i] * up * (thick && !s.moon ? Math.exp(-(k * place.sky[i] * 0.62 + 0.012 * thick) * mass) * 0.75 : 1); });
      day[3] = s.moon ? 1 : 0;
      if (Math.abs(deg - last[0]) > 0.04 || last[1] !== name) {
        last[0] = deg; last[1] = name;
        gl.bindFramebuffer(gl.FRAMEBUFFER, fall.buffer); gl.viewport(0, 0, fall.w, fall.h); gl.useProgram(D.fall.p);
        const see = s.moon ? 0.055 : exposure(deg);
        gl.uniform4f(D.fall.at.u_sun, sun[0], sun[1], sun[2], place.sky[4]); gl.uniform4f(D.fall.at.u_tint, place.sky[0], place.sky[1], place.sky[2], place.sky[3] * see); gl.uniform2f(D.fall.at.u_size, fall.w, fall.h);
        full(); bind(fall); gl.generateMipmap(gl.TEXTURE_2D);
      }
      aurora += (lights * place.aurora - aurora) * Math.min(dt * 1.5, 1);
      over.set([aurora * (s.moon || !thick ? 1 : clamp((3 - deg) / 6, 0.12, 1)), place.clouds, place.nebula || 0, 1]);
      gl.bindFramebuffer(gl.FRAMEBUFFER, heaven.buffer); gl.viewport(0, 0, heaven.w, heaven.h); gl.useProgram(D.heaven.p); set(D.heaven.at);
      gl.uniform4fv(D.heaven.at.u_over, over); gl.uniform2f(D.heaven.at.u_size, heaven.w, heaven.h); bind(fall); bind(grain);
      const parts = much < 1 ? 4 : 2, wide = heaven.w / parts;
      if (veil < 1) { part = (part + 1) % parts; gl.enable(gl.SCISSOR_TEST); gl.scissor(part * wide, 0, wide, heaven.h); }  // (it moves slowly: one half in each frame will do, on a slow card a quarter)
      full(); gl.disable(gl.SCISSOR_TEST);
      nextFall -= dt; fell += dt;  // (a falling star now and then)
      if (nextFall < 0 && !still) { nextFall = 7 + 16 * Math.random(); fell = 0; fellAt = [Math.random() * 1.6 - 0.8, 0.42 + 0.3 * Math.random(), Math.random() < 0.5 ? 1 : -1]; }
    },
    motes(much) {
      const [kind, n, wind] = place.mote || [0]; if (!kind || !(much > 0.02)) return;
      gl.useProgram(D.mote.p); set(D.mote.at); gl.uniform4f(D.mote.at.u_mote, kind, much, wind, 0); gl.bindVertexArray(null); gl.drawArrays(gl.POINTS, 0, Math.round((kind === 2 ? 1500 : kind === 1 ? 340 : 420) * n));
    },
  };
};
// how much light the eye takes: by day the sky is some thousand times as bright as late in the dusk
const exposure = (deg) => 0.46 * 10 ** (0.42 * clamp((3 - deg) / 4.2, -0.6, 2.2));
