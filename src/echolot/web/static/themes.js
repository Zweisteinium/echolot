// Themes for the stage (static/visualizer.js): each a whole other scene instead of the fountain, chosen on the
// stage's picture settings. They hear the same sound and feel the same song (static/feel.js), and their light
// gets the same glow.
// - pulse: ink in water, pushed and coloured by each part of the music, the way it feels
// - telemetry: the song as a desk of instruments: its spectrum, drums, moods, key and curves, in lines and type
// - silk: one ribbon of fine threads, drifting and folding, that shines where it turns to you

const TAU = 2 * Math.PI;
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);
const mix = (a, b, f) => a + (b - a) * f;
const frac = (x) => x - Math.floor(x);
const follow = (now, to, dt, tau) => now + (to - now) * (1 - Math.exp(-dt / tau));
// a kick: on the beat clock once it is sure (the onsets alone miss some), unless the song has gone quiet
const kicked = (heard, now) => (now.beat.hit && now.beat.lock > 0.5 ? now.hush < 0.3 || heard.kick > 0.5 : heard.beat);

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
  const layer = document.createElement("canvas");
  layer.className = "stage-canvas stage-layer";
  layer.setAttribute("aria-hidden", "true");
  kit.canvas.after(layer);
  const g = layer.getContext("2d");
  return {
    g,
    fit() {  // (its size: the window's, in device pixels)
      const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(layer.clientWidth * dpr), h = Math.round(layer.clientHeight * dpr);
      if (layer.width !== w || layer.height !== h) { layer.width = w; layer.height = h; }
      layer.hidden = false;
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
  let jet = Math.random() * TAU, spin = 1, midWas = 0, midFlux = 0, sinceSnare = 1, flash = 0, wander = 0, turn = 0, part = -1, song = null;
  let sides = [0.5, 0.5];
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
      const { W, H, still } = f, dt = Math.min(f.dt, 1 / 30), p = now.palette, I = now.intensity, lively = now.lively, aspect = W / H;
      const [sw, sh] = windowed(kit, SIM);
      vel.size(sw, sh); press.size(sw, sh); div.size(sw, sh); curl.size(sw, sh);
      dye.size(...windowed(kit, 720));
      // positions in parts of the short side from the middle, to the sheet's 0 to 1
      const ax = Math.max(aspect, 1), ay = Math.max(1 / aspect, 1), spot = (x, y) => ({ x: 0.5 + x / ax, y: 0.5 + y / ay });
      const push = (x, y, dx, dy, size) => pushes.push({ ...spot(x, y), size, add: [dx * SIM, dy * SIM, 0] });
      const drip = (x, y, colour, size) => inks.push({ ...spot(x, y), size, add: colour });
      const live = (0.35 + 0.65 * lively) * still, force = (0.5 + 0.9 * I) * live;
      if (song !== now.info || now.fresh) {  // a new song: its colours let into the water, softly
        song = now.info;
        for (let i = 0; i < 5; i++) { const a = jet + i * 1.3, r = 0.15 + 0.2 * Math.random(); drip(Math.cos(a) * r, Math.sin(a) * r, scaled(i % 2 ? p.a : p.b, 0.5), 0.09); push(Math.cos(a) * r, Math.sin(a) * r, -Math.sin(a) * 1.5, Math.cos(a) * 1.5, 0.08); }
      }
      if (now.part !== part) { part = now.part; spin = -spin; }
      // a kick: jets out of the middle, turned on by the golden angle each time, four on a bar's first beat
      if (kicked(heard, now) && heard.loud > 0.03) {
        const hit = clamp(0.35 + 0.8 * heard.low) * force, n = now.beat.barHit && now.beat.lock > 0.5 ? 4 : 2;
        jet += 2.39996;
        for (let j = 0; j < n; j++) {
          const a = jet + (j * TAU) / n, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * 0.03, cy * 0.03, cx * (1.2 + 3.2 * hit), cy * (1.2 + 3.2 * hit), 0.035 + 0.02 * hit);
          drip(cx * 0.04, cy * 0.04, scaled(j % 2 && n === 4 ? p.b : p.a, 0.25 + 0.9 * hit), 0.022 + 0.012 * hit);
        }
      }
      // a snare: a ring that spins, in the song's second colour
      const mid = 0.5 * (heard.bands[4] + heard.bands[5]), jump = Math.max(mid - midWas, 0);
      sinceSnare += dt;
      if (jump > 0.1 + 1.5 * midFlux && sinceSnare > 0.12 && heard.loud > 0.03) {
        const hit = clamp(jump * 4) * force, r = 0.2 + 0.08 * Math.random(), a0 = Math.random() * TAU;
        for (let j = 0; j < 6; j++) {
          const a = a0 + (j * TAU) / 6, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * r, cy * r, -cy * spin * (0.8 + 2.4 * hit), cx * spin * (0.8 + 2.4 * hit), 0.035);
          drip(cx * r, cy * r, scaled(p.b, 0.2 + 0.7 * hit), 0.018);
        }
        sinceSnare = 0;
      }
      midFlux = follow(midFlux, jump, dt, 1.2);
      midWas = follow(midWas, mid, dt, 0.05);
      // the hi-hats: flecks of light near the edge, on the side that sounds louder
      if (heard.sparked && heard.high > 0.15) {
        const a = Math.random() * TAU, r = 0.32 + 0.16 * Math.random(), x = Math.cos(a) * r * (sides[1] > sides[0] ? 1 : -1) * Math.sign(Math.cos(a) || 1);
        drip(Math.abs(x) * (sides[1] > sides[0] ? 1 : -1), Math.sin(a) * r, scaled(p.hot, 0.15 + 0.5 * heard.high * live), 0.012);
        push(x, Math.sin(a) * r, -Math.sin(a) * 1.2 * live, Math.cos(a) * 1.2 * live, 0.02);
      }
      // the voice and the melody: two currents, left and right, as loud as the song's two sides
      let l2 = 0, r2 = 0;
      for (let i = 0; i < heard.left.length; i += 4) { l2 += heard.left[i] * heard.left[i]; r2 += heard.right[i] * heard.right[i]; }
      const both = l2 + r2 || 1;
      sides = [follow(sides[0], l2 / both, dt, 0.3), follow(sides[1], r2 / both, dt, 0.3)];
      const sung = clamp(0.6 + 0.6 * (now.traits.voice || 0.5)) * clamp(heard.mid * 2.2);  // (a melody without words moves it too)
      wander += dt * (0.25 + 1.1 * heard.mid) * still;
      if (sung > 0.03) for (const [side, share] of [[-1, sides[0]], [1, sides[1]]]) {
        const x = side * (0.22 + 0.12 * Math.sin(wander * 0.7 + side)), y = 0.24 * Math.sin(wander * 1.13 + side * 2.1);
        const dx = side * 0.084 * Math.cos(wander * 0.7 + side), dy = 0.27 * Math.cos(wander * 1.13 + side * 2.1), d = Math.hypot(dx, dy) || 1;
        const by = sung * share * 2;  // (as much ink in a calm song, only slower)
        push(x, y, (dx / d) * 1.6 * by * (0.5 + 0.7 * lively), (dy / d) * 1.6 * by * (0.5 + 0.7 * lively), 0.03);
        drip(x, y, scaled(tint(p.a, p.b, 0.5 + 0.5 * Math.sin(wander * 0.4)), 2.2 * by * dt), 0.022);
      }
      // the drop: a burst all around, in the warm colour and white
      if (now.dropped) {
        flash = 1;
        for (let j = 0; j < 12; j++) {
          const a = jet + (j * TAU) / 12, cx = Math.cos(a), cy = Math.sin(a);
          push(cx * 0.05, cy * 0.05, cx * 5.5 * still, cy * 5.5 * still, 0.05);
          drip(cx * 0.07, cy * 0.07, scaled(j % 2 ? p.warm : p.hot, 1.2), 0.035);
        }
      }
      flash *= Math.exp(-dt / 0.35);
      turn = follow(turn, spin * (0.05 * heard.low * lively + 0.45 * now.tension) * still, dt, 0.4);

      gl.disable(gl.BLEND);
      if (pushes.length) splats(vel, pushes.splice(0));
      if (inks.length) splats(dye, inks.splice(0));
      const middle = (u) => gl.uniform2f(u.u_scale, sw / SIM, sh / SIM);
      run(P.stir, vel.b, { u_vel: vel.a }, (u) => { middle(u); gl.uniform4f(u.u_field, turn, 0.6 * now.tension * still, 0.5, 0.5); gl.uniform1f(u.u_dt, dt); });
      vel.swap();
      run(P.curl, curl, { u_vel: vel.a });
      run(P.swirl, vel.b, { u_vel: vel.a, u_curl: curl }, (u) => { gl.uniform1f(u.u_curlBy, (2 + 9 * lively * I + 20 * now.drop) * still); gl.uniform1f(u.u_dt, dt); });
      vel.swap();
      run(P.spread, div, { u_vel: vel.a });
      run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 0.8));
      press.swap();
      for (let i = 0; i < 20; i++) { run(P.press, press.b, { u_p: press.a, u_div: div }, (u) => gl.uniform1f(u.u_keep, 1)); press.swap(); }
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
      gl.uniform1f(P.ink.at.u_flash, 0.8 * flash);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return 0.55 + 0.5 * flash + 0.2 * I;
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
  const matrix = new Float32Array(16), peaks = new Float32Array(kit.COLS), heardAt = new Float32Array(600), traces = [], events = [], lanes = [];
  const MOODS = ["aggressive", "happy", "party", "relaxed", "sad", "dance", "voice"], held = [{ v: -90, at: 0 }, { v: -90, at: 0 }];
  let order = MOODS.slice(), head = 0, rowAt = 0, midWas = 0, midFlux = 0, sinceSnare = 1, alarm = 0, shownBpm = 0, lastPart = -1, locked = false, built = 0, song = null;
  let rmsL = -90, rmsR = -90, corr = 0, shortTerm = -90;
  const say = (t, what) => { events.unshift({ t, what }); events.length = Math.min(events.length, 4); };
  const clock = (t) => { const m = Math.floor(t / 60), sec = Math.floor(t - 60 * m); return `${m}:${sec < 10 ? "0" : ""}${sec}`; };
  const dim = [0.62, 0.68, 0.76], db = (x) => (x > 1e-6 ? 20 * Math.log10(x) : -90);
  return {
    hide: () => text.hide(),
    draw(f) {
      const { dt, W, H, clock: c } = f, { w, h } = text.fit(), g = text.g, k = W / Math.max(w, 1), p = now.palette, t = c.time || 0;
      const beat = now.beat, info = now.info, curves = now.curves, length = info?.length || 0, accent = p.a, hot = p.hot, warn = p.warm;
      // what happened: a new song, a part, a build, the drop, the beat found
      if (song !== info) { song = info; events.length = 0; lastPart = -1; heardAt.fill(0); say(t, info ? "Song analyzed" : "Listening by ear"); }
      if (info?.parts && now.part !== lastPart) { if (lastPart >= 0) say(t, `Part ${now.part + 1} of ${info.parts.length}`); lastPart = now.part; }
      if (now.dropped) { alarm = 1; say(t, "Drop"); }
      if (now.tension > 0.5 && !built) { built = 1; say(t, "Build"); } else if (now.tension < 0.2) built = 0;
      if (beat.lock > 0.6 && !locked) { locked = true; say(t, "Beat locked"); } else if (beat.lock < 0.3) locked = false;
      alarm *= Math.exp(-dt / 0.8);
      // the drums: kicks on the beat clock, snares the mids' jumps, hi-hats the highs'
      const mid = 0.5 * (heard.bands[4] + heard.bands[5]), jump = Math.max(mid - midWas, 0);
      sinceSnare += dt;
      if (jump > 0.1 + 1.5 * midFlux && sinceSnare > 0.12) { lanes.push({ t, lane: 1, v: clamp(jump * 4) }); sinceSnare = 0; }
      midFlux = follow(midFlux, jump, dt, 1.2);
      midWas = follow(midWas, mid, dt, 0.05);
      if (kicked(heard, now)) lanes.push({ t, lane: 0, v: clamp(0.3 + heard.low) });
      if (heard.sparked) lanes.push({ t, lane: 2, v: clamp(heard.high * 1.5) });
      // levels and the stereo field from the samples: loudness (RMS), the peaks held half a second, then falling
      let l2 = 0, r2 = 0, lr = 0, pl = 0, pr = 0;
      const n = heard.left.length;
      for (let i = 0; i < n; i++) { const a = heard.left[i], b = heard.right[i]; l2 += a * a; r2 += b * b; lr += a * b; pl = Math.max(pl, Math.abs(a)); pr = Math.max(pr, Math.abs(b)); }
      rmsL = follow(rmsL, db(Math.sqrt(l2 / n)), dt, 0.15); rmsR = follow(rmsR, db(Math.sqrt(r2 / n)), dt, 0.15);
      shortTerm = follow(shortTerm, db(Math.sqrt((l2 + r2) / (2 * n))), dt, 1.5);
      [pl, pr].forEach((x, i) => { const v = db(x); if (v >= held[i].v) Object.assign(held[i], { v, at: t }); else if (t - held[i].at > 0.5) held[i].v = Math.max(v, held[i].v - dt * 40); });
      corr = follow(corr, l2 * r2 > 1e-12 ? lr / Math.sqrt(l2 * r2) : 0, dt, 0.3);
      if (length) { const i = Math.min(Math.floor((t / length) * heardAt.length), heardAt.length - 1); heardAt[i] = Math.max(heardAt[i], heard.peak); }
      if (beat.barHit || !order.length) order = MOODS.slice().sort((a, b) => (now.traits[b] || 0) - (now.traits[a] || 0));  // (sorted again on each bar, not each frame)
      // the waterfall's newest row, 30 times a second
      rowAt += dt;
      if (rowAt > 1 / 30) {
        rowAt = 0; head = (head + 1) % ROWS;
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

      // the layout: three columns over the song's line, or on a narrow screen the middle column alone
      const wide = w >= 900 && h >= 540, m = wide ? 32 : 16, top = 48, side = wide ? clamp(w * 0.22, 230, 340) : 0;
      const line = { x: m, y: h - (wide ? 116 : 150), w: w - 2 * m, h: 60 }, bottom = line.y - 44;
      const css = (cl, a = 1) => `rgba(${Math.round(255 * clamp(cl[0]))},${Math.round(255 * clamp(cl[1]))},${Math.round(255 * clamp(cl[2]))},${a})`;
      const say2 = (x, y, words, alpha = 0.55, align = "left", size = 11, weight = 400, colour = null) => {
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
      say2(m, top - 18, `${now.genre || "Listening"}${info?.styles?.length ? " · " + info.styles.filter((x) => x[0] !== now.genre).slice(0, wide ? 3 : 1).map((x) => x[0]).join(" · ") : ""}`.slice(0, wide ? 70 : 34));
      if (wide) say2(w - m, top - 18, `Beat lock ${Math.round(100 * beat.lock)} %`, 0.45, "right");
      if (alarm > 0.03) say2(w / 2, top - 16, "Drop", alarm, "center", 15, 600, warn);
      else if (now.tension > 0.35) say2(w / 2, top - 16, `Build ${Math.round(100 * now.tension)} %`, 0.4 + 0.6 * now.tension, "center", 13, 500, warn);

      // the middle: the tempo, and under it the dial
      const cx = w / 2, bpmY = top + (wide ? 40 : 34), dialTop = bpmY + 34, room = Math.min(wide ? w - 2 * side - 6 * m : w - 2 * m, bottom - dialTop - 20);
      const R = Math.max(room / 2 / 1.28, 30), cy = dialTop + room / 2;
      shownBpm = follow(shownBpm, beat.bpm || 0, dt, 0.4);
      say2(cx, bpmY, shownBpm ? shownBpm.toFixed(1) : "–", 0.95, "center", wide ? 40 : 30, 300, hot);
      const cam = camelot(info?.key);
      say2(cx, bpmY + 20, `BPM · bar ${Math.floor(beat.count / beat.bar) + 1} · beat ${beat.inBar + 1} of ${beat.bar}${cam ? ` · ${cam[0]}${cam[1]}` : ""}`, 0.55, "center");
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
      const scope = new Float32Array(512);
      for (let i = 0; i < 256; i++) { const a = heard.left[i * 2] || 0, b = heard.right[i * 2] || 0; scope[2 * i] = (b - a) * 0.7071; scope[2 * i + 1] = (a + b) * 0.7071; }
      traces.unshift(scope); traces.length = Math.min(traces.length, 3);
      const gain = (R * 0.6) / Math.max(0.2, Math.max(pl, pr) * 1.1);
      traces.forEach((tr, j) => {
        for (let i = 1; i < 256; i++) {
          const x0 = cx + tr[2 * i - 2] * gain, y0 = cy - tr[2 * i - 1] * gain, x1 = cx + tr[2 * i] * gain, y1 = cy - tr[2 * i + 1] * gain, d = Math.hypot(x1 - x0, y1 - y0);
          pen.ink(j ? accent : hot, clamp(6 / (d + 2)) * (j ? 0.5 / j : 1.1), 1.2).at(x0, y0, 0).to(x1, y1, 0);
        }
      });
      pen.ink(dim, 0.12, 1).at(cx - R * 0.6, cy, 0).to(cx + R * 0.6, cy, 0).at(cx, cy - R * 0.6, 0).to(cx, cy + R * 0.6, 0);
      say2(cx, cy - R * 0.64, "M", 0.3, "center", 10); say2(cx - R * 0.66, cy + 4, "L", 0.3, "center", 10); say2(cx + R * 0.66, cy + 4, "R", 0.3, "center", 10);
      // what happened, in one line under the dial
      if (events.length) {
        const words = events.slice().reverse().map((e) => `${clock(e.t)} ${e.what}`).slice(wide ? 0 : -2).join("   ·   ");
        say2(cx, line.y - 27, words, 0.5, "center");
      }

      // the song's line: what has been heard, its energy over the whole length, the parts, the playhead
      corners(line.x, line.y, line.w, line.h);
      say2(line.x, line.y - 9, `Song · ${clock(t)} of ${clock(length)}`);
      if (wide) say2(line.x + line.w, line.y - 9, "Heard · energy · parts", 0.4, "right");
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
      const drums = wide ? { x: m, y: bottom - 84, w: side, h: 84 } : { x: m, y: line.y - 120, w: w - 2 * m, h: 76 };
      const span = (beat.period || 0.5) * 2 * beat.bar;
      corners(drums.x, drums.y, drums.w, drums.h);
      say2(drums.x, drums.y - 9, "Drums · 2 bars");
      for (let i = lanes.length - 1; i >= 0; i--) if (t - lanes[i].t > span || lanes[i].t > t + 1) lanes.splice(i, 1);
      if (beat.lock > 0.3) for (let b = Math.ceil((t - span - beat.anchor) / beat.period); ; b++) {
        const bt = beat.anchor + b * beat.period, x = drums.x + drums.w * (1 - (t - bt) / span);
        if (bt > t) break;
        pen.ink(dim, beat.down != null && Math.round((bt - beat.down) / beat.period) % beat.bar === 0 ? 0.32 : 0.1, 1).at(x, drums.y + 4, 0).to(x, drums.y + drums.h - 4, 0);
      }
      ["Kick", "Snare", "Hi-hat"].forEach((name, i) => say2(drums.x + 6, drums.y + 20 + i * 25, name, 0.35));
      for (const e of lanes) {
        const x = drums.x + drums.w * (1 - (t - e.t) / span), y = drums.y + 16 + e.lane * 25, fresh = Math.exp(-(t - e.t) * 3);
        pen.ink(e.lane === 0 ? hot : e.lane === 1 ? accent : p.b, 0.45 + 0.9 * fresh, 2).at(x, y - 8 * e.v, 0).to(x, y + 8 * e.v, 0);
      }

      if (wide) {
        // left: the spectrum with its peaks, and its last seconds as a waterfall
        const sp = { x: m, y: top + 14, w: side, h: 104 }, wf = { x: m, y: sp.y + sp.h + 34, w: side, h: drums.y - 34 - (sp.y + sp.h + 34) };
        corners(sp.x, sp.y, sp.w, sp.h);
        say2(sp.x, sp.y - 9, "Spectrum · 36 Hz to 15 kHz");
        for (let i = 0; i < kit.COLS; i++) {
          const v = heard.levels[i], x = sp.x + 4 + (i + 0.5) * ((sp.w - 8) / kit.COLS), base = sp.y + sp.h - 4, tall = sp.h - 10;
          peaks[i] = v >= peaks[i] ? v : Math.max(v, peaks[i] - dt * 0.6);
          pen.ink(tint(accent, hot, v * v), 0.3 + 0.9 * v, 1.6).at(x, base, 0).to(x, base - v * tall, 0);
          pen.ink(hot, 0.55, 1.2).at(x - 1.3, base - 1 - peaks[i] * tall, 0).to(x + 1.3, base - 1 - peaks[i] * tall, 0);
        }
        if (wf.h > 36) {
          corners(wf.x, wf.y, wf.w, wf.h);
          say2(wf.x, wf.y - 9, "Waterfall · 6 s");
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
          say2(rx + 4, y + 4, name, 0.45);
          pen.ink(dim, 0.14, 1).at(x0, y, 0).to(x1, y, 0);
          pen.ink(colour, 0.95, 2.4).at(mix(x0, x1, clamp(Math.min(from, v))), y, 0).to(mix(x0, x1, clamp(Math.max(from, v))), y, 0);
          if (mark != null) { const xm = mix(x0, x1, clamp(mark)); pen.ink(hot, 0.7, 1.2).at(xm, y - 5, 0).to(xm, y + 5, 0); }
          say2(rx + side - 4, y + 4, value, 0.75, "right");
        };
        const moodY = top + 14, keyY = moodY + 7 * 16 + 40, levelY = keyY + 96 + 40;
        say2(rx, moodY - 9, "Mood · now and the song");
        corners(rx, moodY, side, 7 * 16 + 8);
        order.forEach((name, i) => bar(moodY + 14 + i * 16, name[0].toUpperCase() + name.slice(1), now.traits[name] || 0, accent, `${Math.round(100 * (now.traits[name] || 0))} %`, info?.moods?.[name]));
        say2(rx, keyY - 9, "Key · Camelot wheel");
        corners(rx, keyY, side, 96);
        const kr = 38, kx = rx + 12 + kr, ky = keyY + 48;
        for (let i = 0; i < 12; i++) for (const ring of ["B", "A"]) {
          const num = i + 1, a0 = ((num % 12) / 12) * TAU - TAU / 24 + 0.03, r = ring === "B" ? kr : kr * 0.68;
          const hit = cam && cam[0] === num && cam[1] === ring, near = cam && !hit && ((cam[1] === ring && (Math.abs(cam[0] - num) === 1 || Math.abs(cam[0] - num) === 11)) || (cam[0] === num && cam[1] !== ring));
          pen.ink(hit ? hot : near ? accent : dim, hit ? 1.4 : near ? 0.7 : 0.18, hit ? 3.2 : 2);
          arc(kx, ky, r, a0, a0 + TAU / 12 - 0.06, 3);
        }
        say2(kx + kr + 18, ky - 4, cam ? `${cam[0]}${cam[1]}` : "–", 0.95, "left", 24, 300, hot);
        say2(kx + kr + 18, ky + 14, info?.key || "No key yet", 0.55);
        if (cam) {
          const nb = (x) => ((x + 11) % 12) + 1;
          say2(kx + kr + 18, ky + 30, `Mixes with ${nb(cam[0] - 1)}${cam[1]} · ${nb(cam[0] + 1)}${cam[1]} · ${cam[0]}${cam[1] === "A" ? "B" : "A"}`, 0.4);
        }
        const rows = Math.max(0, Math.min(6, Math.floor((bottom - levelY - 8) / 17)));
        if (rows >= 3) {
          say2(rx, levelY - 9, "Levels");
          corners(rx, levelY, side, rows * 17 + 6);
          const dbBar = (v) => clamp((v + 48) / 48), list = [
            ["Left", dbBar(rmsL), accent, `${Math.max(rmsL, -90).toFixed(0)} dB`, dbBar(held[0].v)],
            ["Right", dbBar(rmsR), accent, `${Math.max(rmsR, -90).toFixed(0)} dB`, dbBar(held[1].v)],
            ["Stereo", 0.5 + 0.5 * corr, corr < 0 ? warn : p.b, corr.toFixed(2), null, 0.5],
            ["3 s loud", dbBar(shortTerm), accent, `${Math.max(shortTerm, -90).toFixed(0)} dB`],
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

// ---- silk: one ribbon of fine threads drifting through the dark, slowly, as if under water. It breathes with the
// loudness, a kick sends a ripple along it, the voice twists it. Where it folds towards you it shines. A build
// draws it tight and quick, the drop throws it wide, a new part of the song lets its colours slide across. Behind it
// a long exposure: where it has just been still glows
const THREADS = 56, LENGTH = 300, RIPPLES = 4;
const RIBBON = `#version 300 es
precision highp float;
uniform mat4 u_view;
uniform vec2 u_res;
uniform float u_px, u_time;
uniform vec3 u_eye;
uniform vec4 u_ph;              // the path's phases
uniform vec4 u_shape;           // the path's size (x, y, z) and the band's width
uniform vec4 u_twist;           // its turns, their phase, the colours' slide, the shimmer
uniform vec4 u_ripple[${RIPPLES}];   // where along it a ripple is (0 to 1), how strong
uniform vec3 u_a, u_b, u_hot;
uniform float u_lit;
out vec2 v_at;
out vec3 v_light;
const float TAU = 6.2831853;
vec3 spine(float u) {
  float a = u * TAU;
  return u_shape.xyz * vec3(sin(a * 0.75 + u_ph.x) + 0.28 * sin(a * 1.9 + u_ph.y),
    0.9 * sin(a * 1.2 + u_ph.z) + 0.3 * sin(a * 2.7 + 1.3 * u_ph.x),
    cos(a * 0.85 + 0.8 * u_ph.y) + 0.35 * sin(a * 2.2 + 1.1 * u_ph.z));
}
// a point of the band (u along, v across from -0.5 to 0.5), and which way its face looks
vec3 band(float u, float v, out vec3 face) {
  vec3 c = spine(u), t = normalize(spine(u + 0.003) - spine(u - 0.003));
  vec3 n = normalize(cross(t, normalize(vec3(0.2, 1.0, 0.1)))), b = cross(t, n);
  float turn = u_twist.x * TAU * u + u_twist.y + 0.6 * sin(u * 9.0 + u_time * 0.3);
  vec3 across = cos(turn) * n + sin(turn) * b;
  face = cross(t, across);
  float lift = 0.0;
  for (int i = 0; i < ${RIPPLES}; i++) { float d = (u - u_ripple[i].x) * 11.0; lift += u_ripple[i].y * exp(-d * d) * (1.0 + 0.8 * v); }
  float wide = u_shape.w * pow(sin(3.14159 * u), 0.7);
  return c + across * v * wide + face * lift * 0.35;
}
void main() {
  int seg = gl_VertexID / 6, k = gl_VertexID % 6;
  vec2 corner = vec2(k == 1 || k == 2 || k == 4 ? 1.0 : 0.0, k == 2 || k == 4 || k == 5 ? 1.0 : -1.0);
  float v = float(gl_InstanceID) / float(${THREADS - 1}) - 0.5, u0 = float(seg) / float(${LENGTH}), u1 = float(seg + 1) / float(${LENGTH});
  vec3 f0, f1, fa;
  vec3 pa = band(u0, v, f0), pb = band(u1, v, f1);
  vec4 A = u_view * vec4(pa, 1.0), B = u_view * vec4(pb, 1.0);
  if (A.w < 0.1 || B.w < 0.1) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec2 d = (B.xy / B.w - A.xy / A.w) * u_res * 0.5;
  float len = length(d);
  vec2 t = len > 1e-4 ? d / len : vec2(1.0, 0.0), n = vec2(-t.y, t.x);
  vec4 P = mix(A, B, corner.x);
  float w = 1.1 * u_px;
  P.xy += n * corner.y * w * 2.0 / u_res * P.w;  // (no caps: where two pieces met, a cap lit the joint twice)
  v_at = vec2(0.0, corner.y);
  // its light: the song's two colours across the band, a sheen where the face turns to you, glints that run along
  float u = mix(u0, u1, corner.x);
  vec3 pos = mix(pa, pb, corner.x), face = normalize(mix(f0, f1, corner.x)), view = normalize(u_eye - pos);
  float sheen = pow(abs(dot(face, normalize(view + vec3(0.0, 0.8, 0.0)))), 5.0);
  float across = fract(v + 0.5 + u_twist.z + 0.25 * sin(u * 5.0 + u_time * 0.2));
  vec3 colour = mix(u_a, u_b, smoothstep(0.0, 1.0, abs(across * 2.0 - 1.0)));
  float glint = pow(max(sin(v * 80.0 + u * 50.0 - u_time * 5.0), 0.0), 16.0) * u_twist.w;
  float ends = smoothstep(0.0, 0.1, u) * smoothstep(1.0, 0.86, u);
  v_light = (colour * (0.12 + 0.9 * sheen) + u_hot * (0.5 * pow(sheen, 24.0) + glint)) * u_lit * ends * clamp(6.0 / P.w, 0.4, 1.6);
  gl_Position = P;
}`;
const RIBBON_LIGHT = `#version 300 es
precision mediump float;
in vec2 v_at;
in vec3 v_light;
out vec4 o;
void main() { float a = 1.0 - abs(v_at.y); o = vec4(v_light * a * a, 1.0); }`;
const DIM = `#version 300 es
precision mediump float;
out vec4 o;
void main() { o = vec4(0.0); }`;
const LAY = `#version 300 es
precision highp float;
uniform sampler2D u_trail;
uniform vec2 u_size;
uniform vec3 u_below, u_above;
out vec4 o;
void main() {  // the exposure on the song's dark, with a grain that keeps the dark from banding
  vec2 uv = gl_FragCoord.xy / u_size;
  float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  vec3 back = mix(u_below, u_above, uv.y) * (1.3 - 0.9 * dot(uv - 0.5, uv - 0.5));
  o = vec4(back + texture(u_trail, uv).rgb + grain * 1.5 / 255.0, 1.0);
}`;
function silk(kit) {
  const { gl, heard, now } = kit;
  const ribbon = kit.program(RIBBON, RIBBON_LIGHT), dim = kit.program(FULL, DIM), lay = kit.program(FULL, LAY), trail = sheet(kit, gl.LINEAR);
  const proj = new Float32Array(16), cam = new Float32Array(16), view = new Float32Array(16), eye = [0, 0, 7], ripples = new Float32Array(4 * RIPPLES);
  const ph = [Math.random() * TAU, Math.random() * TAU, Math.random() * TAU], waves = [];
  let around = Math.random() * TAU, breath = 0.3, voice = 0.3, glow = 0, twist = 0, slide = 0, slideTo = 0, part = -1, bars = 0, tight = 0, thrown = 0;
  return {
    draw(f) {
      const { dt, W, H, time, still } = f, p = now.palette, lively = now.lively, I = now.intensity, beat = now.beat;
      // slow by nature: the loudness breathes over seconds, the voice over a second
      breath = follow(breath, heard.loud, dt, heard.loud > breath ? 0.4 : 2.2);
      voice = follow(voice, heard.mid * (0.5 + (now.traits.voice || 0.5)), dt, 1);
      tight = follow(tight, now.tension, dt, 0.5);
      thrown = Math.max(thrown * Math.exp(-dt / 1.6), now.dropped ? 1 : 0);
      glow = Math.max(glow * Math.exp(-dt / 1.2), now.dropped ? 1 : 0);
      const pace = (0.05 + 0.13 * breath + 0.1 * I * lively + 0.35 * tight) * still;
      ph[0] += dt * pace * 1.0; ph[1] += dt * pace * 0.77; ph[2] += dt * pace * 1.31;
      twist += dt * (0.08 + 0.5 * voice + 0.8 * tight) * still;
      around += dt * (0.025 + 0.04 * breath) * still;
      // a kick: a ripple runs along it (and only kicks that land, so that a calm song stays smooth)
      if (kicked(heard, now) && heard.loud > 0.04) waves.push({ at: -0.1, by: clamp(0.25 + 0.75 * heard.low) * (0.3 + 0.7 * lively) * (0.4 + 0.6 * I) * still });
      if (now.dropped) waves.push({ at: -0.1, by: 2.2 * still });
      for (const w of waves) { w.at += dt * (0.45 + 0.35 * I); w.by *= Math.exp(-dt / 2.5); }
      while (waves.length > RIPPLES || (waves.length && waves[0].at > 1.2)) waves.shift();
      ripples.fill(0);
      waves.forEach((w, i) => ripples.set([w.at, w.by], 4 * i));
      // a new part of the song (or every sixteen bars without them): its colours slide across the band
      if (now.part !== part) { part = now.part; slideTo += 0.5; }
      if (!now.info?.parts?.length && beat.barHit && beat.lock > 0.5 && ++bars % 16 === 0) slideTo += 0.5;
      slide = follow(slide, slideTo, dt, 1.2);
      // the view: circling slowly round it
      const aspect = W / H, far = 7.4 * Math.max(1, 1 / aspect) - 1.2 * thrown;  // (further back on a tall screen: it is wide)
      eye[0] = Math.sin(around) * far; eye[1] = 1.2 + 0.6 * Math.sin(time * 0.05); eye[2] = Math.cos(around) * far;
      kit.perspective(proj, 0.75, aspect, 0.1, 60);
      kit.lookAt(cam, eye, [0, 0, 0]);
      kit.multiply(view, proj, cam);
      // the exposure: last frame's faded (longer for a calm song), the ribbon added
      trail.size(...windowed(kit, 1080));
      gl.bindFramebuffer(gl.FRAMEBUFFER, trail.buffer);
      gl.viewport(0, 0, trail.w, trail.h);
      const keep = 0.72 + 0.2 * (1 - lively) - 0.1 * thrown;
      gl.enable(gl.BLEND);
      gl.blendColor(0, 0, 0, keep);
      gl.blendFunc(gl.ZERO, gl.CONSTANT_ALPHA);
      gl.useProgram(dim.p);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.blendFunc(gl.ONE, gl.ONE);
      const u = ribbon.at;
      gl.useProgram(ribbon.p);
      gl.uniformMatrix4fv(u.u_view, false, view);
      gl.uniform2f(u.u_res, trail.w, trail.h);
      gl.uniform1f(u.u_px, trail.w / Math.max(kit.canvas.clientWidth, 1));
      gl.uniform1f(u.u_time, time * still);
      gl.uniform3fv(u.u_eye, eye);
      gl.uniform4f(u.u_ph, ph[0], ph[1], ph[2], 0);
      gl.uniform4f(u.u_shape, 2.3, 1.1, 1.5, (0.5 + 0.55 * breath + 0.9 * thrown) * (1 - 0.55 * tight));
      gl.uniform4f(u.u_twist, 0.7 + 0.9 * voice + 1.5 * tight, twist, slide, clamp(heard.high * 1.6) * (0.3 + 0.7 * lively));
      gl.uniform4fv(u.u_ripple, ripples);
      gl.uniform3fv(u.u_a, p.a); gl.uniform3fv(u.u_b, p.b); gl.uniform3fv(u.u_hot, p.hot);
      gl.uniform1f(u.u_lit, (1 - keep) * (0.9 + 1.4 * breath + 1.5 * glow) * (1 - 0.6 * now.hush));
      gl.drawArraysInstanced(gl.TRIANGLES, 0, 6 * LENGTH, THREADS);
      kit.screen();
      gl.disable(gl.BLEND);
      gl.useProgram(lay.p);
      gl.activeTexture(gl.TEXTURE5);
      gl.bindTexture(gl.TEXTURE_2D, trail.texture);
      gl.uniform1i(lay.at.u_trail, 5);
      gl.uniform2f(lay.at.u_size, W, H);
      gl.uniform3fv(lay.at.u_below, p.below); gl.uniform3fv(lay.at.u_above, p.above);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return 0.7 + 0.5 * glow;
    },
  };
}

export const THEMES = { pulse, telemetry, silk };
