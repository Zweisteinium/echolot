// Themes for the stage (static/visualizer.js): each a whole other scene instead of the fountain, chosen on the
// stage's picture settings. They hear the same sound and feel the same song (static/feel.js), and their light
// gets the same glow.
// - pulse: ink dropped on still water, a drop a beat, whose rings are the song's last bars
// - lab: the song as a desk of instruments: its spectrum, drums, moods, key and curves, in lines and type

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));

const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;

// a page of text and figures over the drawing (crisp type: the canvas's own 2D drawing), shown with its theme
function overlay(kit) {
  let layer = kit.canvas.parentNode.querySelector(".stage-layer");  // (one made before the drawing was lost and made again)
  if (!layer) {
    layer = Object.assign(document.createElement("canvas"), { className: "stage-canvas stage-layer" });
    layer.setAttribute("aria-hidden", "true");
    kit.canvas.after(layer);
  }
  const g = layer.getContext("2d");
  return {
    g,
    fit() {  // (its size: the window's, in device pixels. Shown first: a hidden layer measures 0)
      layer.hidden = false;
      const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(layer.clientWidth * dpr), h = Math.round(layer.clientHeight * dpr);
      if (layer.width !== w || layer.height !== h) { layer.width = w; layer.height = h; }
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, layer.clientWidth, layer.clientHeight);
      return { w: layer.clientWidth, h: layer.clientHeight };
    },
    hide() { layer.hidden = true; },
  };
}

// ---- pulse: ink dropped on still water, as in marbled paper. Every beat lets a drop fall that opens on the beat and
// pushes all the ink before it outwards: a bar's first beat a wide one, the third a finer one in the same place, the
// beats between them small ones beside it. So the rings are the song's last bars, the oldest far out, and the water's
// slow currents bend them more and more. The voice draws waves into them. A build lets finer and finer rings gather,
// the drop opens one wide drop over the whole picture, a quiet stretch lets hardly any ink fall
const RINGS = 32, EARLY = 0.035, RISE = 0.08, TOP = 0.03;  // (early: a beat's clock runs behind the sound by the ears' window, seconds. rise: how long before its beat a drop begins to open. top: how long after it the swell is highest)
const MARBLE = `#version 300 es
precision highp float;
uniform vec2 u_size;
uniform vec3 u_view;            // the short side in pixels, how far the view is, the time
uniform int u_n;
uniform vec4 u_drop[${RINGS}];  // the newest first: where it fell (x, y in short sides from the middle), its size², its seed
uniform vec4 u_ink[${RINGS}];   // its colour, and how much of its lines are fine ones
uniform vec4 u_flow[${RINGS}];  // the current since it fell: how far, how fine its waves (below 0: up and down, not across), where they are, and its turn
uniform vec3 u_below, u_above;
out vec4 o;
float hash(vec2 p) { p = fract(p * vec2(0.1031, 0.1030)); p += dot(p, p.yx + 33.33); return fract((p.x + p.y) * p.x); }
float noise(vec2 p) {
  vec2 i = floor(p), f = p - i;
  f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + 1.0), f.x), f.y);
}
void main() {  // from the newest drop back to the oldest: where was this water before it fell, and in which drop's ink does that lie
  vec2 p = (gl_FragCoord.xy - 0.5 * u_size) / u_view.x * u_view.y, a = p, dx = vec2(u_view.y / u_view.x, 0.0), dy = dx.yx;  // (dx, dy: the next pixels', for smooth edges)
  vec3 c = mix(u_below, u_above, gl_FragCoord.y / u_size.y);
  p += 0.028 * sin(a.yx * vec2(4.1, 3.7) + u_view.z * vec2(0.21, -0.17)) + 0.011 * sin(a.yx * vec2(9.0, 8.0) + u_view.z * vec2(-0.13, 0.19));
  for (int i = 0; i < ${RINGS}; i++) {
    if (i >= u_n) break;
    vec4 d = u_drop[i], f = u_flow[i];
    vec2 v = p - d.xy;
    float q = dot(v, v);
    if (q < d.z) {
      float s = q / d.z, w = 2.0 * length(vec2(dot(v, dx), dot(v, dy))) / d.z;  // (s: 0 in its middle to 1 at its edge, w: a pixel of it)
      vec2 at = v / sqrt(d.z);
      float cloud = 0.65 * noise(at * 2.1 + d.w * 50.0) + 0.35 * noise(mat2(0.8, 0.6, -0.6, 0.8) * at * 4.9 + d.w * 90.0);
      float wash = mix(0.34, 1.0, s * sqrt(s)) * mix(0.55, 1.0, smoothstep(0.1, 0.9, cloud + 0.25 * s)), soft = max(1.5 * w, 0.015);
      float lines = 0.5 - 0.5 * cos(25.1327 * s), fine = mix(0.5, lines * lines, clamp(1.3 - 4.0 * w, 0.0, 1.0));
      float ink = (mix(wash, 0.12 + fine * (0.25 + 0.75 * s), u_ink[i].w) + 0.18 * smoothstep(1.0 - 6.0 * soft, 1.0 - soft, s)) * smoothstep(1.0, 1.0 - soft, s);
      c += u_ink[i].rgb * mix(ink, 0.4, clamp(1.5 * w - 0.4, 0.0, 1.0));  // (rings thinner than a pixel: their mean)
      break;
    }
    float m = sqrt(max(1.0 - d.z / q, 1e-4)), k = d.z / (q * q * m), g = f.w * exp(-5.0 * q), cs = cos(g), sn = sin(g);
    mat2 turn = mat2(cs, sn, -sn, cs);
    dx = turn * (m * dx + k * dot(v, dx) * v); dy = turn * (m * dy + k * dot(v, dy) * v);
    p = d.xy + turn * v * m;
    if (f.y > 0.0) { float t = p.y * f.y + f.z, by = f.x * f.y * cos(t); p.x += f.x * sin(t); dx.x += by * dx.y; dy.x += by * dy.y; }
    else { float t = p.x * f.y + f.z, by = f.x * f.y * cos(t); p.y += f.x * sin(t); dx.y += by * dx.x; dy.y += by * dy.x; }
  }
  o = vec4(c + (hash(gl_FragCoord.xy) - 0.5) / 255.0, 1.0);
}`;
function pulse(kit) {
  const { gl, heard, now } = kit, P = kit.program(FULL, MARBLE), drops = [], most = matchMedia("(pointer: coarse)").matches ? 22 : RINGS;
  const at = new Float32Array(4 * RINGS), ink = new Float32Array(4 * RINGS), flow = new Float32Array(4 * RINGS), tones = {};
  let x = 0, fallen = 0, drift = 0, light = 0, waves = 0.5, open = 0, count = 0, aspect = 1.78, sure = false, span = 0.5;
  const smooth = (v) => v * v * (3 - 2 * v), around = (n, by) => ((n % by) + by) % by, wrapped = (d) => d - Math.round(d);
  // how far a drop has opened, t seconds from its beat: slowly in, fastest on the beat, then ever slower (0 to 1)
  const opened = (t, tau) => { const rise = RISE / 2, all = rise + tau; return t < -RISE ? 0 : t < 0 ? (0.5 * (t + RISE) - (RISE / TAU) * Math.sin((Math.PI * (t + RISE)) / RISE)) / all : (rise + tau * (1 - Math.exp(-t / tau))) / all; };
  // the drop of the beat that comes: its place in the bar and in the song say where it falls, how wide it opens and its colour
  const fall = (place, bars, period) => {
    const phrase = Math.floor(bars / 8), side = around(place, 2), first = place === 0, sway = 0.7 * phrase + 0.19 * bars, flip = phrase & 1 ? -1 : 1;
    const along = ((side ? 0.27 : -0.17) * flip + 0.045 * Math.cos(sway)) * clamp(Math.max(aspect, 1 / aspect) / 1.78, 1, 1.35), across = (side ? 0.1 : -0.03) * (phrase & 2 ? -1 : 1) + 0.05 * Math.sin(1.3 * sway);
    const area = first ? 0.062 : side ? 0.017 : 0.028;
    drops.unshift({ x: aspect < 1 ? across : along, y: aspect < 1 ? along : across, age: -RISE, area, tau: (first ? 0.7 : 0.5) * period, seed: Math.random(), tone: first ? "a" : side ? "b" : "c", fine: first || side ? 0 : 1, strong: 0.6, more: 0, wide: 0, waves, spin: flip * (side ? -1 : 1) });
    if (drops.length > most) drops.length = most;
  };
  const seed = () => { for (let i = 0; i < most; i++) { fall(around(i, 4), Math.floor(i / 4), 0.5); for (const d of drops) d.age += 0.5; } };  // (as if it had been running: the picture is whole at once, and fades in)
  return {
    draw(f) {
      const { W, H, still, real, clock } = f, spiral = f.spiral ?? 1, b = now.beat, { speed, swing, hits, glow } = now.temper, on = clock.paused ? 0 : 1;
      aspect = W / H;
      if (!drops.length) seed();
      sure = b.lock > (sure ? 0.35 : 0.5);
      const stride = b.period >= 0.36 ? 1 : b.bar & 1 ? b.bar : 2, period = sure ? b.period * stride : 1.9;  // (a fast song: a drop each second beat, or each bar of three)
      span = follow(span, period, real, 1);  // (what fades goes by this one: a beat found or lost changes no light at once)
      const first = b.count - b.inBar, pos = (b.pos + EARLY / b.period - first) / stride;
      // the clock of the drops: the song's, met smoothly, else a slow breath that a kick by ear hurries along
      const rate = sure ? clamp(1 + 3 * wrapped(pos - x), 0.4, 1.6) : 1 + 2.5 * heard.kick;
      x += (on * real * rate) / period;
      const strength = (0.4 + 0.7 * now.intensity) * (1 - 0.65 * now.hush) * (1 - 0.45 * now.tension) * clamp(4 * heard.loud) * (0.6 + 0.4 * hits) * (sure ? 1 : 0.6) * (0.4 + 0.6 * still);
      if (Math.floor(x + RISE / period) > fallen) {
        fallen = Math.floor(x + RISE / period);
        count = sure ? Math.round(pos) * stride : count + 1;
        const bars = Math.floor((sure ? first + count : count) / b.bar);
        fall(stride > 1 ? 2 * around(bars, 2) + (around(count, b.bar) > 1 ? 1 : 0) : around(count, b.bar), bars, period);
      }
      if (now.dropped) { const d = drops.find((o) => o.tone === "a"); (d && d.age < 0.6 ? d : drops[0]).more = 0.25 + 0.4 * now.drop; }  // (the beat's own drop opens on, over two bars)
      drift += real * still * speed * (on ? 1 : 0.15);
      waves = follow(waves, heard.mid * (0.5 + 0.5 * now.traits.voice), real, 0.4);
      open = follow(open, now.drop, real, 0.3);
      light = follow(light, on ? 1 : 0.6, real, 0.8);
      for (const name of ["a", "b", "c", "below", "above"]) { const to = now.palette[name], c = (tones[name] ??= [...to]); for (let k = 0; k < 3; k++) c[k] = follow(c[k], to[k], real, 0.9); }
      for (const d of drops) { d.age += real * (on || (d.age < 0 ? 0 : 0.1)); if (d.age < 0) d.strong = strength; }
      // the whole water swells with each beat, more with a bar's first: up to the beat, then slowly back
      const lift = (d) => (d.tone === "a" ? 1 : 0.55) * d.strong * smooth(clamp((d.age + RISE) / (RISE + TOP))) * Math.exp(-Math.max(d.age - TOP, 0) / (0.45 * span)), swell = Math.max(lift(drops[0]), lift(drops[1]));
      const newest = opened(drops[0].age, drops[0].tau);
      drops.forEach((d, i) => {
        if (d.more) d.wide = follow(d.wide, Math.min(d.wide + 0.3, 1), real * on, 0.45 * span);  // (gently in, then ever slower)
        const t = Math.max(d.age, 0), last = clamp((most - 1 - i - newest) / 8), c = tones[d.tone];
        const fresh = Math.exp(-t / ((1.6 + 4.4 * d.wide) * span)) * clamp((d.age + RISE) / RISE), lit = (0.08 + 0.3 * Math.exp(-t / (9 * span)) + 0.36 * fresh) * last * light * glow * (1.7 - 0.6 * now.lively) * (0.93 + 0.2 * swell) * (0.6 + 0.4 * clamp(d.strong * 1.4));
        at.set([d.x, d.y, Math.max(d.area * d.strong * opened(d.age, d.tau) + d.more * d.wide * d.wide, 1e-7), d.seed], 4 * i);
        ink.set([c[0] * lit, c[1] * lit, c[2] * lit, d.fine], 4 * i);
        const k = (2 + 4.5 * around(d.seed * 7.31, 1)) * d.spin, far = 1 - Math.exp(-t / 5);
        flow.set([(0.035 + 0.05 * d.waves) * swing * (0.3 + 0.7 * spiral) * far * (3 / k), k, d.seed * 40, 0.22 * spiral * d.spin * far], 4 * i);
      });
      kit.screen();
      gl.disable(gl.BLEND);
      gl.useProgram(P.p);
      gl.uniform2f(P.at.u_size, W, H);
      gl.uniform3f(P.at.u_view, Math.min(W, H), (1 + 0.18 * now.tension - 0.08 * open) * (1 - 0.018 * swell), drift);
      gl.uniform1i(P.at.u_n, drops.length);
      gl.uniform4fv(P.at.u_drop, at); gl.uniform4fv(P.at.u_ink, ink); gl.uniform4fv(P.at.u_flow, flow);
      gl.uniform3fv(P.at.u_below, tones.below.map((v) => 0.5 * v)); gl.uniform3fv(P.at.u_above, tones.above.map((v) => 0.55 * v));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return 0.25 * glow;
    },
  };
}
const tint = (a, b, f) => [mix(a[0], b[0], f), mix(a[1], b[1], f), mix(a[2], b[2], f)];

// ---- lab: the song as a desk of instruments, in thin lines and small type, one accent (the song's colour)
// and one alarm (a build, the drop). In the middle the tempo and a dial: the whole song's energy around it with the
// playhead, the bar's sixteen steps and the stereo field as a scope's trace. Left the spectrum, its last seconds as
// a waterfall and the drums on the beat grid. Right the moods ranked (each is its own measure, so no radar), the key
// on the Camelot wheel and the levels. Below the song's line: what has been heard, its energy, its parts. All of it
// keeps clear of the stage's controls while they show, and takes their room while they rest
const PITCH = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };
const camelot = (key) => {  // "G minor" → [6, "A"]: the wheel DJs mix by (neighbours sound well together)
  const m = /^([A-G][#b]?)\s+(major|minor)$/i.exec(key || "");
  if (!m || PITCH[m[1]] == null) return null;
  const minor = m[2].toLowerCase() === "minor", major = minor ? (PITCH[m[1]] + 3) % 12 : PITCH[m[1]];
  return [((major * 7 + 8) % 12) || 12, minor ? "A" : "B"];
};
// the drums as they are hit: a kick, a snare or a hi-hat only where the sound says it is one (not a note, a voice or a
// bass line). A hit is sound that is new in its band and soon fades: some 80 ms on it is made sure, and drawn where it
// began. A kick is new and broad from 70 to 150 Hz, loud there and louder than the mids. A snare's crack (1 to 5 kHz) is
// broad, its highs no stronger, and its body (150 to 400 Hz) fades with it. A hi-hat is new above 7 kHz and fades fast.
// Snares and hi-hats count only in a groove: a kick within 2 s, or hi-hats at an even pace (a voice's t and s come
// unevenly). Measured on stems of 7 songs, against the old lanes: no drum at all 5 % of the hits (was 23 to 35 %).
// Each frame: the hits made sure since the last ({lane, t, v}, in the same array each time)
function drummer(heard, now) {
  const T = { kick: 0.1, kickLoud: -0.12, kickOver: 0.05, kickWide: 0.7, kickFade: -0.03, kickBeat: 0.14, snare: 0.1, snareWide: 0.55, snareTop: 1.2, snareFade: -0.1, snareBody: -0.06, hat: 0.12, hatMid: 1.3, hatFade: -0.18 };
  const COLS = heard.raw.length, col = (hz) => Math.round((COLS * Math.log(hz / 36)) / Math.log(15000 / 36));  // (the listener's columns: 36 Hz to 15 kHz)
  const BANDS = [[36, 70], [70, 150], [150, 400], [400, 1000], [1000, 5000], [7000, 15000]].map(([a, b]) => [col(a), Math.min(col(b), COLS)]);
  // (in seconds, whatever the frame rate: new is above the middle of the last 0.15 s, a hit is made sure 0.075 s on)
  const KICK = 1, BODY = 2, MID = 3, CRACK = 4, AIR = 5, HOLD = 0.155, SURE = 0.075, KEEP = 24, LATE = 0.035, LANES = [[0, KICK, T.kick], [1, CRACK, T.snare], [2, AIR, T.hat]];
  const past = new Float32Array(KEEP * COLS), when = new Float64Array(KEEP).fill(-9), slots = new Int32Array(KEEP), sorter = new Float32Array(KEEP), fresh = new Float32Array(COLS);
  const rows = (n) => Array.from({ length: n }, () => new Float32Array(BANDS.length));
  const level = rows(KEEP), broad = rows(KEEP), news = rows(2), loudest = new Float32Array(BANDS.length), rising = new Uint8Array(BANDS.length);
  const waiting = [], last = [-9, -9, -9], ticks = [], out = [];
  let frame = 0, kickAt = -9, was = 0, clock = 0;
  return (dt, t) => {
    const raw = heard.raw, here = frame % KEEP, ago = (n) => (frame - n + KEEP * 4) % KEEP;
    out.length = 0;
    if (t < was - 0.5) { last.fill(-9); kickAt = -9; ticks.length = 0; waiting.length = 0; }  // (played from further back)
    was = t; clock += dt;
    let held = 0;
    for (let k = 0; k < KEEP; k++) if (k !== here && clock - when[k] < HOLD) slots[held++] = k;
    for (let c = 0; c < COLS; c++) {  // (new: above the middle of the last frames)
      for (let j = 0; j < held; j++) {  // (in order as they come: a few values)
        const v = past[slots[j] * COLS + c];
        let i = j;
        for (; i > 0 && sorter[i - 1] > v; i--) sorter[i] = sorter[i - 1];
        sorter[i] = v;
      }
      fresh[c] = Math.max(raw[c] - (held ? sorter[held >> 1] : 0), 0);
    }
    past.set(raw, here * COLS);
    when[here] = clock;
    const lv = level[here], br = broad[here], nw = news[frame % 2], before = news[(frame + 1) % 2];
    for (let i = 0; i < BANDS.length; i++) {
      const [a, b] = BANDS[i];
      let sum = 0, sumNew = 0, many = 0;
      for (let c = a; c < b; c++) { sum += raw[c]; sumNew += fresh[c]; many += fresh[c] > 0.1 ? 1 : 0; }
      lv[i] = sum / (b - a); nw[i] = sumNew / (b - a); br[i] = many / (b - a);
      loudest[i] = Math.max(lv[i], loudest[i] - dt * 0.03);  // (the band's loud level lately, falling 1.5 dB a second)
    }
    // a band's new sound at its top, a frame ago: a hit's moment (the sound began some 35 ms before), to be made sure
    for (const [lane, band, least] of LANES) {
      if (rising[band] && nw[band] < before[band] && before[band] >= least && t - last[lane] > 0.09) {
        const at = t - dt - LATE, pos = now.beat.pos - (t - at) / now.beat.period, ph = pos - Math.floor(pos);
        const onBeat = now.beat.lock > 0.5 && Math.min(ph, 1 - ph) < 0.1;
        waiting.push({ lane, at: frame - 1, t: at, punch: before[band], wide: broad[ago(1)].slice(), lv: level[ago(1)].slice(), news: before.slice(), onBeat });
        last[lane] = t;
      }
      rising[band] = nw[band] > before[band] ? 1 : 0;
    }
    // made sure a moment on: how far each band has fallen from the hit
    while (waiting.length && clock - when[waiting[0].at % KEEP] >= SURE) {
      const w = waiting.shift(), groove = w.t - kickAt < 2;
      const fall = (band) => lv[band] - Math.max(w.lv[band], level[(w.at + 1) % KEEP][band]);
      let ok = false;
      if (w.lane === 0) {
        const low = w.lv[KICK] - loudest[KICK] >= T.kickLoud && w.lv[KICK] - w.lv[MID] >= T.kickOver && w.wide[KICK] >= T.kickWide;
        ok = low && (fall(BODY) <= T.kickFade || (w.onBeat && w.punch >= T.kickBeat));
        if (ok) kickAt = w.t;
      } else if (w.lane === 1) {
        ok = groove && w.wide[CRACK] >= T.snareWide && w.news[AIR] <= T.snareTop * w.punch && fall(CRACK) <= T.snareFade && fall(BODY) <= T.snareBody;
      } else if (w.news[CRACK] <= T.hatMid * w.punch && fall(AIR) <= T.hatFade) {
        ticks.push(w.t);
        if (ticks.length > 4) ticks.shift();
        const gaps = [1, 2, 3].map((i) => ticks[i] - ticks[i - 1]);
        ok = groove || (ticks.length === 4 && w.t - ticks[0] < 2 && Math.max(...gaps) < 1.25 * Math.min(...gaps));
      }
      if (ok) out.push({ lane: w.lane, t: w.t, v: Math.min(w.punch * 4, 1) });
    }
    frame += 1;
    return out;
  };
}
// the tempo shown, in whole beats a minute: the song's own (the one by its title: its saved feel) unless the kicks keep
// clearly another. Half or double the tempo is the same tempo, and the figure holds within 1.5 beats a minute, so the
// beat's small wobbles do not show. Each frame, with the newest kick's time (or null): what to show (0: nothing yet)
function pace(now) {
  const kicks = [], up = (x) => (x < 80 ? x * 2 : x);  // (kicks on every other beat: the beat is twice as fast)
  const fold = (a, b) => { let r = a / b; while (r > Math.SQRT2) r /= 2; while (r < Math.SQRT1_2) r *= 2; return r; };
  const near = (a, b) => Math.abs(fold(a, b) - 1);
  // (kicks in a pattern that repeats can fit a beat 2/3 to 5/6 of the real one: a tempo that changes rarely lands on that)
  const pattern = (a, b) => [2 / 3, 3 / 4, 4 / 5, 5 / 6, 6 / 5, 5 / 4, 4 / 3].some((q) => Math.abs(fold(a, b) / q - 1) < 0.006);
  let song = null, promised = 0, shown = 0, live = 0, liveAt = -99, last = 0, times = 0;
  // the kicks' beat: the longest one the last three gaps are whole multiples of, then back in time as long as the kicks
  // keep on it, made exact on the way (a line through their times)
  const hear = () => {
    const n = kicks.length, end = kicks[n - 1];
    if (n < 4) return 0;
    let unit = 0;
    for (let i = n - 3; i < n; i++) for (const u of [kicks[i] - kicks[i - 1], (kicks[i] - kicks[i - 1]) / 2]) {
      if (u < 0.25 || u > 1.2 || u <= unit) continue;
      let all = true;
      for (let j = n - 3; j < n; j++) { const r = (kicks[j] - kicks[j - 1]) / u; if (r < 0.5 || Math.abs(r - Math.round(r)) > 0.07) all = false; }
      if (all) unit = u;
    }
    if (!unit) return 0;
    let m = 0, sx = 0, sy = 0, sxx = 0, sxy = 0, misses = 0;
    for (let i = n - 1; i >= 0 && misses < 2; i--) {
      const back = end - kicks[i], k = Math.round(back / unit);
      if (Math.abs(back / unit - k) > 0.1) { misses += 1; continue; }
      m += 1; sx += k; sy += back; sxx += k * k; sxy += k * back;
      if (m >= 3) unit = (m * sxy - sx * sy) / (m * sxx - sx * sx);
    }
    return m >= 4 ? up(60 / unit) : 0;
  };
  return (t, kick) => {
    if (song !== now.song) {
      song = now.song; promised = 0; shown = 0; live = 0; liveAt = -99; kicks.length = 0; last = 0; times = 0;
      const s = song;
      Promise.resolve(s?.saved).then((f) => { if (song === s) promised = f?.bpm || 0; }).catch(() => {});
    }
    if (kick != null && kicks.length && kick < kicks[kicks.length - 1]) kicks.length = 0;  // (played from further back)
    while (kicks.length && t - kicks[0] > 12) kicks.shift();
    if (kick != null) {
      kicks.push(kick);
      const heard = hear();
      times = heard && last && near(heard, last) < 0.02 ? times + 1 : heard ? 1 : 0;  // (a tempo once two readings in a row agree on it)
      last = heard;
      if (times >= 2) { live = heard; liveAt = t; }
    }
    if (t - liveAt > 45) live = 0;  // (no kicks that long: back to the song's own)
    const beat = now.beat, own = promised || now.info?.bpm || (beat.known || beat.lock > 0.4 ? beat.bpm : 0);
    const aim = live && (!own || (near(live, own) >= 0.04 && !pattern(live, own))) ? live : own;
    if (!aim) return (shown = 0);
    if (aim === own && promised) return (shown = Math.round(promised));
    if (!shown || near(aim, shown) >= 0.04) shown = Math.round(aim);
    else if (Math.abs(shown * fold(aim, shown) - shown) > 1.5) shown = Math.round(shown * fold(aim, shown));
    return shown;
  };
}
// the stage's controls on the page: the top line's and the foot's parts, each a box with how much it shows (seen, as
// it fades) and how much room the page leaves it (on). The page makes room as soon as one starts to show, in a moment
// (well before it is clear), and takes the room back only once it is gone. Each frame: the boxes, and the room between
// them (top, bottom) for the page
function chrome(kit) {
  const parts = [...kit.canvas.parentNode.querySelectorAll(".stage-top > *, .stage-foot > *")], range = document.createRange();
  const styles = parts.map((el) => [getComputedStyle(el), getComputedStyle(el.parentNode), el.parentNode.classList.contains("stage-foot")]);
  const boxes = parts.map(() => ({ x: 0, y: 0, w: 0, h: 0, seen: 0, on: 0 })), room = { boxes, top: 0, bottom: 0 };
  return (h, dt) => {
    const base = kit.canvas.getBoundingClientRect();
    room.top = 10; room.bottom = h - 10;
    parts.forEach((el, i) => {
      const box = boxes[i], [own, row, foot] = styles[i], words = el.classList.contains("stage-from");
      if (words) range.selectNodeContents(el);  // (the line of where it plays from: only its words)
      const r = words && !el.textContent.trim() ? null : (words ? range : el).getBoundingClientRect();
      box.seen = r && r.width > 0 && r.height > 0 ? Number(own.opacity) * Number(row.opacity) : 0;
      box.on = follow(box.on, box.seen > 0.02 ? 1 : 0, dt, 0.06);
      if (box.seen) Object.assign(box, { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height });  // (gone: where it was)
      if (box.on < 0.001) return;
      if (foot) room.bottom = Math.min(room.bottom, mix(h - 10, box.y - 10, box.on));
      else room.top = Math.max(room.top, mix(10, box.y + box.h + 6, box.on));
    });
    return room;
  };
}
const BACK = `#version 300 es
precision highp float;
uniform vec2 u_res;
uniform vec3 u_below, u_above, u_tone;
uniform float u_k, u_alarm;
out vec4 o;
void main() {  // near black, a faint grid of 40 points, the corners dimmed
  vec2 uv = gl_FragCoord.xy / u_res, p = gl_FragCoord.xy / u_k;
  vec2 g = abs(fract(p / 40.0 + 0.5) - 0.5) * 40.0;
  float grid = (1.0 - smoothstep(0.0, 0.9, min(g.x, g.y))) * 0.018;
  vec3 c = mix(u_below, u_above, uv.y) * 0.55 + vec3(grid) + u_tone * u_alarm * 0.08;
  o = vec4(c * (1.0 - 0.6 * dot(uv - 0.5, uv - 0.5)), 1.0);
}`;
const FALL = `#version 300 es
precision highp float;
uniform sampler2D u_hist;
uniform vec4 u_box;           // where it is on the sheet: x, y, width, height
uniform float u_head;         // the newest row
uniform vec3 u_tone, u_two, u_hot;
out vec4 o;
void main() {  // the spectrum's last seconds: low notes left, the newest row at the top
  vec2 uv = (gl_FragCoord.xy - u_box.xy) / u_box.zw;
  if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) discard;
  float v = texture(u_hist, vec2(uv.x, fract(u_head - (1.0 - uv.y)))).r;
  // a ramp in the song's colours, each step brighter: quiet black, the first colour dim and full, the second, white hot.
  // (Half of a song's sound is under 0.35, a tenth over 0.7)
  vec3 c = u_tone * 0.25 * smoothstep(0.18, 0.4, v);
  c = mix(c, u_tone * 0.8, smoothstep(0.4, 0.6, v));
  c = mix(c, u_two, smoothstep(0.6, 0.8, v));
  c = mix(c, u_hot, smoothstep(0.82, 0.98, v));
  o = vec4(c * (0.8 + 0.2 * uv.y), 1.0);
}`;
function lab(kit) {
  const { gl, heard, now, pen } = kit, text = overlay(kit), FONT = 'ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace';
  const COLS = heard.wide.length, back = kit.program(FULL, BACK), fall = kit.program(FULL, FALL), ROWS = 180, hist = gl.createTexture(), row = new Float32Array(COLS);
  gl.activeTexture(gl.TEXTURE6);
  gl.bindTexture(gl.TEXTURE_2D, hist);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.R16F, COLS, ROWS, 0, gl.RED, gl.FLOAT, new Float32Array(COLS * ROWS));
  for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.REPEAT]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
  const matrix = new Float32Array(16), peaks = new Float32Array(COLS), heardAt = new Float32Array(600), events = [], lanes = [];
  const traces = Array.from({ length: 3 }, () => new Float32Array(512)), drums = drummer(heard, now), tempo = pace(now), room = chrome(kit);  // (the scope's last three frames)
  const MOODS = ["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"], held = [{ v: -90, at: 0 }, { v: -90, at: 0 }];
  const TICKS = [100, 1000, 10000].map((hz) => Math.log(hz / 20) / Math.log(1000));  // (where 100 Hz, 1 kHz and 10 kHz are on the spectrum)
  const shows = { dial: 0, spectrum: 0, drums: 0, key: 0 };  // (how much each part that may not fit shows)
  let order = MOODS.slice(), sorted = 0, head = 0, rowAt = 0, alarm = 0, lastPart = -1, locked = false, built = 0, song = null, known = null, songAge = 0;
  let rmsL = -90, rmsR = -90, corr = 0, shortTerm = -90;
  const note = (t, what) => { events.unshift({ t, what }); events.length = Math.min(events.length, 4); };
  const clock = (t) => { const m = Math.floor(t / 60), sec = Math.floor(t - 60 * m); return `${m}:${sec < 10 ? "0" : ""}${sec}`; };
  const dim = [0.62, 0.68, 0.76], db = (x) => (x > 1e-6 ? 20 * Math.log10(x) : -90);
  return {
    hide: () => text.hide(),
    draw(f) {
      const { W, H, clock: c } = f, dt = f.real ?? f.dt, { w, h } = text.fit(), g = text.g, k = W / Math.max(w, 1), p = now.palette, t = c.time || 0;
      const beat = now.beat, info = now.info, curves = now.curves, length = info?.length || c.length || 0, accent = p.a, hot = p.hot, warn = p.warm;
      // the song's build, its drop and where in the bar it is (feel.js): read here only
      const build = now.tension, dropped = now.dropped, inBar = beat.inBar;
      // what happened: a new song, a part, a build, the drop, the beat found
      if (song !== now.song) { song = now.song; known = null; songAge = 0; events.length = 0; lastPart = -1; heardAt.fill(0); }
      songAge += dt;
      if (info && known !== info) { known = info; note(t, "Song analyzed"); }  // (the analysis comes a moment after the song)
      if (!info && known !== false && songAge > 2) { known = false; note(t, "Listening by ear"); }
      if (info?.parts && now.part !== lastPart) { if (lastPart >= 0) note(t, `Part ${now.part + 1} of ${info.parts.length}`); lastPart = now.part; }
      if (dropped) { alarm = 1; note(t, "Drop"); }
      if (build > 0.5 && !built) { built = 1; note(t, "Build"); } else if (build < 0.2) built = 0;
      if (beat.lock > 0.6 && !locked) { locked = true; note(t, "Beat locked"); } else if (beat.lock < 0.3) locked = false;
      alarm *= Math.exp(-dt / 0.8);
      // the drums where the sound says they are hit. The newest kick also times the tempo
      let kick = null;
      for (const e of drums(dt, t)) { lanes.push({ t: e.t, lane: e.lane, v: e.v }); if (e.lane === 0) kick = e.t; }
      const bpm = tempo(t, kick);
      // levels and the stereo field from the samples: loudness (RMS), the peaks held half a second, then falling
      let l2 = 0, r2 = 0, lr = 0, pl = 0, pr = 0;
      const n = heard.left.length;
      for (let i = 0; i < n; i++) { const a = heard.left[i], b = heard.right[i]; l2 += a * a; r2 += b * b; lr += a * b; pl = Math.max(pl, Math.abs(a)); pr = Math.max(pr, Math.abs(b)); }
      rmsL = follow(rmsL, db(Math.sqrt(l2 / n)), dt, 0.15); rmsR = follow(rmsR, db(Math.sqrt(r2 / n)), dt, 0.15);
      shortTerm = follow(shortTerm, db(Math.sqrt((l2 + r2) / (2 * n))), dt, 1.5);
      [pl, pr].forEach((x, i) => { const v = db(x); if (v >= held[i].v) Object.assign(held[i], { v, at: f.time }); else if (f.time - held[i].at > 0.5) held[i].v = Math.max(v, held[i].v - dt * 40); });
      corr = follow(corr, l2 * r2 > 1e-12 ? lr / Math.sqrt(l2 * r2) : 0, dt, 0.3);
      if (length && t < length) { const i = Math.floor((t / length) * heardAt.length); heardAt[i] = Math.max(heardAt[i], clamp(heard.peak)); }
      sorted += dt;
      if (beat.barHit || (beat.lock < 0.5 && sorted > 2)) {  // (the moods sorted again on each bar, or each 2 s without a beat, not each frame)
        order = MOODS.slice().sort((a, b) => (now.traits[b] || 0) - (now.traits[a] || 0));
        sorted = 0;
      }
      // the waterfall's newest rows, 30 a second (on a slow frame the same one more than once: its 6 s stay 6 s)
      rowAt = Math.min(rowAt + dt, 0.25);
      if (rowAt > 1 / 30) {
        row.set(heard.wide);
        gl.activeTexture(gl.TEXTURE6);
        gl.bindTexture(gl.TEXTURE_2D, hist);
        for (; rowAt > 1 / 30; rowAt -= 1 / 30) { head = (head + 1) % ROWS; gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, COLS, 1, gl.RED, gl.FLOAT, row); }
      }
      gl.disable(gl.BLEND);
      gl.useProgram(back.p);
      gl.uniform2f(back.at.u_res, W, H);
      gl.uniform1f(back.at.u_k, k);
      gl.uniform3fv(back.at.u_below, p.below); gl.uniform3fv(back.at.u_above, p.above); gl.uniform3fv(back.at.u_tone, warn);
      gl.uniform1f(back.at.u_alarm, alarm);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.enable(gl.BLEND);

      // the layout, in the room the controls leave: three columns over the song's line. Narrower: the dial over the
      // drums, or beside them on a low screen. What does not fit fades out, and back in when the controls rest
      const { boxes, top, bottom } = room(h, dt), wide = w >= 900 && h >= 540, low = !wide && w > 1.3 * h, m = wide ? 32 : 16;
      const lineH = wide ? 60 : low ? 40 : 52, line = { x: m, y: bottom - lineH, w: w - 2 * m, h: lineH }, hb = top + 12, panels = hb + 32, under = line.y - (low ? 28 : 44);
      const css = (cl, a = 1) => `rgba(${Math.round(255 * clamp(cl[0]))},${Math.round(255 * clamp(cl[1]))},${Math.round(255 * clamp(cl[2]))},${a})`;
      const write = (x, y, words, alpha = 0.55, align = "left", size = 11, weight = 400, colour = null, most = 0) => {
        g.font = `${weight} ${size}px ${FONT}`;
        if (most > 0 && g.measureText(words).width > most) {  // (too long for its room: cut, with an ellipsis)
          while (words.length > 1 && g.measureText(`${words}…`).width > most) words = words.slice(0, -1);
          words = `${words.trimEnd()}…`;
        }
        const tw = g.measureText(words).width, x0 = align === "left" ? x : align === "right" ? x - tw : x - tw / 2;
        for (const b of boxes) if (b.seen && x0 < b.x + b.w + 4 && x0 + tw > b.x - 4 && y - size < b.y + b.h + 2 && y + 0.3 * size > b.y - 2) alpha *= clamp(1 - b.seen / 0.05);  // (never over a control)
        if (alpha < 0.01) return;
        g.textAlign = align; g.fillStyle = colour ? css(colour, alpha) : `rgba(200,208,222,${alpha})`; g.fillText(words, x, y);
      };
      const fits = (part, yes) => (shows[part] = follow(shows[part], yes ? 1 : 0, dt, 0.12));  // (out of the way, or back, in a moment)
      const corners = (x, y, bw, bh, a = 1) => {  // (corners only: a frame that does not box things in)
        const q = 7;
        pen.ink(dim, 0.2 * a, 1);
        pen.at(x, y + q, 0).to(x, y, 0).to(x + q, y, 0); pen.at(x + bw - q, y, 0).to(x + bw, y, 0).to(x + bw, y + q, 0);
        pen.at(x, y + bh - q, 0).to(x, y + bh, 0).to(x + q, y + bh, 0); pen.at(x + bw - q, y + bh, 0).to(x + bw, y + bh, 0).to(x + bw, y + bh - q, 0);
      };
      const arc = (x, y, r, a0, a1, steps) => { pen.at(x + Math.sin(a0) * r, y - Math.cos(a0) * r, 0); for (let j = 1; j <= steps; j++) { const a = mix(a0, a1, j / steps); pen.to(x + Math.sin(a) * r, y - Math.cos(a) * r, 0); } };
      const spoke = (x, y, a, r0, r1) => pen.at(x + Math.sin(a) * r0, y - Math.cos(a) * r0, 0).to(x + Math.sin(a) * r1, y - Math.cos(a) * r1, 0);
      // the spectrum, 20 Hz to 20 kHz, with its peaks (a, how much it shows)
      const spectrum = (sp, a) => {
        if (a <= 0.01) return;
        corners(sp.x, sp.y, sp.w, sp.h, a);
        write(sp.x, sp.y - 9, "Spectrum · 20 Hz to 20 kHz", 0.55 * a, "left", 11, 400, null, sp.w);
        const base = sp.y + sp.h - 4, tall = sp.h - 10, step = (sp.w - 8) / COLS;
        for (const at of TICKS) { const x = sp.x + 4 + at * (sp.w - 8); pen.ink(dim, 0.1 * a, 1).at(x, sp.y + 4, 0).to(x, base, 0); }
        for (let i = 0; i < COLS; i++) {
          const v = heard.wide[i], x = sp.x + 4 + (i + 0.5) * step;
          pen.ink(tint(accent, hot, v * v), (0.3 + 0.9 * v) * a, Math.min(1.6, step * 0.7)).at(x, base, 0).to(x, base - v * tall, 0);
          pen.ink(hot, 0.55 * a, 1.2).at(x - 1.3, base - 1 - peaks[i] * tall, 0).to(x + 1.3, base - 1 - peaks[i] * tall, 0);
        }
      };
      for (let i = 0; i < COLS; i++) peaks[i] = heard.wide[i] >= peaks[i] ? heard.wide[i] : Math.max(heard.wide[i], peaks[i] - dt * 0.6);

      // the top line: the genre, an alarm (in the middle, or right on a narrow screen), the beat's lock
      const styles = (info?.styles || []).filter((x) => x[0] !== now.genre).slice(0, wide ? 3 : 1).map((x) => x[0]);
      const ax = wide ? w / 2 : w - m, aa = wide ? "center" : "right", alarmed = alarm > 0.03 || build > 0.35;
      write(m, hb, [now.genre || (now.saved ? "Song" : "Listening by ear"), ...styles].join(" · "), 0.55, "left", 11, 400, null, wide ? w / 2 - m - 90 : alarmed ? 0.55 * (w - 2 * m) : w - 2 * m);
      if (wide) write(w - m, hb, `Beat lock ${Math.round(100 * beat.lock)} %`, 0.45, "right");
      if (alarm > 0.03) write(ax, hb + 2, "Drop", alarm, aa, 15, 600, warn);
      else if (build > 0.35) write(ax, hb + 1, `Build ${Math.round(100 * build)} %`, 0.4 + 0.6 * build, aa, wide ? 13 : 11, 500, warn);

      // the tempo, and under it the dial; the drums (on a narrow screen under the dial, on a low one beside it)
      const side = wide ? clamp(w * 0.22, 230, 340) : 0, big = wide ? 40 : 30, cx = low ? w * 0.26 : w / 2, bpmY = wide ? panels + 26 : hb + 12 + big, dialTop = bpmY + 34;
      const drumBox = wide ? { x: m, y: under - 84, w: side, h: 84 } : low ? { x: w * 0.52, y: under - 76, w: w * 0.48 - m, h: 76 } : { x: m, y: under - 76, w: w - 2 * m, h: 76 };
      const drumsOn = wide ? 1 : fits("drums", drumBox.y - 20 >= (low ? panels - 20 : bpmY + 26));
      let dialRoom = wide ? Math.min(w - 2 * side - 6 * m, under - 16 - dialTop) : low ? Math.min(w * 0.44, under - 8 - dialTop) : Math.min(w - 2 * m, drumBox.y - 28 - dialTop);
      if (!wide) {  // (a spectrum too where there is room: under the dial on a narrow screen, over the drums on a low one)
        const sp = low ? { x: drumBox.x, y: panels, w: drumBox.w, h: Math.min(130, drumBox.y - 28 - panels) } : { x: m, w: w - 2 * m, h: Math.min(150, drumBox.y - 28 - dialTop - (w - 2 * m) - 34) };
        if (!low) { sp.y = drumBox.y - 28 - sp.h; if (sp.h > 50) dialRoom = Math.min(dialRoom, sp.y - 34 - dialTop); }
        spectrum(sp, fits("spectrum", sp.h > 50) * clamp(sp.h / 50));
      }
      const R = Math.max(dialRoom / 2 / 1.28, 1), cy = dialTop + dialRoom / 2, dialOn = fits("dial", R >= 36);
      write(cx, bpmY, bpm ? String(bpm) : "–", 0.95, "center", big, 300, hot);
      const cam = camelot(info?.key), sure = beat.known || beat.lock > 0.4;
      const first = beat.down != null ? Math.round((beat.down - beat.anchor) / beat.period) : 0, bar = Math.max(1, Math.floor((beat.count - first) / beat.bar) + 1);
      const said = [bpm ? "BPM" : "Finding the beat", bpm && sure ? `bar ${bar} · beat ${inBar + 1} of ${beat.bar}` : "", bpm && cam ? `${cam[0]}${cam[1]}` : ""];
      write(cx, bpmY + 20, said.filter(Boolean).join(" · "), 0.55, "center", 11, 400, null, wide ? w - 2 * side - 4 * m : low ? w * 0.48 - m : w - 2 * m);
      if (dialOn > 0) {  // (the dial: left out where there is no room for it)
        const ink = (colour, a, width) => pen.ink(colour, a * dialOn, width);
        if (curves?.energy?.length && length) {  // the whole song's energy around the dial, its parts, the playhead
          const e = curves.energy, N = Math.min(e.length, 300), at = clamp(t / length);
          for (let i = 0; i <= N; i++) {
            const f2 = i / N, v = e[Math.min(Math.floor(f2 * (e.length - 1)), e.length - 1)] / 255, a = f2 * TAU, r = R * (1.02 + 0.18 * v);
            if (i) ink(f2 <= at ? accent : dim, f2 <= at ? 0.9 : 0.22, 1.3).to(cx + Math.sin(a) * r, cy - Math.cos(a) * r, 0); else pen.at(cx, cy - r, 0);
          }
          for (const [s] of info.parts) { ink(dim, 0.4, 1); spoke(cx, cy, (s / length) * TAU, R * 0.97, R * 1.24); }
          ink(hot, 1.2, 1.6); spoke(cx, cy, at * TAU, R * 0.9, R * 1.27);
        } else { ink(dim, 0.28, 1); arc(cx, cy, R, 0, TAU, 96); }
        for (let i = 0; i < 60; i++) { const long = i % 5 === 0; ink(dim, long ? 0.38 : 0.16, 1); spoke(cx, cy, (i / 60) * TAU, R * 0.92, R * (long ? 0.86 : 0.895)); }
        const steps = 4 * beat.bar, step = Math.floor(((inBar + clamp(beat.pos - Math.floor(beat.pos))) / beat.bar) * steps) % steps;
        for (let i = 0; i < steps; i++) {  // the bar's sixteen steps, the one now lit
          const on = i === step && beat.lock > 0.3, down = i % 4 === 0;
          ink(on ? (down ? hot : accent) : dim, on ? 1.4 : down ? 0.34 : 0.14, on ? 3 : 2);
          arc(cx, cy, R * 0.78, (i / steps) * TAU + 0.03, ((i + 1) / steps) * TAU - 0.03, 4);
        }
        // the stereo field (a goniometer: the middle up, the sides across). A quick stroke is dim, as on a scope
        const scope = traces.pop();
        for (let i = 0; i < 256; i++) { const a = heard.left[i * 2] || 0, b = heard.right[i * 2] || 0; scope[2 * i] = (b - a) * 0.7071; scope[2 * i + 1] = (a + b) * 0.7071; }
        traces.unshift(scope);
        const gain = (R * 0.6) / Math.max(0.2, Math.max(pl, pr) * 1.1);
        traces.forEach((tr, j) => {
          for (let i = 1; i < 256; i++) {
            const x0 = cx + tr[2 * i - 2] * gain, y0 = cy - tr[2 * i - 1] * gain, x1 = cx + tr[2 * i] * gain, y1 = cy - tr[2 * i + 1] * gain, d = Math.hypot(x1 - x0, y1 - y0);
            ink(j ? accent : hot, clamp(6 / (d + 2)) * (j ? 0.5 / j : 1.1), 1.2).at(x0, y0, 0).to(x1, y1, 0);
          }
        });
        ink(dim, 0.12, 1).at(cx - R * 0.6, cy, 0).to(cx + R * 0.6, cy, 0).at(cx, cy - R * 0.6, 0).to(cx, cy + R * 0.6, 0);
        write(cx, cy - R * 0.64, "M", 0.3 * dialOn, "center", 10); write(cx - R * 0.66, cy + 4, "L", 0.3 * dialOn, "center", 10); write(cx + R * 0.66, cy + 4, "R", 0.3 * dialOn, "center", 10);
      }
      // what happened, in one line over the song's line (not on a low screen)
      if (events.length && !low) {
        const words = events.slice().reverse().map((e) => `${clock(e.t)} ${e.what}`).slice(wide ? 0 : -2).join("   ·   ");
        write(w / 2, line.y - 27, words, 0.5, "center", 11, 400, null, w - 2 * m);
      }

      // the song's line: what has been heard, its energy over the whole length, the parts, the playhead
      corners(line.x, line.y, line.w, line.h);
      write(line.x, line.y - 9, `Song · ${clock(t)} of ${clock(length)}`);
      if (wide) write(line.x + line.w, line.y - 9, "Heard · energy · parts", 0.4, "right");
      if (length) {
        const at = clamp(t / length), midY = line.y + line.h / 2, N = Math.min(heardAt.length, Math.floor(line.w / 2));
        for (let i = 0; i < N; i++) {
          const v = heardAt[Math.floor((i / N) * heardAt.length)];
          if (v > 0.01) { const x = line.x + ((i + 0.5) / N) * line.w, hgt = v * (line.h / 2 - 4); pen.ink(accent, 0.35 + 0.35 * v, 1.2).at(x, midY - hgt, 0).to(x, midY + hgt, 0); }
        }
        if (curves?.energy?.length) {
          const e = curves.energy, M = Math.min(e.length, Math.floor(line.w / 3));
          for (let i = 0; i <= M; i++) {
            const f2 = i / M, v = e[Math.min(Math.floor(f2 * (e.length - 1)), e.length - 1)] / 255, x = line.x + f2 * line.w, y = line.y + line.h - 3 - v * (line.h - 6);
            if (i) pen.ink(hot, f2 <= at ? 0.6 : 0.25, 1.2).to(x, y, 0); else pen.at(x, y, 0);
          }
        }
        for (const [s] of info?.parts || []) { const x = line.x + (s / length) * line.w; pen.ink(dim, 0.3, 1).at(x, line.y + 2, 0).to(x, line.y + line.h - 2, 0); }
        const x = line.x + at * line.w;
        pen.ink(hot, 1.3, 1.5).at(x, line.y - 3, 0).to(x, line.y + line.h + 3, 0);
      }

      // the drums: 2 bars on the beat grid, the newest at the right edge
      const span = (beat.period || 0.5) * 2 * beat.bar;
      for (let i = lanes.length - 1; i >= 0; i--) if (t - lanes[i].t > span || lanes[i].t > t + 1) lanes.splice(i, 1);
      if (drumsOn > 0) {
        const d = drumBox, lx = d.x + 58, lw = d.w - 62;  // (the lanes, after their names)
        corners(d.x, d.y, d.w, d.h, drumsOn);
        write(d.x, d.y - 9, "Drums · 2 bars", 0.55 * drumsOn);
        if (beat.lock > 0.3) for (let b = Math.ceil((t - span - beat.anchor) / beat.period); ; b++) {
          const bt = beat.anchor + b * beat.period, x = lx + lw * (1 - (t - bt) / span);
          if (bt > t) break;
          pen.ink(dim, (beat.down != null && Math.round((bt - beat.down) / beat.period) % beat.bar === 0 ? 0.32 : 0.1) * drumsOn, 1).at(x, d.y + 4, 0).to(x, d.y + d.h - 4, 0);
        }
        const gap = (d.h - 6) / 3;
        ["Kick", "Snare", "Hi-hat"].forEach((name, i) => write(d.x + 6, d.y + 3 + gap * (i + 0.5) + 4, name, 0.35 * drumsOn));
        for (const e of lanes) {
          const x = lx + lw * (1 - (t - e.t) / span), y = d.y + 3 + gap * (e.lane + 0.5), fresh = Math.exp(-(t - e.t) * 3);
          pen.ink(e.lane === 0 ? hot : e.lane === 1 ? accent : p.b, (0.45 + 0.9 * fresh) * drumsOn, 2).at(x, y - 8 * e.v, 0).to(x, y + 8 * e.v, 0);
        }
      }

      if (wide) {
        // left: the spectrum with its peaks, and its last seconds as a waterfall
        const sp = { x: m, y: panels, w: side, h: clamp((under - panels) * 0.3, 96, 150) }, wf = { x: m, y: sp.y + sp.h + 34, w: side };
        wf.h = drumBox.y - 34 - wf.y;
        spectrum(sp, 1);
        if (wf.h > 36) {
          corners(wf.x, wf.y, wf.w, wf.h);
          write(wf.x, wf.y - 9, "Waterfall · 6 s");
          kit.flush(lineView(matrix, w, h), W, H);
          gl.useProgram(fall.p);
          gl.activeTexture(gl.TEXTURE6);
          gl.bindTexture(gl.TEXTURE_2D, hist);
          gl.uniform1i(fall.at.u_hist, 6);
          gl.uniform4f(fall.at.u_box, (wf.x + 2) * k, H - (wf.y + wf.h - 2) * k, (wf.w - 4) * k, (wf.h - 4) * k);
          gl.uniform1f(fall.at.u_head, (head + 0.5) / ROWS);
          gl.uniform3fv(fall.at.u_tone, accent); gl.uniform3fv(fall.at.u_two, p.b); gl.uniform3fv(fall.at.u_hot, hot);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
        // right: the moods (now, and a mark for the whole song), the key, the levels
        const rx = w - m - side, meter = (y, name, v, colour, value, mark = null, from = 0, a = 1) => {
          const x0 = rx + 84, x1 = rx + side - 52;
          write(rx + 4, y + 4, name, 0.45 * a);
          pen.ink(dim, 0.14 * a, 1).at(x0, y, 0).to(x1, y, 0);
          pen.ink(colour, 0.95 * a, 2.4).at(mix(x0, x1, clamp(Math.min(from, v))), y, 0).to(mix(x0, x1, clamp(Math.max(from, v))), y, 0);
          if (mark != null) { const xm = mix(x0, x1, clamp(mark)); pen.ink(hot, 0.7 * a, 1.2).at(xm, y - 5, 0).to(xm, y + 5, 0); }
          write(rx + side - 4, y + 4, value, 0.75 * a, "right");
        };
        const moodY = panels, keyY = moodY + 7 * 16 + 40, levelY = keyY + 96 + 40, keyOn = fits("key", keyY + 96 <= under);
        write(rx, moodY - 9, "Mood · now and the song");
        corners(rx, moodY, side, 7 * 16 + 8);
        order.forEach((name, i) => meter(moodY + 14 + i * 16, name[0].toUpperCase() + name.slice(1), now.traits[name] || 0, accent, `${Math.round(100 * (now.traits[name] || 0))} %`, info?.moods?.[name]));
        if (keyOn > 0) {
          write(rx, keyY - 9, "Key · Camelot wheel", 0.55 * keyOn);
          corners(rx, keyY, side, 96, keyOn);
          const kr = 38, kx = rx + 12 + kr, ky = keyY + 48;
          for (let i = 0; i < 12; i++) for (const ring of ["B", "A"]) {
            const num = i + 1, a0 = ((num % 12) / 12) * TAU - TAU / 24 + 0.03, r = ring === "B" ? kr : kr * 0.68;
            const hit = cam && cam[0] === num && cam[1] === ring, near = cam && !hit && ((cam[1] === ring && (Math.abs(cam[0] - num) === 1 || Math.abs(cam[0] - num) === 11)) || (cam[0] === num && cam[1] !== ring));
            pen.ink(hit ? hot : near ? accent : dim, (hit ? 1.4 : near ? 0.7 : 0.18) * keyOn, hit ? 3.2 : 2);
            arc(kx, ky, r, a0, a0 + TAU / 12 - 0.06, 3);
          }
          write(kx + kr + 18, ky - 4, cam ? `${cam[0]}${cam[1]}` : "–", 0.95 * keyOn, "left", 24, 300, hot);
          write(kx + kr + 18, ky + 14, info?.key || "No key yet", 0.55 * keyOn);
          if (cam) {
            const nb = (x) => ((x + 11) % 12) + 1;
            write(kx + kr + 18, ky + 30, `Mixes with ${nb(cam[0] - 1)}${cam[1]} · ${nb(cam[0] + 1)}${cam[1]} · ${cam[0]}${cam[1] === "A" ? "B" : "A"}`, 0.4 * keyOn, "left", 11, 400, null, rx + side - 4 - (kx + kr + 18));
          }
        }
        const rows = Math.max(0, Math.min(6, Math.floor((under - levelY - 8) / 17)));
        if (rows >= 3) {
          write(rx, levelY - 9, "Levels");
          corners(rx, levelY, side, rows * 17 + 6);
          const dbBar = (v) => clamp((v + 48) / 48), list = [
            ["Left", dbBar(rmsL), accent, `${Math.max(rmsL, -90).toFixed(0)} dB`, dbBar(held[0].v)],
            ["Right", dbBar(rmsR), accent, `${Math.max(rmsR, -90).toFixed(0)} dB`, dbBar(held[1].v)],
            ["Stereo", 0.5 + 0.5 * corr, corr < 0 ? warn : p.b, corr.toFixed(2), null, 0.5],
            ["Last 3 s", dbBar(shortTerm), accent, `${Math.max(shortTerm, -90).toFixed(0)} dB`],
            ["Strength", now.intensity, hot, `${Math.round(100 * now.intensity)} %`],
            ["Build", build, warn, `${Math.round(100 * build)} %`],
          ];
          list.slice(0, rows).forEach(([name, v, colour, value, mark, from], i) => meter(levelY + 13 + i * 17, name, v, colour, value, mark, from || 0));
        }
      }
      kit.flush(lineView(matrix, w, h), W, H);
      return 0.75 + 0.5 * alarm;
    },
  };
}
// points of the page (x right, y down) to the pen's lines (at depth 7 a line has the width it is given, and full light)
const lineView = (m, w, h) => { m.fill(0); m[0] = 14 / w; m[5] = -14 / h; m[12] = -7; m[13] = 7; m[15] = 7; return m; };

export const THEMES = { pulse, lab };
