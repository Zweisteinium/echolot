// The player (templates/_player.html, web/player.py): songs played in the browser. The library's songs play their
// files. A song from elsewhere (Search) plays its 30 s preview, or SoundCloud's own player.
//
// Echolot's pages are whole pages: a click loads the next one, and a song in the page would stop with it. So
// the first page that plays a song becomes the engine: it keeps the audio and the queue, and opens every next
// page in a frame over itself (the page frame). A framed page finds the engine in the window above it and
// draws the player's line from its state. Its buttons call the engine. A page the frame cannot show (a
// download, another site) goes the old way, and the song picks up where it was (sessionStorage).
(() => {
  "use strict";
  const SONGS = "echolot:player", AT = "echolot:player:at", VOLUME = "echolot:volume", LOOK = "echolot:look", VISUAL = "echolot:visual", FRAME = "page-frame";
  const SETUP = "echolot:stage";  // the player's settings on the stage (its panel)
  const VIZ = "echolot:visualizer";  // how the visualizer shows in the line, per device (the setup card)
  const WAIT_MS = 8000;      // a framed page that has not answered by then is opened the old way
  const AGAIN_MS = 20000;    // a song that played this recently goes on after a reload
  const NEXT_SHOWN = 40;     // songs the stage lists as up next
  const BURST_MS = 700;      // a skip this soon after the last one is one of several in a row…
  const SETTLE_MS = 350;     // …and the song they end on loads once no other came for this long
  const AHEAD_S = 10;        // seconds of the song loaded ahead of where it plays before the next song loads beside it
  const STALL_MS = 8000;     // a song that waits this long for data, and none comes, loads again where it was
  const RETRIES = 2;         // a file that fails loads again this often (after 1 s, then 2 s) before the next song plays
  const KNOCK_MS = 5000;     // with the connection gone, how often to ask whether the server answers again
  const LONG = 1000;         // a longer queue is kept as its songs' keys, those near the song whole: sessionStorage holds some 5 MB, a song takes some 170 bytes, and a reload asks the list for the rest
  const NEAR = [10, 60];     // songs before and after the song kept whole then (more than NEXT_SHOWN)
  const QUIET = "data:audio/wav;base64,UklGRnQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YVAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA==";  // (10 ms of silence: Firefox decodes no empty file)
  const SOUNDCLOUD = "https://w.soundcloud.com/player/";
  const NAMES = { deezer: "Deezer", apple: "Apple Music", soundcloud: "SoundCloud" };
  const html = document.documentElement;
  const apple = /iP(hone|ad|od)/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);  // (iOS, iPadOS)
  const webkit = apple || (/Safari\//.test(navigator.userAgent) && !/Chrom(e|ium)\//.test(navigator.userAgent));  // (Safari, and every browser on iOS)
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const read = (store, key) => { try { return JSON.parse(store.getItem(key) || "null"); } catch (e) { return null; } };
  const write = (store, key, value) => { try { value === null ? store.removeItem(key) : store.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; } };  // (false: full)
  const visuals = () => { const v = read(localStorage, VISUAL) || {}; return v.theme === "telemetry" ? { ...v, theme: "lab" } : v; };  // (Lab was called Telemetry)
  const address = (song, what) => `/player/${what}?song=${encodeURIComponent(song.key)}&v=${song.v}`;
  // Streaming quality (the stage's Player panel, per device): the bitrate a library file streams at, the address's
  // q (web/player.py streamed). Automatic: the file at home, High elsewhere, Data saver where the browser asks to
  // save data, and a step smaller for the rest of the tab's session after two stalls in a song. A copy streams as
  // Ogg while it is made and is WebM once whole: a browser without both (Safari before 18.4) plays the files
  const RATES = { auto: "", original: "", high: "160", saver: "96" }, STEPS = ["", "160", "96"], DOWN = "echolot:quality:down";
  const opus = ["ogg", "webm"].every((kind) => !!document.createElement("audio").canPlayType?.(`audio/${kind}; codecs="opus"`));
  const atHome = document.getElementById("playbar")?.dataset.home === "1";  // (the server's word, with the page)
  const chosen = () => { const q = read(localStorage, SETUP)?.quality; return q in RATES ? q : "auto"; };
  const rate = () => {
    if (!opus) return "";
    if (chosen() !== "auto") return RATES[chosen()];
    if (navigator.connection?.saveData) return "96";
    return STEPS[Math.min((atHome ? 0 : 1) + (read(sessionStorage, DOWN) | 0), 2)];
  };
  // a song's q: none for a lossy file at or near the bitrate, which plays as it is (transcode.NEAR)
  const streams = (song) => {
    const q = song.key ? rate() : "", kbps = /^(\d+) kbps$/.exec(song.quality || "");
    return q && !(kbps && Number(kbps[1]) <= 1.1 * q) ? q : "";
  };
  const copy = (song) => address(song, "audio") + (streams(song) ? `&q=${streams(song)}` : "");  // the file's address, or its copy's
  const warmth = new Map();  // a copy's address -> true once it is whole, else the request that waits for it (engine: warm)
  // where a song's sound comes from, the one place for it: the library's file (or its smaller copy), or a song
  // from elsewhere's own address (a Deezer preview's fresh one: `live`). Safari plays only a whole copy: it asks
  // for a file's first two bytes and its length first, and a copy being made has none. Until then the file plays
  const source = (song) => {
    if (!song.key) return song.live || song.src;
    const url = copy(song);
    return webkit && url.includes("&q=") && warmth.get(url) !== true ? address(song, "audio") : url;
  };
  // a song from elsewhere has no key: its own address and picture
  const id = (song) => (song.key ? song.key + song.v : song.src);
  const picture = (song) => (song.key ? address(song, "cover") : song.cover || "");

  let above = null;  // the engine of the window this page is framed in
  try { if (window.top !== window && window.top.EcholotPlayer) above = window.top.EcholotPlayer; } catch (e) {}

  // SoundCloud's player, for a song only SoundCloud has: its widget in a hidden frame, driven like the audio (the
  // same few properties, methods and events)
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
    // two decks: the song plays on one while the next one loads on the other, so a skip or a song's end starts at
    // once. Both feed the visualizer's ears (each deck its own source, made once)
    const decks = [new Audio(), new Audio()];
    for (const deck of decks) deck.crossOrigin = "anonymous";  // (a preview from elsewhere reaches the visualizer too: Deezer and Apple allow it)
    let audio = decks[0], spare = decks[1];  // the song's deck, and the next song's
    const holds = new Map(), primed = new Set();  // deck -> the song it has loaded (id), the decks a click let play
    const sc = soundcloud();
    const heard = new Set();  // each page's listener: (what, detail) => …
    let songs = [], order = [], at = -1, from = "", list = "", shuffle = false, repeat = false, media = audio;  // media: what plays the song
    let level = 1, muted = false, failed = 0, graph = null, view = null, frame = null, framed = false, waiting = 0, looked = 0, making = null;
    let asked = { play: false, time: 0 };  // (how the song was last asked for: to play or not, from where)
    // a song's troubles: a load that waits for several skips in a row to settle, the retries of a file that failed,
    // the watch on a song that waits for data, the connection lost (what plays on once it is back)
    let settle = 0, pending = false, chose = -1e9, tries = 0, retry = 0, stall = 0, starving = false, lost = null, cut = false, good = { name: "", time: 0 };
    let held = false;  // a jump in a copy being made, held until the copy is whole (far): the song waits there, as it would for data
    const feels = new Map();  // each song's saved feel (web/player.py), asked for once
    const song = () => songs[order[at]] || null;
    const single = () => apple && document.hidden;  // (iOS may not let the spare deck start while the screen is locked)
    const upcoming = () => songs[order[at + 1]] || (repeat && order.length > 1 ? songs[order[0]] : null);  // what plays after it
    const time = () => (pending || held ? asked.time : media.currentTime || 0);
    const paused = () => (pending || held ? !asked.play : media.paused);
    const feel = (s) => {
      if (!s.key) return Promise.resolve({});
      const name = id(s);
      if (feels.size > 300) feels.clear();
      if (!feels.has(name)) feels.set(name, fetch(address(s, "feel"), { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : {})).catch(() => ({})));
      return feels.get(name);
    };
    const show = () => {  // the visualizer learns what plays
      const s = song();
      view?.song(s ? { key: s.key || s.src, v: s.v || "", title: s.title, artist: s.artist, length: s.length, cover: picture(s), saved: feel(s) } : null);
    };
    const tell = (what = "state", detail = null) => {
      for (const fn of [...heard]) { try { fn(what, detail); } catch (e) { heard.delete(fn); } }  // (a page that is gone)
    };
    // the queue and where it is, for the next page the frame cannot show and a reload (resume). A long queue goes as
    // its songs' keys, those near the song and those put in the queue whole (each by its place in the songs), or
    // only those if even the keys do not fit. One that fits in no way is not kept: an older one must not come back
    let count = { name: "", told: 0, heard: 0, began: 0 };  // the song's play, as told to Navidrome (plays, below)
    const keep = (all) => {
      if (!song()) { write(sessionStorage, SONGS, null); write(sessionStorage, AT, null); return; }
      if (all) {
        const base = { from, list, order: shuffle ? order : null }, near = new Set(order.slice(Math.max(at - NEAR[0], 0), at + NEAR[1] + 1)), whole = {};
        if (songs.length > LONG) songs.forEach((s, i) => { if (near.has(i) || s.queued || !s.key) whole[i] = s; });
        const ways = songs.length <= LONG ? [{ ...base, songs }] : [{ ...base, whole, keys: songs.map((s) => s.key) }, { ...base, whole, keys: songs.map((s, i) => (i in whole ? s.key : 0)) }];
        if (!ways.some((kept) => write(sessionStorage, SONGS, kept))) write(sessionStorage, SONGS, null);
      }
      write(sessionStorage, AT, { at, time: time(), playing: !paused(), shuffle, repeat, ts: Date.now(), count });
    };
    // songs that are no more (a reload's list without them, or not kept): out of the queue. The song stays
    const prune = (gone) => {
      const moved = new Map(), left = [];
      songs.forEach((s, i) => { if (!gone(s) || i === order[at]) { moved.set(i, left.length); left.push(s); } });
      if (left.length === songs.length) return;
      const now = moved.get(order[at]);
      order = order.filter((i) => moved.has(i)).map((i) => moved.get(i));
      songs = left;
      at = Math.max(order.indexOf(now), 0);
    };
    // a long queue after a reload: the songs kept by their keys, from their list again
    const refill = (key) => {
      const mine = songs;
      fetch(`/player/queue?${new URLSearchParams({ list: key })}`, { headers: { Accept: "application/json" } })
        .then((r) => (r.ok ? r.json() : null)).catch(() => null)
        .then((found) => {
          if (songs !== mine) return;  // (another queue plays since)
          const by = new Map((found?.songs || []).map((e) => [e.key, e]));
          songs.forEach((s, i) => { if (s.stub && by.has(s.key)) songs[i] = by.get(s.key); });
          prune((s) => s.stub);
          keep(true);
          tell("queue");
        });
    };
    const loud = () => {  // (once the visualizer listens, the volume is set after it: it sees the song at full level)
      if (graph) graph.gain.gain.value = muted ? 0 : level;
      else for (const deck of decks) { deck.volume = level; deck.muted = muted; }
      sc.volume(muted ? 0 : level);
      write(localStorage, VOLUME, { level, muted });
    };
    const announce = () => {
      const s = song();
      if (!s || !("mediaSession" in navigator)) return;
      const art = picture(s);
      navigator.mediaSession.metadata = new MediaMetadata({ title: s.title, artist: s.artist, album: from, artwork: art ? [{ src: new URL(art, location.href).href }] : [] });
    };
    const position = () => {  // the system's media controls: whether it plays, and where in the song
      if (!("mediaSession" in navigator)) return;
      navigator.mediaSession.playbackState = !song() ? "none" : paused() ? "paused" : "playing";
      const length = !pending && Number.isFinite(media.duration) ? media.duration : song()?.length;  // (a copy still being made has none)
      if (!Number.isFinite(length) || !length || !navigator.mediaSession.setPositionState) return;
      try { navigator.mediaSession.setPositionState({ duration: length, position: Math.min(time(), length), playbackRate: media.playbackRate || 1 }); } catch (e) {}
    };
    const ahead = () => {  // the next song's picture and feel, ready for a quick change
      const s = upcoming();
      if (!s) return;
      if (picture(s)) new Image().src = picture(s);
      feel(s);
      warmed(s);
    };
    // a browser that lets sound start only after a click (after a reload): the next click or key on the page plays
    // the song on. Not one that is the player's own: that one does what it says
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
    const begin = () => media.play().catch((e) => { if (e?.name === "NotAllowedError") unlock(); tell(); });  // (one interrupted by the next load or a pause is no error)
    const put = (s, play, time) => {  // the song's sound on its deck, from `time`
      held = false;
      audio.preload = play ? "auto" : "metadata";
      audio.src = source(s);
      holds.set(audio, source(s));
      if (time) audio.currentTime = time;
      if (play) begin();
    };
    const again = (s) => {  // the same song once more, where it was (its deck, or SoundCloud's player)
      const time = good.name === id(s) ? good.time : asked.time;
      if (s.kind === "soundcloud") sc.load(s.src, asked.play, time);
      else put(s, asked.play, time);
    };
    const take = (s, play, time) => {  // the song from the spare deck where it is loaded already: at once
      if (holds.get(spare) !== source(s) || spare.error || single()) return put(s, play, time);
      [audio, spare] = [spare, audio];
      media = audio;
      if (Math.abs(audio.currentTime - time) > 0.3) audio.currentTime = time;
      if (play) begin();
      position();
    };
    // the next song on the spare deck, once the song plays safely: well loaded ahead (a browser loads only some 3 MB
    // ahead by itself), or to its end, so that on a slow line the next one never takes the song's bandwidth. The
    // seconds loaded are summed: the browser guesses their times from the bytes, and a file's header (its hidden
    // picture: web/stream) leaves a gap at the start
    const prepare = () => {
      const next = upcoming();
      if (!next || next.kind === "soundcloud" || media !== audio || audio.paused || pending || single() || audio.readyState < 4) return;
      const { buffered } = audio, t = audio.currentTime;
      let loaded = 0, end = 0;
      for (let i = 0; i < buffered.length; i++) { loaded += Math.max(buffered.end(i) - Math.max(buffered.start(i), t), 0); end = buffered.end(i); }
      const rests = !Number.isFinite(audio.duration) && audio.networkState === HTMLMediaElement.NETWORK_IDLE;  // (a copy streamed while made: buffered shows only what is decoded, some 2 s. Its loading rests once it is all here)
      if (loaded < AHEAD_S && !(audio.duration - end <= 1) && !rests) return;  // (a length not known yet: not loaded to its end)
      if (spare.preload !== "auto") spare.preload = "auto";  // (it goes on, after it rested while the song waited)
      if (holds.get(spare) === source(next) || !warmed(next)) return;  // (a copy being made: it loads once whole)
      spare.src = source(next);
      holds.set(spare, source(next));
    };
    const load = (play, time = 0) => {
      const s = song();
      if (!s) return;
      const by = s.kind === "soundcloud" ? sc : audio;
      asked = { play, time };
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
        // a skip right after another (several in a row): only the last one plays, once they settle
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
    // what kept a song from playing, as the server answers for its file
    const trouble = (s) => {
      if (!s.key) return Promise.resolve(s.kind === "soundcloud" ? "soundcloud" : "preview");
      return fetch(source(s), { headers: { Range: "bytes=0-1" }, cache: "no-store" }).then((r) => {
        r.body?.cancel().catch(() => {});
        if (r.status === 404) return "gone";
        if (r.status === 401 || r.status === 403) return "login";
        return r.ok ? "format" : "server";
      }, () => "offline");
    };
    const TROUBLE = {  // (what happened, and what to do when no next song plays)
      gone: [(t) => `“${t}” is no longer in the library.`, ""],
      server: [(t) => `The server could not send “${t}”.`, "Try it again later."],
      format: [(t) => `This browser cannot play the file of “${t}”.`, "Try it in another browser."],
      login: [() => "Your login has ended.", "Log in again to play on."],
      preview: [() => "This preview did not play.", "Try it again later."],
      soundcloud: [() => "SoundCloud’s player did not load.", "Try it again later."],
    };
    const OFFLINE = "The connection is gone. The song plays on once it is back.";
    // the connection is gone: the song goes on where it was once it is back (the browser says so, or the server
    // answers again)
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
    // a song that failed (its file did not load, or stopped coming): again where it was, twice, then the next song
    // with a word on why. Not through a whole list of them
    const recover = () => {
      const s = song();
      for (const timer of [retry, stall]) clearTimeout(timer);
      starving = false;
      if (!s || lost) return;
      const name = id(s);
      if (!navigator.onLine) return away(s);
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
    // songs put into the queue from a song's menu (static/songmenu.js), as a music app has it: Play next right after
    // the song, Add to queue after the others put there, both before the rest of the list. They go into the songs
    // where they play (`queued`), so they stay next when shuffle is turned on or off and after a reload. With no song
    // in the player they play at once, and a queue that has ended plays on with them
    const queuedNext = () => { let n = 0; while (songs[order[at + 1 + n]]?.queued) n += 1; return n; };
    const insert = (entries, soon) => {
      const fresh = [...(entries || [])].map((e) => ({ ...e, queued: true }));  // (copies: a framed page's may go)
      if (!fresh.length) return;
      if (!song()) return player.play(fresh, 0, "", "");
      const ended = !pending && media === audio && audio.ended, n = fresh.length, step = soon ? 0 : queuedNext();
      const where = order[at + step] + 1;  // (in the songs: after the song, or the last one put there)
      songs.splice(where, 0, ...fresh);
      order = order.map((i) => (i >= where ? i + n : i));
      order.splice(at + step + 1, 0, ...fresh.map((_, i) => where + i));
      keep(true);
      tell("queue");
      if (ended) player.forth();
      else ahead();
    };
    // the visualizer's ears: the song's mix and its two sides, each through an analyser, before the volume
    const tap = () => {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (graph || !Context) return graph;
      const ctx = new Context({ latencyHint: "playback" });
      const into = ctx.createGain(), gain = ctx.createGain(), sides = ctx.createChannelSplitter(2);
      for (const deck of decks) ctx.createMediaElementSource(deck).connect(into);  // (the spare deck is silent until it plays)
      const both = Object.assign(ctx.createGain(), { channelCount: 2, channelCountMode: "explicit" });  // (a mono song on both sides)
      const ear = (size) => Object.assign(ctx.createAnalyser(), { fftSize: size, smoothingTimeConstant: 0 });
      const all = ear(2048), left = ear(1024), right = ear(1024);
      into.connect(all);
      into.connect(both).connect(sides);
      sides.connect(left, 0);
      sides.connect(right, 1);
      into.connect(gain).connect(ctx.destination);
      // where the song is, for the visualizer: the audio's own time moves in steps of some 40 ms, too coarse for a beat.
      // Between its steps the time runs on with the wall clock
      let ahead = null;
      const clock = () => {
        const wall = performance.now() / 1000, time = audio.currentTime || 0, by = time - wall;
        if (audio.paused || audio.seeking || audio.playbackRate !== 1) ahead = null;
        else if (ahead === null || Math.abs(by - ahead) > 0.12 || by > ahead) ahead = by;  // (a step is never early, and a jump is a seek)
        else ahead -= 0.00002;
        const length = Number.isFinite(audio.duration) ? audio.duration : song()?.length || 0;  // (a copy still being made has none)
        return { time: ahead === null ? time : wall + ahead, paused: audio.paused, level, muted, length };
      };
      graph = { ctx, gain, all, left, right, clock };
      for (const deck of decks) { deck.volume = 1; deck.muted = false; }
      loud();
      ctx.addEventListener("statechange", () => { if (ctx.state !== "running" && !audio.paused) ctx.resume().catch(() => {}); });
      return graph;
    };
    const stage = () => document.getElementById("stage");
    let themeWanted = "";
    const themed = (name) => {  // a theme instead of the fountain: its module comes the first time one is chosen (static/themes.js)
      themeWanted = name || "";
      if (!view) return;
      if (!name) return view.theme("");
      // (only if it is still the one wanted when the module comes: a choice made meanwhile wins)
      import(stage().dataset.themes).then((module) => themeWanted === name && view?.theme(name, module)).catch((e) => console.error(e));
    };
    const draw = async () => {  // the visualizer comes with the stage's first opening
      const dialog = stage();
      try {
        const ears = tap();
        if (ears) ears.ctx.resume().catch(() => {});
        if (!view && ears) {  // (three modules, each by its own address: static/visualizer.js, feel.js, figures.js. Made once)
          making ??= Promise.all(["visualizer", "feel", "figures"].map((name) => import(dialog.dataset[name]))).then(([visualizer, feeling, figures]) => {
            view = visualizer.create(dialog.querySelector("canvas"), ears, { feel: feeling, figures });
            const kept = view ? view.looks().indexOf(read(localStorage, LOOK)) : -1;  // (the piece last chosen with L)
            if (kept > 0) { looked = kept; view.force(view.looks()[kept]); }
            view?.want(visuals());  // (the theme, style and colors chosen on the stage)
            themed(visuals().theme);
            show();
          });
          await making;
        }
        if (view && dialog.open) view.start();
      } catch (e) { making = null; console.error(e); }
    };

    // ---- Streaming quality: a smaller copy (web/player.py) is made whole before the next song's deck loads it, so a
    // skip lands on a file with its length. A song that streams while its copy is made has none (Infinity): the
    // player shows the song's, and a jump past what has come loads it again there once the copy is whole
    // The next song's request stops when a newer one goes (a skip: its copy is dropped unless it plays), the song's
    // own (a jump, another quality) when another song plays. The server answers 204 once the copy is whole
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
    const warmed = (s) => {  // whether the (next) song's copy is whole: else it is made ahead
      const url = copy(s);
      if (!s.key || !url.includes("&q=") || warmth.get(url) === true) return true;
      if (warmth.size > 200) for (const [key, value] of warmth) if (value === true) warmth.delete(key);
      const w = warmth.get(url) || warm(url, false);
      if (early && early !== w && !early.now) early.stop.abort();
      early = w;
      return false;
    };
    const whole = (s) => {  // the song's copy, once whole
      const url = copy(s);
      if (!s.key || !url.includes("&q=") || warmth.get(url) === true) return Promise.resolve();
      const w = warmth.get(url)?.now ? warmth.get(url) : warm(url, true);
      if (current && current !== w) current.stop.abort();
      current = w;
      return w.done;
    };
    const far = (to) => {  // (the browser could only read on to it, Firefox not even that): the song holds there until the copy is whole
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
    // Automatic's step down: a song that stalls twice (it waited for data while it played, not at its start or
    // after a jump) streams one step smaller from there on, and so does every song after it in this tab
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
      prime() {  // within a click: a browser that lets only a click start sound then lets each deck play later
        for (const deck of decks) {
          if (primed.has(deck) || !deck.paused) continue;
          primed.add(deck);
          const empty = !deck.currentSrc;
          if (empty) deck.src = QUIET;
          deck.play().catch(() => {});
          if (!empty) deck.pause();  // (one with a song: let play, and still where it was)
        }
      },
      // within a click: the visualizer's ears, for the line's panel (some browsers let sound through them only
      // when a click made them)
      listen() {
        const ears = tap();
        ears?.ctx.resume().catch(() => {});
      },
      ears: () => (media === audio ? graph : null),
      play(queue, start, title, key) {
        songs = queue; from = title || ""; list = key || ""; failed = 0;
        order = shuffle ? mix(start) : songs.map((_, i) => i);
        at = shuffle ? 0 : start;
        keep(true);
        load(true);
      },
      playNext(entries) { insert(entries, true); },  // (entries as /player/queue gives them)
      enqueue(entries) { insert(entries, false); },
      toggle() { if (song()) paused() ? player.resume() : player.pause(); },
      resume() {
        if (!song() || !paused()) return;
        asked.play = true;
        if (pending || held) return tell();
        if (lost) { const go = lost; lost = null; return go(); }
        if (media === audio && (audio.error || !audio.getAttribute("src"))) { tries = 0; return put(song(), true, time()); }  // (it failed before: again)
        begin();
      },
      pause() { asked.play = false; media.pause(); tell(); },
      requality() {  // the song again at the quality now chosen, where it is: it plays on until its copy is whole
        const s = song(), url = s?.key ? copy(s) : "";  // (Safari's source is the file until the copy is whole)
        if (url && media === audio && !pending && !held && holds.get(audio) !== url) whole(s).then(() => { if (song() === s && source(s) === url && holds.get(audio) !== url) put(s, !paused(), time()); }, () => {});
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
      jump(index) { const to = order.indexOf(index); if (to >= 0) { at = to; load(true); } },
      seek(seconds) {  // (before the file is known, its length is the song's)
        const end = !pending && Number.isFinite(media.duration) ? media.duration : song()?.length || 0;
        if (!end) return;
        const to = Math.min(Math.max(seconds, 0), Math.max(end - 0.25, 0));
        if (song()) good = { name: id(song()), time: to };  // (a song that waits for the connection goes on from there)
        if (pending) asked.time = to;
        else if (!far(to)) media.currentTime = to;
        tell("time");
      },
      volume(value) { level = Math.min(Math.max(value, 0), 1); muted = false; loud(); tell(); },
      mute() { muted = !muted; loud(); tell(); },
      shuffle() {
        shuffle = !shuffle;
        const now = order[at], next = order.slice(at + 1, at + 1 + queuedNext());  // (those put in the queue stay next)
        order = shuffle ? mix(now, next) : songs.map((_, i) => i);
        at = shuffle ? 0 : now;
        keep(true);
        tell("queue");
      },
      repeat() { repeat = !repeat; keep(false); tell(); },
      close() {
        if (stage()?.open) stage().close();
        for (const timer of [settle, retry, stall]) clearTimeout(timer);
        pending = false; held = false; lost = null; cut = false;
        sc.pause();
        for (const deck of decks) { deck.pause(); deck.removeAttribute("src"); deck.load(); }
        holds.clear();
        media = audio;
        songs = []; order = []; at = -1;
        keep(false);
        position();
        tell("song");
      },
      stage(open) {
        const dialog = stage(), show = open ?? !dialog.open;
        if (show && !dialog.open && media === audio) { dialog.showModal(); draw(); tell(); }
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
      visual(choice) {  // the picture's theme, style, colors, rotation and spiral ({theme, style, colour, own, turn, spiral}): kept, and told to the visualizer
        if (choice) write(localStorage, VISUAL, choice);
        const kept = visuals();
        if (choice && view) { view.want(kept); themed(kept.theme); }
        return { ...kept, look: view ? view.looks()[looked] || "" : read(localStorage, LOOK) || "" };
      },
      poke: (what) => view?.poke(what),
      // the song's heart in Navidrome (web/listening), on each of the queue's entries of it: true, false, or null
      // while Navidrome does not answer. `save`: kept for the next page too (a heart given or taken back)
      liked(key, value, save = false) {
        for (const s of songs) if (s.key === key) s.liked = value;
        if (save) keep(true);
        tell("heart");
      },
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

    const on = (name, fn) => { for (const m of [...decks, sc]) m.addEventListener(name, (e) => { if (m === media) fn(e); }); };  // (the one that plays)
    const quiet = () => media === audio && (audio.src === QUIET || !audio.getAttribute("src"));  // (a click's priming, or no song)
    on("ended", () => { if (!quiet()) player.forth(); });
    on("playing", () => { failed = 0; tries = 0; starving = false; cut = false; clearTimeout(stall); graph?.ctx.resume().catch(() => {}); ahead(); });
    on("error", () => {
      const s = song();
      if (!s || quiet() || fresh(s)) return;
      recover();
    });
    // a song that waits for its data, and none comes for a while (a dropped connection), loads again where it was
    const watch = () => {
      clearTimeout(stall);
      if (starving && media === audio && !lost) stall = setTimeout(recover, STALL_MS);
    };
    on("waiting", () => {  // (the next song's load rests meanwhile: the song has the line to itself)
      starving = true;
      watch();
      if (spare.networkState === HTMLMediaElement.NETWORK_LOADING) spare.preload = "metadata";
    });
    on("progress", () => { watch(); prepare(); });
    on("waiting", stalled);
    on("playing", () => { flowing = true; });
    for (const e of ["seeking", "emptied", "play"]) on(e, () => { flowing = false; });  // (a wait after these is a start)
    // a jump: the next song stops loading, so the song has the line to itself (on a slow line a jump in an Ogg file
    // asks for some five pieces of it one after another). prepare loads the next one again once the song is ahead
    on("seeking", () => {
      if (spare.networkState !== HTMLMediaElement.NETWORK_LOADING || !holds.has(spare)) return;
      spare.removeAttribute("src");
      spare.load();
      holds.delete(spare);
    });
    for (const e of ["pause", "emptied"]) on(e, () => { starving = false; clearTimeout(stall); });
    for (const e of ["play", "pause", "durationchange", "waiting", "seeked", "ratechange"]) on(e, () => { keep(false); position(); tell(); });
    let saved = 0;
    on("timeupdate", () => {
      if (song() && !media.seeking && (media !== audio || audio.readyState >= 2)) good = { name: id(song()), time: media.currentTime };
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

    // plays (web/listening): a library song that starts is told to Navidrome as playing now, and as played once
    // half of it or 4 min has been heard (seeks and pauses left out, never a song under 30 s). Navidrome counts it
    // and passes it on to Last.fm or ListenBrainz. Previews and SoundCloud's songs are not told. Its count
    // (told: 1 playing now, 2 the play too; seconds heard) goes on after a reload (keep, resume)
    (() => {
      let last = -1, wall = 0;  // the song's time and the clock's at the last step
      const token = () => { try { return JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || ""; } catch (e) { return ""; } };
      const send = (s, state) => {
        const body = new URLSearchParams({ song: s.key, state, list, since: String(Math.round((Date.now() - count.began) / 1000)) });
        fetch("/player/played", { method: "POST", body, headers: { "X-CSRF-Token": token() }, keepalive: true }).catch(() => {});
      };
      heard.add((what) => { if (what === "song") { count = { name: song() ? id(song()) : "", told: 0, heard: 0, began: 0 }; last = -1; } });  // (another song, or the same again)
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

    // a heart given or taken back elsewhere (a song's menu, static/songmenu.js; the line of a page): every entry of
    // the song in the queue has it, and the line and the stage show it
    addEventListener("echolot:liked", (e) => { if (e.detail?.song) player.liked(e.detail.song, !!e.detail.liked, true); });

    const volume = read(localStorage, VOLUME);
    if (volume) { level = Math.min(Math.max(Number(volume.level) || 0, 0), 1); muted = !!volume.muted; }
    loud();
    const resume = () => {  // what played before this page: there again, and on if it just played (and its play's count)
      const kept = read(sessionStorage, SONGS), was = read(sessionStorage, AT);
      const stub = (key) => ({ key, title: "", artist: "", length: 0, quality: "", v: "", stub: true });  // (refill brings it)
      const all = kept?.songs || kept?.keys?.map((key, i) => kept.whole?.[i] || stub(key));
      if (!all?.length || !was) return;
      songs = all; from = kept.from || ""; list = kept.list || ""; shuffle = !!was.shuffle; repeat = !!was.repeat;
      order = shuffle && kept.order?.length === songs.length ? kept.order : songs.map((_, i) => i);
      at = Math.min(Math.max(was.at | 0, 0), order.length - 1);
      prune((s) => s.stub && (!s.key || !list));  // (not kept, or no list to ask)
      load(!!was.playing && Date.now() - was.ts < AGAIN_MS, was.time || 0);
      if (song() && was.count?.name === id(song())) count = { ...count, ...was.count };
      if (songs.some((s) => s.stub)) refill(list);
    };
    resume();
    addEventListener("pagehide", () => keep(false));
    addEventListener("pageshow", (e) => { if (e.persisted && !framed) resume(); });

    // the page frame: while a song is the player's, a link or a form of this page opens in it
    const openFrame = (href, form = null) => {
      if (!frame) {
        frame = Object.assign(document.createElement("iframe"), { id: FRAME, name: FRAME, title: "Echolot", className: "loading" });
        document.body.append(frame);
        html.classList.add("framing");
      }
      if (href) frame.src = href;
      clearTimeout(waiting);  // (a click while its first page loads: the frame takes that one instead)
      const since = Date.now();
      waiting = setTimeout(function wait() {
        let arrived = false;  // (a page of Echolot's that has come and is drawn: it may take longer, the song plays on)
        try { const doc = frame.contentDocument; arrived = !!doc && doc.URL !== "about:blank"; } catch (e) {}  // (another site's: none)
        if (arrived && Date.now() - since < 4 * WAIT_MS) { waiting = setTimeout(wait, 1000); return; }
        frame.remove();
        frame = null;
        html.classList.remove("framing");
        form?.removeAttribute("target");  // (its next submit goes the old way, not to a frame that is gone)
        if (href) location.href = href;
      }, WAIT_MS);
    };
    // (on the window: the page's own handlers on the document come first, as the search tab's that opens the field)
    addEventListener("click", (e) => {
      const a = e.target.closest?.("a[href]");
      if (!a || !song() || framed || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const to = new URL(a.href, location.href);
      const here = to.pathname === location.pathname && to.search === location.search && to.hash;
      if (a.target || a.hasAttribute("download") || to.origin !== location.origin || here) return;
      e.preventDefault();
      openFrame(to.href);
    });
    addEventListener("submit", (e) => {
      const form = e.target;
      if (!song() || framed || e.defaultPrevented || (form.target && form.target !== FRAME) || form.getAttribute("method")?.toLowerCase() === "dialog") return;
      const to = new URL(form.action, location.href);
      if (to.origin !== location.origin || to.pathname === "/logout") return;
      openFrame("", form);
      form.target = FRAME;  // (its answer lands in the frame)
    });
    // Back or Forward to an entry of this window (the page before the frame, or the frame's first): the frame shows
    // it, and the song plays on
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

  // ---- this page's line, its stage and its lists' rows: drawn from the engine's state, their buttons call it
  const all = (selector) => document.querySelectorAll(selector);
  const show = (name, fn) => all(`[data-show="${name}"]`).forEach(fn);
  const stage = document.getElementById("stage");
  const wide = matchMedia("(min-width: 721px)");  // (not a phone: the line's panel may hear the song)
  const others = new Set();  // the page's other players (Review's): one sound at a time
  const LOOKS = { "": "Song’s own look", gyro: "Gyroscope", dancers: "Dancers", chains: "Chains", mandala: "Mandala", deep: "Deep sea", cubes: "Cubes", bloom: "Flower", orbit: "Orbits", speaker: "Speaker" };
  let drawn = null, wasPaused = true, seeking = false, idle = 0, note = "", noted = 0, word = "";

  // the player's song wherever the page lists it: its ▶ and its row (style.css .row-play, .discover-play)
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
  // the stage's panels, one at a time: the picture, the player's settings, the queue
  const PANELS = ["visual", "settings", "queue"];
  const panel = (name) => stage?.querySelector(`[data-show="${name}"]`);
  const opened = () => PANELS.find((name) => panel(name)?.hidden === false) || "";
  const pick = (radios, value) => { const all = [...radios]; (all.find((r) => r.value === value) || all[0]).checked = true; };  // (else the first)
  // the picture's settings: the theme, the look, the style, the colors (one to three of their own)
  const visual = panel("visual");
  const colours = () => [...(visual?.querySelectorAll('input[name="own"]') || [])];
  const shades = () => {  // (the row of their own colors: shown for Your own, with a button to add one and one to take one away)
    const shown = colours().filter((el) => !el.hidden).length;
    visual.querySelector(".stage-colors").hidden = visual.elements.colour.value !== "own";
    visual.querySelectorAll('[data-for="fountain"]').forEach((row) => { row.hidden = !!visual.elements.theme.value; });  // (the looks and the rotation are the fountain's)
    visual.querySelector('[data-for="spiral"]').hidden = !["", "pulse"].includes(visual.elements.theme.value);  // (the fountain's rings, Pulse's whirls)
    for (const [name, none] of [["turn", "Still"], ["spiral", "Off"]]) {  // (the sliders: filled to their value, which is shown beside)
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
    pick(visual.elements.style, v.style || "");
    pick(visual.elements.colour, v.colour || "cover");
    visual.elements.turn.value = v.turn ?? 1;
    visual.elements.spiral.value = v.spiral ?? 1;
    colours().forEach((el, i) => { if (own?.[i]) el.value = own[i]; el.hidden = i >= (own ? own.length : 2); });
    shades();
  };
  const choose = () => {
    P.visual({ theme: visual.elements.theme.value, style: visual.elements.style.value, colour: visual.elements.colour.value, own: colours().filter((el) => !el.hidden).map((el) => el.value), turn: Number(visual.elements.turn.value), spiral: Number(visual.elements.spiral.value) });
    shades();
  };
  const changed = (change) => { const { look, ...kept } = P.visual(); P.visual({ ...kept, ...change }); fill(); };  // (a key's change, as the form's)
  visual?.addEventListener("submit", (e) => e.preventDefault());
  visual?.addEventListener("input", (e) => {
    if (e.target.name === "look") P.look(e.target.value);
    else choose();
  });
  // the player's settings: what rests while nothing moves, after how long, a new song's title, the genre's line
  const settings = panel("settings");
  const setup = () => ({ idle: "hide", after: 5, announce: true, details: true, bar: "plain", quality: "auto", ...(read(localStorage, SETUP) || {}) });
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
    settings.querySelector('[data-for="fading"]').hidden = t.idle === "show";
    quality();
  };
  // Streaming quality: its choice, and a line on what Automatic plays (or that this browser plays only the files)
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
  settings?.addEventListener("input", () => {
    const f = settings.elements;
    const was = rate();
    write(localStorage, SETUP, { idle: f.idle.value || "hide", after: Number(f.after.value) || 5, announce: f.announce.checked, details: f.details.checked, bar: f.bar.value || "plain", quality: opus ? f.quality.value : chosen() });
    tune();
    if (rate() !== was) P.requality?.();  // (an engine from before a deploy has none)
  });
  // the waveform behind the stage's seek bar (Progress: Waveform): bars as loud as each stretch of the song, the
  // part played in the accent, a faint reflection below. A song without one (from elsewhere, or a file ffmpeg
  // cannot read) keeps the plain bar
  const track = stage?.querySelector(".seek-wave"), waves = new Map();
  const levelsOf = (s) => {  // a song's waveform, asked for once
    const name = id(s);
    if (waves.size > 100) waves.clear();
    if (!waves.has(name)) waves.set(name, fetch(address(s, "wave"), { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : [])).catch(() => []));
    return waves.get(name);
  };
  function waveform() {
    const s = P.state().song, wanted = !!track && !above && setup().bar === "wave" && !!s?.key;
    if (!wanted) { stage?.classList.remove("waved"); return; }
    const name = id(s);
    levelsOf(s).then((levels) => {
      const now = P.state().song;
      if (!now || id(now) !== name || setup().bar !== "wave") return;  // (a song or a choice since)
      const ok = Array.isArray(levels) && levels.length > 0;
      stage.classList.toggle("waved", ok);
      const css = getComputedStyle(html), from = css.getPropertyValue("--accent").trim() || "#6aa6f5", to = css.getPropertyValue("--accent-2").trim() || "#3fc2c9";
      const ink = (g, W) => { const line = g.createLinearGradient(0, 0, W, 0); line.addColorStop(0, from); line.addColorStop(1, to); return line; };
      if (ok) paintWave(track, name, levels, { played: ink, rest: "rgba(255, 255, 255, 0.3)", restAlpha: 1 });
    });
  }
  // a waveform's bars in a seek bar's two canvases (the part played shows through the second's clip): `look` has the
  // played part's ink (a colour, or one made for the width), the rest's colour and how strong it is
  const paintWave = (where, name, levels, look) => {
    const [base, played] = where.querySelectorAll("canvas"), box = where.getBoundingClientRect(), px = window.devicePixelRatio || 1;
    const W = Math.round(box.width * px), H = Math.round(box.height * px), drawn = `${name} ${W}x${H}`;
    if (!W || !H || where.dataset.drawn === drawn) return;
    where.dataset.drawn = drawn;
    const bar = 3 * px, gap = 2 * px, n = Math.max(Math.floor((W + gap) / (bar + gap)), 1), floor = Math.round(0.7 * H);
    for (const canvas of [base, played]) {
      canvas.width = W;
      canvas.height = H;
      const g = canvas.getContext("2d"), strong = canvas === base ? look.restAlpha : 1;
      g.fillStyle = canvas === base ? look.rest : typeof look.played === "function" ? look.played(g, W) : look.played;
      for (let i = 0; i < n; i++) {
        const from = Math.floor((i * levels.length) / n), to = Math.max(from + 1, Math.floor(((i + 1) * levels.length) / n));
        let most = 0;
        for (let j = from; j < to; j++) most = Math.max(most, levels[j] || 0);
        const h = Math.max(px, (most / 100) * (floor - px)), x = i * (bar + gap);
        g.globalAlpha = strong;
        g.fillRect(x, floor - h, bar, h);
        g.globalAlpha = 0.3 * strong;
        g.fillRect(x, floor + px, bar, 0.45 * h);
      }
    }
  };
  if (track && !above && "ResizeObserver" in window) new ResizeObserver(() => waveform()).observe(track);
  // the queue: the song that plays, then what plays next, each with its cover and length
  const queue = panel("queue");
  const span = (s) => (s >= 36000 ? `${Math.round(s / 3600)} h` : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min` : `${Math.max(1, Math.round(s / 60))} min`);
  const make = (tag, className = "", text = "") => Object.assign(document.createElement(tag), { className, textContent: text });
  const upNext = (top = false) => {
    if (!queue || queue.hidden) return;
    const s = P.state();
    if (!s.song) return;
    const left = P.left(), next = P.next(NEXT_SHOWN), more = left - next.length, seconds = P.next(left).reduce((sum, song) => sum + (song.length || 0), 0);
    const row = (song, here) => {
      const li = make("li", here ? "here" : ""), item = make(here ? "div" : "button", "stage-song"), cover = make("span", "stage-song-cover", "♫");
      const img = Object.assign(document.createElement("img"), { alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => img.remove());
      if (picture(song)) { img.src = picture(song); cover.append(img); }
      if (here) cover.append(Object.assign(make("span", "bars"), { innerHTML: "<i></i><i></i><i></i>" }));
      else { item.type = "button"; item.dataset.jump = song.index; item.title = "Play"; }
      const names = make("span", "stage-song-names");
      names.append(make("span", "stage-song-title", song.title), make("span", "stage-song-artist", song.artist));
      item.append(cover, names, make("span", "num stage-song-length", song.length ? mmss(song.length) : ""));
      li.append(item);
      return li;
    };
    const list = (songs, here) => { const ol = make("ol"); ol.append(...songs.map((song) => row(song, here))); return ol; };
    const body = queue.querySelector('[data-show="queue-list"]'), parts = [make("p", "stage-queue-label", "Now playing"), list([s.song], true)];
    const other = next.findIndex((song) => !song.queued), mine = other < 0 ? next.length : other;  // (put in the queue from a song's menu: first)
    if (mine) parts.push(make("p", "stage-queue-label", "Next in queue"), list(next.slice(0, mine), false));
    if (next.length > mine) parts.push(make("p", "stage-queue-label", `${mine ? "Then" : "Next"}${s.shuffle ? ", shuffled" : ""}`), list(next.slice(mine), false));
    if (!next.length) parts.push(make("p", "stage-queue-empty", s.repeat && s.count > 1 ? "After this song the list starts over." : "Nothing plays after this song. Add songs with the ⋯ beside them, or play a playlist."));
    if (more > 0) parts.push(make("p", "stage-queue-more", `and ${more.toLocaleString("en")} more`));
    body.replaceChildren(...parts);
    if (top) body.scrollTop = 0;
    const count = left ? `${left.toLocaleString("en")} ${left === 1 ? "song" : "songs"}${seconds ? ` · ${span(seconds)}` : ""}` : "";
    queue.querySelector('[data-show="queue-count"]').textContent = count;
  };
  const open = (name) => {  // a panel ("": none), the others closed. Focus in a closing one goes back to its button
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
  };
  // the song's heart in the line and on the stage (web/listening): the user's in Navidrome. A click shows the change
  // at once, and takes it back if Navidrome does not take it. A song the queue brought without one is asked for once
  const heart = (() => {
    const AWAY = "Navidrome does not answer, so hearts are off for now.";
    const AGAIN = 60000;  // ms after which a heart Navidrome did not answer for is asked for again
    const asked = new Map(), going = new Set(), given = new Map();  // song key -> when asked for; hearts on their way; key -> when last given or taken back
    const token = () => { try { return JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || ""; } catch (e) { return ""; } };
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
      fetch("/player/like", { method: "POST", body, headers: { "X-CSRF-Token": token(), Accept: "application/json" } })
        .then((r) => r.json().catch(() => ({})).then((said) => {
          if (!r.ok) throw Object.assign(said, { status: r.status });
          P.liked(key, !!said.liked, true);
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
    if (!song) { drawn = null; return rows(s); }
    if (what !== "time") {
      if (drawn !== id(song)) {
        drawn = id(song);
        const art = picture(song), elsewhere = !song.key;
        show("title", (el) => { el.textContent = song.title; });
        show("artist", (el) => { el.textContent = song.artist; });
        show("cover", (el) => { el.hidden = true; if (art) el.src = art; else el.removeAttribute("src"); });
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
        all('[data-player="stage"], [data-player="visualizer"]').forEach((b) => { b.disabled = song.kind === "soundcloud"; });  // (the visualizer cannot hear SoundCloud's player)
        const key = drawn;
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
      show("from", (el) => {  // (a word for a while, each sentence kept whole while it fits: style.css .noted)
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
      all('[data-player="repeat"]').forEach((b) => b.setAttribute("aria-pressed", String(s.repeat)));
      all('[data-player="next"]').forEach((b) => { b.disabled = !s.repeat && !P.left(); });  // (nothing after it)
      all('[data-player="volume"]').forEach((r) => { r.value = Math.round((s.muted ? 0 : s.level) * 100); r.style.setProperty("--v", `${r.value}%`); });
      rows(s);
      heart.draw(song);
      if (!s.paused && wasPaused) others.forEach((a) => a.pause());
      wasPaused = s.paused;
      visualize();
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
  let onStage = false;
  const hear = (what, detail) => {
    if (stage && !above && stage.open !== onStage && (onStage = stage.open)) wake();  // (the stage opens: its controls rest from then on)
    if (stage?.classList.contains("idle") && P.state().paused) wake();  // (it pauses: they come back)
    if (what === "song") { told(); offer(); fullOn(); }
    if (what !== "error") return paint(what);
    if (stage?.open) say(detail, 6000);
    window.toast?.(detail, "error");
  };

  // ---- the visualizer in the line, per device (the setup card, _player.html #viz-setup): Off, In the line (the seek
  // bar as the song's waveform), Panel (the line grows upward into a small stage, folded open and shut with the
  // Visualizer key) or Full screen (the stage opens with each new song). Its colors: one calm tone of the cover
  // (feel.js tone) or the theme's blue on a ground tinted by the cover. Asked on a device's first song
  const WAYS = ["off", "line", "panel", "full"], THEME_INK = [106, 169, 242], STAGE_GROUND = [4, 7, 13];
  const way = () => { const v = read(localStorage, VIZ) || {}; return { mode: WAYS.includes(v.mode) ? v.mode : "panel", colors: v.colors === "theme" ? "theme" : "cover", open: v.open !== false }; };
  const bar = document.getElementById("playbar"), panelBox = bar?.querySelector(".playbar-panel"), lineTrack = bar?.querySelector(".seek-wave"), card = document.getElementById("viz-setup");
  const rgb = (c, a = 1) => `rgb(${c.join(" ")} / ${a})`;
  const dark = matchMedia("(prefers-color-scheme: dark)"), still = matchMedia("(prefers-reduced-motion: reduce)");
  // a song's tone, worked out once from its cover, where the picture can be read (one from elsewhere may not be)
  const tones = new Map();
  let feeling = null, tinted = { name: "", tone: null };
  const toneOf = (s) => {
    const name = id(s), art = picture(s);
    if (!art || !stage?.dataset.feel) return Promise.resolve(null);
    if (tones.size > 100) tones.clear();
    if (!tones.has(name)) {
      feeling ??= import(stage.dataset.feel);
      const read255 = (t) => t && { dark: t.dark.map((v) => Math.round(255 * v)), light: t.light.map((v) => Math.round(255 * v)), ground: t.ground.map((v) => Math.round(255 * v)) };
      tones.set(name, feeling.then((m) => new Promise((done) => {
        const img = new Image();
        img.onload = () => { try { done(read255(m.tone?.(img))); } catch (e) { done(null); } };
        img.onerror = () => done(null);
        img.src = art;
      })).catch(() => null));
    }
    return tones.get(name);
  };
  const tint = (s) => {  // the song's tone: the panel and the line take it once its cover is read
    const name = id(s);
    if (tinted.name === name) return;
    tinted = { name, tone: null };
    toneOf(s).then((t) => { if (tinted.name !== name || !t) return; tinted.tone = t; visualize(); });
  };
  const inks = () => {  // the panel's lines and ground, the line's played part
    const t = tinted.tone, own = way().colors === "cover" && t;
    const accent = getComputedStyle(html).getPropertyValue("--accent").trim() || "#1f6bcf";
    return { panel: own ? t.dark : THEME_INK, ground: t?.ground || STAGE_GROUND, line: own ? rgb(dark.matches ? t.dark : t.light) : accent };
  };

  // the panel: the stage's land small and live (rows of what the song sounds like, the back ones narrower, higher and
  // fainter), a calm one until a click lets the visualizer's ears in. Drawn only while it shows and the song plays
  const drawPanel = (() => {
    const canvas = panelBox?.querySelector("canvas"), g = canvas?.getContext("2d");
    if (!g) return () => {};
    let lines = [], level = new Float32Array(0), bins = null, last = 0, pushed = 0, frame = 0;
    const draw = (time, live) => {
      const w = canvas.clientWidth, h = canvas.clientHeight, dpr = devicePixelRatio || 1;
      if (!w || !h) return;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
      const rows = h < 140 ? 6 : 9, points = Math.min(Math.max(Math.round(w / 20), 16), 64), ears = live ? P.ears?.() : null;  // (an engine from before a deploy has none)
      if (level.length !== points) { level = new Float32Array(points); lines = []; }
      if (ears) { bins ??= new Uint8Array(ears.all.frequencyBinCount); ears.all.getByteFrequencyData(bins); }
      for (let i = 0; i < points; i++) {
        const side = Math.abs((2 * i) / (points - 1) - 1), k = (25 * i) / points;  // (side: 0 in the middle, 1 at the edges: the low notes in the middle)
        const heard = ears ? bins[Math.min(bins.length - 1, Math.round(2 + 160 * side ** 1.7))] / 255 : 0.22 + 0.12 * Math.sin(time / 900 + k * 0.9) * Math.sin(time / 1400 + k * 0.4);
        level[i] += (heard * (0.3 + 0.7 * side) - level[i]) * 0.4;  // (calm in the middle, as on the stage)
      }
      const soft = level.map((v, i) => 0.25 * (level[i - 1] ?? v) + 0.5 * v + 0.25 * (level[i + 1] ?? v));  // (a calmer line than the bins')
      if (!lines.length || time - pushed > 110) { lines.unshift(soft); lines.length = Math.min(lines.length, rows); pushed = time; }
      const { panel: ink, ground } = inks();
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.globalCompositeOperation = "source-over";
      g.globalAlpha = 1;
      g.fillStyle = rgb(ground);
      g.fillRect(0, 0, w, h);
      const glow = g.createRadialGradient(w / 2, h * 0.85, 0, w / 2, h * 0.85, w * 0.5);
      glow.addColorStop(0, rgb(ink, 0.16));
      glow.addColorStop(1, rgb(ink, 0));
      g.fillStyle = glow;
      g.fillRect(0, 0, w, h);
      g.strokeStyle = rgb(ink);
      g.lineJoin = "round";
      g.globalCompositeOperation = "lighter";
      for (let r = lines.length - 1; r >= 0; r--) {
        const far = r / rows, span = w * (1.04 - 0.55 * far), left = (w - span) / 2, base = h * (0.88 - 0.62 * far), lift = h * 0.42 * (1 - 0.55 * far);
        const at = (i) => [left + (span * i) / (points - 1), base - lines[r][i] * lift * Math.sin(Math.PI * (0.04 + (0.92 * i) / (points - 1)))];  // (the ends lie flat)
        g.beginPath();
        g.moveTo(...at(0));
        for (let i = 1; i < points - 1; i++) { const [x, y] = at(i), [nx, ny] = at(i + 1); g.quadraticCurveTo(x, y, (x + nx) / 2, (y + ny) / 2); }  // (through the middles: no corners)
        g.lineTo(...at(points - 1));
        g.globalAlpha = 0.12 * (1 - far);
        g.lineWidth = 3;
        g.stroke();
        g.globalAlpha = 0.95 * (1 - 0.82 * far);
        g.lineWidth = 1.1;
        g.stroke();
      }
    };
    const going = () => {
      const s = P.state();
      return !!s.song && !s.paused && !s.staged && !document.hidden && !panelBox.hidden && canvas.isConnected && !still.matches;
    };
    const tick = (time) => {
      frame = 0;
      if (!going()) return;
      if (time - last > 32) { last = time; draw(time, true); }  // (some 30 pictures a second)
      frame = requestAnimationFrame(tick);
    };
    const kick = () => {
      if (frame || panelBox.hidden || !canvas.isConnected) return;
      if (going()) frame = requestAnimationFrame(tick);
      else if (P.state().song) draw(performance.now(), false);  // (paused, out of sight or still: one picture)
    };
    document.addEventListener("visibilitychange", kick);
    if ("ResizeObserver" in window) new ResizeObserver(() => { if (!frame) kick(); }).observe(canvas);
    return kick;
  })();

  // In the line: the seek bar shows the song's waveform, the part played in the tone. A song without one keeps the
  // plain bar
  function lineWave() {
    const s = P.state().song, wanted = !!lineTrack && way().mode === "line" && !!s?.key;
    if (!wanted) { bar?.classList.remove("waved"); return; }
    const name = id(s);
    levelsOf(s).then((levels) => {
      const now = P.state().song;
      if (!now || id(now) !== name || way().mode !== "line") return;  // (a song or a choice since)
      const ok = Array.isArray(levels) && levels.length > 0;
      bar.classList.toggle("waved", ok);
      const ink = inks().line, rest = getComputedStyle(html).getPropertyValue("--muted").trim() || "#5b6473";
      if (ok) paintWave(lineTrack, `${name} ${ink}`, levels, { played: ink, rest, restAlpha: 0.4 });
    });
  }
  if (lineTrack && "ResizeObserver" in window) new ResizeObserver(() => lineWave()).observe(lineTrack);

  let seen = "", settle = 0;  // the song last drawn for: a new one's cover and waveform are read once skips settle
  function visualize() {  // the line as the choice has it, for the song that plays
    if (!bar?.isConnected) return;  // (a page in the frame draws it now)
    const v = way(), s = P.state().song, can = !!s && s.kind !== "soundcloud", open = v.mode === "panel" && v.open && can;
    if (s && id(s) !== seen) { seen = id(s); clearTimeout(settle); settle = setTimeout(() => { settle = 0; visualize(); }, SETTLE_MS); }
    html.classList.toggle("panelled", open);
    panelBox.hidden = !open;
    bar.dataset.viz = v.mode;
    all('[data-player="visualizer"]').forEach((b) => {
      if (v.mode === "panel") b.setAttribute("aria-expanded", String(v.open));
      else b.removeAttribute("aria-expanded");
      b.title = v.mode !== "panel" ? "Open the visualizer (V)" : v.open ? "Hide the visualizer" : "Show the visualizer";
    });
    if (!settle) { if (s && (open || v.mode === "line")) tint(s); lineWave(); }
    else if (v.mode !== "line") bar.classList.remove("waved");
    drawPanel();
  }
  dark.addEventListener("change", () => { visualize(); waveform(); });
  addEventListener("storage", (e) => { if (e.key === VIZ) visualize(); });  // (chosen in another page: the stage's, or the frame's)

  // the card: the choice kept, else Panel in the cover's colors. Done keeps what it shows, Esc what was kept (or
  // Panel, if nothing was: the card asks once)
  let back = null, offered = false;
  const ask = () => {
    if (!card || card.open) return;
    const v = way(), f = card.querySelector("form");
    pick(f.elements.mode, v.mode);
    pick(f.elements.colors, v.colors);
    back = document.activeElement;
    card.returnValue = "";
    card.showModal();
    [...f.elements.mode].find((r) => r.checked)?.focus();
  };
  card?.addEventListener("close", () => {
    const f = card.querySelector("form"), v = way(), done = card.returnValue === "done", mode = f.elements.mode.value || v.mode;
    if (done) write(localStorage, VIZ, { mode, colors: f.elements.colors.value || v.colors, open: mode === "panel" || v.open });
    else if (!read(localStorage, VIZ)) write(localStorage, VIZ, v);
    if (back?.isConnected) back.focus();
    back = null;
    visualize();
    if (done && mode === "full" && P.state().song) P.stage(true);
  });
  // a device's first song: the card asks how the visualizer shows (in the page whose line is seen)
  const offer = () => {
    const s = P.state().song;
    if (!s || offered || !bar?.isConnected || read(localStorage, VIZ) || s.kind === "soundcloud") return;
    offered = true;
    ask();
  };
  // Full screen: the stage opens with each new song that plays, once a click has been on the page (the engine's
  // window does it, for every page)
  let staged = "";
  const fullOn = () => {
    const s = P.state();
    if (above || !s.song || s.paused || s.song.kind === "soundcloud" || way().mode !== "full" || staged === id(s.song) || navigator.userActivation?.hasBeenActive === false) return;
    staged = id(s.song);
    P.stage(true);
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

  let asking = 0;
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
      const r = await fetch(`/player/queue?${new URLSearchParams({ list, song: key })}`, { headers: { Accept: "application/json" } });
      const found = await r.json().catch(() => ({}));
      if (mine !== asking) return;
      if (!r.ok || !found.songs?.length) throw Object.assign(new Error(), { said: typeof found.detail === "string" ? found.detail : "" });
      P.play(found.songs, found.start, found.title, list);
    } catch (e) { window.toast?.(e.said || "That did not play. Try it again.", "error"); }  // (not the browser's words for a failed request)
  };
  const full = () => {  // the whole page fills the screen: a dialog itself cannot, and the stage lies over the page
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (stage?.open) html.requestFullscreen?.({ navigationUI: "hide" }).catch(() => {});
  };
  const listen = () => { if (wide.matches) P.listen?.(); };  // (within the click: the line's panel hears the song from then on)
  document.addEventListener("click", (e) => {
    const go = e.target.closest?.("[data-player-list], [data-player-song], [data-player-src]");
    if (go) { e.preventDefault(); listen(); return start(go); }
    const jump = e.target.closest?.("[data-jump]");
    if (jump) return P.jump(Number(jump.dataset.jump));
    if (stage?.open && opened() && !e.target.closest?.(".stage-panel, button, input, select, a, label")) return open("");  // (a click beside a panel closes it, not one on a control)
    const button = e.target.closest?.("[data-player]"), act = button?.dataset.player;
    if (!act && stage?.open && e.target.matches?.(".stage-ui, .stage-canvas")) return P.poke("tap");  // (a tap on the picture)
    if (!act || button.matches("input")) return;
    const song = P.state().song;
    if (["toggle", "prev", "next"].includes(act)) { P.prime(); listen(); }  // (within the click: both decks may play from then on)
    if (act === "visualizer") listen();
    if (act === "toggle") P.toggle();
    else if (act === "prev") P.back();
    else if (act === "next") P.forth();
    else if (act === "mute") P.mute();
    else if (act === "shuffle") P.shuffle();
    else if (act === "repeat") P.repeat();
    else if (act === "close") P.close();
    else if (act === "like") heart.toggle();
    else if (act === "about" && song && !song.key) { if (song.page) window.open(song.page, "_blank", "noopener"); }  // (a song from elsewhere: its page)
    else if (act === "stage" || (act === "about" && !wide.matches)) P.stage();  // (a phone: the names open the stage)
    else if (act === "about" && song) window.htmx?.ajax("GET", `/song?key=${encodeURIComponent(song.key)}`, { target: "#song-panel-body", swap: "innerHTML" });
    else if (act === "full") full();
    else if (act === "visualizer") { const v = way(); if (v.mode === "panel") { write(localStorage, VIZ, { ...v, open: !v.open }); visualize(); } else P.stage(); }
    else if (act === "fold") { write(localStorage, VIZ, { ...way(), open: false }); visualize(); }
    else if (act === "setup") ask();
    else if (PANELS.includes(act)) open(opened() === act ? "" : act);
    else if (act === "colour-add") { colours().find((el) => el.hidden)?.removeAttribute("hidden"); choose(); }
    else if (act === "colour-drop") { const shown = colours().filter((el) => !el.hidden); if (shown.length > 1) shown.at(-1).hidden = true; choose(); }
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
  // the time under the pointer, or under the thumb while it is dragged, above the seek bar (style.css [data-at])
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
  // keys, on any page while nothing is typed: Space plays or pauses, ← → go 10 s back or on, Shift+← → the previous
  // or next song, M mutes, V opens the stage. On the stage also ↑ ↓ (volume), F, N, P, T and L, and Esc closes a
  // panel before the stage
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || !P.state().song || card?.open) return;  // (the setup card keeps its keys, over the stage too)
    const staged = !!stage?.open, typing = e.target.matches?.("input:not([type=range]), textarea, select, [contenteditable]");
    const dialog = !staged && !!document.querySelector("dialog[open]:not(.stage)");  // (a dialog over the page keeps its keys)
    const busy = e.target.matches?.("button, a, summary, input, label") || dialog;
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (key === " " && !typing && (staged || !busy)) {
      e.preventDefault();
      const other = staged ? null : [...others].find((a) => !a.paused);  // (a download in Review that plays stops first)
      return other ? other.pause() : P.toggle();
    }
    if (key === "v" && !typing && !e.repeat && (staged || !document.querySelector("dialog[open]"))) return P.stage();
    if (typing || dialog) return;
    const s = P.state(), slider = e.target.matches?.("input, [role=slider], [role=tab], [role=option], [role=menuitem]");  // (a control that takes the arrows)
    if ((key === "ArrowLeft" || key === "ArrowRight") && !slider) {
      e.preventDefault();
      if (e.shiftKey) return key === "ArrowLeft" ? P.back() : P.forth();
      return P.seek(s.time + (key === "ArrowLeft" ? -10 : 10));
    }
    if (key === "m" && !e.repeat) { P.mute(); if (staged) say(P.state().muted ? "Muted" : "", 1500); return; }
    if (!staged) return;
    if ((key === "ArrowUp" || key === "ArrowDown") && !slider) {
      e.preventDefault();
      P.volume((s.muted ? 0 : s.level) + (key === "ArrowUp" ? 0.1 : -0.1));
      say(`Volume ${Math.round(100 * P.state().level)} %`, 1500);
    }
    else if (key === "f") full();
    else if (key === "n") P.forth();
    else if (key === "p") P.back();
    else if (key === "l") {  // L: the next piece in the middle, whatever the song (the fountain's: from a theme back to it)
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
  // the stage's button for the full screen says what it does next
  document.addEventListener("fullscreenchange", () => {
    const on = !!document.fullscreenElement, label = on ? "Leave full screen" : "Fill the screen";
    stage?.classList.toggle("full", on);
    all('[data-player="full"]').forEach((b) => { b.setAttribute("aria-label", label); b.title = `${label} (F)`; });
  });
  // another player of the page starts (a download in Review): the song pauses, and the other way round
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (...args) {
    if (!P.owns(this)) { others.add(this); if (!P.state().paused) P.pause(); }
    return play.apply(this, args);
  };
  // the stage's controls rest while nothing moves (the settings say which, after how long), and come back with the
  // pointer or a key. Not while it pauses, a panel is open, or the pointer or the keys are on a control
  const pointing = matchMedia("(hover: hover)");  // (a phone keeps :hover on the last button tapped)
  const rest = () => {
    const on = (pointing.matches ? ".stage-ui :is(button, input, select):hover, " : "") + ".stage-ui :focus-visible";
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
