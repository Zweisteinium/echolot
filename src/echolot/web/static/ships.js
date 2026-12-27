// Out in space: the ship on whose deck the crowd dances, a station and two ships that keep it company. They are built
// here from armoured blades, layered plates and lit machinery, and painted by a program of their own. Shadows are worked
// out on the graphics card once a ship stands. How open each corner lies (its ambient light) comes with the page, as
// ships.bin

const TAU = 2 * Math.PI, clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi), mix = (a, b, f) => a + (b - a) * f;
const add = (p, q, k = 1) => [p[0] + k * q[0], p[1] + k * q[1], p[2] + k * q[2]], from = (p, q) => [p[0] - q[0], p[1] - q[1], p[2] - q[2]], dot = (p, q) => p[0] * q[0] + p[1] * q[1] + p[2] * q[2];
const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]], one = (p) => { const l = Math.hypot(p[0], p[1], p[2]) || 1; return [p[0] / l, p[1] / l, p[2] / l]; };
const toward = (p, q, f) => [mix(p[0], q[0], f), mix(p[1], q[1], f), mix(p[2], q[2], f)], middle = (points) => points.reduce((m, p) => add(m, p, 1 / points.length), [0, 0, 0]);
// throws of a die that fall the same each time
const lot = (seed) => () => { seed = (Math.imul(seed ^ (seed >>> 15), 0x2c1b3c6d) + 0x9e3779b9) | 0; return ((seed ^ (seed >>> 13)) >>> 0) / 4294967296; };

// ---- what a face is made of, and its paint. dye: the light on it or in it, along the show's colours (0 to 1) or one of
// the fixed ones
const PLATE = 0, PANES = 1, LIGHT = 2, FLAME = 3, GLASS = 4, BARE = 5, LIVERY = 6;
const HOT = 1.05, COLD = 1.10, WARM = 1.15, RED = 1.20;
const STEEL = [0.150, 0.160, 0.182], DEEP = [0.072, 0.077, 0.090], PALE = [0.215, 0.226, 0.250], CORE = [0.034, 0.036, 0.043], BLACK = [0.010, 0.011, 0.013];

// ---- the yard. A corner takes 32 bytes: place, normal, colour with the plate's own number, make with glow and dye, and
// how far it is from the face's three edges
const BYTES = 32;
// where the view can be (festival.js: steered). What looks away from all of it is never built
const EYES = [-1, 1].flatMap((x) => [1, 185].flatMap((y) => [-30, 185].map((z) => [150 * x, y, z])));
const yard = (seed, whole = false) => {
  const chance = lot(seed);
  let room = 1 << 19, data = new ArrayBuffer(room), F = new Float32Array(data), I = new Int8Array(data), U = new Uint8Array(data), S = new Uint16Array(data), n = 0;
  let M = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], plate = 0, hollow = 1;
  const at = (p) => [M[0] * p[0] + M[3] * p[1] + M[6] * p[2] + M[9], M[1] * p[0] + M[4] * p[1] + M[7] * p[2] + M[10], M[2] * p[0] + M[5] * p[1] + M[8] * p[2] + M[11]];
  const corner = (p, m, skin, make, glow, dye, r0, r1, r2) => {
    if ((n + 1) * BYTES > room) { const old = U; room *= 2; data = new ArrayBuffer(room); F = new Float32Array(data); I = new Int8Array(data); U = new Uint8Array(data); S = new Uint16Array(data); U.set(old); }
    const f = n * 8, b = n * BYTES, s = n * 16;
    F[f] = p[0]; F[f + 1] = p[1]; F[f + 2] = p[2];
    I[b + 12] = Math.round(m[0] * 127); I[b + 13] = Math.round(m[1] * 127); I[b + 14] = Math.round(m[2] * 127);
    for (let i = 0; i < 3; i++) U[b + 16 + i] = Math.round(255 * Math.sqrt(Math.min(skin[i], 1)));
    U[b + 19] = plate; U[b + 20] = make; U[b + 21] = Math.round(255 * clamp(glow)); U[b + 22] = Math.round(200 * dye);
    S[s + 12] = Math.min(r0 * 1000, 65535); S[s + 13] = Math.min(r1 * 1000, 65535); S[s + 14] = Math.min(r2 * 1000, 65535);
    n += 1;
  };
  const shown = (p, m) => whole || EYES.some((eye) => (eye[0] - p[0]) * m[0] + (eye[1] - p[1]) * m[1] + (eye[2] - p[2]) * m[2] > 0);
  const off = (p, a, b) => { const d = one(from(b, a)), w = from(p, a), k = dot(w, d); return Math.hypot(w[0] - k * d[0], w[1] - k * d[1], w[2] - k * d[2]); };
  // a flat face. inside: a point behind it, so that it looks the other way. glow: one number, or one for each corner
  const face = (points, skin, { make = PLATE, inside = null, glow = 0, dye = 0 } = {}) => {
    const w = points.map(at); let m = one(cross(from(w[1], w[0]), from(w[2], w[0])));
    if (inside && dot(m, from(middle(w), at(inside))) * hollow < 0) m = [-m[0], -m[1], -m[2]];
    if (inside && !shown(w[0], m)) return;
    const lit = Array.isArray(glow) ? glow : null, last = w.length - 2;
    for (let i = 1; i <= last; i++) {
      const p = w[0], q = w[i], r = w[i + 1];
      corner(p, m, skin, make, lit ? lit[0] : glow, dye, i === 1 ? 0 : 60, off(p, q, r), i === last ? 0 : 60);
      corner(q, m, skin, make, lit ? lit[i] : glow, dye, i === 1 ? 0 : 60, 0, i === last ? off(q, r, p) : 60);
      corner(r, m, skin, make, lit ? lit[i + 1] : glow, dye, i === 1 ? off(r, p, q) : 60, 0, i === last ? 0 : 60);
    }
  };
  // a body through outlines with as many points each. caps: which of its ends are closed
  const loft = (outlines, skin, o = {}) => {
    plate = Math.floor(chance() * 256);
    const heart = middle(outlines.map(middle)), { caps = [1, 1], glows = null } = o;
    for (let i = 0; i + 1 < outlines.length; i++) {
      const a = outlines[i], b = outlines[i + 1], inside = toward(middle(a), middle(b), 0.5), glow = glows ? [glows[i], glows[i], glows[i + 1], glows[i + 1]] : o.glow || 0;
      for (let k = 0; k < a.length; k++) { const m = (k + 1) % a.length; face([a[k], a[m], b[m], b[k]], skin, { ...o, inside, glow }); }
    }
    if (caps[0]) face(outlines[0], skin, { ...o, inside: heart, glow: glows ? glows[0] : o.glow || 0 });
    if (caps[1]) face(outlines[outlines.length - 1], skin, { ...o, inside: heart, glow: glows ? glows[glows.length - 1] : o.glow || 0 });
  };
  // a box around the middle `c`. slim: how much narrower its top is
  const box = (c, [w, h, d], skin, o = {}) => {
    const ring = (y, k) => [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, z]) => [c[0] + (x * w * k) / 2, c[1] + y * h, c[2] + (z * d * k) / 2]);
    loft([ring(-0.5, 1), ring(0.5, o.slim || 1)], skin, o);
  };
  // a round pipe along points
  const pipe = (points, r, skin, o = {}) => {
    const sides = o.sides || 8, wide = (i) => (typeof r === "function" ? r(i / (points.length - 1)) : r), rows = [], outs = [];
    let side = null; plate = Math.floor(chance() * 256);
    points.forEach((p, i) => {
      const way = one(from(points[Math.min(i + 1, points.length - 1)], points[Math.max(i - 1, 0)]));
      side = one(side ? add(side, way, -dot(side, way)) : cross(way, Math.abs(way[1]) > 0.9 ? [1, 0, 0] : [0, 1, 0]));
      const up = cross(way, side), row = [], out = [];
      for (let k = 0; k <= sides; k++) { const a = (k / sides) * TAU, m = [0, 1, 2].map((j) => side[j] * Math.cos(a) + up[j] * Math.sin(a)); row.push(add(p, m, wide(i))); out.push(m); }
      rows.push(row); outs.push(out);
    });
    const spun = (m) => one([M[0] * m[0] + M[3] * m[1] + M[6] * m[2], M[1] * m[0] + M[4] * m[1] + M[7] * m[2], M[2] * m[0] + M[5] * m[1] + M[8] * m[2]]), make = o.make ?? BARE, glow = (i) => (o.glows ? mix(o.glows[0], o.glows[1], i / (rows.length - 1)) : o.glow || 0);
    for (let i = 0; i + 1 < rows.length; i++) for (let k = 0; k < sides; k++) if ([k, k + 1].some((j) => shown(at(rows[i][j]), spun(outs[i][j])))) for (const [a, b] of [[i, k], [i + 1, k], [i + 1, k + 1], [i, k], [i + 1, k + 1], [i, k + 1]]) corner(at(rows[a][b]), spun(outs[a][b]), skin, make, glow(a), o.dye || 0, 60, 60, 60);
    if (o.caps !== false) for (const i of [0, rows.length - 1]) if (wide(i) > 0.02) face(rows[i].slice(0, -1), skin, { ...o, make, inside: points[i ? i - 1 : 1], glow: glow(i) });
  };
  // a bar of light from p to q, lying on a face that looks along `up`
  const strip = (p, q, up, wide, dye, high = 0.14) => {
    const s = one(cross(from(q, p), up)), u = one(cross(s, from(q, p))), ring = (c) => [add(c, s, wide / 2), add(add(c, s, wide / 2), u, high), add(add(c, s, -wide / 2), u, high), add(c, s, -wide / 2)];
    loft([ring(p), ring(q)], PALE, { make: LIGHT, dye });
  };
  const on = ([p, q, r, s], u, v) => toward(toward(p, q, u), toward(s, r, u), v);
  // armour over a face of four corners (p to q along it, p to s up), in rows of long plates that stand out of it. A row
  // keeps its height and colour, its plates have the same corner cut. Machinery lies in the few gaps, slats and hatches
  // gather in places. glow: how much light falls on it at its foot and head. paint: a colour for a row, by its number
  const armour = (four, inside, o = {}) => {
    const { size = [16, 5], high = 0.6, gap = 0.13, open = 0.05, skin = STEEL, make = PLATE, glow = [0, 0], dye = 0, busy = 0.35, base = true, paint = null, stripe = -1 } = o;
    const [p, q, r, s] = four, L = (Math.hypot(...from(q, p)) + Math.hypot(...from(r, s))) / 2, H = (Math.hypot(...from(s, p)) + Math.hypot(...from(r, q))) / 2;
    if (L < 0.3 || H < 0.3) return;
    let m = one(cross(from(r, p), from(s, q))); if (dot(m, from(middle(four), inside)) < 0) m = [-m[0], -m[1], -m[2]];
    m = m.map((x) => x * hollow);
    const along = Math.max(Math.round(L / size[0]), 1), up = Math.max(Math.round(H / size[1]), 1), lit = (v) => mix(glow[0], glow[1], v), busy_ = chance() < busy;
    if (base) face(four, CORE, { make: BARE, inside, glow: [lit(0), lit(0), lit(1), lit(1)], dye });
    const kept = hollow; hollow = 1;
    const slab = (u0, u1, v0, v1, foot, lift, tint, kind, cuts, number = 0) => {   // (one plate, its corners cut where `cuts` says)
      const w = (u1 - u0) * L, h = (v1 - v0) * H, c = Math.min(w, h) * 0.34, cu = c / L, cv = c / H, ring = [];
      const turn = [[u0, v0, 1, 0, 0, 1], [u1, v0, 0, 1, -1, 0], [u1, v1, -1, 0, 0, -1], [u0, v1, 0, -1, 1, 0]];
      turn.forEach(([u, v, au, av, bu, bv], k) => { if (cuts & (1 << k)) ring.push([u + bu * cu, v + bv * cv], [u + au * cu, v + av * cv]); else ring.push([u, v]); });
      const mid = [(u0 + u1) / 2, (v0 + v1) / 2], bevel = Math.min(0.35, 0.3 * (lift - foot) + 0.08), ku = 1 - (2 * bevel) / Math.max(w, 1), kv = 1 - (2 * bevel) / Math.max(h, 1);
      const low = ring.map(([u, v]) => add(on(four, u, v), m, foot)), top = ring.map(([u, v]) => add(on(four, mid[0] + (u - mid[0]) * ku, mid[1] + (v - mid[1]) * kv), m, lift)), g = ring.map(([, v]) => lit(v)), behind = add(on(four, ...mid), m, -4);
      plate = number || Math.floor(chance() * 256);
      for (let k = 0; k < low.length; k++) { const j = (k + 1) % low.length; face([low[k], low[j], top[j], top[k]], tint, { make: kind === LIVERY ? LIVERY : PLATE, inside: behind, glow: [g[k], g[j], g[j], g[k]], dye }); }
      face(top, tint, { make: kind, inside: behind, glow: g, dye });
    };
    const cut = chance() < 0.5 ? 2 : 4, number = 1 + Math.floor(chance() * 255);
    for (let j = 0; j < up; j++) {
      const cutsAt = [0], shift = 0.5 * (chance() - 0.5); for (let i = 1; i < along; i++) cutsAt.push((i + shift + 0.25 * (chance() - 0.5)) / along); cutsAt.push(1);
      const lift = high * (0.82 + 0.36 * chance()), tint = paint?.(j, up) || skin, look = j === stripe ? LIVERY : make;
      for (let i = 0; i < along; i++) {
        const u0 = cutsAt[i] + gap / L, u1 = cutsAt[i + 1] - gap / L, v0 = j / up + gap / H, v1 = (j + 1) / up - gap / H, w = (u1 - u0) * L, h = (v1 - v0) * H, kind = chance();
        if (w < 0.2 || h < 0.2) continue;
        if (kind < open) {                                                       // (machinery: boxes and pipes)
          for (let k = 0; k < 7; k++) { const a = mix(u0, u1, 0.85 * chance()), b = mix(v0, v1, 0.7 * chance()), x = Math.min((0.6 + 2.4 * chance()) / L, u1 - a), y = Math.min((0.4 + 1.0 * chance()) / H, v1 - b); slab(a, a + x, b, b + y, 0, high * (0.25 + 0.6 * chance()), chance() < 0.4 ? STEEL : DEEP, BARE, 0); }
          for (const v of [0.25, 0.6]) pipe([add(on(four, u0, mix(v0, v1, v)), m, 0.35 * high), add(on(four, u1, mix(v0, v1, v)), m, 0.35 * high)], 0.17, DEEP, { sides: 5, caps: false });
          continue;
        }
        slab(u0, u1, v0, v1, 0, lift, tint, look, w > 4 && h > 1.5 ? cut : 0, number);
        if (!busy_ || w < 4 || h < 2) continue;
        const a = mix(u0, u1, 0.08), b = mix(u0, u1, 0.92), c = mix(v0, v1, 0.2), d = mix(v0, v1, 0.8), k = chance();
        if (k < 0.30) slab(mix(a, b, 0.3 * chance()), mix(a, b, 0.6 + 0.4 * chance()), c, d, lift - 0.05, lift + 0.28, tint, look === LIVERY ? LIVERY : PLATE, cut, number);  // (a second plate on it)
        else if (k < 0.50) { const n = Math.min(Math.floor((d - c) * H / 0.55), 6), x = mix(a, b, 0.7 * chance()); for (let l = 0; l < n; l++) slab(x, Math.min(x + 3.4 / L, b), mix(c, d, l / n), mix(c, d, (l + 0.55) / n), lift - 0.03, lift + 0.16, DEEP, BARE, 0); }  // (slats)
        else if (k < 0.72) for (let l = 0, x = mix(a, b, 0.5 * chance()); l < 4 && x + 1.7 / L < b; l++, x += 2.1 / L) slab(x, x + 1.6 / L, mix(c, d, 0.25), mix(c, d, 0.75), lift - 0.03, lift + 0.20, DEEP, BARE, cut);  // (a row of hatches)
      }
    }
    hollow = kept;
  };
  // whatever `make` builds, turned (about x, then y, then z), scaled and moved
  const placed = (at_, { turn = 0, pitch = 0, roll = 0, size = 1 } = {}, make) => {
    const was = M, [a, b, c, d, e, f] = [Math.cos(turn), Math.sin(turn), Math.cos(pitch), Math.sin(pitch), Math.cos(roll), Math.sin(roll)];
    const axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]].map(([x, y, z]) => { [y, z] = [c * y - d * z, d * y + c * z]; [x, z] = [a * x + b * z, a * z - b * x]; [x, y] = [e * x - f * y, f * x + e * y]; return [x * size, y * size, z * size]; });
    const o = at(at_), move = (p) => { const q = at(p), z = at([0, 0, 0]); return from(q, z); };
    M = [...move(axes[0]), ...move(axes[1]), ...move(axes[2]), ...o];
    make(); M = was;
  };
  const both = (make) => { const was = M; make(1); M = [-was[0], -was[1], -was[2], ...was.slice(3)]; make(-1); M = was; };
  const inward = (make) => { hollow = -1; make(); hollow = 1; };
  // a long body along a bent path, armoured in lengths (cuts) with its glowing inside in the gaps. size: half as wide and
  // half as high at each point, out: where its width goes, edge: the profile's corners that carry a line of light
  const KNIFE = [[1, 0], [0.42, 0.66], [-0.30, 1], [-1, 0.52], [-1, -0.52], [-0.30, -1], [0.42, -0.66]];
  const blade = ({ path, size, out = [1, 0, 0], profile = KNIFE, cuts = [[0, 1]], step = 14, plates = [16, 6], dye = 0.1, edge = [], high = 0.6, open = 0.10, busy = 0.35, skin = STEEL, make = null, lit = 0, straight = false, paint = null, stripe = null }) => {
    const N = path.length - 1, curve = (list, t) => { const x = clamp(t) * N, i = Math.min(Math.floor(x), N - 1), f = x - i; if (straight) return list[i].map((v, k) => mix(v, list[i + 1][k], f)); const g = (k) => list[clamp(k, 0, N)], [p0, p1, p2, p3] = [g(i - 1), g(i), g(i + 1), g(i + 2)]; return p1.map((v, k) => 0.5 * (2 * v + (p2[k] - p0[k]) * f + (2 * p0[k] - 5 * v + 4 * p2[k] - p3[k]) * f * f + (3 * v - p0[k] - 3 * p2[k] + p3[k]) * f * f * f)); };
    const ring = (t, k = 1) => {
      const c = curve(path, t), w = one(from(curve(path, Math.min(t + 0.01, 1)), curve(path, Math.max(t - 0.01, 0)))), u = one(add(out, w, -dot(out, w))); let v = cross(w, u); if (v[1] + 0.3 * v[0] < 0) v = v.map((x) => -x);
      const [a, b] = curve(size, t).map((x) => Math.max(x, 0.05) * k); return profile.map(([x, y]) => add(add(c, u, x * a), v, y * b));
    };
    let far = 0; for (let i = 0; i < 24; i++) far += Math.hypot(...from(curve(path, (i + 1) / 24), curve(path, i / 24)));
    const inner_ = Math.max(Math.round(far / 16), 3), from_ = cuts[0][0], to = cuts[cuts.length - 1][1];
    loft(Array.from({ length: inner_ + 1 }, (_, i) => ring(mix(from_ + 0.01, to - 0.01, i / inner_), 0.72)), DEEP, { make: BARE, glow: 0.9, dye });
    cuts.forEach(([t0, t1], piece) => {
      const steps = Math.max(Math.round(((t1 - t0) * far) / step), 1), rings = Array.from({ length: steps + 1 }, (_, i) => ring(mix(t0, t1, i / steps)));
      for (let i = 0; i < steps; i++) {
        const a = rings[i], b = rings[i + 1], inside = toward(middle(a), middle(b), 0.5);
        for (let k = 0; k < a.length; k++) { const j = (k + 1) % a.length; armour([a[k], b[k], b[j], a[j]], inside, { size: plates, high, open, busy, skin: paint?.(k, piece) || skin, stripe: stripe?.(k, piece) ? 0 : -1, make: make && make(k, piece) ? PANES : PLATE, glow: [lit, lit], dye }); }
        for (const k of edge) { const w = one(from(a[k], middle(a))); strip(add(a[k], w, high * 0.55), add(b[k], w, high * 0.55), w, 0.34, dye, 0.3); }
      }
      for (const [t, r] of [[t0, rings[0]], [t1, rings[steps]]]) if (t > from_ && t < to) { const c = middle(r), small = r.map((p) => toward(p, c, 0.26)); for (let k = 0; k < r.length; k++) { const j = (k + 1) % r.length; face([r[k], r[j], small[j], small[k]], STEEL, { inside: inside_(t, t0, t1), glow: [0.35, 0.35, 1, 1], dye }); } }
      function inside_(t) { return curve(path, t === t0 ? Math.min(t + 0.05, 1) : Math.max(t - 0.05, 0)); }
    });
    return { ring, at: (t) => curve(path, t) };
  };
  const ringed = (z, x0, x1, y0, y1, cut) => [[x0 + cut, y0, z], [x1 - cut, y0, z], [x1, y0 + cut, z], [x1, y1 - cut, z], [x1 - cut, y1, z], [x0 + cut, y1, z], [x0, y1 - cut, z], [x0, y0 + cut, z]];
  return { chance, face, loft, box, pipe, strip, armour, placed, both, inward, blade, ringed, done: () => new Uint8Array(data, 0, n * BYTES).slice() };
};

// ---- the ship, in parts, so that no frame has to build all of it. The crowd's deck lies at y = 0, its bow toward you
const DECK = { wide: 54, from: -10, slope: 0.61, tip: 62, back: -60 };  // (places.js draws the deck itself: u_low)
const bow = (z) => DECK.wide - Math.max(z - DECK.from, 0) * DECK.slope;
// the hull behind the stage, half of it: its outline from the keel to the trench on its back, at each z
const HULL = [
  [-62, [[0, -27], [30, -23], [57, -13], [65, -3], [65, 6], [61, 15], [50, 19], [30, 21], [12, 22]]],
  [-92, [[0, -29], [32, -25], [59, -14], [67, -3], [67, 6], [62, 15], [52, 21], [34, 27], [12, 29]]],
  [-128, [[0, -29], [32, -25], [58, -14], [67, -3], [67, 5], [60, 15], [49, 23], [34, 32], [12, 36]]],
  [-166, [[0, -26], [28, -22], [52, -13], [61, -4], [61, 4], [53, 13], [42, 22], [30, 32], [12, 37]]],
  [-204, [[0, -21], [23, -18], [42, -11], [51, -4], [51, 3], [44, 11], [35, 19], [25, 28], [11, 32]]],
  [-236, [[0, -16], [18, -14], [33, -9], [41, -4], [41, 2], [36, 9], [29, 15], [21, 21], [10, 23]]],
];
const PARTS = [() => {
  const { face, done } = yard(1);
  face([[bow(DECK.tip), 0, DECK.tip], [DECK.wide, 0, DECK.from], [DECK.wide, 0, DECK.back], [-DECK.wide, 0, DECK.back], [-DECK.wide, 0, DECK.from], [-bow(DECK.tip), 0, DECK.tip]], BLACK);
  return done();
}, () => {
  // the deck's edge: a rail of light, a walk below it, a glowing trench, a belt of armour and the bare keel
  const { armour, both, strip, box, pipe, loft, face, chance, done } = yard(3);
  const cuts = [62, 48, 34, 20, 5, -10, -27, -44, -62];
  const beam = (z) => { const w = bow(z), k = clamp((92 - z) / 60, 0.45, 1); return [[w, 0, z], [w + 0.5, 1.1, z], [w + 1.5, 1.1, z], [w + 2.0, -0.6, z], [w + 5.6, -1.2, z], [w + 4.4, -2.8, z], [w + 4.4, -4.6, z], [w + 9.5, -5.6, z], [w + 9.5, -9.5 * k - 1.5, z], [w * 0.86, -17 * k, z], [w * 0.40, -25 * k, z], [0, -27 * k, z]]; };
  both(() => {
    for (let i = 0; i + 1 < cuts.length; i++) {
      const p = beam(cuts[i]), q = beam(cuts[i + 1]), c = [bow((cuts[i] + cuts[i + 1]) / 2) * 0.5, -9, (cuts[i] + cuts[i + 1]) / 2], side = (k) => [p[k], q[k], q[k + 1], p[k + 1]];
      for (const k of [0, 1, 2]) face(side(k), k === 1 ? PALE : DEEP, { inside: k ? c : [90, 0, c[2]] });
      armour(side(3), c, { size: [16, 3], high: 0.25, open: 0, glow: [0.7, 0.1], dye: 0.05, busy: 0.2 });
      for (const k of [4, 5]) face(side(k), CORE, { make: BARE, inside: c, glow: 0.8, dye: 0.5 });
      armour(side(6), c, { size: [16, 6], high: 0.6, glow: [0.9, 0], dye: 0.5, open: 0, stripe: i === 5 || i === 2 ? 0 : -1, skin: PALE });
      armour(side(7), c, { size: [16, 7], high: 0.9, open: 0.04, busy: 0.7, make: i % 2 ? PANES : PLATE });
      for (const k of [8, 9, 10]) armour(side(k), c, { size: [18, 7], skin: DEEP, high: 0.7, open: 0.14, busy: 0.6, glow: k === 8 ? [0, 0] : [0, 0.12], dye: 0.7 });
      strip(add(p[1], [0.5, 0, 0]), add(q[1], [0.5, 0, 0]), [0, 1, 0], 0.30, 0.05); strip(add(p[5], [0.1, -0.9, 0]), add(q[5], [0.1, -0.9, 0]), [1, 0, 0], 0.5, 0.5);
      for (let k = 0; k < 3; k++) { const z = mix(cuts[i], cuts[i + 1], (k + 0.5) / 3), w = bow(z); loft([[[w + 4.2, -5.4, z + 0.5], [w + 4.2, -5.4, z - 0.5], [w + 4.2, -1.2, z - 0.5], [w + 4.2, -1.2, z + 0.5]], [[w + 9.8, -6.2, z + 0.5], [w + 9.8, -6.2, z - 0.5], [w + 5.9, -1.3, z - 0.5], [w + 5.9, -1.3, z + 0.5]]], STEEL, { glow: 0.3, dye: 0.5 }); }
      // posts with a lamp, and ribs under the keel
      box([bow(cuts[i + 1]) + 1.2, 1.4, cuts[i + 1] + 1], [1.6, 2.0, 1.9], STEEL, { slim: 0.7 }); box([bow(cuts[i + 1]) + 0.4, 1.9, cuts[i + 1] + 1], [0.24, 0.24, 1.2], PALE, { make: LIGHT, dye: WARM });
      const rib = beam(mix(cuts[i], cuts[i + 1], 0.5)).slice(8).map((v) => add(v, [0, -1.2, 0])); for (let k = 0; k < 3; k++) pipe([rib[k], rib[k + 1]], 0.8, DEEP, { sides: 6, caps: false });
    }
    // the prow: two tines beside the great gun's mouth
    const tine = (z, k) => [[4.2, mix(-1.0, -4.0, k ** 3), z], [mix(12.5, 4.9, k), mix(-1.0, -4.0, k ** 3), z], [mix(20, 5.2, k), mix(-6, -4.9, k), z], [mix(14, 4.9, k), mix(-15, -5.6, k), z], [4.2, mix(-15, -5.6, k), z]];
    const stations = [[62, 0], [72, 0.22], [73, 0.22], [86, 0.55], [87, 0.55], [106, 0.84], [124, 1]].map(([z, k]) => [z, k]);
    for (const [i, j] of [[0, 1], [2, 3], [4, 5]]) { const a = tine(...stations[i]), b = tine(...stations[j]), c = toward(middle(a), middle(b), 0.5); for (let k = 0; k < 5; k++) armour([a[k], b[k], b[(k + 1) % 5], a[(k + 1) % 5]], c, { size: [14, 7], high: 0.45, open: 0, stripe: i === 2 && k === 1 ? 0 : -1, skin: k < 2 ? PALE : STEEL, glow: k === 4 ? [0.8, 0.8] : [0, 0], dye: 0.3 }); face(a, DEEP, { inside: c, glow: 0.5, dye: 0.3 }); face(b, DEEP, { inside: c, glow: 0.8, dye: 0.3 }); }
    loft([tine(...stations[5]), tine(...stations[6])], PALE, {}); loft([tine(72.9, 0.3).map((p) => toward(p, [8, -7, 72.9], 0.3)), tine(86.9, 0.6).map((p) => toward(p, [6, -5, 86.9], 0.3))], DEEP, { make: BARE, glow: 1, dye: 0.3 });
    strip([4.1, -4.5, 63], [4.1, -4.4, 105], [-1, 0, 0], 0.5, HOT); for (const [a, b] of [[63, 71], [74, 85], [88, 104]]) { const k = (z) => (z - 62) / 52, p = tine(a, k(a)), q = tine(b, k(b)), n = [0.7, 0.7, 0]; strip(add(toward(p[1], p[2], 0.5), n, 0.4), add(toward(q[1], q[2], 0.5), n, 0.4), n, 0.4, 0.05); }
    box([4.0, -4.7, 96], [1.4, 4.4, 5], DEEP, { glow: 0.5, dye: HOT }); box([4.0, -5.5, 80], [1.6, 6, 4], DEEP, { glow: 0.5, dye: HOT });
  });
  const tip = beam(62); face([[0, 0, 62], ...tip], DEEP, { inside: [0, -9, 40], glow: 0.2, dye: 0.3 });
  for (let i = 0; i < 6; i++) { const z = 63 + 5.5 * i, r = 3.6 - 0.12 * i; pipe(Array.from({ length: 13 }, (_, k) => [Math.cos((k / 12) * TAU) * r, -6 + Math.sin((k / 12) * TAU) * r, z]), 0.55, i % 2 ? STEEL : DEEP, { sides: 6, caps: false, glow: 0.7, dye: HOT }); }
  pipe([[0, -6, 58], [0, -6, 90]], 1.5, BLACK, { sides: 10, glow: 1, dye: HOT }); pipe([[0, -6, 90], [0, -6, 90.4]], 1.2, PALE, { make: LIGHT, dye: HOT, sides: 10 });
    return done();
}, () => {
  // the claws: a long armoured blade on each side, from the shoulders far past the bow, with space between it and the deck
  const { both, blade, box, strip, done } = yard(21);
  both(() => {
    const claw = blade({ path: [[64, -4, -182], [94, -1, -132], [104, 0, -62], [101, -3, 14], [88, -7, 66], [60, -13, 128]], size: [[3.5, 5], [8.5, 11], [9, 11.5], [7.6, 9.6], [6.6, 7.4], [0.3, 0.9]], straight: true, cuts: [[0, 0.385], [0.40, 0.595], [0.61, 0.79], [0.803, 1]], step: 20, plates: [18, 7], dye: 0.12, high: 0.75, busy: 0.6, open: 0.03, make: (k, piece) => piece < 3 && k === 3, lit: 0.05, paint: (k) => (k === 0 ? PALE : k > 3 ? DEEP : STEEL), stripe: (k, piece) => k === 0 && piece === 2 });
    // a keel of light along its inner side, and a crest on its back
    for (const [t0, t1] of [[0.08, 0.375], [0.41, 0.585], [0.62, 0.78], [0.815, 0.95]]) for (let i = 0; i < 6; i++) { const a = claw.ring(mix(t0, t1, i / 6)), b = claw.ring(mix(t0, t1, (i + 1) / 6)), n = [-1, 0, 0], y = 0.5; strip(add(toward(a[3], a[4], y), n, 1.3), add(toward(b[3], b[4], y), n, 1.3), n, 0.7, 0.12, 0.35); }
    for (const [t0, t1, h] of [[0.10, 0.36, 9], [0.42, 0.56, 5.5]]) { const a = claw.ring(t0)[2], b = claw.ring(t1)[2]; blade({ path: [b, add(toward(b, a, 0.5), [2.5, h * 0.8, 0]), add(a, [5, h * 1.6, -9])], size: [[1.6, 0.4], [7, 0.9], [3.2, 0.35]], out: [0, 0.35, 0.94], straight: true, profile: [[1, 0], [0.3, 1], [-1, 0.5], [-1, -0.5], [0.3, -1]], step: 20, plates: [16, 6], high: 0.25, open: 0, dye: 0.6 }); }
    for (let i = 0; i < 9; i++) { const c = claw.ring(0.14 + 0.05 * i)[2]; box(add(c, [1, 1.4, 0]), [2.4, 1.6, 3.6], i % 3 ? DEEP : STEEL, { slim: 0.7 }); }
  });
  return done();
}, () => {
  // what holds the claws: a heavy arm at the shoulder and two open frames farther forward, with a lit line in each
  const { both, blade, pipe, box, strip, armour, done } = yard(23);
  both(() => {
    blade({ path: [[60, 1, -138], [78, 3, -134], [95, 1, -126]], size: [[17, 5.5], [12, 4.4], [14, 6]], out: [0, 0, 1], cuts: [[0, 0.52], [0.56, 1]], step: 20, plates: [16, 7], dye: 0.4, high: 0.6, straight: true, stripe: (k, piece) => piece === 1 && k === 1 });
    for (const [z, z2, y] of [[-52, -60, -5], [-20, -30, -5]]) {
      const a = [62, y, z], b = [96, y + 3, z2], c = [62, y, z - 13], d = [96, y + 3, z2 - 13], m = toward(a, d, 0.5);
      for (const [p, q] of [[a, b], [c, d]]) blade({ path: [p, toward(p, q, 0.5), q], size: [[1.9, 2.8], [1.3, 1.7], [1.9, 2.8]], out: [0, 0, 1], cuts: [[0, 0.34], [0.37, 0.63], [0.66, 1]], step: 30, plates: [20, 5], high: 0.3, open: 0, busy: 0.2, dye: 0.4 });
      for (const [p, q] of [[a, d], [c, b]]) pipe([p, m, q], 0.55, STEEL, { sides: 7 });
      for (const k of [0.25, 0.5, 0.75]) pipe([toward(a, b, k), toward(c, d, k)], 0.45, DEEP, { sides: 6, glow: 0.4, dye: 0.4 });
      box(m, [4.6, 3.4, 4.6], STEEL, { slim: 0.7 }); box(add(m, [0, 1.8, 0]), [3.2, 0.5, 3.2], DEEP, { slim: 0.8 }); box(add(m, [0, 2.1, 0]), [1.1, 0.3, 1.1], PALE, { make: LIGHT, dye: 0.4 });
      strip(add(a, [2, 2.0, -6.5]), add(b, [-2, 2.0, -6.5]), [0, 1, 0], 0.26, 0.4);
    }
  });
  return done();
}, () => {
  // the hull's skin
  const { both, armour, strip, face, done } = yard(31);
  both(() => {
    for (let i = 0; i + 1 < HULL.length; i++) {
      const [za, a] = HULL[i], [zb, b] = HULL[i + 1], A = a.map(([x, y]) => [x, y, za]), B = b.map(([x, y]) => [x, y, zb]), c = [0, 0, (za + zb) / 2];
      for (let k = 0; k < 8; k++) {
        const four = [A[k], B[k], B[k + 1], A[k + 1]], low = k < 2;
        armour(four, c, { size: low ? [18, 9] : [18, 6], high: low ? 0.8 : k > 4 ? 0.9 : 0.6, open: k === 3 ? 0 : 0.06, busy: 0.6, skin: low ? DEEP : k === 4 ? PALE : STEEL, make: k === 2 || k === 3 || k === 5 ? PANES : PLATE, glow: k === 3 ? [0.55, 0] : k === 4 ? [0.5, 0] : k === 5 ? [0.45, 0] : [0, 0], dye: 0.15 + 0.12 * k });
        if (k === 3 || k === 5) { const w = one([1, k === 5 ? 0.6 : -0.2, 0]); strip(add(A[k], w, 0.9), add(B[k], w, 0.9), w, 0.5, 0.15 + 0.12 * k, 0.3); }
      }
    }
    const [z, last] = HULL[HULL.length - 1]; face([[0, 23, z], ...last.slice().reverse().map(([x, y]) => [x, y, z])], DEEP, { inside: [0, 0, z + 30], make: BARE });
  });
  return done();
}, () => {
  // the trench along its back: walls, pipes, a line of light, and the reactor's foot
  const { both, armour, strip, pipe, box, chance, done, inward } = yard(33);
  for (let i = 0; i + 1 < HULL.length; i++) {
    const [za, a] = HULL[i], [zb, b] = HULL[i + 1], [xa, ya] = a[8], [xb, yb] = b[8], deep = 7;
    inward(() => {
      armour([[-xa, ya - deep, za], [-xb, yb - deep, zb], [xb, yb - deep, zb], [xa, ya - deep, za]], [0, ya + 20, (za + zb) / 2], { size: [9, 6], high: 0.5, open: 0.4, skin: DEEP, glow: [0.5, 0.5], dye: 0.55 });
      both(() => armour([[xa, ya - deep, za], [xb, yb - deep, zb], [xb, yb, zb], [xa, ya, za]], [0, (ya + yb) / 2, (za + zb) / 2], { size: [9, 7], high: 0.4, open: 0.12, skin: DEEP, glow: [0.95, 0.15], dye: 0.55 }));
    });
    both(() => { strip([xa - 0.8, ya - deep + 0.8, za], [xb - 0.8, yb - deep + 0.8, zb], [-0.7, 0.7, 0], 0.6, 0.55, 0.3); pipe([[5.5, ya - 5.2, za], [5.5, yb - 5.2, zb]], 1.1, STEEL, { caps: false }); pipe([[7.8, ya - 4.6, za], [7.8, yb - 4.6, zb]], 0.6, PALE, { caps: false, sides: 6 }); });
    pipe([[0, ya - 5.4, za], [0, yb - 5.4, zb]], 1.6, DEEP, { caps: false, sides: 10 });
    for (let k = 0; k < 6; k++) { const f = (k + 0.5) / 6, y = mix(ya, yb, f), z = mix(za, zb, f), x = mix(xa, xb, f); box([0, y - 4.9, z], [4.4, 3.4, 1.5], k % 2 ? STEEL : DEEP, { slim: 0.8, glow: 0.3, dye: 0.55 }); if (k % 3 === 1) { box([0, y - 0.6, z], [2 * x + 2, 1.3, 2.6], STEEL, { glow: 0.12, dye: 0.55 }); box([0, y - 1.4, z], [x, 0.3, 0.5], PALE, { make: LIGHT, dye: 0.55 }); } }
  }
    return done();
}, () => {
  // the front: two hangars, a brow over them, and the wall behind the stage
  const { both, armour, strip, pipe, box, loft, face, ringed, inward, chance, done } = yard(37);
  const [X0, X1, Y0, Y1, Z0, Z1] = [27, 58, 0.1, 12.4, -61.5, -100];
  both(() => {
    const mouth = ringed(Z0, X0, X1, Y0, Y1, 2.6), lip = ringed(Z0 + 3.2, X0 - 3.4, X1 + 3.4, Y0 - 0.2, Y1 + 3.6, 3.8), back = ringed(Z1, X0, X1, Y0, Y1, 2.6), c = [(X0 + X1) / 2, 6, -80];
    for (let k = 0; k < 8; k++) { const j = (k + 1) % 8; armour([mouth[k], mouth[j], lip[j], lip[k]], [c[0], 6, -90], { size: [12, 8], high: 0.35, open: 0, busy: 0.2, skin: PALE, glow: [0.6, 0], dye: COLD }); }
    for (let k = 0; k < 8; k++) { const j = (k + 1) % 8, m = toward(mouth[k], mouth[j], 0.5), up = one(from([c[0], 6, Z0], m)); if (k) strip(add(mouth[k], up, 0.2), add(mouth[j], up, 0.2), up, 0.45, 0.30, 0.3); }
    inward(() => { for (let k = 0; k < 8; k++) { const j = (k + 1) % 8; armour([mouth[k], back[k], back[j], mouth[j]], c, { size: [12, 6], high: 0.35, open: k ? 0.12 : 0, busy: 0.6, skin: k ? DEEP : STEEL, glow: [0.72, 0.72], dye: COLD }); } });
    armour([back[7], back[2], back[3], back[6]], [c[0], 6, Z1 - 20], { size: [8, 4], high: 0.5, open: 0.1, make: PANES, glow: [0.8, 0.5], dye: WARM });
    for (let i = 0; i < 6; i++) {
      const z = Z0 - 4 - 6.4 * i, r = ringed(z, X0, X1, Y0, Y1, 2.6), s = ringed(z - 1.1, X0, X1, Y0, Y1, 2.6), low = (p) => toward(p, [c[0], 6, p[2]], 0.055);
      for (let k = 1; k < 8; k++) { const j = (k + 1) % 8; loft([[r[k], r[j], low(r[j]), low(r[k])], [s[k], s[j], low(s[j]), low(s[k])]], STEEL, { glow: 0.5, dye: COLD }); }
      box([c[0] - 7, Y1 - 0.75, z - 3], [9, 0.3, 0.7], PALE, { make: LIGHT, dye: COLD }); box([c[0] + 7, Y1 - 0.75, z - 3], [9, 0.3, 0.7], PALE, { make: LIGHT, dye: COLD });
    }
    // two shuttles and cargo
    for (const [x, z, turn, big] of [[36, -76, 0.12, 1], [49, -83, -0.1, 1.1]]) shuttle_({ box, loft, pipe, strip, face }, [x, 0.4, z], turn, big);
    for (let i = 0; i < 14; i++) { const x = chance() < 0.5 ? X0 + 2.6 + 2 * chance() : X1 - 2.6 - 2 * chance(); box([x, 1.1 + (i % 3 === 0 ? 1.9 : 0), -66 - 30 * chance()], [2.1, 1.9, 3.0], [STEEL, DEEP, PALE][i % 3], { glow: 0.5, dye: COLD, make: i % 4 ? PLATE : LIVERY }); }
    // the brow, in two layers that stand out over the mouth
    const brow = [[[0, 13.0, -58], [30, 13.0, -56], [61, 13.0, -58], [66, 9, -66]], [[0, 18.0, -57], [28, 17.6, -53.5], [59, 16.6, -55.5], [67.5, 11.5, -66]], [[0, 22.5, -66], [28, 21.8, -64], [51, 19.8, -66], [63, 15.5, -76]]];
    for (let i = 0; i < 2; i++) for (let k = 0; k < 3; k++) armour([brow[i][k], brow[i][k + 1], brow[i + 1][k + 1], brow[i + 1][k]], [20, 10, -90], { size: [16, 6], high: 0.7, open: 0, busy: 0.7, skin: i ? STEEL : PALE, stripe: i === 1 && k === 2 ? 0 : -1, glow: i ? [0.05, 0] : [0.35, 0], dye: 0.3 });
    for (let k = 0; k < 3; k++) strip(add(brow[0][k], [0, -0.4, 0.6]), add(brow[0][k + 1], [0, -0.4, 0.6]), [0, -1, 0.2], 0.6, 0.30, 0.3);
    armour([[0, 0, -60.5], [24, 0, -60.5], [24, 13, -59], [0, 13, -59]], [10, 6, -90], { size: [12, 5], high: 0.6, open: 0.1, make: PANES, glow: [0.6, 0], dye: 0.2 });
    armour([[61, 0, -58.5], [65.5, -2, -63], [65.5, 9, -64], [61, 13, -58]], [50, 6, -80], { size: [10, 8], high: 0.4, glow: [0.3, 0], dye: 0.3 });
  });
  return done();
}, () => {
  // broad shields over the shoulders, lit from below, and what stands between them
  const { both, armour, loft, strip, pipe, box, chance, done } = yard(41);
  const shield = (outer, up, thick, dye, o = {}) => {            // (a thick plate of four corners that hovers over the hull)
    const c = middle(outer), low = outer.map((p) => toward(add(p, up, -thick), c, 0.05)), rim = outer.map((p) => add(p, up, -thick * 0.35));
    loft([low, rim, outer], STEEL, { glows: [0.5, 0.1, 0], dye, caps: [1, 0] }); armour(outer, low[0].map((v, i) => middle(low)[i] - up[i] * 9), { size: [22, 7.5], high: 0.45, open: 0.03, busy: 0.8, ...o });
  };
  both(() => {
    shield([[70, 19.5, -78], [73, 17, -132], [46, 31, -138], [44, 27.5, -86]], one([0.35, 0.94, 0.05]), 1.8, 0.35, { stripe: 0 });
    shield([[66, 23, -124], [60, 20, -190], [35, 36, -186], [40, 37.5, -130]], one([0.42, 0.9, -0.05]), 1.6, 0.6);
    shield([[40, 32.5, -90], [42, 39, -130], [16, 43, -134], [18, 35, -84]], one([0.15, 0.97, 0.2]), 1.6, 0.75);
    shield([[74, 5, -80], [76, 4, -118], [71, -12, -116], [69, -11, -84]], [1, 0, 0], 1.4, 0.2, { make: PANES, size: [18, 6] });
    shield([[70, 4, -146], [63, 3, -184], [57, -12, -180], [66, -12, -148]], one([1, 0, -0.2]), 1.4, 0.2, { make: PANES, size: [18, 6] });
    for (const [x, y, z] of [[66, 14, -90], [66, 14, -116], [58, 17, -140], [54, 16, -172], [46, 26, -100], [44, 30, -122], [32, 32, -100], [30, 34, -122], [44, 28, -150], [40, 28, -176]]) pipe([[x, y - 4, z], [x + 1, y + 6, z]], 1.2, DEEP, { sides: 8, glow: 0.4, dye: 0.5 });
    for (let i = 0; i < 8; i++) { const z = -88 - 6.2 * i; box([68.5, 0.5, z], [2.2, 6.5, 3.6], i % 2 ? DEEP : STEEL, { slim: 0.8 }); box([69.7, 0.5, z], [0.3, 4.2, 1.6], PALE, { make: LIGHT, dye: i % 4 === 1 ? WARM : 0.2 }); }
    for (let i = 0; i < 16; i++) { const z = -140 - 56 * chance(), x = 20 + 12 * chance(); box([x, 36.5 - (z + 150) * -0.03 - 0.12 * (x - 20) - 1.4, z], [1.5 + 3 * chance(), 2 + 2.6 * chance(), 2 + 4 * chance()], chance() < 0.5 ? STEEL : DEEP, { slim: 0.8 }); }
    strip([44.2, 26.9, -86], [46.2, 30.4, -138], [-0.6, 0.8, 0], 0.4, 0.35);
  });
  return done();
}, () => {
  // the wings: raised blades that bend forward like horns, and a smaller pair below
  const { both, blade, pipe, box, strip, loft, done } = yard(43);
  both(() => {
    const arm = (path, size, dye, k) => { const a = blade({ path, size, straight: true, out: [0, 0, 1], cuts: [[0, 0.47], [0.50, 1]], step: 26, plates: [20, 7], dye, high: 0.55 * k, busy: 0.6, open: 0.03, lit: 0.05, paint: (n) => (n > 3 ? DEEP : n === 0 ? PALE : STEEL), stripe: (n, piece) => n === 1 && piece === 1 }); for (const [t0, t1] of [[0.02, 0.46], [0.51, 0.97]]) { const p = a.ring(t0)[0], q = a.ring(t1)[0]; strip(add(p, [0, 0, 1], 0.5), add(q, [0, 0, 1], 0.5), [0, 0, 1], 0.55, dye, 0.4); } return a; };
    // at each arm's end a spear that points forward, with a drive at its back
    const spear = (path, size, out, dye) => { const a = blade({ path, size, out, straight: true, cuts: [[0.06, 0.32], [0.335, 0.655], [0.67, 1]], step: 24, plates: [18, 6], dye, high: 0.5, busy: 0.6, open: 0.03, lit: 0.06, paint: (n) => (n === 0 ? PALE : n > 4 ? DEEP : STEEL), stripe: (n, piece) => piece === 2 && (n === 1 || n === 6) }); for (const [t0, t1] of [[0.08, 0.31], [0.345, 0.645], [0.68, 0.93]]) for (const n of [3, 0]) { const p = a.ring(t0), q = a.ring(t1), w = one(from(p[n], middle(p))), at_ = (g) => (n ? toward(g[3], g[4], 0.5) : g[0]); strip(add(at_(p), w, 0.6), add(at_(q), w, 0.6), w, 0.5, dye, 0.4); } return a; };
    arm([[48, 13, -178], [96, 25, -190], [142, 50, -186]], [[23, 5.0], [18, 4.0], [13, 3.0]], 0.75, 1);
    const up = spear([[142, 51, -262], [145, 53, -222], [145, 53, -160], [136, 48, -72]], [[3.0, 2.6], [8.5, 4.2], [9.5, 4.6], [0.3, 0.3]], [0.64, 0.77, 0], 0.75);
    arm([[48, -13, -174], [88, -32, -184], [114, -56, -180]], [[18, 4.2], [14, 3.4], [10, 2.6]], 0.85, 0.9);
    const low = spear([[114, -57, -236], [116, -58, -206], [116, -58, -160], [108, -53, -92]], [[2.4, 2.0], [6.5, 3.2], [7, 3.4], [0.3, 0.3]], [0.70, -0.71, 0], 0.85);
    for (const [a, w] of [[up, 1], [low, 0.8]]) { const c = a.at(0.05); pipe([add(c, [0, 0, 2]), add(c, [0, 0, -4])], (k) => (3.4 + 0.5 * k) * w, DEEP, { sides: 14 }); pipe([add(c, [0, 0, -4]), add(c, [0, 0, -4.4])], 3.0 * w, PALE, { make: LIGHT, dye: 0.1, sides: 14 }); pipe([add(c, [0, 0, -4.4]), add(c, [0, 0, -16]), add(c, [0, 0, -34])], (k) => 2.9 * w * (1 - k), PALE, { make: FLAME, dye: 0.1, glows: [0.9, 0], sides: 14, caps: false }); const n = a.at(1); pipe([add(n, [0, 0, -1]), add(n, [0, 0, 9])], (k) => 0.35 * (1 - 0.7 * k), STEEL, { sides: 6 }); pipe([add(n, [0, 0, 9]), add(n, [0, 0, 9.7])], 0.4, PALE, { make: LIGHT, dye: RED }); }
  });
  return done();
}, () => {
  // four buttresses that carry the bridge, with the reactor burning between them
  const { both, blade, pipe, box, strip, loft, done } = yard(47);
  both(() => {
    const fore = blade({ path: [[47, 22, -126], [36, 44, -139], [24, 62, -150], [15, 79, -157]], size: [[13, 3.8], [9.5, 3.0], [7.5, 2.5], [7, 2.4]], out: [0, 0.25, 0.97], cuts: [[0, 0.36], [0.385, 0.68], [0.705, 1]], step: 20, plates: [16, 6], dye: 0.4, high: 0.5, busy: 0.6, open: 0.03, paint: (k) => (k === 0 ? PALE : STEEL), make: (k) => k === 2 || k === 5, lit: 0.10 });
    for (const [t0, t1] of [[0.02, 0.35], [0.40, 0.67], [0.72, 0.98]]) { const a = fore.ring(t0), b = fore.ring(t1), n = one(from(a[0], middle(a))); strip(add(a[0], n, 0.4), add(b[0], n, 0.4), n, 0.6, 0.4, 0.4); }
    blade({ path: [[34, 24, -212], [27, 48, -202], [16, 78, -186]], size: [[9, 3.0], [7, 2.4], [6, 2.0]], out: [0, 0, 1], cuts: [[0, 0.5], [0.53, 1]], step: 24, plates: [16, 6], dye: 0.6, high: 0.45, lit: 0.08 });
    pipe([[36, 40, -146], [22, 50, -178], [27, 48, -198]], 0.9, STEEL); pipe([[25, 60, -156], [8, 62, -166]], 0.8, STEEL, { glow: 0.2, dye: 0.5 });
  });
  const round = (y, r, n = 12, turn = 0) => Array.from({ length: n }, (_, k) => { const a = ((k + turn) / n) * TAU; return [Math.cos(a) * r, y, -168 + Math.sin(a) * r]; });
  loft([round(26, 13), round(37, 12), round(41, 8.5)], DEEP, { make: BARE, glows: [0, 0.2, 0.9], dye: 0.5 }); loft([round(70, 5), round(73, 9), round(78, 11)], DEEP, { make: BARE, glows: [1, 0.6, 0.1], dye: 0.5 });
  pipe(Array.from({ length: 9 }, (_, i) => [0, 40 + 4 * i, -168]), (k) => 2.9 + 1.0 * Math.cos(k * TAU * 1.5) ** 2, PALE, { make: LIGHT, dye: 0.5, sides: 16, glow: 1 });
  for (const [y, r] of [[46, 8.2], [55, 9.4], [64, 8.2]]) { const n = 12; for (let k = 0; k < n; k++) { if (k % 4 === 3) continue; const a = (k / n) * TAU, b = ((k + 0.9) / n) * TAU, bit = (t, q) => [[q - 1.3, y - 0.9], [q, y - 1.5], [q + 1.2, y - 0.6], [q + 1.2, y + 0.6], [q, y + 1.5], [q - 1.3, y + 0.9]].map(([c, h]) => [Math.cos(t) * c, h, -168 + Math.sin(t) * c]); loft([bit(a, r), bit((a + b) / 2, r * 1.03), bit(b, r)], k % 4 ? STEEL : PALE, { glow: 0.45, dye: 0.5 }); } }
  for (let k = 0; k < 4; k++) { const a = ((k + 0.5) / 4) * TAU, c = Math.cos(a), s = Math.sin(a); pipe([[c * 10, 38, -168 + s * 10], [c * 12.2, 55, -168 + s * 12.2], [c * 9, 74, -168 + s * 9]], 0.75, STEEL, { sides: 7, glow: 0.3, dye: 0.5 }); box([c * 12.2, 55, -168 + s * 12.2], [2.2, 4, 2.2], DEEP); }
  return done();
}, () => {
  // the bridge: a hawk's head with one slit of light for its eyes, swept ears and masts
  const { both, armour, blade, pipe, box, strip, loft, face, chance, done } = yard(53);
  const plan = (y, k, fwd = 0) => [[0, y, -114 + fwd], [8 * k, y, -119 + fwd * 0.9], [35 * k, y, -160 + fwd * 0.3], [31 * k, y, -184], [12 * k, y, -200]].map(([x, h, z], i) => [x, h - (i === 0 ? 1.4 : i === 1 ? 0.9 : 0), z]);
  const layers = [plan(75, 0.52, -16), plan(79.5, 0.90, -3), plan(83.0, 1, 0), plan(83.3, 0.955, -2.2), plan(85.3, 0.935, -3.4), plan(85.0, 1.05, 3.5), plan(88.0, 1.02, 1.0), plan(92.5, 0.72, -13), plan(96, 0.40, -26)];
  both(() => {
    const c = [0, 85, -162];
    for (let i = 0; i + 1 < layers.length; i++) for (let k = 0; k < 4; k++) {
      const [a, b] = [layers[i], layers[i + 1]], four = [a[k], a[k + 1], b[k + 1], b[k]], eye = i === 3 && k < 2;
      if (i === 3) {
        face(four, BLACK, { make: GLASS, inside: c });
        if (!eye) { armour(four, c, { size: [6, 3], high: 0.3, make: PANES }); continue; }
        const n = k ? 7 : 2; for (let j = 0; j < n; j++) { const u0 = (j + 0.02) / n, u1 = (j + 0.98) / n, on = (u, v) => add(toward(toward(a[k], a[k + 1], u), toward(b[k], b[k + 1], u), v), [0.05, 0, 0.12]); face([on(u0, 0.14), on(u1, 0.14), on(u1, 0.84), on(u0, 0.84)], PALE, { make: LIGHT, dye: COLD, inside: c }); }
        continue;
      }
      armour(four, i > 5 ? [0, 78, -165] : c, { size: [14, 4.4], high: i === 2 || i === 4 ? 0.15 : 0.5, open: i > 5 ? 0.04 : 0, busy: 0.6, skin: i === 5 || i === 1 ? PALE : i > 5 ? STEEL : DEEP, stripe: i === 6 && k === 1 ? 0 : -1, make: i === 1 && k > 1 ? PANES : PLATE, glow: i === 0 ? [0.7, 0.1] : i === 5 ? [0.25, 0] : [0, 0], dye: i === 0 ? HOT : 0.4 });
    }
    // cheek plates, a crown, ears
    loft([[[11, 81, -119], [36.5, 81, -158], [36.5, 79, -160], [11, 79, -121]], [[14, 76, -127], [34, 73, -164], [33, 71.5, -165], [13.5, 74.5, -128]]], STEEL); strip([11, 78.4, -120.6], [36.4, 78.4, -159.4], [0.8, 0, 0.6], 0.35, 0.4);
    for (const [p, q, w] of [[[25, 88, -178], [52, 102, -216], 11], [[29, 79, -178], [47, 74, -208], 8]]) blade({ path: [p, q], size: [[w, 1.6], [w * 0.4, 0.7]], out: [0, 0, 1], straight: true, cuts: [[0, 0.55], [0.58, 1]], step: 20, plates: [14, 5], dye: 0.4, high: 0.3, open: 0, lit: 0.05, paint: (k) => (k === 0 ? PALE : STEEL) });
    pipe([[52, 102, -218], [52, 102, -228]], (k) => 0.3 * (1 - 0.7 * k), STEEL, { sides: 5 }); pipe([[52, 102, -228], [52, 102, -228.6]], 0.42, PALE, { make: LIGHT, dye: RED });
    for (let i = 0; i < 7; i++) box([4 + 9 * chance(), 95 - 0.5 * i * chance(), -160 - 20 * chance()], [2 + 2 * chance(), 1.5 + 2 * chance(), 2 + 3 * chance()], chance() < 0.4 ? STEEL : DEEP, { slim: 0.8 });
  });
  loft([[[-3, 94, -146], [3, 94, -146], [6, 94, -184], [-6, 94, -184]], [[-1.2, 100, -160], [1.2, 100, -160], [3.2, 101, -184], [-3.2, 101, -184]]], STEEL);
  pipe([[7, 97, -176], [8, 122, -180]], (k) => 0.5 * (1 - 0.8 * k), STEEL, { sides: 6 }); for (let i = 0; i < 4; i++) box([7.2 + 0.2 * i, 104 + 4 * i, -177 - 0.7 * i], [6 - 1.2 * i, 0.3, 0.3], DEEP); pipe([[8, 122, -180], [8, 122.6, -180]], 0.4, PALE, { make: LIGHT, dye: RED });
  pipe([[-9, 96, -174], [-9, 104, -174]], 0.6, STEEL); placedDish({ pipe, box }, [-9, 106, -173]);
  return done();
}, () => {
  // the drives: slabs of light in armoured frames, behind the hull and behind the claws
  const { both, armour, loft, pipe, box, strip, ringed, done } = yard(59);
  const drive = (x, y, z, w, h, long, flame) => {
    const R = (z_, k) => ringed(z_, x - w * k, x + w * k, y - h * k, y + h * k, Math.min(w, h) * 0.45 * k), rings = [R(z + long, 0.86), R(z + long * 0.8, 1), R(z + long * 0.2, 1.04), R(z, 0.92)], c = [x, y, z + long / 2];
    for (let i = 0; i < 3; i++) for (let k = 0; k < 8; k++) { const j = (k + 1) % 8; armour([rings[i][k], rings[i + 1][k], rings[i + 1][j], rings[i][j]], c, { size: [14, 8], high: 0.5, open: 0.06, busy: 0.5, skin: i ? STEEL : DEEP, glow: i === 2 ? [0.1, 0.5] : [0, 0], dye: 0.1 }); }
    for (let k = 0; k < 8; k++) { const j = (k + 1) % 8, a = rings[3], b = R(z + 5, 0.74); loft([[a[k], a[j], toward(a[j], c, 0.05), toward(a[k], c, 0.05)], [b[k], b[j], toward(b[j], c, 0.05), toward(b[k], c, 0.05)]], DEEP, { make: BARE, glow: 1, dye: 0.1 }); }
    loft([R(z + 4.6, 0.74), R(z + 5, 0.74)], PALE, { make: LIGHT, dye: 0.1 }); for (let i = -2; i <= 2; i++) box([x + (i * w) / 3.4, y, z + 3.4], [0.6, h * 1.5, 1.6], DEEP, { make: BARE, glow: 1, dye: 0.1 });
    loft([R(z + 4, 0.66), R(z - flame * 0.4, 0.52), R(z - flame, 0.06)], PALE, { make: FLAME, dye: 0.1, glows: [0.8, 0.35, 0], caps: [0, 0] });
  };
  both(() => { drive(15, 8, -262, 11, 8.5, 34, 46); drive(37, -1, -254, 8.5, 6.5, 30, 36); drive(17, -9, -256, 9, 5.5, 28, 36); drive(70, -3, -196, 6, 8, 26, 34); });
  return done();
}];
const shuttle_ = ({ box, loft, pipe, strip, face }, [x, y, z], turn, k) => {  // (a blunt cargo boat on its feet, its bow to you)
  const c = Math.cos(turn), s = Math.sin(turn), at = ([a, b, d]) => [x + k * (c * a + s * d), y + k * b, z + k * (c * d - s * a)], ring = (d, w, l, h, e = 0.5) => [[-w + e, l, d], [w - e, l, d], [w, l + e, d], [w, h - e, d], [w - e, h, d], [-w + e, h, d], [-w, h - e, d], [-w, l + e, d]].map(at), o = { glow: 0.5, dye: COLD };
  loft([ring(5.0, 1.5, 1.5, 3.0), ring(4.2, 2.0, 1.2, 3.9), ring(2.0, 2.1, 1.2, 4.3)], PALE, o); loft([ring(1.8, 1.7, 1.5, 3.9), ring(-3.9, 1.7, 1.5, 3.9)], DEEP, { ...o, make: BARE }); loft([ring(-3.8, 2.1, 1.2, 4.2), ring(-6, 1.8, 1.4, 3.8)], STEEL, o);
  for (const m of [-1, 1]) for (const d of [0.4, -2.4]) loft([[[m * 1.6, 1.5, d + 1.3], [m * 3.1, 1.5, d + 1.3], [m * 3.1, 3.7, d + 1.3], [m * 1.6, 3.7, d + 1.3]].map(at), [[m * 1.6, 1.5, d - 1.3], [m * 3.1, 1.5, d - 1.3], [m * 3.1, 3.7, d - 1.3], [m * 1.6, 3.7, d - 1.3]].map(at)], d > 0 ? STEEL : PALE, { ...o, make: d > 0 ? PLATE : LIVERY, dye: d > 0 ? COLD : 0.3 });
  face([[-1.5, 3.6, 4.35], [1.5, 3.6, 4.35], [1.2, 2.9, 4.98], [-1.2, 2.9, 4.98]].map((p) => at(add(p, [0, 0.08, 0.1]))), BLACK, { make: GLASS });
  for (const m of [-1, 1]) for (const d of [3, -5]) pipe([[m * 1.5, 1.4, d], [m * 2.0, 0, d]].map(at), 0.16, DEEP);
  strip(at([-1.1, 1.75, 5.02]), at([1.1, 1.75, 5.02]), [0, 0, 1], 0.25, WARM);
};
const placedDish = ({ pipe, box }, c) => { pipe([c, add(c, [0, 0.5, 0.9]), add(c, [0, 1.2, 2.2])], (k) => 0.3 + 3.4 * k ** 0.5, PALE, { sides: 18, caps: false, make: PLATE }); pipe([add(c, [0, 0.4, 0.6]), add(c, [0, 2.2, 4.2])], 0.12, STEEL, { sides: 5 }); box(add(c, [0, 2.3, 4.4]), [0.5, 0.5, 0.5], PALE, { make: LIGHT, dye: RED }); };
// its guns, on both sides: where they turn, and how large they are
const GUNS = [[104, 11.6, -72, 1.35], [100, 7.6, 2, 1.1], [60.8, 0.2, -38, 0.75], [59.8, 21.5, -104, 1.5], [52, 28.5, -152, 1.3], [30, 40.6, -110, 1.15]];
const turret = () => {
  const { armour, loft, pipe, box, both, strip, done } = yard(61, true), out = (y, k, front, back = 1) => [[-1.5 * k, y, front], [1.5 * k, y, front], [3.3 * k, y, 1.0], [3.3 * k, y, -2.6 * back], [1.6 * k, y, -5.4 * back], [-1.6 * k, y, -5.4 * back], [-3.3 * k, y, -2.6 * back], [-3.3 * k, y, 1.0]];
  const foot = (y, r) => Array.from({ length: 12 }, (_, k) => { const a = ((k + 0.5) / 12) * TAU; return [Math.cos(a) * r, y, Math.sin(a) * r]; });
  loft([foot(-1.6, 5.0), foot(-0.3, 4.6), foot(0.1, 3.9)], DEEP); loft([foot(0.1, 3.5), foot(0.45, 3.5)], PALE, { make: LIGHT, dye: 0.15 });
  const rows = [out(0.45, 0.94, 3.8), out(1.2, 1.10, 5.0), out(2.5, 0.82, 2.4, 0.9), out(3.0, 0.52, 0.6, 0.8)];
  for (let i = 0; i < 3; i++) for (let k = 0; k < 8; k++) { const j = (k + 1) % 8; armour([rows[i][k], rows[i][j], rows[i + 1][j], rows[i + 1][k]], [0, 1.4, -0.5], { size: [5, 2.4], high: 0.12, gap: 0.05, open: 0, busy: 0.4, skin: i === 1 ? PALE : STEEL }); }
  loft([rows[3], rows[3].map((p) => add(p, [0, 0.05, 0]))], STEEL); box([0, 3.3, -1.6], [1.6, 0.6, 2.2], DEEP, { slim: 0.7 });
  both(() => {
    const bit = (z, w, y0, y1) => [[1.2 - w, y0, z], [1.2 + w, y0, z], [1.2 + w, y1, z], [1.2 - w, y1, z]];
    loft([bit(2.0, 0.85, 0.9, 2.5), bit(5.4, 0.75, 1.1, 2.4), bit(6.2, 0.5, 1.35, 2.2)], DEEP);
    // two rails with light between them, held together at the muzzle
    loft([bit(5.8, 0.42, 1.95, 2.3), bit(17.0, 0.24, 1.90, 2.12)], STEEL, { glow: 0.3, dye: HOT }); loft([bit(5.8, 0.42, 1.2, 1.55), bit(17.0, 0.24, 1.38, 1.60)], STEEL, { glow: 0.3, dye: HOT });
    pipe([[1.2, 1.75, 6], [1.2, 1.75, 16.6]], 0.09, PALE, { make: LIGHT, dye: HOT, sides: 5 }); loft([bit(14.6, 0.44, 1.2, 2.3), bit(16.0, 0.40, 1.25, 2.25)], DEEP); loft([bit(9.6, 0.5, 1.15, 2.35), bit(10.5, 0.48, 1.17, 2.33)], DEEP);
    strip([3.5, 1.2, 0.6], [3.5, 1.2, -2.4], [1, 0, 0], 0.16, HOT, 0.12);
  });
  return done();
};

// ---- farther off. The station: a wheel that turns around a long axis (y), with docks at its foot
const WHEEL = () => {
  const { armour, pipe, box, loft, strip, done } = yard(71, true), n = 40, big = 62, bit = (k) => { const a = (k / n) * TAU, c = Math.cos(a), s = Math.sin(a); return [[-5, -4.6], [4, -5.6], [7, -1.8], [7, 1.8], [4, 5.6], [-5, 4.6]].map(([r, y]) => [c * (big + r), y, s * (big + r)]); };
  for (let k = 0; k < n; k++) {
    if (k % 10 === 9) { const a = bit(k), b = bit(k + 1), c = middle(a), d = middle(b); for (const m of [0, 1, 2, 3, 4, 5]) pipe([toward(a[m], c, 0.15), toward(b[m], d, 0.15)], 0.5, DEEP, { sides: 5, glow: 0.7, dye: WARM }); pipe([c, d], 2.4, DEEP, { glow: 0.8, dye: WARM }); continue; }  // (an open bay in each quarter)
    const a = bit(k), b = bit(k + 1), c = toward(middle(a), middle(b), 0.5);
    for (let m = 0; m < 6; m++) { const j = (m + 1) % 6; armour([a[m], b[m], b[j], a[j]], c, { size: [14, 7], high: 0.45, open: 0, busy: 0.15, skin: m === 2 ? PALE : STEEL, stripe: m === 2 && k % 10 === 4 ? 0 : -1, make: m === 2 || m === 5 || m === 1 ? PANES : PLATE, glow: m === 5 ? [0.3, 0.3] : [0, 0], dye: WARM }); }
    for (const m of [1, 4]) strip(a[m], b[m], [0, m === 1 ? -1 : 1, 0], 0.5, 0.5, 0.4);
    if (k % 5 === 2) { const a_ = ((k + 0.5) / n) * TAU; box([Math.cos(a_) * big, 6.6, Math.sin(a_) * big], [5, 3, 5], STEEL, { slim: 0.7 }); }
  }
  for (let k = 0; k < 6; k++) { const a = (k / 6) * TAU, c = Math.cos(a), s = Math.sin(a), p = (r, y) => [c * r, y, s * r]; for (const y of [-2.2, 2.2]) pipe([p(9, y * 1.6), p(57, y)], 1.0, STEEL, { sides: 7 }); pipe([p(9, 0), p(57, 0)], 0.5, PALE, { make: LIGHT, dye: 0.5, sides: 5 }); for (let i = 1; i < 6; i++) pipe([p(9 + 8 * i, -2.8), p(13 + 8 * i, 2.8)], 0.4, DEEP, { sides: 5 }); box(p(30, 0), [6, 7, 6], STEEL, { slim: 0.8 }); }
  return done();
};
const AXLE = () => {
  const { armour, pipe, box, both, strip, placed, chance, done } = yard(73, true), round = (y, r, n = 10) => Array.from({ length: n }, (_, k) => { const a = ((k + 0.5) / n) * TAU; return [Math.cos(a) * r, y, Math.sin(a) * r]; });
  const drum = (rows, make, dye) => { for (let i = 0; i + 1 < rows.length; i++) { const [ya, ra] = rows[i], [yb, rb] = rows[i + 1], a = round(ya, ra), b = round(yb, rb); for (let k = 0; k < 10; k++) { const j = (k + 1) % 10; armour([a[k], a[j], b[j], b[k]], [0, (ya + yb) / 2, 0], { size: [12, 7], high: 0.5, open: 0.04, busy: 0.2, make: make && i % 2 ? PANES : PLATE, glow: i % 2 ? [0, 0] : [0.4, 0], dye }); } } };
  drum([[-9, 5], [-7, 10], [7, 10], [9, 5]], true, 0.5); drum([[12, 6], [14, 9], [30, 8], [38, 4]], true, 0.2); drum([[-62, 7], [-58, 13], [-40, 14], [-34, 8], [-12, 6]], true, WARM); drum([[-90, 2], [-84, 6], [-68, 8], [-64, 6]], false, 0.8);
  pipe([[0, 38, 0], [0, 62, 0]], (k) => 1.4 * (1 - 0.8 * k), STEEL); pipe([[0, 62, 0], [0, 63, 0]], 0.9, PALE, { make: LIGHT, dye: RED }); for (let i = 0; i < 5; i++) box([0, 42 + 4 * i, 0], [9 - 1.6 * i, 0.4, 0.4], DEEP);
  // four docks with ships' berths, and wings of dark glass
  for (let k = 0; k < 4; k++) placed([0, -50, 0], { turn: (k / 4) * TAU + 0.4 }, () => { for (const y of [-2, 2]) pipe([[12, y, 0], [44, y, 0]], 1.0, STEEL, { sides: 7 }); for (let i = 0; i < 6; i++) pipe([[13 + 5 * i, -2, 0], [18 + 5 * i, 2, 0]], 0.4, DEEP, { sides: 5 }); box([46, 0, 0], [6, 9, 12], STEEL, { slim: 0.8 }); box([49.2, 0, 0], [0.4, 3, 8], PALE, { make: LIGHT, dye: WARM }); strip([14, 3.1, 0], [42, 3.1, 0], [0, 1, 0], 0.6, 0.5); if (k % 2) { box([40, -7, 0], [7, 6, 26], DEEP); box([40, -7, 14], [5, 4, 3], PALE); box([36.4, -7, 0], [0.3, 1, 20], PALE, { make: LIGHT, dye: WARM }); } });
  both(() => { pipe([[9, 24, 0], [50, 26, 0]], 0.8, STEEL); for (let i = 0; i < 4; i++) { box([18 + 9.2 * i, 25, 9.5], [8, 0.3, 15], [0.02, 0.03, 0.07], { make: GLASS }); box([18 + 9.2 * i, 25, -9.5], [8, 0.3, 15], [0.02, 0.03, 0.07], { make: GLASS }); } });
    return done();
};
// a slim escort with a forked bow, its engines out on short wings
const ESCORT = () => {
  const { armour, both, blade, pipe, strip, box, loft, ringed, done } = yard(79, true);
  const line = [[70, 2.5, 1.6, 0], [40, 6, 4, 0.5], [6, 8.5, 6, 1], [-36, 10, 7, 1.5], [-60, 7, 5, 1.5]].map(([z, w, h, y]) => [[w * 0.45, y - h], [w, y - h * 0.2], [w * 0.85, y + h * 0.35], [w * 0.3, y + h]].map(([x, b]) => [x, b, z]));
  both(() => {
    for (let i = 0; i < 4; i++) { const a = line[i], b = line[i + 1], c = [0, 1, (a[0][2] + b[0][2]) / 2]; for (let k = 0; k < 3; k++) armour([a[k], b[k], b[k + 1], a[k + 1]], c, { size: [16, 6], high: 0.5, make: k === 1 ? PANES : PLATE, busy: 0, open: 0 }); armour([[0, a[3][1], a[3][2]], [0, b[3][1], b[3][2]], b[3], a[3]], c, { size: [16, 6], high: 0.4 }); armour([[0, a[0][1], a[0][2]], [0, b[0][1], b[0][2]], b[0], a[0]], c, { size: [16, 6], high: 0.4, skin: DEEP }); strip(add(a[1], [0.6, 0, 0]), add(b[1], [0.6, 0, 0]), [1, 0, 0], 0.6, 0.3, 0.3); }
    blade({ path: [[7, -1, 10], [14, -1, 40], [11, -2, 78], [5, -3, 104]], size: [[3, 3], [3, 3.4], [2, 2.4], [0.3, 0.3]], cuts: [[0, 0.5], [0.52, 1]], step: 12, plates: [18, 6], dye: 0.3, high: 0.35, busy: 0, open: 0 });
    blade({ path: [[8, 3, -34], [24, 8, -44], [38, 6, -40]], size: [[12, 1.8], [8, 1.4], [9, 1.2]], out: [0, 0, 1], step: 9, plates: [18, 8], dye: 0.3, high: 0.35, busy: 0, open: 0 });
    const r = (z, k) => ringed(z, 38 - 5 * k, 38 + 5 * k, 5 - 4.4 * k, 5 + 4.4 * k, 1.8 * k), o = [r(-16, 0.5), r(-22, 1), r(-58, 1), r(-66, 0.8)]; for (let i = 0; i < 3; i++) for (let k = 0; k < 8; k++) { const j = (k + 1) % 8; armour([o[i][k], o[i + 1][k], o[i + 1][j], o[i][j]], [38, 5, -40], { size: [16, 6], high: 0.4, busy: 0, open: 0 }); }
    loft([r(-65.6, 0.72), r(-66.2, 0.72)], PALE, { make: LIGHT, dye: 0.1 }); loft([r(-66.2, 0.66), r(-84, 0.5), r(-112, 0.05)], PALE, { make: FLAME, dye: 0.1, glows: [0.9, 0.4, 0], caps: [0, 0] });
    pipe([[6, 9, -40], [16, 26, -58]], (k) => 0.9 - 0.6 * k, STEEL); pipe([[16, 26, -58], [16, 26.8, -58.4]], 0.9, PALE, { make: LIGHT, dye: RED });
  });
  loft([[[-5, 7, -14], [5, 7, -14], [6, 7, -44], [-6, 7, -44]], [[-3.4, 14, -22], [3.4, 14, -22], [4, 14, -42], [-4, 14, -42]]], STEEL, { make: PANES }); box([0, 12, -19.4], [5.4, 1.2, 0.6], PALE, { make: LIGHT, dye: COLD }); box([0, 1.5, -61], [9, 6, 2], PALE, { make: LIGHT, dye: 0.1 });
  return done();
};
// a freighter: a spine full of cargo between a small head and a heavy drive
const HAULER = () => {
  const { armour, both, pipe, box, strip, loft, ringed, chance, done } = yard(83, true);
  for (const y of [-3, 3]) for (const x of [-3, 3]) pipe([[x, y, 62], [x, y, -62]], 0.8, STEEL, { sides: 6 }); for (let i = 0; i < 16; i++) { const z = 60 - 8 * i; pipe([[-3, -3, z], [3, 3, z - 4]], 0.35, DEEP, { sides: 5 }); pipe([[3, -3, z], [-3, 3, z - 4]], 0.35, DEEP, { sides: 5 }); }
  for (let i = 0; i < 7; i++) for (const [x, y] of [[11, 0], [-11, 0], [0, 11], [0, -11], [11, 11], [-11, 11], [11, -11], [-11, -11]]) if (chance() > 0.16) { const z = 50 - 16.5 * i; box([x, y, z], [9.4, 9.4, 14.5], [STEEL, DEEP, PALE, STEEL][Math.floor(chance() * 4)], { make: chance() < 0.3 ? LIVERY : PLATE }); box([x, y, z + 7.4], [7, 7, 0.4], DEEP); if (chance() < 0.4) box([x * 1.44, y * 1.44, z], [0.6, 0.6, 6], PALE, { make: LIGHT, dye: WARM }); }
  const shell = (rows, make) => { for (let i = 0; i + 1 < rows.length; i++) for (let k = 0; k < 8; k++) { const j = (k + 1) % 8, [a, b] = [rows[i], rows[i + 1]]; armour([a[k], b[k], b[j], a[j]], toward(middle(a), middle(b), 0.5), { size: [14, 8], high: 0.5, make, busy: 0.2 }); } };
  const R = (z, w, h, y = 0) => ringed(z, -w, w, y - h, y + h, Math.min(w, h) * 0.4); shell([R(92, 4, 2.4, 2), R(82, 9, 6, 2), R(66, 10, 7.5, 1), R(60, 7, 6)], PANES); box([0, 6.4, 86], [11, 1.2, 4], PALE, { make: LIGHT, dye: COLD }); shell([R(-62, 9, 9), R(-68, 17, 13), R(-92, 18, 13), R(-98, 14, 10)], PLATE);
  both(() => { const e = (z, k) => ringed(z, 9 - 6 * k, 9 + 6 * k, -6.5 * k, 6.5 * k, 2 * k); loft([e(-97, 0.8), e(-98.6, 0.8)], PALE, { make: LIGHT, dye: HOT }); loft([e(-98.6, 0.75), e(-114, 0.55), e(-140, 0.05)], PALE, { make: FLAME, dye: HOT, glows: [0.9, 0.4, 0], caps: [0, 0] }); strip([18.6, 0, -70], [18.6, 0, -92], [1, 0, 0], 0.6, 0.6); });
  return done();
};

const SHUTTLE = () => { const y = yard(89, true); shuttle_(y, [0, -2.4, 0], 0, 1); y.pipe([[0, 0.2, -6], [0, 0.2, -6.3]], 1.0, PALE, { make: LIGHT, dye: 0.1 }); y.pipe([[0, 0.2, -6.3], [0, 0.2, -19]], (k) => 0.95 * (1 - k), PALE, { make: FLAME, dye: 0.1, glows: [1, 0], caps: false }); return y.done(); };

// ---- what a worker builds beside the picture (beside.js), in this order: the deck, the ship's parts, its gun, then the
// others
export const HOME = import.meta.url;
const FAR = { wheel: WHEEL, axle: AXLE, escort: ESCORT, hauler: HAULER, shuttle: SHUTTLE };
// tells whether ships.bin fits a part: a sum over its corners. Browsers differ in the last digit of a sine, which stays
// far below what fits() lets pass
const marked = (data) => { const at = new Float32Array(data.buffer), n = data.length / BYTES; let sum = 0; for (let i = 0; i < n; i++) sum += (1 + (i % 61)) * (at[8 * i] + 1.7 * at[8 * i + 1] + 0.6 * at[8 * i + 2]); return sum; };
export const built = (name) => { const data = name === "gun" ? turret() : name in FAR ? FAR[name]() : PARTS[name](); return [data, name > 0 ? marked(data) : 0]; };
export const BUILT = [...PARTS.keys(), "gun", ...Object.keys(FAR)].map((name) => [name, "built", name]);
// ships.bin: how many parts, for each its corners and its mark (as 64 bit numbers), then a byte for each corner
export const fits = (file, parts) => {
  const head = 8 * (1 + 2 * parts.length), corners = parts.reduce((sum, { n }) => sum + n, 0);
  if (file?.byteLength !== head + corners) return null;
  const told = new Float64Array(file, 0, head / 8);
  return told[0] === parts.length && parts.every(({ n, mark }, i) => told[1 + 2 * i] === n && Math.abs(told[2 + 2 * i] - mark) < 0.05) ? new Uint8Array(file, head) : null;
};
export const packed = (open, parts) => { const head = new Float64Array([parts.length, ...parts.flatMap(({ n, mark }) => [n, mark])]), file = new Uint8Array(head.byteLength + open.length); file.set(new Uint8Array(head.buffer)); file.set(open, head.byteLength); return file; };

// ---- the programs. SHIP paints. CAST only takes depths, seen from a light. OPEN asks for each corner whether a light
// far off reaches it: over many of them, that is how open it lies
const WIDE = 1024, LOOKS = 72, TALL = 640, LOOK = 1024;  // (corners in a row of the picture that keeps it, lights asked, rows, how fine a light sees)
const IN = `layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_norm;
layout(location = 2) in vec4 a_skin;
layout(location = 3) in vec4 a_more;
layout(location = 4) in vec3 a_rim;
`;
export const dressed = (HEAD, STAGE, [ROUND, ROOF]) => {
  // the sky as something out there mirrors it
  const AROUND = `uniform sampler2D u_heaven, u_fall;
uniform float u_low;
vec3 around(vec3 d) { float e = asin(clamp(d.y, -1.0, 1.0)); return textureLod(u_heaven, vec2(atan(d.x, -d.z) / ${(2 * ROUND).toFixed(3)} + 0.5, clamp((e - u_low) / (${ROOF.toFixed(3)} - u_low), 0.01, 0.99)), 0.0).rgb; }
`;
  const SHIP = `${HEAD}${IN}${AROUND}
uniform mat4 u_at;
uniform highp sampler2D u_open;
uniform ivec2 u_first;          // (where this mesh's corners begin in u_open, whether they are there)
uniform float u_opened;
out vec3 v_at, v_own, v_norm, v_rim, v_way;
out vec2 v_lit;                 // (light from its lamps, how open it lies)
flat out vec4 v_skin;
flat out vec2 v_kind;           // (make, dye)
uniform vec3 u_key;
uniform vec4 u_how;
out vec3 v_all, v_wash;         // (what comes from everywhere, what comes from the stage. Per corner: it changes slowly)
out vec4 v_far;                 // (the haze before it, and how much of it there is)
flat out vec3 v_key;            // (the light of the nebula)
void main() {
  float size_ = length(u_at[0].xyz); vec4 at = u_at * vec4(a_pos, 1.0); int id = gl_VertexID + u_first.x;
  v_at = at.xyz; v_own = a_pos * size_; v_way = a_norm; v_norm = mat3(u_at) * a_norm; v_rim = a_rim * 65.535 * size_; v_skin = vec4(a_skin.rgb * a_skin.rgb, a_skin.a); v_kind = vec2(floor(a_more.x * 255.0 + 0.5), a_more.z * 1.275);
  float open = u_first.y > 0 ? texelFetch(u_open, ivec2(id % ${WIDE}, id / ${WIDE}), 0).r * 2.0 : 1.0;
  v_lit = vec2(a_more.y, mix(1.0, open, u_opened));
  gl_Position = view * at;
  vec3 look = eye.xyz - at.xyz, n = normalize(v_norm); float far = length(look), away = length(vec3(0.0, 24.0, -${STAGE}.0) - at.xyz); if (dot(n, look) < 0.0) n = -n;
  v_key = mix(vec3(0.50, 0.62, 0.90), shade(0.35), 0.45) * 0.46 + around(u_key) * 0.6;
  v_wash = (mix(a.rgb, b.rgb, 0.5 + 0.5 * sin(at.x * 0.035 + at.y * 0.02 + beat.x * 0.1)) * (0.65 + 0.35 * beat.y + 0.45 * sound.x) + hot.rgb * 0.08) * rig.x * u_how.z * (0.12 + 1.5 * exp(-away * 0.017)) + hot.rgb * rig.y * 0.25 * u_how.z * exp(-away * 0.02);
  v_all = (0.55 * textureLod(u_fall, vec2(0.5, 0.80), 5.0).rgb + 0.30 * textureLod(u_fall, vec2(0.5, 0.45), 6.0).rgb) * 1.2 + above.rgb * 0.8 + below.rgb * 1.2 + around(normalize(n + vec3(0.0, 0.05, 0.0))) * 0.55 + vec3(0.012, 0.015, 0.024);
  v_far = vec4(around(-look / far) * 0.8 + below.rgb * 0.5, 1.0 - exp(-far * u_how.w));
}`;
  const SHIP_LIGHT = `${HEAD}
uniform vec4 u_sun, u_day;
uniform sampler2D u_grain;
uniform highp sampler2DShadow u_shade, u_shade2;
uniform mat4 u_from, u_from2;   // (what the sun sees, and what the light of the nebula sees)
uniform vec3 u_key;
uniform vec4 u_how;             // (how far it has faded in, 1 with shadows, how strong the stage's light on it is, how far off its air is)
uniform vec3 u_grown;           // (how far it has grown, its foot and its height)
in vec3 v_at, v_own, v_norm, v_rim, v_way;
in vec2 v_lit;
flat in vec4 v_skin;
flat in vec2 v_kind;
in vec3 v_all, v_wash;
in vec4 v_far;
flat in vec3 v_key;
out vec4 o;
vec3 dyed(float k) { return k < 1.02 ? shade(k) : k < 1.075 ? hot.rgb : k < 1.125 ? vec3(0.62, 0.80, 1.0) : k < 1.175 ? vec3(1.0, 0.70, 0.38) : vec3(1.0, 0.07, 0.03); }
float reached(highp sampler2DShadow map, mat4 seen, vec3 at) {
  vec3 q = (seen * vec4(at, 1.0)).xyz * 0.5 + 0.5; const vec3 d = vec3(0.8 / 2048.0, -0.8 / 2048.0, 0.0);
  return 0.25 * (textureLod(map, q + d.xxz, 0.0) + textureLod(map, q + d.yxz, 0.0) + textureLod(map, q + d.xyz, 0.0) + textureLod(map, q + d.yyz, 0.0));
}
${AROUND}void main() {
  float make = v_kind.x, fresh = 0.0;
  if (u_grown.x < 1.0) {
    float n = sin(v_at.x * 0.31 + 2.0 * sin(v_at.z * 0.17 + v_at.y * 0.12)) * sin(v_at.y * 0.23 + 1.7 * sin(v_at.x * 0.14)), over = u_grown.x * 1.3 - 0.13 - (v_at.y - u_grown.y) / u_grown.z - 0.10 * n;
    if (over < 0.0) discard;
    fresh = exp(-over * 26.0);
  }
  vec3 tone = dyed(v_kind.y), look = eye.xyz - v_at, n = normalize(v_norm);
  float far = length(look), rand = v_skin.a, glow = v_lit.x, open = clamp(v_lit.y, 0.0, 1.0); look /= far;
  if (make > 1.5 && make < 2.5 && glow > 0.5) {                                  // (the reactor: plasma that climbs in turns)
    float a_ = atan(v_own.x, v_own.z + 168.0), y = v_own.y, t = eye.w, n1 = sin(y * 0.55 - t * 3.1 + 2.0 * a_ + 1.4 * sin(y * 0.23 + t * 1.3)), n2 = sin(y * 1.3 - t * 5.3 - 3.0 * a_ + 1.7 * sin(a_ * 2.0 - t)), arcs = pow(1.0 - abs(n1), 6.0) + 0.7 * pow(1.0 - abs(n2), 8.0);
    vec3 heart = mix(shade(0.35), shade(0.85), 0.5 + 0.5 * sin(y * 0.12 - t * 0.8)); o = vec4((heart * (0.22 + 1.5 * arcs) * (0.85 + 0.35 * beat.y + 0.5 * sound.x) + 0.35 * arcs * arcs) * u_how.x, u_how.x); return;
  }
  if (make > 1.5 && make < 2.5) { float run = fract(v_own.z * 0.006 - beat.x * 0.25 + 0.02 * v_own.y); run = run * run; run *= run; o = vec4((tone * (0.85 + 0.35 * beat.y + 0.4 * sound.x + 1.3 * run * run * u_how.z) + 0.08) * (v_kind.y > 1.08 ? 0.62 : 1.0) * u_how.x, u_how.x); return; }
  if (make > 2.5 && make < 3.5) { float face_ = abs(dot(n, look)); o = vec4((tone + 0.10) * glow * glow * face_ * face_ * (1.1 + 0.5 * sound.x) * u_how.x, 0.0); return; }
  if (dot(n, look) < 0.0) n = -n;
  // where on its plate: along and up the face, in its own metres
  vec3 N = normalize(v_way); bool flat_ = abs(N.y) > 0.62; vec2 side = normalize(vec2(-N.z, N.x) + 1e-5), q = flat_ ? v_own.xz : vec2(dot(v_own.xz, side), v_own.y / sqrt(max(1.0 - N.y * N.y, 0.05)));
  vec3 T = flat_ ? vec3(1.0, 0.0, 0.0) : vec3(side.x, 0.0, side.y); T = normalize(T - N * dot(N, T)); vec3 B = cross(N, T); if (flat_ ? B.z < 0.0 : B.y < 0.0) B = -B;
  float px = far * 2.0 * up.w / size.y / max(sqrt(abs(dot(n, look))), 0.25), rim = min(v_rim.x, min(v_rim.y, v_rim.z)); bool bare = make > 4.5 && make < 5.5, glass = make > 3.5 && make < 4.5;
  vec3 skin = make > 5.5 ? mix(vec3(dot(tone, vec3(0.3, 0.55, 0.15))), tone, 0.8) * 0.26 + 0.015 : v_skin.rgb, lamps_ = vec3(0.0); float rough = 0.36 + 0.12 * rand; vec2 tilt = vec2(0.0);
  if (glass) { skin = v_skin.rgb; rough = 0.10; }
  else {
    // panels in three sizes, hatches, vents, wear along the edges, streaks
    float seen = smoothstep(0.75, 0.12, px), fine = smoothstep(0.20, 0.04, px), w = px * 0.9 + 0.022;
    vec2 cell = bare ? vec2(2.6, 1.7) : vec2(7.6, 3.3), at = q / cell + vec2(rand * 7.0, rand * 13.0); vec2 id = floor(at), f = fract(at) * cell, e = min(f, cell - f);
    bool round_ = rim > 50.0; e.x += step(hash(vec2(floor(at.x + 0.5) * 3.1, id.y) + rand * 53.0), 0.42) * 9.0; e.y += step(hash(vec2(id.x, floor(at.y + 0.5) * 2.3) + rand * 71.0), 0.30) * 9.0; if (round_) e = vec2(9.0); float h = hash(id + rand * 91.0), h2 = hash(id + 17.0 + rand * 37.0);
    float line = min(e.x, e.y), groove = smoothstep(w, w * 0.35, line) * seen; tilt += (e.x < e.y ? vec2(sign(f.x - 0.5 * cell.x), 0.0) : vec2(0.0, sign(f.y - 0.5 * cell.y))) * smoothstep(w + 0.08, w * 0.5, line) * 0.30 * seen;
    if (h > 0.62 && !round_ && fine > 0.0) { vec2 half_ = h > 0.80 ? cell * vec2(0.5, 1.0) : cell * vec2(0.25, 0.5), g = mod(f, half_), d = min(g, half_ - g); float l2 = min(d.x, d.y); groove = max(groove, 0.75 * smoothstep(w, w * 0.35, l2) * fine); skin *= mix(1.0, 0.94 + 0.12 * hash(id * 3.0 + floor(f / half_)), fine); }
    if (h2 > 0.82 && !round_ && fine > 0.0) {                                                             // (a hatch with round corners)
      vec2 p = abs(f - cell * 0.5) - cell * vec2(0.22, 0.24); float d = length(max(p, 0.0)) + min(max(p.x, p.y), 0.0) - 0.16; groove = max(groove, smoothstep(w * 1.2, 0.0, abs(d)) * fine); if (d < 0.0) { skin *= mix(1.0, 0.72, fine); rough += 0.12 * fine; if (h2 > 0.93) { float s = fract(f.y * 3.2); skin *= mix(1.0, 0.25 + 0.75 * smoothstep(0.35, 0.5, s), fine); tilt.y += (s < 0.5 ? 0.5 : -0.3) * fine; } }
    } else if (h2 < 0.055 && !bare) lamps_ += (h2 < 0.02 ? vec3(1.0, 0.10, 0.04) : tone) * smoothstep(0.16 + px * 0.5, 0.05, length(f - cell * vec2(0.15, 0.72))) * min(0.09 / (px * px + 0.02), 1.6);
    float lod = max(log2(px * 23.0), 0.0); vec4 grain = textureLod(u_grain, q * 0.045 + rand, lod), streak = textureLod(u_grain, vec2(q.x * 0.21, q.y * 0.022) + rand * 3.0, lod + 1.0);
    float wear = smoothstep(0.11 + 0.10 * grain.b, 0.02, rim) * smoothstep(0.30, 0.06, px), dirt = smoothstep(0.42, 0.75, streak.a * 0.6 + grain.b * 0.5);
    skin *= mix(1.0, 0.93 + 0.14 * h, seen) * (1.0 - 0.62 * groove) * (1.0 - 0.30 * dirt); skin = mix(skin, vec3(0.36, 0.37, 0.39), 0.50 * wear); rough = clamp(rough + 0.22 * dirt - 0.12 * wear + 0.15 * (h - 0.5) + 0.25 * groove, 0.14, 0.9);
    skin *= 0.88 + 0.12 * smoothstep(0.0, 0.9, rim + 0.1);
    if (make > 0.5 && make < 1.5) {                                              // (rows of windows, lit in groups)
      vec2 pane = vec2(0.92, 2.3), p = q / pane, room = floor(p), in_ = abs(fract(p) - 0.5) * pane, group = vec2(floor(p.x / 11.0), room.y); float one_ = hash(room + 3.0), much = hash(group + 5.0); much = much < 0.42 ? 0.06 : much < 0.78 ? 0.5 : 0.93;
      float hole = smoothstep(px * 0.6, -px * 0.6, in_.x - 0.27) * smoothstep(px * 0.6, -px * 0.6, in_.y - 0.20), clear = smoothstep(0.35, 0.60, rim), lit = mix(hole * step(one_, much), 0.10 * much, smoothstep(0.35, 1.0, px)) * clear;
      skin *= 1.0 - 0.85 * hole * clear * fine; lamps_ += lit * mix(vec3(1.0, 0.68, 0.36), vec3(0.62, 0.82, 1.0), step(0.70, hash(group + 9.0))) * (0.55 + 0.75 * fract(one_ * 9.0)) * 1.25;
    }
  }
  n = normalize(n - mat3(1.0) * (T * tilt.x + B * tilt.y) * 0.55 * u_how.y);
  // the light: the sun, the nebula's from the other side, the stage's, what comes from everywhere, and its own lamps
  vec3 p = v_at + normalize(v_norm) * (dot(v_norm, look) < 0.0 ? -0.45 : 0.45), all_ = v_all, wash = v_wash; float sunny = open * open, clear_ = sunny, to_sun = dot(n, u_sun.xyz), to_key = dot(n, u_key);
  if (u_how.y > 0.5) {  // (no shadow is looked up where a face turns away from the light)
    sunny = to_sun > -0.2 && u_sun.y > -0.02 ? reached(u_shade, u_from, p) : 0.0;
    clear_ = to_key > -0.2 ? textureLod(u_shade2, (u_from2 * vec4(p, 1.0)).xyz * 0.5 + 0.5, 0.0) : 0.0;
  }
  vec3 to = normalize(normalize(vec3(0.0, 24.0, -${STAGE}.0) - v_at) + vec3(0.0, 0.25, 0.35)), sun_ = u_day.rgb * smoothstep(-0.02, 0.05, u_sun.y) * 1.25 * sunny, key_ = v_key * clear_;
  float shut = open * open, power = 2.0 / (rough * rough * rough * rough + 0.002), strong = min((power + 2.0) * 0.10, 14.0);
  vec3 light = sun_ * max(to_sun, 0.0) + key_ * max(to_key, 0.0) + wash * max(dot(n, to) * 0.8 + 0.2, 0.0) * mix(0.35, 1.0, open) + all_ * shut;
  vec3 metal = mix(vec3(0.05), skin * 1.6 + 0.02, 0.6), edge = metal + (1.0 - metal) * pow(1.0 - max(dot(n, look), 0.0), 5.0) * (1.0 - rough);
  vec3 shine = sun_ * pow(max(dot(n, normalize(u_sun.xyz + look)), 0.0), power) * strong + key_ * pow(max(dot(n, normalize(u_key + look)), 0.0), power) * strong + wash * pow(max(dot(n, normalize(to + look)), 0.0), power) * strong * 0.6;
  vec3 c = skin * light + edge * (min(shine, vec3(4.0)) * mix(0.4, 1.0, open) + (around(reflect(-look, n)) * 1.3 + all_ * 0.5) * shut * (1.1 - rough)) * (glass ? 1.8 : 1.0);
  c += (skin * 1.5 + 0.012) * tone * glow * glow * (1.1 + 0.55 * beat.y + 0.45 * sound.x) * (v_kind.y > 1.08 ? 1.5 : 0.5 + 0.7 * rig.x) * (0.75 + 0.25 * n.y * n.y);
  c = mix(c, v_far.rgb, v_far.a) + lamps_;
  c += shade(fract(v_at.y * 0.02 + 0.1)) * fresh * 0.7;
  o = vec4(c * u_how.x, u_how.x);
}`;
  const CAST = `#version 300 es
precision highp float;
${IN}
uniform mat4 u_from;
void main() { gl_Position = u_from * vec4(a_pos, 1.0); }`, CAST_LIGHT = `#version 300 es
precision highp float;
void main() {}`;
  const OPEN = `#version 300 es
precision highp float;
${IN}
uniform mat4 u_from;
uniform vec3 u_key;
uniform int u_first;
uniform highp sampler2D u_shade;
flat out float v_much;
// (compared by hand: Direct3D has no shadow samplers in a vertex shader)
float clear_(ivec2 p, float z) { return z <= texelFetch(u_shade, clamp(p, ivec2(0), ivec2(${LOOK - 1})), 0).r ? 1.0 : 0.0; }
void main() {
  int id = gl_VertexID + u_first; vec3 q = (u_from * vec4(a_pos + a_norm * 0.9, 1.0)).xyz * 0.5 + 0.5;
  vec2 at = q.xy * ${LOOK}.0 - 0.5, part = fract(at); ivec2 p = ivec2(floor(at)); float z = q.z - 0.0012;
  float upper = mix(clear_(p, z), clear_(p + ivec2(1, 0), z), part.x), lower = mix(clear_(p + ivec2(0, 1), z), clear_(p + ivec2(1, 1), z), part.x);
  v_much = max(dot(a_norm, u_key), 0.0) * mix(upper, lower, part.y);
  gl_Position = vec4((vec2(id % ${WIDE}, id / ${WIDE}) + 0.5) / vec2(${WIDE}.0, ${TALL}.0) * 2.0 - 1.0, 0.0, 1.0); gl_PointSize = 1.0;
}`, OPEN_LIGHT = `#version 300 es
precision highp float;
flat in float v_much;
out vec4 o;
void main() { o = vec4(v_much * ${(2 / LOOKS).toFixed(6)}); }`;  // (a corner that nothing covers ends at a half)
  return { ship: [SHIP, SHIP_LIGHT], cast: [CAST, CAST_LIGHT], open: [OPEN, OPEN_LIGHT] };
};

// ---- what is out there: takes in what the worker builds, a slice each frame, then works out the shadows, then draws.
// prepare() has to come before the picture is begun, for it paints pictures of its own
const HEART = [0, 8, -72], REACH = 262, KEY = one([-0.62, 0.60, 0.50]), SLICE = 1 << 19;
export const fleet = (kit, program, SHADERS, yard_, file) => {
  const { gl } = kit, D = Object.fromEntries(Object.entries(SHADERS).map(([name, code]) => [name, program(...code)])), still = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]), matrix = new Float32Array(16);
  gl.useProgram(D.ship.p); for (const [name, unit] of [["u_open", 2], ["u_shade", 3], ["u_shade2", 4], ["u_grain", 23], ["u_heaven", 18], ["u_fall", 17]]) gl.uniform1i(D.ship.at[name], unit);
  gl.useProgram(D.open.p); gl.uniform1i(D.open.at.u_shade, 3);
  const mesh = (data) => {                                   // (its corners follow in slices)
    const vao = gl.createVertexArray(), buffer = gl.createBuffer(); gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, data.length, gl.STATIC_DRAW);
    for (const [at, size, kind, exact, offset] of [[0, 3, gl.FLOAT, false, 0], [1, 3, gl.BYTE, true, 12], [2, 4, gl.UNSIGNED_BYTE, true, 16], [3, 4, gl.UNSIGNED_BYTE, true, 20], [4, 3, gl.UNSIGNED_SHORT, true, 24]]) { gl.enableVertexAttribArray(at); gl.vertexAttribPointer(at, size, kind, exact, BYTES, offset); }
    gl.bindVertexArray(null); return { vao, buffer, n: data.length / BYTES };
  };
  const depth = (size, compared = true) => {
    const texture = gl.createTexture(), buffer = gl.createFramebuffer(); gl.activeTexture(gl.TEXTURE3); gl.bindTexture(gl.TEXTURE_2D, texture); gl.texStorage2D(gl.TEXTURE_2D, 1, gl.DEPTH_COMPONENT24, size, size);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, compared ? gl.LINEAR : gl.NEAREST], [gl.TEXTURE_MAG_FILTER, compared ? gl.LINEAR : gl.NEAREST], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_COMPARE_MODE, compared ? gl.COMPARE_REF_TO_TEXTURE : gl.NONE], [gl.TEXTURE_COMPARE_FUNC, gl.LEQUAL]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.bindFramebuffer(gl.FRAMEBUFFER, buffer); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, texture, 0); gl.drawBuffers([gl.NONE]); gl.readBuffer(gl.NONE);
    return { texture, buffer, size, seen: new Float32Array(16) };
  };
  const use = (unit, texture) => { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, texture); };
  const parts = [], things = {}, sunWas = [0, 0, 0], waiting = BUILT.map(([name]) => name);
  // lies: how open each corner lies (look: what a light sees, while that has to be worked out here). stands, others: how
  // far the ship and the rest have grown
  let deck = null, gun = null, coming = null, told, asked = 0, opened = 0, corners = 0, shades = null, lies = null, roam = 0, stands = null, others = null;
  file.then((data) => { told = data; }, () => { told = null; });
  // the ship as a light far off along `d` sees it
  const cast = (map, d) => {
    const r = one(cross(Math.abs(d[1]) > 0.95 ? [1, 0, 0] : [0, 1, 0], d)), u = cross(d, r), k = 1 / REACH;
    map.seen.set([r[0] * k, u[0] * k, -d[0] * k, 0, r[1] * k, u[1] * k, -d[1] * k, 0, r[2] * k, u[2] * k, -d[2] * k, 0, -dot(HEART, r) * k, -dot(HEART, u) * k, dot(HEART, d) * k, 1]);
    use(3, null); use(4, null); gl.bindFramebuffer(gl.FRAMEBUFFER, map.buffer); gl.viewport(0, 0, map.size, map.size); gl.enable(gl.DEPTH_TEST); gl.depthMask(true); gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1.5, 2); gl.useProgram(D.cast.p); gl.uniformMatrix4fv(D.cast.at.u_from, false, map.seen);
    for (const part of [deck, ...parts]) { gl.bindVertexArray(part.vao); gl.drawArrays(gl.TRIANGLES, 0, part.n); }
    gl.disable(gl.POLYGON_OFFSET_FILL); gl.disable(gl.DEPTH_TEST);
  };
  const ask = () => {                                        // (one light of many, evenly over a sphere)
    const y = 1 - (2 * (asked + 0.5)) / LOOKS, a = asked * 2.39996, w = Math.sqrt(1 - y * y), d = [w * Math.cos(a), y, w * Math.sin(a)];
    cast(lies.look, d); use(3, lies.look.texture);
    gl.bindFramebuffer(gl.FRAMEBUFFER, lies.buffer); gl.viewport(0, 0, WIDE, TALL); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE); gl.useProgram(D.open.p); gl.uniformMatrix4fv(D.open.at.u_from, false, lies.look.seen); gl.uniform3f(D.open.at.u_key, ...d);
    for (const part of parts) { gl.uniform1i(D.open.at.u_first, part.first); gl.bindVertexArray(part.vao); gl.drawArrays(gl.POINTS, 0, part.n); }
    if ((asked += 1) === LOOKS) { gl.deleteTexture(lies.look.texture); gl.deleteFramebuffer(lies.look.buffer); }
  };
  const begin = () => {
    const texture = gl.createTexture(), buffer = gl.createFramebuffer(), known = fits(told, parts); gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, texture); gl.texStorage2D(gl.TEXTURE_2D, 1, known ? gl.R8 : gl.RGBA8, WIDE, TALL); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    lies = { texture, buffer }; told = null;
    if (known) { const rows = Math.ceil(corners / WIDE), all = new Uint8Array(WIDE * rows); all.set(known); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1); gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, WIDE, rows, gl.RED, gl.UNSIGNED_BYTE, all); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4); asked = LOOKS; return; }
    gl.bindFramebuffer(gl.FRAMEBUFFER, buffer); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0); gl.clearBufferfv(gl.COLOR, 0, [0, 0, 0, 0]);
    lies.look = depth(LOOK, false);
  };
  // takes in the next slice of what was built
  const load = () => {
    if (!coming) {
      const name = waiting[0], made = yard_.take(name); if (!made) return;
      const [data, mark] = made, m = mesh(data); waiting.shift(); coming = { m, data, at: 0, name };
      if (name > 0) Object.assign(m, { first: corners, mark });
    }
    const { m, data, at, name } = coming;
    gl.bindBuffer(gl.ARRAY_BUFFER, m.buffer); gl.bufferSubData(gl.ARRAY_BUFFER, at, data, at, Math.min(SLICE, data.length - at)); coming.at += SLICE;
    if (coming.at < data.length) return;
    if (name === "gun") gun = m; else if (name in FAR) things[name] = m; else if (name) { corners += m.n; parts.push(m); } else deck = m;
    coming = null;
  };
  // a thing far off: where it is seen from the middle of the floor, and how much of your own way it goes along with
  const set_ = (at, turn, pitch, roll, spin, size, eye) => {
    const [a, b, c, d, e, f, g, h] = [Math.cos(turn), Math.sin(turn), Math.cos(pitch), Math.sin(pitch), Math.cos(roll), Math.sin(roll), Math.cos(spin), Math.sin(spin)];
    const way = (x, y, z) => { [x, z] = [g * x + h * z, g * z - h * x]; [x, y] = [e * x - f * y, f * x + e * y]; [y, z] = [c * y - d * z, d * y + c * z]; [x, z] = [a * x + b * z, a * z - b * x]; return [x * size, y * size, z * size, 0]; };
    matrix.set([...way(1, 0, 0), ...way(0, 1, 0), ...way(0, 0, 1), at[0] + 0.8 * eye[0], at[1] + 0.8 * (eye[1] - 30), at[2] + 0.8 * (eye[2] - 46), 1]); return matrix;
  };
  return {
    D,
    // ships.bin as this graphics card works it out (tools/ship_light.py), once it has
    get packed() {
      if (asked < LOOKS) return null;
      const all = new Uint8Array(4 * WIDE * TALL); gl.bindFramebuffer(gl.FRAMEBUFFER, lies.buffer); gl.readPixels(0, 0, WIDE, TALL, gl.RGBA, gl.UNSIGNED_BYTE, all);
      return packed(Uint8Array.from({ length: corners }, (_, i) => all[4 * i]), parts);
    },
    // one step of all that, the ship first and the others last
    prepare(sun, light) {
      if (!gun) return load();
      if (!shades) return void (shades = { sun: depth(2048), key: depth(2048) });
      if (!shades.keyed) { shades.keyed = true; return cast(shades.key, KEY); }
      if (Math.hypot(sun[0] - sunWas[0], sun[1] - sunWas[1], sun[2] - sunWas[2]) > 0.004) { sunWas.splice(0, 3, ...sun.slice(0, 3)); return cast(shades.sun, sun); }
      if (!lies && told !== undefined) begin();
      else if (waiting.length) load();
      else if (lies) for (let i = light ? 1 : 3; i > 0 && asked < LOOKS; i--) ask();
    },
    draw(set, dt, eye, view, { there = 1, grown = 1, light = false } = {}) {
      if (!deck) return;
      // (what comes too late to grow with the place grows by itself)
      const { p, at } = D.ship, shaded = sunWas[1] !== 0, known = asked >= LOOKS, whole = !waiting.length && !coming;
      const rises = (was, here) => (was === null ? +here : here ? Math.min(was + dt / 1.2, 1) : 0);
      if (known) opened = stands ? Math.min(opened + dt * 1.2, 1) : 1;
      stands = rises(stands, shaded); others = rises(others, whole && shaded); roam += dt;
      gl.useProgram(p); set(at); gl.uniform3f(at.u_key, ...KEY); gl.uniform1f(at.u_opened, opened);
      if (lies) use(2, lies.texture);
      if (shades) { gl.uniformMatrix4fv(at.u_from, false, shades.sun.seen); gl.uniformMatrix4fv(at.u_from2, false, shades.key.seen); use(3, shades.sun.texture); use(4, shades.key.texture); }
      const draw = (m, where, shadows, stage, air) => { gl.uniform4f(at.u_how, there, shadows, stage, air); gl.uniform2i(at.u_first, m.first ?? 0, m.first === undefined || !known ? 0 : 1); gl.uniformMatrix4fv(at.u_at, false, where); gl.bindVertexArray(m.vao); gl.drawArrays(gl.TRIANGLES, 0, m.n); };
      // (before it grows only the deck, unseen: some drivers take their time with a program's first drawing)
      if (grown <= 0) { gl.uniform3f(at.u_grown, 0, -90, 240); gl.colorMask(false, false, false, false); draw(deck, still, 0, 1, 0); gl.colorMask(true, true, true, true); gl.bindVertexArray(null); return; }
      // the station and the others
      gl.uniform3f(at.u_grown, Math.min(grown, others), -200, 600);
      if (things.axle) { const w = [-172, 92, -270]; draw(things.wheel, set_(w, 0.5, 0.42, 0.20, roam * 0.035, 0.72, eye), 0, 0, 0.0012); draw(things.axle, set_(w, 0.5, 0.42, 0.20, 0, 0.72, eye), 0, 0, 0.0012); }
      if (things.escort) { const s = 6 * Math.sin(roam * 0.021); draw(things.escort, set_([122 + s, 92 + 1.5 * Math.sin(roam * 0.05), -250 + s], -0.75, 0.05, 0.10 + 0.02 * Math.sin(roam * 0.07), 0, 0.42, eye), 0, 0, 0.0010); }
      // (it comes from far away and is lost there again, before its way starts over)
      if (things.hauler) { const s = ((roam * 1.1 + 140) % 420) - 210; draw(things.hauler, set_([s, 122 + 0.03 * s, -330], Math.PI / 2 - 0.2, 0, -0.05, 0, 0.26 * Math.min(1, (210.2 - Math.abs(s)) / 40), eye), 0, 0, 0.0016); }
      // shuttles on their way between the station and the hangars, one after another
      if (things.shuttle && !light) for (let i = 0; i < 5; i++) {
        const back = i % 2, k = (roam * 0.011 + i * 0.2) % 1, way = (t) => { const f = back ? t : 1 - t, g = 1 - f, m = i < 3 ? -1 : 1; return [m * (g * g * 60 + 2 * f * g * (118 + 9 * i) + f * f * 150), g * g * 14 + 2 * f * g * (46 + 7 * i) + f * f * 92, g * g * -52 + 2 * f * g * (-20 - 12 * i) + f * f * -262]; }, p_ = way(k), q_ = way(k + 0.004), d = from(q_, p_), turn = Math.atan2(d[0], d[2]), size = 0.52 * Math.min(1, 14 * k, 14 * (1 - k));
        if (size > 0.02) draw(things.shuttle, set_([p_[0] - 0.8 * eye[0], p_[1] - 0.8 * (eye[1] - 30), p_[2] - 0.8 * (eye[2] - 46)], turn, -Math.atan2(d[1], Math.hypot(d[0], d[2])), 0, 0, size, eye), 0, 0.4, 0.0008);
      }
      // the ship: its deck only hides what is below it (the sky's program paints it)
      gl.uniform3f(at.u_grown, grown, -90, 240);
      gl.colorMask(false, false, false, false); draw(deck, still, 0, 1, 0);
      grown = Math.min(grown, stands); gl.uniform3f(at.u_grown, grown, -90, 240);
      if (grown >= 1) {                                                          // (first only how far away it is, so that nothing hidden is painted)
        gl.useProgram(D.cast.p); gl.uniformMatrix4fv(D.cast.at.u_from, false, view); gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(0.5, 16);
        for (const part of parts) { gl.bindVertexArray(part.vao); gl.drawArrays(gl.TRIANGLES, 0, part.n); }
        gl.disable(gl.POLYGON_OFFSET_FILL); gl.useProgram(p);
      }
      gl.colorMask(true, true, true, true);
      if (stands) for (const part of parts) draw(part, still, light ? 0 : 1, 1, 0.0007);
      if (stands && !light) GUNS.forEach(([x, y, z, size], i) => { for (const m of [1, -1]) { const turn = m * (0.55 + 0.30 * Math.sin(roam * 0.13 + 1.7 * i + m)), c = Math.cos(turn) * size, s = Math.sin(turn) * size, up = 0.10 + 0.06 * Math.sin(roam * 0.09 + i), a = Math.cos(up), b = Math.sin(up); matrix.set([c, 0, -s, 0, -s * b, a * size, -c * b, 0, s * a, b * size, c * a, 0, m * x, y, z, 1]); draw(gun, matrix, 0, 1, 0.0007); } });  // (they look out into space, never at the crowd)
      gl.bindVertexArray(null);
    },
  };
};
