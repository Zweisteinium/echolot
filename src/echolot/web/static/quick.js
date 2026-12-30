// The search over every page: it grows out of the button that opened it into an ARIA combobox of the library's
// artists, songs and playlists. Its rows are ordinary links and player songs, so the page frame and the player handle
// them.
(() => {
  "use strict";
  const MIN = 2;  // characters before it asks (web/discover.MIN_LENGTH)
  const WAIT_MS = 80;
  const GROW_MS = 260, SHRINK_MS = 180;
  const html = document.documentElement, phone = matchMedia("(max-width: 720px)"), still = matchMedia("(prefers-reduced-motion: reduce)");
  const form = document.querySelector("[data-quick]");
  const input = form?.querySelector("input[role=combobox]");
  const box = form?.querySelector(".quick-box"), pop = form?.querySelector(".quick-pop"), list = form?.querySelector("[role=listbox]");
  const status = form?.querySelector("[data-quick-status]");
  const typing = (el) => !!el?.closest?.("input, textarea, select, [contenteditable]") || !!el?.isContentEditable;

  // / opens it (on the Search page its own field), unless a field has the keys or a dialog is open
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || typing(e.target) || !window.shortcut(e)) return;
    if (document.querySelector("dialog[open]")) return;
    const field = input || document.querySelector("[data-page-field]");
    if (!field?.isConnected) return;  // (a page that holds the player's frame has given its own up)
    e.preventDefault();
    if (input) return cover(true);
    field.focus();
    field.select();
  });
  // the floating bar's and the tab bar's Search
  document.addEventListener("click", (e) => {
    const tab = e.target.closest?.("[data-quick-open]");
    if (!tab || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const field = input || document.querySelector("[data-page-field]");
    if (!field?.isConnected) return;
    e.preventDefault();
    document.documentElement.classList.remove("nav-open");
    if (input) return cover(true, tab);
    field.focus();
  });
  if (!input) return;
  const scrolled = () => html.classList.toggle("scrolled", scrollY > 24);  // (the bar shrinks to its icon)
  addEventListener("scroll", scrolled, { passive: true });
  requestAnimationFrame(scrolled);  // (at once it would lay out the page while it loads)

  let timer = 0, shown = "", active = -1, asking = null;
  const words = () => input.value.trim().replace(/\s+/g, " ");
  const options = () => [...list.querySelectorAll("[role=option]")];
  const choose = (n, keys = true) => {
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
  // from the button's place to its own and back
  let back = null, moving = null;
  const buttons = () => [...document.querySelectorAll("[data-quick-open]")];
  const seen = (el) => !!el?.isConnected && el.getBoundingClientRect().width > 0;
  const grow = (button, yes) => {
    moving?.cancel();
    if (still.matches) return null;
    const to = box.getBoundingClientRect(), from = !phone.matches && seen(button) ? button.getBoundingClientRect() : null;
    const small = from
      ? { transform: `translate(${from.left - to.left}px, ${from.top - to.top}px)`, width: `${from.width}px`, height: `${from.height}px` }
      : { transform: "translateY(-0.75rem)", opacity: 0 };
    const full = from ? { transform: "none", width: `${to.width}px`, height: `${to.height}px` } : { transform: "none", opacity: 1 };
    moving = box.animate(yes ? [small, full] : [full, { ...small, opacity: 0 }],
      { duration: yes ? GROW_MS : SHRINK_MS, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)", fill: yes ? "none" : "forwards" });
    return moving;
  };
  const opened = () => html.classList.contains("quick-open");
  function cover(yes, button = null) {
    if (yes === opened()) return yes && input.focus();
    for (const b of buttons()) b.setAttribute("aria-expanded", String(yes));
    if (yes) {
      back = document.activeElement;
      form.hidden = false;
      html.classList.add("quick-open");
      grow(button || buttons().find(seen), true);
      return input.focus();
    }
    html.classList.remove("quick-open");
    const gone = () => { if (!opened()) { form.hidden = true; moving?.cancel(); clear(); } };
    const shrinking = grow(buttons().find(seen), false);
    if (shrinking) shrinking.onfinish = gone; else gone();
    if (form.contains(document.activeElement)) {
      input.blur();
      if (back?.isConnected && back !== document.body) back.focus({ preventScroll: true });
    }
  }
  const away = () => { html.classList.remove("quick-open"); form.hidden = true; clear(); };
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
      if (q !== words()) return;  // (typed on meanwhile)
      list.innerHTML = text;
      shown = q;
      marked();
      choose(-1);
      const count = Number(list.querySelector("[data-count]")?.dataset.count || 0);
      status.textContent = count ? `${count} in your library` : `Nothing in your library for “${q}”`;
      open(opened());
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
    if (!ready) { ready = true; fetch("/search/quick").catch(() => {}); }  // (lets the server prepare its search)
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
      all[active].click();
    } else if (e.key === "Escape") {
      e.preventDefault();
      cover(false);
    }
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); cover(false); } });
  form.addEventListener("mousedown", (e) => { if (e.target !== input) e.preventDefault(); });  // (the field keeps the focus: the click comes)
  list.addEventListener("click", (e) => {
    const song = e.target.closest("[data-player-song]");
    if (song || e.target.closest("a")) cover(false);
  });
  list.addEventListener("mousemove", (e) => {
    const row = e.target.closest("[role=option]");
    if (row && row.getAttribute("aria-selected") !== "true") choose(options().indexOf(row), false);
  });
  // tabbed out of it, but not into a row's menu
  form.addEventListener("focusout", (e) => {
    const to = e.relatedTarget;
    if (opened() && to && !form.contains(to) && !to.closest(".pop-menu, dialog")) { back = null; cover(false); }
  });
  form.addEventListener("click", (e) => { if (e.target.closest("[data-quick-close]")) cover(false); });
  form.addEventListener("submit", (e) => { if (!words()) e.preventDefault(); });  // (nothing typed: nothing to search)
  addEventListener("pageshow", (e) => { if (e.persisted) away(); });
})();
