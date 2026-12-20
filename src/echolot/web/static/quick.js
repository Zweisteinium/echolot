// The search field on every page (base.html, web/discover.quick_search): as you type, the library's artists, songs
// and playlists the words name, in a list under it. It follows the ARIA combobox pattern: ↑ ↓ choose a row, Enter
// opens or plays it, Esc clears and closes. Enter with no row chosen, or the last row, opens Search with the words.
// The / key focuses it. On a phone the tab bar's Search opens it over the page. Its rows are links and songs like
// any on a page: inside the player's page frame a link opens there, and a song plays through the player
// (static/player.js, data-player-song)
(() => {
  "use strict";
  const MIN = 2;  // characters before it asks (web/discover.MIN_LENGTH)
  const WAIT_MS = 120;  // a pause in typing before it asks
  const html = document.documentElement, phone = matchMedia("(max-width: 720px)");
  const form = document.querySelector("[data-quick]");
  const input = form?.querySelector("input[role=combobox]");
  const pop = form?.querySelector(".quick-pop"), list = form?.querySelector("[role=listbox]");
  const status = form?.querySelector("[data-quick-status]");
  const typing = (el) => !!el?.closest?.("input, textarea, select, [contenteditable]") || !!el?.isContentEditable;

  // / focuses it (a page's own field in its place: Search's, Artists'), unless a field has the keys or a dialog is
  // open
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || typing(e.target)) return;
    if (document.querySelector("dialog[open]")) return;
    const field = input || document.querySelector("[data-page-field]");
    if (!field?.isConnected) return;  // (a page that holds the player's frame has given its own up)
    e.preventDefault();
    if (input && phone.matches) cover(true);
    field.focus();
    field.select();
  });
  // the tab bar's Search: the field over the page (on the Search page its own field)
  document.addEventListener("click", (e) => {
    const tab = e.target.closest?.("[data-quick-open]");
    if (!tab || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const field = input || document.querySelector(".discover-search input");
    if (!field?.isConnected) return;
    e.preventDefault();
    if (input) cover(true);
    field.focus();
  });
  if (!input) return;

  let timer = 0, shown = "", active = -1, asking = null;
  const words = () => input.value.trim().replace(/\s+/g, " ");
  const options = () => [...list.querySelectorAll("[role=option]")];
  const choose = (n, keys = true) => {  // the row the keys (or the pointer) are on, -1: none
    const all = options();
    active = n >= 0 && n < all.length ? n : -1;
    all.forEach((o, i) => o.setAttribute("aria-selected", String(i === active)));
    if (active < 0) return input.removeAttribute("aria-activedescendant");
    input.setAttribute("aria-activedescendant", all[active].id);
    if (keys) all[active].scrollIntoView({ block: "nearest" });
  };
  const open = (yes) => {
    yes = yes && !!shown && shown === words();
    pop.hidden = !yes;
    input.setAttribute("aria-expanded", String(yes));
    if (!yes) choose(-1);
  };
  function cover(yes) {  // a phone: the field over the page, or back in the tab bar
    html.classList.toggle("quick-open", yes);
    document.querySelector("[data-quick-open]")?.setAttribute("aria-expanded", String(yes));
    if (!yes) { clear(); input.blur(); }
  }
  const clear = () => {
    clearTimeout(timer);
    asking?.abort();
    input.value = "";
    shown = "";
    list.replaceChildren();
    status.textContent = "";
    open(false);
  };
  // the player's song among the rows: marked as on any page (player.js marks them from then on)
  const marked = () => {
    const s = window.EcholotPlayer?.state?.();
    for (const el of list.querySelectorAll("[data-player-song]")) {
      const now = !!s?.song && el.dataset.playerSong === s.song.key;
      el.classList.toggle("now", now);
      el.classList.toggle("playing", now && !s.paused);
    }
  };
  const ask = async () => {
    const q = words();
    if (q.length < MIN) return open(false);
    if (q === shown) return open(true);
    asking?.abort();
    asking = new AbortController();
    try {
      const r = await fetch(`/search/quick?${new URLSearchParams({ q })}`, { signal: asking.signal, headers: { Accept: "text/html" } });
      if (!r.ok || r.redirected) return;
      const text = await r.text();
      if (q !== words()) return;  // (typed on meanwhile: that one is asked)
      list.innerHTML = text;
      shown = q;
      marked();
      choose(-1);
      const count = Number(list.querySelector("[data-count]")?.dataset.count || 0);
      status.textContent = count ? `${count} in your library` : `Nothing in your library for “${q}”`;
      open(document.activeElement === input);
    } catch (e) {
      if (e.name !== "AbortError") open(false);
    }
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    if (words().length < MIN) { asking?.abort(); return open(false); }
    timer = setTimeout(ask, WAIT_MS);
  });
  let ready = false;
  input.addEventListener("focus", () => {
    if (!ready) { ready = true; fetch("/search/quick").catch(() => {}); }  // (the server makes ready what it searches)
    if (words().length >= MIN) ask();
  });
  input.addEventListener("keydown", (e) => {
    const all = options();
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (pop.hidden) return ask();
      const down = e.key === "ArrowDown";
      choose(down ? (active + 1) % all.length : active <= 0 ? all.length - 1 : active - 1);
    } else if (e.key === "Enter" && !pop.hidden && active >= 0) {
      e.preventDefault();
      pick(all[active]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (html.classList.contains("quick-open")) cover(false);
      else if (input.value || !pop.hidden) clear();
      else input.blur();
    }
  });
  // a row: a song plays (player.js takes the click), a link opens (in the page frame while music plays)
  const pick = (row) => {
    row.click();
    if (row.matches("[data-player-song]")) open(false);
  };
  pop.addEventListener("mousedown", (e) => e.preventDefault());  // (the field keeps the focus: the click comes)
  list.addEventListener("click", (e) => {
    const song = e.target.closest("[data-player-song]");
    if (song) { open(false); if (html.classList.contains("quick-open")) cover(false); }
  });
  list.addEventListener("mousemove", (e) => {
    const row = e.target.closest("[role=option]");
    if (row && row.getAttribute("aria-selected") !== "true") choose(options().indexOf(row), false);
  });
  form.addEventListener("focusout", (e) => { if (!form.contains(e.relatedTarget)) open(false); });
  form.addEventListener("click", (e) => { if (e.target.closest("[data-quick-close]")) cover(false); });
  form.addEventListener("submit", (e) => { if (!words()) e.preventDefault(); });  // (nothing typed: nothing to search)
  phone.addEventListener("change", () => { if (!phone.matches) html.classList.remove("quick-open"); });
  addEventListener("pageshow", (e) => { if (e.persisted) { html.classList.remove("quick-open"); open(false); } });
})();
