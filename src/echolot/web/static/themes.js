// Themes for the stage (static/visualizer.js): each a whole other scene instead of the fountain, chosen on the
// stage's picture settings. They hear the same sound and feel the same song (static/feel.js), and their light
// gets the same glow.
// - fluid: ink in water whose own clock is the beat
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

// the window's size in device pixels, at most `most` on the short side: for sheets that must keep their content while
// the drawing's own size follows the frame rate (visualizer.js, pace)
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
// ---- fluid: ink in water, a real simulation of its flow (Jos Stam's "Stable Fluids"). The beat is the water's own
// clock: it surges on each beat and glides on slowly to the next, so all that moves moves with the song. A bar's first
// beat opens a bloom in the middle, the third sends two jets apart, the beats between them set a ring turning, and
// with each bar the whole water turns the other way. The voice and melody are two currents that wander, left and right
// as loud as the song's two sides. A build draws everything in, the drop bursts it open, a quiet stretch stills it
const SIM = 128, MOST = 16;
const EARLY = 0.035, RISE = 0.09;  // (early: a beat's clock runs behind the sound by the ears' window, seconds. rise: how long before its beat the water begins to surge)
const SPLAT = `#version 300 es
precision highp float;
uniform sampler2D u_src;
uniform vec2 u_size, u_scale;   // (scale: from the sheet's parts to the short side's)
uniform int u_n;
uniform vec4 u_at[${MOST}];     // x, y (0 to 1), size²
uniform vec3 u_add[${MOST}];    // a push (x, y, in sim cells a second) or a colour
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
uniform vec4 u_field;           // turn, pull in, and the middle (x, y)
uniform float u_dt;
out vec4 o;
void main() {  // the whole water turned (the bass) and drawn to the middle (a build)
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
void main() {  // the eddies kept turning (vorticity confinement)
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
void main() {  // how much flows out of each cell (the walls give it back)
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
const PRESS = `#version 300 es
precision highp float;
uniform sampler2D u_p, u_div;
uniform vec2 u_size;
uniform float u_keep;
out vec4 o;
void main() {  // one turn of the pressure's solving (Jacobi). With u_keep below 1: last frame's, faded
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  if (u_keep < 1.0) { o = vec4(u_keep * texture(u_p, uv).x, 0.0, 0.0, 1.0); return; }
  float l = texture(u_p, uv - vec2(e.x, 0)).x, r = texture(u_p, uv + vec2(e.x, 0)).x;
  float b = texture(u_p, uv - vec2(0, e.y)).x, t = texture(u_p, uv + vec2(0, e.y)).x;
  o = vec4(0.25 * (l + r + b + t - texture(u_div, uv).x), 0.0, 0.0, 1.0);
}`;
const SETTLE = `#version 300 es
precision highp float;
uniform sampler2D u_p, u_vel;
uniform vec2 u_size;
out vec4 o;
void main() {  // the pressure taken away: water that neither gathers nor thins
  vec2 uv = gl_FragCoord.xy / u_size, e = 1.0 / u_size;
  float l = texture(u_p, uv - vec2(e.x, 0)).x, r = texture(u_p, uv + vec2(e.x, 0)).x;
  float b = texture(u_p, uv - vec2(0, e.y)).x, t = texture(u_p, uv + vec2(0, e.y)).x;
  o = vec4(texture(u_vel, uv).xy - 0.5 * vec2(r - l, t - b), 0.0, 1.0);
}`;
const CARRY = `#version 300 es
precision highp float;
uniform sampler2D u_vel, u_src;
uniform vec2 u_size, u_cell;    // (cell: one sim cell, 0 to 1)
uniform float u_dt, u_fade;
out vec4 o;
void main() {  // what the water carries, moved along by it and fading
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
void main() {  // the ink, lit from above as if it had depth, on the song's dark
  vec2 uv = gl_FragCoord.xy / u_size;
  vec3 c = texture(u_dye, uv).rgb;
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
  const pair = () => { const a = sheet(kit, gl.LINEAR), b = sheet(kit, gl.LINEAR); return { a, b, size(w, h) { a.size(w, h); b.size(w, h); }, swap() { [this.a, this.b] = [this.b, this.a]; } }; };
  const P = Object.fromEntries(Object.entries({ splat: SPLAT, stir: STIR, curl: CURL, swirl: SWIRL, spread: SPREAD, press: PRESS, settle: SETTLE, carry: CARRY, ink: INK }).map(([k, v]) => [k, kit.program(FULL, v)]));
  const vel = pair(), dye = pair(), press = pair(), div = sheet(kit, gl.NEAREST), curl = sheet(kit, gl.NEAREST);
  const at = new Float32Array(4 * MOST), add = new Float32Array(3 * MOST), pushes = [], inks = [];
  let jet = Math.random() * TAU, spin = 1, flash = 0, flashed = 0, wander = 0, turn = 0, song = null, sides = [0.5, 0.5], mid = [0, 0];
  let x = 0, fallen = 0, count = 0, sure = false, deep = 0.4;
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
  const splats = (target, list) => {  // up to MOST at a time into a pair of sheets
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
    draw(f) {
      // (paused, the water moves on slowly and keeps its ink)
      const { W, H, still } = f, spiral = f.spiral ?? 1, dt = Math.min(f.dt, 1 / 30) * (f.clock.paused ? 0.06 : 1), p = now.palette, I = now.intensity, lively = now.lively, aspect = W / H;
      const { speed, swing, lag, hits, glow, detail } = now.temper;  // (the style: a calm one pushes softly and wide, an intense one hard)
      const [sw, sh] = windowed(kit, SIM);
      vel.size(sw, sh); press.size(sw, sh); div.size(sw, sh); curl.size(sw, sh);
      dye.size(...windowed(kit, small ? 512 : 720));
      // positions in parts of the short side from the middle, to the sheet's 0 to 1
      const ax = Math.max(aspect, 1), ay = Math.max(1 / aspect, 1), spot = (x, y) => ({ x: 0.5 + x / ax, y: 0.5 + y / ay });
      const push = (x, y, dx, dy, size) => pushes.push({ ...spot(x, y), size, add: [dx * SIM, dy * SIM, 0] });
      const drip = (x, y, colour, size) => inks.push({ ...spot(x, y), size, add: colour });
      const wide = 0.7 + 0.3 / swing, b = now.beat;
      // the clock of the beats: the song's, met smoothly, else a slow breath that a kick by ear hurries along
      sure = b.lock > (sure ? 0.35 : 0.5);
      const stride = b.period >= 0.36 ? 1 : b.bar & 1 ? b.bar : 2, period = sure ? b.period * stride : 1.9;  // (a fast song: each second beat, or each bar of three)
      const first = b.count - b.inBar, pos = (b.pos + EARLY / b.period - first) / stride;
      const rise = Math.min(RISE, 0.2 * period);
      x += (dt * (sure ? clamp(1 + 3 * wrapped(pos - x), 0.4, 1.6) : 1 + 2.5 * heard.kick)) / period;
      const since = around(x + rise / period, 1) * period, slow = 0.28 * period, ebb = (t) => Math.exp(-(t - rise) / slow);
      const surge = Math.max(since < rise ? smooth(since / rise) : ebb(since), ebb(since + period)), usual = (rise / 2 + slow * (1 - Math.exp((rise - period) / slow))) / period;
      deep = follow(deep, (sure ? 0.82 : 0.5) * (1 - 0.6 * now.hush), dt, 1);
      const flowing = dt * speed * (1 - deep + (deep * surge) / usual);  // (the water's own time: as much a beat as passes, most of it on the beat)
      const live = (0.35 + 0.65 * lively) * still, force = (0.5 + 0.9 * I) * live * swing * (1 - 0.5 * now.hush) * clamp(4 * heard.loud) * (0.6 + 0.4 * hits) * (sure ? 1 : 0.7), ink = 1 + 1.3 * (1 - lively);
      if (song !== now.song) {  // a new song: its colours let into the water, softly
        song = now.song;
        for (let i = 0; i < 5; i++) {
          const a = jet + i * 1.3, r = 0.15 + 0.2 * Math.random(), x = Math.cos(a) * r, y = Math.sin(a) * r;
          drip(x, y, scaled(i % 2 ? p.a : p.b, 0.5), 0.09);
          push(x, y, -Math.sin(a) * 1.5, Math.cos(a) * 1.5, 0.08);
        }
      }
      if (Math.floor(x + rise / period) > fallen) {
        fallen = Math.floor(x + rise / period);
        count = sure ? Math.round(pos) * stride : count + 1;
        const inBar = around(count, b.bar), bars = Math.floor(count / b.bar), place = stride > 1 ? (inBar ? 1 : 2 * around(bars, 2)) : inBar;
        if (place === 0) spin = -spin;
        mid = [0.3 * Math.sin(0.9 * bars) * (aspect > 1 ? 1 : 0.4), 0.13 * Math.sin(1.7 * bars + 1)];  // (each bar's middle a little elsewhere)
        jet += 2.39996;
        if (dt && force > 0.03) for (let j = 0, n = Math.max(Math.round((place === 0 ? 4 : 2) * detail), 1); j < n; j++) {
          const a = jet + (j * TAU) / n, cx = Math.cos(a), cy = Math.sin(a), hit = place === 0 ? force : 0.75 * force;
          push(mid[0] + cx * 0.03, mid[1] + cy * 0.03, cx * (0.9 + 2.4 * hit), cy * (0.9 + 2.4 * hit), (0.035 + 0.02 * hit) * wide);
          drip(mid[0] + cx * 0.04, mid[1] + cy * 0.04, scaled(j % 2 && n > 3 ? p.b : place === 2 ? p.c : p.a, ink * (place === 0 ? 0.2 + 0.5 * hit : 0.25 + 0.8 * hit)), (0.022 + 0.012 * hit) * wide);
        }
        if (dt && force > 0.03 && place % 2) for (let j = 0; j < 6; j++) {  // (the back beat)
          const a = jet + (j * TAU) / 6, cx = Math.cos(a), cy = Math.sin(a), at = 0.24, by = spin * (0.5 + 1.7 * force);
          push(mid[0] + cx * at, mid[1] + cy * at, -cy * by, cx * by, 0.035);
          drip(mid[0] + cx * at, mid[1] + cy * at, scaled(p.b, ink * (0.15 + 0.5 * force)), 0.018);
        }
      }
      // the hi-hats: flecks of light near the edge, on the side that sounds louder (either, for a song much the same on both)
      if (heard.sparked && heard.high > 0.15 && Math.random() < 0.6 * detail) {
        const lean = sides[1] - sides[0], side = Math.abs(lean) > 0.04 ? Math.sign(lean) : Math.random() < 0.5 ? -1 : 1;
        const a = (Math.random() - 0.5) * Math.PI, at = 0.32 + 0.16 * Math.random(), hx = side * Math.cos(a) * at, hy = Math.sin(a) * at;
        drip(hx, hy, scaled(p.hot, 0.15 + 0.4 * heard.high * live), 0.012);
        push(hx, hy, -hy * 3 * live, hx * 3 * live, 0.02);
      }
      // the voice and the melody: two currents, left and right, as loud as the song's two sides
      let l2 = 0, r2 = 0;
      for (let i = 0; i < heard.left.length; i += 4) { l2 += heard.left[i] * heard.left[i]; r2 += heard.right[i] * heard.right[i]; }
      const both = l2 + r2 || 1;
      sides = [follow(sides[0], l2 / both, dt, 0.3), follow(sides[1], r2 / both, dt, 0.3)];
      const sung = clamp(0.6 + 0.6 * (now.traits.voice || 0.5)) * clamp(heard.mid * 2.2);  // (a melody without words moves it too)
      wander += flowing * (0.25 + 1.1 * heard.mid) * still;
      if (sung > 0.03) for (const [side, share] of [[-1, sides[0]], [1, sides[1]]]) {
        const x = side * (0.22 + 0.12 * Math.sin(wander * 0.7 + side)), y = 0.24 * Math.sin(wander * 1.13 + side * 2.1);
        const dx = side * 0.084 * Math.cos(wander * 0.7 + side), dy = 0.27 * Math.cos(wander * 1.13 + side * 2.1), d = Math.hypot(dx, dy) || 1;
        const by = sung * share * 2;  // (as much ink in a calm song, only slower)
        const flow = 80 * by * (0.5 + 0.7 * lively) * flowing;
        push(x, y, (dx / d) * flow, (dy / d) * flow, 0.03);
        drip(x, y, scaled(tint(p.a, p.b, 0.5 + 0.5 * Math.sin(wander * 0.4)), 2 * ink * by * flowing), 0.022);
      }
      // the drop: a burst all around, in the warm colour and white
      if (now.dropped) {
        const d = now.drop;  // (as big as the drop)
        flash = Math.max(flash, d);
        for (let j = 0; j < 12; j++) {
          const a = jet + (j * TAU) / 12, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * 0.05, cy * 0.05, cx * 5.5 * d * still * swing, cy * 5.5 * d * still * swing, 0.05 * wide);
          drip(cx * 0.07, cy * 0.07, scaled(j % 2 ? p.warm : p.hot, 1.2 * d), 0.035 * wide);
        }
      }
      flash *= Math.exp(-dt / 0.35);
      flashed = follow(flashed, flash * Math.min(hits, 1.5), dt, 0.04 * Math.max(lag, 0.75));  // (the light swells in, never within a frame)
      turn = follow(turn, spin * (0.12 * force + 0.45 * now.tension) * still, dt, 0.3 * lag);

      gl.disable(gl.BLEND);
      if (pushes.length) splats(vel, pushes.splice(0));
      if (inks.length) splats(dye, inks.splice(0));
      const middle = (u) => gl.uniform2f(u.u_scale, sw / SIM, sh / SIM);
      const calmWater = 0.35 + 1.2 * now.hush + 0.4 * (1 - lively), fade = (0.2 + 0.55 * I + 0.35 * lively) * (1 - 0.5 * now.tension) + 0.4 * now.hush;
      const steps = Math.min(Math.ceil(flowing * 50), 4), step = flowing / steps;  // (where it runs fast: in smaller steps, else the ink tears)
      for (let n = 0; n < steps; n++) {
        run(P.stir, vel.b, { u_vel: vel.a }, (u) => { middle(u); gl.uniform4f(u.u_field, turn, 0.6 * now.tension * still * spiral, 0.5, 0.5); gl.uniform1f(u.u_dt, step); });
        vel.swap();
        run(P.curl, curl, { u_vel: vel.a });
        run(P.swirl, vel.b, { u_vel: vel.a, u_curl: curl }, (u) => { gl.uniform1f(u.u_curlBy, (2 + 9 * lively * I + 20 * now.drop) * still * (0.5 + 0.5 * speed) * spiral); gl.uniform1f(u.u_dt, step); });  // (spiral: the whirls as strong as asked)
        vel.swap();
        run(P.spread, div, { u_vel: vel.a });
        run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 0.8));
        press.swap();
        for (let i = 0; i < (small ? 14 : 20); i++) { run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 1)); press.swap(); }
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

export const THEMES = { fluid, lab };
