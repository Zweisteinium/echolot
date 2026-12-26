// The menu behind a song's ⋯ (ARIA menu button pattern), one per page and filled per song. A right click opens it at
// the pointer, letter keys do the same for the song pointed at, and on touch screens a swipe over a row queues it.
(() => {
  "use strict";
  const menu = document.getElementById("song-menu");
  if (!menu) return;
  menu.tabIndex = -1;
  const KEPT_MS = 30000;  // what was asked about a song answers its menu again for this long
  const known = new Map();
  const part = (name) => menu.querySelector(`[data-part="${name}"]`);
  const item = (act) => menu.querySelector(`[data-part] > [data-act="${act}"]`);
  const form = menu.querySelector("[data-new]");
  let opener = null, song = null, shown = "song", switching = false, pressed = null, point = null, card = null;
  const stage = document.getElementById("stage"), staged = () => !!stage?.open;
  const playing = (key) => { const now = window.EcholotPlayer?.state().song?.key; return key ? now === key : now; };
  const csrf = () => JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || "";
  const say = (text, kind = "ok") => {  // (a toast would be behind the stage)
    if (staged()) dispatchEvent(new CustomEvent("echolot:say", { detail: text }));
    else window.toast?.(text, kind);
  };
  const answer = async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(), { said: typeof data.detail === "string" ? data.detail : "" });
    return data;
  };
  const get = (url) => fetch(url, { headers: { Accept: "application/json" } }).then(answer);
  const post = (url, fields) => fetch(url, { method: "POST", body: new URLSearchParams(fields), headers: { Accept: "application/json", "X-CSRF-Token": csrf() } }).then(answer);
  const ask = (key) => {  // (null entry: no file to play)
    const hit = known.get(key);
    if (hit && Date.now() - hit.at < KEPT_MS) return hit;
    if (known.size > 200) known.clear();
    const query = new URLSearchParams({ song: key });
    const entry = get(`/player/queue?${query}`).then((q) => q.songs?.[0] || null, () => null);
    const value = { at: Date.now(), entry, about: get(`/songs/menu?${query}`).catch(() => null) };
    known.set(key, value);
    return value;
  };
  // a heart given elsewhere: ask again at the next opening
  const hearted = (e) => known.delete(e.detail?.song);
  try {
    window.top.addEventListener("echolot:liked", hearted);
    addEventListener("pagehide", () => window.top.removeEventListener("echolot:liked", hearted));
    addEventListener("pageshow", (e) => { if (e.persisted) window.top.addEventListener("echolot:liked", hearted); });
  } catch (e) {}
  const icon = (name) => menu.querySelector(`template[data-icon="${name}"]`).content.firstElementChild.cloneNode(true);
  const entry = (tag, props, name, text) => {
    const el = Object.assign(document.createElement(tag), props);
    el.setAttribute("role", "menuitem");
    el.append(icon(name), Object.assign(document.createElement("span"), { textContent: text }));
    return el;
  };

  const items = () => [...part(shown).querySelectorAll('[role="menuitem"]')].filter((el) => !el.hidden && !el.closest("[hidden]"));
  const focus = (el) => el?.focus({ preventScroll: true });
  const show = (name, at = null) => {
    shown = name;
    for (const p of menu.querySelectorAll("[data-part]")) p.hidden = p.dataset.part !== name;
    form.hidden = true;
    item("new").hidden = false;
    place();
    const first = name === "song" || name === "list";
    if (first && point && !at) return focus(menu);  // (opened by the pointer: no ring round its first entry)
    focus(at || items()[first ? 0 : 1] || items()[0]);
  };
  const fresh = (s) => {
    menu.setAttribute("aria-label", s.title || "Song");
    s.playing = playing(s.key);  // (it plays already: nothing to queue)
    const hearts = opener.matches(".playbar-menu, .stage-menu") ? opener.closest("#playbar, #stage").querySelectorAll(".player-heart") : [];
    s.hearted = [...hearts].some((b) => b.offsetWidth);  // (the line's own heart does it)
    for (const act of ["next", "queue"]) item(act).hidden = s.playing;
    menu.querySelector('[data-after="queue"]').hidden = s.playing;
    item("like").hidden = s.hearted;
    for (const act of ["playlists", "artist"]) item(act).hidden = false;
    item("artists").hidden = item("album").hidden = true;
    item("like").classList.remove("on");
    item("like").querySelector("[data-label]").textContent = "Like";
    item("artist").href = `/search?${new URLSearchParams({ q: s.artist || s.title })}`;
  };
  const fill = (s) => {
    s.entry.then((found) => {
      if (song !== s) return;
      if (found === null) for (const act of ["next", "queue", "like"]) item(act).hidden = true;
      menu.querySelector('[data-after="queue"]').hidden = found === null || s.playing;
      item("like").classList.toggle("on", !!found?.liked);
      item("like").querySelector("[data-label]").textContent = found?.liked ? "Unlike" : "Like";
      place();
    });
    s.about.then((about) => {
      if (song !== s) return;
      const artists = about?.artists || [];
      item("playlists").hidden = !about?.playlists;
      item("artist").hidden = artists.length > 1;
      item("album").hidden = !about?.album;
      if (about?.album) item("album").href = about.album;
      item("artists").hidden = artists.length < 2;
      if (artists.length === 1) item("artist").href = artists[0].href;
      place();
    });
  };

  // ---- opening and closing
  const box = () => {
    if (point) return new DOMRect(point.x, point.y - 4, 0, 8);
    const r = opener.getBoundingClientRect(), bar = !r.width && document.getElementById("playbar");
    return bar ? bar.getBoundingClientRect() : r;  // (a narrow line hides its ⋯)
  };
  const place = () => {  // under the ⋯ or at the pointer, or above near the bottom. A phone: the window's width
    if (!opener || !menu.matches(":popover-open")) return;
    const r = box(), narrow = innerWidth < 600, high = menu.offsetHeight, wide = menu.offsetWidth;
    const left = narrow ? 8 : r.left + wide <= innerWidth - 8 ? r.left : Math.max(8, r.right - wide);
    Object.assign(menu.style, { left: `${left}px`, right: narrow ? "8px" : "auto", width: narrow ? "auto" : "" });
    const below = r.bottom + 6 + high <= innerHeight - 8 || r.top - 6 - high < 8;
    menu.style.top = below ? `${Math.max(8, Math.min(r.bottom + 6, innerHeight - high - 8))}px` : "auto";
    menu.style.bottom = below ? "auto" : `${innerHeight - r.top + 6}px`;
  };
  const open = (from, at = null, name = "song") => {
    switching = true;
    if (menu.matches(":popover-open")) menu.hidePopover();
    switching = false;
    opener = from;
    point = at;
    // what is outside the open stage takes no clicks
    const home = staged() ? stage.querySelector(".stage-ui") : document.body;
    if (menu.parentElement !== home) home.append(menu);
    if (name === "list") {
      const key = from.dataset.playerList;
      song = null;
      card = from;
      menu.setAttribute("aria-label", from.getAttribute("aria-label")?.replace(/^Play /, "") || "Songs");
      part("list").querySelector("[data-shuffle]").dataset.shuffle = key;
      for (const b of part("list").querySelectorAll("[data-queue-list]")) b.dataset.queueList = key;
    } else {
      song = named(from);
      fresh(song);
      fill(song);
    }
    try { menu.showPopover({ source: from }); } catch (e) { menu.showPopover(); }
    if (from.hasAttribute("aria-expanded")) from.setAttribute("aria-expanded", "true");
    show(name);
  };
  const named = (el) => {
    const d = el.dataset, key = d.songMenu || d.menuSong;
    return { key, title: d.title || "", artist: d.artist || "", ...ask(key) };
  };
  const close = () => { if (menu.matches(":popover-open")) menu.hidePopover(); };
  menu.addEventListener("beforetoggle", (e) => {
    if (e.newState !== "closed") return;
    const back = menu.contains(document.activeElement) && !switching, button = opener;
    if (button?.hasAttribute("aria-expanded")) button.setAttribute("aria-expanded", "false");
    if (back && !point) setTimeout(() => focus(button));
  });
  // (a browser without invokers may close the menu before this press)
  document.addEventListener("pointerdown", () => { pressed = menu.matches(":popover-open") ? opener : null; }, true);
  document.addEventListener("click", (e) => {
    const button = e.target.closest?.("[data-song-menu]");
    if (!button) return;
    e.preventDefault();
    const again = button === opener && (pressed === button || menu.matches(":popover-open"));
    pressed = null;
    if (again) return close();
    open(button);
  });

  // ---- right click, the Menu key and a long press on Android. Shift keeps the browser's own menu
  const SONG = "[data-song-menu], [data-menu-song]";
  const about = (el) => {  // what carries the song of the row, tile, line or stage around an element
    const line = el?.closest?.("#playbar, #stage")?.querySelector(".playbar-menu, .stage-menu");
    const found = el?.closest?.(SONG) || el?.closest?.("tr, li, .tile")?.querySelector(SONG) || line;
    return found?.dataset.songMenu || found?.dataset.menuSong ? found : null;
  };
  let held = 0;
  addEventListener("pointerdown", (e) => { held = e.pointerType === "mouse" ? e.buttons : 0; }, true);
  for (const name of ["pointerup", "pointercancel"]) addEventListener(name, () => { held = 0; }, true);
  document.addEventListener("contextmenu", (e) => {
    if (e.shiftKey || e.defaultPrevented || menu.contains(e.target)) return menu.contains(e.target) && e.preventDefault();
    if (e.target.closest?.("input, textarea, select, dialog:not(.stage), .stage-visual, .stage-eq, .stage-settings, a[target=_blank]")) return;
    const picked = getSelection();
    if (picked && !picked.isCollapsed && picked.containsNode(e.target, true)) return;
    const from = about(e.target), whole = !from && e.target.closest?.(".lib-card, .mix")?.querySelector("[data-player-list]");
    if (!from && !whole) return;
    e.preventDefault();
    const at = e.button === 2 || e.pointerType === "touch" ? { x: e.clientX, y: e.clientY } : null;  // (else the Menu key)
    const go = () => setTimeout(() => open(from || whole, at, from ? "song" : "list"));
    // some systems ask while the button is down: its release would close the menu again
    if (held) addEventListener("pointerup", go, { once: true });
    else go();
  });

  // ---- letter keys, listed in _player.html #shortcuts: for the song in focus or under the pointer, else the one playing
  let moved = false;  // the pointer, since the last Tab or arrow: a clicked ⋯ keeps the focus while it points elsewhere
  document.addEventListener("pointermove", () => { moved = true; }, { passive: true });
  addEventListener("keydown", (e) => { if (e.key === "Tab" || e.key?.startsWith("Arrow")) moved = false; }, true);
  const pointed = () => {
    const at = !moved && document.activeElement?.matches(":focus-visible") ? about(document.activeElement) : null;
    return at || about([...document.querySelectorAll(":hover")].at(-1));
  };
  document.addEventListener("keydown", (e) => {
    const key = e.key?.toLowerCase();
    if (!["n", "a", "p", "h", "i"].includes(key) || e.repeat || e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || !window.shortcut(e)) return;
    if (e.target.matches?.("input:not([type=range]), textarea, select, [contenteditable]")) return;
    if (document.querySelector("dialog[open]:not(.stage)") || menu.matches(":popover-open")) return;
    const line = document.querySelector(staged() ? ".stage-menu" : ".playbar-menu");
    const from = pointed() || (line?.dataset.songMenu ? line : null);
    if (!from) return;
    e.preventDefault();
    if (key === "p") {
      open(from);
      return playlists(song);
    }
    const s = named(from);
    if (key === "i") return details(s);
    if (key === "h") return like(s);
    if (playing(s.key)) return say(`“${s.title}” is playing.`);
    queue(s, key === "n");
  });

  // what a song's menu needs, asked before it opens
  const early = (e) => { const b = e.target.closest?.("[data-song-menu]"); if (b) ask(b.dataset.songMenu); };
  document.addEventListener("pointerover", early, { passive: true });
  document.addEventListener("focusin", early);
  addEventListener("resize", close);

  const queue = async (s, soon) => {
    const P = window.EcholotPlayer;
    if (!P?.playNext) return say("Reload the page to queue songs.", "error");  // (a player from before an update)
    const on = !!P.state().song;
    if (!on) { P.prime?.(); if (matchMedia("(min-width: 721px)").matches) P.listen?.(); }  // (within the click, so audio may start later)
    const found = await s.entry;
    if (!found) return say("No file of this song to play.", "error");
    if (soon) P.playNext([found]);
    else P.enqueue([found]);
    if (on) say(soon ? `“${s.title}” plays next.` : `Added “${s.title}” to the queue.`);
  };
  const like = async (s) => {
    const found = await s.entry;
    if (!found) return say("No file of this song to like.", "error");
    try {
      const done = await post("/player/like", { song: found.key, on: found.liked ? "0" : "1" });
      found.liked = !!done.liked;
      say(found.liked ? `Liked “${s.title}”.` : done.still ? `Unliked here. Still liked on ${done.still}.` : `Unliked “${s.title}”.`);
      // the player's line shows its song's heart: it hears of the change
      try { window.top.dispatchEvent(new CustomEvent("echolot:liked", { detail: { song: found.key, liked: found.liked } })); } catch (e) {}
    } catch (err) { say(err.said || "That did not work. Try it again.", "error"); }
  };
  const playlists = async (s) => {
    const list = menu.querySelector("[data-list]");
    list.replaceChildren();
    show("playlists");
    const about = await s.about;
    if (song !== s || shown !== "playlists") return;
    list.replaceChildren(...(about?.playlists || []).map((p) => {
      const b = entry("button", { type: "button", className: p.has ? "has" : "", title: p.title }, p.has ? "check" : "playlist", p.title);
      b.dataset.add = p.key;
      if (p.has) b.append(Object.assign(document.createElement("span"), { className: "sr-only", textContent: ", has this song" }));
      return b;
    }));
    place();
  };
  const artists = async (s) => {
    const about = await s.about;
    if (song !== s) return;
    menu.querySelector("[data-artists]").replaceChildren(...(about?.artists || []).map((a) => entry("a", { href: a.href }, "artist", a.name)));
    show("artists");
  };
  const add = async (s, key, name) => {
    try {
      const done = await post("/playlists/add", { list: key, song: s.key });
      known.delete(s.key);
      say(done.said || `Added to “${name}”.`);
    } catch (err) { say(err.said || "That did not work. Try it again.", "error"); }
  };
  const making = () => {
    item("new").hidden = true;
    form.hidden = false;
    form.elements.name.value = "";
    place();
    form.elements.name.focus();
  };
  const details = (s) => window.htmx?.ajax("GET", `/song?key=${encodeURIComponent(s.key)}`, { target: "#song-panel-body", swap: "innerHTML" });
  menu.addEventListener("click", (e) => {
    const target = e.target.closest('[role="menuitem"]'), s = song;
    if (!target) return;
    const act = target.dataset.act;
    if (shown === "list") {  // (player.js hears Shuffle and the queue's two)
      close();
      return act === "play" ? card.click() : undefined;
    }
    if (!s) return;
    if (target.matches("a")) return setTimeout(close);  // (a link: the page frame opens it, then the menu goes)
    if (act === "back") return show("song", item(shown));
    if (act === "playlists") return playlists(s);
    if (act === "artists") return artists(s);
    if (act === "new") return making();
    close();
    if (target.dataset.add) return add(s, target.dataset.add, target.textContent.trim());
    if (act === "next" || act === "queue") return queue(s, act === "next");
    if (act === "like") return like(s);
    if (act === "about") details(s);
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const s = song, name = form.elements.name.value.trim();
    if (!name || !s) return;
    close();
    try {
      const done = await post("/playlists/new", { name, song: s.key });
      known.delete(s.key);
      say(done.said);
    } catch (err) { say(err.said || "That did not work. Try it again.", "error"); }
  });

  // ---- swipe over a row: left plays next, right queues (style.css leaves the browser only the vertical scroll)
  const FAR = 72, SLOP = 12, EDGE = 24;  // px. The edges are left to the phone's own Back gesture
  const strip = Object.assign(document.createElement("div"), { className: "swipe-strip", ariaHidden: "true" });
  let swipe = null;
  const settle = (row) => {
    strip.remove();
    if (!row) return;
    const done = () => { row.style.transform = row.style.transition = ""; document.documentElement.classList.remove("swiping"); };
    row.style.transition = "transform 0.18s ease-out";
    row.style.transform = "translateX(0)";
    setTimeout(() => { if (swipe?.row !== row) done(); }, 200);
  };
  const drag = (dx) => {
    const { row, box } = swipe, by = Math.abs(dx), soon = dx < 0, armed = by >= FAR;
    const wide = Math.min(by, FAR) + Math.max(by - FAR, 0) * 0.25;  // (past the point it follows more slowly)
    if (soon !== swipe.soon) {
      swipe.soon = soon;
      strip.replaceChildren(item(soon ? "next" : "queue").querySelector("svg").cloneNode(true), Object.assign(document.createElement("span"), { textContent: soon ? "Next" : "Queue" }));
    }
    if (armed && !swipe.armed && navigator.userActivation?.hasBeenActive) navigator.vibrate?.(10);
    swipe.armed = armed;
    row.style.transition = "none";
    row.style.transform = `translateX(${soon ? -wide : wide}px)`;
    Object.assign(strip.style, { top: `${box.top}px`, height: `${box.height}px`, width: `${wide}px`, left: `${soon ? box.right - wide : box.left}px` });
    strip.classList.toggle("armed", armed);
    if (!strip.isConnected) document.body.append(strip);
  };
  document.addEventListener("pointerdown", (e) => {
    if (swipe) { if (swipe.on) settle(swipe.row); swipe = null; return; }  // (a second finger: no swipe)
    if (e.pointerType !== "touch" || e.clientX < EDGE || e.clientX > innerWidth - EDGE) return;
    const row = e.target.closest?.("tr, li"), button = row?.querySelector("[data-song-menu]");
    if (button && !e.target.closest(".drag-handle, input, select")) swipe = { id: e.pointerId, row, button, x: e.clientX, y: e.clientY, on: false };
  });
  document.addEventListener("pointermove", (e) => {
    if (e.pointerId !== swipe?.id) return;
    const dx = e.clientX - swipe.x, dy = e.clientY - swipe.y;
    if (!swipe.on) {
      if (Math.abs(dy) > SLOP && Math.abs(dy) >= Math.abs(dx)) { swipe = null; return; }
      if (Math.abs(dx) < SLOP) return;
      swipe.on = true;
      swipe.x += Math.sign(dx) * SLOP;  // (the row starts from where it lies)
      swipe.box = swipe.row.getBoundingClientRect();
      document.documentElement.classList.add("swiping");
      ask(swipe.button.dataset.songMenu);
      return drag(Math.sign(dx));
    }
    drag(dx || 1);
  });
  const lift = (e, let_go) => {
    if (e.pointerId !== swipe?.id) return;
    const { on, row, button, armed, soon } = swipe;
    swipe = null;
    if (!on) return;
    const swallow = (c) => { c.preventDefault(); c.stopPropagation(); };
    addEventListener("click", swallow, { capture: true, once: true });
    setTimeout(() => removeEventListener("click", swallow, { capture: true }), 60);
    settle(row);
    const d = button.dataset;
    if (let_go && armed) queue({ title: d.title || "", ...ask(d.songMenu) }, soon);
  };
  document.addEventListener("pointerup", (e) => lift(e, true));
  document.addEventListener("pointercancel", (e) => lift(e, false));

  menu.addEventListener("keydown", (e) => {
    const typing = e.target.matches("input");
    if (typing && e.key === "Escape") {
      e.preventDefault();
      form.hidden = true;
      item("new").hidden = false;
      place();
      return focus(item("new"));
    }
    if (typing) return;
    const all = items(), at = all.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at < 0 ? -1 : at - 1, Home: 0, End: -1 }[e.key];
    if (to !== undefined) { e.preventDefault(); return focus(all[(to + all.length) % all.length]); }
    if (e.key === "ArrowRight" && document.activeElement?.getAttribute("aria-haspopup")) { e.preventDefault(); return document.activeElement.click(); }
    if ((e.key === "ArrowLeft" || e.key === "Escape") && shown !== "song") { e.preventDefault(); return show("song", item(shown)); }
    if (e.key === "Tab") { e.preventDefault(); return close(); }
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || !window.shortcut(e)) return;
    const named = all.find((el) => el.getAttribute("aria-keyshortcuts")?.toLowerCase() === e.key.toLowerCase());
    if (named) { e.preventDefault(); named.click(); }
  });
})();
