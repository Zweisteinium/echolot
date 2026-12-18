// Themes for the stage (static/visualizer.js): each a whole other scene instead of the fountain, chosen on the
// stage's picture settings. They hear the same sound and feel the same song (static/feel.js), and their light
// gets the same glow.
// - pulse: ink in water, pushed and coloured by each part of the music, the way it feels
// - telemetry: the song as a desk of instruments: its spectrum, drums, moods, key and curves, in lines and type

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));
// a kick: on the beat clock once it is sure (the onsets alone miss some), unless the song has gone quiet
const kicked = (heard, now) => (now.beat.lock > 0.5 ? now.beat.hit && (now.hush < 0.3 || heard.kick > 0.5) : heard.beat);
// a snare: the mids jumping more than they have lately (at most one each 0.12 s). Each frame: how hard (0: none)
const snares = (heard) => {
  let was = 0, lately = 0, since = 1;
  return (dt) => {
    const mid = 0.5 * (heard.bands[4] + heard.bands[5]), jump = Math.max(mid - was, 0), hit = jump > 0.1 + 1.5 * lately && since > 0.12 && heard.loud > 0.03;
    since = hit ? 0 : since + dt;
    lately = follow(lately, jump, dt, 1.2);
    was = follow(was, mid, dt, 0.05);
    return hit ? clamp(jump * 4) : 0;
  };
};

const FULL = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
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

// ---- pulse: ink in water that moves the way the music does. Every kick throws jets of the song's colour out of
// the middle (two on a beat, four on the bar's first), every snare spins a ring, the hi-hats fleck the edge. The
// voice and melody are two currents that wander, left and right as loud as the song's two sides. The bass turns the
// water, a build draws everything in and turns it faster, and the drop bursts it open. A quiet stretch stills it
const SIM = 128, MOST = 16;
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
function pulse(kit) {
  const { gl, heard, now } = kit;
  if (!kit.wide()) throw new Error("pulse needs sheets that hold light past full");
  const pair = () => { const a = sheet(kit, gl.LINEAR), b = sheet(kit, gl.LINEAR); return { a, b, size(w, h) { a.size(w, h); b.size(w, h); }, swap() { [this.a, this.b] = [this.b, this.a]; } }; };
  const P = Object.fromEntries(Object.entries({ splat: SPLAT, stir: STIR, curl: CURL, swirl: SWIRL, spread: SPREAD, press: PRESS, settle: SETTLE, carry: CARRY, ink: INK }).map(([k, v]) => [k, kit.program(FULL, v)]));
  const vel = pair(), dye = pair(), press = pair(), div = sheet(kit, gl.NEAREST), curl = sheet(kit, gl.NEAREST);
  const at = new Float32Array(4 * MOST), add = new Float32Array(3 * MOST), pushes = [], inks = [];
  let jet = Math.random() * TAU, spin = 1, flash = 0, duck = 0, flashed = 0, ducked = 0, wander = 0, turn = 0, part = -1, song = null;
  let sides = [0.5, 0.5];
  const snare = snares(heard), small = matchMedia("(pointer: coarse)").matches;  // (a phone: a finer ink would cost too much)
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
      const { W, H, still } = f, dt = Math.min(f.dt, 1 / 30) * (f.clock.paused ? 0.06 : 1), p = now.palette, I = now.intensity, lively = now.lively, aspect = W / H;
      const { speed, swing, lag, hits, glow, detail } = now.temper, quick = Math.max(lag, 0.75);  // (the style: a calm one pushes softly and wide, an intense one hard and in more jets)
      const [sw, sh] = windowed(kit, SIM);
      vel.size(sw, sh); press.size(sw, sh); div.size(sw, sh); curl.size(sw, sh);
      dye.size(...windowed(kit, small ? 512 : 720));
      // positions in parts of the short side from the middle, to the sheet's 0 to 1
      const ax = Math.max(aspect, 1), ay = Math.max(1 / aspect, 1), spot = (x, y) => ({ x: 0.5 + x / ax, y: 0.5 + y / ay });
      const push = (x, y, dx, dy, size) => pushes.push({ ...spot(x, y), size, add: [dx * SIM, dy * SIM, 0] });
      const drip = (x, y, colour, size) => inks.push({ ...spot(x, y), size, add: colour });
      const live = (0.35 + 0.65 * lively) * still, force = (0.5 + 0.9 * I) * live * swing, wide = 0.7 + 0.3 / swing;
      if (song !== now.song) {  // a new song: its colours let into the water, softly
        song = now.song;
        for (let i = 0; i < 5; i++) {
          const a = jet + i * 1.3, r = 0.15 + 0.2 * Math.random(), x = Math.cos(a) * r, y = Math.sin(a) * r;
          drip(x, y, scaled(i % 2 ? p.a : p.b, 0.5), 0.09);
          push(x, y, -Math.sin(a) * 1.5, Math.cos(a) * 1.5, 0.08);
        }
      }
      if (now.part !== part) { part = now.part; spin = -spin; }
      // a kick: jets out of the middle, turned on by the golden angle each time, four on a bar's first beat
      if (kicked(heard, now) && heard.loud > 0.03) {
        const hit = clamp(0.35 + 0.8 * heard.low) * force * clamp(now.beat.period / 0.47, 0.6, 1), n = Math.max(Math.round((now.beat.barHit && now.beat.lock > 0.5 ? 4 : 2) * detail), 1);  // (less a kick when they come quick)
        jet += 2.39996;
        duck = Math.max(duck, 0.22 * lively * hit * hits);  // (the ink already there dips for a moment, as a sidechain pumps a mix)
        for (let j = 0; j < n; j++) {
          const a = jet + (j * TAU) / n, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * 0.03, cy * 0.03, cx * (1.2 + 3.2 * hit), cy * (1.2 + 3.2 * hit), (0.035 + 0.02 * hit) * wide);
          drip(cx * 0.04, cy * 0.04, scaled(j % 2 && n > 3 ? p.b : p.a, 0.25 + 0.9 * hit), (0.022 + 0.012 * hit) * wide);
        }
      }
      // a snare: a ring that spins, in the song's second colour
      const snared = snare(dt);
      if (snared) {
        const hit = snared * force, r = 0.2 + 0.08 * Math.random(), a0 = Math.random() * TAU;
        for (let j = 0; j < 6; j++) {
          const a = a0 + (j * TAU) / 6, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * r, cy * r, -cy * spin * (0.8 + 2.4 * hit), cx * spin * (0.8 + 2.4 * hit), 0.035);
          drip(cx * r, cy * r, scaled(p.b, 0.2 + 0.7 * hit), 0.018);
        }
      }
      // the hi-hats: flecks of light near the edge, on the side that sounds louder (either, for a song much the same on both)
      if (heard.sparked && heard.high > 0.15 && Math.random() < detail) {  // (fewer in a calm style)
        const lean = sides[1] - sides[0], side = Math.abs(lean) > 0.04 ? Math.sign(lean) : Math.random() < 0.5 ? -1 : 1;
        const a = (Math.random() - 0.5) * Math.PI, r = 0.32 + 0.16 * Math.random(), x = side * Math.cos(a) * r, y = Math.sin(a) * r;
        drip(x, y, scaled(p.hot, 0.15 + 0.5 * heard.high * live), 0.012);
        push(x, y, -y * 3.5 * live, x * 3.5 * live, 0.02);
      }
      // the voice and the melody: two currents, left and right, as loud as the song's two sides
      let l2 = 0, r2 = 0;
      for (let i = 0; i < heard.left.length; i += 4) { l2 += heard.left[i] * heard.left[i]; r2 += heard.right[i] * heard.right[i]; }
      const both = l2 + r2 || 1;
      sides = [follow(sides[0], l2 / both, dt, 0.3), follow(sides[1], r2 / both, dt, 0.3)];
      const sung = clamp(0.6 + 0.6 * (now.traits.voice || 0.5)) * clamp(heard.mid * 2.2);  // (a melody without words moves it too)
      wander += dt * (0.25 + 1.1 * heard.mid) * still * speed;
      if (sung > 0.03) for (const [side, share] of [[-1, sides[0]], [1, sides[1]]]) {
        const x = side * (0.22 + 0.12 * Math.sin(wander * 0.7 + side)), y = 0.24 * Math.sin(wander * 1.13 + side * 2.1);
        const dx = side * 0.084 * Math.cos(wander * 0.7 + side), dy = 0.27 * Math.cos(wander * 1.13 + side * 2.1), d = Math.hypot(dx, dy) || 1;
        const by = sung * share * 2;  // (as much ink in a calm song, only slower)
        const flow = 1.6 * by * (0.5 + 0.7 * lively) * Math.sqrt(speed) * dt * 60;  // (a push each frame: as strong at any frame rate)
        push(x, y, (dx / d) * flow, (dy / d) * flow, 0.03);
        drip(x, y, scaled(tint(p.a, p.b, 0.5 + 0.5 * Math.sin(wander * 0.4)), 2.2 * by * dt), 0.022);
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
      duck *= Math.exp(-dt / 0.18);
      flashed = follow(flashed, flash * Math.min(hits, 1.5), dt, 0.04 * quick);  // (the light swells in, never within a frame)
      ducked = follow(ducked, duck, dt, 0.03 * quick);
      turn = follow(turn, spin * (0.05 * heard.low * lively + 0.45 * now.tension) * still * speed, dt, 0.4 * lag);

      gl.disable(gl.BLEND);
      if (pushes.length) splats(vel, pushes.splice(0));
      if (inks.length) splats(dye, inks.splice(0));
      const middle = (u) => gl.uniform2f(u.u_scale, sw / SIM, sh / SIM);
      run(P.stir, vel.b, { u_vel: vel.a }, (u) => { middle(u); gl.uniform4f(u.u_field, turn, 0.6 * now.tension * still, 0.5, 0.5); gl.uniform1f(u.u_dt, dt); });
      vel.swap();
      run(P.curl, curl, { u_vel: vel.a });
      run(P.swirl, vel.b, { u_vel: vel.a, u_curl: curl }, (u) => { gl.uniform1f(u.u_curlBy, (2 + 9 * lively * I + 20 * now.drop) * still * (0.5 + 0.5 * speed)); gl.uniform1f(u.u_dt, dt); });
      vel.swap();
      run(P.spread, div, { u_vel: vel.a });
      run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 0.8));
      press.swap();
      for (let i = 0; i < (small ? 14 : 20); i++) { run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 1)); press.swap(); }
      run(P.settle, vel.b, { u_p: press.a, u_vel: vel.a });
      vel.swap();
      const calmWater = 0.25 + 1.6 * now.hush + 0.5 * (1 - lively), fade = (0.2 + 0.55 * I + 0.35 * lively) * (1 - 0.5 * now.tension) + 0.4 * now.hush;
      run(P.carry, vel.b, { u_vel: vel.a, u_src: vel.a }, (u) => { gl.uniform2f(u.u_cell, 1 / sw, 1 / sh); gl.uniform1f(u.u_dt, dt); gl.uniform1f(u.u_fade, calmWater); });
      vel.swap();
      run(P.carry, dye.b, { u_vel: vel.a, u_src: dye.a }, (u) => { gl.uniform2f(u.u_cell, 1 / sw, 1 / sh); gl.uniform1f(u.u_dt, dt); gl.uniform1f(u.u_fade, fade); });
      dye.swap();
      kit.screen();
      gl.useProgram(P.ink.p);
      gl.activeTexture(gl.TEXTURE5);
      gl.bindTexture(gl.TEXTURE_2D, dye.a.texture);
      gl.uniform1i(P.ink.at.u_dye, 5);
      gl.uniform2f(P.ink.at.u_size, W, H);
      gl.uniform2f(P.ink.at.u_cell, 1 / dye.a.w, 1 / dye.a.h);
      gl.uniform3fv(P.ink.at.u_below, p.below); gl.uniform3fv(P.ink.at.u_above, p.above);
      gl.uniform1f(P.ink.at.u_flash, 0.8 * flashed - ducked);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return (0.55 + 0.5 * flashed + 0.2 * I) * glow;
    },
  };
}
const tint = (a, b, f) => [mix(a[0], b[0], f), mix(a[1], b[1], f), mix(a[2], b[2], f)];

// ---- telemetry: the song as a desk of instruments, in thin lines and small type, one accent (the song's colour)
// and one alarm (a build, the drop). In the middle the tempo and a dial: the whole song's energy around it with the
// playhead, the bar's sixteen steps and the stereo field as a scope's trace. Left the spectrum, its last seconds as
// a waterfall and the drums on the beat grid. Right the moods ranked (each is its own measure, so no radar), the key
// on the Camelot wheel and the levels. Below the song's line: what has been heard, its energy, its parts
const PITCH = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };
const camelot = (key) => {  // "G minor" → [6, "A"]: the wheel DJs mix by (neighbours sound well together)
  const m = /^([A-G][#b]?)\s+(major|minor)$/i.exec(key || "");
  if (!m || PITCH[m[1]] == null) return null;
  const minor = m[2].toLowerCase() === "minor", major = minor ? (PITCH[m[1]] + 3) % 12 : PITCH[m[1]];
  return [((major * 7 + 8) % 12) || 12, minor ? "A" : "B"];
};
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
uniform vec3 u_tone, u_hot;
out vec4 o;
void main() {  // the spectrum's last seconds: low notes left, the newest row at the top, quiet dark and loud the song's colour
  vec2 uv = (gl_FragCoord.xy - u_box.xy) / u_box.zw;
  if (uv.x < 0.0 || uv.y < 0.0 || uv.x > 1.0 || uv.y > 1.0) discard;
  float v = texture(u_hist, vec2(uv.x, fract(u_head - (1.0 - uv.y)))).r;
  vec3 c = u_tone * smoothstep(0.08, 0.75, v) * 0.9 + u_hot * smoothstep(0.72, 1.0, v) * 0.6;
  o = vec4(c * (0.35 + 0.65 * uv.y), 1.0);
}`;
function telemetry(kit) {
  const { gl, heard, now, pen } = kit, text = overlay(kit), FONT = 'ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace';
  const back = kit.program(FULL, BACK), fall = kit.program(FULL, FALL), ROWS = 180, hist = gl.createTexture(), row = new Float32Array(kit.COLS);
  gl.activeTexture(gl.TEXTURE6);
  gl.bindTexture(gl.TEXTURE_2D, hist);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.R16F, kit.COLS, ROWS, 0, gl.RED, gl.FLOAT, new Float32Array(kit.COLS * ROWS));
  for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.REPEAT]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
  const matrix = new Float32Array(16), peaks = new Float32Array(kit.COLS), heardAt = new Float32Array(600), events = [], lanes = [];
  const traces = Array.from({ length: 3 }, () => new Float32Array(512)), snare = snares(heard);  // (the scope's last three frames)
  const MOODS = ["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"], held = [{ v: -90, at: 0 }, { v: -90, at: 0 }];
  let order = MOODS.slice(), sorted = 0, head = 0, rowAt = 0, alarm = 0, shownBpm = 0, lastPart = -1, locked = false, built = 0, song = null, known = null, songAge = 0;
  let rmsL = -90, rmsR = -90, corr = 0, shortTerm = -90;
  const note = (t, what) => { events.unshift({ t, what }); events.length = Math.min(events.length, 4); };
  const clock = (t) => { const m = Math.floor(t / 60), sec = Math.floor(t - 60 * m); return `${m}:${sec < 10 ? "0" : ""}${sec}`; };
  const dim = [0.62, 0.68, 0.76], db = (x) => (x > 1e-6 ? 20 * Math.log10(x) : -90);
  return {
    hide: () => text.hide(),
    draw(f) {
      const { W, H, clock: c } = f, dt = f.real ?? f.dt, { w, h } = text.fit(), g = text.g, k = W / Math.max(w, 1), p = now.palette, t = c.time || 0;
      const beat = now.beat, info = now.info, curves = now.curves, length = info?.length || c.length || 0, accent = p.a, hot = p.hot, warn = p.warm;
      // what happened: a new song, a part, a build, the drop, the beat found
      if (song !== now.song) { song = now.song; known = null; songAge = 0; events.length = 0; lastPart = -1; heardAt.fill(0); }
      songAge += dt;
      if (info && known !== info) { known = info; note(t, "Song analyzed"); }  // (the analysis comes a moment after the song)
      if (!info && known !== false && songAge > 2) { known = false; note(t, "Listening by ear"); }
      if (info?.parts && now.part !== lastPart) { if (lastPart >= 0) note(t, `Part ${now.part + 1} of ${info.parts.length}`); lastPart = now.part; }
      if (now.dropped) { alarm = 1; note(t, "Drop"); }
      if (now.tension > 0.5 && !built) { built = 1; note(t, "Build"); } else if (now.tension < 0.2) built = 0;
      if (beat.lock > 0.6 && !locked) { locked = true; note(t, "Beat locked"); } else if (beat.lock < 0.3) locked = false;
      alarm *= Math.exp(-dt / 0.8);
      // the drums: kicks on the beat clock, snares the mids' jumps, hi-hats the highs'
      const snared = snare(dt);
      if (snared) lanes.push({ t, lane: 1, v: snared });
      if (kicked(heard, now)) lanes.push({ t, lane: 0, v: clamp(0.3 + heard.low) });
      if (heard.sparked) lanes.push({ t, lane: 2, v: clamp(heard.high * 1.5) });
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
      // the waterfall's newest row, 30 times a second
      rowAt += dt;
      if (rowAt > 1 / 30) {
        rowAt = Math.min(rowAt - 1 / 30, 1 / 30); head = (head + 1) % ROWS;  // (the remainder kept: even rows)
        for (let i = 0; i < kit.COLS; i++) row[i] = heard.levels[i];
        gl.activeTexture(gl.TEXTURE6);
        gl.bindTexture(gl.TEXTURE_2D, hist);
        gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, kit.COLS, 1, gl.RED, gl.FLOAT, row);
      }
      gl.disable(gl.BLEND);
      gl.useProgram(back.p);
      gl.uniform2f(back.at.u_res, W, H);
      gl.uniform1f(back.at.u_k, k);
      gl.uniform3fv(back.at.u_below, p.below); gl.uniform3fv(back.at.u_above, p.above); gl.uniform3fv(back.at.u_tone, warn);
      gl.uniform1f(back.at.u_alarm, alarm);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.enable(gl.BLEND);

      // the layout: three columns over the song's line. Narrower: the dial over the drums, or beside them on a low screen
      const wide = w >= 900 && h >= 540, low = !wide && w > 1.3 * h, m = wide ? 32 : 16, top = 48, side = wide ? clamp(w * 0.22, 230, 340) : 0;
      const line = { x: m, y: h - (wide ? 116 : low ? 96 : 150), w: w - 2 * m, h: low ? 48 : 60 }, bottom = line.y - 44;
      const css = (cl, a = 1) => `rgba(${Math.round(255 * clamp(cl[0]))},${Math.round(255 * clamp(cl[1]))},${Math.round(255 * clamp(cl[2]))},${a})`;
      const write = (x, y, words, alpha = 0.55, align = "left", size = 11, weight = 400, colour = null) => {
        g.font = `${weight} ${size}px ${FONT}`; g.textAlign = align; g.fillStyle = colour ? css(colour, alpha) : `rgba(200,208,222,${alpha})`; g.fillText(words, x, y);
      };
      const corners = (x, y, bw, bh) => {  // (corners only: a frame that does not box things in)
        const q = 7;
        pen.ink(dim, 0.2, 1);
        pen.at(x, y + q, 0).to(x, y, 0).to(x + q, y, 0); pen.at(x + bw - q, y, 0).to(x + bw, y, 0).to(x + bw, y + q, 0);
        pen.at(x, y + bh - q, 0).to(x, y + bh, 0).to(x + q, y + bh, 0); pen.at(x + bw - q, y + bh, 0).to(x + bw, y + bh, 0).to(x + bw, y + bh - q, 0);
      };
      const arc = (x, y, r, a0, a1, steps) => { pen.at(x + Math.sin(a0) * r, y - Math.cos(a0) * r, 0); for (let j = 1; j <= steps; j++) { const a = mix(a0, a1, j / steps); pen.to(x + Math.sin(a) * r, y - Math.cos(a) * r, 0); } };
      const spoke = (x, y, a, r0, r1) => pen.at(x + Math.sin(a) * r0, y - Math.cos(a) * r0, 0).to(x + Math.sin(a) * r1, y - Math.cos(a) * r1, 0);

      // the top line: the genre, an alarm in the middle, the beat's lock
      const styles = (info?.styles || []).filter((x) => x[0] !== now.genre).slice(0, wide ? 3 : 1).map((x) => x[0]);
      write(m, top - 18, [now.genre || (now.saved ? "Song" : "Listening by ear"), ...styles].join(" · ").slice(0, wide ? 70 : 34));
      if (wide) write(w - m, top - 18, `Beat lock ${Math.round(100 * beat.lock)} %`, 0.45, "right");
      if (alarm > 0.03) write(w / 2, top - 16, "Drop", alarm, "center", 15, 600, warn);
      else if (now.tension > 0.35) write(w / 2, top - 16, `Build ${Math.round(100 * now.tension)} %`, 0.4 + 0.6 * now.tension, "center", 13, 500, warn);

      // the middle: the tempo, and under it the dial (on a narrow screen above the drums)
      const drumsShown = wide || low || h >= 560;  // (a small screen keeps the tempo and the song's line)
      const drums = wide ? { x: m, y: bottom - 84, w: side, h: 84 } : low ? { x: w * 0.52, y: (top + bottom) / 2 - 38, w: w * 0.48 - m, h: 76 } : { x: m, y: line.y - 120, w: w - 2 * m, h: 76 };
      const cx = low ? w * 0.26 : w / 2, bpmY = top + (wide ? 40 : 34), dialTop = bpmY + 34;
      const room = Math.min(wide ? w - 2 * side - 6 * m : low ? w * 0.44 : w - 2 * m, (wide || low || !drumsShown ? bottom : drums.y - 16) - dialTop - 20);
      const R = room / 2 / 1.28, cy = dialTop + room / 2;
      const sure = beat.known || beat.lock > 0.4;  // (a tempo heard by ear only once the beat holds)
      shownBpm = follow(shownBpm, sure ? beat.bpm : 0, dt, 0.4);
      write(cx, bpmY, sure && shownBpm ? shownBpm.toFixed(1) : "–", 0.95, "center", wide ? 40 : 30, 300, hot);
      const cam = camelot(info?.key);
      const first = beat.down != null ? Math.round((beat.down - beat.anchor) / beat.period) : 0, bar = Math.max(1, Math.floor((beat.count - first) / beat.bar) + 1);
      write(cx, bpmY + 20, sure ? `BPM · bar ${bar} · beat ${beat.inBar + 1} of ${beat.bar}${cam ? ` · ${cam[0]}${cam[1]}` : ""}` : "Finding the beat", 0.55, "center");
      if (R >= 26) {  // (the dial: left out where there is no room for it)
        if (curves?.energy?.length && length) {  // the whole song's energy around the dial, its parts, the playhead
          const e = curves.energy, N = Math.min(e.length, 300), at = clamp(t / length);
          for (let i = 0; i <= N; i++) {
            const f2 = i / N, v = e[Math.min(Math.floor(f2 * (e.length - 1)), e.length - 1)] / 255, a = f2 * TAU, r = R * (1.02 + 0.18 * v);
            if (i) pen.ink(f2 <= at ? accent : dim, f2 <= at ? 0.9 : 0.22, 1.3).to(cx + Math.sin(a) * r, cy - Math.cos(a) * r, 0); else pen.at(cx, cy - r, 0);
          }
          for (const [s] of info.parts) { pen.ink(dim, 0.4, 1); spoke(cx, cy, (s / length) * TAU, R * 0.97, R * 1.24); }
          pen.ink(hot, 1.2, 1.6); spoke(cx, cy, at * TAU, R * 0.9, R * 1.27);
        } else { pen.ink(dim, 0.28, 1); arc(cx, cy, R, 0, TAU, 96); }
        for (let i = 0; i < 60; i++) { const long = i % 5 === 0; pen.ink(dim, long ? 0.38 : 0.16, 1); spoke(cx, cy, (i / 60) * TAU, R * 0.92, R * (long ? 0.86 : 0.895)); }
        const steps = 4 * beat.bar, step = Math.floor(((beat.inBar + clamp(beat.pos - Math.floor(beat.pos))) / beat.bar) * steps) % steps;
        for (let i = 0; i < steps; i++) {  // the bar's sixteen steps, the one now lit
          const on = i === step && beat.lock > 0.3, down = i % 4 === 0;
          pen.ink(on ? (down ? hot : accent) : dim, on ? 1.4 : down ? 0.34 : 0.14, on ? 3 : 2);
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
            pen.ink(j ? accent : hot, clamp(6 / (d + 2)) * (j ? 0.5 / j : 1.1), 1.2).at(x0, y0, 0).to(x1, y1, 0);
          }
        });
        pen.ink(dim, 0.12, 1).at(cx - R * 0.6, cy, 0).to(cx + R * 0.6, cy, 0).at(cx, cy - R * 0.6, 0).to(cx, cy + R * 0.6, 0);
        write(cx, cy - R * 0.64, "M", 0.3, "center", 10); write(cx - R * 0.66, cy + 4, "L", 0.3, "center", 10); write(cx + R * 0.66, cy + 4, "R", 0.3, "center", 10);
      }
      // what happened, in one line under the dial
      if (events.length) {
        const words = events.slice().reverse().map((e) => `${clock(e.t)} ${e.what}`).slice(wide ? 0 : -2).join("   ·   ");
        write(w / 2, line.y - 27, words, 0.5, "center");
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
      if (drumsShown) {
        const lx = drums.x + 58, lw = drums.w - 62;  // (the lanes, after their names)
        corners(drums.x, drums.y, drums.w, drums.h);
        write(drums.x, drums.y - 9, "Drums · 2 bars");
        if (beat.lock > 0.3) for (let b = Math.ceil((t - span - beat.anchor) / beat.period); ; b++) {
          const bt = beat.anchor + b * beat.period, x = lx + lw * (1 - (t - bt) / span);
          if (bt > t) break;
          pen.ink(dim, beat.down != null && Math.round((bt - beat.down) / beat.period) % beat.bar === 0 ? 0.32 : 0.1, 1).at(x, drums.y + 4, 0).to(x, drums.y + drums.h - 4, 0);
        }
        ["Kick", "Snare", "Hi-hat"].forEach((name, i) => write(drums.x + 6, drums.y + 20 + i * 25, name, 0.35));
        for (const e of lanes) {
          const x = lx + lw * (1 - (t - e.t) / span), y = drums.y + 16 + e.lane * 25, fresh = Math.exp(-(t - e.t) * 3);
          pen.ink(e.lane === 0 ? hot : e.lane === 1 ? accent : p.b, 0.45 + 0.9 * fresh, 2).at(x, y - 8 * e.v, 0).to(x, y + 8 * e.v, 0);
        }
      }

      if (wide) {
        // left: the spectrum with its peaks, and its last seconds as a waterfall
        const sp = { x: m, y: top + 14, w: side, h: 104 }, wf = { x: m, y: sp.y + sp.h + 34, w: side, h: drums.y - 34 - (sp.y + sp.h + 34) };
        corners(sp.x, sp.y, sp.w, sp.h);
        write(sp.x, sp.y - 9, "Spectrum · 36 Hz to 15 kHz");
        for (let i = 0; i < kit.COLS; i++) {
          const v = heard.levels[i], x = sp.x + 4 + (i + 0.5) * ((sp.w - 8) / kit.COLS), base = sp.y + sp.h - 4, tall = sp.h - 10;
          peaks[i] = v >= peaks[i] ? v : Math.max(v, peaks[i] - dt * 0.6);
          pen.ink(tint(accent, hot, v * v), 0.3 + 0.9 * v, 1.6).at(x, base, 0).to(x, base - v * tall, 0);
          pen.ink(hot, 0.55, 1.2).at(x - 1.3, base - 1 - peaks[i] * tall, 0).to(x + 1.3, base - 1 - peaks[i] * tall, 0);
        }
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
          gl.uniform3fv(fall.at.u_tone, accent); gl.uniform3fv(fall.at.u_hot, hot);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
        // right: the moods (now, and a mark for the whole song), the key, the levels
        const rx = w - m - side, bar = (y, name, v, colour, value, mark = null, from = 0) => {
          const x0 = rx + 84, x1 = rx + side - 52;
          write(rx + 4, y + 4, name, 0.45);
          pen.ink(dim, 0.14, 1).at(x0, y, 0).to(x1, y, 0);
          pen.ink(colour, 0.95, 2.4).at(mix(x0, x1, clamp(Math.min(from, v))), y, 0).to(mix(x0, x1, clamp(Math.max(from, v))), y, 0);
          if (mark != null) { const xm = mix(x0, x1, clamp(mark)); pen.ink(hot, 0.7, 1.2).at(xm, y - 5, 0).to(xm, y + 5, 0); }
          write(rx + side - 4, y + 4, value, 0.75, "right");
        };
        const moodY = top + 14, keyY = moodY + 7 * 16 + 40, levelY = keyY + 96 + 40;
        write(rx, moodY - 9, "Mood · now and the song");
        corners(rx, moodY, side, 7 * 16 + 8);
        order.forEach((name, i) => bar(moodY + 14 + i * 16, name[0].toUpperCase() + name.slice(1), now.traits[name] || 0, accent, `${Math.round(100 * (now.traits[name] || 0))} %`, info?.moods?.[name]));
        write(rx, keyY - 9, "Key · Camelot wheel");
        corners(rx, keyY, side, 96);
        const kr = 38, kx = rx + 12 + kr, ky = keyY + 48;
        for (let i = 0; i < 12; i++) for (const ring of ["B", "A"]) {
          const num = i + 1, a0 = ((num % 12) / 12) * TAU - TAU / 24 + 0.03, r = ring === "B" ? kr : kr * 0.68;
          const hit = cam && cam[0] === num && cam[1] === ring, near = cam && !hit && ((cam[1] === ring && (Math.abs(cam[0] - num) === 1 || Math.abs(cam[0] - num) === 11)) || (cam[0] === num && cam[1] !== ring));
          pen.ink(hit ? hot : near ? accent : dim, hit ? 1.4 : near ? 0.7 : 0.18, hit ? 3.2 : 2);
          arc(kx, ky, r, a0, a0 + TAU / 12 - 0.06, 3);
        }
        write(kx + kr + 18, ky - 4, cam ? `${cam[0]}${cam[1]}` : "–", 0.95, "left", 24, 300, hot);
        write(kx + kr + 18, ky + 14, info?.key || "No key yet", 0.55);
        if (cam) {
          const nb = (x) => ((x + 11) % 12) + 1;
          write(kx + kr + 18, ky + 30, `Mixes with ${nb(cam[0] - 1)}${cam[1]} · ${nb(cam[0] + 1)}${cam[1]} · ${cam[0]}${cam[1] === "A" ? "B" : "A"}`, 0.4);
        }
        const rows = Math.max(0, Math.min(6, Math.floor((bottom - levelY - 8) / 17)));
        if (rows >= 3) {
          write(rx, levelY - 9, "Levels");
          corners(rx, levelY, side, rows * 17 + 6);
          const dbBar = (v) => clamp((v + 48) / 48), list = [
            ["Left", dbBar(rmsL), accent, `${Math.max(rmsL, -90).toFixed(0)} dB`, dbBar(held[0].v)],
            ["Right", dbBar(rmsR), accent, `${Math.max(rmsR, -90).toFixed(0)} dB`, dbBar(held[1].v)],
            ["Stereo", 0.5 + 0.5 * corr, corr < 0 ? warn : p.b, corr.toFixed(2), null, 0.5],
            ["Last 3 s", dbBar(shortTerm), accent, `${Math.max(shortTerm, -90).toFixed(0)} dB`],
            ["Strength", now.intensity, hot, `${Math.round(100 * now.intensity)} %`],
            ["Build", now.tension, warn, `${Math.round(100 * now.tension)} %`],
          ];
          list.slice(0, rows).forEach(([name, v, colour, value, mark, from], i) => bar(levelY + 13 + i * 17, name, v, colour, value, mark, from || 0));
        }
      }
      kit.flush(lineView(matrix, w, h), W, H);
      return 0.75 + 0.5 * alarm;
    },
  };
}
// points of the page (x right, y down) to the pen's lines (at depth 7 a line has the width it is given, and full light)
const lineView = (m, w, h) => { m.fill(0); m[0] = 14 / w; m[5] = -14 / h; m[12] = -7; m[13] = 7; m[15] = 7; return m; };

export const THEMES = { pulse, telemetry };
