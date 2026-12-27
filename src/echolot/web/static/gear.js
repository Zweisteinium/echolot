// What stands, flies, is worn and held at the festival: solid things made of flat faces (forge), the three stages
// (STAGES), what people wear and carry, their signs, and the fireworks

const TAU = 2 * Math.PI, clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi), mix = (a, b, f) => a + (b - a) * f;
const add = (p, q, k = 1) => p.map((v, i) => v + k * q[i]), from = (p, q) => p.map((v, i) => v - q[i]), inner = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2];
const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]], one = (p) => { const l = Math.hypot(...p) || 1; return p.map((v) => v / l); };
const toward = (p, q, f) => p.map((v, i) => mix(v, q[i], f));

// ---- the forge. A corner: place, normal, colour, make, place on its face in metres, distance to the face's three edges
export const PAINT = 0, METAL = 1, RUBBER = 2, GLASS = 3, LIGHT = 4, FACET = 5;
const CORNER = 15;
// a light's or facet's colour in place of red: along the show's colours (0 to 1), or the hot one
export const tone = (k) => [-1 - k, 0, 0], HOT = [-3, 0, 0];
export const forge = () => {
  const list = [];
  let put = (p) => p, spun = (n) => n;
  const corner = (p, n, skin, make, uv, rim) => { const a = put(p), m = one(spun(n)); list.push(a[0], a[1], a[2], m[0], m[1], m[2], skin[0], skin[1], skin[2], make, uv[0], uv[1], rim[0], rim[1], rim[2]); };
  // a flat face with its edges, seen from both sides
  const face = (points, skin, make = METAL, place = null) => {
    const n = one(cross(from(points[1], points[0]), from(points[2], points[0]))), u = one(from(points[1], points[0])), v = cross(n, u);
    const on = (p) => place || [inner(from(p, points[0]), u), inner(from(p, points[0]), v)], away = (p, a, b) => { const d = one(from(b, a)), w = from(p, a); return Math.hypot(...from(w, d.map((x) => x * inner(w, d)))); };
    for (let i = 1; i < points.length - 1; i++) {
      const [p, q, r] = [points[0], points[i], points[i + 1]], last = i === points.length - 2;
      const rims = [[i === 1 ? 0 : 9, away(p, q, r), last ? 0 : 9], [i === 1 ? 0 : 9, 0, last ? away(q, r, p) : 9], [i === 1 ? away(r, p, q) : 9, 0, last ? 0 : 9]];
      [p, q, r].forEach((x, k) => corner(x, n, skin, make, on(x), rims[k]));
    }
  };
  // a round skin over rows of points, each with its own way out
  const wrap = (rows, normals, skin, make) => {
    for (let i = 0; i + 1 < rows.length; i++) for (let j = 0; j + 1 < rows[i].length; j++) {
      const four = [[i, j], [i + 1, j], [i + 1, j + 1], [i, j], [i + 1, j + 1], [i, j + 1]], paint = typeof skin === "function" ? skin(i / (rows.length - 1), j / (rows[i].length - 1)) : skin;
      for (const [a, b] of four) corner(rows[a][b], normals[a][b], paint, make, [a * 0.3, b * 0.3], [9, 9, 9]);
    }
  };
  // a tube along points, as thick as `r` says, closed at both ends. One that ends where it began is a ring
  const tube = (points, r, skin, make = METAL, sides = 10) => {
    const wide = (i) => (typeof r === "function" ? r(i / (points.length - 1)) : r), rows = [], normals = [], last = points.length - 1, ring = last > 2 && Math.hypot(...from(points[0], points[last])) < 1e-6;
    let side = null;
    points.forEach((p, i) => {
      const way = one(from(points[i < last ? i + 1 : ring ? 1 : last], points[i ? i - 1 : ring ? last - 1 : 0]));
      side = one(side ? from(side, way.map((x) => x * inner(side, way))) : cross(way, Math.abs(way[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0]));
      const up = cross(way, side), row = [], out = [];
      for (let k = 0; k <= sides; k++) { const a = (k / sides) * TAU, n = add(side.map((x) => x * Math.cos(a)), up, Math.sin(a)); row.push(add(p, n, wide(i))); out.push(n); }
      rows.push(row); normals.push(out);
    });
    wrap(rows, normals, skin, make);
    if (!ring) for (const i of [0, last]) if (wide(i) > 0.01) face(rows[i].slice(0, -1), typeof skin === "function" ? skin(i ? 1 : 0, 0) : skin, make);
  };
  const ball = (c, size, skin, make = PAINT, n = 12) => {
    const rows = [], normals = [], s = Array.isArray(size) ? size : [size, size, size];
    for (let i = 0; i <= n / 2; i++) { const b = (i / (n / 2)) * Math.PI, row = [], out = []; for (let k = 0; k <= n; k++) { const a = (k / n) * TAU, d = [Math.sin(b) * Math.cos(a), Math.cos(b), Math.sin(b) * Math.sin(a)]; row.push(c.map((v, j) => v + d[j] * s[j])); out.push(d.map((v, j) => v / s[j])); } rows.push(row); normals.push(out); }
    wrap(rows, normals, skin, make);
  };
  // a body through outlines with as many points each. Its ends are closed
  const loft = (outlines, skin, make = METAL) => {
    for (let i = 0; i + 1 < outlines.length; i++) outlines[i].forEach((p, k) => { const m = (k + 1) % outlines[i].length; face([p, outlines[i][m], outlines[i + 1][m], outlines[i + 1][k]], skin, make); });
    face(outlines[0], skin, make); face(outlines[outlines.length - 1], skin, make);
  };
  // a box with its lower face's middle at `at`. slim: how much narrower its top is
  const box = (at, [w, h, d], skin, make = METAL, slim = 1) => {
    const ring = (y, k) => [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, z]) => [at[0] + (x * w * k) / 2, at[1] + y, at[2] + (z * d * k) / 2]);
    loft([ring(0, 1), ring(h, slim)], skin, make);
  };
  // whatever `make` builds, moved, turned (about y) and scaled, or mirrored to the other side
  const placed = ([x, y, z], turn, size, make) => {
    const [was, wasSpun] = [put, spun], c = Math.cos(turn), s = Math.sin(turn);
    put = ([a, b, d]) => was([x + size * (c * a + s * d), y + size * b, z + size * (c * d - s * a)]); spun = ([a, b, d]) => wasSpun([c * a + s * d, b, c * d - s * a]);
    make();
    [put, spun] = [was, wasSpun];
  };
  const both = (make) => { const [was, wasSpun] = [put, spun]; for (const k of [1, -1]) { put = ([a, b, d]) => was([k * a, b, d]); spun = ([a, b, d]) => wasSpun([k * a, b, d]); make(k); } [put, spun] = [was, wasSpun]; };
  return { face, wrap, tube, ball, loft, box, placed, both, done: () => new Float32Array(list) };
};
const arc = (n, at) => Array.from({ length: n + 1 }, (_, i) => at(i / n));

// ---- things. Each faces +z and stands on y = 0
const WHITE = [0.62, 0.63, 0.65], GREY = [0.22, 0.23, 0.25], DARK = [0.045, 0.047, 0.055], GOLD = [0.52, 0.33, 0.09], RED = [0.45, 0.04, 0.03];
export const rover = () => {
  const f = forge(), wheel = (x, z) => { f.tube([[x - 0.32, 0.72, z], [x + 0.32, 0.72, z]], 0.72, DARK, PAINT, 16); f.tube([[x - 0.34, 0.72, z], [x + 0.34, 0.72, z]], 0.40, GREY, METAL, 10); f.tube([[x * 0.72, 1.25, z], [x, 0.75, z]], 0.09, GREY, METAL, 6); };
  for (const x of [-1.5, 1.5]) for (const z of [-2.3, 0, 2.3]) wheel(x, z);
  const ring = (z, w, low, high, cut) => [[-w + cut, low, z], [w - cut, low, z], [w, low + cut, z], [w, high - cut, z], [w - cut, high, z], [-w + cut, high, z], [-w, high - cut, z], [-w, low + cut, z]];
  f.loft([ring(-3.0, 1.0, 1.2, 2.9, 0.25), ring(-2.7, 1.25, 1.0, 3.3, 0.35), ring(1.3, 1.25, 1.0, 3.3, 0.35), ring(2.4, 1.15, 1.0, 2.7, 0.35), ring(3.1, 0.85, 1.15, 1.9, 0.2)], WHITE);
  f.face([[-0.85, 3.18, 1.42], [0.85, 3.18, 1.42], [0.78, 2.70, 2.44], [-0.78, 2.70, 2.44]].map(([x, y, z]) => [x, y + 0.03, z + 0.06]), [0.02, 0.03, 0.04], GLASS);
  f.both(() => { f.face([[1.27, 2.95, 0.9], [1.27, 2.95, -0.1], [1.27, 2.2, -0.1], [1.27, 2.2, 1.1]], [0.02, 0.03, 0.04], GLASS); f.box([1.05, 1.55, 3.05], [0.35, 0.22, 0.12], [1, 0.93, 0.8], LIGHT); f.box([1.28, 1.7, -1.2], [0.05, 0.10, 2.6], tone(0.1), LIGHT); });
  f.box([0, 3.3, -1.5], [1.7, 0.35, 1.9], GREY); f.box([0, 1.4, -3.25], [1.5, 0.9, 0.7], GOLD, METAL);
  f.tube([[-0.9, 3.3, -2.4], [-0.9, 5.2, -2.4]], 0.05, GREY, METAL, 6);
  f.tube([[-0.9, 5.1, -2.4], [-0.75, 5.35, -2.15]], (k) => 0.12 + 0.75 * k, WHITE, PAINT, 14);
  f.tube([[0.9, 3.3, -2.5], [0.9, 6.3, -2.5]], 0.025, GREY, METAL, 5); f.ball([0.9, 6.35, -2.5], 0.09, [1, 0.12, 0.06], LIGHT, 8);
  f.box([0, 3.32, 1.05], [1.5, 0.14, 0.12], [1, 0.95, 0.85], LIGHT);
  return f.done();
};
const lander = (f) => {
  const eight = (y, r, cut = 0.4) => Array.from({ length: 8 }, (_, k) => { const a = ((k + 0.5) / 8) * TAU; return [Math.cos(a) * r * (1 + 0.06 * cut * (k % 2)), y, Math.sin(a) * r]; });
  f.loft([eight(1.9, 2.3), eight(2.1, 2.5), eight(4.1, 2.5), eight(4.3, 2.2)], GOLD); f.loft([eight(4.3, 1.7), eight(5.0, 2.0), eight(6.8, 1.8), eight(7.5, 1.0)], WHITE);
  f.tube([[0, 1.9, 0], [0, 0.9, 0]], (k) => 0.35 + 0.65 * k, DARK, METAL, 12);
  for (let k = 0; k < 4; k++) { const a = (k / 4 + 0.125) * TAU, c = Math.cos(a), s = Math.sin(a); f.tube([[c * 2.3, 3.7, s * 2.3], [c * 4.6, 0.25, s * 4.6]], 0.11, GREY, METAL, 6); f.tube([[c * 2.3, 2.1, s * 2.3], [c * 3.9, 1.3, s * 3.9]], 0.07, GREY, METAL, 5); f.tube([[c * 4.6, 0.12, s * 4.6], [c * 4.6, 0.26, s * 4.6]], 0.75, GOLD, METAL, 10); }
  f.face([[-0.6, 6.3, 1.72], [0.6, 6.3, 1.72], [0.35, 5.6, 1.86], [-0.35, 5.6, 1.86]], tone(0.5), LIGHT);
  f.tube([[0.9, 7.2, -0.3], [1.2, 9.0, -0.3]], 0.03, GREY, METAL, 5); f.tube([[1.0, 8.3, -0.3], [1.35, 8.6, 0.15]], (k) => 0.08 + 0.55 * k, WHITE, PAINT, 12);
  for (let k = 0; k < 9; k++) f.box([0, 0.3 + 0.42 * k, 2.62 + (8 - k) * 0.05], [0.75, 0.05, 0.06], GREY);
};
const dome = (f, r) => {  // where the crew sleeps: ribs, a door and lit windows
  const rows = 6, turns = 18, at = (i, k) => { const b = (i / rows) * (Math.PI / 2), a = (k / turns) * TAU; return [Math.cos(b) * Math.cos(a) * r, Math.sin(b) * r * 0.82, Math.cos(b) * Math.sin(a) * r]; };
  for (let i = 0; i < rows; i++) for (let k = 0; k < turns; k++) { const lit = i === 1 && k % 3 === 0; f.face([at(i, k), at(i, k + 1), at(i + 1, k + 1), at(i + 1, k)], lit ? [1.0, 0.72, 0.38] : k % 6 === 0 ? GREY : WHITE, lit ? LIGHT : METAL); }
  f.tube([[0, 1.1, r * 0.75], [0, 1.1, r + 1.6]], 1.25, WHITE, METAL, 12); f.tube([[0, 1.1, r + 1.61], [0, 1.1, r + 1.66]], 0.85, tone(0.2), LIGHT, 12);
  f.tube(arc(24, (k) => [Math.cos(k * TAU) * (r + 0.05), 0.15, Math.sin(k * TAU) * (r + 0.05)]), 0.09, tone(0), LIGHT, 5);
};
const spaceman = (f) => {
  const suit = [0.66, 0.67, 0.70];
  f.both(() => { f.tube([[0.16, 0, 0.02], [0.17, 0.5, 0.04], [0.13, 0.95, 0]], 0.13, suit, PAINT, 8); f.box([0.17, 0, 0.08], [0.22, 0.14, 0.4], GREY, PAINT); });
  f.tube([[0, 0.9, 0], [0, 1.45, 0]], (k) => 0.24 + 0.05 * k, suit, PAINT, 10); f.box([0, 0.95, -0.32], [0.5, 0.65, 0.26], WHITE); f.ball([0, 1.74, 0], 0.235, WHITE, PAINT, 12); f.ball([0, 1.75, 0.06], [0.20, 0.17, 0.20], [0.30, 0.17, 0.02], GLASS, 12);
  f.tube([[0.28, 1.4, 0], [0.55, 1.75, 0.05], [0.62, 2.15, 0.02]], 0.10, suit, PAINT, 8); f.tube([[-0.28, 1.4, 0], [-0.45, 1.05, 0.12], [-0.38, 0.8, 0.3]], 0.10, suit, PAINT, 8);
};
// the camp on the moon: far to both sides of the crowd, and beside the way the rover takes
export const moonbase = () => {
  const f = forge(), chance = lot(7);
  f.placed([-55, 0, -54], 0.75, 1.5, () => lander(f));
  f.placed([57, 0, -52], -0.8, 1.25, () => { dome(f, 5.2); f.placed([10.5, 0, -4], 0.4, 0.72, () => dome(f, 5.2)); f.tube([[5, 1, -2], [7.4, 1, -3]], 0.8, WHITE, METAL, 10); });
  f.placed([47, 0, -33], -0.9, 1.5, () => { f.tube([[0, 0, 0], [0, 3.4, 0]], (k) => 0.32 - 0.14 * k, GREY, METAL, 8); f.tube([[0, 3.3, 0], [0.12, 3.9, 0.5], [0.3, 4.6, 1.2]], (k) => 0.12 + 2.2 * k * k ** 0.4, WHITE, PAINT, 22); f.tube([[0.1, 3.7, 0.3], [0.55, 5.6, 2.3]], 0.04, GREY, METAL, 5); f.ball([0.55, 5.6, 2.3], 0.14, HOT, LIGHT, 8); });
  for (let i = 0; i < 6; i++) f.placed([-46 - 3.4 * (i % 3), 0, -24 - 5 * Math.floor(i / 3)], 0.9, 1.3, () => { f.tube([[0, 0, 0], [0, 1.2, 0]], 0.07, GREY, METAL, 6); f.face([[-1.1, 0.8, 0.55], [1.1, 0.8, 0.55], [1.1, 1.9, -0.45], [-1.1, 1.9, -0.45]], [0.02, 0.035, 0.10], GLASS); });
  // a flag, someone who waves, and a slab that nobody put there
  f.placed([-43, 0, -40], 0.7, 1.7, () => { f.tube([[0, 0, 0], [0, 3.1, 0]], 0.03, WHITE, METAL, 5); for (let i = 0; i < 6; i++) { const y = (k) => 0.05 * Math.sin(k * 1.9); f.face([[i * 0.28, 2.05 + y(i), 0.09 * Math.sin(i * 1.3)], [(i + 1) * 0.28, 2.05 + y(i + 1), 0.09 * Math.sin((i + 1) * 1.3)], [(i + 1) * 0.28, 3.05 + y(i + 1), 0.09 * Math.sin((i + 1) * 1.3)], [i * 0.28, 3.05 + y(i), 0.09 * Math.sin(i * 1.3)]], [0.5, 0.5, 0.52], PAINT); f.face([[i * 0.28, 2.35 + y(i), 0.10 * Math.sin(i * 1.3) + 0.012], [(i + 1) * 0.28, 2.35 + y(i + 1), 0.10 * Math.sin((i + 1) * 1.3) + 0.012], [(i + 1) * 0.28, 2.75 + y(i + 1), 0.10 * Math.sin((i + 1) * 1.3) + 0.012], [i * 0.28, 2.75 + y(i), 0.10 * Math.sin(i * 1.3) + 0.012]], tone(0.15), LIGHT); } });
  f.placed([-40.5, 0, -37], 1.0, 1.5, () => spaceman(f)); f.placed([43, 0, -27], -1.2, 1.5, () => spaceman(f));
  f.placed([36, 0, -70], -0.35, 1, () => { f.box([0, -0.3, 0], [5.0, 11.5, 1.25], [0.006, 0.006, 0.008], GLASS); f.box([0, 0.02, 0], [5.6, 0.1, 1.9], tone(0.7), LIGHT); });
  for (let i = 0; i < 42; i++) { const side = i % 2 ? 1 : -1, r = 0.25 + 1.1 * chance() ** 3, x = side * (41 + 24 * chance()), z = -66 + 58 * chance(); f.ball([x, 0.1 * r, z], [r * (0.8 + 0.5 * chance()), r * 0.7, r], [0.085, 0.084, 0.086], PAINT, 6); }  // (stones)
  for (let i = 0; i < 7; i++) f.placed([44 + 2 * chance(), 0, -44 + 2.4 * i], 0.3 * chance(), 1, () => f.box([0, 0, 0], [1.3, 1.1, 1.3], i % 3 ? GREY : GOLD));
  return f.done();
};
// throws of a die that fall the same each time
const lot = (seed) => () => { seed = (Math.imul(seed ^ (seed >>> 15), 0x2c1b3c6d) + 0x9e3779b9) | 0; return ((seed ^ (seed >>> 13)) >>> 0) / 4294967296; };

// what sails over the crowd: a dinghy and a unicorn, both blown up
export const dinghy = () => {
  const f = forge(), path = arc(28, (k) => { const a = k * TAU, c = Math.cos(a), s = Math.sin(a), bow = Math.max(-s, 0); return [0.78 * Math.sign(c) * Math.abs(c) ** 0.55 * (1 - 0.35 * bow ** 3), 0.30 + 0.30 * bow ** 3, 1.75 * Math.sign(s) * Math.abs(s) ** 0.8]; });
  f.tube(path, 0.27, (k) => (Math.floor(k * 14) % 7 === 3 ? [0.62, 0.62, 0.60] : tone(0.0)), RUBBER, 12); f.tube(path.map(([x, y, z]) => [x * 1.31, y + 0.02, z * 1.13]), 0.028, [0.6, 0.6, 0.58], PAINT, 5);
  f.loft([arc(13, (k) => [0.74 * Math.cos(k * TAU), 0.10, 1.6 * Math.sin(k * TAU)]).slice(0, -1), arc(13, (k) => [0.74 * Math.cos(k * TAU), 0.17, 1.6 * Math.sin(k * TAU)]).slice(0, -1)], DARK, PAINT);
  f.tube([[-0.62, 0.42, 0.45], [0.62, 0.42, 0.45]], 0.16, [0.62, 0.62, 0.60], RUBBER, 10);
  f.both(() => { f.tube([[0.5, 0.75, 0.0], [1.75, 0.35, -0.5]], 0.028, [0.40, 0.26, 0.12], PAINT, 6); f.box([1.88, 0.18, -0.55], [0.34, 0.30, 0.05], [0.40, 0.26, 0.12], PAINT); });
  return f.done();
};
export const unicorn = () => {
  const f = forge(), white = [0.72, 0.70, 0.72], pastel = (k) => [[0.75, 0.30, 0.50], [0.35, 0.45, 0.78], [0.72, 0.62, 0.28], [0.36, 0.66, 0.52]][k % 4];
  f.tube(arc(24, (k) => [0.72 * Math.cos(k * TAU), 0.36, 0.98 * Math.sin(k * TAU)]), 0.36, white, RUBBER, 12);
  f.tube([[0, 0.50, -0.95], [0, 0.95, -1.22], [0, 1.50, -1.30], [0, 1.82, -1.38]], (k) => mix(0.36, 0.25, k), white, RUBBER, 12);
  f.ball([0, 1.92, -1.52], [0.26, 0.27, 0.36], white, RUBBER, 14); f.ball([0, 1.80, -1.86], [0.19, 0.17, 0.25], [0.75, 0.52, 0.58], RUBBER, 12);
  f.tube([[0, 2.12, -1.62], [0, 2.75, -1.98]], (k) => 0.085 * (1 - k), (k) => (Math.floor(k * 8) % 2 ? HOT : tone(0.5)), LIGHT, 8);
  f.both(() => { f.tube([[0.15, 2.10, -1.42], [0.21, 2.38, -1.42]], (k) => 0.09 * (1 - 0.9 * k), white, RUBBER, 8); f.ball([0.225, 1.98, -1.68], [0.05, 0.065, 0.055], [0.02, 0.015, 0.02], GLASS, 8); });
  for (let i = 0; i < 9; i++) { const k = i / 8, y = mix(2.18, 0.85, k), z = mix(-1.30, -0.92, k) + 0.12 * Math.sin(k * 3); f.ball([0.05 * (i % 2 ? 1 : -1), y, z], [0.13, 0.17, 0.17], pastel(i), RUBBER, 8); }
  for (let i = 0; i < 5; i++) f.ball([0.04 * (i % 2 ? 1 : -1), 0.62 + 0.10 * Math.sin(i), 1.22 + 0.17 * i], 0.16 - 0.012 * i, pastel(i), RUBBER, 8);
  return f.done();
};

// ---- the stages. figure: where the four-dimensional figure hangs and how large it is. swarm: where the small lights fly
// (split: half of them to each side). lamps, jets, projectors: where they stand. shapes: how the blades may stand
// (festival.js, formed). wall: the great screen's outline
export const BLADE = 0, SCREEN = 1, SPEAKER = 2, STROBE = 3, FRONT = 4, TUBE = 5, TRUSS = 6, WALL = 7;
export const RINGS = 7, BLADES = 34;
const SHAPE = { arches: 0, tunnel: 1, walls: 2, ceiling: 3, wings: 4, galaxy: 5, columns: 6, chevrons: 7, feathers: 8, squares: 9, curtain: 10, barrel: 11 };
const spread = (n, make) => Array.from({ length: n }, (_, i) => make((i / (n - 1)) * 2 - 1, i));
const base = (S, { screens = [31.6, 11.8, 6.6, 5.0], speakers = 22.6, masts = 25.6 }) => {
  const list = [], put = (kind, id, at, u, v, place = 0) => list.push(...at, kind, ...u, id, ...v, place), [sx, sy, sw, sh] = screens;
  for (const side of [-1, 1]) {
    put(TRUSS, side, [side * masts, 17, -S + 8], [0.55, 0, 0], [0, 17, 0]); put(TRUSS, side, [side * (sx + sw + 2.4), 13, -S + 8.5], [0.45, 0, 0], [0, 13, 0]);
    put(SCREEN, side, [side * sx, sy, -S + 9], [sw, 0, side * sw * 0.394], [0, sh, 0]);
    for (let k = 0; k < 7; k++) put(SPEAKER, k, [side * speakers, 23 - k * 1.35, -S + 9.5 + 0.02 * k * k], [0.95, 0, 0], [0, 0.6, 0], 3);
    put(TUBE, side, [side * (sx + sw + 3.7), 13, -S + 9], [0, 11, 0], [0.09, 0, 0], 0.5);
    put(TRUSS, side, [side * 24, 8, -21.2], [0.32, 0, 0], [0, 8, 0]);
  }
  put(SPEAKER, 0, [0, 1.9, -S + 7.9], [25, 0, 0], [0, 1.9, 0]);
  put(FRONT, 0, [0, 2.0, -S + 8], [24.4, 0, 0], [0, 1.25, 0]); put(FRONT, 1, [0, 4.35, -S + 7], [3.1, 0, 0], [0, 0.95, 0]);
  for (let i = 0; i < 12; i++) { const u = (i / 11) * 2 - 1; put(STROBE, i, [u * 20.5, 3.75, -S + 7.5], [0.85, 0, 0], [0, 0.17, 0]); }
  for (let i = 0; i < 12; i++) put(STROBE, i + 2, [(i % 2 ? 1 : -1) * masts, 12 + 3.8 * (i >> 1), -S + 8.7], [1.05, 0, 0], [0, 0.2, 0]);  // (on the masts)
  return { list, put };
};
const blades = (put, S) => {  // (the first way they stand, worked out here: the others are formed in the shader)
  for (let ring = 0; ring < RINGS; ring++) for (let i = 0; i < BLADES; i++) {
    const half = BLADES / 2, left = i < half, j = i % half, place = (j + 0.5) / half, t = -0.42 + place * (Math.PI / 2 + 0.42), c = (left ? -1 : 1) * Math.cos(t), s = Math.sin(t);
    const r = 7.4 + ring * 1.95, wide = ((r * (Math.PI / 2 + 0.42)) / half / 2) * 0.8;
    put(BLADE, ring * 64 + i, [r * c, 13 + r * s, -S + ring * 1.4], [-s * wide, c * wide, 0], [0.84 * c, 0.84 * s, 0], place);
  }
};
const lamps = (S, crown) => [
  ...spread(16, (u) => ({ group: 0, u, ...crown(u) })), ...spread(14, (u) => ({ group: 1, u, x: 21 * u, y: 3.6, z: -S + 7 })),
  ...Array.from({ length: 10 }, (_, i) => ({ group: 2, u: (i % 5) / 2 - 1, x: i < 5 ? -41 : 41, y: 6 + (i % 5) * 3.8, z: -S + 9 })),
  ...Array.from({ length: 8 }, (_, i) => ({ group: 3, u: (i % 4) / 1.5 - 1, x: i < 4 ? -24 : 24, y: 15.5 - (i % 4) * 1.1, z: -21 })),
];
const JETS = 8, row = (S, wide) => spread(JETS, (u) => [wide * u, 3.2, -S + 8]);
export const STAGES = {
  // rings around a round screen
  halo: (S) => {
    const { list, put } = base(S, {});
    for (let i = 0; i < 25; i++) { const t = Math.PI / 2 - ((i / 24) * 2 - 1) * 1.62, c = Math.cos(t), s = Math.sin(t), long = i % 2 ? 1.1 : 2.4; put(TUBE, i + 1, [(22.2 + long) * c, 13 + (22.2 + long) * s, -S - 2.4], [long * c, long * s, 0], [-0.08 * s, 0.08 * c, 0], i % 2); }
    put(WALL, 0, [0, 13, -S - 2.5], [21, 0, 0], [0, 21, 0]);
    put(TRUSS, 0, [0, 34, -S + 8], [0, 0.55, 0], [26, 0, 0]);
    blades(put, S);
    return {
      panels: new Float32Array(list), solids: null, wall: 0, shapes: [SHAPE.arches, SHAPE.tunnel, SHAPE.galaxy, SHAPE.squares, SHAPE.ceiling, SHAPE.barrel], figure: [0, 13, -S + 1, 4.4], swarm: { at: [0, 38, -S + 12], size: 7.5, split: 0 },
      lamps: lamps(S, (u) => { const t = Math.PI / 2 - u * 1.22; return { x: 20.6 * Math.cos(t), y: 13 + 20.6 * Math.sin(t), z: -S + 10 }; }), jets: row(S, 19), projectors: [[-19, 3.8], [19, 3.8], [-8, 3.8], [8, 3.8], [-13, 28], [13, 28]],
    };
  },
  // a gate between towers of light, two obelisks before it
  temple: (S) => {
    const { list, put } = base(S, { screens: [35.4, 13.2, 3.9, 8.6], speakers: 26.6, masts: 29.2 }), f = forge(), stone = [0.050, 0.052, 0.060];
    put(WALL, 0, [0, 18.2, -S - 2.5], [16, 0, 0], [0, 14.4, 0]);
    for (let k = 0; k < 4; k++) for (const side of [-1, 1]) { const low = [side * (11.2 + 2.0 * k), 4.2, -S + 0.6 + 1.7 * k], high = [0, 27 + 3.0 * k, -S + 0.6 + 1.7 * k], mid = toward(low, high, 0.5), u = from(high, mid), n = one([u[1], -u[0], 0]); put(TUBE, side * (k + 1), mid, u, n.map((v) => v * 0.13), k / 3); }
    blades(put, S);
    f.both((side) => {
      const four = (y, r) => [[-r, y, -r], [r, y, -r], [r, y, r], [-r, y, r]];
      f.placed([28.6, 0, -S + 10], Math.PI / 4, 1, () => { for (let k = 0; k < 6; k++) { const y0 = 4.7 * k, r0 = mix(2.15, 1.25, k / 6), y1 = y0 + 4.5, r1 = mix(2.15, 1.25, (k + 0.95) / 6); for (let e = 0; e < 4; e++) { const [p, q] = [four(y0, r0), four(y1, r1)]; f.face([p[e], p[(e + 1) % 4], q[(e + 1) % 4], q[e]], stone, FACET, [0.12 * k + 0.05, 2 + 3 * k]); } f.loft([four(y1, r1 * 0.86), four(y1 + 0.2, r1 * 0.86)], tone(k / 6), LIGHT); } const top = [0, 32.4, 0], q = four(28.2, 1.3); for (let e = 0; e < 4; e++) f.face([q[e], q[(e + 1) % 4], top], HOT, FACET, [0.9, 20]); });
      for (let k = 0; k < 4; k++) f.box([13.2 + 2.9 * k, 3.8, -S + 1.0 + 1.2 * k], [2.6, 0.6, 1.4], stone);
      f.loft([[[3.4, 3.8, -S + 3], [12.6, 3.8, -S + 3], [12.6, 3.8, -S + 0.4], [3.4, 3.8, -S + 0.4]], [[3.6, 5.2, -S + 2.6], [11.6, 5.2, -S + 2.6], [11.6, 5.2, -S + 0.6], [3.6, 5.2, -S + 0.6]]], stone, FACET);
    });
    return {
      panels: new Float32Array(list), solids: f.done(), wall: 1, shapes: [SHAPE.columns, SHAPE.chevrons, SHAPE.squares, SHAPE.walls, SHAPE.curtain], figure: [0, 12.6, -S + 2, 3.2], swarm: { at: [31, 27, -S + 8], size: 5.2, split: 1 },
      lamps: lamps(S, (u) => ({ x: 18.6 * u, y: 36.4 - 30.0 * Math.abs(u), z: -S + 8 })), jets: spread(JETS, (u, i) => [(i < 4 ? -1 : 1) * (6.4 + 4.6 * Math.abs((i % 4) - (i < 4 ? 3 : 0))), 3.2, -S + 8]), projectors: [[-20, 3.8], [20, 3.8], [-6.5, 3.8], [6.5, 3.8], [-28.6, 30], [28.6, 30]],
    };
  },
  // a great bird that spreads its wings behind the DJ
  owl: (S) => {
    const { list, put } = base(S, { screens: [35.8, 8.6, 5.6, 4.0], speakers: 25.4, masts: 28.4 }), f = forge(), skin = [0.040, 0.041, 0.050];
    put(WALL, 0, [0, 22, -S - 2.5], [14, 0, 0], [0, 14, 0]);
    for (let i = 0; i < 21; i++) { const t = Math.PI / 2 - ((i / 20) * 2 - 1) * 1.45, c = Math.cos(t), s = Math.sin(t), long = i % 2 ? 1.0 : 2.6; put(TUBE, i + 1, [(14.8 + long) * c, 22 + (14.8 + long) * s, -S - 2.4], [long * c, long * s, 0], [-0.10 * s, 0.10 * c, 0], i % 2); }
    blades(put, S);
    // half of its head and breast, folded like paper, the other half mirrors it
    const P = {
      crown: [0, 27.4, -1.0], brow: [0, 24.6, 3.0], bridge: [0, 22.6, 5.0], tip: [0, 17.2, 7.8], under: [0, 18.4, 5.2], chin: [0, 17.0, 3.0], neck: [0, 12.8, 3.4], heart: [0, 8.4, 4.4], foot: [0, 4.0, 2.4],
      crest: [2.3, 29.6, -2.6], temple: [3.3, 25.4, -0.4], browout: [2.5, 24.4, 2.2], eyein: [0.95, 22.9, 3.9], eyeout: [2.7, 23.2, 1.9], cheek: [2.8, 20.4, 1.9], beak: [0.95, 20.9, 4.5], jaw: [2.1, 18.0, 1.8], nape: [4.4, 21.2, -1.4],
      collar: [4.2, 15.0, 0.6], shoulder: [7.6, 13.4, -1.0], rib: [4.6, 9.8, 1.8], flank: [7.0, 7.2, -0.6], hip: [3.6, 4.0, 1.2], tail: [5.4, 4.0, -0.4], crest2: [4.4, 28.2, -3.2],
    }, side = [["crown", "brow", "browout"], ["crown", "browout", "temple"], ["crown", "temple", "crest"], ["crest", "temple", "crest2"], ["brow", "bridge", "eyein"], ["brow", "eyein", "browout"], ["bridge", "beak", "eyein"], ["bridge", "tip", "beak"], ["beak", "tip", "under"], ["beak", "under", "jaw"], ["under", "chin", "jaw"], ["eyein", "beak", "cheek"], ["eyeout", "cheek", "nape"], ["browout", "eyeout", "temple"], ["temple", "eyeout", "nape"], ["cheek", "beak", "jaw"], ["cheek", "jaw", "nape"], ["jaw", "chin", "neck"], ["jaw", "neck", "collar"], ["nape", "jaw", "collar"], ["nape", "collar", "shoulder"], ["neck", "heart", "rib"], ["neck", "rib", "collar"], ["collar", "rib", "flank"], ["collar", "flank", "shoulder"], ["heart", "foot", "hip"], ["heart", "hip", "rib"], ["rib", "hip", "tail"], ["rib", "tail", "flank"]];
    f.both(() => {
      const at = (name) => add(P[name], [0, 0, -S + 0.5]);
      side.forEach((names, i) => { const y = names.reduce((sum, n) => sum + P[n][1], 0) / 3; const nose = names.includes("tip"); f.face(names.map(at), nose ? HOT : skin, FACET, [clamp((y - 4) / 26) * 0.7 + 0.02 * (i % 5), 1.5 * Math.abs(y - 21)]); });
      f.face(["eyein", "eyeout", "cheek"].map(at).map((p, i) => (i === 2 ? toward(at("eyein"), toward(p, at("eyeout"), 0.55), 0.72) : p)), HOT, LIGHT); f.face(["eyein", "eyeout", "browout"].map(at), skin, FACET, [0.5, 3]); f.face([at("eyein"), at("cheek"), at("eyeout")], skin, FACET, [0.4, 3]);
      for (let k = 0; k < 7; k++) { const t = 0.12 + 0.17 * k, a = [6.4 + 1.1 * k, 12.6 + 0.6 * k, -S - 0.8], b = [mix(12, 33, Math.sin(t * 1.25)), 13 + 25 * Math.cos(t * 1.32), -S - 1.4], n = one([b[1] - a[1], a[0] - b[0], 0]).map((v) => v * 0.85); f.face([a, add(toward(a, b, 0.6), n), b, add(toward(a, b, 0.6), n, -1)], skin, FACET, [0.1 + 0.12 * k, 4 + 2 * k]); }  // (long feathers behind the lit ones)
    });
    return {
      panels: new Float32Array(list), solids: f.done(), wall: 2, shapes: [SHAPE.feathers, SHAPE.wings, SHAPE.feathers], figure: [0, 35.4, -S + 1, 2.7], swarm: { at: [27, 22, -S + 6], size: 5.6, split: 1 },
      lamps: lamps(S, (u) => ({ x: 27 * u, y: 12 + 17 * Math.sin(1.45 * Math.abs(u)) + (Math.abs(u) < 0.1 ? 17 : 0), z: -S + 7 })), jets: row(S, 21), projectors: [[-22, 3.8], [22, 3.8], [-10, 3.8], [10, 3.8], [-25, 27], [25, 27]],
    };
  },
};

// ---- what people wear, as skins around the bones like their bodies (festival.js, skin): kinds from WORN on, with what
// it is made of (their part after the point, in sixteenths)
export const WORN = 20, SHINING = 21;
const CLOTHS = { a: 0, b: 1, c: 2, hot: 3, white: 4, black: 5, yellow: 6, pink: 7, brown: 8, silver: 9 };
const made = (cloth, shines = false) => (shines ? SHINING : WORN) + CLOTHS[cloth] / 16;
const ringed = (loft, t, r, thick, kind, ahead = 0) => loft(0, 1, kind, [[t, -thick, r, r * 0.84, ahead], [t, 0, r + thick, (r + thick) * 0.84, ahead], [t, thick, r, r * 0.84, ahead], [t, 0, r - thick, (r - thick) * 0.84, ahead], [t, -thick, r, r * 0.84, ahead]]);
const ears = (loft, high, wide, kind) => { for (const s of [-1, 1]) loft(1, 2, kind, [[1, 0.09, wide, wide * 0.5, 0], [1, 0.09 + high * 0.5, wide * 1.1, wide * 0.4, 0], [1, 0.09 + high, 0.004, 0.004, 0]].map((r) => [...r, s * 0.052])); };
export const WEAR = {  // [how many of a hundred people, how]
  bucket: [5, (loft) => loft(1, 2, made("a"), [[1, 0.015, 0.150, 0.165], [1, 0.022, 0.152, 0.168], [1, 0.075, 0.098, 0.112], [1, 0.150, 0.082, 0.096], [1, 0.158, 0.01, 0.01]])],
  cap: [4, (loft) => { loft(1, 2, made("black"), [[1, 0.045, 0.092, 0.108], [1, 0.10, 0.088, 0.102], [1, 0.145, 0.05, 0.06], [1, 0.150, 0.01, 0.01]]); loft(1, 2, made("black"), [[1, 0.045, 0.075, 0.03, 0.10], [1, 0.052, 0.080, 0.085, 0.125], [1, 0.060, 0.075, 0.03, 0.10]]); }],
  lei: [3, (loft) => { ringed(loft, 0.94, 0.165, 0.035, made("hot"), 0.02); ringed(loft, 0.88, 0.172, 0.028, made("b"), 0.03); }],
  necklace: [5, (loft) => ringed(loft, 0.93, 0.160, 0.011, made("a", true), 0.02)],
  ears: [1.6, (loft) => ears(loft, 0.30, 0.036, made("white"))],
  cat: [1.6, (loft) => { ears(loft, 0.10, 0.040, made("b", true)); }],
  cone: [1.2, (loft) => { loft(1, 2, made("c"), [[1, 0.09, 0.075, 0.08], [1, 0.36, 0.006, 0.006]]); loft(1, 2, made("hot", true), [[1, 0.34, 0.01, 0.01], [1, 0.37, 0.03, 0.03], [1, 0.40, 0.01, 0.01]]); }],
  tophat: [0.8, (loft) => { loft(1, 2, made("black"), [[1, 0.075, 0.155, 0.17], [1, 0.085, 0.155, 0.17], [1, 0.09, 0.088, 0.10], [1, 0.32, 0.098, 0.11], [1, 0.325, 0.01, 0.01]]); loft(1, 2, made("a", true), [[1, 0.092, 0.088, 0.10], [1, 0.094, 0.094, 0.106], [1, 0.125, 0.094, 0.106], [1, 0.127, 0.088, 0.10]]); }],
  horn: [0.8, (loft) => { loft(1, 2, made("hot", true), [[1, 0.10, 0.030, 0.030, 0.05], [1, 0.33, 0.003, 0.003, 0.12]]); ears(loft, 0.09, 0.03, made("white")); }],
  mohawk: [1.0, (loft) => loft(1, 2, made("a"), [[1, -0.02, 0.012, 0.11, -0.02], [1, 0.12, 0.020, 0.12, -0.01], [1, 0.24, 0.012, 0.13, -0.02], [1, 0.255, 0.004, 0.10, -0.02]])],
  wings: [1.4, (loft, list) => list.wings(made("b", true), made("c"))],
  cape: [1.0, (loft, list) => list.cape(made("a"))],
  banana: [0.5, (loft) => { const y = made("yellow"); loft(0, 1, y, [[-0.35, 0, 0.17, 0.15, 0.01], [-0.1, 0, 0.215, 0.18, -0.01], [0.45, 0, 0.225, 0.185, -0.02], [1.0, 0, 0.20, 0.17, -0.02], [1.35, 0, 0.165, 0.15, -0.015]]); loft(1, 2, y, [[0.45, 0, 0.165, 0.15, -0.03], [1, 0.10, 0.135, 0.145, -0.055], [1, 0.26, 0.075, 0.08, -0.03], [1, 0.40, 0.028, 0.03, 0.03]]); loft(1, 2, made("brown"), [[1, 0.39, 0.03, 0.032, 0.03], [1, 0.48, 0.024, 0.026, 0.06], [1, 0.485, 0.004, 0.004, 0.06]]); }],
};

// ---- the signs: one always loves the artist
const CALM = ["ONE MORE SONG", "MOM, I'M FINE", "FREE HUGS", "LOST MY FRIENDS", "404: SLEEP\nNOT FOUND", "WHO BROUGHT\nTHE UNICORN?", "TODAY IS\nLEG DAY", "SEND WATER", "I WANNA\nLIVE HERE", "YOU CAN'T\nPARK HERE"];
const LOUD = [...CALM, "I HOPE YOUR DAY\nIS AS NICE\nAS YOUR ASS", "FRAG NICHT\nWAS FÜR SAFT,\nEINFACH\nORANGENSAFT"];
const GENTLE = [...CALM, "SO BEAUTIFUL", "PLAY IT\nAGAIN", "HOLD MY HAND", "I'M NOT CRYING,\nYOU ARE", "NO WORDS"];  // (for a calm song)
export const SIGNS = 4;
const CELL = [512, 384], PEN = '"Marker Felt", "Chalkboard SE", "Comic Sans MS", "Arial Rounded MT Bold", "Trebuchet MS", system-ui, sans-serif';
// what the boards are: how they are cut, what they are made of, how large (metres for a full cell) and the room for
// words (its width and height, how far down). The first is the artist's
const CUTS = {
  poster: { size: 1.62, box: [470, 330], room: [420, 280, 0] }, card: { size: 1.45, box: [470, 360], room: [396, 296, 0] }, round: { size: 1.45, box: [372, 372], room: [270, 220, 0] }, bubble: { size: 1.45, box: [470, 340], room: [410, 220, -28] },
  arrow: { size: 1.40, box: [490, 250], room: [350, 170, 0] }, torn: { size: 1.35, box: [450, 290], room: [390, 230, 0] }, tall: { size: 1.30, box: [300, 372], room: [222, 300, 0] },
  planks: { size: 1.45, box: [470, 270], room: [384, 226, 0] }, neon: { size: 1.40, box: [480, 250], room: [410, 180, 0] }, heart: { size: 1.75, box: [430, 372], room: [300, 170, -22] },
};
// draws the boards of a song. Gives the picture, and for each board its size over its holder and how much it glows
export const signs = (artist, seed, colours, gentle = false) => {
  const box = Object.assign(document.createElement("canvas"), { width: CELL[0], height: CELL[1] * SIGNS }), g = box.getContext("2d"), whole = (artist || "").split(/ feat\.? | ft\.? /i)[0].trim(), name = ((whole.length > 24 ? whole.split(/,|&| x /i)[0].trim() : whole) || "ALL").normalize("NFC"), texts = [...(gentle ? GENTLE : LOUD)];
  const css = (c, k = 1) => `rgba(${c.map((v) => Math.round(255 * clamp(v))).join()},${k})`, INK = ["#17141c", "#17141c", "#8f1230", "#14306e", "#1d5a36"], sizes = new Float32Array(4 * SIGNS), kinds = Object.keys(CUTS).filter((k) => !["poster", "heart"].includes(k)), chance = lot(seed | 0), draw = (list) => list.splice(Math.floor(chance() * list.length), 1)[0], up = gentle ? 2 + Math.floor(3 * chance()) : SIGNS;  // (up: how many of them. A calm song has one less on average)
  const fits = (lines, [w, h], high) => { let size = high; for (; size > 14; size -= 3) { g.font = `900 ${size}px ${PEN}`; if (Math.max(...lines.map((l) => g.measureText(l).width)) < w && lines.length * size * 1.02 < h) break; } return size; };
  const heart = (x, y, s) => { g.beginPath(); g.moveTo(x, y + s * 0.42); g.bezierCurveTo(x - s * 0.75, y - s * 0.12, x - s * 0.38, y - s * 0.62, x, y - s * 0.24); g.bezierCurveTo(x + s * 0.38, y - s * 0.62, x + s * 0.75, y - s * 0.12, x, y + s * 0.42); };
  // a long name on two lines, broken nearest its middle, if it gets larger that way
  const broken = (text, room, high) => {
    const letters = [...text], ends = letters.flatMap((c, i) => (c === " " ? [i] : [])), half = letters.length / 2, at = ends.length ? ends.reduce((p, q) => (Math.abs(q - half) < Math.abs(p - half) ? q : p)) : letters.length > 24 ? Math.ceil(half) : 0;
    const two = [letters.slice(0, at).join("").trim(), letters.slice(at).join("").trim()];
    return at && fits(two, room, high) > 1.2 * fits([text], room, high) ? two : [text];
  };
  // written by hand: each letter a little off its line. Scripts that join their letters, run from right to left or build
  // signs of several are written in one go
  const APART = /^[\p{Script=Latin}\p{Script=Greek}\p{Script=Cyrillic}\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}\p{N}\p{P}\p{Sm}\p{Sc}\p{Zs}ー]*$/u;
  const write = (text, x, y, size, ink) => {
    g.fillStyle = g.strokeStyle = ink; g.lineWidth = size * 0.035; g.textAlign = "left"; let at = x - g.measureText(text).width / 2;
    for (const c of APART.test(text) ? text : [text]) { const w = g.measureText(c).width; g.save(); g.translate(at + w / 2, y + (chance() - 0.5) * size * 0.07); g.rotate((chance() - 0.5) * 0.09); g.fillText(c, -w / 2, 0); g.strokeText(c, -w / 2, 0); g.restore(); at += w; }
  };
  const cut = (kind, w, h) => {  // the outline around the middle
    const x = -w / 2, y = -h / 2; g.beginPath();
    if (kind === "round") g.ellipse(0, 0, w / 2, h / 2, 0, 0, TAU);
    else if (kind === "heart") heart(0, h * 0.04, h * 1.02);
    else if (kind === "bubble") { g.roundRect(x, y, w, h - 58, 62); g.moveTo(-70, h / 2 - 66); g.lineTo(-6, h / 2 - 66); g.lineTo(-104, h / 2); }
    else if (kind === "arrow") { const t = 92; g.moveTo(x + 22, y + 24); g.lineTo(w / 2 - t, y + 24); g.lineTo(w / 2 - t, y); g.lineTo(w / 2, 0); g.lineTo(w / 2 - t, h / 2); g.lineTo(w / 2 - t, h / 2 - 24); g.lineTo(x + 22, h / 2 - 24); g.quadraticCurveTo(x, h / 2 - 24, x, h / 2 - 46); g.lineTo(x, y + 46); g.quadraticCurveTo(x, y + 24, x + 22, y + 24); }
    else if (kind === "torn") { const n = 13; for (let i = 0; i < 4 * n; i++) { const e = Math.floor(i / n), k = (i % n) / n, off = (chance() - 0.5) * (e % 2 ? 9 : 13), p = [[x + w * k, y + off], [x + w + off, y + h * k], [x + w - w * k, y + h + off], [x + off, y + h - h * k]][e]; g.lineTo(clamp(p[0], x + 2, -x - 2), clamp(p[1], y + 2, -y - 2)); } }
    else if (kind === "planks") { for (const k of [0, 1]) g.roundRect(x + 14 * k, y + k * (h / 2 + 3), w - 22 * (1 - k), h / 2 - 5, 7); }
    else g.roundRect(x, y, w, h, kind === "neon" ? 34 : kind === "tall" ? 26 : 40);
    if (["heart", "bubble", "arrow", "torn"].includes(kind)) g.closePath();
  };
  for (let k = 0; k < up; k++) {
    const love = k === 0, says = love ? [] : draw(texts).split("\n"), long = says.length > 2, kind = love ? (seed % 4 === 0 && name.length < 11 ? "heart" : "poster") : draw(long ? ["card", ...kinds.filter((it) => it === "torn")] : kinds.filter((it) => it !== "card")); if (!love && kinds.includes(kind)) kinds.splice(kinds.indexOf(kind), 1);
    const { size, box: [w, h], room } = CUTS[kind], own = colours[Math.floor(chance() * colours.length)], top = Math.max(...own, 0.05), bright = own.map((v) => v / top), wood = kind === "planks" || (kind === "arrow" && chance() < 0.5), neon = kind === "neon";
    const board = neon ? "#0b0a10" : wood ? "#b98a55" : kind === "torn" ? "#c49a68" : love ? "#f6f1e6" : chance() < 0.45 ? "#f3eee3" : css(bright.map((v) => 0.30 + 0.70 * v)), ink = neon ? css(bright.map((v) => 0.35 + 0.65 * v)) : INK[Math.floor(chance() * INK.length)];
    sizes.set([size * (long ? 1.18 : 0.90 + 0.22 * chance()), (chance() - 0.5) * 0.16, h / CELL[1], neon ? 1 : 0], 4 * k);
    g.save(); g.beginPath(); g.rect(0, k * CELL[1], ...CELL); g.clip(); g.translate(CELL[0] / 2, (k + 0.5) * CELL[1]); g.textBaseline = "middle"; g.lineJoin = g.lineCap = "round";
    // its thickness, its face, its grain, and a painted border on some
    g.save(); g.translate(0, 5); cut(kind, w - 8, h - 12); g.fillStyle = neon ? "#24222c" : wood || kind === "torn" ? "#6d4b28" : "#b9b2a4"; g.fill(); g.translate(0, -5); g.fillStyle = board; g.fill(); g.clip();
    if (wood || kind === "torn") for (let i = 0; i < 34; i++) { g.fillStyle = `rgba(60,34,12,${0.05 + 0.10 * chance()})`; g.fillRect(-CELL[0] / 2, (chance() - 0.5) * CELL[1], CELL[0], 1 + 3 * chance()); }
    const glow = g.createLinearGradient(0, -h / 2, 0, h / 2); glow.addColorStop(0, "rgba(255,255,255,0.10)"); glow.addColorStop(1, "rgba(0,0,0,0.16)"); g.fillStyle = glow; g.fillRect(-CELL[0] / 2, -CELL[1] / 2, ...CELL);
    if (["poster", "card", "round", "tall", "neon", "heart"].includes(kind)) { g.strokeStyle = neon ? ink : love ? "#e0123c" : ink; g.lineWidth = neon ? 7 : 9; g.save(); g.scale((w - 44) / w, (h - 48) / h); cut(kind, w - 8, h - 12); g.stroke(); g.restore(); }
    if (wood || kind === "torn" || kind === "tall") for (const x of [-1, 1]) { g.fillStyle = wood ? "#3b3630" : "rgba(222,214,190,0.85)"; if (wood) for (const y of [-0.3, 0.3]) { g.beginPath(); g.arc(x * (w / 2 - (kind === "arrow" ? 70 : 26)), y * h, 5, 0, TAU); g.fill(); } else { g.save(); g.translate(x * (w / 2 - 30), -h / 2 + 22); g.rotate(x * 0.7); g.fillRect(-34, -10, 68, 20); g.restore(); } }  // (nails, or tape)
    if (love) {
      const narrow = kind === "heart", y1 = narrow ? -44 : -72, y2 = narrow ? 34 : 56, big = fits(["WE YOU"], narrow ? [172, 60] : [336, 90], narrow ? 50 : 78);
      const we = g.measureText("WE").width, you = g.measureText("YOU").width, gap = big * 1.05, x = -(we + gap + you) / 2; write("WE", x + we / 2, y1, big, "#17141c"); write("YOU", x + we + gap + you / 2, y1, big, "#17141c"); g.fillStyle = "#e0123c"; heart(x + we + gap / 2, y1, big * 0.92); g.fill();
      const room_ = narrow ? [176, 104] : [390, 130], lines = broken(name, room_, narrow ? 80 : 116), high = fits(lines, room_, narrow ? 80 : 116); lines.forEach((l, i) => write(l, 0, y2 + (i - (lines.length - 1) / 2) * high * 1.02, high, "#17141c"));
    } else {
      let lines = says; if (!long && (["tall", "round"].includes(kind) || (kind === "planks" && lines.length < 2))) lines = lines.flatMap((l) => { const words = l.split(" "); return words.length < 2 || l.length < 9 ? [l] : words.length === 2 ? words : [words.slice(0, (words.length + 1) >> 1).join(" "), words.slice((words.length + 1) >> 1).join(" ")]; });
      const high = fits(lines, room, kind === "tall" ? 104 : kind === "planks" ? 96 : 132), x = kind === "arrow" ? -34 : 0, step = kind === "planks" ? h / 2 : high * 1.02;
      for (const pass of neon ? [1, 0] : [0]) { if (pass) { g.shadowColor = ink; g.shadowBlur = 22; } lines.forEach((l, i) => { if (neon) { g.textAlign = "center"; g.fillStyle = pass ? ink : "rgba(255,255,255,0.80)"; g.font = `900 ${pass ? high : high * 0.995}px ${PEN}`; g.fillText(l, x, room[2] + (i - (lines.length - 1) / 2) * step); } else write(l, x, room[2] + (i - (lines.length - 1) / 2) * step, high, ink); }); g.shadowBlur = 0; }
      if (!neon && lines.length === 1 && chance() < 0.7) { const y = room[2] + high * 0.62, half = g.measureText(lines[0]).width / 2; g.strokeStyle = ink; g.lineWidth = 7; g.beginPath(); g.moveTo(x - half, y); g.quadraticCurveTo(x, y + 12 * (chance() < 0.5 ? 1 : -1), x + half, y - 4); g.stroke(); }
    }
    g.restore(); g.restore();
  }
  return { box, sizes };
};

// ---- the programs, made with the festival's own beginnings
export const SHELL = { peony: 0, chrysanthemum: 1, willow: 2, ring: 3, palm: 4, double: 5, mine: 6 };
export const STARS = 460;
export const dressed = (HEAD, SOUND, POOLED, RIBBON, STAGE, joints) => {
  const SOLID = `${HEAD}
in vec3 a_pos, a_norm, a_skin, a_rim;
in vec2 a_uv;
in float a_make;
uniform mat4 u_at;
out vec3 v_at, v_norm, v_rim;
out vec2 v_uv;
flat out vec4 v_skin;           // (its colour and make)
void main() {
  vec4 at = u_at * vec4(a_pos, 1.0);
  v_at = at.xyz; v_norm = mat3(u_at) * a_norm; v_rim = a_rim; v_uv = a_uv; v_skin = vec4(a_skin, a_make);
  gl_Position = view * at;
}`;
  const SOLID_LIGHT = `${HEAD}${SOUND}${POOLED}
uniform vec4 u_sun, u_day, u_how;   // (how: its lights' strength, 1 for a part of the stage, how far it has faded in, how much of its facets shows)
uniform sampler2D u_fall;
uniform vec3 u_grown;           // (how far it has grown out of the floor, 0 to 1, its foot and its height)
in vec3 v_at, v_norm, v_rim;
in vec2 v_uv;
flat in vec4 v_skin;
out vec4 o;
void main() {
  float make = v_skin.w, fresh = 0.0;
  if (u_grown.x < 1.0) {          // (it grows from the floor up, with a bright edge, and leaves the same way)
    float n = sin(v_at.x * 0.9 + 2.0 * sin(v_at.z * 0.55 + v_at.y * 0.4)) * sin(v_at.y * 0.8 + 1.7 * sin(v_at.x * 0.45)), over = u_grown.x * 1.3 - 0.13 - (v_at.y - u_grown.y) / u_grown.z - 0.10 * n;
    if (over < 0.0) discard;
    fresh = exp(-over * 26.0);
  }
  vec3 tone = v_skin.r > -0.5 ? v_skin.rgb : v_skin.r < -2.5 ? hot.rgb : shade(-1.0 - v_skin.r), look = eye.xyz - v_at, n = normalize(v_norm);
  float far = length(look), own = u_how.y; look /= far;
  if (dot(n, look) < 0.0) n = -n;
  if (make > 3.5 && make < 4.5) { o = vec4(tone * u_how.x * (v_skin.r > -0.5 ? 1.6 : 1.2 + 1.1 * beat.y + 0.6 * sound.x) * exp(-far * 0.003) + shade(0.2) * fresh * 0.5, 1.0) * u_how.z; return; }
  bool facet = make > 4.5, metal = make > 0.5 && make < 1.5, rubber = make > 1.5 && make < 2.5, glass = make > 2.5 && make < 3.5;
  vec3 skin = facet ? vec3(0.035, 0.036, 0.044) : tone * (v_skin.r > -0.5 ? 1.0 : 0.6);
  float gloss = glass ? 90.0 : rubber ? 26.0 : metal ? 22.0 : 9.0, shine = glass ? 1.2 : rubber ? 0.55 : metal || facet ? 0.45 : 0.06;
  if (metal) {                    // plates with seams, some darker, some worn
    vec2 q = v_uv * 0.55, cell = floor(q * vec2(0.5, 1.0) + vec2(0.5 * mod(floor(q.y), 2.0), 0.0)), f = fract(q * vec2(0.5, 1.0) + vec2(0.5 * mod(floor(q.y), 2.0), 0.0)); vec2 e = min(f, 1.0 - f) / vec2(0.5, 1.0) / 0.55, w = fwidth(v_uv) * 1.2 + 0.012;
    float seam = smoothstep(0.0, 1.0, min(e.x / w.x, e.y / w.y)), seen = smoothstep(0.35, 0.10, max(w.x, w.y)), h = hash(cell + v_skin.xy * 40.0), rim = min(v_rim.x, min(v_rim.y, v_rim.z));
    skin *= mix(1.0, (0.45 + 0.55 * seam) * (0.78 + 0.44 * h), seen); shine *= mix(1.0, 0.6 + 0.8 * h, seen); skin *= 1.0 + 0.9 * smoothstep(0.05, 0.0, rim) * seen;
  }
  vec3 to = own > 0.5 ? normalize(vec3(-v_at.x * 0.02, 0.15, 1.0)) : normalize(vec3(-v_at.x * 0.6, 11.0, -${STAGE}.0 - v_at.z)), sun_ = u_day.rgb * smoothstep(-0.02, 0.05, u_sun.y) * (facet ? 0.35 : 1.0);
  float near = own > 0.5 ? 0.35 : clamp(1.2 - length(v_at.xz - vec2(0.0, -${STAGE}.0)) / 95.0, 0.12, 1.0), rim_ = pow(1.0 - max(dot(n, look), 0.0), 3.0);
  vec3 wash = (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(v_at.x * 0.09 + beat.x * 0.2)) * (0.5 + 0.7 * beat.y + 0.6 * sound.x) + hot.rgb * 0.08) * rig.x * near + hot.rgb * rig.y * 0.5;
  vec3 open_ = 0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb + 0.30 * textureLod(u_fall, vec2(0.5, 0.45), 6.0).rgb;
  vec3 light = wash * max(dot(n, to) * 0.85 + 0.15, 0.0) + (below.rgb * 2.0 + above.rgb * 1.6) * (0.4 + 0.4 * n.y) + open_ * (1.5 + 0.8 * n.y) + sun_ * (1.0 + 1.2 * show.z) * max(dot(n, u_sun.xyz), 0.0);
  if (own < 0.5 && far < 60.0) light += pooled(v_at, n);
  light *= mix(0.45, 1.0, own > 0.5 ? 1.0 : smoothstep(0.0, 2.2, v_at.y));                     // (dark at its foot)
  vec3 c = skin * light + shine * (wash * pow(max(dot(n, normalize(to + look)), 0.0), gloss) + sun_ * pow(max(dot(n, normalize(u_sun.xyz + look)), 0.0), gloss) * 2.0) + rim_ * (wash * 0.35 + open_ * 0.6 + sun_ * 0.05) * (glass ? 1.4 : rubber ? 1.0 : 0.5);
  if (facet) {                    // folded sheets with a line of light in each fold, each with its part of the sound
    vec4 s = told(v_uv.x, v_uv.y); float rim = min(v_rim.x, min(v_rim.y, v_rim.z)), w = max(fwidth(rim), 0.02), line = smoothstep(0.10 + w, 0.05, rim), thin = fwidth(v_at.y) * 2.6, soft = exp(-rim * 1.6) * mix(0.35 + 0.65 * smoothstep(0.10, 0.10 + thin + 0.05, abs(fract(v_at.y * 2.6) - 0.5)), 0.82, clamp(thin * 1.5, 0.0, 1.0)); vec3 t = v_skin.r < -2.5 ? hot.rgb : shade(fract(v_uv.x * 0.9 + 0.015 * beat.x));
    c += (t * (line * (0.35 + 1.9 * s.r) + soft * (0.04 + 0.20 * min(s.r * s.r, 1.2))) + hot.rgb * hits(v_uv.y).x * hits(v_uv.y).x * (0.5 * line + 0.05 * soft)) * rig.x * u_how.w;
  }
  c = mix(c, below.rgb + mix(a.rgb, b.rgb, 0.5) * 0.012 * rig.x, (1.0 - exp(-far * 0.006)) * (1.0 - 0.6 * own));
  c += shade(fract(v_at.y * 0.05 + 0.1)) * fresh * 0.7;
  o = vec4(c * u_how.z, u_how.z);
}`;
  // the signs, over their holder's hands and turned to you
  const SIGN = `${HEAD}
in vec4 a_who;
in vec2 a_turn;
in vec4 a_move;
in float a_row;
uniform highp isampler2D u_pose;
uniform vec4 u_boards[${SIGNS}];   // (metres across, how it is tilted, how much of its cell is board, whether it glows)
out vec3 v_at;
out vec2 v_uv;
flat out float v_cell;
vec3 joint(int j) { return vec3(texelFetch(u_pose, ivec2(j, int(a_row)), 0).xyz) / ${joints.fine}.0; }
void main() {
  vec3 hand = 0.5 * (joint(5) + joint(8)), chest = joint(1); float c = cos(a_turn.x), d = sin(a_turn.x);
  bool pole = gl_VertexID > 5; int k = gl_VertexID % 6; vec2 q = vec2(k == 1 || k == 2 || k == 4 ? 1.0 : -1.0, k == 2 || k == 4 || k == 5 ? 1.0 : -1.0);
  vec3 foot = vec3(a_who.x + a_move.x, a_turn.y, a_who.y + a_move.y), at = vec3(c * hand.x + d * hand.z, hand.y, -d * hand.x + c * hand.z) * a_who.z + foot;
  vec2 to = normalize(eye.xz - at.xz); vec3 side = vec3(to.y, 0.0, -to.x); float tilt = 0.10 * sin(eye.w * 1.3 + a_who.w * 40.0) + 0.30 * (hand.x - chest.x) + u_boards[gl_InstanceID].y, half_ = 0.5 * u_boards[gl_InstanceID].x, tall = half_ * 0.75;
  vec3 up_ = normalize(vec3(0.0, 1.0, 0.0) + side * tilt); side = normalize(side - up_ * dot(side, up_));
  at += pole ? side * q.x * 0.021 + up_ * (q.y > 0.0 ? 0.50 : -0.35) : side * q.x * half_ + up_ * (0.28 + tall * (u_boards[gl_InstanceID].z + q.y)) + vec3(to.x, 0.0, to.y) * 0.03;
  v_at = at; v_uv = pole ? vec2(-1.0) : q * 0.5 + 0.5; v_cell = float(gl_InstanceID);
  gl_Position = a_turn.y < -1.0 || half_ < 0.01 ? vec4(2.0, 2.0, 2.0, 1.0) : view * vec4(at, 1.0);
}`;
  const SIGN_LIGHT = `${HEAD}${POOLED}
uniform sampler2D u_signs, u_fall;
uniform vec4 u_sun, u_day, u_boards[${SIGNS}];
in vec3 v_at;
in vec2 v_uv;
flat in float v_cell;
out vec4 o;
void main() {
  vec4 board = v_uv.x < -0.5 ? vec4(0.58, 0.48, 0.37, 1.0) : texture(u_signs, vec2(v_uv.x, (v_cell + 1.0 - v_uv.y) / ${SIGNS}.0));
  float edge = clamp((board.a - 0.5) / max(fwidth(board.a), 0.02) + 0.5, 0.0, 1.0), glows = v_uv.x < -0.5 ? 0.0 : u_boards[int(v_cell)].w; if (edge < 0.05) discard;
  vec3 skin = pow(board.rgb / max(board.a, 0.1), vec3(2.2)), n = normalize(vec3(0.35 * (v_uv.x - 0.5), 0.25, 1.0));  // (bent a little)
  vec3 open_ = 0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb, wash = mix(mix(a.rgb, b.rgb, 0.5), vec3(dot(mix(a.rgb, b.rgb, 0.5), vec3(0.33))), 0.55) * rig.x * (0.45 + 0.35 * beat.y);
  o = vec4(skin * (wash + 0.7 * pooled(v_at, n) + 0.09 + above.rgb * 2.0 + open_ * 1.6 + u_day.rgb * 0.8 * smoothstep(-0.02, 0.05, u_sun.y)) + skin * glows * (1.5 + 0.9 * beat.y), edge);
}`;
  // fireworks: a comet climbs, and its stars burst as the beat falls. A star is drawn as the way it has just flown
  const SHELLS = `${HEAD}${RIBBON}
uniform vec4 u_shell, u_burst, u_one, u_two;   // (where it bursts and how long ago, its kind, size, a number of its own and the climb's seconds, its two colours)
in vec2 a_corner;
in vec4 a_seed;                 // (its way out, evenly over a sphere, and a number)
flat out vec3 v_light;
flat out float v_soft;
out vec2 v_uv;
const float GO = 2.3;
vec3 there(vec3 way, float big, float age, float drop) { return u_shell.xyz + way * big * (1.0 - exp(-GO * age)) - vec3(0.0, drop * (age - (1.0 - exp(-1.2 * age)) / 1.2), 0.0); }
void main() {
  float kind = u_burst.x, big = u_burst.y, age = u_shell.w, own = a_seed.w, r = fract(own * 37.7 + u_burst.z), r2 = fract(own * 91.3 + u_burst.z * 3.0), id = float(gl_InstanceID);
  v_soft = 0.0; v_uv = vec2(a_corner.x * 2.0 - 1.0, a_corner.y); v_across = 0.0; v_thin = 1.0; v_near = 1.0;
  gl_Position = vec4(2.0, 2.0, 2.0, 1.0); v_light = vec3(0.0);
  if (id < 0.5) {                 // the light it throws on its own smoke
    if (age < 0.0) return;
    vec4 P = view * vec4(u_shell.xyz - vec3(0.0, 0.4 * age, 0.0), 1.0); P.xy += v_uv * big * 1.5 / vec2(right.w, up.w);
    v_soft = 1.0; v_light = u_one.rgb * (0.85 * exp(-age * 5.0) + 0.14 * exp(-age * 0.9)); gl_Position = P; return;
  }
  if (age < 0.0) {                // the climb, slower the higher
    if (id > 46.0 || kind > 5.5) return;
    float k = -age / u_burst.w, late = (id - 1.0) / 46.0 * 0.20 + 0.02 * r, k0 = k + late; if (k0 > 1.0) return;
    vec3 low = vec3(u_shell.x * 0.72, 3.0, u_shell.z), p = mix(u_shell.xyz, low, k0 * k0), q = mix(u_shell.xyz, low, (k0 + 0.022) * (k0 + 0.022)); p += (vec3(r, r2, 0.5) - 0.5) * late * 5.0; q += (vec3(r, r2, 0.5) - 0.5) * late * 5.0;
    gl_Position = ribbon(q, p, a_corner, 0.16, 1.1 * ahead.w); v_light = mix(vec3(1.0, 0.66, 0.30), u_one.rgb, 0.35) * 3.2 * (1.0 - late * 4.6) * (0.4 + 0.6 * r); return;
  }
  vec3 way = a_seed.xyz; float speed = 0.90 + 0.12 * r, life = 1.9 + 0.7 * r2, drop = 3.4, back = 0.10, wide = 0.20, glitter = 0.0, late = 0.0; vec3 tint = u_one.rgb, end = u_one.rgb;
  if (kind < 0.5) end = mix(u_one.rgb, u_two.rgb, 0.8);
  else if (kind < 1.5) { back = 0.42; end = u_two.rgb; wide = 0.15; life = 2.3 + 0.6 * r2; }
  else if (kind < 2.5) { back = 0.75; life = 3.6 + 1.2 * r2; drop = 5.2; speed = 0.62 + 0.38 * r; tint = mix(vec3(1.0, 0.72, 0.36), u_one.rgb, 0.40); end = mix(vec3(1.0, 0.42, 0.12), u_one.rgb, 0.30); wide = 0.12; glitter = 0.7; }
  else if (kind < 3.5) { if (r < 0.55) { float t = 6.2832 * fract(own * 53.1), e = 0.5 + u_burst.z; vec3 u = vec3(cos(e), 0.0, sin(e)), v = vec3(-sin(e) * 0.45, 0.89, cos(e) * 0.45); way = u * cos(t) + v * sin(t); speed = 1.12; tint = end = u_two.rgb; } else speed *= 0.62; }
  else if (kind < 4.5) { float arm = floor(own * 15.0) / 15.0, t = 6.2832 * arm + u_burst.z; way = normalize(vec3(cos(t), 0.55 + 0.5 * fract(arm * 7.3), sin(t) * 0.7)) + (a_seed.xyz) * 0.045; late = 0.55 * r2; back = 0.35; drop = 5.0; life = 2.2; tint = mix(vec3(1.0, 0.76, 0.42), u_one.rgb, 0.5); end = u_two.rgb; wide = 0.24; }
  else if (kind < 5.5) { if (r < 0.40) { speed = 0.48; tint = end = u_two.rgb; back = 0.06; } else glitter = 0.8; }
  else { way = normalize(vec3(a_seed.x * 0.42, 0.55 + 0.9 * abs(a_seed.y), a_seed.z * 0.25)); speed = 0.35 + 0.65 * r; back = 0.22; drop = 8.0; life = 1.3 + 0.5 * r2; glitter = 0.6; tint = mix(hot.rgb, u_one.rgb, 0.6); end = u_two.rgb; }
  float at_ = age - late * 0.35, k = at_ / life; if (at_ < 0.0 || k > 1.0) return;
  vec3 p = there(way, big * speed, at_, drop), q = there(way, big * speed, max(at_ - back * min(1.0, 0.35 + k), 0.0), drop); if (p.y < 1.0) return;
  gl_Position = ribbon(q, p, a_corner, wide, 1.15 * ahead.w);
  float spark = mix(1.0, 0.25 + 1.9 * step(0.55, fract(r * 31.0 + eye.w * (6.0 + 5.0 * r2))), glitter * smoothstep(0.35, 0.75, k));
  v_light = mix(mix(tint, end, smoothstep(0.25, 0.75, k)), vec3(1.0, 0.95, 0.88), 0.6 * exp(-k * 18.0)) * pow(1.0 - k, 1.3) * spark * (3.0 + 2.4 * exp(-k * 11.0)) * (0.22 + 0.78 * a_corner.x * a_corner.x);
}`;
  const SHELLS_LIGHT = `${HEAD}
uniform sampler3D u_smoke;
in float v_across, v_thin, v_near;
in vec2 v_uv;
flat in vec3 v_light;
flat in float v_soft;
out vec4 o;
void main() {
  if (v_soft > 0.5) { float r = dot(v_uv, v_uv), n = textureLod(u_smoke, vec3(v_uv * 0.35 + v_light.rg, eye.w * 0.03), 0.0).r; o = vec4(v_light * (0.30 * exp(-r * 7.0) + 0.55 * exp(-r * 3.0) * smoothstep(0.30, 0.75, n)) * smoothstep(1.0, 0.6, r), 0.0); return; }
  float d = abs(v_across); o = vec4(v_light * v_thin * v_near * (smoothstep(0.6, 0.1, d) + 0.25 * exp(-d * d * 5.0) * (1.0 - d)), 0.0);
}`;
  return { solid: [SOLID, SOLID_LIGHT], sign: [SIGN, SIGN_LIGHT], shells: [SHELLS, SHELLS_LIGHT] };
};

// ---- the store: builds the programs, keeps the meshes and draws them
export const store = (kit, program, SHADERS) => {
  const { gl } = kit, D = Object.fromEntries(Object.entries(SHADERS).map(([name, code]) => [name, program(...code)])), kept = {}, still = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  const point = (p, name, size, stride, offset, each = 0) => { const at = gl.getAttribLocation(p, name); if (at < 0) return; gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, size, gl.FLOAT, false, 4 * stride, 4 * offset); gl.vertexAttribDivisor(at, each); };
  const mesh = (name, make) => (kept[name] ??= (() => {
    const data = make(), vao = gl.createVertexArray(), buffer = gl.createBuffer(), p = D.solid.p;
    gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    for (const [field, size, offset] of [["a_pos", 3, 0], ["a_norm", 3, 3], ["a_skin", 3, 6], ["a_make", 1, 9], ["a_uv", 2, 10], ["a_rim", 3, 12]]) point(p, field, size, CORNER, offset);
    gl.bindVertexArray(null);
    return { vao, buffer, n: data.length / CORNER };
  })());
  // the stars of a shell: evenly over a sphere, in no order, so that any first part of them is a whole one
  const stars = gl.createBuffer(), sky = gl.createVertexArray(), corner = gl.createBuffer(), seeds = Array.from({ length: STARS }, (_, i) => { const y = 1 - (2 * (i + 0.5)) / STARS, a = i * 2.39996, w = Math.sqrt(1 - y * y); return [w * Math.cos(a), y, w * Math.sin(a), (i * 0.61803398875) % 1]; }).sort((p, q) => p[3] - q[3]);
  gl.bindVertexArray(sky);
  gl.bindBuffer(gl.ARRAY_BUFFER, corner); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 1, 1, 0, -1, 1, 1, 0, 1]), gl.STATIC_DRAW); point(D.shells.p, "a_corner", 2, 2, 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, stars); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(seeds.flat()), gl.STATIC_DRAW); point(D.shells.p, "a_seed", 4, 4, 0, 1);
  gl.bindVertexArray(null);
  return {
    D, mesh,
    // begins to draw solid things: glow, whether they are the stage, how far faded in, how much their folds shine,
    // how far they have grown (their foot and height)
    solids(set, glow, own = 0, there = 1, folds = 1, grown = 1, foot = 0, high = 46) { gl.useProgram(D.solid.p); set(D.solid.at); gl.uniform4f(D.solid.at.u_how, glow, own, there, folds); gl.uniform3f(D.solid.at.u_grown, grown, foot, high); },
    draw(m, at = still) { gl.uniformMatrix4fv(D.solid.at.u_at, false, at); gl.bindVertexArray(m.vao); gl.drawArrays(gl.TRIANGLES, 0, m.n); },
    fireworks(list, W, H, share) {
      const { at, p } = D.shells;
      gl.useProgram(p); gl.uniform2f(at.u_sheet, W, H); gl.bindVertexArray(sky);
      for (const s of list) { if (s.age > 5 || s.age < -s.climb) continue; gl.uniform4f(at.u_shell, s.x, s.y, s.z, s.age); gl.uniform4f(at.u_burst, s.kind, s.size, s.own, s.climb); gl.uniform4f(at.u_one, ...s.one, 1); gl.uniform4f(at.u_two, ...s.two, 1); gl.drawArraysInstanced(gl.TRIANGLES, 0, 6, s.age < 0 ? 47 : Math.round(STARS * share)); }
    },
  };
};
// a thing's place as a matrix: turned about y, then tipped forward and to its side
export const stood = (out, [x, y, z], turn, size = 1, pitch = 0, roll = 0) => {
  const c = Math.cos(turn), s = Math.sin(turn), a = Math.cos(pitch), b = Math.sin(pitch), e = Math.cos(roll), f = Math.sin(roll);
  out.set([(c * e + s * b * f) * size, a * f * size, (-s * e + c * b * f) * size, 0, (-c * f + s * b * e) * size, a * e * size, (s * f + c * b * e) * size, 0, s * a * size, -b * size, c * a * size, 0, x, y, z, 1]);
  return out;
};
