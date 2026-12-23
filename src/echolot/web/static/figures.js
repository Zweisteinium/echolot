// The piece in the middle of the visualizer's picture (static/visualizer.js), one per kind of music, each drawn
// with the pen as lines of light, like the rings around it:
// - gyro (techno, and any music): three rings in each other, the lows, mids and highs each turning one, eight arcs
//   around for the eight bands
// - dancers (dance, disco, hip-hop, rock): one or two stick figures on the beat, their moves by the kind of music
// - chains (hard techno and its kin): a weight on chains that drops with each kick
// - mandala (psy, goa, acid): a kaleidoscope of the bands, the spectrum and the melody, turning slowly
// - deep (ambient, classical, ballads): a jellyfish, its bell pulsing with the lows, a tentacle per band
// - cubes (chiptune): the cubes the visualizer began with
// - bloom (sung pop, soul, reggae): a flower that opens with the song
// - orbit (trance): moons around a core, a lap a bar
// - speaker (drum and bass, dubstep, trap): a cabinet whose cone thumps with the kicks
// Lasers come on top where the music is a rave's and the moment strong. Guests pass by where a title or the day
// asks for them.

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const ease = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));
const frac = (x) => x - Math.floor(x);
const bearing = (a, b) => { const d = (b - a) % TAU; return d > Math.PI ? d - TAU : d < -Math.PI ? d + TAU : d; };  // the short way round from a to b
const pick = (seed, n) => (Math.imul((seed ^ (seed >>> 15)) + 0x9e3779b9, 0x85ebca6b) >>> 8) % n;  // one of n, the same for the same seed
const tint = [0, 0, 0];
const blend = (a, b, f) => { tint[0] = mix(a[0], b[0], f); tint[1] = mix(a[1], b[1], f); tint[2] = mix(a[2], b[2], f); return tint; };
const loop = (pen, cx, cy, cz, ux, uy, uz, vx, vy, vz, r, n) => {  // a ring around c in the plane of u and v
  pen.at(cx + ux * r, cy + uy * r, cz + uz * r);
  for (let i = 1; i <= n; i++) {
    const a = (i / n) * TAU, c = Math.cos(a) * r, s = Math.sin(a) * r;
    pen.to(cx + ux * c + vx * s, cy + uy * c + vy * s, cz + uz * c + vz * s);
  }
};
// a value that follows another in two steps: it never jumps, nor starts or stops moving at once (rise, fall: seconds)
const smooth = () => {
  let a = 0, b = 0;
  return (to, dt, rise, fall = rise) => { a = follow(a, to, dt, 0.5 * (to > a ? rise : fall)); b = follow(b, a, dt, 0.5 * (a > b ? rise : fall)); return b; };
};
// a place in the beats that never jumps: on the beat's clock while it is sure (its bars on the clock's), else on at a
// pace of its own (beats a second), gliding from the one to the other
const steady = () => {
  let at = 0, pace = 0;
  return (beat, sure, own, dt) => {
    pace = follow(pace, sure ? 1 / beat.period : own, dt, 0.4);
    at += dt * pace;
    if (sure) { const off = beat.pos - at; at += (off - beat.bar * Math.round(off / beat.bar)) * (1 - Math.exp(-dt / 0.3)); }
    return at;
  };
};
// a change of shape (more arms, other petals) never at once and never in the thick of it: it waits for a new song
// or a stretch that is quiet for a second or more, then the piece dims a little, changes and comes back. Once begun
// it goes through
const morph = () => {
  const m = { shown: null, fade: 1, going: false, seed: null, age: 0 };
  m.step = (wanted, s, tau) => {
    const { now, dt } = s, quiet = now.hush > 0.6 && now.intensity < 0.4;
    m.age = now.seed === m.seed ? m.age + dt : 0;
    m.seed = now.seed;
    if (m.shown === null) m.shown = wanted;
    const fresh = m.age < 3;  // (a new song's first seconds, while its style settles)
    m.going = wanted !== m.shown && (m.going || fresh || quiet || s.clock.paused);
    if (!m.going) m.fade = follow(m.fade, 1, dt, tau);
    else if ((m.fade = follow(m.fade, 0.5, dt, tau)) < 0.68) { m.shown = wanted; m.going = false; }
    return m.shown;
  };
  return m;
};
// what the pieces move by (s.felt): the sound as the style takes it (static/feel.js: temper). Everything follows in
// two steps, quick or slow as the style's lag: a calm style glides, an intense one answers within a few frames, never
// within one. hit is a beat that swells in and ebbs, as hard as the style lets it land, drop the drop the same way.
// quick: how fast an attack may be (an intense style only a bit faster than Lively). rank: fewer (-1), as many (0)
// or more (1) parts where a piece has a count, held until the detail clearly asks for another
function felt() {
  const v = { low: 0, mid: 0, high: 0, loud: 0, lead: 0, hit: 0, drop: 0, rank: 0, quick: 1, bands: new Float32Array(8) };
  const low = smooth(), mid = smooth(), high = smooth(), loud = smooth(), lead = smooth(), hit = smooth(), drop = smooth(), bands = Array.from({ length: 8 }, smooth);
  let beat = 0;
  v.step = (s) => {
    const { heard, now, dt } = s, { lag, hits, detail } = now.temper, quick = Math.max(lag, 0.75);
    v.low = low(heard.low, dt, 0.04 * quick, 0.25 * lag);
    v.mid = mid(heard.mid, dt, 0.08 * quick, 0.35 * lag);
    v.high = high(heard.high, dt, 0.04 * quick, 0.2 * lag);
    v.loud = loud(heard.loud, dt, 0.1 * quick, 0.5 * lag);
    v.lead = lead(heard.lead, dt, 0.06 * quick, 0.3 * lag);
    for (let b = 0; b < 8; b++) v.bands[b] = bands[b](heard.bands[b], dt, 0.05 * quick, 0.3 * lag);
    beat = Math.max(beat * Math.exp(-dt / (0.2 * Math.sqrt(lag))), s.beat ? 1 : 0);
    v.hit = hit(beat * hits, dt, 0.05 * quick);
    v.drop = drop(now.drop, dt, 0.06 * quick, 0.1);
    v.quick = quick;
    v.rank = detail < 0.82 ? -1 : detail > 1.18 ? 1 : Math.abs(detail - 1) < 0.08 ? 0 : v.rank;
  };
  return v;
}

function gyro() {
  const a = [0.4, 0.2, 0];
  let orbit = 0, push = 0;
  return {
    poke() { push = 5; },
    draw(pen, s) {
      const { now, dt, view, felt } = s, { low, mid, high, bands, hit } = felt, p = now.palette, { speed, swing } = now.temper, Y = 1.75;
      push *= Math.exp(-dt / 0.8);
      const hurry = (1 + 2.5 * now.tension + push) * speed, size = (1 - 0.2 * now.tension) * (1 + 0.25 * felt.drop);
      a[0] += dt * (0.25 + 1.6 * mid) * hurry;
      a[1] += dt * (0.2 + 1.1 * low + 2 * hit) * hurry;
      a[2] += dt * (0.5 + 3 * high) * hurry;
      // the outer ring turns about the upright, the middle one tips in it, the inner one turns in that
      let ux = Math.cos(a[0]), uy = 0, uz = -Math.sin(a[0]), vx = 0, vy = 1, vz = 0;
      let wx = uy * vz - uz * vy, wy = uz * vx - ux * vz, wz = ux * vy - uy * vx;
      pen.ink(p.b, 0.3 + 0.7 * low + 0.6 * hit, 3.4 + 1.2 * hit);
      loop(pen, 0, Y, 0, ux, uy, uz, vx, vy, vz, 0.98 * size * (1 + 0.1 * low * swing + 0.07 * hit), 64);
      const c1 = Math.cos(a[1]), s1 = Math.sin(a[1]);
      [vx, vy, vz] = [vx * c1 + wx * s1, vy * c1 + wy * s1, vz * c1 + wz * s1];
      [wx, wy, wz] = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
      pen.ink(blend(p.a, p.b, 0.5), 0.25 + 0.9 * mid + 0.3 * hit, 3);
      loop(pen, 0, Y, 0, ux, uy, uz, vx, vy, vz, 0.76 * size * (1 + 0.08 * mid * swing), 56);
      const c2 = Math.cos(a[2]), s2 = Math.sin(a[2]);
      [ux, uy, uz] = [ux * c2 + wx * s2, uy * c2 + wy * s2, uz * c2 + wz * s2];
      pen.ink(p.a, 0.25 + 1.4 * high, 2.6);
      loop(pen, 0, Y, 0, ux, uy, uz, vx, vy, vz, 0.54 * size * (1 + 0.2 * high * swing), 48);
      pen.ink(p.hot, 0.3 + 0.9 * low + hit, 2.4);  // the bead they turn about
      loop(pen, 0, Y, 0, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.06 + 0.1 * low * swing + 0.05 * hit, 10);
      orbit += dt * (0.08 + 0.22 * felt.loud) * speed;
      for (let b = 0; b < 8; b++) {  // eight arcs around, each as long and as bright as its band is loud
        const level = bands[b], at = orbit + (b * TAU) / 8, half = 0.05 + 0.3 * level * swing, y = Y - 0.25 + 0.4 * level * swing;
        pen.ink(blend(p.a, p.b, b / 7), 0.16 + 1.2 * level, 2.6);
        pen.at(Math.sin(at - half) * 3.1, y, Math.cos(at - half) * 3.1);
        for (let j = 1; j <= 6; j++) { const t = at + half * (j / 3 - 1); pen.to(Math.sin(t) * 3.1, y, Math.cos(t) * 3.1); }
      }
    },
  };
}

// ---- the dancers. A pose is where the hips, feet and hands are and how the body leans. Knees and elbows follow
// from them. A move sets a pose for a place in the beat (b counts beats, e is the song's energy).
// (ell, elr: an elbow forward and down (-1) or out and back (1). pl, pr: a hand shown, its palm up (1) or down (-1))
const STAND = { hx: 0, hy: 0.84, hz: 0, up: 0, lean: 0, tilt: 0, twist: 0, nod: 0, yaw: 0, flx: -0.13, fly: 0, flz: 0, frx: 0.13, fry: 0, frz: 0,
  hlx: -0.24, hly: -0.5, hlz: 0.06, hrx: 0.24, hry: -0.5, hrz: 0.06, out: 0, guitar: 0, ell: 0, elr: 0, pl: 0, pr: 0, lasso: 0 };
const on = (b) => 0.5 + 0.5 * Math.cos(TAU * b);              // 1 on the beat, 0 between
// (a dancer is there on the beat: every hit swings up before it, is 1 on it and ebbs after it, and no move ends late)
const ebb = (x, fall) => Math.exp((-x * x * fall) / (x + 0.2));
const struck = (b, fall, rise = 0.4) => 1 - (1 - ebb(frac(b), fall)) * (1 - ease((frac(b) - 1 + rise) / rise));  // 1 on each beat
const swing = (b) => { const c = Math.cos(Math.PI * b); return c * (1.4 - 0.4 * c * c); };  // 1 on one beat, -1 on the next, resting there a little
const arrive = (b, from = 0.4) => ease((frac(b) - from) / (1 - from));  // 0, then to 1 as the next beat comes
const keyed = (b, keys, from) => { const i = Math.floor(b), n = keys.length; return mix(keys[((i % n) + n) % n], keys[(((i + 1) % n) + n) % n], arrive(b, from)); };  // keys[k] on beat k
const stepped = (b, n, from) => (((Math.floor(b) + arrive(b, from)) % n) + n) % n;  // a pose's number, on to the next one just before each beat
const share = (L, k, n) => clamp(1 - Math.abs(((L - k + 1.5 * n) % n) - 0.5 * n));  // how much of pose k that is
const hands = (T, lx, ly, lz, rx, ry, rz) => { T.hlx = lx; T.hly = ly; T.hlz = lz; T.hrx = rx; T.hry = ry; T.hrz = rz; };
const lift = (x, a, z) => (x > a && x < z ? Math.sin((Math.PI * (x - a)) / (z - a)) : 0);  // up between a and z, down again
const pulse = (x, fall) => (x > 0 ? ebb(x, fall) : ease(1 + x / 0.3));  // 1 at 0, up to it from a little before, then falling
const flight = (x, a, z) => (x > a && x < z ? (4 * (x - a) * (z - x)) / (z - a) ** 2 : 0);  // a jump's height (0-1): off at a, down at z
const akimbo = (T) => { hands(T, -0.14, -0.44, 0.05, 0.14, -0.44, 0.05); T.ell = T.elr = 0.75; };  // the hands on the hips
const FACING = [0, -Math.PI / 2, Math.PI, Math.PI / 2];  // (after none to three quarter turns to the left)
// the Macarena, a pose a count (count one: the right arm out). Each row: the right hand, the left hand, the elbows, the
// palms, and where each hand passes on its way into the row (around the head, in front of the body)
const MACA = [
  [0.17, 0.0, 0.55, -0.2, -0.42, 0.14, 0, 0, -1, 0, 0, 0.03, 0, 0, 0, 0],
  [0.17, 0.0, 0.55, -0.17, 0.0, 0.55, 0, 0, -1, -1, 0, 0, 0, 0, 0.03, 0],
  [0.17, 0.02, 0.54, -0.17, 0.0, 0.55, 0, 0, 1, -1, 0.02, 0.05, -0.05, 0, 0, 0],
  [0.17, 0.02, 0.54, -0.17, 0.02, 0.54, 0, 0, 1, 1, 0, 0, 0, -0.02, 0.05, -0.05],
  [-0.15, 0.01, 0.09, -0.17, 0.02, 0.54, -0.8, 0, 0, 1, 0.04, 0, 0, 0, 0, 0],
  [-0.15, 0.01, 0.09, 0.15, 0.03, 0.12, -0.8, -0.8, 0, 0, 0, 0, 0, -0.04, 0, 0],
  [0.13, 0.22, -0.09, 0.15, 0.03, 0.12, 1, -0.8, 0, 0, 0.12, 0.06, 0.16, 0, 0, 0],
  [0.13, 0.22, -0.09, -0.13, 0.22, -0.09, 1, 1, 0, 0, 0, 0, 0, -0.12, 0.06, 0.16],
  [-0.1, -0.45, 0.13, -0.13, 0.22, -0.09, -0.3, 1, 0, 0, 0.12, 0.05, 0.24, 0, 0, 0],
  [-0.1, -0.45, 0.13, 0.1, -0.43, 0.16, -0.3, -0.3, 0, 0, 0, 0, 0, -0.12, 0.05, 0.24],
  [0.14, -0.5, -0.12, 0.1, -0.43, 0.16, 0.5, -0.3, 0, 0, 0.14, 0.02, 0.1, 0, 0, 0],
  [0.14, -0.5, -0.12, -0.14, -0.5, -0.12, 0.5, 0.5, 0, 0, 0, 0, 0, -0.14, 0.02, 0.1],
  [0.14, -0.5, -0.12, -0.14, -0.5, -0.12, 0.5, 0.5, 0, 0, 0, 0, 0, 0, 0, 0],
  [0.14, -0.5, -0.12, -0.14, -0.5, -0.12, 0.5, 0.5, 0, 0, 0, 0, 0, 0, 0, 0],
  [0.14, -0.5, -0.12, -0.14, -0.5, -0.12, 0.5, 0.5, 0, 0, 0, 0, 0, 0, 0, 0],
  [0.015, 0.0, 0.34, -0.015, 0.0, 0.34, -0.2, -0.2, 0, 0, 0.16, 0, 0.06, -0.16, 0, 0.06],
];
const MACA_SWAY = [1, -1, 1, -1, 1, -1, 1, -1, 1, -1, 1, -1, 0, 0, 0, 0];  // (the weight towards the arm that moves)
const RIDE = [1, -1, 1, 1, -1, 1, -1, -1];  // (the horse's hops: the foot that lands on each beat, 1 the right one)
const MOVES = {
  house(T, b, e) {  // step and touch: out to one side, close, out to the other, close
    T.frx = keyed(b, [0.25, 0.25, 0.25, -0.02]);
    T.flx = keyed(b, [-0.25, 0.02, -0.25, -0.25]);
    const lifted = (0.11 + 0.03 * e) * Math.sin(Math.PI * arrive(b)) ** 0.5, left = ((Math.floor(b) % 4) + 4) % 4 < 2, c = Math.sin((Math.PI * (b - 0.05)) / 2), w = c * (1.3 - 0.3 * c * c), sw = swing(b);
    if (left) T.fly = lifted; else T.fry = lifted;  // (the foot that moves leaves the floor)
    const close = 0.045 * keyed(b, [0, 1, 0, 1], 0.4);
    if (left) T.fly += close; else T.fry += close;  // (the foot that closes only touches, its heel up)
    T.hx = 0.19 * w;  // (over the foot that stands, until the other one is on its way back)
    T.hy = 0.82 - (0.045 + 0.04 * e) * on(b);
    T.tilt = -0.1 * w; T.twist = 0.32 * w; T.nod = 0.1 * struck(b, 4);
    hands(T, -0.23 + 0.05 * w, -0.27 - 0.08 * sw, 0.2 + 0.1 * w, 0.23 + 0.05 * w, -0.27 - 0.08 * sw, 0.2 - 0.1 * w);  // (the arms against the hips)
  },
  clap(T, b, e) {  // the same steps, a clap on two and four
    MOVES.house(T, b, e);
    const w = struck((b + 1) / 2, 7, 0.36), wide = 0.09 * (1 - w);  // (the hands meet on the beat and part again)
    hands(T, mix(T.hlx - wide, -0.02, w), mix(T.hly, 0.0, w), mix(T.hlz, 0.33, w), mix(T.hrx + wide, 0.02, w), mix(T.hry, 0.02, w), mix(T.hrz, 0.33, w));
  },
  pump(T, b, e) {  // a fist up on every beat, the weight from foot to foot
    const sw = swing(b / 2), up = 0.6 * on(b) + 0.4 * struck(b, 4, 0.5), both = clamp((e - 0.65) * 5) * (0.6 * on(b + 0.5) + 0.4 * struck(b + 0.5, 4, 0.5));
    T.flx = -0.21; T.frx = 0.21;
    T.hy = 0.83 - (0.06 + 0.05 * e) * on(b);
    T.hx = 0.06 * sw; T.tilt = -0.07 * sw; T.twist = 0.18 * (up - 0.5) - 0.18 * (both - 0.3 * e); T.lean = 0.05 * on(b); T.nod = 0.14 * struck(b, 4);
    T.fly = 0.05 * Math.max(sw, 0); T.fry = 0.05 * Math.max(-sw, 0);
    hands(T, mix(-0.24, -0.17, both), mix(-0.3, 0.5, both), mix(0.18, 0.08, both) + 0.15 * lift(both, 0, 1), mix(0.22, 0.17, up), mix(-0.02, 0.53, up), mix(0.2, 0.06, up) + 0.1 * lift(up, 0, 1));
  },
  armsup(T, b, e) {  // both arms up, waving from side to side, over there on each beat
    T.flx = -0.2; T.frx = 0.2;
    const sw = swing(b), late = swing(b - 0.12);  // (the hands a little after the body)
    T.hy = 0.83 - (0.05 + 0.05 * e) * on(b);
    T.hx = 0.09 * sw; T.tilt = 0.11 * sw; T.twist = 0.1 * sw;
    T.fly = 0.05 * Math.max(sw, 0) ** 2; T.fry = 0.05 * Math.max(-sw, 0) ** 2;
    hands(T, -0.23 + 0.17 * late, 0.44 - 0.06 * late, 0.04, 0.23 + 0.17 * late, 0.44 + 0.06 * late, 0.04);
    T.ell = T.elr = 0.4;
  },
  jump(T, b, e) {  // off the ground between the beats, landing on them
    const x = frac(b), air = flight(x, 0.22, 0.97), up = (0.11 + 0.07 * e) * air, soft = lift(frac(b + 0.12), 0, 0.42);  // (deep in the knees around the beat)
    T.up = up; T.fly = T.fry = up + 0.05 * air;
    T.flx = -0.15; T.frx = 0.15;
    T.hy = 0.84 - 0.12 * soft; T.lean = 0.12 * soft; T.nod = 0.12 * soft;
    hands(T, -0.24, 0.3 + 0.18 * air, 0.12, 0.24, 0.3 + 0.18 * air, 0.12);
    T.ell = T.elr = 0.3;
  },
  disco(T, b, e) {  // a point up to one side, then down across to the other
    const w = keyed(b / 2, [1, 0], 0.55), way = Math.sin(Math.PI * w);
    T.flx = -0.22; T.frx = 0.22;
    T.hx = mix(0.07, -0.08, w); T.tilt = mix(-0.08, 0.12, w); T.twist = mix(-0.3, 0.25, w);
    T.hy = 0.82 - (0.025 + 0.03 * e) * on(b);
    T.fry = 0.06 * w; T.fly = 0.06 * (1 - w);  // (the knee of the free leg drops in)
    akimbo(T);
    T.hrx = mix(-0.17, 0.42, w); T.hry = mix(-0.4, 0.38, w); T.hrz = mix(0.27, 0.05, w) + 0.2 * way; T.elr = 0;
    T.nod = -0.1 * w + 0.12 * (1 - w);
    const bar = Math.floor(b / 4), last = ((bar % 8) + 8) % 8 === 7 && frac(b / 4) >= 0.5;
    if (last) { const f = (frac(b / 4) - 0.5) * 2; T.yaw = TAU * ease(f); T.fly += 0.05 * lift(f, 0.1, 0.5); T.fry += 0.05 * lift(f, 0.5, 0.95); }  // (a turn on the spot as eight bars end)
  },
  hakken(T, b, e) {  // a kick forward with each beat, one foot and then the other, hopping over from the one to the other
    const left = Math.floor(b + 0.5) & 1, k = on(b), up = 0.2 * k ** 0.6, sw = swing(b);
    T.flx = -0.1; T.frx = 0.1;
    if (left) { T.flz = 0.38 * k; T.fly = up; } else { T.frz = 0.38 * k; T.fry = up; }
    const hop = 0.05 * (1 - k) ** 2;
    T.up = hop; T.fly += hop; T.fry += hop;
    T.hy = 0.81; T.hx = -0.05 * sw; T.hz = -0.05;
    T.lean = -0.1 + 0.06 * k; T.tilt = 0.05 * sw; T.twist = 0.25 * sw; T.nod = 0.14 * k;
    const pump = sw * (0.12 + 0.05 * e);
    hands(T, -0.22, -0.2 - 0.3 * pump, 0.2 + pump, 0.22, -0.2 + 0.3 * pump, 0.2 - pump);  // (each arm with the other side's leg)
  },
  hiphop(T, b, e) {  // deep in the knees on two and four, the head nodding, an arm in the air that beats time
    const down = 0.5 + 0.5 * swing(b - 1), sw = swing(b / 2), chop = 0.6 * on(b) + 0.4 * struck(b, 4);
    T.flx = -0.24; T.frx = 0.24;
    T.hy = 0.83 - (0.07 + 0.05 * e) * down - 0.02 * on(b);
    T.nod = 0.26 * struck(b, 4); T.lean = 0.05 + 0.07 * down;
    T.hx = 0.07 * sw; T.tilt = -0.1 * sw; T.twist = 0.2 * sw;
    T.fly = 0.04 * Math.max(sw, 0); T.fry = 0.04 * Math.max(-sw, 0);
    hands(T, -0.25, -0.36 + 0.06 * down, 0.14 + 0.05 * sw, 0.27, 0.42 - 0.14 * chop, 0.12 + 0.14 * chop);
    T.elr = 0.25;
  },
  bounce(T, b, e) {  // both hands pushing the beat down, leaning to one side and the other
    const d = 0.6 * on(b) + 0.4 * struck(b, 4), sw = swing(b / 2);
    T.flx = -0.24; T.frx = 0.24;
    T.hy = 0.82 - (0.07 + 0.05 * e) * on(b);
    T.hx = 0.07 * sw; T.tilt = -0.09 * sw; T.twist = 0.15 * sw;
    T.nod = 0.24 * struck(b, 4); T.lean = 0.06;
    T.fly = 0.05 * Math.max(sw, 0); T.fry = 0.05 * Math.max(-sw, 0);
    hands(T, -0.27, 0.06 - 0.2 * d, 0.3, 0.27, 0.06 - 0.2 * d, 0.3);
  },
  rock(T, b, e) {  // an air guitar: one hand on the neck, one strumming, down on the beat and up again
    const sw = Math.sin((TAU * b) / 8), kick = on(b);
    T.flx = -0.27; T.frx = 0.27;
    T.guitar = 1;
    T.lean = -0.1 + 0.08 * kick; T.twist = 0.22 + 0.08 * sw; T.hx = 0.06 * sw; T.tilt = -0.07 * sw;
    T.hy = 0.81 - (0.03 + 0.03 * e) * kick;
    T.frz = 0.05; T.fry = 0.05 * (1 - kick);  // (the front foot taps)
    T.nod = 0.28 * struck(b, 4);
    const s = Math.sin(TAU * b);
    hands(T, -0.47 + 0.05 * Math.sin((TAU * b) / 4), -0.02, 0.2, 0.1 - 0.02 * s, -0.3 - 0.11 * s, 0.27);
  },
  windmill(T, b, e) {  // the strumming arm in great circles, through the strings on every second beat
    MOVES.rock(T, b, e);
    const a = Math.PI * (b + 0.85);
    T.hrx = 0.17 + 0.47 * Math.sin(a); T.hry = 0.01 + 0.47 * Math.cos(a); T.hrz = 0.15 - 0.06 * Math.cos(a); T.elr = -0.6;  // (nearly straight, round its shoulder)
    T.tilt += 0.08 * Math.cos(a); T.hy -= 0.02 * (0.5 - 0.5 * Math.cos(a));
  },
  metal(T, b, e) {  // the head banging, horns in the air
    T.flx = -0.3; T.frx = 0.3;
    const bang = 0.5 * on(b) + 0.5 * on(b) ** 2;
    T.lean = 0.05 + 0.45 * bang; T.nod = 0.6 * on(b + 0.06) ** 1.5; T.hz = -0.08 * bang;  // (the hips go back as the head goes down)
    T.hy = 0.8 - 0.05 * bang;
    hands(T, -0.26, -0.3, 0.16, 0.27, 0.44 + 0.06 * bang, 0.1 - 0.1 * bang);
    T.elr = 0.3;
  },
  robot(T, b) {  // from one stiff pose to the next, only just before the beat
    const L = stepped(b, 4, 0.6), a = share(L, 0, 4), c = share(L, 1, 4), d = share(L, 2, 4), f = share(L, 3, 4);
    hands(T, -0.3 * (a + c) - 0.45 * (d + f), 0.3 * a - 0.02 * c - 0.25 * d + 0.25 * f, 0.02 * a + 0.3 * c,
      0.3 * (a + c) + 0.45 * (d + f), -0.02 * a + 0.3 * c + 0.25 * d - 0.25 * f, 0.3 * a + 0.02 * c);
    T.twist = 0.2 * keyed(b / 2, [1, -1], 0.85);
    T.tilt = 0.06 * keyed(b, [1, 0, -1, 0], 0.8);
    T.hy = 0.88;
  },
  sway(T, b) {  // slowly from side to side, the free heel up
    const sw = Math.sin((TAU * b) / 4), late = Math.sin((TAU * (b - 0.25)) / 4);
    T.flx = -0.15; T.frx = 0.15;
    T.hx = 0.1 * sw; T.tilt = -0.08 * sw + 0.03 * late; T.twist = 0.12 * late;
    T.hy = 0.86 - 0.02 * Math.abs(sw); T.nod = 0.07 * on(b / 2);
    T.fly = 0.04 * Math.max(sw, 0) ** 2; T.fry = 0.04 * Math.max(-sw, 0) ** 2;
    hands(T, -0.23 - 0.05 * late, -0.42, 0.1 + 0.05 * late, 0.23 - 0.05 * late, -0.42, 0.1 - 0.05 * late);
  },
  lighter(T, b) {  // and a light held up
    MOVES.sway(T, b);
    T.hrx = 0.2 + 0.14 * Math.sin((TAU * (b - 0.04)) / 4); T.hry = 0.5; T.hrz = 0.06;
  },
  crouch(T, b, e, much) {  // down and tense, as a drop builds, bobbing on the beat
    T.flx = -0.22; T.frx = 0.22;
    T.hy = 0.86 - 0.3 * much + 0.025 * on(b) * much;
    T.lean = 0.25 * much;
    hands(T, -0.28, -0.3 + 0.25 * much, 0.2, 0.28, -0.3 + 0.25 * much, 0.2);
  },
  groove(T, b, e) {  // a quiet part: the weight from foot to foot, a nod, the arms loose
    const sw = swing(b), late = swing(b - 0.15);
    T.flx = -0.17; T.frx = 0.17;
    T.hx = 0.06 * sw; T.tilt = -0.05 * sw; T.twist = 0.14 * late;
    T.hy = 0.845 - (0.025 + 0.03 * e) * on(b);
    T.fly = 0.04 * Math.max(sw, 0) ** 2; T.fry = 0.04 * Math.max(-sw, 0) ** 2;
    T.nod = 0.12 * struck(b, 4);
    hands(T, -0.23, -0.4 + 0.02 * late, 0.14 + 0.06 * late, 0.23, -0.4 - 0.02 * late, 0.14 - 0.06 * late);
  },
  leap(T, b, e) {  // a drop: star jumps, arms and legs flung wide in the air, deep in the knees as they land on the beat
    const x = frac(b), air = flight(x, 0.2, 0.98), up = (0.17 + 0.09 * e) * air, soft = lift(frac(b + 0.14), 0, 0.44), wide = air;
    T.up = up; T.fly = T.fry = up + 0.03 * air;
    T.flx = -0.17 - 0.22 * wide; T.frx = 0.17 + 0.22 * wide;
    T.hy = 0.85 - 0.18 * soft; T.lean = 0.16 * soft; T.nod = 0.15 * soft - 0.1 * wide;
    hands(T, -0.27 - 0.17 * wide, 0.02 + 0.36 * wide, 0.14 - 0.1 * wide, 0.27 + 0.17 * wide, 0.02 + 0.36 * wide, 0.14 - 0.1 * wide);
  },
  ymca(T, b, e) {  // four letters, a beat each
    const L = stepped(b, 4, 0.45), y = share(L, 0, 4), m = share(L, 1, 4), c = share(L, 2, 4), a = share(L, 3, 4);
    T.flx = -0.2; T.frx = 0.2;
    T.hy = 0.83 - (0.03 + 0.03 * e) * on(b);
    T.out = m;
    hands(T, -0.42 * y - 0.1 * m - 0.42 * c - 0.05 * a, 0.44 * y + 0.04 * m - 0.16 * c + 0.52 * a, 0.05 * y + 0.1 * m + 0.05 * c + 0.05 * a,
      0.42 * y + 0.1 * m - 0.1 * c + 0.05 * a, 0.44 * y + 0.04 * m + 0.5 * c + 0.52 * a, 0.05 * y + 0.1 * m + 0.05 * c + 0.05 * a);
    T.hx = 0.05 * (c - m); T.tilt = -0.1 * c;
  },
  rick(T, b, e) {  // the side step, the arms swinging low
    MOVES.house(T, b, e);
    const sw = swing(b);
    hands(T, -0.12 + 0.16 * sw, -0.3, 0.28, 0.12 + 0.16 * sw, -0.3, 0.28);
    T.twist = 0.25 * sw;
  },
  // Gangnam Style, as PSY dances it (the plan below says which part of the song gets which; g is the plan's step, to
  // where the next one begins, in beats)
  gallop(T, b, e, g) {  // the horse: wrists crossed as on the reins, a hop on every beat, right, left, right, right, then left, right, left, left
    const c = (((b - 4 * (g ? g.bar : 0)) % 8) + 8) % 8, k = Math.floor(c), x = c - k, now = RIDE[k], then = RIDE[(k + 1) % 8], over = ease((x - 0.3) / 0.7), w = mix(now, then, over), bump = on(b - 0.02);
    const foot = (side) => {  // (a foot's place: 0 standing, 1 up behind. Off the floor after the beat, down on the next one)
      const up = mix(now === side ? 0 : 1, then === side ? 0 : 1, now === side ? ease((x - 0.25) / 0.6) : clamp((x - 0.3) / 0.7) ** 2);  // (it falls onto the beat, and stops there)
      return [up, up * (0.2 + 0.05 * e) + (now === side && then === side ? 0.07 * lift(x, 0.35, 1) : 0)];
    };
    const [l, ly] = foot(-1), [r, ry] = foot(1);
    T.fly = ly; T.fry = ry; T.flz = 0.06 - 0.14 * l * l; T.frz = 0.06 - 0.14 * r * r;
    T.flx = -0.15; T.frx = 0.15;
    T.up = (0.05 + 0.03 * e) * flight(x, 0.4, 0.98);
    T.hy = 0.77 - (0.05 + 0.02 * e) * bump; T.hz = -0.03;
    T.hx = 0.125 * w; T.twist = 0.2 * w; T.tilt = -0.07 * w; T.lean = 0.02 + 0.07 * bump; T.nod = 0.16 * on(b - 0.1) - 0.06;
    const d = 0.1 * on(b - 0.03);  // (the reins give with each landing, a little after the body)
    hands(T, 0.05, -0.13 - d, 0.33, -0.05, -0.1 - d, 0.36);  // (the right wrist over the left)
  },
  lasso(T, b, e, g) {  // the horse on, the left hand on the reins, the right spinning a lasso over the head, once a beat
    MOVES.gallop(T, b, e, g);
    const a = TAU * b;
    T.hlx = -0.02; T.hlz = 0.33;
    T.hrx = 0.2 + 0.12 * Math.cos(a); T.hry = 0.44 + 0.02 * Math.sin(a); T.hrz = 0.04 + 0.12 * Math.sin(a);
    T.elr = 0.6; T.lasso = 1; T.tilt -= 0.03;
  },
  flick(T, b, e, g) {  // "Eh- sexy lady": the hands on the hips, the right leg out, the hips swung; then the leg flicked out four times, and drawn in
    const k = Math.max(b - 4 * g.bar, 0), j = k - 4, then = ease((k - 3.3) / 0.7), back = ease((j - 3.35) / 0.6), f = j < 3 ? struck(j, 4, 0.5) : ebb(j - 3, 4);
    akimbo(T);
    // (out to the side as it begins, lifted on the way; "Eh-" a swing of the hips a beat, "sexy
    // lady" a flick a beat, the hip lifting it; the last one drawn back in along the floor)
    const swung = keyed(k, [-0.02, 0.08, -0.07, 0.08], 0.2), kicked = -0.15 - 0.02 * f;
    T.flx = -0.2; T.frx = mix(mix(0.22, 0.38, ease(k)), mix(0.36 + 0.1 * f, 0.22, back), then); T.frz = 0.1 * f * then * (1 - back);
    T.fry = 0.11 * lift(k, 0, 1.02) + (0.02 + 0.17 * f) * then * (1 - back) + 0.05 * lift(back, 0, 1);
    T.hx = mix(swung, kicked * (1 - back), then); T.tilt = mix(-1.2 * swung, (-0.04 - 0.09 * f) * (1 - back), then); T.twist = mix(0.6 * swung - 0.1, 0.1 * f, then);
    T.nod = mix(0.1 * struck(k, 4), 0.14 * f, then); T.hy = 0.81 - 0.03 * on(k);
    T.hlx += 0.6 * T.hx; T.hrx += 0.6 * T.hx;
  },

  swagger(T, b) {  // the intro: cool, the weight from foot to foot, the hands on the hips, a nod on each beat
    const sw = Math.sin((Math.PI * b) / 2);
    akimbo(T);
    T.flx = -0.2; T.frx = 0.2; T.hx = 0.08 * sw; T.tilt = -0.07 * sw; T.twist = 0.16 * sw; T.fly = 0.04 * Math.max(sw, 0) ** 2; T.fry = 0.04 * Math.max(-sw, 0) ** 2;
    T.hy = 0.83 - 0.025 * on(b); T.lean = -0.06; T.nod = 0.12 * struck(b, 4) - 0.05;
  },
  sidestep(T, b, e) {  // a verse: step and touch from side to side, the hands on the hips, the chin up
    MOVES.house(T, b, e);
    akimbo(T);
    T.nod = 0.14 * struck(b, 4) - 0.05; T.lean = -0.05; T.twist *= 0.7;
  },
  strut(T, b, e) {  // "Naneun sanai": the same steps, the fists pumping by turns
    MOVES.house(T, b, e);
    const p = on(b) ** 1.5, r = Math.floor(b + 0.5) & 1 ? p : 0, l = p - r;
    hands(T, -0.22, -0.32 + 0.14 * l, 0.14 + 0.2 * l, 0.22, -0.32 + 0.14 * r, 0.14 + 0.2 * r);
    T.nod = 0.16 * p - 0.04; T.lean = -0.03; T.twist = 0.25 * (l - r);
  },
  lovely(T, b) {  // "Areumdawo sarangseureowo": the hands under the chin, swaying, the head on one side
    const sw = Math.sin((Math.PI * b) / 2);
    T.flx = -0.18; T.frx = 0.18;
    T.hx = 0.09 * sw; T.tilt = 0.1 * sw; T.twist = 0.12 * sw;
    T.hy = 0.82 - 0.025 * on(b);
    T.fly = 0.05 * Math.max(sw, 0) ** 2; T.fry = 0.05 * Math.max(-sw, 0) ** 2;  // (a knee dropping in, its heel up)
    hands(T, -0.04, 0.03, 0.2, 0.04, 0.03, 0.2); T.ell = T.elr = -0.5;
  },
  hey(T, b, e) {  // "Geurae neo hey": swaying on, a hand on the hip, a finger shot at the one watching on each hey (the second half of beat two)
    MOVES.lovely(T, b, e);
    const c = ((b % 4) + 4) % 4, pt = ease((c - 1.1) / 0.4) * (1 - ease((c - 2.2) / 0.8)), jab = pulse(c - 1.5, 5);
    hands(T, -0.14, -0.44, 0.05, mix(0.12, 0.34, pt), mix(-0.12, 0.17 + 0.05 * jab, pt), mix(0.26, 0.4, pt));
    T.ell = 0.75; T.elr = mix(-0.4, 0, pt);
    T.lean += 0.12 * pt + 0.05 * jab; T.nod += 0.15 * jab; T.hy -= 0.03 * jab; T.tilt *= 1 - 0.7 * pt;
  },
  build(T, b, e, g, to) {  // "Jigeumbuteo gal dekkaji gabolkka": marching on the spot, fists pumping, lower and lower; still as the music stops
    const stop = to - 2.25, k = Math.min(b, stop), much = clamp((k - 4 * g.bar) / (stop - 4 * g.bar)), still = ease((b - stop) / 0.3);
    const left = Math.floor(k) & 1, s = Math.sin(Math.PI * frac(k)) * (1 - still), l = left ? s : 0, r = s - l;
    T.flx = -0.13; T.frx = 0.13; T.fly = 0.16 * l; T.fry = 0.16 * r; T.hx = 0.09 * (l - r); T.tilt = -0.06 * (l - r); T.twist = 0.2 * (l - r);
    T.hy = 0.83 - 0.1 * much - 0.03 * on(k) * (1 - still) - 0.05 * still;
    T.lean = 0.1 + 0.2 * much + 0.12 * still; T.nod = mix(0.1, 0.45, still);
    hands(T, -0.22, -0.32 + 0.2 * r, 0.16 + 0.16 * r, 0.22, -0.32 + 0.2 * l, 0.16 + 0.16 * l);
    hands(T, mix(T.hlx, -0.14, still), mix(T.hly, -0.55, still), mix(T.hlz, 0.2, still), mix(T.hrx, 0.14, still), mix(T.hry, -0.55, still), mix(T.hrz, 0.2, still));  // (then the hands on the thighs, the head down)
  },
  shout(T, b, e, g) {  // "Oppan Gangnam style!": a step towards the one watching, pointing, a nod on each syllable (from beat two on)
    const c = g ? b - 4 * g.bar : ((b % 4) + 4) % 4, arm = ease((c - 0.2) / 0.8);
    let jab = 0;
    for (const at of [1, 1.5, 2, 2.5, 3, 3.5]) jab = Math.max(jab, pulse(c - at, 6));
    T.flx = -0.2; T.frx = 0.2;
    T.frz = 0.12 * ease((c - 0.4) / 0.6) * (1 - ease((c - 3.45) / 0.5)); T.fry = 0.09 * (lift(c, 0.35, 1.02) + lift(c, 3.4, 4));  // (and back)
    T.hz = 0.5 * T.frz; T.lean = 0.1 * arm + 0.05 * jab; T.nod = 0.2 * jab; T.hy = 0.83 - 0.03 * jab;
    hands(T, -0.14, -0.44, 0.05, mix(0.2, 0.34, arm), mix(-0.3, 0.16 + 0.07 * jab, arm), mix(0.1, 0.4, arm));
    T.ell = 0.75;
  },
  elevator(T, b) {  // the elevator: the legs wide, the hands behind the head, the hips thrust on each beat
    const p = 0.5 * on(b) + 0.5 * struck(b, 4);
    T.flx = -0.32; T.frx = 0.32; T.hy = 0.74 + 0.03 * p; T.hz = -0.06 + 0.15 * p; T.lean = 0.06 - 0.24 * p;
    T.nod = 0.1 - 0.15 * p; T.hx = 0.03 * swing(b / 2); T.twist = 0.08 * swing(b / 2);
    hands(T, -0.11, 0.21, -0.1, 0.11, 0.21, -0.1); T.ell = T.elr = 1;
  },
  rollpop(T, b, e, g) {  // the bridge: a lunge bouncing four times, the hips rolled twice, the back knee popped, the chest and arms popped
    const k = Math.max(b - 4 * g.bar, 0), q = k % 8, roll = lift(q, 4, 6), a = TAU * (q - 4);
    T.frx = 0.36; T.frz = 0.06; T.flx = -0.26; T.flz = -0.02;  // (a lunge to the right side, the left leg long)
    T.hy = 0.76 - 0.07 * on(q) * (1 - ease((q - 3.2) / 0.8)) - 0.05 * ease((q - 3.2) / 0.8); T.lean = 0.12; T.tilt = -0.06;
    T.hx = 0.08 - 0.1 * roll * Math.sin(a); T.hz = 0.06 * roll * (Math.cos(a) - 1); T.tilt += 0.12 * roll * Math.sin(a);
    const pop = pulse(q - 6, 5) + pulse(q - 6.5, 5), chest = ease((q - 6.45) / 0.55) * (1 - ease((q - 7.2) / 0.8));
    T.fly = 0.05 * pop; T.hy -= 0.03 * pop; T.lean -= 0.2 * chest; T.nod = 0.1 * struck(q, 4) - 0.1 * chest;
    hands(T, mix(0.06, -0.42, chest), mix(-0.46, -0.05, chest), mix(0.2, 0.12, chest), mix(0.17, 0.42, chest), mix(-0.48, -0.05, chest), mix(0.18, 0.12, chest));
  },
  finale(T, b, e, g) {  // the last "Oppan Gangnam style", then lean, kick and the pose, held
    const k = b - 4 * g.bar, held = ease((k - 3.4) / 0.6);  // (there on the last beat)
    MOVES.shout(T, 4 * g.bar + Math.min(k, 3.4), e, g);
    if (k < 3.4) return;
    T.frx = mix(0.2, 0.42, held); T.frz *= 1 - held; T.fry = T.fry * (1 - held) + 0.14 * lift(k, 3.4, 4.02); T.hz *= 1 - held;
    T.tilt = 0.22 * held; T.hx = -0.04 * held; T.lean = mix(T.lean, -0.05, held); T.nod = mix(T.nod, -0.1, held);
    hands(T, -0.14, -0.44, 0.05, mix(T.hrx, 0.4, held), mix(T.hry, 0.42, held), mix(T.hrz, 0.12, held));
  },
  // the Macarena: a round of sixteen counts (g.r: how many rounds turned before it)
  maca(T, b, e, g) {
    const k = b - 4 * g.bar, i = Math.floor(k), n = ((i % 16) + 16) % 16, f = ease((k - i - 0.4) / (n === 14 ? 0.5 : 0.6)), v = Math.sin(Math.PI * f);  // (the clap is there as they land)
    const A = MACA[n], Z = MACA[(n + 1) % 16], at = (j) => mix(A[j], Z[j], f) + (j < 6 ? v * Z[10 + j] : 0);
    hands(T, at(3), at(4), at(5), at(0), at(1), at(2));
    T.elr = at(6); T.ell = at(7); T.pr = at(8); T.pl = at(9);
    const side = keyed(k, MACA_SWAY, 0.3), late = keyed(k - 0.04, MACA_SWAY, 0.36);  // (a bounce each beat, the weight towards the arm that moves, the other knee giving, the chest after the hips)
    T.flx = -0.16; T.frx = 0.16;
    T.hy = 0.84 - (0.03 + 0.02 * e) * on(k);
    T.hx = 0.06 * side; T.tilt = -0.05 * side; T.twist = 0.16 * late;
    T.fly = 0.05 * Math.max(side, 0) ** 2; T.fry = 0.05 * Math.max(-side, 0) ** 2;
    T.nod = 0.06 * struck(k, 4) + 0.12 * (ease((k - 5.4) / 0.6) - ease((k - 7.4) / 0.6));  // (the head bowed under the hands)
    // "Eeeh, Macarena": the hips swung round, to the side on each count, the hands on them going with them, the chest
    // steady; "Aay!": a jump, a quarter turn to the left, a clap as they land (the hands stay up as the knees give)
    const roll = ease((k - 11.3) / 0.7) * (1 - ease((k - 14) / 0.4)), a = Math.PI * (k - 12), rx = 0.09 * roll * Math.cos(a), rz = 0.04 * roll * Math.sin(a);
    T.hx += rx; T.hz += rz; T.tilt -= 1.4 * rx; T.lean -= 1.2 * rz; T.hy -= 0.02 * roll;
    T.hrx += 0.8 * rx; T.hlx += 0.8 * rx; T.hrz += 0.8 * rz; T.hlz += 0.8 * rz;
    const air = flight(k, 14.3, 14.94), crouch = lift(k, 13.9, 14.4), land = lift(k, 14.84, 15.6);
    T.up = (0.12 + 0.05 * e) * air; T.fly += 1.2 * T.up; T.fry += 1.2 * T.up;
    T.hy -= 0.08 * crouch + 0.08 * land; T.hly += 0.07 * land; T.hry += 0.07 * land; T.lean += 0.12 * (crouch + land); T.nod += 0.12 * pulse(k - 15, 5);
    T.yaw = FACING[(g.r || 0) & 3] - (Math.PI / 2) * ease((k - 14.28) / 0.6);
  },
  hips(T, b, e, g) {  // between the rounds: the hands on the hips, swinging them from side to side, facing where the last round left off
    const sw = swing(b);
    akimbo(T);
    T.flx = -0.17; T.frx = 0.17;
    T.hx = 0.08 * sw; T.tilt = -0.11 * sw; T.twist = 0.1 * swing(b - 0.12); T.hy = 0.83 - 0.025 * on(b); T.nod = 0.08 * struck(b, 4);
    T.hlx += 0.03 * sw; T.hrx += 0.03 * sw;
    T.fly = 0.045 * Math.max(sw, 0) ** 2; T.fry = 0.045 * Math.max(-sw, 0) ** 2;
    T.yaw = FACING[((g && g.r) || 0) & 3];
  },
  // and the two as one move each: the plan's step at beat b, gliding into the next one over the half beat before it
  gangnam(T, b, e) { perform(T, b, e); },
  macarena(T, b, e) { perform(T, b, e); },
  walk(T, b) {  // walking, a foot down on each beat, the arms stiff
    const stride = (x) => { x = frac(x); return x < 0.5 ? [0.22 - 0.88 * x, 0] : [-0.22 + 0.44 * ease((2 * x - 1.12) / 0.88), 0.11 * Math.sin(Math.PI * (2 * x - 1)) ** 0.5]; };  // (down in front on the beat, back under the body, up and forward)
    const [lz, ly] = stride(b / 2), [rz, ry] = stride(b / 2 + 0.5), sw = swing(b);
    T.flx = -0.09; T.frx = 0.09; T.flz = lz; T.fly = ly; T.frz = rz; T.fry = ry;
    T.hy = 0.855 - 0.02 * on(b); T.hx = -0.05 * Math.sin(Math.PI * b); T.tilt = 0.05 * Math.sin(Math.PI * b); T.twist = 0.2 * sw; T.lean = 0.04; T.nod = 0.07 * on(b);
    hands(T, -0.22, -0.3, 0.2 - 0.17 * sw, 0.22, -0.3, 0.2 + 0.17 * sw);
  },
  lean(T) {  // the whole body leaning forward, the feet where they are
    T.lean = 0.7; T.hz = 0.36; T.hy = 0.7;
    hands(T, -0.24, -0.5, 0.0, 0.24, -0.5, 0.0);
  },
  idle(T, b, e, t) {  // the song is paused: waiting, a foot tapping
    T.hy += 0.008 * Math.sin(t * 1.5);
    T.twist = 0.2 * Math.sin(t * 0.7);
    T.fry = 0.05 * Math.max(Math.sin(t * 7), 0);
  },
  sit(T, b, e, t) {  // paused for a while: sitting down, leaning back on the hands
    T.hy = 0.2; T.hz = -0.05; T.lean = -0.25;
    T.flz = T.frz = 0.42;
    hands(T, -0.3, -0.7, -0.25, 0.3, -0.7, -0.25);
    T.nod = 0.05 * Math.sin(t * 0.9);
  },
  sleep(T, b, e, t) {  // and longer: asleep over the knees
    T.hy = 0.2; T.hz = -0.05; T.lean = 0.3 + 0.02 * Math.sin(t * 1.2); T.nod = 0.8;
    T.flz = T.frz = 0.42;
    hands(T, -0.15, -0.28, 0.34, 0.15, -0.28, 0.34);
  },
  watch(T, b, e, t) {  // cannot sleep: sitting, looking at the wrist again and again
    MOVES.sit(T, b, e, t);
    const look = ease(Math.sin(t * 0.8) * 2);
    T.hlx = mix(-0.3, -0.05, look); T.hly = mix(-0.7, -0.05, look); T.hlz = mix(-0.25, 0.3, look);
    T.nod = 0.35 * look;
    T.fry = 0.05 * Math.max(Math.sin(t * 9), 0);
  },
};
const SETS = {  // a style's moves: one of them for eight bars, then the next
  house: ["house", "clap", "pump", "house", "armsup"], disco: ["disco", "clap", "disco", "pump"], rave: ["armsup", "pump", "jump", "armsup"],
  hard: ["hakken", "pump", "hakken", "jump"], hiphop: ["hiphop", "bounce", "hiphop", "house"], rock: ["rock", "rock", "pump", "windmill"],
  metal: ["metal", "rock", "metal", "windmill"], robot: ["robot"], sway: ["sway"],
};
// and for the song's quiet parts and its strongest ones (a drop: star jumps first)
const QUIET = { rock: "rock", metal: "rock", robot: "robot", sway: "sway", hiphop: "hiphop" };
const PEAKS = {
  house: ["armsup", "jump", "pump"], disco: ["disco", "armsup", "pump"], rave: ["jump", "armsup", "leap"], hard: ["hakken", "jump", "leap"],
  hiphop: ["bounce", "pump", "jump"], rock: ["windmill", "jump", "pump"], metal: ["metal", "windmill"], robot: ["robot"], sway: ["sway", "lighter"],
};
// the dance of a song that has one (static/feel.js: eggs gallop and macarena): a plan of the song's bars, each step a
// move from a bar on (bars from the song's first downbeat). The originals get their own: Gangnam Style its sections
// as PSY dances them in the video and on stage, the Macarena (Bayside Boys Mix, and the covers that keep its
// arrangement) its rounds where the song's phrases are, each jump on "Aay!". Their analysed parts begin on the bars
// below, so they find them, shifted where another master starts earlier or later. Any other version gets a plan by
// its parts: a calm one sways, the others the chorus' moves or a Macarena round after the other, the bars left before
// the next part grooving. A song not analysed yet: those moves all along
const ORIGINALS = {
  gangnam: { parts: [8, 24, 33, 53, 69, 78, 84, 98, 105], plan: steps(`0 swagger 3 shout 4 gallop 8 sidestep 16 strut 24 lovely 26 hey 28 lovely
    30 hey 32 build 36 shout 37 gallop 39 lasso 41 gallop 43 lasso 45 flick 47 gallop 49 flick 51 lasso 53 elevator 61 sidestep 69 lovely
    71 hey 73 lovely 75 hey 77 build 81 shout 82 gallop 84 lasso 86 gallop 88 lasso 90 flick 92 gallop 94 flick 96 lasso 98 rollpop
    106 shout 107 gallop 108 flick 110 gallop 112 flick 114 lasso 116 finale`) },
  macarena: { parts: [5, 21, 29, 33, 41, 49, 65, 70, 78, 82, 89], plan: steps(`-1 maca 3 maca 7 maca 11 hips 13 maca 17 maca 21 maca 25 maca
    29 maca 33 maca 37 maca 41 maca 45 maca 49 maca 53 maca 57 maca 61 maca 65 hips 66 maca 70 maca 74 maca 78 maca 82 maca 86 maca 90 maca 94 hips`) },
};
const CHORUS = steps("0 gallop 2 lasso 4 gallop 6 lasso 8 flick 10 gallop 12 flick 14 lasso");
function steps(text) { return text.trim().split(/\s+/).reduce((all, w, i, ws) => (i & 1 ? all : [...all, [Number(w), ws[i + 1]]]), []); }
const act = { plan: [], scripted: false, soft: 0 };
const upcoming = { ...STAND };
function perform(T, b, e) {
  const plan = act.plan, bar = b / 4;
  let i = 0;
  while (i + 1 < plan.length && plan[i + 1].bar <= bar) i++;
  const g = plan[i], h = plan[i + 1], to = h ? 4 * h.bar : Infinity;
  if (!g) return;
  MOVES[g.move](T, b, e, g, to);
  if (!h || h.move === g.move || to - b > 1) return;
  Object.assign(upcoming, STAND);
  MOVES[h.move](upcoming, b, e, h, plan[i + 2] ? 4 * plan[i + 2].bar : Infinity);
  const far = Math.max(Math.hypot(T.hlx - upcoming.hlx, T.hly - upcoming.hly, T.hlz - upcoming.hlz), Math.hypot(T.hrx - upcoming.hrx, T.hry - upcoming.hry, T.hrz - upcoming.hrz));
  glide(T, upcoming, ease(1 - (to - b) / (0.5 + 0.5 * clamp((far - 0.3) / 0.3))));  // (half a beat, a whole one where a hand goes far)
}
// from pose T on to another (f: 0-1): a foot that goes elsewhere steps there, a hand passes around its shoulder
function glide(T, to, f) {
  if (f <= 0) return;
  const dl = Math.hypot(T.flx - to.flx, T.flz - to.flz), dr = Math.hypot(T.frx - to.frx, T.frz - to.frz), bow = Math.sin(Math.PI * f);
  const l = around(T.hlx, T.hly, T.hlz, to.hlx, to.hly, to.hlz, -1), r = around(T.hrx, T.hry, T.hrz, to.hrx, to.hry, to.hrz, 1);
  for (const k in T) T[k] = k === "yaw" ? T.yaw + bearing(T.yaw, to.yaw) * f : mix(T[k], to[k], f);
  T.fly += 0.6 * bow * Math.min(dl, 0.2); T.fry += 0.6 * bow * Math.min(dr, 0.2);
  T.hlx += bow * l[0]; T.hly += bow * l[1]; T.hlz += bow * l[2]; T.hrx += bow * r[0]; T.hry += bow * r[1]; T.hrz += bow * r[2];
}
// how far a hand going from a to b straight is to bow out on its way, so that it passes its shoulder (side: -1, 1) a
// forearm away at least, else the elbow had no side to bend to
const SHOULDER = 0.2, SIDE = 0.14, HIP = 0.07;  // (SIDE, HIP: half as wide as the shoulders and the hips are)
function around(ax, ay, az, bx, by, bz, side) {
  const sx = SIDE * side, sy = -0.02, vx = bx - ax, vy = by - ay, vz = bz - az, l2 = vx * vx + vy * vy + vz * vz || 1;
  const u = clamp(((sx - ax) * vx + (sy - ay) * vy - az * vz) / l2), px = ax + u * vx - sx, py = ay + u * vy - sy, pz = az + u * vz, near = Math.hypot(px, py, pz);
  if (near >= SHOULDER) return [0, 0, 0];
  const along = 0.6 * side * px + 0.8 * pz, out = (Math.sqrt(along * along + SHOULDER * SHOULDER - near * near) - along) * ease((SHOULDER - near) / 0.08);  // (always forward and to its own side: it never turns about on its way)
  return [0.6 * side * out, 0, 0.8 * out];
}
// the plan for a song: its parts as [second, energy], barOf a second's bar, bars how many there are. own: its bars are
// the original's (feel.js: SCORES), so the original's plan fits as it is
function planned(egg, parts, barOf, bars, own = false) {
  const known = ORIGINALS[egg];
  let shift = own ? 0 : null, most = own ? Infinity : Math.max(3, 0.55 * (parts || []).length), r = 0;
  for (const [t] of parts || []) for (const q of known.parts) {  // (the original: the most parts on its bars, four and over half of them at least. Of two shifts that fit alike the smaller one)
    const k = Math.round(barOf(t) - q), n = parts.filter(([a]) => known.parts.some((x) => Math.abs(barOf(a) - x - k) < 0.6)).length - 0.01 * Math.abs(k);
    if (n > most) { most = n; shift = k; }
  }
  act.scripted = shift !== null;
  if (act.scripted) return known.plan.map(([bar, move]) => ({ bar: bar + shift, move, r: move === "maca" ? r++ : r }));
  const list = parts || [[0, 1]], loudest = Math.max(...list.map((x) => x[1] ?? 1)), plan = [];
  for (let i = 0; i < list.length; i++) {
    const from = Math.round(barOf(list[i][0])), to = i + 1 < list.length ? Math.round(barOf(list[i + 1][0])) : bars, energy = list[i][1] ?? 1;
    if (egg === "gangnam") {
      if (energy < 0.6 * loudest) plan.push({ bar: from, move: "lovely" });
      else for (let at = from; at < to; at += 16) for (const [o, move] of CHORUS) if (at + o < to) plan.push({ bar: at + o, move });
    } else if (energy < Math.min(0.35, 0.5 * loudest)) plan.push({ bar: from, move: "hips", r });
    else {
      let at = from;
      for (; at + 4 <= to; at += 4) plan.push({ bar: at, move: "maca", r: r++ });
      if (at < to) plan.push({ bar: at, move: "hips", r });
    }
  }
  return plan;
}
// a limb of two bones from a to t: where its joint is (it bends towards p; an elbow, down and back as well where p is
// nearly along the arm, so that it never flips from one side to the other)
const bend = (out, ax, ay, az, tx, ty, tz, l1, l2, px, py, pz, elbow = false) => {
  let dx = tx - ax, dy = ty - ay, dz = tz - az;
  const far = Math.hypot(dx, dy, dz) || 1e-6, d = Math.min(far, l1 + l2 - 0.002);
  dx /= far; dy /= far; dz /= far;
  const along = (l1 * l1 - l2 * l2 + d * d) / (2 * d), off = Math.sqrt(Math.max(l1 * l1 - along * along, 0));
  const dot = px * dx + py * dy + pz * dz;
  let qx = px - dot * dx, qy = py - dot * dy, qz = pz - dot * dz;
  const weak = elbow ? 1 - clamp(Math.hypot(qx, qy, qz) / (0.45 * Math.hypot(px, py, pz))) : 0;
  if (weak > 0) { const fd = -dy - 0.3 * dz; qx -= weak * fd * dx; qy += weak * (-1 - fd * dy); qz += weak * (-0.3 - fd * dz); }
  const ql = Math.hypot(qx, qy, qz) || 1;
  out[0] = ax + dx * along + (qx / ql) * off; out[1] = ay + dy * along + (qy / ql) * off; out[2] = az + dz * along + (qz / ql) * off;
  out[3] = ax + dx * d; out[4] = ay + dy * d; out[5] = az + dz * d;
};

function dancers() {
  const one = () => ({ P: { ...STAND }, T: { ...STAND }, C: { ...STAND }, was: [0, 0], hat: 0, facing: 0, move: "", prev: "", blend: 1, soft: 0, stood: [0, 1].map(() => ({ x: NaN, z: 0, dx: 0, dz: 0, step: 1, long: 1, ox: 0, oz: 0 })) });
  const two = [one(), one()], joint = new Float32Array(6), wrist = new Float32Array(3), ripples = [], zs = [];
  const beats = steady(), AHEAD = 0.035, SOFT = 0.018;  // (seconds: a pose is there as its beat sounds, not as the ear has made it out (feel.js: LAG); how softly a dancer follows the pose)
  let paused = 0, waved = 0, waving = 0, listening = 0, second = 0, sinceZ = 0, locked = false, level = 1, leveled = null, shift = 0, said = 0, meant = 0, heldFrom = 0, offs = 0, phase = 0, begun = false;
  // a foot that carries weight stays where it stands, however the body turns or moves on above it: how far it is from
  // where the pose has it now (in the picture's space). In the air it gets there, and where the pose leaves it standing
  // too far off, it takes a small step of its own, down on the beat
  const stands = (d, i, x, z, fy, dt, period) => {
    const f = d.stood[i], other = d.stood[1 - i];
    if (!(Math.hypot(f.x - x, f.z - z) < 0.9)) { Object.assign(f, { x, z, dx: 0, dz: 0, step: 1 }); }  // (new, or somewhere else at once)
    const air = clamp((fy - 0.05) / 0.02), gone = air * Math.exp(-dt / 0.04);
    let ox = mix(f.x - x, 0, air) + gone * f.dx, oz = mix(f.z - z, 0, air) + gone * f.dz, up = 0;
    const far = Math.hypot(ox, oz), due = locked ? phase > 0.45 && phase < 0.6 : true;
    if (f.step >= 1 && fy < 0.05 && other.step >= 1 && d.was[1 - i] < 0.05 && ((far > 0.055 && due) || far > 0.26)) Object.assign(f, { step: 0, long: locked && due ? (1 - phase) * period : 0.24, ox, oz });
    if (f.step < 1) { f.step = Math.min(f.step + dt / f.long, 1); const k = 1 - ease(f.step); ox = f.ox * k; oz = f.oz * k; up = 0.08 * Math.sin(Math.PI * f.step ** 1.5); }
    Object.assign(f, { x: x + ox, z: z + oz, dx: ox, dz: oz });
    return [ox, oz, up];
  };
  const figure = (pen, s, d, X, Z, facing, size, colour, bright) => {
    const P = d.P, view = s.view, c = Math.cos(facing + P.yaw), sn = Math.sin(facing + P.yaw);
    const W = (x, y, z) => { W.x = X + (x * c + z * sn) * size; W.y = (y + P.up) * size; W.z = Z + (-x * sn + z * c) * size; };  // the figure's own space into the picture's
    const at = (x, y, z) => { W(x, y, z); pen.at(W.x, W.y, W.z); }, to = (x, y, z) => { W(x, y, z); pen.to(W.x, W.y, W.z); };
    const tw = Math.cos(P.twist), ts = Math.sin(P.twist);
    let dx = Math.sin(P.tilt), dy = Math.cos(P.tilt) * Math.cos(P.lean), dz = Math.sin(P.lean);
    const dl = Math.hypot(dx, dy, dz);
    dx /= dl; dy /= dl; dz /= dl;
    const cx = P.hx + dx * 0.52, cy = P.hy + dy * 0.52, cz = P.hz + dz * 0.52;  // the chest, where the arms begin
    pen.ink(colour, bright, 3.8);
    at(P.hx, P.hy, P.hz); to(P.hx + dx * 0.26 - 0.35 * P.hx, P.hy + dy * 0.26, P.hz + dz * 0.26 - 0.03); to(cx, cy, cz);  // (the back gives where the hips go)
    const slope = SIDE * Math.sin(P.tilt), drop = 0.35 * (P.fly - P.fry), hipZ = 0.5 * HIP * ts;  // (the shoulders tip with the chest, the hips towards the free leg and against the shoulders)
    for (const side of [-1, 1]) {
      let fx = side < 0 ? P.flx : P.frx, fy = side < 0 ? P.fly : P.fry, fz = side < 0 ? P.flz : P.frz;
      W(fx, 0, fz);
      const [gx, gz, gy] = stands(d, side < 0 ? 0 : 1, W.x, W.z, fy, s.dt, s.now.beat.period);
      fx += (gx * c - gz * sn) / size; fz += (gx * sn + gz * c) / size; fy += gy;
      const heel = clamp(fy - P.up, 0, 0.05), toe = Math.sqrt(0.0153 - (0.03 + heel) ** 2), px = P.hx + side * HIP, py = P.hy + side * clamp(drop, -0.03, 0.03), pz = P.hz + side * hipZ;  // (a heel comes up first, the toes stay)
      bend(joint, px, py, pz, fx, fy + 0.035 - P.up, fz + 0.12 - toe, 0.45, 0.45, side * 0.4, 0, 1);  // (a foot's height counts from the floor, not from a jump's)
      at(P.hx, P.hy, P.hz); to(px, py, pz); to(joint[0], joint[1], joint[2]); to(joint[3], joint[4], joint[5]);
      to(joint[3] + side * 0.03, joint[4] - 0.03 - heel, joint[5] + toe);
      const hx = side < 0 ? P.hlx : P.hrx, hy = side < 0 ? P.hly : P.hry, hz = side < 0 ? P.hlz : P.hrz;
      const ox = cx + side * tw * SIDE, oy = cy - 0.02 - side * slope, oz = cz - side * ts * SIDE;
      const up = P.out, el = side < 0 ? P.ell : P.elr, wide = clamp(el), fore = clamp(-el);  // (out: the elbows up and out, for an M; el: out and back, or forward)
      const ex = mix(mix(mix(0.7, 1, up), 0.85, wide), 0.25, fore), ey = mix(mix(mix(-0.6, 0.5, up), 0.35, wide), -0.4, fore), ez = mix(mix(mix(-0.45, 0, up), -0.4, wide), 0.85, fore);
      bend(joint, ox, oy, oz, cx + hx, cy + hy, cz + hz, 0.29, 0.28, side * ex, ey, ez, true);
      at(cx, cy, cz); to(ox, oy, oz); to(joint[0], joint[1], joint[2]); to(joint[3], joint[4], joint[5]);
      d[side < 0 ? "handL" : "handR"] = [W.x, W.y, W.z];
      if (side < 0) wrist.set(joint.subarray(3, 6));
      const palm = side < 0 ? P.pl : P.pr;
      if (Math.abs(palm) > 0.05) {  // a hand on the forearm's line, bent up where its palm is up, a little down where it is down
        const ux = joint[3] - joint[0], uz = joint[5] - joint[2], fl = Math.hypot(ux, joint[4] - joint[1], uz) || 1, uy = (joint[4] - joint[1]) / fl + (palm > 0 ? 0.6 : -0.2);
        const len = (0.09 * Math.min(Math.abs(palm), 1)) / Math.hypot(ux / fl, uy, uz / fl);
        to(joint[3] + (ux / fl) * len, joint[4] + uy * len, joint[5] + (uz / fl) * len);
      }
    }
    if (P.lasso > 0.05) {  // a lasso spun by the hand at -x (the dancer's right: drawn mirrored), its loop flat, swinging round beyond the hand
      const a = Math.atan2(P.hlz - 0.03, P.hlx + 0.13), r = 0.2, lx = wrist[0] + 0.17 * Math.cos(a), ly = wrist[1] + 0.07, lz = wrist[2] + 0.17 * Math.sin(a);
      pen.ink(s.now.palette.warm, bright * P.lasso, 2.4);
      at(wrist[0], wrist[1], wrist[2]); to(lx - r * Math.cos(a), ly, lz - r * Math.sin(a));
      W(lx, ly, lz);
      loop(pen, W.x, W.y, W.z, c, 0, -sn, sn, 0, c, r * size * P.lasso, 16);
      pen.ink(colour, bright, 3.8);
    }
    if (P.guitar > 0.5) {  // an air guitar is drawn after all: its neck to the left hand, its body where the right one strums
      W(cx + 0.1, cy - 0.3, cz + 0.2);
      const bx = W.x, by = W.y, bz = W.z, [lx, ly, lz] = d.handL, far = Math.hypot(lx - bx, ly - by, lz - bz) || 1, ex = (lx - bx) / far, ey = (ly - by) / far, ez = (lz - bz) / far;
      pen.ink(s.now.palette.warm, bright * (P.guitar - 0.5) * 2, 2.6);
      pen.at(bx + ex * 0.1 * size, by + ey * 0.1 * size, bz + ez * 0.1 * size).to(lx + ex * 0.12 * size, ly + ey * 0.12 * size, lz + ez * 0.12 * size);
      loop(pen, bx, by, bz, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.115 * size, 10);
      loop(pen, bx - ex * 0.15 * size, by - ey * 0.15 * size, bz - ez * 0.15 * size, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.15 * size, 12);
    }
    // the head: a ring that faces the view
    let nx = dx + 0.6 * Math.sin(P.tilt), ny = dy, nz = dz + Math.sin(P.nod);
    const nl = Math.hypot(nx, ny, nz);
    W(cx + (nx / nl) * 0.2, cy + (ny / nl) * 0.2, cz + (nz / nl) * 0.2);
    const hx = W.x, hy = W.y, hz = W.z, r = 0.15 * size;
    loop(pen, hx, hy, hz, view.rx, 0, view.rz, view.ux, view.uy, view.uz, r, 14);
    d.head = [hx, hy, hz];
    if (s.now.eggs.hat) {  // December: a cap with a bobble, its tip swinging after the head
      d.hat = follow(d.hat, clamp(-P.hx * 3 - 1.5 * P.tilt + (X < 0 ? 0.5 : -0.5), -1, 1), s.dt, 0.3);
      const H = (a, b) => { H.x = hx + (view.rx * a + view.ux * b) * r; H.y = hy + view.uy * b * r; H.z = hz + (view.rz * a + view.uz * b) * r; return H; };
      const tipA = d.hat * 1.25, tipB = 1.55 - 0.45 * Math.abs(d.hat);
      pen.ink(s.now.palette.warm, bright * 1.1, 3);
      H(-0.9, 0.62); pen.at(H.x, H.y, H.z);
      H(-0.45 + 0.3 * d.hat, 1.35); pen.to(H.x, H.y, H.z);
      H(tipA, tipB); pen.to(H.x, H.y, H.z);
      H(0.5 + 0.3 * d.hat, 1.15); pen.to(H.x, H.y, H.z);
      H(0.9, 0.62); pen.to(H.x, H.y, H.z);
      pen.ink(s.now.palette.hot, bright * 1.2, 4.4);
      H(-1.05, 0.52); pen.at(H.x, H.y, H.z);
      H(1.05, 0.52); pen.to(H.x, H.y, H.z);
      H(tipA, tipB);
      pen.ink(s.now.palette.hot, bright * 1.2, 2.6);
      loop(pen, H.x, H.y, H.z, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.24 * r, 7);
    }
    // a step that lands rings out over the floor
    const fl = [P.fly, P.fry];
    for (let i = 0; i < 2; i++) {
      if (d.was[i] > 0.06 && fl[i] <= 0.06 && ripples.length < 10) { W(i ? P.frx : P.flx, 0, i ? P.frz : P.flz); ripples.push({ x: W.x, z: W.z, age: 0 }); }
      d.was[i] = fl[i];
    }
  };
  return {
    reset() { begun = false; paused = 0; ripples.length = 0; zs.length = 0; level = 1; leveled = null; },
    poke() { waved = 1.8; },
    draw(pen, s) {
      const { now, dt, heard, clock, view, felt } = s, beat = now.beat, p = now.palette, eggs = now.eggs, { swing, lag } = now.temper;
      paused = clock.paused ? paused + dt : 0;
      waved = Math.max(waved - dt, 0);
      locked = beat.lock > (beat.known ? (locked ? 0.08 : 0.18) : locked ? 0.3 : 0.55);  // (no steady beat: the dancer keeps a slow time of its own. Where the analysis knows the tempo, the ear finds the beat long before it is sure of it)
      const b = beats(beat, locked, 0.6 + 1.6 * felt.loud, dt) + (locked ? (AHEAD + SOFT) / beat.period : 0), strong = now.intensity;
      const e = clamp((0.2 * now.traits.energy + 0.35 * felt.loud + 0.45 * strong + 0.3 * felt.drop) * swing, 0, 1.3);  // (a calm style dances smaller)
      const both = now.pair || eggs.walk ? 1 : 0;
      second = begun ? follow(second, both, dt, 0.8) : both; begun = true;
      const style = now.style === "rave" && (beat.bpm >= 156 || now.traits.hard > 0.5) ? "hard" : now.style, set = SETS[style] || SETS.house;
      const bar = Math.floor((b + 0.8) / 4), phrase = Math.floor(bar / 8);  // (the next bar's move begins before the bar does: its first pose is there on the one)
      // how hard they dance: quietly, as usual or all out, decided as a bar begins (a drop: all out at once). Never all
      // out in a calm style but on a drop, and never only quietly in an intense one
      if (now.dropped && now.drop > 0.5) level = 2;
      else if (bar !== leveled) level = clamp(level === 2 ? (strong < 0.62 ? 1 : 2) : level === 0 ? (strong > 0.42 ? 1 : 0) : strong > 0.8 ? 2 : strong < 0.28 ? 0 : 1, felt.rank > 0 ? 1 : 0, felt.rank < 0 ? 1 : 2);
      leveled = bar;
      const peaks = PEAKS[style] || PEAKS.house, egg = eggs.macarena ? "macarena" : eggs.gallop ? "gangnam" : "";
      let eb = b;
      if (egg && locked) {
        // a song's own dance keeps its clock: beats from the song's first downbeat, as smooth as b (which keeps to the
        // beat's place in the bar, while the bar's first beat may move as the ear decides it)
        // The ear's word that the bar begins on another beat counts once it has kept to it for two bars
        const place = now.barOf(clock.time), into = (((beat.count - beat.inBar) % 4) + 4) % 4, info = now.info, anew = act.song !== now.song || !act.locked;
        if (into !== said) { said = into; heldFrom = b; }
        if (anew || b - heldFrom > 8 || b < heldFrom) meant = said;
        if (anew) { shift = meant; offs = Math.round(place - (b - shift) / 4); act.soft = 1; }
        shift += (((((meant - shift) % 4) + 6) % 4) - 2) * (1 - Math.exp(-dt / 0.6));
        if (Math.abs(place - (b - shift) / 4 - offs) > 0.6) { offs = Math.round(place - (b - shift) / 4); act.soft = 1; }  // (a seek: the dancers glide to the new place)
        eb = b - shift + 4 * offs;
        const at = Math.floor(eb / 4), parts = info && info.parts && info.parts.length ? info.parts : null;
        if (at !== act.bar || act.song !== now.song || act.egg !== egg) act.plan = planned(egg, parts, now.barOf, info ? now.barOf(info.length) + 1 : 400, now.scored);
        Object.assign(act, { bar: at, song: now.song, egg });
      }
      act.locked = !!egg && locked; phase = frac(b);
      act.soft = Math.max(act.soft - dt / 0.5, 0);
      let move = level === 2 ? peaks[pick(now.seed + bar * 3, peaks.length)] : level === 0 ? QUIET[style] || "groove" : set[pick(now.seed + phrase * 7 + now.part * 13, set.length)];
      if (eggs.ymca && ((bar % 4) + 4) % 4 >= 2) move = "ymca";
      if (eggs.rick) move = "rick";
      if (egg) move = egg;
      if (eggs.walk) move = "walk";
      if (eggs.windmill && style === "rock") move = "windmill";
      if (!locked) move = egg === "macarena" ? "hips" : egg ? "swagger" : style === "metal" || style === "rock" ? "rock" : "sway";
      if (now.hush > 0.6 && !egg) move = ["rock", "metal", "sway", "house"].includes(style) && now.hush > 0.8 ? "lighter" : "sway";
      if (eggs.lean && ((bar % 8) + 8) % 8 === 7) move = "lean";  // (every eighth bar, and on a drop)
      if (now.drop > 0.35 && !egg) move = eggs.lean ? "lean" : style === "metal" || style === "robot" ? move : "leap";  // (a song's own dance has its drops in it)
      if (paused > 0.4) move = paused > 26 ? (eggs.nosleep ? "watch" : "sleep") : paused > 7 ? "sit" : "idle";
      const quiet = !clock.paused && (clock.muted || clock.level === 0);
      waving = follow(waving, waved > 0 ? 1 : 0, dt, 0.12); listening = follow(listening, quiet ? 1 : 0, dt, 0.15);
      for (let n = 0; n < 2; n++) {
        const d = two[n], T = d.T, side = n ? -1 : 1, show = n ? second : 1;
        if (show < 0.03) continue;
        const own = egg ? eb : n && ["house", "clap", "rick"].includes(move) ? b + 2 : b;  // (two step towards each other, and apart)
        const pose = (name, into) => { Object.assign(into, STAND); MOVES[name](into, own, e, s.time + n * 1.7); };
        if (move !== d.move) { if (d.blend < 0.95) d.soft = 1; d.prev = d.move; d.move = move; d.blend = 0; }  // (from one move into the next, never at once, softer still where the last change was not over)
        d.soft = Math.max(d.soft - dt / 0.5, 0);
        d.blend = Math.min(d.blend + dt / (locked ? clamp(0.75 * beat.period, 0.3, 0.55) : 0.45 * Math.sqrt(lag)), 1);
        pose(move, T);
        if (d.blend < 1 && d.prev) { pose(d.prev, d.C); glide(d.C, T, ease(d.blend)); Object.assign(T, d.C); }
        if (now.tension > 0.3 && paused < 0.4 && now.drop < 0.35 && !(egg === "macarena" || (egg && act.scripted))) { const much = ease((now.tension - 0.3) / 0.6), C = { ...STAND }; MOVES.crouch(C, b, e, much); for (const k in T) T[k] = mix(T[k], C[k], much); }
        if (waving > 0.01) { T.hrx = mix(T.hrx, 0.34 + 0.12 * Math.sin(s.time * 11), waving); T.hry = mix(T.hry, 0.46, waving); T.hrz = mix(T.hrz, 0.06, waving); }
        if (listening > 0.01) { T.hrx = mix(T.hrx, 0.2, listening); T.hry = mix(T.hry, 0.22, listening); T.hrz = mix(T.hrz, 0.03, listening); T.tilt = mix(T.tilt, -0.15, listening); T.nod *= 1 - listening; }  // (nothing to hear: a hand to the ear)
        // the second one mirrored. A song's own dance both do alike, and mirrored: its moves name the dancer's right
        // hand, the picture's left as the dancer faces the view (a pose's +x is on the picture's right)
        if (egg ? true : side < 0) {
          for (const k of ["hx", "tilt", "twist", ...(egg ? ["yaw"] : [])]) T[k] = -T[k];
          [T.flx, T.frx, T.hlx, T.hrx] = [-T.frx, -T.flx, -T.hrx, -T.hlx];
          [T.fly, T.fry, T.flz, T.frz, T.hly, T.hry, T.hlz, T.hrz, T.ell, T.elr, T.pl, T.pr] = [T.fry, T.fly, T.frz, T.flz, T.hry, T.hly, T.hrz, T.hlz, T.elr, T.ell, T.pr, T.pl];
        }
        const quick = move === "sit" || move === "sleep" || move === "watch" ? 0.22 : (locked && !paused ? SOFT : 0.055 * Math.max(lag, 1)) + 0.2 * Math.max(act.soft, d.soft);
        for (const k in T) d.P[k] = k === "yaw" ? (d.P.yaw + bearing(d.P.yaw, T.yaw) * (1 - Math.exp(-dt / quick))) % TAU : follow(d.P[k], T[k], dt, quick);
        const off = side * 0.74 * second, lit = (0.55 + 0.35 * felt.loud + 0.3 * strong + 0.5 * felt.hit) * show;
        let X = off * Math.cos(view.around), Z = -off * Math.sin(view.around), facing = view.around - side * (egg ? 0.25 : 0.4) * second + 0.15 * Math.sin(s.time * 0.4 + n);  // side by side, towards the view and a little towards each other
        if (eggs.walk) { const a = (b * TAU) / 12 + n * Math.PI; X = Math.sin(a) * 1.15; Z = Math.cos(a) * 1.15; facing = a + Math.PI / 2; }  // (or around the middle, one behind the other, as fast as the feet go)
        figure(pen, s, d, X, Z, facing, 1.35, n ? p.b : p.hot, lit);
        if (move === "lighter" && d.handR) {  // the light in the hand
          const [x, y, z] = d.handR, f = 0.07 + 0.03 * Math.sin(s.time * 23 + n);
          pen.ink(p.warm, 1.3, 2.6).at(x - 0.02, y + 0.03, z).to(x, y + 0.03 + f, z).to(x + 0.02, y + 0.03, z);
        }
        if (move === "sleep" && n === 0) {
          sinceZ += dt;
          if (sinceZ > 2.2) { sinceZ = 0; zs.push({ x: d.head[0], y: d.head[1] + 0.2, z: d.head[2], age: 0 }); }
        }
      }
      for (let i = ripples.length - 1; i >= 0; i--) {
        const r = ripples[i];
        r.age += dt;
        if (r.age > 0.7) { ripples.splice(i, 1); continue; }
        pen.ink(p.b, 0.5 * (1 - r.age / 0.7), 2);
        loop(pen, r.x, 0.03, r.z, 1, 0, 0, 0, 0, 1, 0.06 + 0.6 * r.age, 14);
      }
      for (let i = zs.length - 1; i >= 0; i--) {  // a sleeper's Zs
        const z = zs[i];
        z.age += dt;
        if (z.age > 5) { zs.splice(i, 1); continue; }
        const k = 0.05 + 0.02 * z.age, x = z.x + (0.12 * z.age + 0.05 * Math.sin(z.age * 2)) * view.rx, y = z.y + 0.16 * z.age, zz = z.z + 0.12 * z.age * view.rz;
        pen.ink(p.b, 0.7 * Math.min(z.age, 1) * (1 - z.age / 5), 2);
        pen.at(x - k * view.rx, y + k, zz - k * view.rz).to(x + k * view.rx, y + k, zz + k * view.rz).to(x - k * view.rx, y - k, zz - k * view.rz).to(x + k * view.rx, y - k, zz + k * view.rz);
      }
    },
  };
}

function chains() {
  // nothing in it jumps: the weight follows where the beat wants it through a heavy spring, each beat a swell that
  // comes at once and ebbs before the next (from the beat's clock, else the heard kick), the chains swing with the bar
  let y = 2, v = 0, spin = 0, whirl = 0, lift = 0, shove = 0, body = 0, slam = 0, ripple = 0, airy = 0, glints = 0;
  const hung = [0, 1, 2].map((i) => ({ a: (i * TAU) / 3 + 0.3 })), beats = steady(), hit = smooth();
  // (the loose ones in the order they come with more detail: two across from each other, then between them)
  const loose = [0, 2, 1, 3, 0.5, 2.5].map((i, n) => ({ a: (i * TAU) / 4 + 1.1, r: 2.5 + 0.5 * (n & 1), sway: 0, len: 4.6 + 0.7 * ((n >> 1) & 1) }));
  // a link from a to b: a long six-sided loop, every second one turned a quarter. Its width lies across the link, as
  // near the level way (rx, rz) as it can: it never flips from one side to the other as the link swings
  const link = (pen, ax, ay, az, bx, by, bz, flat, w, rx, rz) => {
    let dx = bx - ax, dy = by - ay, dz = bz - az;
    const len = Math.hypot(dx, dy, dz) || 1e-6, mx = 0.5 * (ax + bx), my = 0.5 * (ay + by), mz = 0.5 * (az + bz);
    dx /= len; dy /= len; dz /= len;
    const along = rx * dx + rz * dz;
    let sx = rx - along * dx, sy = -along * dy, sz = rz - along * dz;
    const sl = Math.hypot(sx, sy, sz) || 1;
    sx /= sl; sy /= sl; sz /= sl;
    if (flat) [sx, sy, sz] = [dy * sz - dz * sy, dz * sx - dx * sz, dx * sy - dy * sx];  // … or across that
    const h = 0.64 * len, k = 0.3 * len;
    pen.at(mx + dx * h, my + dy * h, mz + dz * h);
    pen.to(mx + dx * k + sx * w, my + dy * k + sy * w, mz + dz * k + sz * w).to(mx - dx * k + sx * w, my - dy * k + sy * w, mz - dz * k + sz * w).to(mx - dx * h, my - dy * h, mz - dz * h);
    pen.to(mx - dx * k - sx * w, my - dy * k - sy * w, mz - dz * k - sz * w).to(mx + dx * k - sx * w, my + dy * k - sy * w, mz + dz * k - sz * w).to(mx + dx * h, my + dy * h, mz + dz * h);
  };
  return {
    reset() { y = 2; v = 0; },
    poke() { shove = 1; },
    draw(pen, s) {
      const { heard, now, dt, felt } = s, { mid } = felt, p = now.palette, beat = now.beat, strong = now.intensity, { speed, swing, lag, hits, detail } = now.temper;
      const locked = beat.lock > 0.5, quiet = now.hush > 0.6, pos = beats(beat, locked, 2, dt), up = ease(frac(pos) / (0.06 * felt.quick));  // (a calm style's beat swells in more slowly)
      body = follow(body, heard.low, dt, 0.15 * lag);
      airy = follow(airy, heard.high, dt, 0.12 * lag);
      const swell = locked ? Math.exp(-frac(pos) * 5) * up : 0;  // (up within a few ms of the beat, then ebbing)
      const knock = hit(quiet ? 0 : locked ? swell * (0.3 + 0.7 * body) * hits : felt.hit, dt, 0.03 * felt.quick);
      slam = follow(slam, felt.drop * Math.min(hits, 1.2), dt, 0.05 * felt.quick);
      shove *= Math.exp(-dt / 1.2);
      // the weight: down with each beat, the deeper the stronger the part; a build winches it up, a drop slams it down
      lift = follow(lift, 1.5 * now.tension, dt, 0.4);
      const rest = 2 + lift - (0.3 + 0.4 * strong) * knock - 1.1 * slam * swing + 0.05 * Math.sin(s.time * 1.1) * (1 - strong);
      const stiff = 300 / Math.max(lag, 1), damp = 26 / Math.sqrt(Math.max(lag, 1));  // (a calm style's spring is softer, and as damped)
      for (let n = Math.ceil(dt / 0.008), h = dt / n, i = 0; i < n; i++) { v += (stiff * (rest - y) - damp * v) * h; y += v * h; }  // (a spring that sways once and stops)
      whirl = follow(whirl, (0.15 + 0.7 * mid + 0.5 * strong + 2.6 * slam + 3 * shove) * speed, dt, 0.35 * lag);
      spin += dt * whirl;
      ripple += dt * 6 * speed;
      glints += dt * 3 * speed;
      const wy = y + 0.04 * now.tension * Math.sin(s.time * 6), R = 0.8 * (1 + 0.12 * slam), r = 0.44 * (1 + 0.12 * slam), T = 0.2;
      pen.ink(p.a, 0.45 + 0.5 * body + 0.8 * knock + 1.2 * slam, 3.6 + knock + slam);
      for (const [rad, top] of [[R, T], [R, -T], [r, T], [r, -T]]) {  // a six-sided nut: two rims, above and below
        pen.at(Math.sin(spin) * rad, wy + top, Math.cos(spin) * rad);
        for (let i = 1; i <= 6; i++) pen.to(Math.sin(spin + (i * TAU) / 6) * rad, wy + top, Math.cos(spin + (i * TAU) / 6) * rad);
      }
      for (let i = 0; i < 6; i++) {
        const a = spin + (i * TAU) / 6, x = Math.sin(a), z = Math.cos(a);
        pen.at(x * R, wy + T, z * R).to(x * R, wy - T, z * R);
        pen.at(x * r, wy + T, z * r).to(x * r, wy - T, z * r);
      }
      // three chains hold it: taut while it falls, slack as it comes back up. Each beat's pull runs up them as light
      const slack = clamp(0.25 + v * 0.1 + (y - rest) * 0.8, 0, 0.6), run = locked ? frac(pos) * 1.6 : 1 - knock, ran = (locked ? up : 0) * (0.3 + 0.7 * strong) * Math.min(hits, 1.2);
      for (const c of hung) {
        const top = [Math.sin(c.a) * 1.9, 7.4, Math.cos(c.a) * 1.9], a = spin + c.a, end = [Math.sin(a) * R, wy + T, Math.cos(a) * R], N = 20;
        let px = end[0], py = end[1], pz = end[2];
        for (let i = 1; i <= N; i++) {
          const t = i / N, sag = Math.sin(Math.PI * t) * (slack * 0.5 + 0.05 * knock * Math.sin(t * 7 - ripple));
          const x = mix(end[0], top[0], t) * (1 + sag * 0.6), yy = mix(end[1], top[1], t) - sag * 0.9, z = mix(end[2], top[2], t) * (1 + sag * 0.6);
          const pulse = Math.exp(-(((t - run) * 5) ** 2)) * ran;
          pen.ink(blend(p.b, p.hot, 0.5 * pulse), (0.2 + 0.4 * body + 0.4 * knock + 0.9 * pulse + 0.6 * slam) * (1 - 0.5 * t), 2.2);
          link(pen, px, py, pz, x, yy, z, i & 1, 0.075, Math.cos(c.a), -Math.sin(c.a));
          px = x; py = yy; pz = z;
        }
      }
      // and loose ones hang around it, swinging with the bar (wide where the song is strong, wildly after a drop):
      // the highs run down them as glints. Two in a calm style, six in an intense one
      const wide = (0.12 + 0.45 * strong + 1.1 * slam) * swing, many = 2 + ((detail - 0.7) / 0.3) * 2;
      for (let n = 0; n < loose.length; n++) {
        const c = loose[n], shown = clamp(many - n);
        c.sway = follow(c.sway, wide * Math.sin((TAU * pos) / 4 + n * 1.9) * (n & 1 ? 1 : -1), dt, 0.45 * lag);
        if (shown < 0.01) continue;
        const ax = Math.sin(c.a) * c.r, az = Math.cos(c.a) * c.r, tx = Math.cos(c.a), tz = -Math.sin(c.a), N = 15;
        let px = ax, py = 7.2, pz = az;
        for (let i = 1; i <= N; i++) {
          const t = i / N, off = (c.sway + 0.06 * Math.sin(s.time * 0.8 + n * 2)) * t ** 1.5 * Math.cos(t * 1.4 - 0.2) * 2.2;
          const x = ax + tx * off, yy = 7.2 - c.len * t + 0.12 * Math.abs(off), z = az + tz * off;
          const glint = airy * (0.5 + 0.5 * Math.sin(i * 0.9 - glints + n * 2)) ** 4;
          pen.ink(p.b, (0.14 + 0.25 * body + 0.9 * glint) * (0.4 + 0.6 * t) * shown, 2);
          link(pen, px, py, pz, x, yy, z, i & 1, 0.07, Math.sin(c.a), Math.cos(c.a));
          px = x; py = yy; pz = z;
        }
      }
    },
  };
}

function mandala() {
  const SHARDS = 16, shard = new Float32Array(SHARDS), even = new Float32Array(SHARDS), arms = morph(), blooming = smooth(), glinting = smooth(), note = smooth();
  let turn = 0, bloom = 0, glint = 0;
  return {
    poke() { bloom = 1; },
    draw(pen, s) {
      const { heard, now, dt, view, felt } = s, { low, mid, high, hit } = felt, { levels, struck } = heard, p = now.palette, { speed, swing, lag, hits, detail } = now.temper, Y = 1.75;
      // as many arms as the part asks for, two fewer or more where the style wants less or more detail
      const S = arms.step(clamp([6, 8, 10, 12][pick(now.seed + now.part * 5, 4)] + 2 * felt.rank, 6, 12), s, 0.3 * lag), wedge = TAU / S, half = wedge / 2;  // (12 at most: the strokes it takes are near the pen's limit)
      const fade = pen.fade;
      pen.fade *= arms.fade;
      if (now.dropped) bloom = Math.max(bloom, now.drop);
      bloom *= Math.exp(-dt / 1.4);
      const blown = blooming(bloom, dt, 0.08 * felt.quick, 0.2);
      let hats = 0;
      for (let c = 44; c < 64; c++) hats += struck[c] * levels[c] / 20;
      glint = Math.max(glint * Math.exp(-dt / 0.15), Math.min(hats * 3, 1));
      const glinted = glinting(glint * Math.min(hits, 1.2), dt, 0.04 * felt.quick, 0.08 * lag);
      turn += dt * (0.05 + 0.2 * mid) * (1 + 1.5 * now.tension) * speed;
      for (let i = 0; i < SHARDS; i++) {  // (60 Hz to 8 kHz, each the most of its few columns, calmed)
        let most = 0;
        for (let c = Math.round(6 + i * 3.6); c < Math.round(6 + (i + 1) * 3.6); c++) most = Math.max(most, levels[c]);
        shard[i] = follow(shard[i], most, dt, 0.08 * lag);
      }
      for (let i = 0; i < SHARDS; i++) even[i] = 0.25 * shard[Math.max(i - 1, 0)] + 0.5 * shard[i] + 0.25 * shard[Math.min(i + 1, SHARDS - 1)];
      const spline = (x) => {  // the shards' level at x (0 to SHARDS - 1), a smooth curve through them
        const i = Math.min(Math.floor(x), SHARDS - 2), f = x - i, a = even[Math.max(i - 1, 0)], b = even[i], c = even[i + 1], d = even[Math.min(i + 2, SHARDS - 1)];
        return b + 0.5 * f * (c - a + f * (2 * a - 5 * b + 4 * c - d + f * (3 * (b - c) + d - a)));
      };
      // a disc that faces the view, tipping a little this way and that
      const tipX = 0.25 * Math.sin(s.time * 0.21), tipY = 0.2 * Math.cos(s.time * 0.17);
      const nx = Math.sin(view.around), nz = Math.cos(view.around);  // (towards the view, along the floor)
      const ux = view.rx + nx * tipX, uz = view.rz + nz * tipX, vx = view.ux + nx * tipY, vy = view.uy, vz = view.uz + nz * tipY;
      const g = 0.85 * (1 - 0.35 * now.tension) * (1 + 0.18 * blown * swing + 0.03 * hit) * (0.9 + 0.1 * arms.fade);  // (inside the fountain's first ring)
      const put = (X, V, d) => { put.x = ux * X + vx * V + nx * d; put.y = Y + vy * V; put.z = uz * X + vz * V + nz * d; };
      const line = (i, X, V, d = 0) => { put(X, V, d); if (i) pen.to(put.x, put.y, put.z); else pen.at(put.x, put.y, put.z); };
      const polar = (i, r, a, d = 0) => line(i, Math.cos(a) * r, Math.sin(a) * r, d);
      // a petal: an almond from r0 to r1 along angle a, w its widest half, cupped towards the view
      const petal = (a, r0, r1, w, cup) => {
        const ex = Math.cos(a), ey = Math.sin(a);
        for (const side of [1, -1]) for (let i = 0; i <= 18; i++) {
          const t = i / 18, r = r0 + (r1 - r0) * t, h = side * w * Math.sin(Math.PI * t) ** 0.85;
          line(i, ex * r - ey * h, ey * r + ex * h, cup * Math.sin(Math.PI * t));
        }
      };
      // the core: a star of S points around a ring, struck by each beat
      pen.ink(p.hot, 0.45 + 0.7 * low + 0.6 * hit, 2.6);
      for (let i = 0; i <= 2 * S; i++) polar(i, (i & 1 ? 0.07 : 0.15 + 0.04 * hit) * g, turn + (i * half), 0);
      loop(pen, 0, Y, 0, ux, 0, uz, vx, vy, vz, (0.05 + 0.03 * low * swing) * g, 16);
      // two rows of petals: the back row wide and faint, the front row between them, breathing with the lows. And a
      // third, inner one where the style wants the detail
      const back = (0.95 + (0.12 * mid + 0.15 * blown) * swing) * g, front = (0.62 + (0.2 * low + 0.12 * blown) * swing) * g, inner = clamp((detail - 0.75) / 0.2);
      for (let k = 0; k < S; k++) {
        const a = turn + k * wedge;
        pen.ink(blend(p.b, p.a, 0.3), 0.22 + 0.4 * mid, 2.2);
        petal(a + half, 0.22 * g, back, 0.8 * Math.tan(half) * back * 0.5, -0.08 * low * swing);
        pen.ink(blend(p.a, p.hot, 0.2 + 0.3 * hit), 0.35 + 0.7 * low + 0.35 * hit, 2.8);
        petal(a, 0.16 * g, front, 0.85 * Math.tan(half) * front * 0.5, 0.16 * low * swing);
        if (inner < 0.01) continue;
        pen.ink(p.a, (0.18 + 0.35 * low) * inner, 1.6);
        petal(a, 0.24 * g, front * 0.8, 0.5 * Math.tan(half) * front * 0.4, 0.12 * low * swing);
      }
      // the lace: two scalloped rings, one's arches between the other's, rippling with the mids
      const R = 1.08 * g, ripple = (0.05 + 0.07 * mid * swing) * g;
      for (const shift of [0, Math.PI]) {
        pen.ink(blend(p.b, p.a, shift ? 0.6 : 0), 0.2 + 0.45 * mid, 2.2);
        for (let i = 0; i <= 8 * S; i++) { const a = turn + (i / (8 * S)) * TAU; polar(i, R + ripple * Math.cos(S * (a - turn) + shift), a); }
      }
      // a star web across the lace's points, every point joined to the ones a few arms on: faint glass behind it all
      // (not in a calm style)
      const hop = Math.max(2, Math.floor(S / 2) - 1), web = clamp((detail - 0.8) / 0.2);
      pen.ink(blend(p.a, p.b, 0.5), (0.1 + 0.18 * mid + 0.15 * hit) * web, 1.4);
      if (web > 0.01) for (let k = 0; k < S; k++) { polar(0, R, turn + k * wedge); polar(1, R, turn + (k + hop) * wedge); }
      // the shards: the spectrum on every arm (low notes inside, high ones outside), mirrored as in a kaleidoscope.
      // The melody is an arc across each arm in its own colour, all of them a ring that is wider the higher the note:
      // it glides to each new note, and fades in and out
      const r0 = 1.2 * g, r1 = 1.78 * g, STEPS = 3 * (SHARDS - 1), width = (x, by) => half * (0.06 + by * spline(x) * Math.min(swing, 1.15));
      for (let k = 0; k < S; k++) for (const side of [1, -1]) {
        const axis = turn + k * wedge;
        pen.ink(blend(p.a, p.b, 0.5), 0.22 + 0.35 * high + 0.25 * mid, 2.2);
        for (let i = 0; i <= STEPS; i++) { const x = (i / STEPS) * (SHARDS - 1); polar(i, r0 + ((r1 - r0) * i) / STEPS, axis + side * width(x, 0.8)); }
        pen.ink(p.b, 0.12 + 0.2 * high, 1.4);
        for (let i = 0; i <= STEPS; i++) { const x = (i / STEPS) * (SHARDS - 1); polar(i, r0 + ((r1 - r0) * i) / STEPS, axis + side * width(x, 0.4)); }
      }
      const at = note(clamp((heard.leadAt - 26) / 34), dt, 0.07 * felt.quick);
      if (felt.lead > 0.03) {
        const r = r0 + (r1 - r0) * at, off = width(at * (SHARDS - 1), 0.8) + 0.08 * half;
        pen.ink(p.lead, (0.5 + 1.3 * felt.lead) * clamp((felt.lead - 0.03) / 0.1), 3);
        for (let k = 0; k < S; k++) { const axis = turn + k * wedge; for (let j = 0; j <= 8; j++) polar(j, r, axis - off + (2 * off * j) / 8); }
      }
      // the rim: a ring with a drop hanging out between each two arms, glittering with the hi-hats
      const rim = 1.9 * g, drop = (0.16 + (0.08 * high + 0.1 * glinted) * swing) * g;
      pen.ink(p.b, 0.2 + 0.3 * high, 1.8);
      for (let i = 0; i <= 12 * S; i++) polar(i, rim, turn + (i / (12 * S)) * TAU);
      pen.ink(blend(p.b, p.hot, 0.6 * glinted), 0.25 + 0.5 * high + 0.8 * glinted, 2.2);
      for (let k = 0; k < S; k++) petal(turn + k * wedge + half, rim, rim + drop, 0.055 * g, 0);
      pen.fade = fade;
    },
  };
}

function deep() {
  const ruffle = new Float32Array(256);
  let phase = 0, drift = 0, swim = 0, squeeze = 0, glints = [];
  return {
    reset() { glints = []; },
    poke() { squeeze = 1; },
    draw(pen, s) {
      const { heard, now, dt, felt } = s, { low, bands } = felt, p = now.palette, beat = now.beat, { speed, swing, lag, hits, detail } = now.temper;
      // a pulse every two beats where there is a slow one, else every few seconds (twice as long in a calm style)
      const period = (beat.lock > 0.5 ? beat.period * (beat.bpm > 100 ? 4 : 2) : 3.4) * (speed < 0.75 ? 2 : 1);
      phase = frac(phase + dt / period);
      squeeze *= Math.exp(-dt / 0.5);
      const c = clamp(((phase < 0.22 ? ease(phase / 0.22) : 1 - ease((phase - 0.22) / 0.78)) * (0.45 + 0.55 * low) + squeeze) * Math.min(swing, 1.2));
      drift += dt * 0.22 * speed;
      swim += dt * speed;
      for (let i = 0; i < 256; i++) ruffle[i] = follow(ruffle[i], heard.wave[2 * i] || 0, dt, 0.04 * lag);  // (the wave, calmed: no hiss on the rim)
      const X = 0.35 * Math.sin(drift), Z = 0.35 * Math.cos(drift * 0.8), Y = 2.25 + 0.22 * Math.sin(drift * 1.3) + 0.12 * c;
      const Rb = 1.05 * (1 - 0.24 * c), H = 0.72 + 0.18 * c, M = 28;
      const rim = (a) => Rb * (1 + 0.07 * swing * ruffle[Math.floor((a / TAU) * 255) & 255]);
      for (let m = 0; m < M; m++) {  // the bell's ribs, from its top to its rim: half of them in a calm style, faint ones between in an intense one
        const shown = m & 1 ? clamp((detail - 1) / 0.25) * 0.6 : m & 2 ? clamp((detail - 0.7) / 0.2) : 1;
        if (shown < 0.01) continue;
        const a = (m / M) * TAU, sn = Math.sin(a), cs = Math.cos(a);
        pen.ink(p.b, (0.4 + 0.6 * low + 0.3 * c) * shown, 2.6);
        pen.at(X, Y + H, Z);
        for (let j = 1; j <= 6; j++) { const u = j / 6, r = rim(a) * Math.sin((u * Math.PI) / 2) ** 0.8; pen.to(X + sn * r, Y + H * (1 - u * u), Z + cs * r); }
      }
      pen.ink(p.b, 0.4 + 0.6 * low + 0.3 * c, 2.6);
      for (const u of [0.62, 1]) {  // and two rings around it: the lower one is the rim, which the wave ruffles
        const y = Y + H * (1 - u * u);
        for (let i = 0; i <= 36; i++) {
          const a = (i / 36) * TAU, r = rim(a) * Math.sin((u * Math.PI) / 2) ** 0.8;
          if (i) pen.to(X + Math.sin(a) * r, y, Z + Math.cos(a) * r); else pen.at(X + Math.sin(a) * r, y, Z + Math.cos(a) * r);
        }
      }
      if (heard.sparked && glints.length < 6) glints.push({ t: Math.floor(Math.random() * 8), at: 0 });
      for (let t = 0; t < 8; t++) {  // eight tentacles, one per band: each as bright and as lively as its band is loud
        const a = ((t + 0.5) / 8) * TAU, level = bands[t], sn = Math.sin(a), cs = Math.cos(a);
        let x = X + sn * Rb, y = Y, z = Z + cs * Rb;
        pen.at(x, y, z);
        for (let j = 1; j <= 11; j++) {
          const sway = Math.sin(swim * 1.3 - j * 0.55 + t) * 0.045 * j ** 0.9 * (1 + 2 * level * swing), inwards = 1 - 0.035 * j - 0.02 * c * j;
          x = X + sn * Rb * inwards + cs * sway; y = Y - 0.185 * j * (1 - 0.12 * c); z = Z + cs * Rb * inwards - sn * sway;
          const glint = glints.reduce((sum, g) => sum + (g.t === t ? Math.exp(-((j - g.at) ** 2)) : 0), 0) * Math.min(hits, 1.2);
          pen.ink(blend(p.a, p.hot, clamp(glint)), (0.3 + 1.1 * level) * (1 - j / 15) + 1.2 * glint, 2.2);
          pen.to(x, y, z);
        }
      }
      for (const g of glints) g.at += dt * 9 * Math.sqrt(speed);  // (a glint runs down its tentacle)
      glints = glints.filter((g) => g.at < 12);
      pen.ink(p.a, 0.35 + 0.5 * low, 2.2);
      for (let t = 0; t < 4; t++) {  // the frilled arms under the bell
        const a = (t / 4) * TAU + 0.4;
        pen.at(X + Math.sin(a) * 0.1, Y + 0.1, Z + Math.cos(a) * 0.1);
        for (let j = 1; j <= 7; j++) { const w = 0.1 + 0.05 * Math.sin(swim * 2 - j * 0.9 + t * 2); pen.to(X + Math.sin(a + j * 0.5) * w, Y + 0.1 - 0.15 * j, Z + Math.cos(a + j * 0.5) * w); }
      }
    },
  };
}

// the flower (sung pop, soul, reggae, folk): it opens with the song. Its petals breathe with the beat, the voice
// lights the inner ones, a strong part opens it wide, a drop flings it open and scatters pollen. A hush closes it
function flower() {
  const beats = steady(), bursting = smooth(), petals = morph();
  let open = 0.3, turn = 0, burst = 0, sway = 0, grow = 0, pollen = [], since = 0;
  const spine = (out, tilt, curl, u) => {  // a petal's middle at u (0-1) of its length: (out, up), bending outwards as it goes
    const a = tilt + curl * u;
    if (Math.abs(curl) < 1e-3) { out[0] = Math.sin(tilt) * u; out[1] = Math.cos(tilt) * u; return; }
    out[0] = (Math.cos(tilt) - Math.cos(a)) / curl; out[1] = (Math.sin(a) - Math.sin(tilt)) / curl;
  };
  const at = [0, 0];
  return {
    reset() { pollen = []; open = 0.3; },
    poke() { burst = 1; },
    draw(pen, s) {
      const { heard, now, dt, view, felt } = s, { low, mid, bands } = felt, p = now.palette, beat = now.beat, strong = now.intensity, { speed, swing, lag, detail } = now.temper;
      const n = petals.step(clamp(5 + pick(now.seed, 4) + felt.rank, 4, 9), s, 0.3 * lag);  // (one fewer in a calm style, one more in an intense one)
      const fade = pen.fade;
      pen.fade *= petals.fade;
      const wants = clamp(0.2 + 0.6 * strong + 0.15 * mid - 0.4 * now.hush - 0.3 * now.tension);
      open = follow(open, wants, dt, (wants > open ? 0.45 : 1.6) * lag);
      if (now.dropped) burst = Math.max(burst, now.drop);  // (as big as the drop)
      burst *= Math.exp(-dt / 1.4);
      const burst2 = bursting(burst, dt, 0.08 * felt.quick, 0.2), breath = on(beats(beat, beat.lock > 0.45, 0.22, dt));
      turn += dt * (0.06 + 0.2 * strong + 0.8 * burst2) * speed;
      sway += dt * 0.5 * speed;
      grow += dt * speed;
      // the stem, swaying a little, and two leaves
      const hx = 0.15 * Math.sin(sway), hz = 0.1 * Math.sin(sway * 0.7 + 1), Y = 1.5 + 0.06 * breath * swing;
      pen.ink(p.b, 0.25 + 0.2 * low, 2.4).at(0, 0, 0);
      for (let j = 1; j <= 8; j++) { const u = j / 8; pen.to(hx * u * u + 0.05 * Math.sin(u * 3), Y * u, hz * u * u); }
      for (const side of [-1, 1]) {
        const ly = 0.45 + 0.15 * (side + 1), a = side * 1.2 + 0.3;
        pen.at(0.05 * Math.sin(ly * 2.5), ly, 0);
        for (let j = 1; j <= 6; j++) { const u = j / 6, r = 0.6 * u, lift = 0.32 * Math.sin(u * Math.PI * 0.8) + 0.04 * Math.sin(grow + side); pen.to(Math.sin(a) * r, ly + lift, Math.cos(a) * r); }
      }
      // two rings of petals: the outer in the second colour, the inner in the first, lit by the voice
      for (const layer of [1, 0]) {
        const L = layer ? 1.5 : 1.05, W = layer ? 0.52 : 0.38, flare = clamp(open + 0.5 * burst2);
        const tilt = mix(0.12, layer ? 1.15 : 0.7, flare) + 0.05 * breath * (0.3 + now.lively) * swing, curl = mix(0.1, layer ? 1.1 : 0.6, flare);
        for (let k = 0; k < n; k++) {
          const a = turn * (layer ? 1 : -0.7) + ((k + 0.5 * (1 - layer)) * TAU) / n, level = bands[(k + 3 * layer) % 8];
          const ox = Math.sin(a), oz = Math.cos(a), cx = Math.cos(a), cz = -Math.sin(a), size = L * (1 + (0.08 * level + 0.15 * burst2) * swing);
          pen.ink(blend(layer ? p.b : p.a, p.hot, layer ? 0.2 * burst2 : 0.3 * mid + 0.2 * burst2), 0.28 + 0.7 * level + (layer ? 0.2 : 0.7) * mid + 0.5 * burst2, layer ? 2.6 : 2.3);
          for (let j = 0; j <= 24; j++) {  // up one side to the tip, back down the other
            const u = j <= 12 ? j / 12 : 2 - j / 12, side = j <= 12 ? -1 : 1, w = W * Math.sin(Math.PI * u) ** 0.75 * (1 - 0.25 * u);
            spine(at, tilt, curl, u);
            const x = hx + (ox * at[0] * size) + cx * side * w, y = Y + at[1] * size, z = hz + (oz * at[0] * size) + cz * side * w;
            if (j) pen.to(x, y, z); else pen.at(x, y, z);
          }
        }
      }
      // the heart: stamens that the highs light
      for (let k = 0; k < 5; k++) {
        const a = turn * 0.5 + (k * TAU) / 5, r = 0.14 + 0.09 * open, h = 0.32 + 0.16 * open;
        const x = hx + Math.sin(a) * r, y = Y + h, z = hz + Math.cos(a) * r;
        pen.ink(p.hot, 0.3 + 1.1 * felt.high + 0.5 * burst2, 1.8).at(hx, Y + 0.02, hz).to(x, y, z);
        loop(pen, x, y, z, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.035, 6);
      }
      // pollen: a few on each strong beat, a cloud on a drop, drifting up and away (less of it in a calm style, more in an intense one)
      since += dt;
      const many = Math.round((now.dropped ? 4 + 12 * now.drop : beat.hit && strong > 0.55 && since > 0.25 ? 1 + 2 * strong : 0) * detail), drift = Math.sqrt(speed);
      for (let i = 0; i < many && pollen.length < 40; i++) { since = 0; pollen.push({ a: Math.random() * TAU, r: 0.1, y: Y + 0.3, out: 0.3 + Math.random() * (0.6 + 1.6 * burst), up: 0.25 + 0.5 * Math.random(), age: 0 }); }
      for (let i = pollen.length - 1; i >= 0; i--) {
        const g = pollen[i];
        g.age += dt;
        if (g.age > 4) { pollen.splice(i, 1); continue; }
        g.a += dt * 0.3 * drift; g.r += dt * g.out * Math.exp(-g.age * 0.8) * drift; g.y += dt * g.up * drift;
        pen.ink(blend(p.a, p.hot, 0.5), 0.9 * Math.sin(Math.PI * g.age / 4), 1.8);
        loop(pen, hx + Math.sin(g.a) * g.r, g.y, hz + Math.cos(g.a) * g.r, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.03, 6);
      }
      pen.fade = fade;
    },
  };
}

// the orbits (trance, rave): a core and its moons on tilted orbits. The inner moons go round once a bar, the outer
// ones in two or four, each with a comet's tail that grows with the song's strength. A build draws them in and
// hurries them on, a drop flings them out wide
function orbits() {
  const rings = [[0.6, 0.35, 0.2, 1, 1], [0.86, -0.55, 1.4, 1, -1], [1.14, 0.75, 2.6, 2, 1], [1.44, -0.25, 3.9, 2, -1], [1.72, 0.5, 5.1, 4, 1]];  // radius, tilt, node, bars a lap, way round (inside the fountain's first ring)
  const beats = steady(), flaring = smooth(), behind = new Float32Array(rings.length);
  let ahead = 0, spread = 1, flare = 0, drift = 0, core = 0, slow = 1;
  return {
    poke() { flare = 1; },
    draw(pen, s) {
      const { now, dt, view, felt } = s, { low, bands, hit } = felt, p = now.palette, beat = now.beat, strong = now.intensity, { speed, swing, lag, detail } = now.temper, Y = 2.2;
      if (now.dropped) flare = Math.max(flare, now.drop);
      flare *= Math.exp(-dt / 1.6);
      const flared = flaring(flare, dt, 0.08 * felt.quick, 0.2), bars = beats(beat, beat.lock > 0.45, 0.12 * beat.bar, dt) / beat.bar;
      ahead += dt * (2.5 * now.tension + 1.2 * flared) * speed;  // (a build hurries them on, past the beat)
      spread = follow(spread, (1 - 0.35 * now.tension) * (1 + (0.15 * flared + 0.1 * (strong - 0.5)) * swing), dt, 0.3 * lag);
      drift += dt * (0.03 + 0.05 * strong) * speed;
      // a lap a bar or more, twice as long in a calm style: a change of pace sets the moons on from where they are,
      // and they find their place in the bar again over a few seconds
      const laps = speed < 0.75 ? 2 : 1;
      for (let i = 0; i < rings.length; i++) { if (laps !== slow) behind[i] = bearing(0, behind[i] + TAU * bars * (1 / (rings[i][3] * slow) - 1 / (rings[i][3] * laps))); behind[i] *= Math.exp(-dt / 3); }
      slow = laps;
      // three orbits in a calm style, all five in a livelier one, and a second moon on each in an intense one
      const tail = (0.5 + 1.9 * strong + 1.2 * flared) * Math.min(swing, 1.2), many = 3 + ((detail - 0.7) / 0.3) * 2, twin = clamp((detail - 1) / 0.25);
      for (let i = 0; i < rings.length; i++) {
        const shown = clamp(many - i);
        if (shown < 0.01) continue;
        const [r, tilt, node0, per, way] = rings[i], R = r * spread, node = node0 + drift * (i & 1 ? -1 : 1), level = bands[(2 * i + 1) % 8];
        const ex = Math.cos(node), ez = -Math.sin(node), fx = Math.sin(node) * Math.cos(tilt), fy = Math.sin(tilt), fz = Math.cos(node) * Math.cos(tilt);
        const P = (a) => { P.x = R * (Math.cos(a) * ex + Math.sin(a) * fx); P.y = Y + R * Math.sin(a) * fy; P.z = R * (Math.cos(a) * ez + Math.sin(a) * fz); return P; };
        pen.ink(blend(p.a, p.b, i / 4), (0.1 + 0.25 * level + 0.15 * strong) * shown, 1.8);
        P(0); pen.at(P.x, P.y, P.z);
        for (let j = 1; j <= 56; j++) { P((j / 56) * TAU); pen.to(P.x, P.y, P.z); }
        // the moon and its tail
        for (const [half, lit] of [[0, shown], [Math.PI, shown * twin]]) {
          if (lit < 0.01) continue;
          const a = way * (TAU * (bars / (per * laps) + i * 0.37) + ahead / (1 + 0.4 * i) + behind[i]) + half;
          P(a); pen.at(P.x, P.y, P.z);
          for (let j = 1; j <= 18; j++) {
            const f = j / 18;
            pen.ink(blend(i & 1 ? p.b : p.a, p.hot, 0.6 * (1 - f)), (0.9 + 0.8 * level + flared) * (1 - f) ** 1.6 * lit, 2.6 - 1.2 * f);
            P(a - way * f * tail); pen.to(P.x, P.y, P.z);
          }
          P(a);
          pen.ink(p.hot, (0.8 + 0.8 * level + 0.6 * flared) * lit, 2.4);
          loop(pen, P.x, P.y, P.z, view.rx, 0, view.rz, view.ux, view.uy, view.uz, 0.04 + (0.04 * level + 0.03 * flared) * swing, 8);
        }
      }
      // the core: three rings in a ball, turning, swelling with the lows and each beat
      core += dt * (0.3 + 0.8 * strong + 2 * flared) * speed;
      const size = (0.22 + 0.05 * low * swing + 0.04 * hit) * (1 - 0.2 * now.tension) * (1 + 0.3 * flared * swing);
      for (let k = 0; k < 3; k++) {
        const a = core + (k * Math.PI) / 3, ux = Math.cos(a), uz = -Math.sin(a);
        pen.ink(blend(p.a, p.hot, 0.3 * hit + 0.4 * flared), 0.35 + 0.8 * low + 0.6 * hit + flared, 2.6);
        loop(pen, 0, Y, 0, ux, 0, uz, Math.sin(a) * Math.sin(0.6 * k), Math.cos(0.6 * k), Math.cos(a) * Math.sin(0.6 * k), size, 28);
      }
    },
  };
}

// the speaker (drum and bass, dubstep, trap): a cabinet facing the view, a woofer and a tweeter. The cone pushes out
// with the lows and thumps with each kick through a heavy spring, the mids ruffle its edge, each strong kick sends a
// wave of pressure out around it. A drop blows it wide
function speaker() {
  const beats = steady(), knocking = smooth(), flaring = smooth();
  let cone = 0, vel = 0, flare = 0, airy = 0, waves = [], since = 0, tipped = 0, ruffled = 0;
  return {
    reset() { waves = []; },
    poke() { flare = 1; },
    draw(pen, s) {
      const { heard, now, dt, view, felt } = s, { low, bands } = felt, p = now.palette, beat = now.beat, strong = now.intensity, { speed, swing, lag, hits, detail } = now.temper;
      const locked = beat.lock > 0.5, pos = beats(beat, locked, 2, dt), swell = locked ? Math.exp(-frac(pos) * 6) * ease(frac(pos) / (0.05 * felt.quick)) * heard.low * hits : 0;
      const knock = knocking(locked ? swell : felt.hit, dt, 0.025 * felt.quick, 0.03 * lag);
      if (now.dropped) { const d = now.drop * Math.min(hits, 1.2); flare = Math.max(flare, now.drop); waves.push({ age: 0, power: 1.6 * d }, { age: -0.12, power: 1.2 * d }, { age: -0.24, power: 0.9 * d }); }
      flare *= Math.exp(-dt / 1.3);
      const flared = flaring(flare, dt, 0.06 * felt.quick, 0.2);
      airy = follow(airy, heard.high, dt, 0.08 * lag);
      const push = (0.05 + 0.3 * low + 0.5 * flared) * swing + (0.35 + 0.3 * strong) * knock, soft = Math.max(lag, 1), stiff = 900 / soft ** 2, damp = 42 / soft;  // (a calm style's cone is slower, as damped)
      for (let n = Math.ceil(dt / 0.008), h = dt / n, i = 0; i < n; i++) { vel += (stiff * (push - cone) - damp * vel) * h; cone += vel * h; }
      since += dt;
      if (s.beat && strong > 0.35 && since > 0.2 / detail && waves.length < 8) { since = 0; waves.push({ age: 0, power: (0.5 + 0.7 * strong) * hits }); }
      tipped += dt * 0.23 * speed;
      ruffled += dt * 2 * speed;
      // facing the view, tipped a little so that the cone's depth shows
      const tip = 0.22 * Math.sin(tipped), nx = Math.sin(view.around), nz = Math.cos(view.around);
      const ux = view.rx + nx * tip, uz = view.rz + nz * tip, vx = view.ux, vy = view.uy, vz = view.uz;
      const X = (a, b, d, Y) => { X.x = ux * a + vx * b + nx * d; X.y = Y + vy * b; X.z = uz * a + vz * b + nz * d; return X; };
      const ring = (Y, r, d, k, wob = null) => {
        for (let i = 0; i <= k; i++) {
          const a = (i / k) * TAU, rr = r * (1 + (wob ? wob(a) : 0));
          X(Math.cos(a) * rr, Math.sin(a) * rr, d, Y);
          if (i) pen.to(X.x, X.y, X.z); else pen.at(X.x, X.y, X.z);
        }
      };
      const Y = 2.15, W = 1.2 * (1 + 0.08 * flared), H = 1.6 * (1 + 0.08 * flared), woofer = Y - 0.3, tweeter = Y + 0.98;
      // the cabinet: a rounded box
      pen.ink(p.b, 0.25 + 0.3 * strong + 0.4 * flared, 2.6);
      for (let i = 0; i <= 64; i++) {
        const a = (i / 64) * TAU, c = Math.cos(a), sn = Math.sin(a);
        X(Math.sign(c) * Math.abs(c) ** 0.3 * W, Math.sign(sn) * Math.abs(sn) ** 0.3 * H, -0.05, Y + 0.18);
        if (i) pen.to(X.x, X.y, X.z); else pen.at(X.x, X.y, X.z);
      }
      // the woofer: its edge, ruffled by the mids, and the cone in rings, the middle pushed out furthest (two rings in
      // a calm style, five in an intense one)
      pen.ink(blend(p.a, p.b, 0.5), 0.35 + 0.5 * low + 0.3 * knock, 2.8);
      ring(woofer, 1.0, 0, 72, (a) => 0.035 * swing * bands[2 + (Math.floor(((a / TAU) * 12)) % 4)] * Math.sin(a * 6 + ruffled));
      const fewer = clamp((detail - 0.7) / 0.2), more = clamp((detail - 1) / 0.25);
      for (const [r, f, shown] of [[0.84, 0.25, 1], [0.74, 0.4, more], [0.64, 0.55, fewer], [0.54, 0.68, more], [0.44, 0.8, 1]]) {
        if (shown < 0.01) continue;
        pen.ink(blend(p.a, p.hot, 0.4 * knock + 0.3 * flared), (0.25 + 0.6 * low + 0.7 * knock * f + 0.5 * flared) * shown, 2.4);
        ring(woofer, r * (1 + 0.12 * cone * f), cone * f, 48);
      }
      pen.ink(p.hot, 0.4 + 0.8 * low + knock + flared, 2.6);
      ring(woofer, 0.22 * (1 + 0.2 * cone), cone, 20);
      for (let k = 0; k < 16; k++) {  // the cone's ribs, and as many between them in an intense style
        const a = (k / 16) * TAU + 0.2, c = Math.cos(a), sn = Math.sin(a), shown = k & 1 ? 0.6 * more : 1;
        if (shown < 0.01) continue;
        pen.ink(p.a, (0.15 + 0.35 * low + 0.4 * knock) * shown, 1.8);
        X(c * 0.22, sn * 0.22, cone, woofer); pen.at(X.x, X.y, X.z);
        X(c * 0.92, sn * 0.92, 0.1 * cone, woofer); pen.to(X.x, X.y, X.z);
      }
      // the tweeter, lit by the highs
      pen.ink(p.b, 0.3 + 1.2 * airy, 2.2);
      ring(tweeter, 0.26, 0, 28);
      pen.ink(p.hot, 0.3 + 1.4 * airy, 2.2);
      ring(tweeter, 0.1 * (1 + 0.4 * airy), 0.04 * airy, 14);
      // the waves of pressure, around the woofer
      for (let i = waves.length - 1; i >= 0; i--) {
        const w = waves[i];
        w.age += dt;
        if (w.age > 1) { waves.splice(i, 1); continue; }
        if (w.age < 0) continue;
        pen.ink(blend(p.b, p.hot, 0.3), w.power * (1 - w.age) ** 2 * ease(w.age / (0.05 * felt.quick)), 2.6 - 1.2 * w.age);  // (it rings out from nothing)
        ring(woofer, 1.15 + 4.5 * (1 - (1 - w.age) ** 2), 0, 72);
      }
    },
  };
}

const EDGES = [[0, 1], [1, 3], [3, 2], [2, 0], [4, 5], [5, 7], [7, 6], [6, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
function cubes() {
  const turn = [0.4, 0, 0.2], inner = [0, 0.7, 0], spot = new Float32Array(24);
  let orbit = 0, pop = 0, own = 0;
  const box = (pen, x, y, z, rx, ry, rz, size) => {  // a cube: turned (y, then x, then z), sized, put there
    const cx = Math.cos(rx), sx = Math.sin(rx), cy = Math.cos(ry), sy = Math.sin(ry), cz = Math.cos(rz), sz = Math.sin(rz);
    for (let i = 0; i < 8; i++) {
      const px = (i & 1 ? 1 : -1) * size, py = (i & 2 ? 1 : -1) * size, pz = (i & 4 ? 1 : -1) * size;
      spot[3 * i] = x + px * (cy * cz + sy * sx * sz) + py * (-cy * sz + sy * sx * cz) + pz * sy * cx;
      spot[3 * i + 1] = y + px * cx * sz + py * cx * cz - pz * sx;
      spot[3 * i + 2] = z + px * (-sy * cz + cy * sx * sz) + py * (sy * sz + cy * sx * cz) + pz * cy * cx;
    }
    for (const [a, b] of EDGES) pen.line(spot[3 * a], spot[3 * a + 1], spot[3 * a + 2], spot[3 * b], spot[3 * b + 1], spot[3 * b + 2]);
  };
  return {
    poke() { pop = 1; },
    draw(pen, s, small) {  // (small: only the eight around, as guests of another piece)
      const { dt, felt } = s, { low, mid, high, bands, hit } = felt, p = s.now.palette, { speed, swing } = s.now.temper, Y = 1.75;
      pop *= Math.exp(-dt / 0.4);
      const spin = (0.16 + 1.5 * mid) * dt * speed, whirl = (0.3 + 2.8 * high) * dt * speed;
      turn[0] += spin * 0.7; turn[1] += spin + 0.4 * low * dt * speed; turn[2] += spin * 0.3;
      inner[0] -= whirl * 0.8; inner[1] -= whirl * 1.1; inner[2] -= whirl * 0.5;
      orbit += dt * (0.08 + 0.22 * felt.loud) * speed;
      own += dt * speed;
      if (!small) {
        pen.ink(blend(p.a, p.b, 0.8), 0.3 + 0.7 * low + 0.6 * hit, 3.4 + 1.2 * hit);
        box(pen, 0, Y, 0, turn[0], turn[1], turn[2], 0.5 * (1 + 0.34 * low * swing + 0.2 * hit + 0.4 * pop));
        pen.ink(p.a, 0.25 + 1.4 * high, 2.8);
        box(pen, 0, Y, 0, inner[0], inner[1], inner[2], 0.23 * (1 + (0.5 * high + 0.12 * low) * swing));
      }
      for (let b = 0; b < 8; b++) {
        const a = orbit + (b * Math.PI) / 4, level = bands[b] * swing;
        pen.ink(blend(p.a, p.b, b / 7), 0.16 + 1.2 * bands[b], 2.6);
        box(pen, Math.sin(a) * 3.1, Y + Math.cos(a) * 0.4 + 0.35 * level, Math.cos(a) * 3.1, own * (0.3 + 0.05 * b) + 2 * level, a + own * 0.2, b, 0.055 + 0.15 * level);
      }
    },
  };
}

// lasers over a rave, as a rig of scanners plays them: a pattern a phrase of eight bars, and the next fades in while
// the beams glide over. A fan that opens and closes, a turning cone whose halves fire in turn, mirrored sweeps from
// both sides that cross in the middle, a chase along a fan, a slow scan of the sky while a drop builds, and stabs on
// the beat after it. Each beam moves on a spring and fires by its own envelope (on at once, off softly), as bright as
// its band, fading with distance as in haze
const FAN = 0, CONE = 1, MIRROR = 2, CHASE = 3, SCAN = 4, STAB = 5;
const RIG = [[9, 0.45, 0.18, 0.18], [12, 0.25, 0.12, 0.22], [8, 0.55, 0.2, 0.2], [12, 0.03, 0.15, 0.32], [6, 0.7, 0.45, 0.5], [12, 0, 0.08, 0.13]];  // (a pattern's beams, its light between beats, its spring's and its fall's seconds)
const REACH = [0.3, 1.4, 3.2, 6, 10, 15];  // (a beam's pieces: each dimmer, as in haze)
function lasers() {
  const N = 12, beats = steady(), dir = new Float32Array(3 * N), turning = new Float32Array(3 * N), from = new Float32Array(3 * N), moving = new Float32Array(3 * N);
  const lit = new Float32Array(N), hue = new Float32Array(3 * N), core = [0, 0, 0], glow = [0, 0, 0];
  let rig = 0, pos = 0, sweep = 0, turn = 0, scan = 0, haze = 0, burst = 0, open = 0.6, shown = -1, into = 1, since = 99, scanning = false, duo = 0, seen = 0;
  let tx = 0, ty = 1, tz = 0, ox = 0, oy = 0, oz = 0, gate = 0, tone = 0;  // (a beam's aim, origin, gate and place between the two colours)
  const spring = (x, v, i, to, dt, time) => {  // critically damped: it never overshoots, and moves the same at any frame rate
    const w = 2 / time, k = w * dt, e = 1 / (1 + k + 0.48 * k * k + 0.235 * k * k * k), off = x[i] - to, t = (v[i] + w * off) * dt;
    v[i] = (v[i] - w * t) * e;
    x[i] = to + (off + t) * e;
  };
  const fire = (delay, base, sure, hit) => (sure ? (frac(pos - delay) < 0.14 ? 1 : base) : base + (1 - base) * hit);  // (lit just after its beat)
  const fanned = (f, px, pz, bx, bz, lean) => { tx = Math.sin(f) * px - lean * bx; ty = Math.cos(f); tz = Math.sin(f) * pz - lean * bz; };
  // where beam i of n points and how much it should shine, in this pattern (R: across the view, B: away from it)
  const place = (kind, i, n, s, rx, rz, bx, bz, cx, cz) => {
    const sure = s.now.beat.lock > 0.5, hit = s.felt.hit, middle = (n - 1) / 2, side = Math.abs(i - middle) / middle, beat = Math.floor(pos);
    ox = cx; oy = 0.1; oz = cz; tone = i & 1;
    if (kind === FAN) {
      const sway = 0.35 * Math.sin(turn * 0.4), px = rx * Math.cos(sway) + bx * Math.sin(sway), pz = rz * Math.cos(sway) + bz * Math.sin(sway);
      fanned((i / (n - 1) - 0.5) * 2 * open + 0.12 * Math.sin(2 * sweep - 0.8 * i), px, pz, bx, bz, 0.2);  // (a wave runs along it)
      gate = fire((Math.floor(pos / 4) & 1 ? 1 - side : side) * 0.25, RIG[kind][1], sure, hit);
      tone = i / (n - 1);
    } else if (kind === CONE) {
      const a = turn + (i * TAU) / n, th = 0.14 + 0.42 * open;
      tx = Math.sin(th) * Math.cos(a); ty = Math.cos(th); tz = Math.sin(th) * Math.sin(a);
      gate = (i + beat) & 1 ? 1 : RIG[kind][1];
    } else if (kind === MIRROR) {
      const k = i < n / 2 ? -1 : 1, j = i % (n / 2), f = -k * (0.3 + 0.55 * Math.sin(sweep)) + (j - 1.5) * 0.13 * (0.6 + open);
      ox = cx + 3.4 * k * rx - 0.6 * bx; oy = 0.4; oz = cz + 3.4 * k * rz - 0.6 * bz;
      fanned(f, rx, rz, bx, bz, 0.25);
      gate = fire(j * 0.06, RIG[kind][1], sure, hit);
      tone = k > 0 ? 1 : 0;
    } else if (kind === CHASE) {
      const go = (pos * 2) % (2 * n - 2), at = Math.floor(go < n ? go : 2 * n - 2 - go), sway = 0.25 * Math.sin(turn * 0.3), out = Math.floor(pos * 2) % n;
      fanned((i / (n - 1) - 0.5) * 2.3, rx * Math.cos(sway) + bx * Math.sin(sway), rz * Math.cos(sway) + bz * Math.sin(sway), bx, bz, 0.15);
      gate = (Math.floor(pos / 8) & 1 ? Math.abs(i - middle) * 2 === (out % (n / 2)) * 2 + 1 : i === at) ? 1 : RIG[kind][1];  // (to and fro, or from the middle out on both sides)
      tone = i / (n - 1);
    } else if (kind === SCAN) {
      const a = (i * TAU) / n + 0.9 * Math.sin(scan * 0.7 + i * 1.9), th = (0.22 + 0.4 * (0.5 + 0.5 * Math.sin(scan + i * 2.4))) * (1 - 0.6 * s.now.tension);
      tx = Math.sin(th) * Math.cos(a); ty = Math.cos(th); tz = Math.sin(th) * Math.sin(a);
      gate = RIG[kind][1] + 0.3 * Math.sin(scan * 0.8 + i * 1.3);
    } else {
      const flip = beat & 1 ? 0.4 : -0.4, px = rx * Math.cos(flip) + bx * Math.sin(flip), pz = rz * Math.cos(flip) + bz * Math.sin(flip);
      fanned((i / (n - 1) - 0.5) * 2.6, px, pz, bx, bz, 0.2);
      gate = fire(0, RIG[kind][1], sure, hit);
    }
  };
  return (pen, s) => {
    const { now, dt, felt, view } = s, { speed, lag } = now.temper, p = now.palette, calm = s.still < 1;
    if (s.time - seen > 0.5) { rig = 0; shown = -1; }  // (back after a piece without lasers: they come in anew)
    seen = s.time;
    rig = follow(rig, now.lasers * (1 - 0.5 * now.hush), dt, now.lasers > rig ? 0.3 : 1.2 * lag);
    if (rig < 0.02) { shown = -1; return; }
    const was = pos;
    pos = beats(now.beat, now.beat.lock > 0.5, 2, dt);
    const step = shown < 0 ? 0 : clamp(pos - was, 0, 0.5);
    since = now.dropped ? 0 : since + step;
    burst = now.dropped && !calm ? 1 : burst * Math.exp(-dt / 0.12);  // (a drop fires every beam at once)
    scanning = now.tension > (scanning ? 0.2 : 0.35) || now.hush > 0.6;
    const wanted = scanning ? SCAN : since < 8 && !calm ? STAB : pick(now.seed * 31 + Math.floor(pos / 32) * 7 + now.part * 13, 4);
    const fresh = shown < 0;
    if (wanted !== shown) { shown = wanted; into = fresh || wanted === STAB ? 1 : 0; duo = pick(now.seed + Math.floor(pos / 32) * 5 + wanted, 4); }
    into = Math.min(into + dt / (0.9 * lag), 1);
    sweep += step * (TAU / 8) * (1 + 3 * now.tension);
    turn += dt * (0.15 + 0.6 * felt.mid) * (1 + 2 * now.tension) * speed;
    scan += dt * (0.25 + 1.8 * now.tension) * speed;
    haze += dt * 0.5;
    open = follow(open, (0.3 + 0.55 * (0.5 - 0.5 * Math.cos(sweep * 0.5)) + 0.3 * felt.low + 0.4 * felt.drop) * (1 - 0.7 * now.tension), dt, 0.25 * lag);
    const ex = view.eye[0], ez = view.eye[2], far = Math.hypot(ex, ez) || 1, bx = -ex / far, bz = -ez / far, rx = bz, rz = -bx;
    const spec = RIG[shown], n = spec[0], fall = spec[3], cx = 1.4 * bx, cz = 1.4 * bz, glide = (into < 1 ? 0.35 : spec[2]) * Math.sqrt(lag), dim = rig * (1 - 0.5 * Math.sin(Math.PI * into));
    const first = duo < 2 ? p.a : p.b, second = duo === 0 ? p.a : duo === 3 ? p.c : p.b;  // (one colour or two)
    for (let i = 0; i < N; i++) {
      if (i < n) place(shown, i, n, s, rx, rz, bx, bz, cx, cz);
      const target = i < n ? Math.max(calm ? Math.max(gate, 0.6) : gate, burst) : 0;
      lit[i] = follow(lit[i], target, dt, target > lit[i] ? 0.025 * felt.quick : fall * lag);
      const o = 3 * i;
      if (i >= n) { if (lit[i] < 0.01) continue; }
      else if (lit[i] < 0.02 || fresh) { dir[o] = tx; dir[o + 1] = ty; dir[o + 2] = tz; from[o] = ox; from[o + 1] = oy; from[o + 2] = oz; turning.fill(0, o, o + 3); moving.fill(0, o, o + 3); }
      else {
        spring(dir, turning, o, tx, dt, glide); spring(dir, turning, o + 1, ty, dt, glide); spring(dir, turning, o + 2, tz, dt, glide);
        spring(from, moving, o, ox, dt, glide); spring(from, moving, o + 1, oy, dt, glide); spring(from, moving, o + 2, oz, dt, glide);
      }
      for (let c = 0; c < 3; c++) {  // its colour: the pattern's two, more saturated, as a laser's
        const want = mix(first[c], second[c], tone), grey = 0.3 * mix(first[0], second[0], tone) + 0.59 * mix(first[1], second[1], tone) + 0.11 * mix(first[2], second[2], tone);
        hue[o + c] = fresh ? Math.max(grey + 1.5 * (want - grey), 0) : follow(hue[o + c], Math.max(grey + 1.5 * (want - grey), 0), dt, 0.5);
      }
      const band = felt.bands[Math.min(7, Math.round((shown === CONE ? i % 8 : Math.abs(i - (n - 1) / 2) / ((n - 1) / 2) * 7)))];
      const level = dim * lit[i] * (0.3 + 0.45 * band + 0.25 * now.intensity + 0.5 * felt.drop + 0.3 * now.tension);
      if (level < 0.01) continue;
      const len = Math.hypot(dir[o], dir[o + 1], dir[o + 2]) || 1, dx = dir[o] / len, dy = dir[o + 1] / len, dz = dir[o + 2] / len, x = from[o], y = from[o + 1], z = from[o + 2];
      for (let c = 0; c < 3; c++) { glow[c] = hue[o + c]; core[c] = mix(hue[o + c], 1, 0.3); }
      pen.ink(glow, 0.16 * level, 11).at(x, y, z).to(x + dx * 9, y + dy * 9, z + dz * 9);  // (the haze around it)
      pen.ink(core, 0.7 * level, 4).line(x, y, z, x, y, z);  // (the spot where it leaves the scanner)
      pen.at(x + dx * REACH[0], y + dy * REACH[0], z + dz * REACH[0]);
      for (let j = 1; j < REACH.length; j++) {
        const r = REACH[j], k = Math.exp(-0.5 * (REACH[j - 1] + r) / 11) * (1 + 0.15 * Math.sin(haze + j * 1.7 + i * 2.9));
        pen.ink(core, 1.3 * level * k, 2.2).to(x + dx * r, y + dy * r, z + dz * r);
      }
    }
  };
}

// a whale's outline, from the tail's upper tip over the back to the nose and back under the belly
const WHALE = [[-2.5, 0.28], [-2.12, 0.0], [-1.2, 0.28], [-0.2, 0.55], [0.8, 0.62], [1.7, 0.52], [2.3, 0.3], [2.5, 0.05], [2.35, -0.18], [1.6, -0.42], [0.6, -0.5], [-0.4, -0.38], [-1.3, -0.16], [-2.12, -0.03], [-2.5, -0.3], [-2.3, 0.0], [-2.5, 0.28]];
const FLIPPER = [[0.9, -0.42], [0.45, -0.88], [0.3, -0.45]];
function guests() {
  const cube = cubes(), beams = lasers();
  let whale = -1, since = 0, fin = 0, bolts = [], bolted = 0, star = null, starIn = 6, bursts = [], typed = false;
  return {
    reset() { whale = -1; since = 0; bolts = []; bursts = []; star = null; starIn = 6; },
    poke(what) { if (what === "cubes") typed = !typed; if (what === "whale") whale = 0; return typed; },
    draw(pen, s) {
      const { now, dt, heard, look } = s, p = now.palette, eggs = now.eggs;
      if (["gyro", "dancers", "cubes", "orbit", "speaker"].includes(look)) beams(pen, s);
      if (typed && look !== "cubes") cube.draw(pen, s, true);
      // a whale passes far behind: in the deep now and then, or where the title is of the sea
      since += s.clock.paused ? 0 : dt;
      if (whale < 0 && since > (eggs.whale ? 14 : 75) && (eggs.whale || look === "deep")) { whale = 0; since = eggs.whale ? -40 : -140; }
      if (whale >= 0) {
        whale += dt;
        const span = 26, f = whale / span, a = s.view.around + Math.PI + (f - 0.5) * 1.5, R = 13.5, tx = Math.cos(a), tz = -Math.sin(a);  // (across, on the far side)
        const cx = Math.sin(a) * R, cz = Math.cos(a) * R, cy = 3.3 + 0.4 * Math.sin(whale * 0.4);
        pen.ink(p.b, 0.2 * Math.sin(Math.PI * clamp(f)) ** 0.6, 2.2);
        const point = ([x, y], first) => {
          const wag = x < -1.2 ? Math.sin(whale * 1.5 + x) * 0.14 * (-x - 1.2) : 0, X = cx + tx * x * 1.25, Y = cy + (y + wag) * 1.25, Z = cz + tz * x * 1.25;
          if (first) pen.at(X, Y, Z); else pen.to(X, Y, Z);
        };
        WHALE.forEach((q, i) => point(q, !i));
        FLIPPER.forEach((q, i) => point(q, !i));
        if (whale > span) whale = -1;
      }
      if (eggs.shark) {  // a fin circles in the rings
        fin += dt * 0.35;
        const x = Math.sin(fin) * 4.4, z = Math.cos(fin) * 4.4, tx = Math.cos(fin), tz = -Math.sin(fin);
        pen.ink(p.hot, 0.6, 2.6).at(x - tx * 0.3, 0.05, z - tz * 0.3).to(x + tx * 0.05, 0.55, z + tz * 0.05).to(x + tx * 0.28, 0.05, z + tz * 0.28);
        pen.ink(p.b, 0.3, 2).at(x - tx * 0.9, 0.04, z - tz * 0.9 + 0.25).to(x - tx * 0.3, 0.05, z - tz * 0.3).to(x - tx * 0.9, 0.04, z - tz * 0.9 - 0.25);
      }
      // lightning where the title has thunder in it: on a hard beat, not more than twice a second
      bolted += dt;
      if (eggs.bolt && bolted > 0.5 && (now.dropped || (s.beat && heard.low > 0.7 && Math.random() < 0.4))) {
        bolted = 0;
        const a = Math.random() * TAU, r = 2 + 3 * Math.random(), pts = [];
        let x = Math.sin(a) * r, z = Math.cos(a) * r;
        for (let i = 0; i <= 8; i++) { pts.push([x + (i ? (Math.random() - 0.5) * 0.7 : 0), 7.5 - i * 0.92, z + (i ? (Math.random() - 0.5) * 0.7 : 0)]); x = pts[i][0]; z = pts[i][2]; }
        bolts.push({ pts, age: 0 });
      }
      bolts = bolts.filter((b) => (b.age += dt) < 0.22);
      for (const b of bolts) {
        pen.ink(p.hot, 1.6 * (1 - b.age / 0.22), 2.4).at(...b.pts[0]);
        for (let i = 1; i < b.pts.length; i++) pen.to(...b.pts[i]);
      }
      // a shooting star now and then, under a sky of stars
      if (now.weather === "stars" || look === "deep") {
        starIn -= s.clock.paused ? 0 : dt;
        if (starIn < 0 && !star) { const a = s.view.around + Math.PI + (Math.random() - 0.5) * 1.6; star = { x: Math.sin(a) * 12, y: 6 + 1.5 * Math.random(), z: Math.cos(a) * 12, dx: Math.cos(a) * (Math.random() < 0.5 ? 1 : -1), dz: -Math.sin(a), age: 0 }; starIn = 9 + 14 * Math.random(); }
      }
      if (star) {
        star.age += dt;
        const go = star.age * 9, x = star.x + star.dx * go, y = star.y - 0.35 * go, z = star.z + star.dz * go, lit = Math.sin(Math.PI * clamp(star.age / 0.7));
        pen.ink(p.hot, 1.1 * lit, 2).at(x, y, z).to(x - star.dx * 0.5, y + 0.17, z - star.dz * 0.5);
        pen.ink(p.b, 0.4 * lit, 1.6).to(x - star.dx * 1.6, y + 0.56, z - star.dz * 1.6);
        if (star.age > 0.7) star = null;
      }
      // fireworks on a drop, around midnight as the year turns
      if (now.fireworks && now.dropped && bursts.length < 3) { const a = s.view.around + Math.PI + (Math.random() - 0.5) * 1.4; bursts.push({ x: Math.sin(a) * 9, y: 5.2 + Math.random(), z: Math.cos(a) * 9, age: 0, seed: Math.random() * 99 }); }
      bursts = bursts.filter((b) => (b.age += dt) < 1.4);
      for (const b of bursts) {
        const out = 2.6 * (1 - Math.exp(-b.age * 3)), fall = 0.5 * b.age * b.age;
        for (let i = 0; i < 20; i++) {
          const a = (i / 20) * TAU, t = Math.sin(i * 7.3 + b.seed), c = Math.cos(a) * Math.sqrt(1 - t * t), sn = Math.sin(a) * Math.sqrt(1 - t * t);
          pen.ink(i & 1 ? p.a : p.warm, 1.2 * (1 - b.age / 1.4), 2).at(b.x + c * out * 0.75, b.y + t * out * 0.75 - fall, b.z + sn * out * 0.75).to(b.x + c * out, b.y + t * out - fall, b.z + sn * out);
        }
      }
    },
  };
}

export function create() {
  const made = { gyro: gyro(), dancers: dancers(), chains: chains(), mandala: mandala(), deep: deep(), cubes: cubes(), bloom: flower(), orbit: orbits(), speaker: speaker() };
  const extra = guests(), sensed = felt();
  let shown = "gyro";
  return {
    draw(look, pen, s) { sensed.step(s); s.felt = sensed; shown = look in made ? look : "gyro"; made[shown].draw(pen, s); },
    guests(pen, s) { extra.draw(pen, s); },
    reset(look) { made[look]?.reset?.(); },
    poke(what) { if (what === "tap") made[shown].poke?.(); else return extra.poke(what); return true; },
  };
}
