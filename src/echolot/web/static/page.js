// The script of every page (base.html), before the player's: toasts, dialogs, menus, hints, the review player and
// what else a page's markup asks for by a data- attribute.
// a cover from elsewhere that does not load (its site down, or blocked by the browser): SoundCloud's once more in
// its small size, then the icon under it shows (style.css .discover-cover). Each failed address is kept: a morph
// swap that brings the picture back gets the small one, or no picture, at once
const coverTried = new Map();
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img instanceof HTMLImageElement && img.dataset.fallback && img.getAttribute("src") !== img.dataset.fallback) {
    img.src = img.dataset.fallback;  // (an artist's chosen picture gone at its platform: Deezer's)
    return;
  }
  if (!(img instanceof HTMLImageElement) || !img.closest(".discover-cover")) return;
  const src = img.getAttribute("src") || "", small = src.replace(/-t\d+x\d+\./, "-large.");
  if (!coverTried.has(src)) coverTried.set(src, small !== src && !coverTried.has(small) ? small : "");
  const next = coverTried.get(src);
  if (next) img.src = next; else img.remove();
}, true);
// toasts (_toasts.html): each slides in, and out after TOAST_MS (an error stays longer); pointing at it or
// focusing it holds it, × closes it. The address loses ?ok= and ?error=, so a reload does not show it again
const TOAST_MS = { ok: 5000, error: 9000 };
const TOAST_ICON = { ok: "M9 16.17 4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z",
  error: "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z" };
const showToast = (el) => {
  const kind = el.classList.contains("error") ? "error" : "ok";
  const text = document.createElement("span");
  text.className = "toast-text";
  text.append(...el.childNodes);
  el.innerHTML = `<svg class="toast-icon" width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="${TOAST_ICON[kind]}"/></svg>`;
  el.append(text);
  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-close";
  close.setAttribute("aria-label", "Close the message");
  close.textContent = "×";
  const time = document.createElement("span");
  time.className = "toast-time";
  time.style.animationDuration = `${TOAST_MS[kind]}ms`;
  el.append(close, time);
  let left = TOAST_MS[kind], since = 0, timer = 0;
  const hide = () => {
    clearTimeout(timer);
    el.classList.replace("in", "out");
    setTimeout(() => el.remove(), 400);
  };
  const run = () => { since = Date.now(); timer = setTimeout(hide, left); el.classList.remove("held"); };
  const hold = () => { clearTimeout(timer); left -= Date.now() - since; el.classList.add("held"); };
  el.addEventListener("mouseenter", hold);
  el.addEventListener("mouseleave", run);
  el.addEventListener("focusin", hold);
  el.addEventListener("focusout", run);
  close.addEventListener("click", hide);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("in")));
  run();
};
window.toast = (message, kind = "ok") => {  // (the same message again replaces the one shown)
  for (const old of document.querySelectorAll(".toast")) if (old.querySelector(".toast-text")?.textContent === message) old.remove();
  const el = document.createElement("div");
  el.className = `toast ${kind === "error" ? "error" : "ok"}`;
  el.setAttribute("role", kind === "error" ? "alert" : "status");
  el.textContent = message;
  document.querySelector("[data-toasts]").append(el);
  showToast(el);
};
document.querySelectorAll("[data-toast]").forEach(showToast);
{
  const url = new URL(location.href);
  if (["ok", "error", "url"].some((k) => url.searchParams.has(k))) {  // (a message once, the typed link in its field)
    for (const k of ["ok", "error", "url"]) url.searchParams.delete(k);
    history.replaceState(history.state, "", url);
  }
}
// a back link (data-back) to the page this one was opened from goes back in the history: that page comes back
// as it was left, scrolled and filtered
document.addEventListener("click", (e) => {
  const link = e.target.closest("a[data-back]");
  if (!link || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  if (window.top === window && window.EcholotPlayer?.state().song) return;  // (this window holds the song: the link opens in the frame)
  if (document.referrer === link.href && history.length > 1) { e.preventDefault(); history.back(); }
});
// a choice just made (data-fresh: Synced) shows its other side (Stop syncing) only once the pointer left it
document.addEventListener("mouseout", (e) => {
  const fresh = e.target.closest?.("[data-fresh]");
  if (fresh && !fresh.contains(e.relatedTarget)) fresh.removeAttribute("data-fresh");
});
// a failed htmx request no dialog of its own handles (the upload dialog, the graphs do): say why
document.addEventListener("htmx:responseError", (e) => {
  if (e.detail.elt.closest("#upload, [data-graphs]") || e.detail.target?.closest?.("[data-graphs]")) return;
  let why = `That did not work (${e.detail.xhr.status}).`;
  try { const detail = JSON.parse(e.detail.xhr.responseText).detail; if (typeof detail === "string") why = detail; } catch {}
  toast(why, "error");
});
// info buttons (data-info="id") toggle a text; open ones stay open across morph swaps (the jobs poll)
const openInfo = new Set();
const showInfo = (id, open) => {
  const text = document.getElementById(id);
  if (!text) return;
  text.hidden = !open;
  document.querySelector(`[data-info="${id}"]`)?.setAttribute("aria-expanded", String(open));
};
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-info]");
  if (!b) return;
  const open = !openInfo.has(b.dataset.info);
  open ? openInfo.add(b.dataset.info) : openInfo.delete(b.dataset.info);
  showInfo(b.dataset.info, open);
});
document.addEventListener("htmx:load", () => openInfo.forEach((id) => showInfo(id, true)));
// hints (.tip with a title): a tap, a click or Enter shows the text in a bubble under it (touch screens and
// keyboards have no hover); a tap elsewhere, Escape or scrolling closes it
let bubble = null;
const hideTip = () => { bubble?.owner.removeAttribute("aria-describedby"); bubble?.remove(); bubble = null; };
const showTip = (el) => {
  const text = el.getAttribute("title");
  if (!text) return;
  const again = bubble?.owner === el;
  hideTip();
  if (again) return;
  bubble = Object.assign(document.createElement("div"), { className: "tip-bubble", textContent: text, owner: el });
  bubble.setAttribute("role", "tooltip");
  bubble.id = "tip-bubble";
  el.setAttribute("aria-describedby", bubble.id);
  document.body.append(bubble);
  const r = el.getBoundingClientRect(), w = bubble.offsetWidth;
  bubble.style.left = `${Math.max(8, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 8)) + scrollX}px`;
  bubble.style.top = `${r.bottom + 6 + scrollY}px`;
};
document.addEventListener("click", (ev) => {
  const tip = ev.target.closest(".tip");
  if (tip && !ev.target.closest("a, button, input, select")) { ev.preventDefault(); showTip(tip); }
  else if (!ev.target.closest(".tip-bubble")) hideTip();
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") hideTip();
  else if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches?.(".tip:not(a)")) { ev.preventDefault(); showTip(ev.target); }
});
addEventListener("scroll", hideTip, { passive: true });
// a value offered beside a field (data-fill: the field's id, data-value): a click puts it in, as if typed
document.addEventListener("click", (e) => {
  const offer = e.target.closest("[data-fill]"), field = offer && document.getElementById(offer.dataset.fill);
  if (!field) return;
  field.value = offer.dataset.value;
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.focus();
});
// saved secrets (_macros.html secret): Change swaps the dots for an empty field, Keep saved or Escape swaps
// back (the field then sends nothing: the saved one stays); the eye shows what was typed
const secret = (box, changing) => {
  const input = box.querySelector("input"), eye = box.querySelector("[data-secret-eye]");
  box.toggleAttribute("data-changing", changing);
  Object.assign(input, { disabled: !changing, value: "", type: "password" });
  eye.setAttribute("aria-pressed", "false");
  (changing ? input : box.querySelector("[data-secret-change]")).focus();
};
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-secret] button"), box = button?.closest("[data-secret]");
  if (!button) return;
  if (button.matches("[data-secret-change], [data-secret-keep]")) return secret(box, button.matches("[data-secret-change]"));
  const input = box.querySelector("input"), show = input.type === "password";
  input.type = show ? "text" : "password";
  button.setAttribute("aria-pressed", String(show));
  button.title = show ? "Hide what you typed" : "Show what you typed";
  button.setAttribute("aria-label", button.title);
  input.focus();
});
document.addEventListener("keydown", (e) => {
  const box = e.target.closest?.("[data-secret][data-changing]");
  if (e.key === "Escape" && box) { e.preventDefault(); secret(box, false); }
});
// the sidebar: folded to a rail by its button (remembered); on phones More opens it as a sheet
const railState = () => {
  const button = document.querySelector("[data-rail]"), folded = document.documentElement.classList.contains("rail");
  button?.setAttribute("aria-expanded", String(!folded));
  button?.setAttribute("aria-label", folded ? "Unfold the menu" : "Fold the menu");
  button?.setAttribute("title", folded ? "Unfold the menu" : "Fold the menu");
};
railState();
const sheet = (open) => {  // focus goes into the sheet, and back to More when it closes
  const more = document.querySelector("[data-sheet]");
  document.documentElement.classList.toggle("nav-open", open);
  more?.setAttribute("aria-expanded", String(open));
  (open ? document.querySelector("#sidebar a") : more)?.focus();
};
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-rail]")) {
    const rail = document.documentElement.classList.toggle("rail");
    try { localStorage.setItem("echolot:rail", rail ? "1" : "0"); } catch (err) {}
    railState();
    return;
  }
  const more = e.target.closest("[data-sheet]");
  if (more || e.target.closest("[data-sheet-close]")) sheet(!!more && !document.documentElement.classList.contains("nav-open"));
});
// menus under their button (popovers like Add music): placed when they open, below the button or above it
// near the window's bottom, its right edges level; scrolling closes them
document.addEventListener("beforetoggle", (e) => {
  const menu = e.target;
  if (!menu.classList?.contains("pop-menu") || e.newState !== "open") return;
  const button = [...document.querySelectorAll(`[popovertarget="${menu.id}"]`)].find((b) => !menu.contains(b));
  if (!button) return;
  const r = button.getBoundingClientRect(), narrow = innerWidth < 600;  // phones: the window's width
  const right = narrow ? 8 : Math.max(8, innerWidth - r.right);
  menu.style.right = `${right}px`;
  menu.style.left = narrow ? "8px" : "auto";
  menu.style.width = narrow ? "auto" : "";
  menu.style.maxWidth = `${innerWidth - right - 8}px`;
  const below = r.bottom + 230 < innerHeight;
  menu.style.top = below ? `${r.bottom + 6}px` : "auto";
  menu.style.bottom = below ? "auto" : `${innerHeight - r.top + 6}px`;
}, true);
addEventListener("scroll", () => document.querySelectorAll(".pop-menu:popover-open").forEach((m) => m.hidePopover()), { passive: true });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.documentElement.classList.contains("nav-open")) sheet(false);
});
// short texts break where a sentence ends (or at a ·), not before a last word or two: each sentence becomes a
// unit that wraps within only when it is longer than the line (style.css .s). Again after every swap: a morph
// puts the plain text back
const SENTENCES = ".hint, .lead, p.muted, div.muted, p.small, dd, dt, .sub, .how-body, .job-about > p";
const BREAK = /(?<=[.!?…][”"’)]?)\s+(?=[A-Z0-9“"‘(À-Ž])|(?<=\s·)\s+/;
function sentences() {
  for (const el of document.querySelectorAll(SENTENCES)) {
    if (el.querySelector(":scope > .s") || !getComputedStyle(el).display.startsWith("block")) continue;
    const parts = [[]];
    for (const node of [...el.childNodes]) {
      if (node.nodeType === Node.TEXT_NODE) {
        const pieces = node.textContent.split(BREAK);
        pieces.forEach((text, i) => { if (i) parts.push([]); if (text) parts.at(-1).push(document.createTextNode(text)); });
      } else if (node.nodeType === Node.ELEMENT_NODE && getComputedStyle(node).display.startsWith("inline")) parts.at(-1).push(node);
      else if (node.nodeType === Node.ELEMENT_NODE) { parts.length = 0; break; }  // a block inside: left alone
    }
    const units = parts.filter((nodes) => nodes.some((n) => n.textContent.trim() || n.nodeType === Node.ELEMENT_NODE));
    if (units.length < 2) continue;
    el.replaceChildren(...units.flatMap((nodes, i) => {
      const unit = document.createElement("span");
      unit.className = "s";
      unit.append(...nodes);
      return i ? [" ", unit] : [unit];
    }));
  }
}
document.addEventListener("DOMContentLoaded", sentences);
document.addEventListener("htmx:afterSwap", sentences);
document.addEventListener("DOMContentLoaded", () => {
  Idiomorph.defaults.callbacks.beforeAttributeUpdated = (name, el) =>
    !((name === "hidden" || name === "aria-expanded") && (openInfo.has(el.id) || openInfo.has(el.dataset?.info)));
});
// a running job's swell (_jobs.html .job-swell): a low wave along its band, and a swell rolling through it
// like a sonar sweep, from the logo, whose rings light up as it leaves. Stopping: slower and lower. Each frame
// comes from one clock, so the jobs poll's morph never restarts it; reduced motion draws one still frame
{
  const SWELL = 2.1, still = matchMedia("(prefers-reduced-motion: reduce)");
  const rgb = (v) => { const n = (v.match(/[\d.]+/g) || []).map(Number).slice(0, 3); return v.startsWith("color(") ? n.map((x) => x * 255) : n; };
  const draw = (cv, now) => {
    const box = cv.closest(".job-state"), w = cv.clientWidth, h = cv.clientHeight;
    const dpr = Math.min(2, devicePixelRatio || 1), W = Math.round(w * dpr), H = Math.round(h * dpr);
    if (!w || !h || (still.matches && cv.width === W && cv.height === H && cv.drawn === box.className)) return;
    if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
    cv.drawn = box.className;
    const css = getComputedStyle(cv), c1 = rgb(css.color), c2 = rgb(css.borderTopColor);
    const tone = (f, a) => `rgba(${[0, 1, 2].map((i) => Math.round(c1[i] + (c2[i] - c1[i]) * f)).join(", ")}, ${a.toFixed(3)})`;
    const stopping = box.classList.contains("warn"), s = still.matches ? 1.05 : now / (stopping ? 3.2 : 1.45), p = (s / SWELL) % 1;
    const mid = h / 2, amp = h * (stopping ? 0.22 : 0.36), wave = Math.min(44, Math.max(16, h * 1.2));
    const reach = Math.min(70, Math.max(22, 0.12 * w)), at = -0.25 * w + 1.5 * w * (1 - Math.cos(Math.PI * p)) / 2;
    const swell = (x) => Math.exp(-0.5 * ((x - at) / reach) ** 2);
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.save();  // the light passing with the swell
    ctx.translate(at, mid);
    ctx.scale((1.7 * reach) / mid, 1);
    const light = ctx.createRadialGradient(0, 0, 0, 0, 0, mid), f = Math.min(1, Math.max(0, at / w));
    light.addColorStop(0, tone(f, 0.08));
    light.addColorStop(1, tone(f, 0));
    ctx.fillStyle = light;
    ctx.fillRect(-mid, -mid, 2 * mid, 2 * mid);
    ctx.restore();
    const line = ctx.createLinearGradient(0, 0, w, 0);  // the wave, brighter in the swell
    for (let x = 0; x < w + 4; x += 4) line.addColorStop(Math.min(x, w) / w, tone(Math.min(x, w) / w, 0.3 + 0.7 * swell(Math.min(x, w))));
    ctx.strokeStyle = line;
    ctx.lineWidth = 1.6;
    ctx.lineJoin = ctx.lineCap = "round";
    ctx.beginPath();
    for (let x = 0; x <= w + 1.5; x += 1.5) ctx.lineTo(Math.min(x, w), mid - amp * (0.14 + 0.86 * swell(Math.min(x, w))) * Math.sin(2 * Math.PI * (Math.min(x, w) / wave - 1.4 * s)));
    ctx.stroke();
    const end = Math.min(60, 0.14 * w), fade = ctx.createLinearGradient(0, 0, w, 0);  // both ends fade out
    fade.addColorStop(0, "rgba(0, 0, 0, 0)");
    fade.addColorStop(12 / w, "#000");
    fade.addColorStop(1 - end / w, "#000");
    fade.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.globalCompositeOperation = "destination-in";
    ctx.fillStyle = fade;
    ctx.fillRect(0, 0, w, h);
    ctx.globalCompositeOperation = "source-over";
    // the rings light up outwards just before the swell enters the band
    const leaves = (SWELL * Math.acos(1 - 2 * Math.max(0, (0.25 * w - 1.6 * reach) / (1.5 * w)))) / Math.PI - 0.3;
    box.querySelectorAll(".echo circle").forEach((ring, i) => {
      let d = p * SWELL - leaves - 0.09 * (i - 1);
      d -= SWELL * Math.round(d / SWELL);
      if (i) ring.style.opacity = still.matches ? "" : (0.18 + 0.82 * Math.exp(-0.5 * (d / 0.06) ** 2)).toFixed(3);
    });
  };
  let running = false;
  const frame = (now) => {
    const swells = document.querySelectorAll(".job-swell canvas");
    running = swells.length > 0;
    swells.forEach((cv) => draw(cv, now / 1000));
    if (running) requestAnimationFrame(frame);
  };
  const start = () => { if (!running && document.querySelector(".job-swell")) { running = true; requestAnimationFrame(frame); } };
  document.addEventListener("DOMContentLoaded", start);
  document.addEventListener("htmx:afterSwap", start);
}
// the song panel: a song's details land in the dialog and open it, at the part asked for (data-at: the row's
// mark or search line); × or a click beside it closes it. Offered again in it: the page's marks of it go
document.addEventListener("htmx:afterSwap", (e) => {
  if (e.detail.target.id !== "song-panel-body") return;
  const dialog = document.getElementById("song-panel");
  if (!dialog.open) dialog.showModal();
  const at = dialog.querySelector("[data-at]")?.dataset.at, part = at && document.getElementById(`song-part-${at}`);
  if (part) { part.scrollIntoView({ block: "start" }); part.classList.add("asked"); }
  const done = e.detail.requestConfig?.elt?.dataset?.unmark;
  if (done) document.querySelectorAll(`[data-mark="${CSS.escape(done)}"]`).forEach((m) => m.remove());
});
// dialogs: [data-close] closes its dialog; a click beside one with data-light closes it too (pressed and let
// go outside its box: its padding is the dialog too, and a drag out of a field closes nothing)
let pressedBeside = null;
const beside = (e) => {
  const d = e.target;
  if (!(d instanceof HTMLDialogElement) || !d.open || !d.hasAttribute("data-light")) return null;
  const r = d.getBoundingClientRect();
  return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom ? d : null;
};
document.addEventListener("pointerdown", (e) => { pressedBeside = beside(e); });
// [data-dialog] opens that dialog at once (its content follows by htmx); [data-closes] closes its dialog once
// its request went through
document.addEventListener("click", (e) => {
  const opener = e.target.closest("[data-dialog]"), dialog = opener && document.getElementById(opener.dataset.dialog);
  if (dialog && !dialog.open) dialog.showModal();
});
document.addEventListener("htmx:afterRequest", (e) => {
  if (e.detail.successful && e.detail.elt.hasAttribute("data-closes")) e.detail.elt.closest("dialog")?.close();
});
document.addEventListener("click", (e) => {
  const close = e.target.closest("dialog [data-close]");
  if (close) return close.closest("dialog").close();
  const d = beside(e);
  if (d && d === pressedBeside) d.close();
});
// confirmations in Echolot's dialog, never the browser's: a form with data-confirm (the question; more in
// data-confirm-text, the button's words in data-confirm-go, else the form's button's) asks before it is sent;
// an htmx request with hx-confirm too (anything after its first "?" is the text). A danger button asks with
// a danger button, and Cancel has the focus
(() => {
  const dialog = document.getElementById("confirm");
  if (!dialog) return;
  const title = dialog.querySelector("h2"), text = dialog.querySelector("p"), go = dialog.querySelector("[data-go]");
  let then = null;
  const ask = (question, el, button, proceed) => {
    const [, head, rest] = question.match(/^(.*?\?)\s+(.+)$/s) || [null, question, ""];
    title.textContent = head;
    text.textContent = el.dataset.confirmText ?? rest;
    text.hidden = !text.textContent;
    go.textContent = el.dataset.confirmGo || button?.textContent.trim() || "Go ahead";
    const danger = !!button?.classList.contains("danger");
    go.className = danger ? "danger" : "primary";
    then = proceed;
    dialog.returnValue = "";
    dialog.showModal();
    if (!danger) go.focus();
  };
  dialog.addEventListener("close", () => {
    const proceed = then;
    then = null;
    if (dialog.returnValue === "go") proceed?.();
  });
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!form.dataset.confirm || form.dataset.asked) return;
    e.preventDefault();
    e.stopPropagation();  // (htmx sends nothing either)
    const by = e.submitter;
    ask(form.dataset.confirm, form, by, () => {
      form.dataset.asked = "1";
      form.requestSubmit(by);
      delete form.dataset.asked;
    });
  }, true);
  document.addEventListener("htmx:confirm", (e) => {
    if (!e.detail.question) return;
    e.preventDefault();
    const el = e.detail.elt, button = el.matches("button") ? el : el.querySelector("button");
    ask(e.detail.question, el, button, () => e.detail.issueRequest(true));
  });
})();
// copy buttons (data-copy="#id"): the clipboard API needs https; on plain http select and copy. A button
// with an icon (.icon-copy) shows a tick, one with words says it
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-copy]");
  if (!b) return;
  const field = document.querySelector(b.dataset.copy);
  const text = field.value ?? field.textContent;
  let done = false;
  try { await navigator.clipboard.writeText(text); done = true; } catch (e) {}
  if (!done) {
    if (field.select) field.select();
    else getSelection().selectAllChildren(field);
    try { done = document.execCommand("copy"); } catch (e) {}
  }
  if (b.matches(".icon-copy")) {
    b.dataset.label ??= b.getAttribute("aria-label");
    b.classList.toggle("copied", done);
    if (done) { b.title = "Copied"; b.setAttribute("aria-label", "Copied"); }
    else toast("Copying did not work. The text is selected: copy it with the keyboard.", "error");
    setTimeout(() => { b.classList.remove("copied"); b.title = "Copy"; b.setAttribute("aria-label", b.dataset.label); }, 2000);
    return;
  }
  b.textContent = done ? "Copied" : "Select and copy";
  setTimeout(() => (b.textContent = "Copy"), 2000);
});
// links with data-app="spotify:track:…" try the desktop app; if no app takes the focus within 2 s the web
// link opens. Phones and middle or modifier clicks keep the plain link.
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[data-app]");
  if (!a || ev.button || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
  if (matchMedia("(pointer: coarse)").matches) return;
  ev.preventDefault();
  let left = false;
  const away = () => (left = true);
  window.addEventListener("blur", away, { once: true });
  document.addEventListener("visibilitychange", away, { once: true });
  if (navigator.userAgent.includes("Firefox")) {  // it shows an error page for a scheme without an app
    const frame = Object.assign(document.createElement("iframe"), { hidden: true, src: a.dataset.app });
    document.body.append(frame);
    setTimeout(() => frame.remove(), 5000);
  } else {
    location.href = a.dataset.app;
  }
  setTimeout(() => {
    window.removeEventListener("blur", away);
    document.removeEventListener("visibilitychange", away);
    if (left) return;
    const tab = window.open(a.href, "_blank");
    if (tab) tab.opener = null;
    else location.href = a.href;  // popup blocked
  }, 2000);
});
// Review: one player per page; rows are found by their event id, so it survives htmx card swaps
const player = new Audio();
let playing = null;  // the event id of the download in the player
const rowOf = (id) => document.querySelector(`.download[data-event="${id}"]`);
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const paint = () => {
  for (const row of document.querySelectorAll(".download.active")) {
    if (row.dataset.event !== playing) row.classList.remove("active", "playing");
  }
  const row = playing && rowOf(playing);
  if (!row) return;
  row.classList.add("active");
  row.classList.toggle("playing", !player.paused);
  const done = player.duration ? player.currentTime / player.duration : 0;
  row.querySelector(".seek-done").style.width = `${100 * done}%`;
  row.querySelector(".play-time").textContent = player.duration ? `${mmss(player.currentTime)} / ${mmss(player.duration)}` : "";
};
const load = (row) => {
  if (playing === row.dataset.event) return;
  playing = row.dataset.event;
  player.src = row.querySelector("[data-play]").dataset.play;
};
for (const e of ["play", "pause", "timeupdate", "loadedmetadata", "ended"]) player.addEventListener(e, paint);
player.addEventListener("error", () => {  // (a failed load leaves it "playing")
  if (!player.getAttribute("src")) return;
  toast("That did not play. Try it again later.", "error");
  player.pause();
});
// volume and mute, remembered in this browser
const volume = document.querySelector("[data-volume]");
if (volume) {
  const mute = document.querySelector("[data-mute]");
  const show = () => {
    volume.value = Math.round(player.volume * 100);
    volume.style.setProperty("--v", `${volume.value}%`);  // (the track's fill)
    volume.nextElementSibling.textContent = player.muted ? "muted" : `${volume.value} %`;
    mute.firstElementChild.hidden = player.muted;
    mute.lastElementChild.hidden = !player.muted;
    mute.setAttribute("aria-label", player.muted ? "Unmute" : "Mute");
  };
  try {
    const saved = JSON.parse(localStorage.getItem("echolot:volume") || "null");
    if (saved) { player.volume = Math.min(Math.max(saved.level, 0), 1); player.muted = !!saved.muted; }
  } catch (e) {}
  const save = () => { try { localStorage.setItem("echolot:volume", JSON.stringify({ level: player.volume, muted: player.muted })); } catch (e) {} };
  volume.addEventListener("input", () => { player.volume = volume.value / 100; player.muted = false; save(); show(); });
  mute.addEventListener("click", () => { player.muted = !player.muted; save(); show(); });
  show();
}
document.addEventListener("htmx:afterSwap", paint);
document.addEventListener("click", (ev) => {
  const play = ev.target.closest("[data-play]");
  if (play) {
    const row = play.closest(".download");
    if (playing === row.dataset.event && !player.paused) return player.pause();
    load(row);
    player.play().catch(() => {});
    return;
  }
  const seek = ev.target.closest(".seek");
  if (seek) {
    const box = seek.getBoundingClientRect();
    const at = Math.min(Math.max((ev.clientX - box.left) / box.width, 0), 1);
    load(seek.closest(".download"));
    const jump = () => { player.currentTime = at * player.duration; player.play().catch(() => {}); };
    if (player.readyState >= 1) jump(); else player.addEventListener("loadedmetadata", jump, { once: true });
    return;
  }
  // Close match: open or cancel the line to name the file
  const open = ev.target.closest("[data-close-line]");
  const cancel = ev.target.closest("[data-close-cancel]");
  const line = open ? document.getElementById(open.dataset.closeLine) : cancel?.closest(".close-line");
  if (!line) return;
  line.hidden = !open;
  if (open) line.querySelector("input").focus();
});
// remember which collapsible sections are closed
for (const d of document.querySelectorAll("details[data-remember]")) {
  const key = "echolot:" + d.dataset.remember;
  try { const was = localStorage.getItem(key); if (was) d.open = was === "open"; } catch (e) {}
  d.addEventListener("toggle", () => {
    if (d.hasAttribute("data-filtered")) return;  // opened by a filter, not by the user
    try { localStorage.setItem(key, d.open ? "open" : "closed"); } catch (e) {}
  });
}

// long tables load their next rows (.more-rows, hx-trigger="near") while the last ones are still two screens away
const near = new IntersectionObserver((seen) => {
  for (const { isIntersecting, target } of seen) {
    if (!isIntersecting) continue;
    near.unobserve(target);
    htmx.trigger(target, "near");
  }
}, { root: document, rootMargin: "0px 0px 200% 0px" });
document.addEventListener("htmx:load", () => document.querySelectorAll(".more-rows").forEach((row) => near.observe(row)));
