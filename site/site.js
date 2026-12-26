// The landing page's pictures. Two lines tell the story: the thick one is the original, the thin one your copy. They
// morph from one take or chapter to the next, from left to right. Without motion (the system's setting) they stand still.
(() => {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const N = 240, { sin, cos, PI, min, max, abs, exp, hypot } = Math;
  const clamp = (v, a = 0, b = 1) => min(max(v, a), b), mix = (a, b, t) => a + (b - a) * t;
  const ease = (t) => (t = clamp(t), t * t * (3 - 2 * t));
  const noise = (i) => { const s = sin(i * 127.1) * 43758.5453; return s - Math.floor(s); };
  const colour = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  // ---- the curves: x from 0 to 1, t in seconds, up is positive
  const song = (x, t) => {
    const u = x * 9 + t * 0.12;
    return 0.42 * sin(u) + 0.26 * sin(2.3 * u + 1.1) + 0.17 * sin(4.7 * u + 0.4 + 0.3 * sin(t * 0.3)) + 0.08 * sin(9.1 * u);
  };
  const CURVES = {  // the download beside the original
    recording: (x, t) => song(x, t) + 0.012 * sin(60 * x + 2 * t),
    cover: (x, t) => 0.8 * song(x * 0.93 + 0.02 * sin(7 * x) + 0.05, t) + 0.26 * sin(13 * x + 0.5 * t + 1),
    remix: (x, t) => 0.45 * song(x * 1.25, t) + 0.42 * (exp(-10 * (((x * 11 + 0.35 * t) % 1 + 1) % 1)) * 2 - 0.45),
    live: (x, t) => 0.95 * song(x + 0.045 * sin(5 * x + 0.4 * t), t) + 0.13 * sin(47 * x + 3 * t) * sin(9 * x + t),
    unsure: (x, t) => song(x, t) + 0.3 * sin(PI * x) * sin(6 * x + 0.9 * t),
    other: (x, t) => -0.7 * song(x * 1.4 + 0.3, t) + 0.2 * sin(17 * x - t),
  };
  const spectrum = (x, t) => {
    const dance = 0.1 * sin(38 * x + 2.2 * t) * sin(11 * x - 1.3 * t) + 0.05 * sin(83 * x + 3.1 * t);
    return 0.78 - 1.05 * x + dance * (1.1 - 0.7 * x) + 0.12 * exp(-90 * (x - 0.08) ** 2);
  };
  const cut = (x, t) => mix(spectrum(x, t), -0.86 + 0.015 * sin(70 * x + 2 * t), ease((x - 0.7) / 0.035));

  // ---- a canvas with the two lines
  class Lines {
    constructor(canvas, first) {
      Object.assign(this, { canvas, pen: canvas.getContext("2d"), seen: false, clock: 0, changed: -9, from: null, dust: 0 });
      this.scene = first;
      this.a = new Float32Array(N + 1);
      this.b = new Float32Array(N + 1);
      new ResizeObserver(() => this.size()).observe(canvas);
      new IntersectionObserver(([e]) => { this.seen = e.isIntersecting; this.run(); }).observe(canvas);
      matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { this.colours(); this.draw(); });
      this.colours();
    }
    colours() { this.ink = { original: colour("--teal"), copy: colour("--accent"), gap: colour("--gap") }; }
    size() {
      const { clientWidth: w, clientHeight: h } = this.canvas, d = min(devicePixelRatio || 1, 2);
      if (!w || !h) return;
      Object.assign(this, { w, h, d });
      this.canvas.width = w * d;
      this.canvas.height = h * d;
      this.draw();
    }
    show(scene) {
      if (scene === this.scene) return;
      this.from = { a: this.a.slice(), b: this.b.slice(), dust: this.dust };
      Object.assign(this, { scene, changed: this.clock });
      if (still) { this.from = null; this.draw(); }
    }
    run() {
      if (still || this.frame || !this.seen) return;
      let last = performance.now();
      const step = (now) => {
        this.frame = 0;
        if (!this.seen) return;
        this.clock += min((now - last) / 1000, 0.05);
        last = now;
        this.draw();
        this.frame = requestAnimationFrame(step);
      };
      this.frame = requestAnimationFrame(step);
    }
    draw() {
      const { pen: c, w, h, d, clock: t, scene, from } = this;
      if (!w) return;
      const age = t - this.changed, { a, b } = this, high = h * (scene.high ?? 0.4), mid = h / 2;
      const X = (i) => (i / N) * w, Y = (v) => mid - v * high;
      for (let i = 0; i <= N; i++) {
        const x = i / N, p = from ? ease(age * 1.15 - x * 0.7) : 1;  // the change runs from left to right
        const goA = scene.a(x, t), goB = scene.b(x, t);
        a[i] = p < 1 ? mix(from.a[i], goA, p) : goA;
        b[i] = p < 1 ? mix(from.b[i], goB, p) : goB;
      }
      this.dust = from ? mix(from.dust, scene.dust || 0, ease(age / 2.6)) : scene.dust || 0;
      c.setTransform(d, 0, 0, d, 0, 0);
      c.clearRect(0, 0, w, h);
      c.lineCap = c.lineJoin = "round";
      // what differs: fine strokes between the lines
      const apart = max(4, w / 170);
      c.strokeStyle = this.ink.gap;
      c.lineWidth = 1.25;
      for (let px = apart / 2; px < w; px += apart) {
        const i = Math.round((px / w) * N), off = abs(a[i] - b[i]) * high;
        if (off < 7) continue;
        c.globalAlpha = clamp((off - 7) / 40) * 0.75 * (1 - this.dust);
        c.beginPath(); c.moveTo(px, Y(a[i])); c.lineTo(px, Y(b[i])); c.stroke();
      }
      const line = (y) => { c.beginPath(); for (let i = 0; i <= N; i++) c.lineTo(X(i), Y(y[i])); c.stroke(); };
      const thick = clamp(w / 95, 7, 13);
      c.strokeStyle = c.fillStyle = this.ink.original;
      c.lineWidth = thick;
      c.globalAlpha = 0.5 * clamp(1 - this.dust * 3);
      if (c.globalAlpha > 0) line(a);
      if (this.dust > 0.01) for (let i = 0; i <= N; i += 1) {  // the original crumbles and drifts off
        const own = clamp(this.dust * 1.7 - noise(i) * 0.7), r = (thick / 2) * (1 - 0.75 * own) * (0.5 + noise(i + 9) * 0.6);
        c.globalAlpha = 0.65 * clamp(this.dust * 3) * (1 - own);
        c.beginPath();
        c.arc(X(i) + own * 70 * (noise(i + 3) - 0.2), Y(a[i]) - own * h * 0.34 * noise(i + 5) + 5 * sin(t + i), max(r, 0.4), 0, 2 * PI);
        c.fill();
      }
      c.globalAlpha = 1;
      c.strokeStyle = this.ink.copy;
      c.lineWidth = scene.dust ? mix(2.25, 3.5, this.dust) : 2.25;
      line(b);
    }
  }

  // ---- is it really your song?
  const match = document.getElementById("match");
  const TAKES = {
    recording: [0.93, "It is your song.", "Echolot keeps it."],
    cover: [0.56, "Another recording.", "It stays out."],
    remix: [0.53, "Another recording.", "It stays out."],
    live: [0.58, "Another recording.", "It stays out."],
  };
  if (match) {
    const take = (name) => ({ a: song, b: CURVES[name], high: 0.44 }), scenes = Object.fromEntries(Object.keys(TAKES).map((n) => [n, take(n)]));
    const lines = new Lines(match.querySelector("canvas"), scenes.recording);
    const keys = [...match.querySelectorAll("[data-take]")], share = match.querySelector(".share"), verdict = match.querySelector(".verdict");
    let at = "recording", figure = TAKES.recording[0], turn = 0, counting = 0;
    const count = (to) => {
      cancelAnimationFrame(counting);
      const from = figure, begun = performance.now();
      const step = (now) => {
        const p = still ? 1 : ease((now - begun) / 1100);
        share.textContent = (figure = mix(from, to, p)).toFixed(2);
        if (p < 1) counting = requestAnimationFrame(step);
      };
      step(begun);
    };
    const choose = (name) => {
      if (name === at) return;
      at = name;
      const [value, says, then] = TAKES[name];
      for (const k of keys) k.setAttribute("aria-pressed", k.dataset.take === name);
      lines.show(scenes[name]);
      count(value);
      verdict.classList.add("turning");
      setTimeout(() => {
        verdict.querySelector("b").textContent = says;
        verdict.querySelector(".then").textContent = then;
        verdict.classList.remove("turning");
      }, still ? 0 : 420);
    };
    match.addEventListener("click", (e) => {
      const key = e.target.closest("[data-take]");
      if (!key) return;
      clearInterval(turn);
      match.querySelector(".verdict").setAttribute("aria-live", "polite");
      choose(key.dataset.take);
    });
    if (!still) turn = setInterval(() => { if (lines.seen) choose(keys[(keys.findIndex((k) => k.dataset.take === at) + 1) % keys.length].dataset.take); }, 4200);
  }

  // ---- the chapters: the one in the middle of the window sets the scene
  const stage = document.getElementById("scenes");
  if (stage) {
    const SCENES = {
      ask: { a: song, b: CURVES.unsure },
      yes: { a: song, b: CURVES.recording },
      no: { a: song, b: CURVES.other },
      fake: { a: spectrum, b: cut, high: 0.42 },
      better: { a: spectrum, b: (x, t) => spectrum(x, t) + 0.008 * sin(60 * x + 2 * t), high: 0.42 },
      gone: { a: song, b: CURVES.recording, dust: 1 },
    };
    const lines = new Lines(stage.querySelector("canvas"), SCENES.ask), chapters = [...document.querySelectorAll("[data-scene]")];
    const over = [...stage.querySelectorAll("[data-for]")];
    const to = (name) => {
      for (const c of chapters) c.classList.toggle("now", c.dataset.scene === name);
      for (const o of over) o.classList.toggle("on", o.dataset.for.split(" ").includes(name));
      for (const o of over) o.inert = !o.classList.contains("on");
      for (const b of stage.querySelectorAll("[data-answer]")) b.removeAttribute("aria-pressed");
      lines.show(SCENES[name]);
    };
    const middle = new IntersectionObserver((found) => { for (const e of found) if (e.isIntersecting) to(e.target.dataset.scene); }, { rootMargin: "-55% 0px -45% 0px" });
    for (const c of chapters) middle.observe(c);
    to("ask");
    stage.addEventListener("click", (e) => {
      const key = e.target.closest("[data-answer]");
      if (!key) return;
      for (const b of stage.querySelectorAll("[data-answer]")) b.setAttribute("aria-pressed", b === key);
      lines.show(SCENES[key.dataset.answer]);
    });
  }

  // ---- from the playlists to the speakers: a thread for each, songs travel along
  const flow = document.getElementById("flow");
  if (flow) {
    const canvas = flow.querySelector("canvas"), c = canvas.getContext("2d");
    let threads = [], w = 0, h = 0, d = 1, seen = false, frame = 0, down = false;
    const lay = () => {
      const box = flow.getBoundingClientRect(), hub = flow.querySelector(".flow-hub .mark").getBoundingClientRect();
      const under = flow.querySelector(".flow-hub").getBoundingClientRect().bottom - box.top + 10;
      [w, h, d] = [box.width, box.height, min(devicePixelRatio || 1, 2)];
      canvas.width = w * d;
      canvas.height = h * d;
      down = getComputedStyle(flow).getPropertyValue("--down").trim() === "1";
      const cx = hub.left + hub.width / 2 - box.left, cy = hub.top + hub.height / 2 - box.top, r = hub.width / 2 + 14;
      const end = (li, out) => {
        const b = li.getBoundingClientRect(), l = b.left - box.left, y = b.top - box.top;
        return down ? [l + b.width / 2, out ? y - 8 : y + b.height + 8] : [out ? l - 14 : l + b.width + 14, y + b.height / 2];
      };
      const thread = (li, out, i) => {
        const [x, y] = end(li, out), side = out ? 1 : -1;
        const near = down ? [cx, out ? under : cy - r] : [cx + side * r, cy];
        const bend = down ? (y - near[1]) * 0.55 : (x - near[0]) * 0.55;
        const points = [near, down ? [near[0], near[1] + bend] : [near[0] + bend, near[1]], down ? [x, y - bend] : [x - bend, y], [x, y]];
        return { points: out ? points : points.reverse(), out, seed: i * 0.37 + (out ? 0.2 : 0) };
      };
      threads = [...[...flow.querySelectorAll(".flow-in li")].map((li, i) => thread(li, false, i)), ...[...flow.querySelectorAll(".flow-out li")].map((li, i) => thread(li, true, i))];
      draw(0);
    };
    const on = ([p, q, r, s], t) => [0, 1].map((k) => (1 - t) ** 3 * p[k] + 3 * (1 - t) ** 2 * t * q[k] + 3 * (1 - t) * t * t * r[k] + t ** 3 * s[k]);
    const draw = (t) => {
      const ink = { in: colour("--teal"), out: colour("--accent") };
      c.setTransform(d, 0, 0, d, 0, 0);
      c.clearRect(0, 0, w, h);
      c.lineCap = "round";
      for (const { points, out, seed } of threads) {
        c.strokeStyle = c.fillStyle = out ? ink.out : ink.in;
        c.globalAlpha = 0.28;
        c.lineWidth = out ? 1.75 : 5;
        c.beginPath(); c.moveTo(...points[0]); c.bezierCurveTo(...points[1], ...points[2], ...points[3]); c.stroke();
        for (let k = 0; k < 3; k++) {  // a song: a short bright stretch
          const at = (t * 0.16 + seed + k / 3) % 1;
          for (let j = 0; j < 14; j++) {
            const p = at - j * 0.007;
            if (p < 0) break;
            const [x, y] = on(points, ease(p) * 0.5 + p * 0.5);
            c.globalAlpha = (1 - j / 14) * 0.9 * clamp(6 * at) * clamp(6 * (1 - at));
            c.beginPath(); c.arc(x, y, (out ? 2.6 : 3.2) * (1 - j / 20), 0, 2 * PI); c.fill();
          }
        }
      }
      c.globalAlpha = 1;
    };
    const step = (now) => { frame = 0; if (!seen) return; draw(now / 1000); frame = requestAnimationFrame(step); };
    new ResizeObserver(lay).observe(flow);
    document.fonts?.ready.then(lay);
    new IntersectionObserver(([e]) => { seen = e.isIntersecting; if (seen && !still && !frame) frame = requestAnimationFrame(step); }).observe(flow);
  }

  // ---- the film plays while it is on the screen, but not for those who asked their system for less motion
  const film = document.querySelector(".film video"), filmKey = document.querySelector("[data-film]");
  if (film) {
    const said = () => { filmKey.textContent = film.paused ? "Play the video" : "Pause the video"; };
    let mine = !still;
    const play = () => film.play().catch(() => {});
    for (const e of ["play", "pause"]) film.addEventListener(e, said);
    filmKey.addEventListener("click", () => { mine = film.paused; if (mine) play(); else film.pause(); });
    new IntersectionObserver(([e]) => { if (e.isIntersecting && mine) play(); else film.pause(); }, { threshold: 0.35 }).observe(film);
  }

  // ---- the comparison: marks at first, the words on request
  const details = document.querySelector("[data-details]");
  details?.addEventListener("click", () => {
    const open = document.getElementById("compare").classList.toggle("detailed");
    details.setAttribute("aria-expanded", open);
    details.textContent = open ? "Hide the details" : "Show the details";
  });
})();
