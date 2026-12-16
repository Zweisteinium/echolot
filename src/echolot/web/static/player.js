// The player (templates/_player.html, web/player.py): the library's songs, played in the browser.
//
// Echolot's pages are whole pages: a click loads the next one, and a song in the page would stop with it. So
// the first page that plays a song becomes the engine: it keeps the audio and the queue, and opens every next
// page in a frame over itself (the page frame). A framed page finds the engine in the window above it and
// draws the player's line from its state. Its buttons call the engine. A page the frame cannot show (a
// download, another site) goes the old way, and the song picks up where it was (sessionStorage).
(() => {
  "use strict";
  const SONGS = "echolot:player", AT = "echolot:player:at", VOLUME = "echolot:volume", LOOK = "echolot:look", FRAME = "page-frame";
  const WAIT_MS = 8000;      // a framed page that has not answered by then is opened the old way
  const AGAIN_MS = 20000;    // a song that played this recently goes on after a reload
  const NEXT_SHOWN = 40;     // songs the stage lists as up next
  const QUIET = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEARKwAAIhYAQACABAAZGF0YQAAAAA=";
  const html = document.documentElement;
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const read = (store, key) => { try { return JSON.parse(store.getItem(key) || "null"); } catch (e) { return null; } };
  const write = (store, key, value) => { try { value === null ? store.removeItem(key) : store.setItem(key, JSON.stringify(value)); } catch (e) {} };
  const address = (song, what) => `/player/${what}?song=${encodeURIComponent(song.key)}&v=${song.v}`;

  let above = null;  // the engine of the window this page is framed in
  try { if (window.top !== window && window.top.EcholotPlayer) above = window.top.EcholotPlayer; } catch (e) {}

  function engine() {
    const audio = new Audio();
    const heard = new Set();  // each page's listener: (what, detail) => …
    let songs = [], order = [], at = -1, from = "", list = "", shuffle = false, repeat = false;
    let level = 1, muted = false, failed = 0, graph = null, view = null, frame = null, framed = false, waiting = 0, looked = 0;
    const feels = new Map();  // each song's saved feel (web/player.py), asked for once
    const song = () => songs[order[at]] || null;
    const feel = (s) => {
      const id = s.key + s.v;
      if (feels.size > 300) feels.clear();
      if (!feels.has(id)) feels.set(id, fetch(address(s, "feel"), { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : {})).catch(() => ({})));
      return feels.get(id);
    };
    const show = () => {  // the visualizer learns what plays
      const s = song();
      view?.song(s ? { key: s.key, v: s.v, title: s.title, artist: s.artist, length: s.length, cover: address(s, "cover"), saved: feel(s) } : null);
    };
    const tell = (what = "state", detail = null) => {
      for (const fn of [...heard]) { try { fn(what, detail); } catch (e) { heard.delete(fn); } }  // (a page that is gone)
    };
    const keep = (all) => {
      if (!song()) { write(sessionStorage, SONGS, null); write(sessionStorage, AT, null); return; }
      if (all) write(sessionStorage, SONGS, { songs, from, list, order: shuffle ? order : null });
      write(sessionStorage, AT, { at, time: audio.currentTime || 0, playing: !audio.paused, shuffle, repeat, ts: Date.now() });
    };
    const loud = () => {  // (once the visualizer listens, the volume is set after it: it sees the song at full level)
      if (graph) graph.gain.gain.value = muted ? 0 : level;
      else { audio.volume = level; audio.muted = muted; }
      write(localStorage, VOLUME, { level, muted });
    };
    const announce = () => {
      const s = song();
      if (!s || !("mediaSession" in navigator)) return;
      navigator.mediaSession.metadata = new MediaMetadata({ title: s.title, artist: s.artist, album: from, artwork: [{ src: address(s, "cover") }] });
    };
    const position = () => {  // the system's media controls: whether it plays, and where in the song
      if (!("mediaSession" in navigator)) return;
      navigator.mediaSession.playbackState = !song() ? "none" : audio.paused ? "paused" : "playing";
      const length = audio.duration;
      if (!Number.isFinite(length) || !length || !navigator.mediaSession.setPositionState) return;
      try { navigator.mediaSession.setPositionState({ duration: length, position: Math.min(audio.currentTime, length), playbackRate: audio.playbackRate || 1 }); } catch (e) {}
    };
    const ahead = () => {  // the next song's picture and feel, ready for a quick change
      const s = songs[order[at + 1]];
      if (!s) return;
      new Image().src = address(s, "cover");
      feel(s);
    };
    const load = (play, time = 0) => {
      const s = song();
      if (!s) return;
      audio.preload = play ? "auto" : "metadata";
      audio.src = address(s, "audio");
      if (time) audio.currentTime = time;
      if (play) audio.play().catch(() => tell());
      announce();
      keep(false);
      show();
      tell("song");
    };
    const mix = (first) => {  // the songs in a new random order, `first` first
      const rest = songs.map((_, i) => i).filter((i) => i !== first);
      for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
      return [first, ...rest];
    };
    // the visualizer's ears: the song's mix and its two sides, each through an analyser, before the volume
    const tap = () => {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (graph || !Context) return graph;
      const ctx = new Context({ latencyHint: "playback" });
      const source = ctx.createMediaElementSource(audio), gain = ctx.createGain(), sides = ctx.createChannelSplitter(2);
      const both = Object.assign(ctx.createGain(), { channelCount: 2, channelCountMode: "explicit" });  // (a mono song on both sides)
      const ear = (size) => Object.assign(ctx.createAnalyser(), { fftSize: size, smoothingTimeConstant: 0 });
      const all = ear(2048), left = ear(1024), right = ear(1024);
      source.connect(all);
      source.connect(both).connect(sides);
      sides.connect(left, 0);
      sides.connect(right, 1);
      source.connect(gain).connect(ctx.destination);
      // where the song is, for the visualizer: the audio's own time moves in steps of some 40 ms, too coarse for a beat.
      // Between its steps the time runs on with the wall clock
      let ahead = null;
      const clock = () => {
        const wall = performance.now() / 1000, time = audio.currentTime || 0, by = time - wall;
        if (audio.paused || audio.seeking || audio.playbackRate !== 1) ahead = null;
        else if (ahead === null || Math.abs(by - ahead) > 0.12 || by > ahead) ahead = by;  // (a step is never early, and a jump is a seek)
        else ahead -= 0.00002;
        return { time: ahead === null ? time : wall + ahead, paused: audio.paused, level, muted };
      };
      graph = { ctx, gain, all, left, right, clock };
      audio.volume = 1;
      audio.muted = false;
      loud();
      ctx.addEventListener("statechange", () => { if (ctx.state !== "running" && !audio.paused) ctx.resume().catch(() => {}); });
      return graph;
    };
    const stage = () => document.getElementById("stage");
    const draw = async () => {  // the visualizer comes with the stage's first opening
      const dialog = stage();
      try {
        const ears = tap();
        if (ears) ears.ctx.resume().catch(() => {});
        if (!view && ears) {  // (three modules, each by its own address: static/visualizer.js, feel.js, figures.js)
          const [visualizer, feeling, figures] = await Promise.all(["visualizer", "feel", "figures"].map((name) => import(dialog.dataset[name])));
          view = visualizer.create(dialog.querySelector("canvas"), ears, { feel: feeling, figures });
          const kept = view ? view.looks().indexOf(read(localStorage, LOOK)) : -1;  // (the piece last chosen with L)
          if (kept > 0) { looked = kept; view.force(view.looks()[kept]); }
          show();
        }
        if (view && dialog.open) view.start();
      } catch (e) { console.error(e); }
    };

    const player = {
      state: () => ({ song: song(), from, list, at, count: songs.length, paused: audio.paused, time: audio.currentTime || 0,
        length: (Number.isFinite(audio.duration) && audio.duration) || song()?.length || 0, level, muted, shuffle, repeat, framed }),
      next: (n) => order.slice(at + 1, at + 1 + n).map((i) => ({ ...songs[i], index: i })),
      left: () => order.length - at - 1,
      on: (fn) => heard.add(fn),
      off: (fn) => heard.delete(fn),
      owns: (el) => el === audio,
      prime() {  // within the click: a browser that lets only a click start sound then lets this audio play later
        if (!audio.paused || audio.currentSrc) return;
        audio.src = QUIET;
        audio.play().catch(() => {});
      },
      play(queue, start, title, key) {
        songs = queue; from = title || ""; list = key || ""; failed = 0;
        order = shuffle ? mix(start) : songs.map((_, i) => i);
        at = shuffle ? 0 : start;
        keep(true);
        load(true);
      },
      toggle() { if (song()) audio.paused ? audio.play().catch(() => tell()) : audio.pause(); },
      resume() { if (song() && audio.paused) audio.play().catch(() => tell()); },
      pause() { audio.pause(); },
      forth() {
        if (at + 1 < order.length) at += 1;
        else if (repeat && order.length) at = 0;
        else return tell();
        load(true);
      },
      back() {
        if (audio.currentTime > 3 || at <= 0) { audio.currentTime = 0; return tell("time"); }
        at -= 1;
        load(true);
      },
      jump(index) { const to = order.indexOf(index); if (to >= 0) { at = to; load(true); } },
      seek(seconds) {  // (before the file is known, its length is the song's)
        const end = Number.isFinite(audio.duration) ? audio.duration : song()?.length || 0;
        if (!end) return;
        audio.currentTime = Math.min(Math.max(seconds, 0), Math.max(end - 0.25, 0));
        tell("time");
      },
      volume(value) { level = Math.min(Math.max(value, 0), 1); muted = false; loud(); tell(); },
      mute() { muted = !muted; loud(); tell(); },
      shuffle() {
        shuffle = !shuffle;
        const now = order[at];
        order = shuffle ? mix(now) : songs.map((_, i) => i);
        at = shuffle ? 0 : now;
        keep(true);
        tell("queue");
      },
      repeat() { repeat = !repeat; keep(false); tell(); },
      close() {
        if (stage()?.open) stage().close();
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
        songs = []; order = []; at = -1;
        keep(false);
        tell("song");
      },
      stage(open) {
        const dialog = stage(), show = open ?? !dialog.open;
        if (show && !dialog.open) { dialog.showModal(); draw(); }
        else if (!show && dialog.open) dialog.close();
      },
      drawn: () => view?.stats() ?? null,  // (for a look from the console: the drawing's scale and a frame's time)
      feel: () => (song() ? feel(song()) : Promise.resolve({})),
      look(name) {  // the piece in the middle: the next one, or the one named ("": the song's own again)
        if (!view) return "";
        const all = view.looks();
        looked = name === undefined ? (looked + 1) % all.length : Math.max(all.indexOf(name), 0);
        write(localStorage, LOOK, all[looked] || null);
        return view.force(all[looked]);
      },
      poke: (what) => view?.poke(what),
      // a framed page has loaded (or come back): from its first one on, the frame is the window
      shown(win) {
        if (!frame || win !== frame.contentWindow) return;
        clearTimeout(waiting);
        if (!framed) {
          framed = true;
          frame.classList.remove("loading");
          document.querySelectorAll("dialog[open]:not(.stage)").forEach((d) => d.close());
          document.querySelectorAll(":popover-open").forEach((p) => p.hidePopover());
          document.querySelector(".app")?.remove();
          document.getElementById("playbar")?.remove();
          history.pushState({ framed: true }, "", win.location.href);
          if (!stage()?.open) win.focus();
        } else history.replaceState({ framed: true }, "", win.location.href);
        document.title = win.document.title;
      },
    };

    audio.addEventListener("ended", () => player.forth());
    audio.addEventListener("playing", () => { failed = 0; graph?.ctx.resume().catch(() => {}); ahead(); });
    audio.addEventListener("error", () => {
      const s = song();
      if (!s || audio.src === QUIET || !audio.getAttribute("src")) return;
      failed += 1;
      tell("error", `“${s.title}” did not play. Its file may be gone, or this browser cannot play its format.`);
      if (failed < 3 && at + 1 < order.length) return player.forth();  // (not through a whole list of them)
      audio.pause();
      tell();
    });
    for (const e of ["play", "pause", "durationchange", "waiting", "seeked"]) audio.addEventListener(e, () => { keep(false); position(); tell(); });
    let saved = 0;
    audio.addEventListener("timeupdate", () => {
      if (Date.now() - saved > 5000) { saved = Date.now(); keep(false); }
      tell("time");
    });
    if ("mediaSession" in navigator) {
      const by = (e, sign) => player.seek(audio.currentTime + sign * (e.seekOffset || 10));
      const act = { play: () => player.resume(), pause: () => player.pause(), stop: () => player.pause(), previoustrack: () => player.back(),
        nexttrack: () => player.forth(), seekto: (e) => player.seek(e.seekTime), seekbackward: (e) => by(e, -1), seekforward: (e) => by(e, 1) };
      for (const [name, fn] of Object.entries(act)) { try { navigator.mediaSession.setActionHandler(name, fn); } catch (e) {} }
    }

    const volume = read(localStorage, VOLUME);
    if (volume) { level = Math.min(Math.max(Number(volume.level) || 0, 0), 1); muted = !!volume.muted; }
    audio.volume = level;
    audio.muted = muted;
    const resume = () => {  // what played before this page: there again, and on if it just played
      const kept = read(sessionStorage, SONGS), was = read(sessionStorage, AT);
      if (!kept?.songs?.length || !was) return;
      songs = kept.songs; from = kept.from || ""; list = kept.list || ""; shuffle = !!was.shuffle; repeat = !!was.repeat;
      order = shuffle && kept.order?.length === songs.length ? kept.order : songs.map((_, i) => i);
      at = Math.min(Math.max(was.at | 0, 0), order.length - 1);
      load(!!was.playing && Date.now() - was.ts < AGAIN_MS, was.time || 0);
    };
    resume();
    addEventListener("pagehide", () => keep(false));
    addEventListener("pageshow", (e) => { if (e.persisted && !framed) resume(); });

    // the page frame: while a song is the player's, a link or a form of this page opens in it
    const openFrame = (href) => {
      frame = Object.assign(document.createElement("iframe"), { id: FRAME, name: FRAME, title: "Echolot", className: "loading" });
      document.body.append(frame);
      html.classList.add("framing");
      if (href) frame.src = href;
      waiting = setTimeout(() => {
        frame.remove();
        frame = null;
        html.classList.remove("framing");
        if (href) location.href = href;
      }, WAIT_MS);
    };
    document.addEventListener("click", (e) => {
      const a = e.target.closest?.("a[href]");
      if (!a || !song() || frame || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const to = new URL(a.href, location.href);
      const here = to.pathname === location.pathname && to.search === location.search && to.hash;
      if (a.target || a.hasAttribute("download") || to.origin !== location.origin || here) return;
      e.preventDefault();
      openFrame(to.href);
    });
    document.addEventListener("submit", (e) => {
      const form = e.target;
      if (!song() || frame || e.defaultPrevented || form.target || form.getAttribute("method")?.toLowerCase() === "dialog") return;
      const to = new URL(form.action, location.href);
      if (to.origin !== location.origin || to.pathname === "/logout") return;
      openFrame("");
      form.target = FRAME;  // (its answer lands in the frame)
    });
    addEventListener("popstate", (e) => { if (framed && !e.state?.framed) location.reload(); });  // back past the frame's first page
    stage()?.addEventListener("close", () => {
      view?.stop();
      stage().classList.remove("idle");
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    });
    return player;
  }

  const P = above || engine();
  window.EcholotPlayer = P;

  // ---- this page's line, its stage and its lists' rows: drawn from the engine's state, their buttons call it
  const all = (selector) => document.querySelectorAll(selector);
  const show = (name, fn) => all(`[data-show="${name}"]`).forEach(fn);
  const stage = document.getElementById("stage");
  const others = new Set();  // the page's other players (previews, Review): one sound at a time
  const LOOKS = { "": "Song’s own look", gyro: "Gyroscope", dancers: "Dancers", chains: "Chains", mandala: "Mandala", deep: "Deep sea", cubes: "Cubes" };
  let drawn = null, wasPaused = true, seeking = false, idle = 0, note = "", noted = 0, word = "";

  const rows = (s) => {
    for (const button of all("[data-player-song]")) {
      const row = button.closest("tr"), now = !!s.song && button.dataset.playerSong === s.song.key;
      row?.classList.toggle("now", now);
      row?.classList.toggle("playing", now && !s.paused);
    }
  };
  const upNext = () => {
    const box = stage?.querySelector('[data-show="queue"]');
    if (!box || box.hidden) return;
    const s = P.state(), next = P.next(NEXT_SHOWN), more = P.left() - next.length;
    const line = (song, here) => {
      const li = document.createElement("li"), button = document.createElement("button"), title = document.createElement("span"), by = document.createElement("span");
      button.type = "button";
      if (here) li.className = "here"; else button.dataset.jump = song.index;
      title.textContent = song.title;
      by.textContent = song.artist;
      by.className = "muted small";
      button.append(title, by);
      li.append(button);
      return li;
    };
    box.replaceChildren(line(s.song, true), ...next.map((song) => line(song, false)));
    if (more > 0) box.append(Object.assign(document.createElement("li"), { className: "more", textContent: `and ${more.toLocaleString("en")} more` }));
  };
  const paint = (what = "state") => {
    const s = P.state(), song = s.song;
    html.classList.toggle("has-player", !!song);
    if (!song) { drawn = null; return rows(s); }
    if (what !== "time") {
      if (drawn !== song.key + song.v) {
        drawn = song.key + song.v;
        show("title", (el) => { el.textContent = song.title; });
        show("artist", (el) => { el.textContent = song.artist; });
        show("quality", (el) => { el.textContent = song.quality; el.hidden = !song.quality; });
        show("cover", (el) => { el.hidden = true; el.src = address(song, "cover"); });
        show("feel", (el) => { el.hidden = true; });
        const key = drawn;
        P.feel().then((f) => {  // what a model heard in it, where one has: its genre, tempo and key
          const text = [f.genre, f.bpm ? `${Math.round(f.bpm)} BPM` : "", f.key].filter(Boolean).join(" · ");
          if (drawn === key) show("feel", (el) => { el.textContent = text; el.hidden = !text; });
        });
        upNext();
      } else if (what === "queue") upNext();
      show("from", (el) => { el.textContent = note || (s.from ? `From ${s.from}` : ""); });
      for (const el of [document.getElementById("playbar"), stage]) {
        el?.classList.toggle("playing", !s.paused);
        el?.classList.toggle("muted-now", s.muted || s.level === 0);
      }
      all('[data-player="toggle"]').forEach((b) => b.setAttribute("aria-label", s.paused ? "Play" : "Pause"));
      all('[data-player="mute"]').forEach((b) => b.setAttribute("aria-label", s.muted ? "Unmute" : "Mute"));
      all('[data-player="shuffle"]').forEach((b) => b.setAttribute("aria-pressed", String(s.shuffle)));
      all('[data-player="repeat"]').forEach((b) => b.setAttribute("aria-pressed", String(s.repeat)));
      all('[data-player="volume"]').forEach((r) => { r.value = Math.round((s.muted ? 0 : s.level) * 100); r.style.setProperty("--v", `${r.value}%`); });
      rows(s);
      if (!s.paused && wasPaused) {  // (a player that is no media element, like SoundCloud's in Search, listens for the event)
        others.forEach((a) => a.pause());
        document.dispatchEvent(new Event("echolot:playing"));
      }
      wasPaused = s.paused;
    }
    const done = s.length ? Math.min(s.time / s.length, 1) : 0;
    show("time", (el) => { el.textContent = mmss(s.time); });
    show("length", (el) => { el.textContent = mmss(s.length); });
    show("done", (el) => { el.style.width = `${100 * done}%`; });
    if (!seeking) all('[data-player="seek"]').forEach((r) => { r.value = Math.round(1000 * done); r.style.setProperty("--v", `${100 * done}%`); });
  };
  const say = (text, ms = 2500) => {  // a word on the stage's top line, for a while (a toast would lie behind the stage)
    note = text;
    clearTimeout(noted);
    noted = setTimeout(() => { note = ""; paint(); }, ms);
    paint();
  };
  const hear = (what, detail) => {
    if (what !== "error") return paint(what);
    if (stage?.open) say(detail, 6000);
    window.toast?.(detail, "error");
  };
  P.on(hear);
  addEventListener("pagehide", () => { if (above) P.off(hear); });
  addEventListener("pageshow", (e) => { if (e.persisted) { P.on(hear); above?.shown(window); paint(); } });
  document.addEventListener("htmx:afterSwap", () => rows(P.state()));
  above?.shown(window);
  paint();

  for (const img of all('[data-show="cover"]')) {
    img.addEventListener("error", () => { img.hidden = true; });
    img.addEventListener("load", () => { img.hidden = false; });
  }

  const start = async (el) => {
    const list = el.dataset.playerList || "", key = el.dataset.playerSong || "", s = P.state();
    if (key && s.song?.key === key && (!list || s.list === list)) return P.toggle();
    P.prime();
    try {
      const r = await fetch(`/player/queue?${new URLSearchParams({ list, song: key })}`, { headers: { Accept: "application/json" } });
      const found = await r.json().catch(() => ({}));
      if (!r.ok || !found.songs?.length) throw Object.assign(new Error(), { said: typeof found.detail === "string" ? found.detail : "" });
      P.play(found.songs, found.start, found.title, list);
    } catch (e) { window.toast?.(e.said || "That did not play. Try it again.", "error"); }  // (not the browser's words for a failed request)
  };
  const full = () => {  // the whole page fills the screen: a dialog itself cannot, and the stage lies over the page
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (stage?.open) html.requestFullscreen?.({ navigationUI: "hide" }).catch(() => {});
  };
  document.addEventListener("click", (e) => {
    const go = e.target.closest?.("[data-player-list], [data-player-song]");
    if (go) { e.preventDefault(); return start(go); }
    const jump = e.target.closest?.("[data-jump]");
    if (jump) return P.jump(Number(jump.dataset.jump));
    const button = e.target.closest?.("[data-player]"), act = button?.dataset.player;
    if (!act && stage?.open && e.target.matches?.(".stage-ui, .stage-canvas")) return P.poke("tap");  // (a tap on the picture)
    if (!act || button.matches("input")) return;
    if (act === "toggle") P.toggle();
    else if (act === "prev") P.back();
    else if (act === "next") P.forth();
    else if (act === "mute") P.mute();
    else if (act === "shuffle") P.shuffle();
    else if (act === "repeat") P.repeat();
    else if (act === "close") P.close();
    else if (act === "stage" || (act === "about" && matchMedia("(max-width: 720px)").matches)) P.stage();  // (a phone: the names open the stage)
    else if (act === "about") window.htmx?.ajax("GET", `/song?key=${encodeURIComponent(P.state().song.key)}`, { target: "#song-panel-body", swap: "innerHTML" });
    else if (act === "full") full();
    else if (act === "queue") {
      const box = stage.querySelector('[data-show="queue"]');
      box.hidden = !box.hidden;
      button.setAttribute("aria-expanded", String(!box.hidden));
      upNext();
    }
  });
  document.addEventListener("input", (e) => {
    const range = e.target.closest?.("input[data-player]");
    if (!range) return;
    range.style.setProperty("--v", `${(100 * range.value) / range.max}%`);
    if (range.dataset.player === "volume") P.volume(range.value / 100);
    else { seeking = true; hint(range, range.value / range.max); }  // (the song jumps once the thumb is let go)
  });
  document.addEventListener("change", (e) => {
    const range = e.target.closest?.('input[data-player="seek"]');
    if (!range) return;
    seeking = false;
    hint(range, null);
    P.seek((range.value / 1000) * P.state().length);
  });
  // the time under the pointer, or under the thumb while it is dragged, above the seek bar (style.css [data-at])
  const hint = (range, share) => {
    const length = P.state().length, holder = range.parentElement;
    if (!length || share === null) return delete holder.dataset.at;
    const box = range.getBoundingClientRect(), at = Math.min(Math.max(share, 0), 1);
    holder.dataset.at = mmss(at * length);
    holder.style.setProperty("--at", `${box.left - holder.getBoundingClientRect().left + at * box.width}px`);
  };
  document.addEventListener("pointermove", (e) => {
    const range = e.target.closest?.('input[data-player="seek"]');
    if (range && !seeking) { const box = range.getBoundingClientRect(); hint(range, (e.clientX - box.left) / box.width); }
  });
  document.addEventListener("pointerout", (e) => { if (e.target.matches?.('input[data-player="seek"]') && !seeking) hint(e.target, null); });
  // keys: space plays or pauses on any page. On the stage also ← → (10 s), ↑ ↓ (volume), M, F, N, P and L
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || !P.state().song) return;
    const staged = !!stage?.open, typing = e.target.matches?.("input:not([type=range]), textarea, select, [contenteditable]");
    const busy = e.target.matches?.("button, a, summary, input, label") || !!document.querySelector("dialog[open]:not(.stage)");
    if (e.key === " " && !typing && (staged || !busy)) {
      e.preventDefault();
      const other = staged ? null : [...others].find((a) => !a.paused);  // (a preview that plays stops first)
      return other ? other.pause() : P.toggle();
    }
    if (!staged || typing) return;
    const s = P.state(), key = e.key.length === 1 ? e.key.toLowerCase() : e.key, slider = e.target.matches?.("input");  // (a slider takes the arrows)
    if ((key === "ArrowLeft" || key === "ArrowRight") && !slider) { e.preventDefault(); P.seek(s.time + (key === "ArrowLeft" ? -10 : 10)); }
    else if ((key === "ArrowUp" || key === "ArrowDown") && !slider) {
      e.preventDefault();
      P.volume((s.muted ? 0 : s.level) + (key === "ArrowUp" ? 0.1 : -0.1));
      say(`Volume ${Math.round(100 * P.state().level)} %`, 1500);
    }
    else if (key === "m") { P.mute(); say(P.state().muted ? "Muted" : "", 1500); }
    else if (key === "f") full();
    else if (key === "n") P.forth();
    else if (key === "p") P.back();
    else if (key === "l") say(LOOKS[P.look()] || "");  // L: the next piece in the middle, whatever the song
    if (key.length !== 1) return;
    word = (word + key).slice(-5);
    if (word === "cubes") P.poke("cubes");  // (the visualizer's first piece, back as a guest)
  });
  // the stage's button for the full screen says what it does next
  document.addEventListener("fullscreenchange", () => {
    const on = !!document.fullscreenElement, label = on ? "Leave full screen" : "Fill the screen";
    stage?.classList.toggle("full", on);
    all('[data-player="full"]').forEach((b) => { b.setAttribute("aria-label", label); b.title = `${label} (F)`; });
  });
  // another player of the page starts (a preview, a download in Review): the song pauses, and the other way round
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) {
    if (!P.owns(this)) { others.add(this); if (!P.state().paused) P.pause(); }
    return play.apply(this, args);
  };
  // the stage's controls fade while nothing moves, and come back with the pointer or a key
  if (stage && !above) {
    const wake = () => {
      stage.classList.remove("idle");
      clearTimeout(idle);
      idle = setTimeout(() => { if (stage.open && !P.state().paused && !stage.querySelector("[data-show=queue]:not([hidden])")) stage.classList.add("idle"); }, 4000);
    };
    for (const e of ["pointermove", "pointerdown", "keydown", "focusin"]) stage.addEventListener(e, wake);
    if (!document.fullscreenEnabled || !html.requestFullscreen) stage.querySelector('[data-player="full"]').hidden = true;  // (an iPhone)
  }
})();
