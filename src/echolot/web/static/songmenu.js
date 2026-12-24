// A song's menu (templates/_player.html, web/songmenu.py): the ⋯ beside a song (data-song-menu: its key, with
// data-title and data-artist) opens it under itself. One menu for the page, filled for the song: Play next and Add
// to queue (the player's engine, static/player.js: the window's above when this page is in the player's frame),
// Add to playlist (the user's own, or a new one), Go to artist, Like (Navidrome's star: POST /player/like) and
// About this song (the song panel). On a touch screen a swipe over a song's row queues it too. What it needs of a song is asked as the pointer or the focus reaches its ⋯.
// It follows the ARIA menu button pattern: ↑ ↓ Home End move, → opens a part, ← or Esc goes back, Tab or a click
// beside it closes it, and the focus goes back to the ⋯.
(() => {
  "use strict";
  const menu = document.getElementById("song-menu");
  if (!menu) return;
  const KEPT_MS = 30000;  // what was asked about a song answers its menu again for this long
  const known = new Map();  // song key -> { at, entry, about }: promises of its player entry and its menu facts
  const part = (name) => menu.querySelector(`[data-part="${name}"]`);
  const item = (act) => menu.querySelector(`[data-part] > [data-act="${act}"]`);
  const form = menu.querySelector("[data-new]");
  let opener = null, song = null, shown = "song", switching = false, pressed = null;
  const csrf = () => JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRF-Token"] || "";
  const say = (text, kind = "ok") => window.toast?.(text, kind);
  const answer = async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(), { said: typeof data.detail === "string" ? data.detail : "" });
    return data;
  };
  const get = (url) => fetch(url, { headers: { Accept: "application/json" } }).then(answer);
  const post = (url, fields) => fetch(url, { method: "POST", body: new URLSearchParams(fields), headers: { Accept: "application/json", "X-CSRF-Token": csrf() } }).then(answer);
  const ask = (key) => {  // its entry as the player takes it (null: no file to play) and the menu's facts (null: none)
    const hit = known.get(key);
    if (hit && Date.now() - hit.at < KEPT_MS) return hit;
    if (known.size > 200) known.clear();
    const query = new URLSearchParams({ song: key });
    const entry = get(`/player/queue?${query}`).then((q) => q.songs?.[0] || null, () => null);
    const value = { at: Date.now(), entry, about: get(`/songs/menu?${query}`).catch(() => null) };
    known.set(key, value);
    return value;
  };
  // a heart given elsewhere (the player's line, static/player.js): its song is asked again at its menu's next opening
  const hearted = (e) => known.delete(e.detail?.song);
  try {
    window.top.addEventListener("echolot:liked", hearted);
    addEventListener("pagehide", () => window.top.removeEventListener("echolot:liked", hearted));
    addEventListener("pageshow", (e) => { if (e.persisted) window.top.addEventListener("echolot:liked", hearted); });
  } catch (e) {}
  const icon = (name) => menu.querySelector(`template[data-icon="${name}"]`).content.firstElementChild.cloneNode(true);
  const entry = (tag, props, name, text) => {  // a menu item of a part's list: its icon and its words
    const el = Object.assign(document.createElement(tag), props);
    el.setAttribute("role", "menuitem");
    el.append(icon(name), Object.assign(document.createElement("span"), { textContent: text }));
    return el;
  };

  // ---- its parts: the song's, Add to playlist, Go to artist
  const items = () => [...part(shown).querySelectorAll('[role="menuitem"]')].filter((el) => !el.hidden && !el.closest("[hidden]"));
  const focus = (el) => el?.focus({ preventScroll: true });
  const show = (name, at = null) => {  // a part, the focus on `at` or its first item (a list's: the first after Back)
    shown = name;
    for (const p of menu.querySelectorAll("[data-part]")) p.hidden = p.dataset.part !== name;
    form.hidden = true;
    item("new").hidden = false;
    place();
    focus(at || items()[name === "song" ? 0 : 1] || items()[0]);
  };
  const fresh = (s) => {  // before its facts come: what the row tells
    menu.setAttribute("aria-label", s.title || "Song");
    for (const act of ["next", "queue", "like", "playlists", "artist"]) item(act).hidden = false;
    item("artists").hidden = item("album").hidden = true;
    item("like").classList.remove("on");
    item("like").querySelector("[data-label]").textContent = "Like";
    item("artist").href = `/search?${new URLSearchParams({ q: s.artist || s.title })}`;
  };
  const fill = (s) => {  // then as they come: whether it plays (and is liked), its artists, whether it goes on playlists
    s.entry.then((found) => {
      if (song !== s) return;
      for (const act of ["next", "queue", "like"]) item(act).hidden = found === null;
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
  const place = () => {  // under its ⋯ from its left edge (the right edges level near the window's), or above it near
    // the window's bottom; a phone: the window's width
    if (!opener || !menu.matches(":popover-open")) return;
    const r = opener.getBoundingClientRect(), narrow = innerWidth < 600, high = menu.offsetHeight, wide = menu.offsetWidth;
    const left = narrow ? 8 : r.left + wide <= innerWidth - 8 ? r.left : Math.max(8, r.right - wide);
    Object.assign(menu.style, { left: `${left}px`, right: narrow ? "8px" : "auto", width: narrow ? "auto" : "" });
    const below = r.bottom + 6 + high <= innerHeight - 8 || r.top - 6 - high < 8;
    menu.style.top = below ? `${Math.max(8, Math.min(r.bottom + 6, innerHeight - high - 8))}px` : "auto";
    menu.style.bottom = below ? "auto" : `${innerHeight - r.top + 6}px`;
  };
  const open = (button) => {
    const d = button.dataset;
    switching = true;
    if (menu.matches(":popover-open")) menu.hidePopover();
    switching = false;
    opener = button;
    song = { key: d.songMenu, title: d.title || "", artist: d.artist || "", ...ask(d.songMenu) };
    fresh(song);
    fill(song);
    try { menu.showPopover({ source: button }); } catch (e) { menu.showPopover(); }  // (its invoker: a click on it closes it)
    button.setAttribute("aria-expanded", "true");
    show("song");
  };
  const close = () => { if (menu.matches(":popover-open")) menu.hidePopover(); };
  menu.addEventListener("beforetoggle", (e) => {
    if (e.newState !== "closed") return;
    const back = menu.contains(document.activeElement) && !switching, button = opener;
    button?.setAttribute("aria-expanded", "false");
    if (back) setTimeout(() => focus(button));  // (Esc, Tab or a choice: the focus back on its ⋯)
  });
  // a press on the ⋯ whose menu is open closes it (the press may close it first: a browser that has no invoker)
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
  // what a song's menu needs, asked before it opens
  const early = (e) => { const b = e.target.closest?.("[data-song-menu]"); if (b) ask(b.dataset.songMenu); };
  document.addEventListener("pointerover", early, { passive: true });
  document.addEventListener("focusin", early);
  addEventListener("resize", close);

  // ---- the choices
  const queue = async (s, soon) => {
    const P = window.EcholotPlayer;
    if (!P?.playNext) return say("Reload the page to queue songs.", "error");  // (a player from before an update)
    const playing = !!P.state().song;
    if (!playing) { P.prime?.(); if (matchMedia("(min-width: 721px)").matches) P.listen?.(); }  // (within the click: the audio may start later)
    const found = await s.entry;
    if (!found) return say("No file of this song to play.", "error");
    if (soon) P.playNext([found]);
    else P.enqueue([found]);
    if (playing) say(soon ? `“${s.title}” plays next.` : `Added “${s.title}” to the queue.`);
  };
  const like = async (s) => {
    const found = await s.entry;
    if (!found) return;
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
      known.delete(s.key);  // (its playlists changed)
      say(done.said || `Added to “${name}”.`);
    } catch (err) { say(err.said || "That did not work. Try it again.", "error"); }
  };
  const making = () => {  // New playlist: its name in place of the item
    item("new").hidden = true;
    form.hidden = false;
    form.elements.name.value = "";
    place();
    form.elements.name.focus();
  };
  menu.addEventListener("click", (e) => {
    const target = e.target.closest('[role="menuitem"]'), s = song;
    if (!target || !s) return;
    const act = target.dataset.act;
    if (target.matches("a")) return setTimeout(close);  // (a link: the page frame opens it, then the menu goes)
    if (act === "back") return show("song", item(shown));
    if (act === "playlists") return playlists(s);
    if (act === "artists") return artists(s);
    if (act === "new") return making();
    close();
    if (target.dataset.add) return add(s, target.dataset.add, target.textContent.trim());
    if (act === "next" || act === "queue") return queue(s, act === "next");
    if (act === "like") return like(s);
    if (act === "about") window.htmx?.ajax("GET", `/song?key=${encodeURIComponent(s.key)}`, { target: "#song-panel-body", swap: "innerHTML" });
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

  // ---- a swipe over a song's row: to the left it plays next, to the right it goes to the end of the queue. The strip
  // the row leaves free says which, and fills once letting go does it. (style.css: a row's cells leave the browser only
  // the scrolling up and down)
  const FAR = 72, SLOP = 12, EDGE = 24;  // px: a swipe that counts, one that is meant, the screen's edges (the phone's own Back)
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
    const swallow = (c) => { c.preventDefault(); c.stopPropagation(); };  // (the swipe is no tap on the row)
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
    if (typing && e.key === "Escape") {  // (the name's field: back to New playlist)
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
    if (e.key === "Tab") { e.preventDefault(); close(); }
  });
})();
