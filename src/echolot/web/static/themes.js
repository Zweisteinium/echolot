// Themes for the stage: whole other scenes instead of the fountain, hearing the same sound and feel, with the same
// glow.
// - fluid: ink in water clocked by the beat
// - lab: the song as a desk of instruments

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));

const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;

// text and figures over the drawing (2D canvas, for crisp type)
function overlay(kit) {
  let layer = kit.canvas.parentNode.querySelector(".stage-layer");
  if (!layer) {
    layer = Object.assign(document.createElement("canvas"), { className: "stage-canvas stage-layer" });
    layer.setAttribute("aria-hidden", "true");
    kit.canvas.after(layer);
  }
  const g = layer.getContext("2d");
  return {
    g,
    fit() {  // (shown first: a hidden layer measures 0)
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

// the window in device pixels, at most `most` on the short side: for sheets that keep their content while the drawing's
// size follows the frame rate
const windowed = (kit, most) => {
  const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.max(kit.canvas.clientWidth, 1) * dpr, h = Math.max(kit.canvas.clientHeight, 1) * dpr, by = Math.min(1, most / Math.min(w, h));
  return [Math.round(w * by), Math.round(h * by)];
};
// a sheet to draw into and read from (light past full where the card can hold it)
function sheet(kit, filter) {
  const { gl } = kit, s = { texture: gl.createTexture(), buffer: gl.createFramebuffer(), w: 0, h: 0 };
  s.size = (w, h) => {
    if (s.w === w && s.h === h) return s;
    Object.assign(s, { w, h });
    gl.activeTexture(gl.TEXTURE5);
    gl.bindTexture(gl.TEXTURE_2D, s.texture);
    if (kit.wide()) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, filter], [gl.TEXTURE_MAG_FILTER, filter], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.bindFramebuffer(gl.FRAMEBUFFER, s.buffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, s.texture, 0);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    return s;
  };
  return s;
}
// ---- fluid: a real flow simulation (Jos Stam's "Stable Fluids"), laid out as the ear hears, low to high. Kicks heave
// up from the floor over the bass's swell, snares and claps sweep in from both sides, held notes are two currents left
// and right, the melody is a pen whose height is its pitch, hi-hats are flecks along the top. A push lasts a moment
// and swells and ebbs, so the water answers at once and never jerks. A build draws in, the drop bursts, quiet stills it
const SIM = 128, MOST = 16;
const EARLY = 0.035, RISE = 0.11;  // (early: the beat's clock runs behind the sound, seconds. rise: how long before its beat the water surges)
const SPLAT = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_size, u_scale;   // (scale: from the sheet's parts to the short side's)
uniform int u_n;
uniform vec4 u_at[${MOST}];
uniform vec3 u_add[${MOST}];
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  vec3 c = texture(u_src, uv).rgb;
  for (int i = 0; i < ${MOST}; i++) {
    if (i >= u_n) break;
    vec2 d = (uv - u_at[i].xy) * u_scale;
    c += u_add[i] * exp(-dot(d, d) / u_at[i].z);
  }
  o = vec4(c, 1.0);
}`;
const STIR = `#version 300 es
precision highp float;
uniform sampler2D u_vel;
uniform vec2 u_size, u_scale;
uniform vec4 u_field;
uniform float u_dt;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, p = (uv - u_field.zw) * u_scale;
  float r = length(p) + 1e-3, near = exp(-r * r * 3.0);
  vec2 v = texture(u_vel, uv).xy + u_dt * near * (u_field.x * vec2(-p.y, p.x) / r - u_field.y * p / r) * ${SIM}.0;
  o = vec4(v, 0.0, 1.0);
}`;
const CURL = `#version 300 es
precision highp float;
uniform sampler2D u_vel;
uniform vec2 u_size;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  float l = texture(u_vel, uv - vec2(e.x, 0)).y, r = texture(u_vel, uv + vec2(e.x, 0)).y;
  float b = texture(u_vel, uv - vec2(0, e.y)).x, t = texture(u_vel, uv + vec2(0, e.y)).x;
  o = vec4(0.5 * (r - l - t + b), 0.0, 0.0, 1.0);
}`;
const SWIRL = `#version 300 es
precision highp float;
uniform sampler2D u_vel, u_curl;
uniform vec2 u_size;
uniform float u_curlBy, u_dt;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  float l = texture(u_curl, uv - vec2(e.x, 0)).x, r = texture(u_curl, uv + vec2(e.x, 0)).x;
  float b = texture(u_curl, uv - vec2(0, e.y)).x, t = texture(u_curl, uv + vec2(0, e.y)).x, c = texture(u_curl, uv).x;
  vec2 f = 0.5 * vec2(abs(t) - abs(b), abs(r) - abs(l));
  f = f / (length(f) + 1e-4) * u_curlBy * c;
  f.y = -f.y;
  vec2 v = texture(u_vel, uv).xy + f * u_dt;
  o = vec4(clamp(v, -1000.0, 1000.0), 0.0, 1.0);
}`;
const SPREAD = `#version 300 es
precision highp float;
uniform sampler2D u_vel;
uniform vec2 u_size;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  vec2 c = texture(u_vel, uv).xy;
  float l = texture(u_vel, uv - vec2(e.x, 0)).x, r = texture(u_vel, uv + vec2(e.x, 0)).x;
  float b = texture(u_vel, uv - vec2(0, e.y)).y, t = texture(u_vel, uv + vec2(0, e.y)).y;
  if (uv.x - e.x < 0.0) l = -c.x;
  if (uv.x + e.x > 1.0) r = -c.x;
  if (uv.y - e.y < 0.0) b = -c.y;
  if (uv.y + e.y > 1.0) t = -c.y;
  o = vec4(0.5 * (r - l + t - b), 0.0, 0.0, 1.0);
}`;
// two rounds of the water's pressure in one pass (keep: how much of the last frame's to begin with)
const PRESS = `#version 300 es
precision highp float;
uniform sampler2D u_p, u_div;
uniform vec2 u_size;
uniform float u_keep;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size, x = vec2(e.x, 0), y = vec2(0, e.y), d = vec2(e.x, -e.y);
  float far = texture(u_p, uv - 2.0 * x).x + texture(u_p, uv + 2.0 * x).x + texture(u_p, uv - 2.0 * y).x + texture(u_p, uv + 2.0 * y).x;
  float across = texture(u_p, uv - e).x + texture(u_p, uv + e).x + texture(u_p, uv - d).x + texture(u_p, uv + d).x;
  float out_ = texture(u_div, uv - x).x + texture(u_div, uv + x).x + texture(u_div, uv - y).x + texture(u_div, uv + y).x + 4.0 * texture(u_div, uv).x;
  o = vec4((u_keep * (far + 2.0 * across + 4.0 * texture(u_p, uv).x) - out_) / 16.0, 0.0, 0.0, 1.0);
}`;
const SETTLE = `#version 300 es
precision highp float;
uniform sampler2D u_p, u_vel;
uniform vec2 u_size;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  float l = texture(u_p, uv - vec2(e.x, 0)).x, r = texture(u_p, uv + vec2(e.x, 0)).x;
  float b = texture(u_p, uv - vec2(0, e.y)).x, t = texture(u_p, uv + vec2(0, e.y)).x;
  o = vec4(texture(u_vel, uv).xy - 0.5 * vec2(r - l, t - b), 0.0, 1.0);
}`;
const CARRY = `#version 300 es
precision highp float;
uniform sampler2D u_vel, u_src;
uniform vec2 u_size, u_cell;
uniform float u_dt, u_fade;
out vec4 o;
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  vec2 from = uv - u_dt * texture(u_vel, uv).xy * u_cell;
  o = vec4(texture(u_src, from).rgb / (1.0 + u_fade * u_dt), 1.0);
}`;
const INK = `#version 300 es
precision highp float;
uniform sampler2D u_dye;
uniform vec2 u_size, u_cell;
uniform vec3 u_below, u_above;
uniform float u_flash;
out vec4 o;
vec3 crisp(vec2 uv) {  // (Catmull-Rom from five smoothed looks: edges stay clear where the ink is drawn larger than it is kept)
  vec2 at = uv / u_cell, mid = floor(at - 0.5) + 0.5, f = at - mid;
  vec2 w0 = f * (-0.5 + f * (1.0 - 0.5 * f)), w1 = 1.0 + f * f * (1.5 * f - 2.5), w2 = f * (0.5 + f * (2.0 - 1.5 * f)), w3 = f * f * (0.5 * f - 0.5);
  vec2 w = w1 + w2, a = (mid - 1.0) * u_cell, b = (mid + w2 / w) * u_cell, c = (mid + 2.0) * u_cell;
  vec4 sum = vec4(texture(u_dye, b).rgb, 1.0) * w.x * w.y;
  sum += vec4(texture(u_dye, vec2(b.x, a.y)).rgb, 1.0) * w.x * w0.y + vec4(texture(u_dye, vec2(b.x, c.y)).rgb, 1.0) * w.x * w3.y;
  sum += vec4(texture(u_dye, vec2(a.x, b.y)).rgb, 1.0) * w0.x * w.y + vec4(texture(u_dye, vec2(c.x, b.y)).rgb, 1.0) * w3.x * w.y;
  return max(sum.rgb / sum.a, 0.0);
}
void main() {
  vec2 uv = gl_FragCoord.xy / u_size;
  vec3 c = crisp(uv);
  float l = length(texture(u_dye, uv - vec2(u_cell.x, 0)).rgb), r = length(texture(u_dye, uv + vec2(u_cell.x, 0)).rgb);
  float b = length(texture(u_dye, uv - vec2(0, u_cell.y)).rgb), t = length(texture(u_dye, uv + vec2(0, u_cell.y)).rgb);
  vec3 n = normalize(vec3(r - l, t - b, length(u_cell) * 40.0));
  c *= clamp(dot(n, normalize(vec3(-0.3, 0.5, 1.0))) + 0.35, 0.55, 1.15);
  c = 1.15 * c / (1.0 + 0.45 * max(max(c.r, c.g), c.b));
  float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  o = vec4(mix(u_below, u_above, uv.y) * 1.4 + c * (1.0 + u_flash) + grain / 255.0, 1.0);
}`;
function fluid(kit) {
  const { gl, heard, now } = kit;
  if (!kit.wide()) throw new Error("fluid needs sheets that hold light past full");
  const pair = () => ({
    a: sheet(kit, gl.LINEAR), b: sheet(kit, gl.LINEAR),
    size(w, h) {  // (another size, as while the window is dragged: what is there is stretched into it)
      if (this.a.w === w && this.a.h === h) return;
      this.b.size(w, h);
      if (this.a.w) { run(P.carry, this.b, { u_vel: this.a, u_src: this.a }, (u) => { gl.uniform1f(u.u_dt, 0); gl.uniform1f(u.u_fade, 0); }); this.swap(); }
      this.a.size(w, h); this.b.size(w, h);
    },
    swap() { [this.a, this.b] = [this.b, this.a]; },
  });
  const P = Object.fromEntries(Object.entries({ splat: SPLAT, stir: STIR, curl: CURL, swirl: SWIRL, spread: SPREAD, press: PRESS, settle: SETTLE, carry: CARRY, ink: INK }).map(([k, v]) => [k, kit.program(FULL, v)]));
  const vel = pair(), dye = pair(), press = pair(), div = sheet(kit, gl.NEAREST), curl = sheet(kit, gl.NEAREST);
  const at = new Float32Array(4 * MOST), add = new Float32Array(3 * MOST), pushes = [], inks = [];
  let jet = Math.random() * TAU, spin = 1, flash = 0, flashed = 0, wander = 0, roll = 0, turn = 0, song = null, sides = [0.5, 0.5], bass = 0, pen = null, strokes = [];
  let x = 0, fallen = 0, count = 0, sure = false, deep = 0.2;
  const small = matchMedia("(pointer: coarse)").matches;  // (a phone: a finer ink would cost too much)
  const smooth = (v) => v * v * (3 - 2 * v), around = (n, by) => ((n % by) + by) % by, wrapped = (d) => d - Math.round(d);
  const run = (prog, to, inputs, set) => {  // one pass over a sheet: its inputs on units 5 onwards
    gl.bindFramebuffer(gl.FRAMEBUFFER, to.buffer);
    gl.viewport(0, 0, to.w, to.h);
    gl.useProgram(prog.p);
    Object.entries(inputs).forEach(([name, from], i) => { gl.activeTexture(gl.TEXTURE5 + i); gl.bindTexture(gl.TEXTURE_2D, from.texture); gl.uniform1i(prog.at[name], 5 + i); });
    gl.uniform2f(prog.at.u_size, to.w, to.h);
    set?.(prog.at);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  const splats = (target, list) => {
    for (let i = 0; i < list.length; i += MOST) {
      const some = list.slice(i, i + MOST);
      some.forEach((q, j) => { at.set([q.x, q.y, q.size * q.size, 0], 4 * j); add.set(q.add, 3 * j); });
      run(P.splat, target.b, { u_src: target.a }, (u) => {
        const short = Math.min(target.a.w, target.a.h);
        gl.uniform2f(u.u_scale, target.a.w / short, target.a.h / short);
        gl.uniform1i(u.u_n, some.length);
        gl.uniform4fv(u.u_at, at);
        gl.uniform3fv(u.u_add, add);
      });
      target.swap();
    }
  };
  const scaled = (c, by) => [c[0] * by, c[1] * by, c[2] * by];
  return {
    hide() { for (const s of [vel.a, vel.b, press.a, press.b, dye.a, dye.b, div, curl]) s.size(1, 1); song = null; },  // (their memory. Back again, it begins with fresh ink)
    draw(f) {
      // (paused, the water moves on slowly and keeps its ink)
      const { W, H, still } = f, spiral = f.spiral ?? 1, dt = Math.min(f.dt, 1 / 30) * (f.clock.paused ? 0.06 : 1), p = now.palette, I = now.intensity, lively = now.lively, aspect = W / H;
      const { speed, swing, lag, hits, glow, detail } = now.temper;  // (the style: a calm one pushes softly and wide, an intense one hard)
      const [sw, sh] = windowed(kit, SIM);
      gl.disable(gl.BLEND);
      vel.size(sw, sh); press.size(sw, sh); div.size(sw, sh); curl.size(sw, sh);
      dye.size(...windowed(kit, small || f.light ? 512 : f.fine > 0.7 ? 1080 : 720));
      const ax = Math.max(aspect, 1), ay = Math.max(1 / aspect, 1), spot = (x, y) => ({ x: 0.5 + x / ax, y: 0.5 + y / ay });
      const push = (x, y, dx, dy, size) => pushes.push({ ...spot(x, y), size, add: [dx * SIM, dy * SIM, 0] });
      const drip = (x, y, colour, size) => inks.push({ ...spot(x, y), size, add: colour });
      // (places in halves of the window: x from -1 at the left to 1, y from -1 at the floor to 1. life: how long a stroke lasts, seconds)
      const hw = ax / 2, hh = ay / 2, stroke = (x, y, dx, dy, size, colour, drop, life = 0.18) => strokes.push({ x: x * hw, y: y * hh, dx, dy, size, colour, drop, life, age: 0 });
      const wide = 0.7 + 0.3 / swing, b = now.beat;
      sure = b.lock > (sure ? 0.35 : 0.5);
      const stride = b.period >= 0.36 ? 1 : b.bar & 1 ? b.bar : 2, period = sure ? b.period * stride : 1.9;
      const first = b.count - b.inBar, pos = (b.pos + EARLY / b.period - first) / stride;
      const rise = Math.min(RISE, 0.2 * period);
      x += (dt * (sure ? clamp(1 + 3 * wrapped(pos - x), 0.4, 1.6) : 1 + 2.5 * heard.kick)) / period;
      const since = around(x + rise / period, 1) * period, slow = 0.4 * period, ebb = (t) => Math.exp(-(t - rise) / slow);
      const surge = Math.max(since < rise ? smooth(since / rise) : ebb(since), ebb(since + period)), usual = (rise / 2 + slow * (1 - Math.exp((rise - period) / slow))) / period;
      deep = follow(deep, (sure ? 0.36 : 0.2) * (1 - 0.6 * now.hush), dt, 1);
      const flowing = dt * speed * (1 - deep + (deep * surge) / usual);
      const live = (0.35 + 0.65 * lively) * still, force = (0.5 + 0.9 * I) * live * swing * (1 - 0.5 * now.hush) * clamp(4 * heard.loud) * (0.6 + 0.4 * hits) * (sure ? 1 : 0.7), ink = 1 + 1.3 * (1 - lively);
      if (song !== now.song) {
        song = now.song;
        for (let i = 0; i < 5; i++) {
          const a = jet + i * 1.3, r = 0.15 + 0.2 * Math.random(), x = Math.cos(a) * r, y = Math.sin(a) * r;
          drip(x, y, scaled(i % 2 ? p.a : p.b, 0.5), 0.09);
          push(x, y, -Math.sin(a) * 1.5, Math.cos(a) * 1.5, 0.08);
        }
      }
      bass = follow(bass, heard.low, dt, heard.low > bass ? 0.04 : 0.7);
      // a kick: the floor heaves, all of it on a bar's first beat, else left and right in turn
      const heave = (hit, all) => {
        const shift = 0.12 * Math.sin(2.4 * fallen), spots = all ? [-0.72, -0.24, 0.24, 0.72] : fallen % 2 ? [-0.62, 0.08] : [-0.08, 0.62];
        for (const at of spots) stroke(at + shift, -0.86, 0.5 * Math.sin(5 * at + fallen), (0.7 + 2.1 * hit) * ay, (0.075 + 0.03 * hit) * wide, scaled(all && Math.abs(at) < 0.5 ? p.b : p.a, ink * (0.1 + 0.6 * hit)), (0.034 + 0.016 * hit) * wide, 0.2);
      };
      // a snare or clap: both sides sweep in at half height, the upper and the lower edge in turn
      const clap = (hit) => {
        const y = 0.05 + 0.2 * spin;
        spin = -spin;
        for (const side of [-1, 1]) stroke(side * 0.9, y, -side * (0.8 + 2.2 * hit), -0.7 * spin * hit, (0.045 + 0.02 * hit) * wide, scaled(p.c, ink * (0.35 + 0.9 * hit)), 0.036 * wide, 0.12);
      };
      const felt = dt && force > 0.03, low = clamp(1.35 * bass - 0.1);
      if (Math.floor(x + rise / period) > fallen) {
        fallen = Math.floor(x + rise / period);
        count = sure ? Math.round(pos) * stride : count + 1;
        const inBar = around(count, b.bar);
        jet += 2.39996;
        if (felt && low) heave(force * low * (sure ? 1 : 0.6), inBar === 0);
        if (felt && !heard.ear && sure && stride === 1 && inBar % 2) clap(0.7 * force);
      }
      if (felt && !sure && heard.beat) heave(0.8 * force, false);
      if (felt) for (const h of heard.hits) if (h.lane === 1) clap(force * h.v);
      // the bass: slow rollers along the floor
      roll += dt * (0.5 + 0.9 * bass) * speed * still;
      if (bass > 0.05) for (const side of [-1, 1]) {
        const way = Math.sin(roll + side), by = bass * (0.4 + 0.6 * lively) * dt;
        push(side * (0.5 + 0.22 * Math.cos(0.6 * roll)) * hw, -0.8 * hh, 9 * way * by, 2.5 * by, 0.1);
        drip(side * (0.5 + 0.22 * Math.cos(0.6 * roll)) * hw, -0.88 * hh, scaled(tint(p.a, p.b, 0.35), 0.8 * ink * by), 0.05);
      }
      // the hi-hats: flecks along the top, on the side that sounds louder (either, for a song much the same on both)
      if (heard.sparked && heard.high > 0.15 && Math.random() < 0.8 * detail) {
        const lean = sides[1] - sides[0], side = Math.abs(lean) > 0.04 ? Math.sign(lean) : Math.random() < 0.5 ? -1 : 1, way = Math.random() < 0.5 ? -1 : 1;
        for (let j = 0, at = side * (0.1 + 0.8 * Math.random()); j < 2; j++) stroke(at + 0.07 * j * way, 0.66 + 0.26 * Math.random(), way * 1.8 * live, -0.6 * live, 0.024, scaled(p.hot, 0.3 + 0.6 * heard.high * live), 0.015, 0.09);
      }
      let l2 = 0, r2 = 0;
      for (let i = 0; i < heard.left.length; i += 4) { l2 += heard.left[i] * heard.left[i]; r2 += heard.right[i] * heard.right[i]; }
      if (!(l2 + r2 >= 0)) l2 = r2 = 0;  // (a broken sample would stay in the water for good)
      const both = l2 + r2 || 1;
      sides = [follow(sides[0], l2 / both, dt, 0.3), follow(sides[1], r2 / both, dt, 0.3)];
      // held notes and the voice's body: a current on each side, as loud as that side
      const sung = clamp(0.6 + 0.6 * (now.traits.voice || 0.5)) * clamp(heard.mid * 2.2), flowed = dt * speed;
      wander += flowed * (0.25 + 1.1 * heard.mid) * still;
      if (sung > 0.03) for (const [side, share] of [[-1, sides[0]], [1, sides[1]]]) {
        const x = side * (0.58 + 0.2 * Math.sin(wander * 0.7 + side)), y = 0.12 + 0.42 * Math.sin(wander * 1.13 + side * 2.1);
        const dx = side * 0.14 * hw * Math.cos(wander * 0.7 + side), dy = 0.47 * hh * Math.cos(wander * 1.13 + side * 2.1), d = Math.hypot(dx, dy) || 1;
        const by = sung * share * 2, flow = 70 * by * (0.5 + 0.7 * lively) * flowed;
        push(x * hw, y * hh, (dx / d) * flow, (dy / d) * flow, 0.035);
        drip(x * hw, y * hh, scaled(tint(p.a, p.b, 0.5 + 0.5 * Math.sin(wander * 0.4)), 1.6 * ink * by * flowed), 0.026);
      }
      // the melody: the pen goes to and fro, as high as the note
      const tune = heard.lead * clamp(3 * heard.loud), high = mix(-0.45, 0.75, clamp((heard.leadAt / heard.leads.length - 0.27) / 0.45));  // (180 Hz to 3 kHz)
      if (tune > 0.08 && dt) {
        const to = { x: 0.8 * Math.sin(wander * 0.55 + 1) * hw, y: high * hh }, was = pen || to, near = 1 - Math.exp(-dt / 0.07);
        pen = { x: mix(was.x, to.x, near), y: mix(was.y, to.y, near) };
        const dx = clamp((pen.x - was.x) / dt, -3, 3), dy = clamp((pen.y - was.y) / dt, -3, 3), by = 14 * tune * flowed * still;
        push(pen.x, pen.y, dx * by, dy * by, 0.03);
        drip(pen.x, pen.y, scaled(p.lead, 9 * tune * flowed), 0.02);
      } else if (tune < 0.03) pen = null;
      if (now.dropped) {
        const d = now.drop;  // (as big as the drop)
        flash = Math.max(flash, d);
        for (let j = 0; j < 7; j++) stroke((j - 3) / 3.4, -0.9, 0, 5 * d * still * swing * ay, 0.09 * wide, scaled(j % 2 ? p.warm : p.hot, 0.8 * d), 0.055 * wide, 0.3);
        for (let j = 0; j < 8; j++) {
          const a = jet + (j * TAU) / 8, cx = Math.cos(a), cy = Math.sin(a);
          stroke(0.12 * cx, 0.1 + 0.12 * cy, cx * 5 * d * still * swing, cy * 5 * d * still * swing, 0.05 * wide, scaled(j % 2 ? p.hot : p.warm, 0.8 * d), 0.035 * wide, 0.24);
        }
      }
      for (const s of strokes) {
        const was = smooth(s.age / s.life);
        s.age = Math.min(s.age + dt, s.life);
        const is = smooth(s.age / s.life), part = is - was, on = 0.05 * is;
        push(s.x + s.dx * on, s.y + s.dy * on, s.dx * part, s.dy * part, s.size);
        drip(s.x + s.dx * on, s.y + s.dy * on, scaled(s.colour, part), s.drop);
      }
      strokes = strokes.filter((s) => s.age < s.life);
      flash *= Math.exp(-dt / 0.35);
      flashed = follow(flashed, flash * Math.min(hits, 1.5), dt, 0.04 * Math.max(lag, 0.75));
      turn = follow(turn, 0.45 * now.tension * still, dt, 0.3 * lag);

      if (pushes.length) splats(vel, pushes.splice(0));
      if (inks.length) splats(dye, inks.splice(0));
      const middle = (u) => gl.uniform2f(u.u_scale, sw / SIM, sh / SIM);
      const calmWater = 0.35 + 1.2 * now.hush + 0.4 * (1 - lively), fade = (0.2 + 0.55 * I + 0.35 * lively) * (1 - 0.5 * now.tension) + 0.4 * now.hush;
      const steps = Math.min(Math.ceil(flowing * 50), 4), step = flowing / steps;  // (smaller steps where it runs fast, else the ink tears)
      for (let n = 0; n < steps; n++) {
        run(P.stir, vel.b, { u_vel: vel.a }, (u) => { middle(u); gl.uniform4f(u.u_field, turn, 0.6 * now.tension * still * spiral, 0.5, 0.5); gl.uniform1f(u.u_dt, step); });
        vel.swap();
        run(P.curl, curl, { u_vel: vel.a });
        run(P.swirl, vel.b, { u_vel: vel.a, u_curl: curl }, (u) => { gl.uniform1f(u.u_curlBy, (3 + 12 * lively * I + 20 * now.drop) * still * (0.5 + 0.5 * speed) * spiral); gl.uniform1f(u.u_dt, step); });  // (spiral: the whirls as strong as asked)
        vel.swap();
        run(P.spread, div, { u_vel: vel.a });
        for (let i = 0; i < (small || f.light ? 7 : 10); i++) { run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, i ? 1 : 0.8)); press.swap(); }
        run(P.settle, vel.b, { u_p: press.a, u_vel: vel.a });
        vel.swap();
        run(P.carry, vel.b, { u_vel: vel.a, u_src: vel.a }, (u) => { gl.uniform2f(u.u_cell, 1 / sw, 1 / sh); gl.uniform1f(u.u_dt, step); gl.uniform1f(u.u_fade, calmWater); });
        vel.swap();
        run(P.carry, dye.b, { u_vel: vel.a, u_src: dye.a }, (u) => { gl.uniform2f(u.u_cell, 1 / sw, 1 / sh); gl.uniform1f(u.u_dt, step); gl.uniform1f(u.u_fade, (fade * dt) / steps / Math.max(step, 1e-6)); });
        dye.swap();
      }
      kit.screen();
      gl.useProgram(P.ink.p);
      gl.activeTexture(gl.TEXTURE5);
      gl.bindTexture(gl.TEXTURE_2D, dye.a.texture);
      gl.uniform1i(P.ink.at.u_dye, 5);
      gl.uniform2f(P.ink.at.u_size, W, H);
      gl.uniform2f(P.ink.at.u_cell, 1 / dye.a.w, 1 / dye.a.h);
      gl.uniform3fv(P.ink.at.u_below, p.below); gl.uniform3fv(P.ink.at.u_above, p.above);
      gl.uniform1f(P.ink.at.u_flash, 0.8 * flashed + 0.08 * live * (surge - usual));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return (0.55 + 0.5 * flashed + 0.2 * I) * glow;
    },
  };
}
const tint = (a, b, f) => [mix(a[0], b[0], f), mix(a[1], b[1], f), mix(a[2], b[2], f)];

// ---- lab: instruments in thin lines and small type, one accent (the song's colour) and one alarm (a build, the drop).
// It keeps clear of the stage's controls while they show
const PITCH = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };
const camelot = (key) => {  // "G minor" → [6, "A"]: the wheel DJs mix by (neighbours sound well together)
  const m = /^([A-G][#b]?)\s+(major|minor)$/i.exec(key || "");
  if (!m || PITCH[m[1]] == null) return null;
  const minor = m[2].toLowerCase() === "minor", major = minor ? (PITCH[m[1]] + 3) % 12 : PITCH[m[1]];
  return [((major * 7 + 8) % 12) || 12, minor ? "A" : "B"];
};
// the tempo shown: the song's saved one unless the beat heard is clearly another for a while. Half or double counts as
// the same. It holds within 1.5 BPM, but not for long on a neighbour of what is heard
function pace(now) {
  const fold = (a, b) => { let r = a / b; while (r > Math.SQRT2) r /= 2; while (r < Math.SQRT1_2) r *= 2; return r; };
  let song = null, promised = 0, shown = 0, other = 0, off = 0;
  return (dt) => {
    if (song !== now.song) {
      song = now.song; promised = 0; shown = 0; other = 0; off = 0;
      const s = song;
      Promise.resolve(s?.saved).then((f) => { if (song === s) promised = f?.bpm || 0; }).catch(() => {});
    }
    const { bpm, lock } = now.beat, heard = lock > 0.6 ? bpm : 0;
    if (heard) other = promised && Math.abs(fold(heard, promised) - 1) > 0.04 ? other + dt : 0;
    if (promised && other < 8) return (shown = Math.round(promised));
    const by = heard && shown ? Math.abs(shown * fold(heard, shown) - shown) : 0;
    off = by > 0.6 ? off + dt : 0;
    if (heard && (!shown || by > 1.5 || off > 3)) shown = Math.round(shown ? (Math.abs(fold(heard, shown) - 1) < 0.04 ? shown * fold(heard, shown) : heard) : heard);
    return shown;
  };
}
// the stage's controls: each a box with how visible (seen) and whether the page leaves it room (on). The page makes
// room as soon as one starts to show and takes it back once gone
function chrome(kit) {
  const parts = [...kit.canvas.parentNode.querySelectorAll(".stage-top > *, .stage-foot > *")], range = document.createRange();
  const styles = parts.map((el) => [getComputedStyle(el), getComputedStyle(el.parentNode), el.parentNode.classList.contains("stage-foot")]);
  const boxes = parts.map(() => ({ x: 0, y: 0, w: 0, h: 0, seen: 0, on: 0 })), room = { boxes, top: 0, bottom: 0 };
  return (h, dt) => {
    const base = kit.canvas.getBoundingClientRect();
    room.top = 10; room.bottom = h - 10;
    parts.forEach((el, i) => {
      const box = boxes[i], [own, row, foot] = styles[i], words = el.classList.contains("stage-from");
      if (words) range.selectNodeContents(el);
      const r = words && !el.textContent.trim() ? null : (words ? range : el).getBoundingClientRect();
      box.seen = r && r.width > 0 && r.height > 0 ? Number(own.opacity) * Number(row.opacity) : 0;
      box.on = follow(box.on, box.seen > 0.02 ? 1 : 0, dt, 0.06);
      if (box.seen) Object.assign(box, { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height });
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
uniform float u_head, u_rows;  // (rows: from the newest row's middle to the oldest's, else the newest shows again at the foot)
uniform vec3 u_tone, u_two, u_hot;
out vec4 o;
void main() {  // the spectrum's last seconds: low notes left, the newest row at the top
  vec2 uv = (gl_FragCoord.xy - u_box.xy) / u_box.zw;
  if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) discard;
  float v = texture(u_hist, vec2(uv.x, fract(u_head - (1.0 - uv.y) * u_rows))).r;
  // ramp in the song's colours, quiet black to white hot (half of a song's sound is under 0.35, a tenth over 0.7)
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
  const traces = Array.from({ length: 3 }, () => new Float32Array(512)), tempo = pace(now), room = chrome(kit);
  const MOODS = ["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"], held = [{ v: -90, at: 0 }, { v: -90, at: 0 }];
  const TICKS = [100, 1000, 10000].map((hz) => Math.log(hz / 20) / Math.log(1000));
  const shows = { tempo: 0, said: 0, dial: 0, spectrum: 0, drums: 0, key: 0 };
  let order = MOODS.slice(), sorted = 0, heardTo = 0, head = 0, rowAt = 0, alarm = 0, lastPart = -1, locked = false, counted = false, numbered = false, built = 0, song = null, known = null, songAge = 0;
  let powerL = 0, powerR = 0, corr = 0, readAt = 9;
  const lately = [], read = {};
  const note = (t, what) => { if (events[0]?.what === what && Math.abs(t - events[0].t) < 10) return; events.unshift({ t, what }); events.length = Math.min(events.length, 4); };
  const clock = (t) => { const m = Math.floor(t / 60), sec = Math.floor(t - 60 * m); return `${m}:${sec < 10 ? "0" : ""}${sec}`; };
  const dim = [0.62, 0.68, 0.76], db = (x) => (x > 1e-6 ? 20 * Math.log10(x) : -90);
  return {
    hide: () => text.hide(),
    draw(f) {
      const { W, H, clock: c } = f, dt = f.real ?? f.dt, { w, h } = text.fit(), g = text.g, k = W / Math.max(w, 1), p = now.palette, t = c.time || 0;
      const beat = now.beat, info = now.info, curves = now.curves, length = info?.length || c.length || 0, accent = p.a, hot = p.hot, warn = p.warm;
      // the song's build, its drop and where in the bar it is (feel.js): read here only
      const build = now.tension, dropped = now.dropped;
      // (the beat as it sounds: the clock runs a little behind. Only while the ear knows it)
      const pos = beat.pos + beat.late / beat.period, first = beat.down != null ? Math.round((beat.down - beat.anchor) / beat.period) : 0;
      const sure = beat.lock > (counted ? 0.4 : 0.6), placed = sure && beat.placed > (numbered ? 0.4 : 0.6), inBar = (((Math.floor(pos) - first) % beat.bar) + beat.bar) % beat.bar;
      counted = sure; numbered = placed;
      // what happened: a new song, a part, a build, the drop, the beat found
      if (song !== now.song) { song = now.song; known = null; songAge = 0; events.length = 0; lastPart = -1; heardAt.fill(0); }
      songAge += dt;
      if (info && known !== info) { known = info; note(t, "Song analyzed"); }
      if (!info && known !== false && songAge > 2) { known = false; note(t, "Listening by ear"); }
      if (info?.parts && now.part !== lastPart) { if (lastPart >= 0) note(t, `Part ${now.part + 1} of ${info.parts.length}`); lastPart = now.part; }
      if (dropped) { alarm = 1; note(t, "Drop"); }
      if (build > 0.5 && !built) { built = 1; note(t, "Build"); } else if (build < 0.2) built = 0;
      if (beat.lock > 0.6 && !locked) { locked = true; note(t, "Beat locked"); } else if (beat.lock < 0.3) locked = false;
      alarm *= Math.exp(-dt / 0.8);
      for (const e of heard.hits) lanes.push({ t: e.t, lane: e.lane, v: e.v });
      const bpm = tempo(dt);
      // levels and the stereo field from the samples: loudness (RMS), the peaks held half a second, then falling
      let l2 = 0, r2 = 0, lr = 0, pl = 0, pr = 0;
      const n = heard.left.length;
      for (let i = 0; i < n; i++) { const a = heard.left[i], b = heard.right[i]; l2 += a * a; r2 += b * b; lr += a * b; pl = Math.max(pl, Math.abs(a)); pr = Math.max(pr, Math.abs(b)); }
      if (!(l2 + r2 >= 0)) l2 = r2 = 0;  // (a broken sample)
      powerL = follow(powerL, l2 / n, dt, 0.15); powerR = follow(powerR, r2 / n, dt, 0.15);
      // (means are of the power, not of its decibels: those read a beat's gaps far too quiet)
      lately.push([f.time, (l2 + r2) / (2 * n)]);
      while (f.time - lately[0][0] > 3) lately.shift();
      const rmsL = db(Math.sqrt(powerL)), rmsR = db(Math.sqrt(powerR)), shortTerm = db(Math.sqrt(lately.reduce((sum, x) => sum + x[1], 0) / lately.length));
      const fresh = (readAt += dt) >= 0.25, told = (name, words) => (fresh || !(name in read) ? (read[name] = words) : read[name]);  // (figures change four times a second, to be read)
      if (fresh) readAt = 0;
      [pl, pr].forEach((x, i) => { const v = db(x); if (v >= held[i].v) Object.assign(held[i], { v, at: f.time }); else if (f.time - held[i].at > 0.5) held[i].v = Math.max(v, held[i].v - dt * 40); });
      corr = follow(corr, l2 * r2 > 1e-12 ? lr / Math.sqrt(l2 * r2) : 0, dt, 0.3);
      if (length && t < length) {  // (from the last frame's place on: a short song has more places than frames)
        const i = Math.floor((t / length) * heardAt.length), from = t > heardTo && t - heardTo < 0.3 ? Math.min(Math.floor((heardTo / length) * heardAt.length) + 1, i) : i;
        for (let j = from; j <= i; j++) heardAt[j] = Math.max(heardAt[j], clamp(heard.peak));
        heardTo = t;
      }
      sorted += dt;
      if (beat.barHit || (beat.lock < 0.5 && sorted > 2)) {
        order = MOODS.slice().sort((a, b) => (now.traits[b] || 0) - (now.traits[a] || 0));
        sorted = 0;
      }
      // 30 rows a second (a slow frame repeats one, so 6 s stay 6 s)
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

      // three columns over the song's line, narrower screens stack them. What does not fit fades out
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
        for (const b of boxes) if (b.seen && x0 < b.x + b.w + 4 && x0 + tw > b.x - 4 && y - size < b.y + b.h + 2 && y + 0.3 * size > b.y - 2) alpha *= clamp(1 - b.seen / 0.05);
        if (alpha < 0.01) return;
        g.textAlign = align; g.fillStyle = colour ? css(colour, alpha) : `rgba(200,208,222,${alpha})`; g.fillText(words, x, y);
      };
      // (a line thinner than 1.6 pixels breaks into dots between them: as wide as that then, and as much fainter)
      const ink = (colour, a, width) => { const thin = Math.min((width * k) / 1.6, 1); return pen.ink(colour, a * thin, width / thin); };
      const snap = (at) => (Math.floor(at * k) + 0.5) / k;  // (a still upright or level line sits on whole pixels)
      const fits = (part, yes) => (shows[part] = follow(shows[part], yes ? 1 : 0, dt, 0.12));
      const corners = (x, y, bw, bh, a = 1) => {  // (corners only: a frame that does not box things in)
        const q = 7, x0 = snap(x), x1 = snap(x + bw), y0 = snap(y), y1 = snap(y + bh);
        ink(dim, 0.2 * a, 1);
        pen.at(x0, y0 + q, 0).to(x0, y0, 0).to(x0 + q, y0, 0); pen.at(x1 - q, y0, 0).to(x1, y0, 0).to(x1, y0 + q, 0);
        pen.at(x0, y1 - q, 0).to(x0, y1, 0).to(x0 + q, y1, 0); pen.at(x1 - q, y1, 0).to(x1, y1, 0).to(x1, y1 - q, 0);
      };
      const arc = (x, y, r, a0, a1, steps) => { pen.at(x + Math.sin(a0) * r, y - Math.cos(a0) * r, 0); for (let j = 1; j <= steps; j++) { const a = mix(a0, a1, j / steps); pen.to(x + Math.sin(a) * r, y - Math.cos(a) * r, 0); } };
      const spoke = (x, y, a, r0, r1) => pen.at(x + Math.sin(a) * r0, y - Math.cos(a) * r0, 0).to(x + Math.sin(a) * r1, y - Math.cos(a) * r1, 0);
      // the spectrum, 20 Hz to 20 kHz, with its peaks (a, how much it shows)
      const spectrum = (sp, a) => {
        if (a <= 0.01) return;
        corners(sp.x, sp.y, sp.w, sp.h, a);
        write(sp.x, sp.y - 9, "Spectrum · 20 Hz to 20 kHz", 0.55 * a, "left", 11, 400, null, sp.w);
        const base = sp.y + sp.h - 4, tall = sp.h - 10, step = (sp.w - 8) / COLS;
        for (const at of TICKS) { const x = snap(sp.x + 4 + at * (sp.w - 8)); ink(dim, 0.1 * a, 1).at(x, sp.y + 4, 0).to(x, base, 0); }
        for (let i = 0; i < COLS; i++) {
          const v = heard.wide[i], x = sp.x + 4 + (i + 0.5) * step;
          ink(tint(accent, hot, v * v), (0.3 + 0.9 * v) * a, Math.min(1.6, step * 0.7)).at(x, base, 0).to(x, base - v * tall, 0);
          ink(hot, 0.55 * a, 1.2).at(x - 1.3, base - 1 - peaks[i] * tall, 0).to(x + 1.3, base - 1 - peaks[i] * tall, 0);
        }
      };
      for (let i = 0; i < COLS; i++) peaks[i] = heard.wide[i] >= peaks[i] ? heard.wide[i] : Math.max(heard.wide[i], peaks[i] - dt * 0.6);

      // the top line: the genre, an alarm (in the middle, or right on a narrow screen), the beat's lock
      const styles = (info?.styles || []).filter((x) => x[0] !== now.genre).slice(0, wide ? 3 : 1).map((x) => x[0]);
      const ax = wide ? w / 2 : w - m, aa = wide ? "center" : "right", alarmed = alarm > 0.03 || build > 0.35;
      write(m, hb, [now.genre || (now.saved ? "Song" : "Listening by ear"), ...styles].join(" · "), 0.55, "left", 11, 400, null, wide ? w / 2 - m - 90 : alarmed ? 0.55 * (w - 2 * m) : w - 2 * m);
      if (wide) write(w - m, hb, `Beat lock ${told("lock", Math.round(100 * beat.lock))} %`, 0.45, "right");
      if (alarm > 0.03) write(ax, hb + 2, "Drop", alarm, aa, 15, 600, warn);
      else if (build > 0.35) write(ax, hb + 1, `Build ${Math.round(100 * build)} %`, 0.4 + 0.6 * build, aa, wide ? 13 : 11, 500, warn);

      // the tempo, and under it the dial; the drums (on a narrow screen under the dial, on a low one beside it)
      const side = wide ? clamp(w * 0.22, 230, 340) : 0, big = wide ? 40 : 30, cx = low ? w * 0.26 : w / 2, bpmY = wide ? panels + 26 : hb + 12 + big, dialTop = bpmY + 34;
      const drumBox = wide ? { x: m, y: under - 84, w: side, h: 84 } : low ? { x: w * 0.52, y: under - 76, w: w * 0.48 - m, h: 76 } : { x: m, y: under - 76, w: w - 2 * m, h: 76 };
      const drumsOn = wide ? 1 : fits("drums", drumBox.y - 20 >= (low ? panels - 20 : bpmY + 26));
      let dialRoom = wide ? Math.min(w - 2 * side - 6 * m, under - 16 - dialTop) : low ? Math.min(w * 0.44, under - 8 - dialTop) : Math.min(w - 2 * m, drumBox.y - 28 - dialTop);
      if (!wide) {
        const sp = low ? { x: drumBox.x, y: panels, w: drumBox.w, h: Math.min(130, drumBox.y - 28 - panels) } : { x: m, w: w - 2 * m, h: Math.min(150, drumBox.y - 28 - dialTop - (w - 2 * m) - 34) };
        if (!low) { sp.y = drumBox.y - 28 - sp.h; if (sp.h > 50) dialRoom = Math.min(dialRoom, sp.y - 34 - dialTop); }
        spectrum(sp, fits("spectrum", sp.h > 50) * clamp(sp.h / 50));
      }
      const R = Math.max(dialRoom / 2 / 1.28, 1), cy = dialTop + dialRoom / 2, dialOn = fits("dial", R >= 36);
      const floor = line.y - (low ? 22 : events.length ? 40 : 22), tempoOn = fits("tempo", bpmY <= floor), saidOn = fits("said", bpmY + 20 <= floor);
      write(cx, bpmY, bpm ? String(bpm) : "–", 0.95 * tempoOn, "center", big, 300, hot);
      const cam = camelot(info?.key), bar = Math.max(1, Math.floor((Math.floor(pos) - (((first % beat.bar) + beat.bar) % beat.bar)) / beat.bar) + 1);  // (by ear `first` is any bar's: counted from the song's own)
      const said = [bpm ? "BPM" : "", placed ? `bar ${bar} · beat ${inBar + 1} of ${beat.bar}` : sure ? "finding the bar" : bpm ? "finding the beat" : "Finding the beat", bpm && cam ? `${cam[0]}${cam[1]}` : ""];
      write(cx, bpmY + 20, said.filter(Boolean).join(" · "), 0.55 * saidOn, "center", 11, 400, null, wide ? w - 2 * side - 4 * m : low ? w * 0.48 - m : w - 2 * m);
      if (dialOn > 0) {  // (the dial: left out where there is no room for it)
        const lit = (colour, a, width) => ink(colour, a * dialOn, width);
        if (curves?.energy?.length && length) {
          const e = curves.energy, N = Math.min(e.length, 300), at = clamp(t / length);
          for (let i = 0; i <= N; i++) {
            const f2 = i / N, v = e[Math.min(Math.floor(f2 * (e.length - 1)), e.length - 1)] / 255, a = f2 * TAU, r = R * (1.02 + 0.18 * v);
            if (i) lit(f2 <= at ? accent : dim, f2 <= at ? 0.9 : 0.22, 1.3).to(cx + Math.sin(a) * r, cy - Math.cos(a) * r, 0); else pen.at(cx, cy - r, 0);
          }
          for (const [s] of info.parts) { lit(dim, 0.4, 1); spoke(cx, cy, (s / length) * TAU, R * 0.97, R * 1.24); }
          lit(hot, 1.2, 1.6); spoke(cx, cy, at * TAU, R * 0.9, R * 1.27);
        } else { lit(dim, 0.28, 1); arc(cx, cy, R, 0, TAU, 96); }
        for (let i = 0; i < 60; i++) { const long = i % 5 === 0; lit(dim, long ? 0.38 : 0.16, 1); spoke(cx, cy, (i / 60) * TAU, R * 0.92, R * (long ? 0.86 : 0.895)); }
        const steps = 4 * beat.bar, step = Math.floor(((inBar + clamp(pos - Math.floor(pos))) / beat.bar) * steps) % steps;
        for (let i = 0; i < steps; i++) {  // the bar's sixteen steps, the one now lit (on each beat alike while the bar's first is not known)
          const on = sure && (placed ? i === step : i % 4 === step % 4), down = i % 4 === 0;
          lit(on ? (down ? hot : accent) : dim, on ? 1.4 : down ? 0.34 : 0.14, on ? 3 : 2);
          arc(cx, cy, R * 0.78, (i / steps) * TAU + 0.03, ((i + 1) / steps) * TAU - 0.03, 4);
        }
        // the stereo field (goniometer: mid up, sides across)
        const scope = traces.pop();
        for (let i = 0; i < 256; i++) { const a = heard.left[i * 2] || 0, b = heard.right[i * 2] || 0; scope[2 * i] = (b - a) * 0.7071; scope[2 * i + 1] = (a + b) * 0.7071; }
        traces.unshift(scope);
        const gain = (R * 0.6) / Math.max(0.2, Math.max(pl, pr) * 1.1);
        traces.forEach((tr, j) => {
          for (let i = 1; i < 256; i++) {
            const x0 = cx + tr[2 * i - 2] * gain, y0 = cy - tr[2 * i - 1] * gain, x1 = cx + tr[2 * i] * gain, y1 = cy - tr[2 * i + 1] * gain, d = Math.hypot(x1 - x0, y1 - y0);
            lit(j ? accent : hot, clamp(6 / (d + 2)) * (j ? 0.5 / j : 1.1), 1.2).at(x0, y0, 0).to(x1, y1, 0);
          }
        });
        lit(dim, 0.12, 1).at(cx - R * 0.6, snap(cy), 0).to(cx + R * 0.6, snap(cy), 0).at(snap(cx), cy - R * 0.6, 0).to(snap(cx), cy + R * 0.6, 0);
        write(cx, cy - R * 0.64, "M", 0.3 * dialOn, "center", 10); write(cx - R * 0.66, cy + 4, "L", 0.3 * dialOn, "center", 10); write(cx + R * 0.66, cy + 4, "R", 0.3 * dialOn, "center", 10);
      }
      if (events.length && !low) {
        const words = events.slice().reverse().map((e) => `${clock(e.t)} ${e.what}`).slice(wide ? 0 : -2).join("   ·   ");
        write(w / 2, line.y - 27, words, 0.5, "center", 11, 400, null, w - 2 * m);
      }

      corners(line.x, line.y, line.w, line.h);
      write(line.x, line.y - 9, length ? `Song · ${clock(t)} of ${clock(length)}` : `Song · ${clock(t)}`);
      if (wide) write(line.x + line.w, line.y - 9, "Heard · energy · parts", 0.4, "right");
      if (length) {
        const at = clamp(t / length), midY = line.y + line.h / 2, N = Math.min(heardAt.length, Math.floor(line.w / 3));
        for (let i = 0; i < N; i++) {
          let v = 0;
          for (let j = Math.floor((i / N) * heardAt.length); j < Math.floor(((i + 1) / N) * heardAt.length); j++) v = Math.max(v, heardAt[j]);
          if (v > 0.01) { const x = line.x + ((i + 0.5) / N) * line.w, hgt = v * (line.h / 2 - 4); ink(accent, 0.35 + 0.35 * v, 1.2).at(x, midY - hgt, 0).to(x, midY + hgt, 0); }
        }
        if (curves?.energy?.length) {
          const e = curves.energy, M = Math.min(e.length, Math.floor(line.w / 3));
          for (let i = 0; i <= M; i++) {
            const f2 = i / M, v = e[Math.min(Math.floor(f2 * (e.length - 1)), e.length - 1)] / 255, x = line.x + f2 * line.w, y = line.y + line.h - 3 - v * (line.h - 6);
            if (i) ink(hot, f2 <= at ? 0.6 : 0.25, 1.2).to(x, y, 0); else pen.at(x, y, 0);
          }
        }
        for (const [s] of info?.parts || []) { const x = snap(line.x + (s / length) * line.w); ink(dim, 0.3, 1).at(x, line.y + 2, 0).to(x, line.y + line.h - 2, 0); }
        const x = line.x + at * line.w;
        ink(hot, 1.3, 1.5).at(x, line.y - 3, 0).to(x, line.y + line.h + 3, 0);
      }

      const span = (beat.period || 0.5) * 2 * beat.bar;
      for (let i = lanes.length - 1; i >= 0; i--) if (t - lanes[i].t > span || lanes[i].t > t + 0.1) lanes.splice(i, 1);
      if (drumsOn > 0) {
        const d = drumBox, lx = d.x + 58, lw = d.w - 62;
        corners(d.x, d.y, d.w, d.h, drumsOn);
        write(d.x, d.y - 9, sure || bpm ? "Drums · 2 bars" : `Drums · ${Math.round(span)} s`, 0.55 * drumsOn);
        if (sure) for (let b = Math.ceil((t - span - beat.anchor) / beat.period); ; b++) {
          const bt = beat.anchor - beat.late + b * beat.period, x = lx + lw * (1 - (t - bt) / span);
          if (bt > t) break;
          ink(dim, (placed && (b - first) % beat.bar === 0 ? 0.32 : 0.1) * drumsOn, 1).at(x, d.y + 4, 0).to(x, d.y + d.h - 4, 0);
        }
        const gap = (d.h - 6) / 3;
        ["Kick", "Snare", "Hi-hat"].forEach((name, i) => write(d.x + 6, d.y + 3 + gap * (i + 0.5) + 4, name, 0.35 * drumsOn));
        for (const e of lanes) {
          const x = lx + lw * (1 - (t - e.t) / span), y = d.y + 3 + gap * (e.lane + 0.5), fresh = Math.exp(-(t - e.t) * 3);
          ink(e.lane === 0 ? hot : e.lane === 1 ? accent : p.b, (0.45 + 0.9 * fresh) * drumsOn, 2).at(x, y - 8 * e.v, 0).to(x, y + 8 * e.v, 0);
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
          gl.uniform1f(fall.at.u_head, (head + 0.5) / ROWS); gl.uniform1f(fall.at.u_rows, (ROWS - 1) / ROWS);
          gl.uniform3fv(fall.at.u_tone, accent); gl.uniform3fv(fall.at.u_two, p.b); gl.uniform3fv(fall.at.u_hot, hot);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
        const rx = w - m - side, meter = (y, name, v, colour, value, mark = null, from = 0, a = 1) => {
          const x0 = rx + 84, x1 = rx + side - 52;
          write(rx + 4, y + 4, name, 0.45 * a);
          ink(dim, 0.14 * a, 1).at(x0, snap(y), 0).to(x1, snap(y), 0);
          ink(colour, 0.95 * a, 2.4).at(mix(x0, x1, clamp(Math.min(from, v))), snap(y), 0).to(mix(x0, x1, clamp(Math.max(from, v))), snap(y), 0);
          if (mark != null) { const xm = mix(x0, x1, clamp(mark)); ink(hot, 0.7 * a, 1.2).at(xm, y - 5, 0).to(xm, y + 5, 0); }
          write(rx + side - 4, y + 4, value, 0.75 * a, "right");
        };
        const moodY = panels, keyY = moodY + 7 * 16 + 40, levelY = keyY + 96 + 40, keyOn = fits("key", keyY + 96 <= under);
        write(rx, moodY - 9, "Mood · now and the song");
        corners(rx, moodY, side, 7 * 16 + 8);
        order.forEach((name, i) => meter(moodY + 14 + i * 16, name[0].toUpperCase() + name.slice(1), now.traits[name] || 0, accent, told(name, `${Math.round(100 * (now.traits[name] || 0))} %`), info?.moods?.[name]));
        if (keyOn > 0) {
          write(rx, keyY - 9, "Key · Camelot wheel", 0.55 * keyOn);
          corners(rx, keyY, side, 96, keyOn);
          const kr = 38, kx = rx + 12 + kr, ky = keyY + 48;
          for (let i = 0; i < 12; i++) for (const ring of ["B", "A"]) {
            const num = i + 1, a0 = ((num % 12) / 12) * TAU - TAU / 24 + 0.03, r = ring === "B" ? kr : kr * 0.68;
            const hit = cam && cam[0] === num && cam[1] === ring, near = cam && !hit && ((cam[1] === ring && (Math.abs(cam[0] - num) === 1 || Math.abs(cam[0] - num) === 11)) || (cam[0] === num && cam[1] !== ring));
            ink(hit ? hot : near ? accent : dim, (hit ? 1.4 : near ? 0.7 : 0.18) * keyOn, hit ? 3.2 : 2);
            arc(kx, ky, r, a0, a0 + TAU / 12 - 0.06, 3);
          }
          write(kx + kr + 18, ky - 4, cam ? `${cam[0]}${cam[1]}` : "–", 0.95 * keyOn, "left", 24, 300, hot);
          write(kx + kr + 18, ky + 14, info?.key || "No key yet", 0.55 * keyOn);
          if (cam) {
            const nb = (x) => ((x + 11) % 12) + 1;
            const others = `${nb(cam[0] - 1)}${cam[1]} · ${nb(cam[0] + 1)}${cam[1]} · ${cam[0]}${cam[1] === "A" ? "B" : "A"}`, beside = kx + kr + 18;
            if (6.7 * (11 + others.length) <= side - 110) write(beside, ky + 30, `Mixes with ${others}`, 0.4 * keyOn);
            else { write(beside, ky + 27, "Mixes with", 0.4 * keyOn); write(beside, ky + 40, others, 0.4 * keyOn); }
          }
        }
        const rows = Math.max(0, Math.min(6, Math.floor((under - levelY - 8) / 17)));
        if (rows >= 3) {
          write(rx, levelY - 9, "Levels");
          corners(rx, levelY, side, rows * 17 + 6);
          const dbBar = (v) => clamp((v + 48) / 48), level = (v) => (v > -89.5 ? `${Math.min(Math.round(v), 0) || 0} dB` : "–"), list = [
            ["Left", dbBar(rmsL), accent, level(rmsL), dbBar(held[0].v)],
            ["Right", dbBar(rmsR), accent, level(rmsR), dbBar(held[1].v)],
            ["Stereo", 0.5 + 0.5 * corr, corr < 0 ? warn : p.b, shortTerm > -89.5 ? (Math.round(100 * corr) / 100 || 0).toFixed(2) : "–", null, 0.5],
            ["Last 3 s", dbBar(shortTerm), accent, level(shortTerm)],
            ["Strength", now.intensity, hot, `${Math.round(100 * now.intensity)} %`],
            ["Build", build, warn, `${Math.round(100 * build)} %`],
          ];
          list.slice(0, rows).forEach(([name, v, colour, value, mark, from], i) => meter(levelY + 13 + i * 17, name, v, colour, told(name, value), mark, from || 0));
        }
      }
      kit.flush(lineView(matrix, w, h), W, H);
      return 0.75 + 0.5 * alarm;
    },
  };
}
// page points (x right, y down) to the pen's lines (at depth 7 a line has its given width and full light)
const lineView = (m, w, h) => { m.fill(0); m[0] = 14 / w; m[5] = -14 / h; m[12] = -7; m[13] = 7; m[15] = 7; return m; };

export const THEMES = { fluid, lab };
