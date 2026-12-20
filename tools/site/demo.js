// Echolot's demo: its pages are files (tools/site/build.py), so what would ask the server is answered here.
// A GET goes to the file saved for it (_x/), named as build.py names it. A POST gets the answer saved for it
// (_post/: Review's decisions) or changes nothing and says so. A search in a list filters the rows shown.
(() => {
  const TARGETS = ["list-rows"];  // (build.py TARGETS)
  const say = (message) => window.toast?.(message);
  const fnv = (text) => {
    let h = 0x811c9dc5;
    for (const b of new TextEncoder().encode(text)) h = Math.imul(h ^ b, 0x01000193) >>> 0;
    return h.toString(16).padStart(8, "0");
  };
  const key = (url, params = [], target = "") => {
    const u = new URL(url, "http://demo");
    const pairs = [...u.searchParams, ...params].map(([k, v]) => [k, String(v)]).filter(([, v]) => v !== "");
    pairs.sort(([a, x], [b, y]) => (a < b ? -1 : a > b ? 1 : x < y ? -1 : x > y ? 1 : 0));
    const query = pairs.length ? "?" + pairs.map(([k, v]) => `${k}=${v}`).join("&") : "";
    return decodeURIComponent(u.pathname) + query + (TARGETS.includes(target) ? `#${target}` : "");
  };
  const trim = (s) => s.replace(/^-+|-+$/g, "");
  const name = (url, params, target) => {
    const k = key(url, params, target);
    const path = k.split("?")[0].split("#")[0];
    const slug = trim(path.toLowerCase().replace(/[^a-z0-9]+/g, "-")) || "index";
    const plain = k === path && !path.replace(/^\/+|\/+$/g, "").includes("/");
    return plain ? `${slug}.html` : `${trim(slug.slice(0, 40))}-${fnv(k)}.html`;
  };
  window.demoName = name;  // (tests/test_site.py holds it against build.py's)
  const fold = (s) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const filter = (target, q) => {  // a list's search, on the rows shown
    let shown = 0;
    for (const tr of target.querySelectorAll("tr")) {
      if (!tr.querySelector("td")) continue;
      tr.hidden = !fold(tr.textContent).includes(fold(q.trim()));
      shown += !tr.hidden;
    }
    if (!shown) say(`Nothing here matches “${q.trim()}”.`);
  };
  const strings = (d) => (d.formData ? [...d.formData.entries()] : Object.entries(d.parameters || {}))
    .filter(([, v]) => typeof v === "string");

  document.addEventListener("htmx:configRequest", (e) => {
    const d = e.detail;
    if (!d.path.startsWith("/")) return;
    const params = strings(d);
    for (const [k] of params) delete d.parameters[k];  // (a file has them in its name)
    if (d.verb !== "get") {
      d.path = "_post/" + name(d.path, params.filter(([k]) => k !== "csrf_token"));
      d.verb = "get";
      return;
    }
    const q = params.find(([k, v]) => k === "q" && v.trim());
    if (q && d.target) {
      e.preventDefault();
      filter(d.target, q[1]);
      return;
    }
    d.path = "_x/" + name(d.path, params, d.headers["HX-Target"] || "");
  });
  document.addEventListener("demo:act", (e) => {
    if (!e.defaultPrevented) say("This is a demo: nothing changes. In Echolot this would.");
  });
  window.addEventListener("htmx:responseError", (e) => {  // (before the page's own "did not work")
    if (e.detail.xhr.status !== 404) return;
    e.stopPropagation();
    const done = new URL(e.detail.xhr.responseURL).pathname.includes("/_post/");
    say(done ? "This is a demo: nothing changes. In Echolot this would." : "That part isn't in the demo.");
  }, true);
  document.addEventListener("click", (e) => {
    const off = e.target.closest("a[data-demo-off]");
    const made = e.target.closest("a[href^='/']");  // (a link a script made)
    if (off) say(off.dataset.demoOff.startsWith("http") ? "Links to the music services are off in the demo." : "That page isn't in the demo.");
    else if (made && !e.defaultPrevented) location.href = name(made.getAttribute("href"));
    else return;
    e.preventDefault();
  });
  document.addEventListener("submit", (e) => {  // forms htmx does not send
    const form = e.target;
    if (e.defaultPrevented || form.matches("[hx-get], [hx-post], [hx-put], [hx-patch], [hx-delete]")) return;
    e.preventDefault();
    const action = form.getAttribute("action") || location.pathname;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "get" || !action.startsWith("/")) {
      document.dispatchEvent(new CustomEvent("demo:act", { detail: { elt: form, path: action, params: [] } }));
      return;
    }
    const params = [...new FormData(form).entries()].filter(([, v]) => typeof v === "string");
    const file = name(action, params), searched = params.some(([k, v]) => k === "q" && v.trim());
    const off = () => say(searched ? "That search isn't in the demo." : "That page isn't in the demo.");
    ask(file, { method: "HEAD" }).then((r) => { if (r.ok) location.href = file; else off(); }, off);  // (only a saved one)
  }, true);
  document.addEventListener("error", (e) => {  // (a player: the demo has no audio)
    if (e.target instanceof HTMLMediaElement) say("The demo plays no audio: its songs are only names.");
  }, true);
  // the search field (static/quick.js) knows the words build.py saved its answers for (QUICK), in any case
  const QUICK_NOTE = '<p class="quick-label quick-none" data-count="0">The demo knows a few words. Try “fade”, “never” or “alan”.</p>';
  const quick = (url, init) => {
    const u = new URL(url, "http://demo"), q = (u.searchParams.get("q") || "").toLowerCase();
    if (q) u.searchParams.set("q", q);
    const note = () => new Response(QUICK_NOTE, { headers: { "Content-Type": "text/html" } });
    return ask("_x/" + name(u.pathname + u.search), init).then((r) => (r.ok || !q ? r : note()));
  };
  const ask = window.fetch;
  window.fetch = (input, init = {}) => {  // the pages' own scripts
    const url = typeof input === "string" ? input : input.url;
    if (!url.startsWith("/")) return ask(input, init);
    if ((init.method || "GET").toUpperCase() !== "GET") return Promise.resolve(new Response(null, { status: 204 }));
    return url.startsWith("/search/quick") ? quick(url, init) : ask("_x/" + name(url), init);
  };

  // the tour: a card per page, Back and Next, kept across pages in this tab; ?tour=N on a link starts at step N
  const TOUR = [
    ["/", "Start at home",
      "Your playlists, what came in lately and what waits for you. The search field on every page finds songs, artists and playlists. Try “fade”."],
    ["/library", "Your library",
      "Every playlist you sync, as a cover. Songs holds every song you have. Liked and Recently played come from Navidrome, from any app that plays from it."],
    ["/lists/spotify:likes:1", "Every playlist, song by song",
      "Play it or shuffle it. Each song shows its file and its quality. Show only what is missing or lossy, or search."],
    ["/sync", "Sync your playlists",
      "Connect Spotify, SoundCloud, YouTube Music or Deezer and pick the playlists Echolot keeps. The demo has no accounts, so its playlists show under By link."],
    ["/quality", "How complete, how good",
      "How complete your playlists are, how the library grew and how good its files are. Fake FLACs count as lossy here."],
    ["/activity", "Every file checked",
      "What came in and what was turned down, and why: another version, another length, a fake FLAC. Upgrades replace lossy copies."],
    ["/review", "When unsure, you decide",
      "A download that may not be the song waits here with the reason, for you to give it a listen. Try Perfect match: Revert takes it back."],
    ["/missing", "Still missing",
      "Songs not found yet, and what was tried. Got the file elsewhere? Upload it and see how it checks out before you import it."],
    ["/buy", "Support the artists",
      "Songs Bandcamp sells, with their price, and the artists' free downloads. Echolot gets those by itself, from Bandcamp in FLAC."],
    ["/jobs", "It runs by itself",
      "Playlists sync every few minutes, missing songs are searched again, and the FLAC upgrade looks for better copies twice a day."],
  ];
  const KEY = "echolot-demo:tour";
  const keep = (n) => { try { n === null ? sessionStorage.removeItem(KEY) : sessionStorage.setItem(KEY, n); } catch {} };
  const kept = () => { try { return sessionStorage.getItem(KEY); } catch { return null; } };
  const here = location.pathname.split("/").pop() || "index.html";
  const asked = new URLSearchParams(location.search).get("tour");
  let step = asked ? Number(asked) - 1 : kept() === null ? -1 : Number(kept());
  if (!(step >= 0 && step < TOUR.length)) step = -1;
  const go = (n) => { keep(n); location.href = name(TOUR[n][0]); };
  const show = () => {
    const bar = document.querySelector(".demo-bar");
    if (!bar) return;
    if (step < 0) return;
    keep(step);
    if (name(TOUR[step][0]) !== here) {  // (left the tour's page)
      bar.querySelector("[data-tour-start]").textContent = `Back to the tour (${step + 1} of ${TOUR.length})`;
      return;
    }
    const [, title, text] = TOUR[step];
    const last = step === TOUR.length - 1;
    const card = document.createElement("section");
    card.className = "demo-tour";
    card.setAttribute("aria-label", "Tour");
    card.innerHTML = `<p class="demo-tour-step">Tour · ${step + 1} of ${TOUR.length}</p>
      <button type="button" class="demo-tour-close" aria-label="End the tour" data-tour-end>×</button>
      <h2></h2><p class="demo-tour-text"></p>
      <div class="demo-tour-nav">${step ? '<button type="button" data-tour-back>Back</button>' : "<span></span>"}
      ${last ? '<a class="demo-tour-next" href="https://github.com/Zweisteinium/echolot">Get Echolot</a>'
        : `<button type="button" class="demo-tour-next" data-tour-next>Next: ${TOUR[step + 1][1]}</button>`}</div>`;
    card.querySelector("h2").textContent = title;
    card.querySelector(".demo-tour-text").textContent = text;
    bar.replaceWith(card);
  };
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-tour-start], [data-tour-next], [data-tour-back], [data-tour-end]");
    if (!b) return;
    if (b.matches("[data-tour-end]")) { keep(null); location.reload(); }
    else go(b.matches("[data-tour-start]") ? Math.max(step, 0) : step + (b.matches("[data-tour-next]") ? 1 : -1));
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", show); else show();
})();
