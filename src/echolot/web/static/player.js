// The player (templates/_player.html, web/player.py). Library songs play their files, songs from elsewhere their
// 30 s preview or SoundCloud's player.
//
// Pages are whole pages, so a song would stop with each click. The first page becomes the engine: it keeps the audio
// and the queue and opens every next page in a frame over itself, also before a song plays (Back stays in it then). A framed page draws the line from
// the engine in the window above. A page the frame cannot show goes the old way, and the song resumes from
// sessionStorage. The queue is kept in localStorage too, for the next tab, and one tab plays at a time.
(() => {
  "use strict";
  const SONGS = "echolot:player", AT = "echolot:player:at", VOLUME = "echolot:volume", LOOK = "echolot:look", LIGHT = "echolot:light", VISUAL = "echolot:visual", EQ = "echolot:eq", FRAME = "page-frame";
  const SETUP = "echolot:stage";  // the stage's settings
  const KEPT = "echolot:player:kept", KEPT_AT = "echolot:player:kept:at", KEPT_MS = 30 * 86400000;  // the queue for the next tab, and for how long
  const WAIT_MS = 8000;      // a framed page that has not answered by then is opened the old way
  const AGAIN_MS = 20000;    // a song that played this recently goes on after a reload
  const NEXT_SHOWN = 40;     // songs the queue lists as up next
  const BURST_MS = 700;      // a skip this soon after the last one is one of several in a row…
  const SETTLE_MS = 350;     // …and the song they end on loads once no other came for this long
  const AHEAD_S = 10;        // seconds loaded ahead before the next song loads on the spare deck
  const STALL_MS = 8000;     // a song that waits this long for data loads again where it was
  const SCREEN_S = 0.025;    // what is drawn shows this much later: a sound output as quick needs no waiting
  const END_S = 5;           // a file that cannot be read on this close to its end has ended (Chrome says so some 3 s early)
  const EVEN = -14, USUAL = -9;  // LUFS: what loud songs are turned down to, and what a song not measured yet counts as
  const RETRIES = 2;         // a failed file loads again this often (after 1 s, then 2 s) before the next song
  const REST_MS = 60000;     // paused this long, the audio output is given back (else the computer never sleeps)
  const KNOCK_MS = 5000;     // with the connection gone, how often to ask the server
  const LONG = 1000;         // a longer queue is kept as keys (sessionStorage holds some 5 MB, a song some 170 bytes)
  const NEAR = [10, 60];     // songs before and after the song kept whole then (more than NEXT_SHOWN)
  const QUIET = "data:audio/wav;base64,UklGRnQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YVAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA==";  // (10 ms of silence: Firefox decodes no empty file)
  const SOUNDCLOUD = "https://w.soundcloud.com/player/";
  const NAMES = { deezer: "Deezer", apple: "Apple Music", soundcloud: "SoundCloud" };
  const html = document.documentElement;
  const apple = /iP(hone|ad|od)/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);  // (iOS, iPadOS)
  const webkit = apple || (/Safari\//.test(navigator.userAgent) && !/Chrom(e|ium)\//.test(navigator.userAgent));  // (Safari, and every browser on iOS)
  const handheld = apple || /Android/.test(navigator.userAgent);
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const read = (store, key) => { try { return JSON.parse(store.getItem(key) || "null"); } catch (e) { return null; } };
  const write = (store, key, value) => { try { value === null ? store.removeItem(key) : store.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; } };  // (false: full)
  const csrf = () => { try { return JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || ""; } catch (e) { return ""; } };
  const visuals = () => { const v = read(localStorage, VISUAL) || {}; const now = { telemetry: "lab", pulse: "fluid" }[v.theme]; return now ? { ...v, theme: now } : v; };  // (what Lab and Fluid were called)
  // where a song's sound, cover, waveform and so on come from (files: the website's demo has them as files, tools/site)
  const address = (song, what) => song.files?.[what] || `/player/${what}?song=${encodeURIComponent(song.key)}&v=${song.v}`;
  const by = (song) => (song.credit ? song.credit.map(([text]) => text).join("") : song.artist);  // its artists (web/format.credit)
  // Streaming quality, per device (q, web/player.py streamed). Automatic: the file at home, High elsewhere, Data saver
  // when the browser asks to save data, a step smaller for the tab after two stalls in a song. A copy streams as Ogg
  // while it is made and as WebM once whole: a browser without both (Safari before 18.4) plays the files
  const RATES = { auto: "", original: "", high: "160", saver: "96" }, STEPS = ["", "160", "96"], DOWN = "echolot:quality:down";
  const opus = ["ogg", "webm"].every((kind) => !!document.createElement("audio").canPlayType?.(`audio/${kind}; codecs="opus"`));
  const atHome = document.getElementById("playbar")?.dataset.home === "1";  // (the server's word, with the page)
  const user = document.getElementById("playbar")?.dataset.user;
  const setup = () => ({ idle: "hide", after: 5, announce: true, details: true, bar: "plain", quality: "auto", even: true, ...(read(localStorage, SETUP) || {}) });
  const chosen = () => { const q = read(localStorage, SETUP)?.quality; return q in RATES ? q : "auto"; };
  const rate = () => {
    if (!opus) return "";
    if (chosen() !== "auto") return RATES[chosen()];
    if (navigator.connection?.saveData) return "96";
    return STEPS[Math.min((atHome ? 0 : 1) + (read(sessionStorage, DOWN) | 0), 2)];
  };
  // no q for a lossy file at or near the bitrate (transcode.NEAR)
  const streams = (song) => {
    const q = song.key ? rate() : "", kbps = /^(\d+) kbps$/.exec(song.quality || "");
    return q && !(kbps && Number(kbps[1]) <= 1.1 * q) ? q : "";
  };
  const copy = (song) => address(song, "audio") + (streams(song) ? `&q=${streams(song)}` : "");
  const warmth = new Map();  // a copy's address -> true once it is whole, else the request that waits for it
  // Safari plays only a whole copy: it asks for the first two bytes and the length, and a copy being made has none
  const source = (song) => {
    if (!song.key) return song.live || song.src;
    const url = copy(song);
    return webkit && url.includes("&q=") && warmth.get(url) !== true ? address(song, "audio") : url;
  };
  const id = (song) => (song.key ? song.key + song.v : song.src);
  const picture = (song) => (song.files?.cover || (song.key ? `${address(song, "cover")}&size=large` : song.cover || ""));

  let above = null;  // the engine of the window this page is framed in
  try { if (window.top !== window && window.top.EcholotPlayer) above = window.top.EcholotPlayer; } catch (e) {}

  // SoundCloud's widget in a hidden frame, with the few properties, methods and events of an audio element
  function soundcloud() {
    const m = Object.assign(new EventTarget(), { src: "", paused: true, duration: NaN, seeking: false, playbackRate: 1 });
    let widget = null, ready = null, at = 0, level = 100, wanted = false;  // (wanted: to play, as last asked)
    const fire = (name) => m.dispatchEvent(new Event(name));
    const script = () => (window.SC ? Promise.resolve() : new Promise((done, fail) => {
      const js = Object.assign(document.createElement("script"), { src: SOUNDCLOUD + "api.js", onload: done, onerror: () => { js.remove(); fail(); } });
      document.head.append(js);
    }));
    const open = (url, play) => new Promise((done) => {
      const options = { auto_play: play, visual: false, show_artwork: false };
      if (widget) return widget.load(url, { ...options, callback: done });
      const frame = Object.assign(document.createElement("iframe"), { title: "SoundCloud player", className: "soundcloud-frame", allow: "autoplay; encrypted-media" });
      frame.src = `${SOUNDCLOUD}?${new URLSearchParams({ ...options, url })}`;
      document.body.append(frame);
      widget = window.SC.Widget(frame);
      const E = window.SC.Widget.Events;
      widget.bind(E.READY, done);
      widget.bind(E.PLAY, () => {
        if (!wanted) return widget.pause();  // (a load that autoplays after the player moved on, or was paused meanwhile)
        m.paused = false;
        widget.setVolume(level);
        widget.getDuration((ms) => { m.duration = ms / 1000; fire("durationchange"); });
        fire("play");
        fire("playing");
      });
      widget.bind(E.PAUSE, () => { m.paused = true; fire("pause"); });
      widget.bind(E.FINISH, () => { m.paused = true; fire("pause"); fire("ended"); });
      widget.bind(E.PLAY_PROGRESS, (e) => { at = e.currentPosition / 1000; fire("timeupdate"); });
      widget.bind(E.ERROR, () => fire("error"));
    });
    const then = (fn) => ready?.then(fn, () => {});
    Object.defineProperty(m, "currentTime", { get: () => at, set: (t) => { at = t; then(() => widget.seekTo(t * 1000)); fire("timeupdate"); } });
    m.load = (url, play, time = 0) => {
      Object.assign(m, { src: url, paused: true, duration: NaN });
      wanted = play;
      at = time;
      ready = script().then(() => open(url, play)).then(() => { if (time) widget.seekTo(time * 1000); });
      ready.catch(() => fire("error"));
    };
    m.play = () => { wanted = true; then(() => widget.play()); return Promise.resolve(); };
    m.pause = () => { wanted = false; widget?.pause(); };
    m.volume = (value) => { level = Math.round(100 * value); widget?.setVolume(level); };
    return m;
  }

  function engine() {
    // two decks: the song plays on one while the next loads on the other, so a skip starts at once
    const decks = [new Audio(), new Audio()];
    for (const deck of decks) deck.crossOrigin = "anonymous";  // (previews reach the visualizer too: Deezer and Apple allow it)
    let audio = decks[0], spare = decks[1];
    const holds = new Map(), primed = new Set();  // deck -> the source it has loaded, the decks a click let play
    const sc = soundcloud();
    const heard = new Set();  // each page's listener: (what, detail) => …
    let songs = [], order = [], at = -1, from = "", list = "", shuffle = false, repeat = "", media = audio;  // repeat: "", "all" or "one". media: what plays the song
    let level = 1, muted = false, failed = 0, graph = null, view = null, frame = null, framed = false, waiting = 0, looked = 0, making = null;
    let asked = { play: false, time: 0 };  // how the song was last asked for
    let broke = 0;  // where the song last failed
    let settle = 0, pending = false, chose = -1e9, tries = 0, retry = 0, stall = 0, starving = false, lost = null, cut = false, good = { name: "", time: 0 };
    let jumps = 0;     // how often the song jumped (cross)
    let held = false;  // a jump in a copy being made, held until the copy is whole (far)
    const feels = new Map();  // each song's saved feel (web/player.py)
    const song = () => songs[order[at]] || null;
    const single = () => apple && document.hidden;  // (iOS may not let the spare deck start while the screen is locked)
    const upcoming = () => (repeat === "one" ? song() : null) || songs[order[at + 1]] || (repeat && order.length > 1 ? songs[order[0]] : null);  // what plays after it
    const time = () => (pending || held ? asked.time : media.currentTime || 0);
    const paused = () => (pending || held ? !asked.play : media.paused);
    const feel = (s) => {
      if (!s.key) return Promise.resolve({});
      const name = id(s);
      if (feels.size > 300) feels.clear();
      if (!feels.has(name)) feels.set(name, fetch(address(s, "feel"), { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : {})).catch(() => ({})));
      return feels.get(name);
    };
    const show = () => {
      const s = song();
      const art = s && picture(s), pixels = art ? small(art).then((made) => made.pixels) : null;
      view?.song(s ? { key: s.key || s.src, v: s.v || "", title: s.title, artist: s.artist, length: s.length, cover: art, pixels, saved: feel(s) } : null);
    };
    const tell = (what = "state", detail = null) => {
      for (const fn of [...heard]) { try { fn(what, detail); } catch (e) { heard.delete(fn); } }  // (a page that is gone)
    };
    // the queue for a reload (resume). A long one goes as keys with the songs near the song whole, or only those if
    // even the keys do not fit. One that fits in no way is not kept: an older one must not come back
    let count = { name: "", told: 0, heard: 0, began: 0 };  // the song's play, as told to Navidrome (plays, below)
    // The same goes to localStorage, for a tab opened later, from the tab that last played or changed its queue
    // (owner). Not while a song from elsewhere plays: a preview leaves the queue kept before it
    let owner = false, due = false;  // due: the kept songs are older than these
    let closed = false;  // this tab's queue was closed: a reload does not bring back the one another tab keeps
    const keep = (all, left = false) => {  // (left: the page goes)
      if (!song()) { write(sessionStorage, SONGS, null); write(sessionStorage, AT, closed ? { closed } : null); return; }
      const kept = owner && !!song().key;
      if (all || (kept && due)) {
        const base = { from, list, order: shuffle ? order : null }, near = new Set(order.slice(Math.max(at - NEAR[0], 0), at + NEAR[1] + 1)), whole = {};
        if (songs.length > LONG) songs.forEach((s, i) => { if (near.has(i) || s.queued || !s.key) whole[i] = s; });
        const ways = songs.length <= LONG ? [{ ...base, songs }] : [{ ...base, whole, keys: songs.map((s) => s.key) }, { ...base, whole, keys: songs.map((s, i) => (i in whole ? s.key : 0)) }];
        const put = (store, name) => ways.some((way) => write(store, name, way)) || write(store, name, null);
        put(sessionStorage, SONGS);
        if (kept) put(localStorage, KEPT);
        due = !kept;
      }
      const now = { at, time: time(), playing: !paused(), shuffle, repeat, ts: Date.now(), count, left, user };
      write(sessionStorage, AT, now);
      if (kept) write(localStorage, KEPT_AT, now);
    };
    // the other tabs: the one that starts to play pauses them, and the queue kept for later is its own from then on.
    // So it is with a tab whose queue changes, unless another one plays (that one says "mine")
    const tabs = "BroadcastChannel" in window ? new BroadcastChannel("echolot:player") : null;
    const claim = (what) => { const had = owner; owner = true; tabs?.postMessage(what); if (!had) keep(true); };
    const changed = () => { owner = true; tabs?.postMessage("changed"); keep(true); tell("queue"); };
    tabs?.addEventListener("message", ({ data }) => {
      if (data === "out") return player.close();  // (logged out)
      owner = false;
      if (data === "playing" && song()) player.pause();
      else if (data === "changed" && song() && !paused()) claim("mine");
    });
    const prune = (gone) => {
      const moved = new Map(), left = [];
      songs.forEach((s, i) => { if (!gone(s) || i === order[at]) { moved.set(i, left.length); left.push(s); } });
      if (left.length === songs.length) return;
      const now = moved.get(order[at]);
      order = order.filter((i) => moved.has(i)).map((i) => moved.get(i));
      left.forEach((s, i) => { songs[i] = s; });  // (the same array: a refill on its way knows it)
      songs.length = left.length;
      at = Math.max(order.indexOf(now), 0);
    };
    const refill = (key, wait = KNOCK_MS) => {
      const mine = songs;
      fetch(`/player/queue?${new URLSearchParams({ list: key })}`, { headers: { Accept: "application/json" } })
        .then((r) => (r.status === 404 ? { songs: [] } : r.ok ? r.json() : null)).catch(() => null)  // (404: the list is gone)
        .then((found) => {
          if (songs !== mine) return;  // (another queue plays since)
          if (!found) return void setTimeout(() => songs === mine && refill(key, Math.min(2 * wait, 60000)), wait);  // (no answer: the rest of the queue is not lost)
          const by = new Map(found.songs.map((e) => [e.key, e]));
          songs.forEach((s, i) => { if (s.stub && by.has(s.key)) songs[i] = by.get(s.key); });
          prune((s) => s.stub);
          keep(true);
          tell("queue");
        });
    };
    const joined = new Set();  // the decks the visualizer hears
    let crossing = false;
    // Even volume: a loud song is turned down to EVEN, as loud as streaming services play. One not measured yet counts
    // as a usual one. Never up: that could distort. (iOS lets no page set the volume)
    const evened = new Map(), factor = (s) => (setup().even ? Math.min(10 ** ((EVEN - (s?.lufs ?? USUAL)) / 20), 1) : 1);  // deck -> its song's
    const full = (deck) => (joined.has(deck) ? 1 : level * factor(evened.get(deck)));
    const loud = () => {  // (once the visualizer listens, the volume is set after it: it sees the full level)
      if (graph) graph.gain.gain.value = muted ? 0 : level * factor(evened.get(audio));
      for (const deck of decks) {
        if (!crossing || deck !== spare) deck.volume = full(deck);  // (one that takes over is silent until it does)
        deck.muted = muted && !joined.has(deck);
      }
      sc.volume(muted ? 0 : level * factor(null));
      write(localStorage, VOLUME, { level, muted });
    };
    // the song's picture, made small in a worker: a copy for the lock screen and the line, and the visualizer's pixels
    // (feel.js: SIDE). On the main thread Chrome decodes the lock screen's picture whole (some 20 ms for a 1000 px
    // cover), and the graphics card draws the line's and shrinks the visualizer's, right as the visualizer changes songs
    const SHRINK = `onmessage = async ({ data: url }) => {
      try {
        const r = await fetch(url), whole = await createImageBitmap(await r.blob());
        const draw = (w, h) => {  // (on the processor: the graphics card draws the visualizer)
          const g = new OffscreenCanvas(w, h).getContext("2d", { willReadFrequently: true });
          g.imageSmoothingQuality = "high";
          g.drawImage(whole, 0, 0, w, h);
          return g;
        };
        const copy = draw(512, Math.round((512 * whole.height) / whole.width)).canvas, pixels = draw(48, 48).getImageData(0, 0, 48, 48).data;
        whole.close();
        if (!r.ok) throw r;
        postMessage({ url, blob: await copy.convertToBlob({ type: "image/jpeg", quality: 0.9 }), pixels }, [pixels.buffer]);
      } catch (e) { postMessage({ url, blob: null, pixels: null }); }
    };`;
    const smalls = new Map();  // a cover's address -> a promise of { src: its small copy's address (else its own), pixels }
    let shrinker = null;
    const small = (url) => {
      const full = new URL(url, location.href).href;
      if (smalls.size > 20) { for (const made of smalls.values()) made.then(({ src }) => src.startsWith("blob:") && URL.revokeObjectURL(src)); smalls.clear(); }
      if (!smalls.has(full)) {
        smalls.set(full, new Promise((resolve) => {
          try { shrinker ??= new Worker(URL.createObjectURL(new Blob([SHRINK], { type: "text/javascript" }))); } catch (e) { return resolve({ src: full, pixels: null }); }
          const done = ({ data }) => {
            if (data.url !== full) return;
            shrinker.removeEventListener("message", done);
            resolve({ src: data.blob ? URL.createObjectURL(data.blob) : full, pixels: data.pixels });
          };
          shrinker.addEventListener("message", done);
          shrinker.postMessage(full);
        }));
      }
      return smalls.get(full);
    };
    const announce = () => {
      const s = song();
      if (!("mediaSession" in navigator)) return;
      if (!s) { navigator.mediaSession.metadata = null; return; }  // (closed)
      const art = picture(s), album = from;
      Promise.resolve(art && small(art)).then((made) => {
        if (song() === s) navigator.mediaSession.metadata = new MediaMetadata({ title: s.title, artist: by(s), album, artwork: made ? [{ src: made.src }] : [] });
      });
    };
    const position = () => {
      if (!("mediaSession" in navigator)) return;
      navigator.mediaSession.playbackState = !song() ? "none" : paused() ? "paused" : "playing";
      const length = !pending && Number.isFinite(media.duration) ? media.duration : song()?.length;  // (a copy still being made has none)
      if (!Number.isFinite(length) || !length || !navigator.mediaSession.setPositionState) return;
      try { navigator.mediaSession.setPositionState({ duration: length, position: Math.min(time(), length), playbackRate: media.playbackRate || 1 }); } catch (e) {}
    };
    const ahead = () => {
      const s = upcoming();
      if (!s) return;
      if (picture(s)) small(picture(s));
      feel(s);
      warmed(s);
    };
    // a browser that lets sound start only after a click (after a reload): the next click or key plays on, unless
    // it is one of the player's own
    let unlocking = false;
    const unlock = () => {
      if (unlocking) return;
      unlocking = true;
      const go = (e) => {
        for (const name of ["click", "keydown"]) document.removeEventListener(name, go, true);
        unlocking = false;
        const own = e.target.closest?.("[data-player], [data-player-list], [data-player-song], [data-player-src], [data-jump]");
        if (!own && !(e.type === "keydown" && [" ", "ArrowLeft", "ArrowRight", "m", "M", "v", "V"].includes(e.key)) && asked.play && paused()) player.resume();
      };
      for (const name of ["click", "keydown"]) document.addEventListener(name, go, true);
    };
    const begin = () => { graph?.ctx.resume().catch(() => {}); return start(); };
    const start = () => media.play().catch((e) => { if (e?.name === "NotAllowedError") unlock(); tell(); });  // (one interrupted by the next load or a pause is no error)
    const put = (s, play, time) => {
      held = false;
      audio.preload = play ? "auto" : "metadata";
      audio.src = source(s);
      holds.set(audio, source(s));
      evened.set(audio, s);
      loud();
      if (time) audio.currentTime = time;
      if (play) begin();
    };
    const again = (s) => {
      const time = good.name === id(s) ? good.time : asked.time;
      if (s.kind === "soundcloud") sc.load(s.src, asked.play, time);
      else put(s, asked.play, time);
    };
    // the song goes on from the other deck, as `url` (another quality, or the same on a deck the visualizer hears),
    // without a gap: that deck plays along unheard until both are at the same place, then one fades into the other.
    // False when it cannot, or the song, a jump or a pause came between
    const cross = async (url) => {
      const s = song(), was = audio, to = spare, had = holds.get(was), before = jumps;
      const same = () => song() === s && media === was && audio === was && holds.get(was) === had && jumps === before && !was.paused && !was.seeking && !was.ended;
      if (crossing || apple || pending || !s || !same() || (url === had && !Number.isFinite(was.duration))) return false;
      crossing = true;
      try {
        to.volume = 0;
        to.preload = "auto";
        if (holds.get(to) !== url) { to.src = url; holds.set(to, url); }
        evened.set(to, s);
        const until = performance.now() + STALL_MS;
        for (let lead = 0.1, n = 0; ; n++) {
          to.currentTime = was.currentTime + lead;
          if (!n) await to.play();
          while (to.seeking || to.readyState < 3) { if (!same() || to.error || performance.now() > until) return false; await sleep(20); }
          await sleep(150);
          if (!same() || to.paused || performance.now() > until) return false;
          const off = was.currentTime - to.currentTime;
          if (Math.abs(off) < 0.025) break;
          if (n) lead += off;  // (the first wait was for data)
        }
        [audio, spare] = [to, was];
        media = audio;
        const steps = document.hidden ? 1 : 6;  // (out of sight a timer takes a second)
        for (let i = 1; i <= steps; i++) {
          to.volume = (full(to) * i) / steps;
          was.volume = full(was) * (1 - i / steps);
          await sleep(8);
        }
        was.pause();
        return true;
      } catch (e) { return false; } finally {
        if (to !== audio) to.pause();
        crossing = false;
        loud();
        position();
        tell();
      }
    };
    const take = (s, play, time) => {  // from the spare deck where it is loaded already
      if (holds.get(spare) !== source(s) || spare.error || single()) return put(s, play, time);
      [audio, spare] = [spare, audio];
      media = audio;
      evened.set(audio, s);
      loud();
      if (Math.abs(audio.currentTime - time) > 0.3) audio.currentTime = time;
      if (play) begin();
      position();
    };
    // the next song on the spare deck once the song is well loaded ahead or to its end, so that on a slow line it
    // never takes the song's bandwidth. The seconds are summed: a file's header (web/stream) leaves a gap at the start
    const prepare = () => {
      const next = upcoming();
      if (!next || crossing || next.kind === "soundcloud" || media !== audio || audio.paused || pending || single() || audio.readyState < 4) return;
      const { buffered } = audio, t = audio.currentTime;
      let loaded = 0, end = 0;
      for (let i = 0; i < buffered.length; i++) { loaded += Math.max(buffered.end(i) - Math.max(buffered.start(i), t), 0); end = buffered.end(i); }
      const rests = !Number.isFinite(audio.duration) && audio.networkState === HTMLMediaElement.NETWORK_IDLE;  // (a copy being made buffers only some 2 s decoded: idle once all is here)
      if (loaded < AHEAD_S && !(audio.duration - end <= 1) && !rests) return;  // (a length not known yet: not loaded to its end)
      if (spare.preload !== "auto") spare.preload = "auto";  // (it goes on, after it rested while the song waited)
      if (holds.get(spare) === source(next) || !warmed(next)) return;  // (a copy being made: it loads once whole)
      spare.src = source(next);
      holds.set(spare, source(next));
    };
    const load = (play, time = 0) => {
      const s = song();
      if (!s) return;
      delete s.queued;  // (it waits no more)
      const by = s.kind === "soundcloud" ? sc : audio;
      asked = { play, time };
      good = { name: "", time: 0 };  // (the same song again, as with repeat: not where it ended)
      for (const timer of [settle, retry, stall]) clearTimeout(timer);
      current?.stop.abort();  // (the song before's copy, asked for a jump in it)
      current = null;
      pending = false; held = false; starving = false; lost = null; tries = 0;
      if (by !== media) { media.pause(); media = by; }
      if (media === sc) {
        if (stage()?.open) stage().close();  // (the visualizer cannot hear SoundCloud's player)
        sc.load(s.src, play, time);
      } else {
        audio.pause();
        attend();
        // several skips in a row: only the last one loads, once they settle
        if (play && performance.now() - chose < BURST_MS) {
          pending = true;
          settle = setTimeout(() => { pending = false; take(s, asked.play, asked.time); tell(); }, SETTLE_MS);
        } else take(s, play, time);
      }
      chose = performance.now();
      announce();
      position();
      keep(false);
      show();
      tell("song");
    };
    // Deezer's preview addresses expire: once, a fresh one (web/discover.fresh_preview)
    const fresh = (s) => {
      const track = s.kind === "preview" && s.source === "deezer" && !s.live && /\/track\/(\d+)/.exec(s.page || "");
      if (!track) return false;
      s.live = `/discover/preview?track=${track[1]}`;
      put(s, asked.play || !audio.paused, asked.time);
      return true;
    };
    const trouble = (s) => {
      if (s.kind === "soundcloud") return Promise.resolve("soundcloud");
      if (!s.key) {  // (a preview: Deezer may not offer the song here)
        const track = s.source === "deezer" && /\/track\/(\d+)/.exec(s.page || "");
        if (!track) return Promise.resolve("preview");
        return fetch(`/discover/listen?track=${track[1]}`).then((r) => r.json()).then((p) => (p.src ? "preview" : "silent"), () => "preview");
      }
      return fetch(source(s), { headers: { Range: "bytes=0-1" }, cache: "no-store" }).then((r) => {
        r.body?.cancel().catch(() => {});
        if (r.status === 404) return "gone";
        if (r.status === 401 || r.status === 403) return "login";
        return r.ok ? "format" : "server";
      }, () => "offline");
    };
    const TROUBLE = {  // what happened, and what to do when no next song plays
      gone: [(t) => `“${t}” is no longer in the library.`, ""],
      server: [(t) => `The server could not send “${t}”.`, "Try it again later."],
      format: [(t) => `This browser cannot play the file of “${t}”.`, "Try it in another browser."],
      login: [() => "Your login has ended.", "Log in again to play on."],
      preview: [() => "This preview did not play.", "Try it again later."],
      silent: [(t) => `Nobody offers a preview of “${t}” here.`, ""],
      soundcloud: [() => "SoundCloud’s player did not load.", "Try it again later."],
    };
    const OFFLINE = "The connection is gone. The song plays on once it is back.";
    // the connection is gone: the song goes on once the browser is online or the server answers again
    const away = (s) => {
      if (!cut) tell("error", OFFLINE);  // (once, until a song plays again)
      cut = true;
      const name = id(s);
      lost = () => { if (song() && id(song()) === name) again(s); };
      const knock = () => {
        retry = setTimeout(() => {
          if (!lost || !navigator.onLine) return;  // (offline: the browser's online event comes)
          fetch("/healthz", { cache: "no-store" }).then((r) => { if (!r.ok) throw r; const go = lost; lost = null; go?.(); }).catch(knock);
        }, KNOCK_MS);
      };
      clearTimeout(retry);
      knock();
    };
    // a failed song: again where it was, twice, then the next song with a word on why (not through a whole list)
    const recover = () => {
      const s = song();
      for (const timer of [retry, stall]) clearTimeout(timer);
      starving = false;
      if (!s || lost) return;
      const name = id(s);
      if (!navigator.onLine) return away(s);
      broke = good.name === name ? good.time : asked.time;
      if (tries < RETRIES) { tries += 1; retry = setTimeout(() => { if (song() && id(song()) === name) again(s); }, 1000 * tries); return; }
      tries = 0;
      trouble(s).then((what) => {
        if (!song() || id(song()) !== name) return;
        if (what === "offline") return away(s);
        failed += 1;
        const next = asked.play && what !== "login" && failed < 3 && !!upcoming() && id(upcoming()) !== name;
        const [said, todo] = TROUBLE[what];
        tell("error", `${said(s.title)} ${next ? "The next song plays." : todo}`.trim());
        if (next) return player.forth();
        asked.play = false;
        media.pause();
        tell();
      });
    };
    const mix = (first, next = []) => {  // the songs in a new random order, `first` first, then `next`
      const rest = songs.map((_, i) => i).filter((i) => i !== first && !next.includes(i));
      for (let i = rest.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [rest[i], rest[j]] = [rest[j], rest[i]]; }
      return [first, ...next, ...rest];
    };
    // Play next and Add to queue (static/songmenu.js): right after the song, or after the others put there. They go
    // into the songs where they play (`queued`), so they stay next across shuffle, reloads and another choice of song
    const queuedNext = () => { let n = 0; while (songs[order[at + 1 + n]]?.queued) n += 1; return n; };
    const queuedOnes = (to = order.length) => order.slice(at + 1, to).map((i) => songs[i]).filter((s) => s.queued);
    const slot = (fresh, step = 0) => {  // these songs after the song, or `step` songs later
      const where = order[at + step] + 1, n = fresh.length;
      songs.splice(where, 0, ...fresh);
      order = order.map((i) => (i >= where ? i + n : i));
      order.splice(at + step + 1, 0, ...fresh.map((_, i) => where + i));
    };
    const insert = (entries, soon) => {
      const fresh = [...(entries || [])].map((e) => ({ ...e, queued: true }));  // (copies: a framed page's may go)
      if (!fresh.length) return;
      if (!song()) return player.play(fresh, 0, "", "");
      const ended = !pending && media === audio && audio.ended;
      slot(fresh, soon ? 0 : queuedNext());
      changed();
      if (ended) player.forth();
      else ahead();
    };
    // the visualizer's ears: the mix and both sides, each through an analyser, before the volume
    const tap = () => {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (graph || !Context) return graph;
      const ctx = new Context({ latencyHint: "playback" });
      const into = ctx.createGain(), gain = ctx.createGain(), sides = ctx.createChannelSplitter(2);
      const both = Object.assign(ctx.createGain(), { channelCount: 2, channelCountMode: "explicit" });  // (a mono song on both sides)
      const ear = (size) => Object.assign(ctx.createAnalyser(), { fftSize: size, smoothingTimeConstant: 0 });
      const all = ear(2048), left = ear(1024), right = ear(1024), tape = ear(32768);  // (tape: the last 0.7 s of samples for ear.js)
      // Bluetooth plays a sound a fifth of a second after it left here. What the visualizer hears and its clock wait as long
      const late = ctx.createDelay(1);
      let behind = 0;
      const wait = () => {
        const now = Math.min(Math.max((ctx.outputLatency || 0) - SCREEN_S, 0), 0.6);
        if (Math.abs(now - behind) > 0.02) late.delayTime.value = behind = now;
      };
      into.connect(late);
      late.connect(all);
      late.connect(tape);
      late.connect(both).connect(sides);
      sides.connect(left, 0);
      sides.connect(right, 1);
      into.connect(gain).connect(ctx.destination);
      // the audio's time moves in steps of some 40 ms, too coarse for a beat: between them it runs on with the clock
      let ahead = null;
      const clock = () => {
        const wall = performance.now() / 1000, time = audio.currentTime || 0, by = time - wall;
        if (audio.paused || audio.seeking || audio.playbackRate !== 1) ahead = null;
        else if (ahead === null || Math.abs(by - ahead) > 0.12 || by > ahead) ahead = by;  // (a step is never early, and a jump is a seek)
        else ahead -= 0.00002;
        const length = Number.isFinite(audio.duration) ? audio.duration : song()?.length || 0;  // (a copy still being made has none)
        wait();
        return { time: Math.max((ahead === null ? time : wall + ahead) - behind, 0), paused: audio.paused, level, muted, length };
      };
      graph = { ctx, into, gain, all, left, right, tape, clock };
      loud();
      ctx.addEventListener("statechange", () => { if (ctx.state !== "running" && !audio.paused) ctx.resume().catch(() => {}); });
      return graph;
    };
    // the equalizer (static/eq.js), between the songs and the volume: what the visualizer hears stays as it is. Not on an
    // iPhone, where a song that goes through it stops with the screen off
    let equalizer = null, bending = null;
    const equalizing = () => !apple && !!read(localStorage, EQ)?.on;
    const bend = () => {
      if (!graph || !equalizer || !(bending || equalizing())) return;
      bending ??= equalizer.attach(graph.ctx, graph.into, graph.gain);
      bending(equalizer.state());
    };
    const equalize = async () => {
      if (equalizing()) equalizer ??= await import(stage().dataset.equalizer);
      if (equalizing() && !joined.has(audio) && !audio.paused && navigator.userActivation?.hasBeenActive) await listen();  // (it played bare)
      bend();
    };
    const join = (deck) => {
      if (joined.has(deck)) return;
      graph.ctx.createMediaElementSource(deck).connect(graph.into);
      joined.add(deck);
      loud();
    };
    // A deck joined while it plays falls silent for a moment. So both join before a song starts, once a click allows
    // it. Not on a phone, where the bare audio element plays on best with the screen off
    const attend = () => {
      if (joined.size || (handheld && !equalizing()) || !navigator.userActivation?.hasBeenActive || !decks.every((deck) => deck.paused) || !tap()) return;
      decks.forEach(join);
      bend();
      graph.ctx.resume().catch(() => {});
    };
    // for the visualizer: a song that plays already (after a reload, on a phone) goes on from the deck that joined
    let hearing = null;
    const listen = () => (hearing ??= (async () => {
      if (!tap()) return null;
      await Promise.race([graph.ctx.resume().catch(() => {}), sleep(500)]);
      if (!joined.has(audio) && !audio.paused && !apple) {
        join(spare);
        await cross(holds.get(audio));
      }
      decks.forEach(join);
      bend();
      return graph;
    })().finally(() => { hearing = null; }));
    const stage = () => document.getElementById("stage");
    let themeWanted = "";
    const themed = (name) => {  // static/themes.js, or festival.js with its landscapes (places.js), loaded the first time a theme of it is chosen
      themeWanted = name || "";
      if (!view) return;
      if (!name) return view.theme("");
      view.theme(name);
      const { festival, places, themes } = stage().dataset, code = name === "festival" ? Promise.all([import(festival), import(places)]).then(([module, land]) => module.dressed(land)) : import(themes);
      code.then((module) => themeWanted === name && view?.theme(name, module)).catch((e) => { console.error(e); if (themeWanted === name) view?.theme(""); });
    };
    // the graphics card gave the drawing up (visualizer.js). A theme it does so with twice within minutes is too much
    // for it: the fountain from then on, until it is chosen again
    const falls = [], RENEW_MS = [0, 5000, 20000, 60000];
    let renewed = 0, renewing = 0;
    const fallen = (name) => {
      const now = performance.now();
      falls.push({ name, at: now });
      if (!name || falls.filter((f) => f.name === name && now - f.at < 180000).length < 2) return;
      falls.length = 0;
      player.visual({ ...visuals(), theme: "" });
      tell("word", `${name[0].toUpperCase()}${name.slice(1)} is too much for this graphics card right now, so Fountain plays instead.`);
    };
    const gone = () => {  // and did not come back: a new canvas, and later another
      clearTimeout(renewing);
      if (renewed >= RENEW_MS.length) return tell("word", "The graphics card does not draw any more. Reload the page to see the visualizer. The music plays on.");
      renewing = setTimeout(() => {
        const old = stage()?.querySelector("canvas");
        if (!old || !stage().open) return void (renewed = 0);
        view?.stop();
        view = making = null;
        const fresh = old.cloneNode();
        fresh.removeAttribute("style");
        old.replaceWith(fresh);
        draw();
      }, RENEW_MS[renewed++]);
      setTimeout(() => { renewed = 0; }, 300000);
    };
    // The low performance mode, per device: as the user chose it. Without a choice the visualizer asks for it where it
    // draws slowly (visualizer.js), and it stays on for a week: then the device gets another try
    const light = () => { const kept = read(localStorage, LIGHT); return kept?.until ? Date.now() < kept.until : !!kept?.on; };
    const slowed = () => {  // true: it is on from now on
      if (read(localStorage, LIGHT)?.on === false) return false;
      write(localStorage, LIGHT, { on: true, until: Date.now() + 7 * 86400000 });
      const more = navigator.userAgent.includes("Firefox/") ? " Chrome, Edge or Brave may draw it faster." : "";
      tell("word", `Low performance mode is on, because the visualizer was slow here. You can turn it off under Visualization.${more}`);
      tell("light");
      return true;
    };
    const draw = async () => {  // the visualizer loads with the stage's first opening
      const dialog = stage();
      try {
        const ears = await listen();
        if (!view && ears) {
          // (without its ear it still draws, only the beat and the drums by ear are missing)
          const ear = () => import(dialog.dataset.ear).catch(() => null);
          making ??= Promise.all([...["visualizer", "feel", "figures"].map((name) => import(dialog.dataset[name])), ear()]).then(([visualizer, feeling, figures, hearing]) => {
            view = visualizer.create(dialog.querySelector("canvas"), ears, { feel: feeling, figures, ear: hearing, fallen, gone, slow: slowed, light: light(), scale: renewed ? 0.7 : undefined });
            const kept = view ? view.looks().indexOf(read(localStorage, LOOK)) : -1;
            if (kept > 0) { looked = kept; view.force(view.looks()[kept]); }
            if (view?.soft && !light() && slowed()) view.light(true);
            view?.want(visuals());
            themed(visuals().theme);
            show();
          });
          await making;
          if (!view) making = null;  // (asked again with the next opening)
        }
        if (view && dialog.open) view.start();
        else if (ears && !view && renewed && dialog.open) gone();
        else if (ears && !view) tell("word", "This browser can't draw the visualizer. Turn on its graphics acceleration (WebGL 2). The music plays on.");
      } catch (e) { making = null; console.error(e); }
    };

    // ---- Streaming quality: the next song's copy (web/player.py) is made whole before its deck loads it, so a skip
    // lands on a file with a length. A song streamed while its copy is made has none: a jump past what has come
    // waits for the whole copy. The server answers 204 once it is whole
    let early = null, current = null;  // the next song's request, the song's own
    const warm = (url, now) => {
      const stop = new AbortController(), w = { stop, now };
      w.done = fetch(url.replace("/player/audio?", "/player/warm?") + (now ? "&now=1" : ""), { cache: "no-store", signal: stop.signal })
        .then((r) => { if (r.status !== 204) throw new Error(`copy ${r.status}`); warmth.set(url, true); })
        .catch((e) => { if (warmth.get(url) === w) warmth.delete(url); throw e; });
      w.done.catch(() => {});
      warmth.set(url, w);
      return w;
    };
    const warmed = (s) => {  // whether the next song's copy is whole, else it is made ahead
      const url = copy(s);
      if (!s.key || !url.includes("&q=") || warmth.get(url) === true) return true;
      if (warmth.size > 200) for (const [key, value] of warmth) if (value === true) warmth.delete(key);
      const w = warmth.get(url) || warm(url, false);
      if (early && early !== w && !early.now) early.stop.abort();
      early = w;
      return false;
    };
    const whole = (s) => {
      const url = copy(s);
      if (!s.key || !url.includes("&q=") || warmth.get(url) === true) return Promise.resolve();
      const w = warmth.get(url)?.now ? warmth.get(url) : warm(url, true);
      if (current && current !== w) current.stop.abort();
      current = w;
      return w.done;
    };
    const far = (to) => {  // a jump past what has come (Firefox cannot even read on to it): held until the copy is whole
      const s = song();
      if (media !== audio || Number.isFinite(audio.duration) || !s?.key || !holds.get(audio)?.includes("&q=")) return false;
      const { buffered } = audio;
      for (let i = 0; i < buffered.length; i++) {
        if (to < buffered.start(i) || to >= buffered.end(i) - 1) continue;
        if (!held) return false;
        held = false;  // (back where it has the sound: a jump held before is off)
        audio.currentTime = to;
        if (asked.play) begin();
        return true;
      }
      asked = { play: !paused(), time: to };
      held = true;
      audio.pause();
      const go = () => { if (song() === s && held && asked.time === to) put(s, asked.play, to); };
      whole(s).then(go, go);  // (a copy that failed: the server sends the file)
      return true;
    };
    // Automatic's step down: two stalls in a song while it plays (not at its start or after a jump) stream it and the
    // rest of the tab one step smaller
    let flowing = false, stalls = { name: "", n: 0 };
    const stalled = () => {
      const s = song();
      if (!flowing || !s?.key || media !== audio || audio.seeking || chosen() !== "auto" || !opus || rate() === "96") return;
      flowing = false;
      stalls = { name: id(s), n: stalls.name === id(s) ? stalls.n + 1 : 1 };
      if (stalls.n < 2) return;
      stalls = { name: "", n: 0 };
      write(sessionStorage, DOWN, (read(sessionStorage, DOWN) | 0) + 1);
      player.requality();
    };

    const player = {
      state: () => ({ song: song(), from, list, at, count: songs.length, paused: paused(), time: time(),
        length: (!pending && Number.isFinite(media.duration) && media.duration) || song()?.length || 0, level, muted, shuffle, repeat, framed,
        staged: !!stage()?.open }),
      next: (n) => order.slice(at + 1, at + 1 + n).map((i) => ({ ...songs[i], index: i })),
      left: () => order.length - at - 1,
      on: (fn) => heard.add(fn),
      off: (fn) => heard.delete(fn),
      owns: (el) => decks.includes(el),
      go: (href) => (framed || window.top !== window ? false : (openFrame(href), true)),  // (a page's own reload or redirect)
      prime() {  // within a click: a browser that lets only a click start sound lets each deck play later
        attend();
        for (const deck of decks) {
          if (primed.has(deck) || !deck.paused) continue;
          primed.add(deck);
          const empty = !deck.currentSrc;
          if (empty) deck.src = QUIET;
          deck.play().catch(() => {});
          if (!empty) deck.pause();  // (one with a song: let play, and still where it was)
        }
      },
      small: (url) => small(url).then((made) => made.src),  // the song's picture, as a small copy
      play(queue, start, title, key) {
        const mine = queuedOnes();
        songs = [...queue]; from = title || ""; list = key || ""; failed = 0;
        order = shuffle ? mix(start) : songs.map((_, i) => i);
        at = shuffle ? 0 : start;
        slot(mine);
        keep(true);
        load(true);
      },
      playNext(entries) { insert(entries, true); },
      enqueue(entries) { insert(entries, false); },
      drop(index) {  // one upcoming song out of the queue
        const gone = songs[index];
        prune((s) => s === gone);
        changed();
        ahead();
      },
      // an upcoming song to another place among them (0: right after the song). Between songs put in the queue it is
      // one of them (`mine`: also after the last of those)
      move(index, to, mine = !!songs[index]?.queued) {
        const was = order.indexOf(index), s = songs[index], place = Math.min(Math.max(to, 0), order.length - at - 2);
        if (was <= at || (place === was - at - 1 && mine === !!s.queued)) return;
        order.splice(was, 1);
        const waiting = queuedNext();
        order.splice(at + 1 + place, 0, index);
        if (place < waiting || (place === waiting && mine)) s.queued = true;
        else delete s.queued;
        if (!shuffle) {  // (the list itself changes: `order` counts up)
          order.map((i) => songs[i]).forEach((moved, i) => { songs[i] = moved; });  // (the same array, as in prune)
          order = songs.map((_, i) => i);
        }
        changed();
        ahead();
      },
      clear() {  // the queued ones: the list plays on
        prune((s) => s.queued);
        changed();
        ahead();
      },
      toggle() { if (song()) paused() ? player.resume() : player.pause(); },
      resume() {
        if (!song() || !paused()) return;
        asked.play = true;
        if (pending || held) return tell();
        if (lost) { const go = lost; lost = null; return go(); }
        if (media === audio && (audio.error || !audio.getAttribute("src"))) { tries = 0; return put(song(), true, time()); }  // (it failed before: again)
        attend();
        begin();
      },
      pause() { asked.play = false; media.pause(); tell(); },
      requality() {  // the song at the quality now chosen, once its copy is whole
        const s = song(), url = s?.key ? copy(s) : "";
        if (url && media === audio && !pending && !held && holds.get(audio) !== url) {
          const due = () => song() === s && source(s) === url && holds.get(audio) !== url;
          whole(s).then(async () => { if (due() && !(await cross(url)) && due()) put(s, !paused(), time()); }, () => {});
        }
        tell();
      },
      forth() {
        if (at + 1 < order.length) at += 1;
        else if (repeat && order.length) at = 0;
        else return tell();
        load(true);
      },
      back() {  // (more than 3 s in: the song from its start)
        if (time() > 3 || at <= 0) { player.seek(0); return; }
        at -= 1;
        load(true);
      },
      jump(index) {
        const to = order.indexOf(index);
        if (to < 0) return;
        const passed = queuedOnes(to);  // (queued before it: they play after it)
        at = to;
        prune((s) => passed.includes(s));
        slot(passed);
        load(true);
        if (passed.length) changed();
      },
      seek(seconds) {
        const end = !pending && Number.isFinite(media.duration) ? media.duration : song()?.length || 0;
        if (!end) return;
        const to = Math.min(Math.max(seconds, 0), Math.max(end - 0.25, 0));
        jumps += 1;
        if (song()) good = { name: id(song()), time: to };
        if (pending) asked.time = to;
        else if (!far(to)) media.currentTime = to;
        tell("time");
      },
      volume(value) { level = Math.min(Math.max(value, 0), 1); muted = false; loud(); tell(); },
      mute() { muted = !muted; loud(); tell(); },
      even() { loud(); },  // (the setting changed)
      equalize: () => (apple ? null : equalize().catch((e) => console.error(e))),  // (the choice changed: static/eq.js)
      shuffle() {
        shuffle = !shuffle;
        const now = order[at], next = order.slice(at + 1, at + 1 + queuedNext());  // (those put in the queue stay next)
        order = shuffle ? mix(now, next) : songs.map((_, i) => i);
        at = shuffle ? 0 : now;
        changed();
      },
      repeat() { repeat = { "": "all", all: "one", one: "" }[repeat]; keep(false); tell(); ahead(); },
      close(out = false) {  // (out: the user logs out, so no tab plays on)
        if (stage()?.open) stage().close();
        for (const timer of [settle, retry, stall]) clearTimeout(timer);
        pending = false; held = false; lost = null; cut = false;
        sc.pause();
        for (const deck of decks) { deck.pause(); deck.removeAttribute("src"); deck.load(); }
        holds.clear();
        media = audio;
        songs = []; order = []; at = -1;
        closed = true;
        keep(false);
        for (const name of [KEPT, KEPT_AT]) write(localStorage, name, null);
        owner = false;
        tabs?.postMessage(out === true ? "out" : "changed");  // (one that plays keeps its queue)
        announce();
        position();
        tell("song");
      },
      stage(open, panel = "") {
        const dialog = stage(), show = open ?? !dialog.open;
        if (show && !dialog.open && media === audio) { dialog.showModal(); draw(); tell(); }
        else if (!show && dialog.open) dialog.close();
        if (panel && dialog.open) tell("panel", panel);
      },
      drawn: () => view?.stats() ?? null,  // (for the console)
      feel: () => (song() ? feel(song()) : Promise.resolve({})),
      look(name) {  // the piece in the middle: the next one, or the one named ("": the song's own again)
        if (!view) return "";
        const all = view.looks();
        looked = name === undefined ? (looked + 1) % all.length : Math.max(all.indexOf(name), 0);
        write(localStorage, LOOK, all[looked] || null);
        return view.force(all[looked]);
      },
      visual(choice) {  // {theme, style, colour, own, turn, spiral, place}
        if (choice) write(localStorage, VISUAL, choice);
        const kept = visuals();
        if (choice && view) { view.want(kept); themed(kept.theme); }
        return { ...kept, look: view ? view.looks()[looked] || "" : read(localStorage, LOOK) || "" };
      },
      light(on) {  // the low performance mode: turned on or off, or how it is
        if (on !== undefined) { write(localStorage, LIGHT, { on }); view?.light(on); }
        return light();
      },
      poke: (what) => view?.poke(what),
      // the song's heart in Navidrome (web/listening): true, false, or null while Navidrome does not answer
      liked(key, value, save = false) {
        for (const s of songs) if (s.key === key) s.liked = value;
        if (save) keep(true);
        tell("heart");
      },
      // a framed page has loaded: from the first one on, the frame is the window
      shown(win) {
        if (!frame || win !== frame.contentWindow) return;
        const theirs = win.document.getElementById("playbar")?.dataset.user;
        if (theirs && theirs !== user) return location.replace(win.location.href);  // (another user logged in, in another tab: this queue is not theirs)
        clearTimeout(waiting);
        if (!framed) {
          others.forEach((a) => a.pause());  // (the first page's own player, as Review's, goes with the page)
          framed = true;
          frame.classList.remove("loading");
          document.querySelectorAll("dialog[open]:not(.stage)").forEach((d) => d.close());
          document.querySelectorAll(":popover-open").forEach((p) => p.hidePopover());
          document.querySelector(".app")?.remove();
          document.getElementById("playbar")?.remove();
          history.pushState({ framed: true }, "", win.location.href);
          if (!stage()?.open) win.focus();
        } else history.replaceState({ framed: true }, "", win.location.href);
        named = win.document.title;
        titled();
      },
    };

    const on = (name, fn) => { for (const m of [...decks, sc]) m.addEventListener(name, (e) => { if (m === media) fn(e); }); };  // (the one that plays)
    const quiet = () => media === audio && (audio.src === QUIET || !audio.getAttribute("src"));  // (a click's priming, or no song)
    const over = () => (repeat === "one" ? load(true) : player.forth());
    on("ended", () => { if (!quiet()) over(); });
    on("playing", () => { if (!quiet()) claim("playing"); failed = 0; starving = false; cut = false; flowing = true; clearTimeout(stall); graph?.ctx.resume().catch(() => {}); ahead(); if (equalizing()) player.equalize(); });
    on("error", () => {
      const s = song();
      if (!s || quiet() || fresh(s)) return;
      // stray bytes after a file's last sound are an error to the browser: the song is over, not broken
      const length = (Number.isFinite(media.duration) && media.duration) || s.length;
      if (media === audio && audio.error?.code !== MediaError.MEDIA_ERR_NETWORK && navigator.onLine && good.name === id(s) && length && length - good.time < END_S) {
        if (at + 1 < order.length || repeat) return over();
        count = { name: id(s), told: 0, heard: 0, began: 0 };  // (as on "ended", below)
        asked = { play: false, time: 0 };
        put(s, false, 0);
        return tell();
      }
      recover();
    });
    // a song that waits for data and none comes (a dropped connection) loads again where it was
    const watch = () => {
      clearTimeout(stall);
      if (starving && media === audio && !lost) stall = setTimeout(recover, STALL_MS);
    };
    on("waiting", () => {  // (the next song's load rests meanwhile: the song has the line to itself)
      starving = true;
      watch();
      if (spare.networkState === HTMLMediaElement.NETWORK_LOADING) spare.preload = "metadata";
      stalled();
    });
    on("progress", () => { watch(); prepare(); });
    for (const e of ["seeking", "emptied", "play"]) on(e, () => { flowing = false; });  // (a wait after these is a start)
    // a jump: the next song stops loading (on a slow line a jump in an Ogg file asks for some five pieces in a row).
    // prepare loads it again once the song is ahead
    on("seeking", () => {
      if (spare.networkState !== HTMLMediaElement.NETWORK_LOADING || !holds.has(spare)) return;
      spare.removeAttribute("src");
      spare.load();
      holds.delete(spare);
    });
    let rest = 0;
    on("pause", () => { clearTimeout(rest); rest = setTimeout(() => { if (decks.every((deck) => deck.paused)) graph?.ctx.suspend().catch(() => {}); }, REST_MS); });
    for (const e of ["pause", "emptied"]) on(e, () => { starving = false; clearTimeout(stall); });
    for (const e of ["play", "pause", "durationchange", "waiting", "seeked", "ratechange"]) on(e, () => { keep(false); position(); tell(); });
    let saved = 0;
    on("timeupdate", () => {
      if (song() && !media.seeking && (media !== audio || audio.readyState >= 2)) good = { name: id(song()), time: media.currentTime };
      if (tries && media.currentTime > broke + 5) tries = 0;  // (past the place that failed. Not as soon as it plays: a damaged one would repeat for ever)
      if (Date.now() - saved > 5000) { saved = Date.now(); keep(false); }
      prepare();
      tell("time");
    });
    addEventListener("online", () => { if (!lost) return; const go = lost; lost = null; clearTimeout(retry); go(); });  // (the connection is back)
    if ("mediaSession" in navigator) {
      const by = (e, sign) => player.seek(time() + sign * (e.seekOffset || 10));
      const act = { play: () => player.resume(), pause: () => player.pause(), stop: () => player.pause(), previoustrack: () => player.back(),
        nexttrack: () => player.forth(), seekto: (e) => player.seek(e.seekTime), seekbackward: (e) => by(e, -1), seekforward: (e) => by(e, 1) };
      for (const [name, fn] of Object.entries(act)) { try { navigator.mediaSession.setActionHandler(name, fn); } catch (e) {} }
    }

    // the tab names the song while it plays, else the page
    let named = document.title;
    const titled = () => { document.title = song() && !paused() ? `${song().title} · ${by(song())}` : named; };
    heard.add((what) => { if (what !== "time") titled(); });

    // plays (web/listening): a library song is told to Navidrome as playing now, and as played once half of it or
    // 4 min was heard (seeks and pauses left out, never a song under 30 s). count.told: 1 playing now, 2 played
    (() => {
      let last = -1, wall = 0;  // the song's time and the clock's at the last step
      const send = (s, state) => {
        const body = new URLSearchParams({ song: s.key, state, list, since: String(Math.round((Date.now() - count.began) / 1000)) });
        fetch("/player/played", { method: "POST", body, headers: { "X-CSRF-Token": csrf() }, keepalive: true }).catch(() => {});
      };
      const anew = () => { count = { name: song() ? id(song()) : "", told: 0, heard: 0, began: 0 }; last = -1; };
      heard.add((what) => { if (what === "song") anew(); });  // (another song, or the same again)
      on("ended", anew);  // (the last one, played again from its line)
      on("playing", () => {
        const s = song();
        if (!s?.key || count.told || pending || media !== audio) return;
        count.told = 1;
        count.began = Date.now();
        send(s, "now");
      });
      on("timeupdate", () => {
        const s = song();
        if (!s?.key || pending || media !== audio || audio.paused || audio.seeking) { last = -1; return; }
        const t = audio.currentTime, now = performance.now() / 1000, step = t - last, length = (Number.isFinite(audio.duration) && audio.duration) || s.length || 0;
        if (last >= 0 && step > 0 && step <= now - wall + 1) count.heard += step;  // (a jump is a seek. A step as long as the time passed is heard: a page out of sight hears seldom)
        last = t;
        wall = now;
        if (count.told === 1 && length >= 30 && count.heard >= Math.min(length / 2, 240)) { count.told = 2; send(s, "done"); keep(false); }
      });
    })();

    // a heart given elsewhere (a song's menu, a framed page's line)
    addEventListener("echolot:liked", (e) => { if (e.detail?.song) player.liked(e.detail.song, !!e.detail.liked, true); });

    const volume = read(localStorage, VOLUME);
    if (volume) { level = Math.min(Math.max(Number(volume.level) || 0, 0), 1); muted = !!volume.muted; }
    loud();
    // what played before this page, on if it just played. A new tab: the queue kept from an earlier one, paused
    const resume = () => {
      let kept = read(sessionStorage, SONGS), was = read(sessionStorage, AT);
      if (was?.closed) { closed = true; return; }
      const here = !!kept && !!was && (was.user ?? user) === user;  // (kept before an update: no user)
      if (!here) [kept, was] = [read(localStorage, KEPT), read(localStorage, KEPT_AT)];
      if (!here && (was?.user !== user || Date.now() - was.ts > KEPT_MS)) return;
      const stub = (key) => ({ key, title: "", artist: "", length: 0, quality: "", v: "", stub: true });  // (refill brings it)
      const all = kept?.songs || kept?.keys?.map((key, i) => kept.whole?.[i] || stub(key));
      if (!all?.length || !was) return;
      if (!here) for (const s of all) delete s.liked;  // (asked again: it may have changed since)
      songs = all; from = kept.from || ""; list = kept.list || ""; shuffle = !!was.shuffle; repeat = was.repeat === true ? "all" : was.repeat || "";  // (true: kept before Repeat one)
      order = shuffle && kept.order?.length === songs.length ? kept.order : songs.map((_, i) => i);
      at = Math.min(Math.max(was.at | 0, 0), order.length - 1);
      for (const i of order.slice(0, at + 1)) delete songs[i].queued;
      prune((s) => s.stub && (!s.key || !list));  // (not kept, or no list to ask)
      load(here && !!was.playing && !!was.left && Date.now() - was.ts < AGAIN_MS, was.time || 0);  // (a duplicated tab gets a copy of this: the song plays on in the first one)
      if (here && song() && was.count?.name === id(song())) count = { ...count, ...was.count };
      if (songs.some((s) => s.stub)) refill(list);
    };
    resume();
    addEventListener("pagehide", () => keep(false, true));
    addEventListener("pageshow", (e) => { if (e.persisted && !framed) resume(); });

    // the page frame: links and forms of this page open in it
    let opening = null;  // gives up on the frame's first page
    const bare = () => { try { const w = frame.contentWindow; return w.document.URL !== "about:blank" && !w.EcholotPlayer; } catch (e) { return false; } };
    const openFrame = (href, form = null) => {
      if (!frame) {
        frame = Object.assign(document.createElement("iframe"), { id: FRAME, name: FRAME, title: "Echolot", className: "loading" });
        frame.addEventListener("load", () => { if (!framed && opening?.href && bare()) opening.end(); });  // (a page without the player, as a proxy's error: at once)
        document.body.append(frame);
        html.classList.add("framing");
      }
      if (href) frame.src = href;
      clearTimeout(waiting);  // (a click while its first page loads: the frame takes that one instead)
      const since = Date.now(), end = () => {
        clearTimeout(waiting);
        frame.remove();
        frame = null;
        html.classList.remove("framing");
        form?.removeAttribute("target");  // (its next submit goes the old way, not to a frame that is gone)
        if (href) location.href = href;
      };
      opening = { href, end };
      waiting = setTimeout(function wait() {
        let arrived = false;  // (an Echolot page that has come may take longer)
        try { const doc = frame.contentDocument; arrived = !!doc && doc.URL !== "about:blank"; } catch (e) {}  // (another site's: none)
        if ((arrived || (song() && !paused())) && Date.now() - since < 4 * WAIT_MS) waiting = setTimeout(wait, 1000);
        else end();
      }, WAIT_MS);
    };
    // (on the window: the page's own handlers on the document come first)
    addEventListener("click", (e) => {
      const a = e.target.closest?.("a[href]");
      if (!a || framed || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const to = new URL(a.href, location.href);
      const here = to.pathname === location.pathname && to.search === location.search && to.hash;
      if (a.target || a.hasAttribute("download") || to.origin !== location.origin || here) return;
      e.preventDefault();
      openFrame(to.href);
    });
    addEventListener("submit", (e) => {
      const form = e.target;
      if (framed || e.defaultPrevented || (form.target && form.target !== FRAME) || form.getAttribute("method")?.toLowerCase() === "dialog") return;
      const to = new URL(form.action, location.href);
      if (to.origin !== location.origin || to.pathname === "/logout") return;
      openFrame("", form);
      form.target = FRAME;  // (its answer lands in the frame)
    });
    document.addEventListener("htmx:beforeOnLoad", (e) => {  // (htmx would open an HX-Redirect in this window)
      const to = e.detail.xhr?.getResponseHeader("HX-Redirect");
      if (to && !framed && new URL(to, location.href).origin === location.origin) { e.preventDefault(); openFrame(to); }
    });
    // Back or Forward to an entry of this window: the frame shows it
    addEventListener("popstate", () => {
      if (!framed || !frame) return;
      let there = "";
      try { there = frame.contentWindow.location.href; } catch (e) {}
      if (there !== location.href) frame.contentWindow.location.replace(location.href);
    });
    stage()?.addEventListener("close", () => {
      view?.stop();
      stage().classList.remove("idle");
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      tell();
    });
    return player;
  }

  const P = above || engine();
  window.EcholotPlayer = P;

  // ---- this page's line, stage and rows: drawn from the engine's state, their buttons call it
  const all = (selector) => document.querySelectorAll(selector);
  const show = (name, fn) => all(`[data-show="${name}"]`).forEach(fn);
  const stage = document.getElementById("stage");
  const wide = matchMedia("(min-width: 721px)");  // (not a phone)
  const others = new Set();  // the page's other players (Review's): one sound at a time
  const LOOKS = { "": "Song’s own look", gyro: "Gyroscope", dancers: "Dancers", chains: "Chains", mandala: "Mandala", deep: "Deep sea", cubes: "Cubes", bloom: "Flower", orbit: "Orbits", speaker: "Speaker" };
  let drawn = null, wasPaused = true, seeking = false, idle = 0, note = "", noted = 0, word = "";

  // the player's song wherever the page lists it (style.css .row-play, .discover-play)
  const rows = (s) => {
    for (const el of all("[data-player-song], [data-player-src]")) {
      const now = !!s.song && (s.song.key ? el.dataset.playerSong === s.song.key : el.dataset.playerSrc === s.song.src);
      for (const box of [el, el.closest("tr, li")]) {
        box?.classList.toggle("now", now);
        box?.classList.toggle("playing", now && !s.paused);
      }
    }
    for (const el of all("[data-player-list]:not([data-player-song])")) {  // a list's Play, while the list plays
      el.classList.toggle("now", !!s.song && s.list === el.dataset.playerList);
      el.classList.toggle("playing", !!s.song && s.list === el.dataset.playerList && !s.paused);
    }
  };
  // the stage's panels, one at a time
  const PANELS = ["visual", "eq", "settings", "queue"];
  const panel = (name) => stage?.querySelector(`[data-show="${name}"]`);
  const opened = () => PANELS.find((name) => panel(name)?.hidden === false) || "";
  const pick = (radios, value) => { const all = [...radios]; (all.find((r) => r.value === value) || all[0]).checked = true; };  // (else the first)
  const visual = panel("visual");
  const colours = () => [...(visual?.querySelectorAll('input[name="own"]') || [])];
  const shades = () => {  // what shows for the choices made
    const shown = colours().filter((el) => !el.hidden).length;
    visual.querySelector(".stage-colors").hidden = visual.elements.colour.value !== "own";
    visual.querySelectorAll('[data-for="fountain"]').forEach((row) => { row.hidden = !!visual.elements.theme.value; });  // (the looks are the fountain's)
    visual.querySelector('[data-for="place"]').hidden = visual.elements.theme.value !== "festival";
    visual.querySelector('[data-for="turn"]').hidden = !["", "festival"].includes(visual.elements.theme.value);  // (Festival: how far you drift and its figure turns)
    visual.querySelector('[data-for="spiral"]').hidden = !["", "fluid", "festival"].includes(visual.elements.theme.value);  // (the fountain's rings, Fluid's whirls, the turn through the fourth dimension)
    for (const [name, none] of [["turn", "Still"], ["spiral", "Off"]]) {
      const range = visual.elements[name];
      range.style.setProperty("--v", `${50 * range.value}%`);
      visual.querySelector(`[data-show="${name}"]`).textContent = Number(range.value) ? `${range.value}×` : none;
    }
    visual.querySelector('[data-player="colour-add"]').hidden = shown >= 3;
    visual.querySelector('[data-player="colour-drop"]').hidden = shown <= 1;
  };
  const fill = () => {
    if (!visual || visual.hidden) return;
    const v = P.visual(), own = v.own?.length ? v.own : null;
    pick(visual.elements.theme, v.theme || "");  // (a theme that is no more: the fountain)
    visual.elements.look.value = v.look || "";
    visual.elements.place.value = v.place || "";
    pick(visual.elements.style, v.style || "");
    pick(visual.elements.colour, v.colour || "cover");
    visual.elements.turn.value = v.turn ?? 1;
    visual.elements.spiral.value = v.spiral ?? 1;
    visual.elements.light.checked = !!P.light?.();
    colours().forEach((el, i) => { if (own?.[i]) el.value = own[i]; el.hidden = i >= (own ? own.length : 2); });
    shades();
  };
  const choose = () => {
    P.visual({ theme: visual.elements.theme.value, place: visual.elements.place.value, style: visual.elements.style.value, colour: visual.elements.colour.value, own: colours().filter((el) => !el.hidden).map((el) => el.value), turn: Number(visual.elements.turn.value), spiral: Number(visual.elements.spiral.value) });
    shades();
  };
  const changed = (change) => { const { look, ...kept } = P.visual(); P.visual({ ...kept, ...change }); fill(); };  // (a key's change)
  visual?.addEventListener("submit", (e) => e.preventDefault());
  visual?.addEventListener("input", (e) => {
    if (e.target.name === "look") P.look(e.target.value);
    else if (e.target.name === "light") P.light?.(e.target.checked);
    else choose();
  });
  // the equalizer's form: in the line's menu, or in the stage's panel. Its script loads with the first opening
  const eqForm = document.getElementById("eq"), eqMenu = document.getElementById("eq-menu"), eqKeys = () => all('[data-show="eq-key"]');
  const eqMark = () => eqKeys().forEach((b) => b.classList.toggle("on", !!read(localStorage, EQ)?.on));
  let eqDraw = null, eqLoads = null;
  const equal = (box) => {
    if (!eqForm) return;
    if (!box.contains(eqForm)) box.append(eqForm);
    const away = () => (P.state().song?.kind === "soundcloud" ? "SoundCloud’s own player does not go through the equalizer." : "");
    eqLoads ??= import(stage.dataset.equalizer).then((eq) => { eqDraw = eq.mount(eqForm, () => { P.equalize(); eqMark(); }, away); }, (e) => { eqLoads = null; console.error(e); });
    eqDraw?.();
  };
  if (!P.equalize || apple) eqKeys().forEach((b) => b.remove());  // (or an engine from before a deploy)
  else {
    eqMenu?.addEventListener("beforetoggle", (e) => { if (e.newState === "open") equal(eqMenu); });
    addEventListener("storage", (e) => { if (e.key === EQ) { eqMark(); eqDraw?.(); if (!above) P.equalize(); } });  // (chosen in another tab, or a framed page)
    eqMark();
    if (!above) P.equalize();
  }
  const settings = panel("settings");
  const tune = () => {
    const t = setup();
    stage?.classList.toggle("keep-title", t.idle === "title");
    stage?.classList.toggle("no-details", !t.details);
    waveform();
    if (!settings || settings.hidden) return;
    pick(settings.elements.idle, t.idle);
    pick(settings.elements.after, String(t.after));
    pick(settings.elements.bar, t.bar);
    settings.elements.announce.checked = !!t.announce;
    settings.elements.details.checked = !!t.details;
    settings.elements.even.checked = !!t.even;
    settings.elements.even.closest("label").hidden = apple;
    settings.querySelector('[data-for="fading"]').hidden = t.idle === "show";
    quality();
  };
  const quality = () => {
    const select = settings.elements.quality, down = read(sessionStorage, DOWN) | 0, now = rate() === "96" ? "Data saver" : "High";
    select.value = opus ? chosen() : "original";
    select.disabled = !opus;
    let hint = "Automatic plays the original files at home, and High elsewhere.";
    if (!opus) hint = "This browser plays only the original files.";
    else if (chosen() === "auto" && navigator.connection?.saveData) hint = "Automatic plays Data saver, as this browser asks to save data.";
    else if (chosen() === "auto" && down) hint = `Automatic plays ${now} after songs stalled, until the tab closes.`;
    else if (chosen() === "auto" && !atHome) hint = "Automatic plays High here, and the original files at home.";
    settings.querySelector('[data-show="quality-hint"]').textContent = hint;
  };
  settings?.addEventListener("submit", (e) => e.preventDefault());
  const retune = (t) => {
    const was = rate();
    write(localStorage, SETUP, t);
    tune();
    paint();
    P.even?.();
    if (rate() !== was) P.requality?.();  // (an engine from before a deploy has none)
  };
  settings?.addEventListener("input", () => {
    const f = settings.elements;
    retune({ even: f.even.checked, idle: f.idle.value || "hide", after: Number(f.after.value) || 5, announce: f.announce.checked, details: f.details.checked, bar: f.bar.value || "plain", quality: opus ? f.quality.value : chosen() });
  });
  // the waveform behind the stage's seek bar (Progress: Waveform). A song without one keeps the plain bar
  const track = stage?.querySelector(".seek-wave"), waves = new Map();
  function waveform() {
    const s = P.state().song, wanted = !!track && !above && setup().bar === "wave" && !!s?.key;
    if (!wanted) { stage?.classList.remove("waved"); return; }
    const name = id(s);
    if (waves.size > 100) waves.clear();
    if (!waves.has(name)) waves.set(name, fetch(address(s, "wave"), { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : [])).catch(() => []));
    waves.get(name).then((levels) => {
      const now = P.state().song;
      if (!now || id(now) !== name || setup().bar !== "wave") return;  // (a song or a choice since)
      const ok = Array.isArray(levels) && levels.length > 0;
      stage.classList.toggle("waved", ok);
      if (ok) paintWave(name, levels);
    });
  }
  const paintWave = (name, levels) => {
    const [base, played] = track.querySelectorAll("canvas"), box = track.getBoundingClientRect(), px = window.devicePixelRatio || 1;
    const W = Math.round(box.width * px), H = Math.round(box.height * px), drawn = `${name} ${W}x${H}`;
    if (!W || !H || track.dataset.drawn === drawn) return;
    track.dataset.drawn = drawn;
    const bar = 3 * px, gap = 2 * px, n = Math.max(Math.floor((W + gap) / (bar + gap)), 1);
    const accents = ["--accent", "--accent-2"].map((name) => {
      track.style.color = `var(${name})`;
      return getComputedStyle(track).color;
    });
    track.style.color = "";
    for (const canvas of [base, played]) {
      canvas.width = W;
      canvas.height = H;
      const g = canvas.getContext("2d"), ink = g.createLinearGradient(0, 0, W, 0);
      ink.addColorStop(0, accents[0]);
      ink.addColorStop(1, accents[1]);
      g.fillStyle = canvas === base ? "rgba(255, 255, 255, 0.3)" : ink;
      for (let i = 0; i < n; i++) {
        const from = Math.floor((i * levels.length) / n), to = Math.max(from + 1, Math.floor(((i + 1) * levels.length) / n));
        let most = 0;
        for (let j = from; j < to; j++) most = Math.max(most, levels[j] || 0);
        const h = Math.max(2 * px, (most / 100) * H);
        g.fillRect(i * (bar + gap), Math.round((H - h) / 2), bar, h);
      }
    }
  };
  if (track && !above && "ResizeObserver" in window) new ResizeObserver(() => waveform()).observe(track);
  // the queue, beside the page (static, #queue-side) and as the stage's panel: the same list, drawn into each that shows
  const queue = panel("queue"), side = document.getElementById("queue-side"), QUEUE = "echolot:queue";
  const beside = matchMedia("(min-width: 1280px)");  // (it has its own room there and stays open from page to page: style.css)
  const sideOpen = () => !!side && html.classList.contains("queue-open") && html.classList.contains("has-player");
  const lists = () => [queue && !queue.hidden && !above ? queue : null, sideOpen() && (above || !P.state().framed) ? side : null].filter(Boolean);
  const openSide = (on = !sideOpen()) => {
    const had = !on && side.contains(document.activeElement);
    html.classList.toggle("queue-open", on);
    write(sessionStorage, QUEUE, on || null);
    all('[data-player="up-next"][aria-controls]').forEach((b) => b.setAttribute("aria-expanded", String(on)));
    if (on) upNext(true);
    if (had) [...all('[data-player="up-next"][aria-controls]')].find((b) => b.offsetParent)?.focus();
  };
  const span = (s) => (s >= 36000 ? `${Math.round(s / 3600)} h` : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min` : `${Math.max(1, Math.round(s / 60))} min`);
  const make = (tag, className = "", text = "") => Object.assign(document.createElement(tag), { className, textContent: text });
  const upNext = (top = false) => {
    if (dragged) return void (dragged.late = true);  // (drawn once the song is let go)
    for (const box of lists()) drawQueue(box, top);
  };
  const drawQueue = (queue, top) => {
    const s = P.state();
    if (!s.song) return;
    const left = P.left(), next = P.next(NEXT_SHOWN), more = left - next.length, seconds = P.next(left).reduce((sum, song) => sum + (song.length || 0), 0);
    const drawn = new Map([...queue.querySelectorAll("img")].map((img) => [img.getAttribute("src"), img]));  // (taken over: no flicker)
    const art = (src) => {
      const had = drawn.get(src);
      drawn.delete(src);
      if (had) return had;
      const img = Object.assign(document.createElement("img"), { alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => img.remove());
      img.src = src;
      return img;
    };
    const row = (song, here) => {
      const li = make("li", here ? "here" : ""), item = make(here ? "div" : "button", "stage-song"), cover = make("span", "stage-song-cover", "♫");
      if (picture(song)) cover.append(art(picture(song)));
      if (here) cover.append(Object.assign(make("span", "bars"), { innerHTML: "<i></i><i></i><i></i>" }));
      else { item.type = "button"; item.dataset.jump = song.index; item.title = "Play"; }
      const names = make("span", "stage-song-names");
      names.append(make("span", "stage-song-title", song.title), make("span", "stage-song-artist", by(song)));
      item.append(cover, names, make("span", "num stage-song-length", song.length ? mmss(song.length) : ""));
      li.append(item);
      if (!here) {
        li.dataset.index = song.index;
        li.append(document.getElementById("queue-keys").content.cloneNode(true));
        const [, drop, handle] = li.children;
        drop.title = "Remove from the queue";
        drop.dataset.drop = song.index;
        drop.setAttribute("aria-label", `Remove ${song.title} from the queue`);
        handle.setAttribute("aria-label", `Move ${song.title} in the queue`);
        if (!P.move) handle.remove();  // (an engine from before a deploy)
      }
      return li;
    };
    const list = (songs, here) => { const ol = make("ol"); ol.append(...songs.map((song) => row(song, here))); return ol; };
    const body = queue.querySelector('[data-show="queue-list"]'), parts = [make("p", "stage-queue-label", s.repeat === "one" ? "Now playing, on repeat" : "Now playing"), list([s.song], true)];
    const other = next.findIndex((song) => !song.queued), mine = other < 0 ? next.length : other;
    if (mine) {
      const label = make("p", "stage-queue-label", "Next in queue"), clear = Object.assign(make("button", "link", "Clear"), { type: "button", title: "Take out the songs you queued" });
      clear.dataset.player = "queue-clear";
      label.append(clear);
      const ol = list(next.slice(0, mine), false);
      ol.dataset.mine = "";
      parts.push(label, ol);
    }
    if (next.length > mine) parts.push(make("p", "stage-queue-label", `${mine ? "Then" : "Next"}${s.from ? ` from ${s.from}` : ""}${s.shuffle ? ", shuffled" : ""}`), list(next.slice(mine), false));
    if (!next.length) parts.push(make("p", "stage-queue-empty", s.repeat === "all" && s.count > 1 ? "After this song the list starts over." : "Nothing plays after this song. Add songs with the ⋯ beside them, or play a playlist."));
    if (more > 0) parts.push(make("p", "stage-queue-more", `and ${more.toLocaleString("en")} more`));
    body.replaceChildren(...parts);
    if (top) body.scrollTop = 0;
    const count = left ? `${left.toLocaleString("en")} ${left === 1 ? "song" : "songs"}${seconds ? ` · ${span(seconds)}` : ""}` : "";
    queue.querySelector('[data-show="queue-count"]').textContent = count;
  };
  const edit = (button, change) => {  // the queue, from its panel: the focus stays where it was in the list
    const box = button.closest(".queue-side, .stage-queue"), rows = () => [...box.querySelectorAll("[data-drop]")], n = Math.max(rows().indexOf(button), 0);
    change();
    (rows()[n] || rows()[n - 1] || (box === side ? side.querySelector('[data-player="up-next"]') : stage.querySelector('.stage-side [data-player="queue"]')))?.focus({ preventScroll: true });
  };
  // the order: a row dragged by its handle, or anywhere with a mouse, or moved by the arrow keys on its handle
  let dragged = null;  // { li, box, id, y, began, late }
  const places = (box) => [...box.querySelectorAll("li[data-index]")];
  const place = (y) => {  // the dragged row goes where the pointer is, into either list
    const { li, box } = dragged, over = places(box).filter((el) => el !== li).find((el) => { const r = el.getBoundingClientRect(); return y >= r.top && y <= r.bottom; });
    if (!over) return;
    const r = over.getBoundingClientRect();
    if (y < r.top + r.height / 2) over.before(li); else over.after(li);
  };
  const scroll = () => {  // near the list's top or bottom it scrolls along
    if (!dragged?.began) return;
    const body = dragged.box.querySelector(".stage-queue-body"), r = body.getBoundingClientRect(), y = dragged.y, edge = 40;
    const by = y < r.top + edge ? y - r.top - edge : y > r.bottom - edge ? y - r.bottom + edge : 0;
    if (by) { body.scrollTop += Math.max(-12, Math.min(12, by / 3)); place(y); }
    requestAnimationFrame(scroll);
  };
  const letGo = (keep) => {
    const was = dragged;
    if (!was) return;
    dragged = null;
    if (!was.began) return;
    was.li.classList.remove("dragging");
    html.classList.remove("queue-dragging");
    addEventListener("click", (e) => { e.stopPropagation(); e.preventDefault(); }, { capture: true, once: true, signal: AbortSignal.timeout(50) });  // (the drag's own click plays nothing)
    // (another song began meanwhile: the places have changed, and the dragged one may play)
    const still = P.state().at === was.at && P.next(NEXT_SHOWN).some((s) => s.index === Number(was.li.dataset.index));
    if (keep && still) P.move(Number(was.li.dataset.index), places(was.box).indexOf(was.li), "mine" in was.li.parentElement.dataset);
    upNext();
  };
  for (const box of [queue, side]) {
    if (!box || !P.move) continue;
    box.addEventListener("pointerdown", (e) => {
      const li = e.target.closest("li[data-index]"), handle = e.target.closest(".drag-handle");
      if (!li || e.button || dragged || (!handle && (e.pointerType !== "mouse" || e.target.closest("[data-drop]")))) return;
      if (handle) e.preventDefault();
      dragged = { li, box, id: e.pointerId, y: e.clientY, from: e.clientY, at: P.state().at, began: false, late: false };
    });
    box.addEventListener("dragstart", (e) => e.preventDefault());  // (a cover is no picture to drag out)
    box.addEventListener("keydown", (e) => {
      const li = e.target.closest(".drag-handle")?.closest("li");
      if (!li || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();  // (on the stage they are the volume)
      const n = places(box).indexOf(li) + (e.key === "ArrowUp" ? -1 : 1);
      if (n < 0 || n >= places(box).length) return;
      P.move(Number(li.dataset.index), n);
      places(box)[n]?.querySelector(".drag-handle")?.focus();
    });
  }
  addEventListener("pointermove", (e) => {
    if (!dragged || e.pointerId !== dragged.id) return;
    dragged.y = e.clientY;
    if (!dragged.began) {
      if (Math.abs(e.clientY - dragged.from) < 5) return;
      dragged.began = true;
      dragged.li.classList.add("dragging");
      html.classList.add("queue-dragging");
      requestAnimationFrame(scroll);
    }
    place(e.clientY);
  });
  addEventListener("pointerup", (e) => { if (e.pointerId === dragged?.id) letGo(true); });
  addEventListener("pointercancel", (e) => { if (e.pointerId === dragged?.id) letGo(false); });
  const open = (name) => {  // a panel ("": none). Focus in a closing one goes back to its button
    const had = PANELS.find((n) => n !== name && panel(n)?.contains(document.activeElement));
    for (const n of PANELS) {
      if (!panel(n)) continue;
      panel(n).hidden = n !== name;
      all(`[data-player="${n}"]`).forEach((b) => b.setAttribute("aria-expanded", String(n === name)));
    }
    if (had) [...all(`[data-player="${had}"]`)].find((b) => b.offsetParent)?.focus();
    upNext(true);
    fill();
    tune();
    if (name === "eq") equal(panel("eq"));
  };
  // the song's heart (web/listening): a click shows at once and is taken back if Navidrome does not take it
  const heart = (() => {
    const AWAY = "Navidrome does not answer, so hearts are off for now.";
    const AGAIN = 60000;  // ms after which a heart Navidrome did not answer for is asked again
    const asked = new Map(), going = new Set(), given = new Map();  // key -> when asked; hearts on their way; key -> when last given
    const ask = (s) => {
      const since = performance.now();
      if (asked.has(s.key) && (s.liked !== null || since - asked.get(s.key) < AGAIN)) return;
      asked.set(s.key, since);
      fetch(`/player/like?song=${encodeURIComponent(s.key)}`, { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : null)).catch(() => null)
        .then((found) => { if (!going.has(s.key) && !(given.get(s.key) >= since)) P.liked(s.key, found ? !!found.liked : null); });  // (not an answer from before a click)
    };
    if (!above) for (const name of ["echolot:liked", "echolot:liking"]) addEventListener(name, (e) => given.set(e.detail?.song, performance.now()));  // (given in a song's menu, or a click on a line)
    const draw = (s) => {
      const own = !!s?.key && !!P.liked, on = !!s?.liked, away = own && s.liked === null;  // (an engine from before a deploy has no hearts)
      all('[data-player="like"]').forEach((b) => {
        b.hidden = !own;
        b.classList.toggle("away", away);
        b.setAttribute("aria-pressed", String(on));
        b.setAttribute("aria-label", on ? "Unlike" : "Like");
        b.title = away ? AWAY : on ? "Unlike" : "Like";
      });
      if (own && (s.liked === undefined || s.liked === null) && !above) ask(s);  // (the window above asks for its frame)
    };
    const toggle = () => {
      const s = P.state().song;
      if (!s?.key || !P.liked || going.has(s.key)) return;
      const was = s.liked, on = !was, key = s.key;
      going.add(key);
      try { window.top.dispatchEvent(new CustomEvent("echolot:liking", { detail: { song: key } })); } catch (e) {}  // (the window that asks: an answer from before is old)
      P.liked(key, on);
      const body = new URLSearchParams({ song: key, on: on ? "1" : "0" });
      fetch("/player/like", { method: "POST", body, headers: { "X-CSRF-Token": csrf(), Accept: "application/json" } })
        .then((r) => r.json().catch(() => ({})).then((said) => {
          if (!r.ok) throw Object.assign(said, { status: r.status });
          P.liked(key, !!said.liked, true);
          if (said.still) window.toast?.(`Unliked here. Still liked on ${said.still}.`);
          try { window.top.dispatchEvent(new CustomEvent("echolot:liked", { detail: { song: key, liked: !!said.liked } })); } catch (e) {}  // (a song's menu hears of it)
        }))
        .catch((e) => {
          P.liked(key, was === undefined && e?.status === 503 ? null : was);  // (back as it was: unknown is away)
          hear("error", typeof e?.detail === "string" ? e.detail : "The heart did not reach Navidrome. Try it again.");
        })
        .finally(() => going.delete(key));
    };
    return { draw, toggle };
  })();
  const paint = (what = "state") => {
    const s = P.state(), song = s.song;
    html.classList.toggle("has-player", !!song);
    if (!song) { drawn = null; side?.querySelector(".stage-queue-body").replaceChildren(); return rows(s); }
    if (what !== "time") {
      if (drawn !== id(song)) {
        drawn = id(song);
        const art = picture(song), elsewhere = !song.key;
        show("title", (el) => { el.textContent = song.title; });
        show("artist", (el) => {  // each name a link to their page (a song from elsewhere: as it comes)
          const part = ([text, name]) => (name ? Object.assign(document.createElement("a"), { href: `/artists/named?${new URLSearchParams({ name: text })}`, textContent: text }) : text);
          el.classList.add("credit");
          el.replaceChildren(...(song.key && song.credit ? song.credit.map(part) : [by(song)]));
        });
        const key = drawn;
        show("cover", (el) => { el.hidden = true; el.removeAttribute("src"); });
        if (art) Promise.resolve(P.small ? P.small(art) : art).then((src) => { if (drawn === key) show("cover", (el) => { el.src = src; }); });  // (an engine from before a deploy has none)
        show("feel", (el) => { el.hidden = true; });
        show("source", (el) => {
          el.hidden = !elsewhere;
          if (!elsewhere) return;
          el.href = song.page || "";
          el.dataset.source = song.source;
          el.title = song.kind === "soundcloud" ? "Playing in SoundCloud’s player. Open it on SoundCloud" : `A 30 s preview from ${NAMES[song.source] || song.source}. Open it there`;
        });
        show("source-name", (el) => { el.textContent = song.kind === "soundcloud" ? "SoundCloud" : "Preview"; });
        all('[data-player="about"]').forEach((b) => { b.title = elsewhere ? `Open it on ${NAMES[song.source] || song.source}` : "About this song"; });
        all(".playbar-menu").forEach((b) => {  // (its menu: static/songmenu.js)
          b.hidden = elsewhere;
          Object.assign(b.dataset, { songMenu: song.key || "", title: song.title, artist: by(song) });
          b.setAttribute("aria-label", `More for ${song.title}`);
        });
        all('[data-player="stage"]').forEach((b) => { b.disabled = song.kind === "soundcloud"; });  // (the visualizer cannot hear SoundCloud's player)
        P.feel().then((f) => {  // what a model heard in it, where one has: its genre, tempo and key
          const text = [f.genre, f.bpm ? `${Math.round(f.bpm)} BPM` : "", f.key].filter(Boolean).join(" · ");
          if (drawn === key) show("feel", (el) => { el.textContent = text; el.hidden = !text; });
        });
        upNext(true);
        waveform();
      } else if (what === "queue") upNext();
      show("quality", (el) => {  // (the file's, or the smaller copy it streams as)
        const q = streams(song), text = q ? `Opus ${q}` : song.quality || "";
        el.textContent = text;
        el.title = q ? `A smaller copy of the ${song.quality === "Lossy" ? "lossy" : song.quality} file` : "";
        el.hidden = !text;
      });
      show("rate", (el) => {  // (the line's tag: what streams now. A preview has no choice, SoundCloud's player no tag)
        const q = streams(song), text = song.kind === "soundcloud" ? "" : !song.key ? "Preview" : q ? `Opus ${q}` : song.quality || "Original";
        el.textContent = text;
        el.hidden = !text;
        el.disabled = !song.key || !opus;
        el.title = !song.key ? "A 30 s preview" : opus ? "Streaming quality" : "This browser plays only the original files";
      });
      all('[data-rate]').forEach((b) => b.setAttribute("aria-checked", String(b.dataset.rate === chosen())));
      show("from", (el) => {  // (a note for a while, each sentence kept whole: style.css .noted)
        el.classList.toggle("noted", !!note);
        if (!note) el.textContent = s.from ? `From ${s.from}` : "";
        else el.replaceChildren(...note.split(/(?<=[.!?])\s+/).flatMap((text, i) => (i ? [" ", make("span", "s", text)] : [make("span", "s", text)])));
      });
      for (const el of [document.getElementById("playbar"), stage]) {
        el?.classList.toggle("playing", !s.paused);
        el?.classList.toggle("muted-now", s.muted || s.level === 0);
      }
      all('[data-player="toggle"]').forEach((b) => b.setAttribute("aria-label", s.paused ? "Play" : "Pause"));
      all('[data-player="mute"]').forEach((b) => { b.setAttribute("aria-label", s.muted ? "Unmute" : "Mute"); b.title = `${s.muted ? "Unmute" : "Mute"} (M)`; });
      all('[data-player="shuffle"]').forEach((b) => b.setAttribute("aria-pressed", String(s.shuffle)));
      all('[data-player="repeat"]').forEach((b) => {
        b.dataset.repeat = s.repeat;
        b.setAttribute("aria-pressed", String(!!s.repeat));
        b.title = { all: "Repeat all", one: "Repeat one" }[s.repeat] || "Repeat";
        b.setAttribute("aria-label", b.title);
      });
      all('[data-player="next"]').forEach((b) => { b.disabled = !s.repeat && !P.left(); });  // (nothing after it)
      all('[data-player="volume"]').forEach((r) => { r.value = Math.round((s.muted ? 0 : s.level) * 100); r.style.setProperty("--v", `${r.value}%`); });
      rows(s);
      heart.draw(song);
      if (!s.paused && wasPaused) others.forEach((a) => a.pause());
      wasPaused = s.paused;
    }
    const done = s.length ? Math.min(s.time / s.length, 1) : 0;
    show("time", (el) => { el.textContent = mmss(s.time); });
    show("length", (el) => { el.textContent = mmss(s.length); });
    show("done", (el) => { el.style.width = `${100 * done}%`; });
    if (!seeking) all('[data-player="seek"]').forEach((r) => { r.value = Math.round(1000 * done); r.style.setProperty("--v", `${100 * done}%`); r.parentElement.style.setProperty("--v", `${100 * done}%`); });
  };
  const say = (text, ms = 2500) => {  // a word on the stage's top line, for a while (a toast would lie behind the stage)
    note = text;
    clearTimeout(noted);
    noted = setTimeout(() => { note = ""; paint(); }, ms);
    paint();
  };
  // ---- the song's lyrics over the stage's picture (web/player.song_lyrics): on or off, as last chosen on this device.
  // With times the current line is bright and in the middle, a click on a line jumps there, and a scroll by hand stops
  // the following for a while. They stay while the controls rest
  const lyrics = (() => {
    const HAND_MS = 5000, LEAD_S = 0.15, LYRICS = "echolot:lyrics";  // (a line lights up over 0.3 s: it begins a little early)
    const view = above ? null : panel("lyrics"), body = view?.firstElementChild, still = matchMedia("(prefers-reduced-motion: reduce)");
    let on = !!read(localStorage, LYRICS), name = "", lines = [], els = [], now = -1, centred = false, hand = 0, soon = 0;
    const middle = (smooth = true) => {
      const el = els[Math.max(now, 0)];
      if (!el || hand) return;
      centred = true;
      const top = el.offsetTop - (body.clientHeight - el.offsetHeight) / 2;
      body.scrollTo({ top, behavior: smooth && !still.matches ? "smooth" : "instant" });
    };
    const follow = (smooth = true) => {
      clearTimeout(soon);
      if (!els.length) return;
      const { time, paused } = P.state(), at = lines.findLastIndex(([t]) => t <= time + LEAD_S), moved = at !== now;
      if (moved) {
        els[now]?.removeAttribute("aria-current");
        els[at]?.setAttribute("aria-current", "true");
        now = at;
        centred = false;
      }
      if (!centred && (moved || !paused || !smooth)) middle(smooth);  // (who scrolls while it is paused stays there)
      const wait = 1000 * (lines[at + 1]?.[0] - LEAD_S - time);  // (the song's time comes some 4 times a second: a line starts between)
      if (!paused && wait < 1000) soon = setTimeout(follow, Math.max(wait, 15));
    };
    const letGo = () => { clearTimeout(hand); hand = 0; body.classList.remove("by-hand"); };
    const byHand = () => {
      if (!els.length) return;
      clearTimeout(hand);
      centred = false;
      body.classList.add("by-hand");
      hand = setTimeout(() => { letGo(); follow(); }, HAND_MS);
    };
    const note = (text) => { body.replaceChildren(make("p", "stage-lyrics-none", text)); view.classList.add("none"); };
    const draw = (found) => {
      lines = found.synced ? found.lines : [];
      if (!found.lines.length) return note("No lyrics for this song yet.");
      view.classList.remove("none");
      if (!found.synced) {
        body.replaceChildren(Object.assign(make("div", "stage-lyrics-plain", found.lines.map(([, text]) => text).join("\n")), { dir: "auto" }));
        body.scrollTop = 0;
        return;
      }
      els = lines.map(([, text]) => Object.assign(make("button", text ? "lyric" : "lyric pause", text || "♪"), { type: "button", dir: "auto" }));
      const list = make("div", "stage-lyrics-lines");
      list.append(...els);
      body.replaceChildren(list);
      follow(false);
    };
    const load = (song) => {
      name = id(song);
      letGo();
      clearTimeout(soon);
      lines = []; els = []; now = -1; centred = false;
      body.replaceChildren();
      view.classList.add("none");  // (no shade before there is something to read)
      const mine = name;
      fetch(address(song, "lyrics"), { headers: { Accept: "application/json" } })
        .then((r) => { if (!r.ok) throw r; return r.json(); })
        .then((found) => { if (name === mine) draw(found); })  // (else another song plays since)
        .catch(() => { if (name === mine) note("The lyrics did not load. Try it again later."); });
    };
    const hear = (what) => {
      if (!view || what === "heart") return;
      const song = P.state().song, shown = on && stage.open && !!song?.key;  // (a preview has none)
      if (what !== "time") all('[data-player="lyrics"]').forEach((b) => { b.hidden = !song?.key; b.setAttribute("aria-pressed", String(on)); });
      if (!shown) { view.hidden = true; name = ""; clearTimeout(soon); return; }
      view.hidden = false;
      if (name !== id(song)) load(song);
      else follow();
    };
    const toggle = () => { on = !on; write(localStorage, LYRICS, on || null); hear("state"); };
    if (view) {
      for (const e of ["wheel", "touchmove"]) body.addEventListener(e, byHand, { passive: true });
      body.addEventListener("scroll", () => { if (hand) byHand(); }, { passive: true });  // (a swipe rolls on after the finger)
      body.addEventListener("click", (e) => {
        const at = els.indexOf(e.target.closest(".lyric"));
        if (at < 0) return;
        letGo();
        P.seek(lines[at][0]);
        middle();  // (also where the line is the current one already)
      });
      if ("ResizeObserver" in window) new ResizeObserver(() => middle(false)).observe(body);
      P.on(hear);
    }
    return { toggle };
  })();
  let onStage = false;
  const hear = (what, detail) => {
    if (stage && !above && stage.open !== onStage && (onStage = stage.open)) wake();  // (the stage opens: its controls rest from then on)
    if (stage?.classList.contains("idle") && P.state().paused) wake();  // (it pauses: they come back)
    if (what === "song") told();
    if (what === "panel") return above ? undefined : open(detail);  // (the line in the frame opens it on the window's stage)
    if (what === "light") return fill();
    if (what === "word") return stage?.open ? say(detail, 15000) : undefined;
    if (what !== "error") return paint(what);
    if (stage?.open) say(detail, 6000);
    if (above || !P.state().framed) window.toast?.(detail, "error");  // (over a framed page, that page says it)
  };

  all('[data-player="up-next"][aria-controls]').forEach((b) => b.setAttribute("aria-expanded", String(html.classList.contains("queue-open"))));
  P.on(hear);
  addEventListener("pagehide", () => { if (above) P.off(hear); });
  addEventListener("pageshow", (e) => { if (e.persisted) { P.on(hear); above?.shown(window); paint(); } });
  document.addEventListener("htmx:afterSwap", () => rows(P.state()));
  above?.shown(window);
  for (const [on, name] of [[document, "htmx:replacedInHistory"], [window, "hashchange"]]) on.addEventListener(name, () => above?.shown(window));  // (a filter: the window's address follows, for a reload or a copied link)
  paint();

  for (const img of all('[data-show="cover"]')) {
    img.addEventListener("error", () => { img.hidden = true; });
    img.addEventListener("load", () => { img.hidden = false; });
  }

  let asking = 0;
  const fetched = async (list, song = "") => {  // a list's songs from the server, or one song
    const r = await fetch(`/player/queue?${new URLSearchParams({ list, song })}`, { headers: { Accept: "application/json" } });
    const found = await r.json().catch(() => ({}));
    if (!r.ok || !found.songs?.length) throw Object.assign(new Error(), { said: typeof found.detail === "string" ? found.detail : "" });
    return found;
  };
  const unplayed = (e) => window.toast?.(e.said || "That did not play. Try it again.", "error");  // (not the browser's words for a failed request)
  const start = async (el) => {
    const s = P.state(), d = el.dataset, mine = ++asking;  // (of two clicks whose queues come in at once, the later one plays)
    if (d.playerSrc) {  // a song from elsewhere (Search): its preview, or SoundCloud's player
      if (s.song && !s.song.key && s.song.src === d.playerSrc) return P.toggle();
      asking += 1;  // (a list asked for before this click plays no more)
      P.prime();
      return P.play([{ kind: d.kind, src: d.playerSrc, page: d.page, source: d.source, title: d.title, artist: d.artist, cover: d.cover, length: 0 }], 0, "", "");
    }
    const list = d.playerList || "", key = d.playerSong || "";
    if (s.song && (key ? s.song.key === key && (!list || s.list === list) : s.list === list)) return P.toggle();  // (its song, or its list: it pauses)
    P.prime();
    try {
      const found = await fetched(list, key);
      if (mine === asking) P.play(found.songs, found.start, found.title, list);
    } catch (e) { if (mine === asking) unplayed(e); }
  };
  const shuffled = async (list) => {  // a list's songs in a random order, from a random one
    const mine = ++asking;
    P.prime();
    try {
      const found = await fetched(list);
      if (mine !== asking) return;
      P.play(found.songs, Math.floor(Math.random() * found.songs.length), found.title, list);
      if (!P.state().shuffle) P.shuffle();  // (the song stays, the rest comes in a random order)
    } catch (e) { if (mine === asking) unplayed(e); }
  };
  const QUEUE_MOST = 1000;  // songs of a list that go into the queue at once
  const queued = async (list, soon) => {  // a whole list into the queue. Nothing plays yet: it plays, as with Play
    const idle = !P.state().song, mine = idle ? ++asking : 0;
    if (idle) P.prime();
    try {
      const found = await fetched(list), songs = found.songs.slice(0, QUEUE_MOST), n = songs.length;
      if (idle) return mine === asking && P.play(found.songs, 0, found.title, list);
      if (soon) P.playNext(songs);
      else P.enqueue(songs);
      const which = `${n < found.songs.length ? "The first " : ""}${n.toLocaleString("en")} ${n === 1 ? "song" : "songs"}`;
      window.toast?.(soon ? `${which} ${n === 1 ? "plays" : "play"} next.` : `${which} added to the queue.`);
    } catch (e) { if (!idle || mine === asking) unplayed(e); }
  };
  const full = () => {  // the page fills the screen: a dialog cannot
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (stage?.open) html.requestFullscreen?.({ navigationUI: "hide" }).catch(() => {});
  };
  document.addEventListener("click", (e) => {
    const go = e.target.closest?.("[data-player-list], [data-player-song], [data-player-src]");
    if (go) { e.preventDefault(); return start(go); }
    const mixed = e.target.closest?.("[data-shuffle]");
    if (mixed) {
      if (wide.matches) P.listen?.();
      return shuffled(mixed.dataset.shuffle);
    }
    const whole = e.target.closest?.("[data-queue-list]");
    if (whole) return queued(whole.dataset.queueList, whole.dataset.when === "next");
    const jump = e.target.closest?.("[data-jump]");
    if (jump) return P.jump(Number(jump.dataset.jump));
    const drop = e.target.closest?.("[data-drop]");
    if (drop) return edit(drop, () => P.drop(Number(drop.dataset.drop)));
    if (stage?.open && opened() && !e.target.closest?.(".stage-panel, button, input, select, a, label")) return open("");  // (a click beside a panel closes it, not one on a control)
    const button = e.target.closest?.("[data-player]"), act = button?.dataset.player;
    if (!act && stage?.open && e.target.matches?.(".stage-ui, .stage-canvas")) return P.poke("tap");  // (a tap on the picture)
    if (!act || button.matches("input")) return;
    const song = P.state().song;
    if (["toggle", "prev", "next"].includes(act)) P.prime();  // (within the click: both decks may play from then on)
    if (act === "toggle") P.toggle();
    else if (act === "prev") P.back();
    else if (act === "next") P.forth();
    else if (act === "mute") P.mute();
    else if (act === "shuffle") P.shuffle();
    else if (act === "repeat") P.repeat();
    else if (act === "close") P.close();
    else if (act === "like") heart.toggle();
    else if (act === "about" && song && !song.key) { if (song.page) window.open(song.page, "_blank", "noopener"); }  // (a song from elsewhere: its page)
    else if (act === "up-next") openSide();
    else if (act === "queue-clear") edit(button, () => P.clear());
    else if (act === "stage" || (act === "about" && !wide.matches)) P.stage();  // (a phone: the names open the stage)
    else if (act === "about" && song) window.htmx?.ajax("GET", `/song?key=${encodeURIComponent(song.key)}`, { target: "#song-panel-body", swap: "innerHTML" });
    else if (act === "full") full();
    else if (act === "rate") retune({ ...setup(), quality: button.dataset.rate });
    else if (act === "lyrics") lyrics.toggle();
    else if (PANELS.includes(act)) open(opened() === act ? "" : act);
    else if (act === "colour-add") { colours().find((el) => el.hidden)?.removeAttribute("hidden"); choose(); }
    else if (act === "colour-drop") { const shown = colours().filter((el) => !el.hidden); if (shown.length > 1) shown.at(-1).hidden = true; choose(); }
  });
  document.addEventListener("submit", (e) => {  // (Log out: the queue goes with the user)
    if (e.target.getAttribute("action") === "/logout") P.close(true);
  });
  document.addEventListener("input", (e) => {
    const range = e.target.closest?.("input[data-player]");
    if (!range) return;
    range.style.setProperty("--v", `${(100 * range.value) / range.max}%`);
    if (range.dataset.player === "volume") P.volume(range.value / 100);
    else { seeking = range; hint(range, range.value / range.max); }  // (the song jumps once the thumb is let go)
  });
  document.addEventListener("change", (e) => {
    const range = e.target.closest?.('input[data-player="seek"]');
    if (!range) return;
    seeking = false;
    hint(range, null);
    P.seek((range.value / 1000) * P.state().length);
  });
  // the time under the pointer or the dragged thumb, above the seek bar (style.css [data-at])
  const hint = (range, share) => {
    const length = P.state().length, holder = range.closest(".playbar-seek, .stage-seek") || range.parentElement;  // (not the waveform's track)
    if (!length || share === null) return delete holder.dataset.at;
    const box = range.getBoundingClientRect(), at = Math.min(Math.max(share, 0), 1);
    holder.dataset.at = mmss(at * length);
    holder.style.setProperty("--at", `${box.left - holder.getBoundingClientRect().left + at * box.width}px`);
  };
  document.addEventListener("pointermove", (e) => {
    const range = e.target.closest?.('input[data-player="seek"]');
    if (range && !seeking) { const box = range.getBoundingClientRect(); hint(range, (e.clientX - box.left) / box.width); }
  });
  for (const name of ["pointerup", "pointercancel"]) {  // (let go where it began: no change comes, and the bars follow the song again)
    document.addEventListener(name, () => setTimeout(() => { if (seeking) { hint(seeking, null); seeking = false; paint("time"); } }));
  }
  document.addEventListener("pointerout", (e) => { if (e.target.matches?.('input[data-player="seek"]') && !seeking) hint(e.target, null); });
  // keys while nothing is typed (listed in _player.html #shortcuts): ?, Space, ← →, Shift with an arrow, M, V and Q. On
  // the stage also ↑ ↓, F, N, P, T, L and Y
  document.addEventListener("keydown", (e) => {
    if (!e.key || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;  // (no key: a field the browser fills in)
    const staged = !!stage?.open, typing = e.target.matches?.("input:not([type=range]), textarea, select, [contenteditable]");
    const dialog = !!document.querySelector("dialog[open]:not(.stage)");  // (a dialog over the page or the stage keeps its keys)
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (key === "?" && !typing && !dialog) { e.preventDefault(); return document.getElementById("shortcuts")?.showModal(); }
    if (!P.state().song) return;
    const busy = !staged && e.target.matches?.("button, a, summary, input, label");
    if (key === " " && !typing && !busy && !dialog) {
      e.preventDefault();
      const other = staged ? null : [...others].find((a) => !a.paused);  // (a download in Review that plays stops first)
      return other ? other.pause() : P.toggle();
    }
    if (key === "v" && !typing && !e.repeat && !dialog) return P.stage();
    if (typing || dialog) return;
    const s = P.state(), slider = e.target.matches?.("input, [role=slider], [role=tab], [role=option], [role=menuitem]");  // (a control that takes the arrows)
    if ((key === "ArrowLeft" || key === "ArrowRight") && !slider) {
      e.preventDefault();
      if (e.shiftKey) return key === "ArrowLeft" ? P.back() : P.forth();
      return P.seek(s.time + (key === "ArrowLeft" ? -10 : 10));
    }
    if ((key === "ArrowUp" || key === "ArrowDown") && !slider && (staged || e.shiftKey)) {  // (on a page they scroll)
      e.preventDefault();
      P.volume((s.muted ? 0 : s.level) + (key === "ArrowUp" ? 0.1 : -0.1));
      if (staged) say(`Volume ${Math.round(100 * P.state().level)} %`, 1500);
      return;
    }
    if (key === "q" && !e.repeat) return staged ? open(opened() === "queue" ? "" : "queue") : openSide();
    if (key === "e" && !e.repeat && eqKeys().length && !(staged && word.endsWith("cub"))) {  // (cubes, see below)
      if (staged) open(opened() === "eq" ? "" : "eq");
      else if ([...eqKeys()].some((b) => b.offsetParent && b.matches("[popovertarget]"))) eqMenu.togglePopover();
      return;
    }
    if (key === "Escape" && !staged && sideOpen() && !beside.matches) return openSide(false);
    if (key === "m" && !e.repeat) { P.mute(); if (staged) say(P.state().muted ? "Muted" : "", 1500); return; }
    if (!staged) return;
    if (key === "f") full();
    else if (key === "n") P.forth();
    else if (key === "p") P.back();
    else if (key === "y" && s.song.key) lyrics.toggle();
    else if (key === "l" && P.visual().theme === "festival") {  // L: the festival's next place
      const places = [...visual.elements.place.options], to = places[(places.findIndex((o) => o.value === (P.visual().place || "")) + 1) % places.length];
      changed({ place: to.value });
      say(to.textContent);
    }
    else if (key === "l") {  // or the next piece in the middle, whatever the song (the fountain's: from another theme back to it)
      if (P.visual().theme) changed({ theme: "" });
      say(LOOKS[P.look()] || "");
      fill();
    }
    else if (key === "t" && visual) {  // T: the next theme
      const themes = [...visual.elements.theme], at = themes.findIndex((r) => r.value === (P.visual().theme || "")), to = themes[(at + 1) % themes.length];
      changed({ theme: to.value });
      say(to.closest("label").textContent.trim());
    }
    if (key.length !== 1) return;
    word = (word + key).slice(-5);
    if (word === "cubes") P.poke("cubes");  // (the visualizer's first piece, back as a guest)
  });
  document.addEventListener("fullscreenchange", () => {
    const on = !!document.fullscreenElement, label = on ? "Leave full screen" : "Fill the screen";
    stage?.classList.toggle("full", on);
    all('[data-player="full"]').forEach((b) => { b.setAttribute("aria-label", label); b.title = `${label} (F)`; });
  });
  // one sound at a time: another player of the page (Review's) pauses the song, and the other way round
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) {
    if (!P.owns(this)) { others.add(this); if (!P.state().paused) P.pause(); }
    return play.apply(this, args);
  };
  // the stage's controls rest while nothing moves, unless it pauses, a panel is open or a control has the pointer
  const pointing = matchMedia("(hover: hover)");  // (a phone keeps :hover on the last button tapped)
  const rest = () => {
    const on = (pointing.matches ? ".stage-ui :is(button, input, select):not(.lyric):hover, " : "") + ".stage-ui :focus-visible";
    if (!stage.open || P.state().paused || opened() || stage.querySelector(on)) return wake();
    stage.classList.add("idle");
  };
  function wake() {
    if (!stage || above) return;
    stage.classList.remove("idle");
    clearTimeout(idle);
    const t = setup();
    if (t.idle !== "show") idle = setTimeout(rest, 1000 * (Number(t.after) || 5));
  }
  let telling = 0;
  function told() {  // a new song while the controls rest: its title, for a while
    if (!stage?.open || above || !stage.classList.contains("idle") || !setup().announce) return;
    stage.classList.add("telling");
    clearTimeout(telling);
    telling = setTimeout(() => stage.classList.remove("telling"), 6000);
  }
  if (stage && !above) {
    stage.addEventListener("pointerdown", () => {  // (a press while they rest only wakes them: a tap's click comes after they are back)
      if (!stage.classList.contains("idle")) return;
      const swallow = (e) => { e.preventDefault(); e.stopPropagation(); };
      stage.addEventListener("click", swallow, { capture: true, once: true });
      setTimeout(() => stage.removeEventListener("click", swallow, { capture: true }), 800);
    }, { capture: true });
    for (const e of ["pointermove", "pointerdown", "keydown", "focusin"]) stage.addEventListener(e, wake);
    settings?.addEventListener("input", wake);
    stage.addEventListener("keydown", (e) => { if (e.key === "Escape" && opened()) { e.preventDefault(); open(""); } });  // (Esc: the panel first)
    stage.addEventListener("cancel", (e) => { if (opened()) { e.preventDefault(); open(""); } });
    stage.addEventListener("close", () => { open(""); stage.classList.remove("telling"); });
    if (!document.fullscreenEnabled || !html.requestFullscreen) stage.querySelector('[data-player="full"]').hidden = true;  // (an iPhone)
    tune();
  }
})();
