// The equalizer (static/player.js, templates/_player.html #eq). Ten bands an octave apart, and a headphone's measured
// correction from AutoEq beside them (services/autoeq.py), kept apart so that a preset changes only the bands.
//
// - What a handle says is what is heard: neighbouring filters add up, so solve() finds the gains whose sum goes
//   through all ten handles.
// - What is raised most is as loud as before and all else quieter (drop), so a boost does not distort.
// - The choice is kept per device, as the speakers are.
export const STATE = "echolot:eq", OWN = "echolot:eq:own";
export const BANDS = Array.from({ length: 10 }, (_, i) => 31.25 * 2 ** i), MOST = 12;
const Q = Math.SQRT2, HARDEST = 30, PHONES = 10, GLIDE = 0.03;  // (Q: a band an octave wide. HARDEST: what one filter does at most, dB. GLIDE: seconds)
export const PRESETS = [
  ["Flat", [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]],
  ["Bass boost", [6, 5.5, 4, 2, 0, 0, 0, 0, 0, 0]],
  ["Less bass", [-9, -7, -4.5, -2, 0, 0, 0, 0, 0, 0]],
  ["Treble boost", [0, 0, 0, 0, 0, 1, 2.5, 4, 5, 5.5]],
  ["Softer treble", [0, 0, 0, 0, 0, -1, -2.5, -4, -5, -6]],
  ["Voices", [-4, -3, -1.5, 0.5, 2.5, 3.5, 3.5, 2, 0, -1.5]],
  ["Quiet listening", [7, 5, 2.5, 0.5, 0, 0, 0, 1, 3, 4.5]],
  ["Small speakers", [-9, 0, 4, 3, 1, 0, 1, 2, 2, 1]],
  ["Electronic", [5, 4.5, 2, 0, -1.5, 0, 1, 2.5, 3.5, 4]],
  ["Hip-hop", [5, 5, 3, 1, -1, -0.5, 0.5, 1.5, 2, 2]],
  ["Rock", [4, 3, 2, 0, -1, 0, 2, 3, 3, 2.5]],
  ["Acoustic", [2.5, 2, 1, 1, 1.5, 1, 2, 2.5, 2, 1.5]],
];
const clamp = (x, lo, hi) => Math.min(Math.max(x, lo), hi);
const read = (key) => { try { return JSON.parse(localStorage.getItem(key) || "null"); } catch (e) { return null; } };
const write = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {} };
export const state = () => {
  const s = read(STATE) || {}, bands = BANDS.map((_, i) => clamp(Number(s.bands?.[i]) || 0, -MOST, MOST));
  return { on: !!s.on, bands, phones: Array.isArray(s.phones?.filters) ? s.phones : null };
};

// what a filter does to a frequency, in dB: the browser's own formulas (Web Audio, BiquadFilterNode)
export const gainAt = ({ type, f, g, q }, at, rate) => {
  const A = 10 ** (g / 40), w = (2 * Math.PI * f) / rate, cos = Math.cos(w), sin = Math.sin(w);
  let b, a;
  if (type === "peaking") {
    const x = sin / (2 * q);
    b = [1 + x * A, -2 * cos, 1 - x * A];
    a = [1 + x / A, -2 * cos, 1 - x / A];
  } else {  // (a shelf: its slope is always 1, whatever its q)
    const x = 2 * Math.sqrt(A) * (sin / Math.SQRT2), up = A + 1, down = type === "lowshelf" ? A - 1 : 1 - A;
    b = [A * (up - down * cos + x), 2 * A * (down - up * cos), A * (up - down * cos - x)];
    a = [up + down * cos + x, -2 * (down + up * cos), up + down * cos - x];
  }
  const v = (2 * Math.PI * at) / rate, power = ([k, l, m]) => (k + l * Math.cos(v) + m * Math.cos(2 * v)) ** 2 + (l * Math.sin(v) + m * Math.sin(2 * v)) ** 2;
  return 10 * Math.log10(power(b) / power(a));
};
export const curve = (filters, at, rate) => filters.reduce((sum, filter) => (filter.g ? sum + gainAt(filter, at, rate) : sum), 0);
const peaks = (gains) => gains.map((g, i) => ({ type: "peaking", f: BANDS[i], g, q: Q }));

const solved = (rows, right) => {  // a small system of equations, by elimination
  const m = rows.map((row, i) => [...row, right[i]]), n = m.length;
  for (let c = 0; c < n; c++) {
    let top = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(m[r][c]) > Math.abs(m[top][c])) top = r;
    [m[c], m[top]] = [m[top], m[c]];
    for (let r = 0; r < n; r++) {
      if (r === c) continue;
      const by = m[r][c] / m[c][c];
      for (let k = c; k <= n; k++) m[r][k] -= by * m[c][k];
    }
  }
  return m.map((row, i) => row[n] / row[i]);
};
export const solve = (wanted, rate) => {
  if (!wanted.some(Boolean)) return wanted.map(() => 0);
  const reach = BANDS.map((at) => BANDS.map((f) => gainAt({ type: "peaking", f, g: 6, q: Q }, at, rate) / 6));
  let gains = wanted.map(() => 0);
  for (let n = 0; n < 12; n++) {
    const now = peaks(gains), off = wanted.map((g, i) => g - curve(now, BANDS[i], rate));
    if (Math.max(...off.map(Math.abs)) < 0.02) break;
    const more = solved(reach, off);
    gains = gains.map((g, i) => clamp(g + more[i], -HARDEST, HARDEST));
  }
  return gains;
};

const STEPS = 160, LOW = 31.25 / Math.SQRT2, WIDE = 10;  // (the picture: ten octaves, each band in its column's middle)
const places = Array.from({ length: STEPS + 1 }, (_, i) => LOW * 2 ** ((WIDE * i) / STEPS)).map((f) => Math.min(f, 21500));
export const worked = ({ on, bands, phones }, rate = 48000) => {  // the filters for a choice, and how much quieter all plays
  const own = peaks(solve(bands, rate)), theirs = (phones?.filters || []).slice(0, PHONES).map(([type, f, g, q]) => ({ type, f, g, q }));
  const lines = { own: places.map((at) => curve(own, at, rate)), theirs: places.map((at) => curve(theirs, at, rate)) };
  const drop = Math.max(0, ...lines.own.map((g, i) => g + lines.theirs[i]));
  return on ? { own, theirs, lines, drop } : { own: peaks(bands.map(() => 0)), theirs: [], lines, drop: 0 };
};

// into the sound's way between two nodes, silent about it: every filter starts flat and glides from there
export const attach = (ctx, from, to) => {
  const pre = ctx.createGain(), nodes = Array.from({ length: BANDS.length + PHONES }, (_, i) => {
    const node = ctx.createBiquadFilter();
    node.type = "peaking";
    node.frequency.value = BANDS[i] || 1000;
    node.Q.value = Q;
    node.gain.value = 0;
    return node;
  });
  const glide = (param, value) => param.setTargetAtTime(value, ctx.currentTime, GLIDE);
  from.disconnect(to);
  [from, pre, ...nodes, to].reduce((one, next) => one.connect(next));
  return (choice) => {
    const { own, theirs, drop } = worked(choice, ctx.sampleRate);
    glide(pre.gain, 10 ** (-drop / 20));
    own.forEach((filter, i) => glide(nodes[i].gain, filter.g));
    nodes.slice(BANDS.length).forEach((node, i) => {
      const filter = theirs[i];
      if (!filter) return glide(node.gain, 0);
      if (node.type !== filter.type) node.type = filter.type;
      glide(node.frequency, Math.min(filter.f, ctx.sampleRate / 2.1));
      glide(node.Q, filter.q);
      glide(node.gain, filter.g);
    });
  };
};

// the form: `told` after each choice. away: why it is not heard right now, if so
const signed = (g) => (g ? `${g > 0 ? "+" : "−"}${Math.abs(g)}` : "0");
export const mount = (form, told, away = () => "") => {
  const at = (name) => form.querySelector(`[data-eq="${name}"]`), field = form.elements, sliders = [...form.querySelectorAll('input[name="band"]')];
  const own = () => (Array.isArray(read(OWN)) ? read(OWN) : []), every = () => [...PRESETS, ...own().map((p) => [p.name, p.bands])];
  const same = (a, b) => a.every((g, i) => g === b[i]);
  const line = (gains) => gains.map((g, i) => `${i ? "L" : "M"}${((100 * i) / STEPS).toFixed(2)} ${(50 - (50 * clamp(g, -2 * MOST, 2 * MOST)) / MOST).toFixed(2)}`).join("");
  let asked = 0, wait = 0;
  const draw = () => {
    const now = state(), { lines, drop } = worked(now), chosen = every().findLastIndex(([, bands]) => same(bands, now.bands));
    field.on.checked = now.on;
    form.classList.toggle("off", !now.on);
    sliders.forEach((el, i) => {
      if (Number(el.value) !== now.bands[i]) el.value = now.bands[i];
      el.setAttribute("aria-valuetext", `${signed(now.bands[i])} dB`);
      el.closest("label").querySelector("output").textContent = signed(now.bands[i]);
    });
    at("line").setAttribute("d", line(lines.own));
    at("fill").setAttribute("d", `${line(lines.own)}L100 50L0 50Z`);
    at("phones-line").setAttribute("d", now.phones ? line(lines.theirs) : "");
    const saved = own();
    field.preset.replaceChildren(...PRESETS.map(([name], i) => new Option(name, i)));
    if (saved.length) {
      const yours = Object.assign(document.createElement("optgroup"), { label: "Yours" });
      yours.append(...saved.map((p, i) => new Option(p.name, PRESETS.length + i)));
      field.preset.append(yours);
    }
    if (chosen < 0) field.preset.prepend(new Option("Custom", "", true, true));
    else field.preset.value = chosen;
    at("save").hidden = chosen >= 0;
    at("delete").hidden = chosen < PRESETS.length;
    if (chosen >= 0) at("naming").hidden = true;
    at("find").hidden = !!now.phones;
    at("phones").hidden = !now.phones;
    if (now.phones) {
      at("phones-name").textContent = now.phones.name;
      at("phones-by").textContent = `Measured by ${now.phones.by}`;
    }
    at("hint").textContent = away() || (!now.on ? "" : drop >= 0.5 ? `Plays ${Math.round(drop)} dB quieter, so the boosts do not distort.` : "");
  };
  const keep = (change) => { write(STATE, { ...state(), ...change }); draw(); told(); };
  const listed = (nodes) => at("found").replaceChildren(...nodes);
  const note = (text) => listed([Object.assign(document.createElement("p"), { className: "muted small", textContent: text })]);
  const ask = async (path, values) => {
    const r = await fetch(`${path}?${new URLSearchParams(values)}`, { headers: { Accept: "application/json" } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "");
    return r.json();
  };
  const failed = (e) => note(e.message || "The headphone list is not available right now. Try again later.");
  const find = async () => {
    const q = field.phones.value.trim(), mine = ++asked;
    if (q.length < 2) return listed([]);
    try {
      const found = await ask("/player/headphones", { q });
      if (mine !== asked) return;
      if (!found.length) return note("No headphones of this name. Try only the model, like “HD 600”.");
      listed(found.map((p) => {
        const button = Object.assign(document.createElement("button"), { type: "button", textContent: p.name });
        button.addEventListener("click", async () => {
          button.disabled = true;
          try {
            const { filters } = await ask("/player/headphones/filters", { id: p.id });
            asked += 1;
            field.phones.value = "";
            listed([]);
            keep({ on: true, phones: { ...p, filters } });
            at("phones").querySelector("button").focus();
          } catch (e) { failed(e); }
        });
        return button;
      }));
    } catch (e) { if (mine === asked) failed(e); }
  };
  const saveAs = () => {
    const name = field.name.value.trim();
    if (!name) return field.name.focus();
    write(OWN, [...own().filter((p) => p.name !== name), { name, bands: state().bands }].slice(-30));
    at("naming").hidden = true;
    draw();
    field.preset.focus();
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); if (!at("naming").hidden) saveAs(); });
  form.addEventListener("input", (e) => {
    const el = e.target;
    if (el.name === "on") keep({ on: el.checked });
    else if (el.name === "band") keep({ on: true, bands: sliders.map((s) => Number(s.value)) });
    else if (el.name === "preset" && el.value) keep({ on: true, bands: every()[el.value][1] });
    else if (el.name === "phones") { clearTimeout(wait); wait = setTimeout(find, 250); }
  });
  form.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.name === "phones") { e.preventDefault(); at("found").querySelector("button")?.click(); }
  });
  form.addEventListener("dblclick", (e) => {  // (a band back to 0)
    if (e.target.name === "band") keep({ bands: sliders.map((s) => (s === e.target ? 0 : Number(s.value))) });
  });
  form.addEventListener("click", (e) => {
    const act = e.target.closest("button[data-eq]")?.dataset.eq;
    if (act === "save") { at("naming").hidden = false; field.name.value = ""; field.name.focus(); }
    else if (act === "delete") {
      const drop = Number(field.preset.value) - PRESETS.length;
      write(OWN, own().filter((_, i) => i !== drop));
      draw();
      field.preset.focus();
    } else if (act === "phones-drop") { keep({ phones: null }); field.phones.focus(); }
  });
  draw();
  return draw;
};
