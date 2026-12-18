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
// a change of shape (more arms, other petals) never at once: the piece dims, changes and comes back
const morph = () => {
  const m = { shown: null, fade: 1 };
  m.step = (wanted, dt, tau) => {
    if (m.shown === null) m.shown = wanted;
    if (wanted !== m.shown) { m.fade = follow(m.fade, 0, dt, tau); if (m.fade < 0.04) m.shown = wanted; } else m.fade = follow(m.fade, 1, dt, tau);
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
const STAND = { hx: 0, hy: 0.84, hz: 0, up: 0, lean: 0, tilt: 0, twist: 0, nod: 0, yaw: 0, flx: -0.13, fly: 0, flz: 0, frx: 0.13, fry: 0, frz: 0,
  hlx: -0.24, hly: -0.5, hlz: 0.06, hrx: 0.24, hry: -0.5, hrz: 0.06, out: 0, guitar: 0 };
const on = (b) => 0.5 + 0.5 * Math.cos(TAU * b);              // 1 on the beat, 0 between
const struck = (b, fall) => Math.exp(-frac(b) * fall) * ease(frac(b) / 0.1);  // 1 just after the beat, then falling
const arrive = (b, from = 0.4) => ease((frac(b) - from) / (1 - from));  // 0, then to 1 as the next beat comes
const keyed = (b, keys, from) => { const i = Math.floor(b), n = keys.length; return mix(keys[((i % n) + n) % n], keys[(((i + 1) % n) + n) % n], arrive(b, from)); };  // keys[k] on beat k
const stepped = (b, n, from) => (((Math.floor(b) + arrive(b, from)) % n) + n) % n;  // a pose's number, on to the next one just before each beat
const share = (L, k, n) => clamp(1 - Math.abs(((L - k + 1.5 * n) % n) - 0.5 * n));  // how much of pose k that is
const hands = (T, lx, ly, lz, rx, ry, rz) => { T.hlx = lx; T.hly = ly; T.hlz = lz; T.hrx = rx; T.hry = ry; T.hrz = rz; };
const MOVES = {
  house(T, b, e) {  // step and touch: out to one side, close, out to the other, close
    T.frx = keyed(b, [0.22, 0.22, 0.22, -0.02]);
    T.flx = keyed(b, [-0.22, 0.02, -0.22, -0.22]);
    const lifted = 0.07 * Math.sin(Math.PI * arrive(b));
    if (((Math.floor(b) % 4) + 4) % 4 < 2) T.fly = lifted; else T.fry = lifted;  // (the foot that moves leaves the floor)
    T.hx = 0.55 * (T.frx + T.flx);
    T.hy -= (0.05 + 0.07 * e) * on(b);
    T.tilt = -0.9 * T.hx;
    T.twist = 0.3 * Math.sin(Math.PI * b);
    const sw = Math.sin(Math.PI * b);
    hands(T, -0.22 + 0.05 * sw, -0.22 - 0.1 * sw, 0.22, 0.22 + 0.05 * sw, -0.22 + 0.1 * sw, 0.22);
  },
  clap(T, b, e) {  // the same steps, a clap on two and four
    MOVES.house(T, b, e);
    const w = Math.floor(b) & 1 ? struck(b, 6) : arrive(b, 0.6);  // (the hands meet on the beat and part again)
    hands(T, mix(T.hlx, -0.03, w), mix(T.hly, -0.02, w), mix(T.hlz, 0.3, w), mix(T.hrx, 0.03, w), mix(T.hry, -0.02, w), mix(T.hrz, 0.3, w));
  },
  pump(T, b, e) {  // a fist up on every beat
    T.flx = -0.22; T.frx = 0.22;
    T.hy -= (0.07 + 0.08 * e) * on(b);
    T.twist = 0.3 * Math.sin(Math.PI * b);
    T.hx = 0.06 * Math.sin(Math.PI * b); T.tilt = -0.1 * Math.sin(Math.PI * b);
    const up = struck(b, 3.2), both = e > 0.7 ? struck(b + 0.5, 3.2) : 0;
    hands(T, mix(-0.2, -0.14, both), mix(-0.42, 0.66, both), 0.06, mix(0.2, 0.14, up), mix(-0.12, 0.7, up), mix(0.2, 0.05, up));
  },
  armsup(T, b, e) {  // both arms up, waving from side to side
    T.flx = -0.2; T.frx = 0.2;
    const sw = Math.sin(Math.PI * b);
    T.hy -= (0.07 + 0.08 * e) * on(b);
    T.hx = 0.1 * sw; T.tilt = 0.14 * sw;
    T.fly = 0.05 * Math.max(sw, 0) * on(b + 0.5); T.fry = 0.05 * Math.max(-sw, 0) * on(b + 0.5);
    hands(T, -0.26 + 0.3 * sw, 0.5 + 0.07 * on(b) - 0.1 * sw, 0.02, 0.26 + 0.3 * sw, 0.5 + 0.07 * on(b) + 0.1 * sw, 0.02);
  },
  jump(T, b, e) {  // off the ground between the beats, landing on them
    const air = Math.sin(Math.PI * frac(b)) ** 0.8 * (0.16 + 0.2 * e);
    T.up = air; T.fly = T.fry = 0.9 * air;
    T.flx = -0.16; T.frx = 0.16;
    T.hy -= 0.07 * on(b);
    hands(T, -0.25, 0.52 + 0.9 * air, 0.05, 0.25, 0.52 + 0.9 * air, 0.05);
  },
  disco(T, b, e) {  // a point up to one side, then down across to the other
    const w = keyed(b / 2, [1, 0], 0.7);
    T.flx = -0.2; T.frx = 0.2;
    T.hx = mix(0.07, -0.07, w); T.tilt = mix(-0.1, 0.12, w); T.twist = mix(-0.2, 0.15, w);
    T.hy -= (0.03 + 0.04 * e) * on(b);
    T.fry = 0.05 * w * on(b + 0.5);
    hands(T, -0.2, -0.42, 0.08, mix(-0.3, 0.5, w), mix(-0.3, 0.72, w), mix(0.25, 0, w));
    const bar = Math.floor(b / 4), last = ((bar % 8) + 8) % 8 === 7 && frac(b / 4) >= 0.5;
    if (last) T.yaw = TAU * ease((frac(b / 4) - 0.5) * 2);  // (a turn on the spot as eight bars end)
  },
  hakken(T, b, e) {  // a kick forward with each beat, one foot and then the other
    const left = Math.floor(b) & 1, k = Math.sin(Math.PI * frac(b));
    T.flx = -0.14; T.frx = 0.14;
    if (left) { T.flz = 0.34 * k; T.fly = 0.16 * k + 0.02; T.fry = 0.04 * k; } else { T.frz = 0.34 * k; T.fry = 0.16 * k + 0.02; T.fly = 0.04 * k; }
    T.hy = 0.84 + 0.05 * k;
    T.lean = -0.08;
    const pump = (left ? k : -k) * (0.1 + 0.06 * e);
    hands(T, -0.2, -0.12, 0.2 - pump, 0.2, -0.12, 0.2 + pump);
  },
  hiphop(T, b, e) {  // deep in the knees on two and four, the head nodding, an arm in the air
    T.flx = -0.2; T.frx = 0.2;
    T.hy -= (0.07 + 0.05 * e) * (0.5 + 0.5 * Math.cos(Math.PI * (b - 1)));
    T.nod = 0.3 * struck(b, 3);
    T.lean = 0.07;
    T.hx = 0.05 * Math.sin(Math.PI * b);
    hands(T, -0.22, -0.4, 0.1, 0.32, 0.5 + 0.14 * on(b), 0.12);
  },
  bounce(T, b, e) {  // both hands pushing the beat down
    T.flx = -0.22; T.frx = 0.22;
    T.hy -= (0.08 + 0.05 * e) * on(b);
    T.nod = 0.25 * struck(b, 3);
    const d = 0.1 * on(b);
    hands(T, -0.3, -0.12 - d, 0.26, 0.3, -0.12 - d, 0.26);
  },
  rock(T, b, e) {  // an air guitar: one hand on the neck, one strumming
    T.flx = -0.27; T.frx = 0.27;
    T.guitar = 1;
    T.lean = -0.12; T.twist = 0.25;
    T.hy -= (0.04 + 0.04 * e) * on(b);
    T.nod = 0.25 * struck(b, 3);
    hands(T, -0.5 + 0.05 * Math.sin((TAU * b) / 4), 0.0, 0.18, 0.1 + 0.07 * Math.sin(2 * TAU * b), -0.3 + 0.09 * Math.cos(2 * TAU * b), 0.26);
  },
  windmill(T, b, e) {  // the strumming arm in great circles
    MOVES.rock(T, b, e);
    T.hrx = 0.17 + 0.5 * Math.sin(TAU * b); T.hry = 0.5 * Math.cos(TAU * b); T.hrz = 0.1;
  },
  metal(T, b, e) {  // the head banging, horns in the air
    T.flx = -0.3; T.frx = 0.3;
    const bang = on(b) ** 2;
    T.lean = 0.15 + 0.45 * bang; T.nod = 0.5 * bang;
    T.hy -= 0.05 * bang;
    hands(T, -0.45, -0.05, 0.2, 0.3, 0.6 + 0.08 * struck(b, 3), 0.1);
  },
  robot(T, b) {  // from one stiff pose to the next, only just before the beat
    const L = stepped(b, 4, 0.72), a = share(L, 0, 4), c = share(L, 1, 4), d = share(L, 2, 4), f = share(L, 3, 4);
    hands(T, -0.3 * (a + c) - 0.45 * (d + f), 0.3 * a - 0.02 * c - 0.25 * d + 0.25 * f, 0.02 * a + 0.3 * c,
      0.3 * (a + c) + 0.45 * (d + f), -0.02 * a + 0.3 * c + 0.25 * d - 0.25 * f, 0.3 * a + 0.02 * c);
    T.twist = 0.2 * keyed(b / 2, [1, -1], 0.85);
    T.tilt = 0.06 * keyed(b, [1, 0, -1, 0], 0.8);
    T.hy = 0.88;
  },
  sway(T, b) {  // slowly from side to side
    const sw = Math.sin((TAU * b) / 4);
    T.hx = 0.1 * sw; T.tilt = -0.1 * sw;
    T.hy = 0.87 - 0.02 * Math.abs(sw);
    hands(T, -0.26, -0.42 - 0.04 * sw, 0.08, 0.26, -0.42 + 0.04 * sw, 0.08);
  },
  lighter(T, b) {  // and a light held up
    MOVES.sway(T, b);
    T.hrx = 0.2 + 0.16 * Math.sin((TAU * b) / 4); T.hry = 0.7; T.hrz = 0.02;
  },
  crouch(T, b, e, much) {  // down and tense, as a drop builds, bobbing on the beat
    T.flx = -0.22; T.frx = 0.22;
    T.hy = 0.86 - 0.3 * much + 0.025 * on(b) * much;
    T.lean = 0.25 * much;
    hands(T, -0.28, -0.3 + 0.25 * much, 0.2, 0.28, -0.3 + 0.25 * much, 0.2);
  },
  groove(T, b, e) {  // a quiet part: the weight from foot to foot, a nod, the arms loose
    const sw = Math.sin(Math.PI * b);
    T.flx = -0.18; T.frx = 0.18;
    T.hx = 0.05 * sw; T.tilt = -0.06 * sw; T.twist = 0.12 * sw;
    T.hy -= (0.025 + 0.03 * e) * on(b);
    T.nod = 0.12 * struck(b, 4);
    hands(T, -0.24 + 0.03 * sw, -0.44, 0.1, 0.24 + 0.03 * sw, -0.44, 0.1);
  },
  leap(T, b, e) {  // a drop: star jumps, arms and legs flung wide in the air, deep in the knees as they land on the beat
    const air = Math.sin(Math.PI * frac(b)) ** 0.7, high = air * (0.32 + 0.25 * e);
    T.up = high; T.fly = T.fry = 0.5 * high;
    T.flx = -0.15 - 0.3 * air; T.frx = 0.15 + 0.3 * air;
    T.hy -= 0.16 * (1 - air) ** 2;
    T.lean = 0.12 * (1 - air);
    hands(T, -0.28 - 0.36 * air, 0.12 + 0.6 * air, 0.06, 0.28 + 0.36 * air, 0.12 + 0.6 * air, 0.06);
  },
  ymca(T, b, e) {  // four letters, a beat each
    const L = stepped(b, 4, 0.6), y = share(L, 0, 4), m = share(L, 1, 4), c = share(L, 2, 4), a = share(L, 3, 4);
    T.flx = -0.2; T.frx = 0.2;
    T.hy -= (0.04 + 0.04 * e) * on(b);
    T.out = m;
    hands(T, -0.42 * y - 0.1 * m - 0.5 * c - 0.04 * a, 0.72 * y + 0.36 * m + 0.05 * c + 0.8 * a, 0.05 * m + 0.05 * c,
      0.42 * y + 0.1 * m - 0.25 * c + 0.04 * a, 0.72 * y + 0.36 * m + 0.68 * c + 0.8 * a, 0.05 * m);
    T.tilt = 0.12 * c;
  },
  rick(T, b, e) {  // the side step, the arms swinging low
    MOVES.house(T, b, e);
    const sw = Math.sin(Math.PI * b);
    hands(T, -0.12 + 0.2 * sw, -0.3, 0.28, 0.12 + 0.2 * sw, -0.3, 0.28);
    T.twist = 0.25 * sw;
  },
  gallop(T, b, e) {  // the reins held in front, hopping
    const k = Math.sin(Math.PI * frac(b)), left = Math.floor(b) & 1;
    T.flx = -0.28; T.frx = 0.28;
    T.fly = left ? 0.1 * k : 0; T.fry = left ? 0 : 0.1 * k;
    T.hy -= (0.06 + 0.03 * e) * on(b);
    const d = 0.08 * on(2 * b);
    hands(T, 0.05, -0.2 - d, 0.3, -0.05, -0.22 - d, 0.3);
  },
  walk(T, b) {  // walking, the arms stiff
    const sw = Math.sin(Math.PI * b);
    T.flx = -0.1; T.frx = 0.1;
    T.flz = 0.22 * sw; T.frz = -0.22 * sw;
    T.fly = 0.09 * Math.max(Math.cos(Math.PI * b), 0); T.fry = 0.09 * Math.max(-Math.cos(Math.PI * b), 0);
    T.hy = 0.86 + 0.015 * Math.cos(TAU * b);
    hands(T, -0.22, -0.25, 0.22 - 0.2 * sw, 0.22, -0.25, 0.22 + 0.2 * sw);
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
const bend = (out, ax, ay, az, tx, ty, tz, l1, l2, px, py, pz) => {  // a limb of two bones from a to t: where its joint is (it bends towards p)
  let dx = tx - ax, dy = ty - ay, dz = tz - az;
  const far = Math.hypot(dx, dy, dz) || 1e-6, d = Math.min(far, l1 + l2 - 0.002);
  dx /= far; dy /= far; dz /= far;
  const along = (l1 * l1 - l2 * l2 + d * d) / (2 * d), off = Math.sqrt(Math.max(l1 * l1 - along * along, 0));
  const dot = px * dx + py * dy + pz * dz;
  let qx = px - dot * dx, qy = py - dot * dy, qz = pz - dot * dz;
  const ql = Math.hypot(qx, qy, qz) || 1;
  out[0] = ax + dx * along + (qx / ql) * off; out[1] = ay + dy * along + (qy / ql) * off; out[2] = az + dz * along + (qz / ql) * off;
  out[3] = ax + dx * d; out[4] = ay + dy * d; out[5] = az + dz * d;
};

function dancers() {
  const one = () => ({ P: { ...STAND }, T: { ...STAND }, C: { ...STAND }, was: [0, 0], hat: 0, facing: 0, move: "", prev: "", blend: 1 });
  const two = [one(), one()], joint = new Float32Array(6), ripples = [], zs = [];
  const beats = steady();
  let paused = 0, waved = 0, second = 0, sinceZ = 0, locked = false, level = 1, leveled = null;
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
    for (const side of [-1, 1]) {
      const fx = side < 0 ? P.flx : P.frx, fy = side < 0 ? P.fly : P.fry, fz = side < 0 ? P.flz : P.frz;
      bend(joint, P.hx + side * 0.04, P.hy, P.hz, fx, fy + 0.035 - P.up, fz, 0.45, 0.45, side * 0.4, 0, 1);  // (a foot's height counts from the floor, not from a jump's)
      at(P.hx + side * 0.04, P.hy, P.hz); to(joint[0], joint[1], joint[2]); to(joint[3], joint[4], joint[5]);
      to(joint[3] + side * 0.04, joint[4] - 0.03, joint[5] + 0.12);
      const hx = side < 0 ? P.hlx : P.hrx, hy = side < 0 ? P.hly : P.hry, hz = side < 0 ? P.hlz : P.hrz;
      const ox = cx + side * tw * 0.06, oy = cy - 0.02, oz = cz - side * ts * 0.06, up = P.out;  // (out: the elbows up and out, for an M)
      bend(joint, ox, oy, oz, cx + hx, cy + hy, cz + hz, 0.29, 0.28, side * mix(0.7, 1, up), mix(-0.6, 0.5, up), mix(-0.45, 0, up));
      at(ox, oy, oz); to(joint[0], joint[1], joint[2]); to(joint[3], joint[4], joint[5]);
      d[side < 0 ? "handL" : "handR"] = [W.x, W.y, W.z];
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
      if (d.was[i] > 0.035 && fl[i] <= 0.035 && ripples.length < 10) { W(i ? P.frx : P.flx, 0, i ? P.frz : P.flz); ripples.push({ x: W.x, z: W.z, age: 0 }); }
      d.was[i] = fl[i];
    }
  };
  return {
    reset() { paused = 0; ripples.length = 0; zs.length = 0; level = 1; leveled = null; },
    poke() { waved = 1.8; },
    draw(pen, s) {
      const { now, dt, heard, clock, view, felt } = s, beat = now.beat, p = now.palette, eggs = now.eggs, { swing, lag } = now.temper;
      paused = clock.paused ? paused + dt : 0;
      waved = Math.max(waved - dt, 0);
      locked = locked ? beat.lock > 0.3 : beat.lock > 0.55;  // (no steady beat: the dancer keeps a slow time of its own)
      const b = beats(beat, locked, 0.6 + 1.6 * felt.loud, dt), strong = now.intensity;
      const e = clamp((0.2 * now.traits.energy + 0.35 * felt.loud + 0.45 * strong + 0.3 * felt.drop) * swing, 0, 1.3);  // (a calm style dances smaller)
      second = follow(second, now.pair || eggs.walk ? 1 : 0, dt, 0.6);
      const style = now.style === "rave" && (beat.bpm >= 156 || now.traits.hard > 0.5) ? "hard" : now.style, set = SETS[style] || SETS.house;
      const bar = Math.floor(b / 4), phrase = Math.floor(bar / 8);
      // how hard they dance: quietly, as usual or all out, decided as a bar begins (a drop: all out at once). Never all
      // out in a calm style but on a drop, and never only quietly in an intense one
      if (now.dropped && now.drop > 0.5) level = 2;
      else if (bar !== leveled) level = clamp(level === 2 ? (strong < 0.62 ? 1 : 2) : level === 0 ? (strong > 0.42 ? 1 : 0) : strong > 0.8 ? 2 : strong < 0.28 ? 0 : 1, felt.rank > 0 ? 1 : 0, felt.rank < 0 ? 1 : 2);
      leveled = bar;
      const peaks = PEAKS[style] || PEAKS.house;
      let move = level === 2 ? peaks[pick(now.seed + bar * 3, peaks.length)] : level === 0 ? QUIET[style] || "groove" : set[pick(now.seed + phrase * 7 + now.part * 13, set.length)];
      if (eggs.ymca && ((bar % 4) + 4) % 4 >= 2) move = "ymca";
      if (eggs.rick) move = "rick";
      if (eggs.gallop) move = "gallop";
      if (eggs.walk) move = "walk";
      if (eggs.windmill && style === "rock") move = "windmill";
      if (!locked) move = style === "metal" || style === "rock" ? "rock" : "sway";
      if (now.hush > 0.6) move = ["rock", "metal", "sway", "house"].includes(style) && now.hush > 0.8 ? "lighter" : "sway";
      if (eggs.lean && ((bar % 8) + 8) % 8 === 7) move = "lean";  // (every eighth bar, and on a drop)
      if (now.drop > 0.35) move = eggs.lean ? "lean" : style === "metal" || style === "robot" ? move : "leap";
      if (paused > 0.4) move = paused > 26 ? (eggs.nosleep ? "watch" : "sleep") : paused > 7 ? "sit" : "idle";
      const quiet = !clock.paused && (clock.muted || clock.level === 0);
      for (let n = 0; n < 2; n++) {
        const d = two[n], T = d.T, side = n ? -1 : 1, show = n ? second : 1;
        if (show < 0.03) continue;
        const own = n && ["house", "clap", "rick"].includes(move) ? b + 2 : b;  // (two step towards each other, and apart)
        const pose = (name, into) => { Object.assign(into, STAND); MOVES[name](into, own, e, s.time + n * 1.7); };
        if (move !== d.move) { d.prev = d.move; d.move = move; d.blend = 0; }  // (from one move into the next, never at once)
        d.blend = Math.min(d.blend + dt / (0.45 * Math.sqrt(lag)), 1);
        pose(move, T);
        if (d.blend < 1 && d.prev) { pose(d.prev, d.C); const f = ease(d.blend); for (const k in T) T[k] = mix(d.C[k], T[k], f); }
        if (now.tension > 0.3 && paused < 0.4 && now.drop < 0.35) { const much = ease((now.tension - 0.3) / 0.6), C = { ...STAND }; MOVES.crouch(C, b, e, much); for (const k in T) T[k] = mix(T[k], C[k], much); }
        if (waved > 0) { T.hrx = 0.42 + 0.12 * Math.sin(s.time * 14); T.hry = 0.66; T.hrz = 0.02; }
        if (quiet) { T.hrx = 0.2; T.hry = 0.36; T.hrz = 0.03; T.tilt = -0.15; T.nod = 0; }  // (nothing to hear: a hand to the ear)
        if (side < 0) { for (const k of ["hx", "tilt", "twist"]) T[k] = -T[k]; [T.flx, T.frx, T.hlx, T.hrx] = [-T.frx, -T.flx, -T.hrx, -T.hlx]; [T.fly, T.fry, T.flz, T.frz, T.hly, T.hry, T.hlz, T.hrz] = [T.fry, T.fly, T.frz, T.flz, T.hry, T.hly, T.hrz, T.hlz]; }
        const quick = (move === "sit" || move === "sleep" || move === "watch" ? 0.22 : 0.055) * Math.max(lag, 1);  // (a calm style moves softly)
        for (const k in T) d.P[k] = k === "yaw" ? (d.P.yaw + bearing(d.P.yaw, T.yaw) * (1 - Math.exp(-dt / quick))) % TAU : follow(d.P[k], T[k], dt, quick);
        const off = side * 0.62 * second, lit = (0.55 + 0.35 * felt.loud + 0.3 * strong + 0.5 * felt.hit) * show;
        let X = off * Math.cos(view.around), Z = -off * Math.sin(view.around), facing = view.around - side * 0.4 * second + 0.15 * Math.sin(s.time * 0.4 + n);  // side by side, towards the view and a little towards each other
        if (eggs.walk) { const a = (b * TAU) / 16 + n * Math.PI; X = Math.sin(a) * 1.15; Z = Math.cos(a) * 1.15; facing = a + Math.PI / 2; }  // (or around the middle, one behind the other)
        figure(pen, s, d, X, Z, facing, 1.25, n ? p.b : p.hot, lit);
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
      const S = arms.step(clamp([6, 8, 10, 12][pick(now.seed + now.part * 5, 4)] + 2 * felt.rank, 6, 12), dt, 0.3 * lag), wedge = TAU / S, half = wedge / 2;  // (12 at most: the strokes it takes are near the pen's limit)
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
      const n = petals.step(clamp(5 + pick(now.seed, 4) + felt.rank, 4, 9), dt, 0.3 * lag);  // (one fewer in a calm style, one more in an intense one)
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

// lasers over a rave: beams from the middle, fanned, in a cone or crossing, each as bright as its band. One pattern
// fades into the next
function lasers() {
  const beats = steady();
  let turn = 0, open = 0, shown = -1, was = -1, into = 1;
  return (pen, s) => {
    const { now, dt, felt } = s, much = now.lasers * (1 - 0.5 * now.hush), { speed, lag } = now.temper;
    if (much < 0.03) { shown = -1; return; }
    const { low, mid, bands, hit } = felt, p = now.palette, N = 10, pos = beats(now.beat, now.beat.lock > 0.5, 2, dt), bar = Math.floor(pos / 4);
    const pattern = now.hush > 0.6 ? 3 : pick(now.seed + Math.floor(bar / 4) * 3 + now.part, 3);
    if (shown < 0) shown = pattern;
    if (pattern !== shown) { was = shown; shown = pattern; into = 0; }
    into = Math.min(into + dt / (0.6 * lag), 1);
    turn += dt * (0.25 + 1.3 * mid) * (1 + 2 * now.tension) * speed;
    open = follow(open, (0.3 + 0.45 * low + 0.5 * felt.drop) * (1 - 0.92 * now.tension), dt, 0.12 * lag);
    for (const [kind, by] of [[shown, ease(into)], [was, 1 - ease(into)]]) {
      if (by < 0.01) continue;
      for (let i = 0; i < N; i++) {
        let dx, dy, dz;
        if (kind === 0) { const f = (i / (N - 1) - 0.5) * 2.4 * open; dx = Math.sin(f) * Math.cos(turn); dy = Math.cos(f); dz = Math.sin(f) * Math.sin(turn); }
        else if (kind === 1) { const a = turn + (i * TAU) / N, th = 0.12 + 0.9 * open; dx = Math.sin(th) * Math.cos(a); dy = Math.cos(th); dz = Math.sin(th) * Math.sin(a); }
        else if (kind === 2) { const f = (((i >> 1) / (N / 2 - 1)) - 0.5) * 2 * open + 0.35 * Math.sin(pos * Math.PI * 0.5) * (i & 1 ? 1 : -1), pl = turn * 0.4 + (i & 1 ? Math.PI / 2 : 0); dx = Math.sin(f) * Math.cos(pl); dy = Math.cos(f); dz = Math.sin(f) * Math.sin(pl); }
        else { const a = (i * TAU) / 4 + turn * 0.2, th = 0.1 + 0.12 * Math.sin(s.time * 0.5 + i); dx = Math.sin(th) * Math.cos(a); dy = Math.cos(th); dz = Math.sin(th) * Math.sin(a); if (i >= 4) continue; }
        const level = bands[i % 8], lit = (0.1 + 0.55 * level + 0.35 * hit + 0.5 * felt.drop + 0.5 * now.tension) * much * by;
        pen.ink(blend(i & 1 ? p.a : p.b, p.hot, 0.4 * Math.min(hit, 1)), lit, 1.5);
        pen.at(dx * 0.4, 0.08 + dy * 0.4, dz * 0.4);
        for (let j = 1; j <= 4; j++) pen.to(dx * (0.4 + 3.4 * j), 0.08 + dy * (0.4 + 3.4 * j), dz * (0.4 + 3.4 * j));  // (in pieces: one that passes the view goes dark alone)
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
