"""The website for GitHub Pages: the landing page (site/) and beside it a demo of Echolot that runs without a server.
The demo is Echolot's own pages on the demo data (tools/demo/data.py --fast). Every page and panel they lead to is
rendered here once and saved as a file, so the demo can't drift from the app. demo.js answers in the browser what
a file can't: a search in a playlist, a decision, a button (nothing changes, and it says so).

    uv run python tools/site/build.py <out dir> [--work DIR]

<out dir> gets the landing page, demo/ (pages at its top, panels in demo/_x/, Echolot's static files) and what
they load. Nothing in it may name this machine: the build fails when a file holds its paths or names (private)."""

import argparse
import base64
import datetime
import getpass
import html
import itertools
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from collections import deque
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
SITE = ROOT / "site"
README = ROOT / "README.md"
SONGS = ROOT / "tools" / "demo" / "songs"  # the songs that really play, their licences in songs.json
OPEN_LIST = "youtube:PLopenstage"  # their playlist (tools/demo/data.py)
STATIC = ROOT / "src" / "echolot" / "web" / "static"
SEEDS = ["/library", "/quality", "/", "/sync", "/review", "/missing", "/buy", "/jobs", "/activity", "/changes"]
SEEDS += ["/availability"]
SEEDS += ["/discogs", "/settings", "/account", "/users", "/sources", "/lyrics"]
LIVE = "logout|login|api/|metrics|share/|exports/|rest/|held/play|recorders/|recordings/new"  # need a live server
LIVE += "|discover/results"  # (Search's results: asked of the services)
SKIP = re.compile(rf"/({LIVE})|/(audio|preview|copy)$")  # no file: what needs audio, a service, a login, a download
QUICK = ("fade", "never", "alan")  # words the search field knows in the demo: its answers as they are typed (demo.js)
TARGETS = ("list-rows",)  # hx-target ids the server answers for with another part (pages.py: a list's rows)
VARIANTS, MOST = 40, 9000  # a form's choices saved at most; files at most
NEVER = "demo-never"  # an hx-trigger that never fires: what polls stays as it was rendered


def fnv(text: str) -> str:
    """FNV-1a, 32 bit, of the text's UTF-8 (demo.js has the same)."""
    h = 0x811C9DC5
    for b in text.encode():
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def key(url: str, target: str = "") -> str:
    """A request as demo.js sees it too: the path, the parameters that have a value in order, the target it fills
    (only one of TARGETS)."""
    parts = urlsplit(url)
    pairs = sorted(parse_qsl(parts.query))
    query = "?" + "&".join(f"{k}={v}" for k, v in pairs) if pairs else ""
    return unquote(parts.path) + query + (f"#{target}" if target in TARGETS and target else "")


def name(url: str, target: str = "") -> str:
    """The file for a request (demo.js has the same): /library is library.html, anything longer or with
    parameters gets the hash of its key."""
    k = key(url, target)
    path = k.split("?")[0].split("#")[0]
    slug = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-") or "index"
    plain = k == path and "/" not in path.strip("/")
    return f"{slug}.html" if plain else f"{slug[:40].strip('-')}-{fnv(k)}.html"


class Requests(HTMLParser):
    """The GET requests a page can make: its links (pages), its hx-get (panels), and its GET forms' choices; and its
    hx-post forms with what they send (posts: their fields, and the inputs outside them that name them)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pages: list[str] = []
        self.panels: list[tuple[str, str]] = []  # (url, target)
        self.forms: list[dict] = []
        self.form: dict | None = None
        self.select: list | None = None
        self.post: dict | None = None
        self.sent: list[dict] = []
        self.owned: dict[str, list[tuple[str, str]]] = {}  # a form's id -> inputs elsewhere that belong to it

    @property
    def posts(self) -> list[tuple[str, list[tuple[str, str]]]]:
        return [(f["url"], f["fields"] + self.owned.get(f["id"], [])) for f in self.sent]

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k: v or "" for k, v in attrs}
        target = a.get("hx-target", "").removeprefix("#")
        if tag == "form" and a.get("hx-post", "").startswith("/"):
            self.post = {"url": a["hx-post"], "id": a.get("id", ""), "fields": []}
        if tag == "input" and a.get("name") and a.get("type", "text") in ("hidden", "text"):
            field = (a["name"], a.get("value", ""))
            if a.get("form"):
                self.owned.setdefault(a["form"], []).append(field)
            elif self.post is not None:
                self.post["fields"].append(field)
        if tag == "a" and a.get("href", "").startswith("/"):
            self.pages.append(a["href"])
        if a.get("hx-get", "").startswith("/") and tag != "form":
            self.panels.append((a["hx-get"], target))
        if tag == "form" and (a.get("method", "").lower() == "get" or a.get("hx-get")):
            self.form = {"url": a.get("hx-get") or a.get("action") or "", "hx": bool(a.get("hx-get")), "target": target}
            self.form["fixed"], self.form["choices"] = [], {}
        if self.form is None or (not a.get("name") and tag != "option"):
            return
        kind = a.get("type", "text") if tag == "input" else tag
        if kind == "hidden" or (kind == "checkbox" and "checked" in a):
            self.form["fixed"].append((a["name"], a.get("value", "on")))
        elif kind == "radio":
            self.form["choices"].setdefault(a["name"], []).append(a.get("value", "on"))
        elif tag == "select":
            self.select = self.form["choices"].setdefault(a["name"], [])
        elif tag == "option" and self.select is not None:
            self.select.append(a.get("value", ""))

    def handle_endtag(self, tag: str) -> None:
        if tag == "select":
            self.select = None
        if tag == "form" and self.form is not None:
            self.forms.append(self.form)
            self.form = None
        if tag == "form" and self.post is not None:
            self.sent.append(self.post)
            self.post = None

    def requests(self) -> list[tuple[str, bool, str]]:
        """(url, as a panel, target) of all of them, each form's choices crossed (VARIANTS at most)."""
        out = [(url, False, "") for url in self.pages] + [(url, True, target) for url, target in self.panels]
        for form in self.forms:
            names = list(form["choices"])
            for values in itertools.islice(itertools.product(*form["choices"].values()), VARIANTS):
                query = urlencode(form["fixed"] + list(zip(names, values, strict=True)))
                out.append((form["url"] + ("?" + query if query else ""), form["hx"], form["target"]))
        return out


ANSWERED = re.compile(r"/review/\d+")  # POSTs whose answers are saved: a decision on the Review page
CSRF = "csrf_token"  # (a form's token: not part of a request's file name)


def sent(url: str, fields: list[tuple[str, str]]) -> str:
    """A POST's file name, by its fields as demo.js has them (in _post/)."""
    return name(url + "?" + urlencode([(k, v) for k, v in fields if k != CSRF]))


def answers(client: Any, review: str, token: str) -> dict[str, str]:
    """The server's answers to the Review page's decisions, each made and then taken back (its Revert), so the next
    one meets the same downloads; demo.js swaps them in as htmx would. Revert's answer comes along."""
    found = Requests()
    found.feed(review)
    out = {}
    headers = {"HX-Request": "true", "X-CSRF-Token": token}
    for url, fields in found.posts:
        if not ANSWERED.fullmatch(url):
            continue
        r = client.post(url, data=dict(fields), headers=headers)
        if r.status_code != 200:
            continue
        back = client.post(f"{url}/revert", data={CSRF: token}, headers=headers)
        if back.status_code != 200:  # (the next decision would meet this one)
            raise SystemExit(f"{url}/revert: {back.status_code}")
        out[sent(url, fields)], out[sent(f"{url}/revert", [])] = r.text, back.text
    return out


def scripted(file: str, text: str) -> list[tuple[str, bool, str]]:
    """Requests a script makes, which the crawl can't see: the Quality page's graphs for each range, first with the
    tab it opens on, then with each tab the graphs have (overview.html; the radios come with the graphs)."""
    shows = ["songs"] if file == "quality.html" else re.findall(r'name="growth" value="([^"]+)"', text)
    shows = shows if file == "quality.html" or file.startswith("quality-graphs-") else []
    return [(f"/quality/graphs?range={r}&show={s}", True, "") for r in ("7d", "30d", "90d", "all") for s in shows]


DISK = 4_000_000_000_000, 2_870_000_000_000, 1_130_000_000_000  # the demo's music disk: total, used, free


NOWHERE = "http://127.0.0.1:9"  # a proxy that refuses: where a program the build starts would go online (yt-dlp)


def offline() -> None:
    """The build asks no service (it would only find the demo's made-up songs): any host but loopback fails, in a
    program it starts too. Its disk is the demo's (DISK), not this machine's."""
    os.environ.update(HTTP_PROXY=NOWHERE, HTTPS_PROXY=NOWHERE, ALL_PROXY=NOWHERE, NO_PROXY="")
    shutil.disk_usage = lambda path: shutil._ntuple_diskusage(*DISK)
    lookup = socket.getaddrinfo

    def local_only(host, *args, **kwargs):
        if host not in ("127.0.0.1", "::1", "localhost", "testserver"):
            raise socket.gaierror(f"the site build is offline: {host}")
        return lookup(host, *args, **kwargs)

    socket.getaddrinfo = local_only


PLAYED = 60  # songs the demo's user played lately


def listened(con: sqlite3.Connection) -> None:
    """Navidrome's answers for the Library's Liked and Recently played and Home's shelf (web/listening), which the
    build asks no Navidrome for: as there, a user's hearts are the songs of their likes lists (library/stars), the
    latest liked first. Their plays are made up, as the rest: PLAYED songs of their lists, one every 20 minutes."""
    from echolot.library import listening as heard
    from echolot.services import navidrome
    from echolot.web import listening

    hearts = (
        "SELECT s.file, max(ls.added) FROM sources so JOIN list_songs ls ON ls.list_key = so.key "
        "JOIN songs s ON s.key = ls.song_key JOIN files f ON f.path = s.file "
        "WHERE so.user_id = ? AND so.likes AND so.enabled GROUP BY s.file ORDER BY max(ls.added) DESC"
    )
    files = (
        "SELECT DISTINCT s.file FROM sources so JOIN list_songs ls ON ls.list_key = so.key "
        "JOIN songs s ON s.key = ls.song_key JOIN files f ON f.path = s.file WHERE so.user_id = ? ORDER BY s.file"
    )
    users = {name: uid for uid, name in con.execute("SELECT id, name FROM users")}
    now = datetime.datetime.now()

    def liked(me: navidrome.Listener, tracks: str, yours: str) -> list[tuple[str, str, str]]:
        return [(file, when, f"nd-{n}") for n, (file, when) in enumerate(con.execute(hearts, (users[me.user],)))]

    def played(me: navidrome.Listener, tracks: str, yours: str) -> list[tuple[str, str, str]]:
        found = [file for (file,) in con.execute(files, (users[me.user],))]
        picked = random.Random(me.user).sample(found, min(PLAYED, len(found)))
        when = [(now - datetime.timedelta(minutes=20 * n)).isoformat() for n in range(len(picked))]
        return [(file, at, f"nd-{n}") for n, (file, at) in enumerate(zip(picked, when, strict=True))]

    heard.liked.ask, heard.played.ask = liked, played
    listening._me = lambda request, con: navidrome.Listener("http://navidrome.demo", request.state.user.name, 1)


def running() -> None:
    """The sidebar of an Echolot that runs: its jobs and its Soulseek login, which the build has neither of."""
    from echolot.jobs import bus
    from echolot.web import accounts

    bus.WorkerClient._health = lambda self, beat, told: bus.Health("running")
    accounts._daemon_status = lambda url, client=None: {"reachable": True, "ready": True}


def open_stage(client: Any) -> dict[str, Any]:
    """The player's queue of the songs that play, as Echolot answers it, with the files the player takes instead of
    asking the server (static/player.js address). The `?` keeps a smaller copy's `&q=` out of the file's name."""
    queue = client.get("/player/queue", params={"list": OPEN_LIST}).json()
    for song, made in zip(queue["songs"], json.loads((SONGS / "songs.json").read_text()), strict=True):
        parts = {"audio": "opus?", "cover": "jpg", "feel": "feel.json", "wave": "wave.json"}
        song["files"] = {part: f"songs/{made['name']}.{end}" for part, end in parts.items()}
        song["files"]["lyrics"] = "songs/lyrics.json"
    return queue | {"list": OPEN_LIST}


def play_files(demo: Path, queue: dict[str, Any]) -> None:
    """demo/songs/: the songs' sound, covers and analysis, the queue, and demo/credits.html with their licences."""
    out = demo / "songs"
    out.mkdir()
    (out / "queue.json").write_text(json.dumps(queue))
    (out / "lyrics.json").write_text(json.dumps({"synced": False, "lines": []}))
    rows = []
    for s in json.loads((SONGS / "songs.json").read_text()):
        for end in ("opus", "jpg"):
            shutil.copy(SONGS / f"{s['name']}.{end}", out)
        for part in ("feel", "wave"):
            (out / f"{s['name']}.{part}.json").write_text(json.dumps(s[part]))
        title, artist, source = (html.escape(s[k]) for k in ("title", "artist", "source"))
        licence = f'<a href="{s["licence_url"]}">{s["licence"]}</a>'
        rows.append(f'<li><img src="songs/{s["name"]}.jpg" alt="" width="56" height="56" loading="lazy">')
        rows.append(f'<p><a href="{source}"><b>{title}</b></a><br>{artist} · {licence}</p></li>')
    page = (HERE / "credits.html").read_text()
    (demo / "credits.html").write_text(page.replace("{{songs}}", "\n".join(rows)))


def crawl(work: Path) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, Any]]:
    """Echolot on the demo data, as rick: every page (file name -> HTML) and panel the seeds lead to, the answers
    to Review's decisions, and the queue of the songs that play."""
    os.environ.update(ECHOLOT_DATA_DIR=str(work / "data"), ECHOLOT_LIBRARY_DIR=str(work / "music" / "tracks"))
    os.environ.update(ECHOLOT_WORKER="off", TZ="Europe/Berlin")
    offline()
    from fastapi.testclient import TestClient

    from echolot.config import Settings
    from echolot.settings import auth
    from echolot.web import create_app, stats

    con = sqlite3.connect(work / "data" / "echolot.db", check_same_thread=False)
    con.row_factory = sqlite3.Row
    session = auth.create_session(con, auth.get_user(con, "rick"), 1)
    listened(con)
    running()
    client = TestClient(create_app(Settings.from_env()), base_url="http://echolot.local")
    client.cookies.set(auth.COOKIE, session)
    pages: dict[str, str] = {}
    panels: dict[str, str] = {}
    queue = deque((url, False, "") for url in SEEDS)
    typed = [w[:n] for w in QUICK for n in range(2, len(w) + 1)]  # (as quick.js asks while one types)
    queue += [(f"/search/quick?q={q}", True, "") for q in ["", *typed]]
    # an album's page for the real ones only: thousands of singles would be most of the website
    singles = {f"/albums/{a['id']}" for a in stats.albums(con, 1) if not a["album"]}
    asked = set()
    while queue and len(asked) < MOST:
        url, panel, target = queue.popleft()
        url = html.unescape(url)
        file = name(url, target if panel else "")
        path = urlsplit(url).path
        searched = path == "/search" and dict(parse_qsl(urlsplit(url).query)).get("q")
        if (panel, file) in asked or SKIP.search(path) or path in singles or "${" in url or searched:
            continue
        asked.add((panel, file))
        headers = {"HX-Request": "true", "HX-Target": target} if panel else {}
        r = client.get(url, headers=headers, follow_redirects=False)
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("text/html"):
            continue
        (panels if panel else pages)[file] = r.text
        found = Requests()
        found.feed(r.text)
        queue.extend(found.requests() + scripted(file, r.text))
    token = re.search(r'"X-CSRF-Token": "([^"]+)"', pages["library.html"])
    decided = answers(client, pages.get("review.html", ""), token[1] if token else "")
    return pages, panels, decided, open_stage(client)


LINK = re.compile(r'\b(href|src)="(/[^"]*)"')
SERVICES = "spotify|soundcloud|youtube|deezer|bandcamp|hypeddit|dropbox|apple|discogs|beatport"
AWAY = re.compile(rf'href="(https://(?!developer\.)(?:[\w-]+\.)*(?:{SERVICES})\.com/[^"]*)"')  # the demo's songs there
HEAD = '<link rel="stylesheet" href="demo.css">\n  <script src="demo.js" defer></script>\n</head>'
BAR = (
    '<div class="demo-bar" role="region" aria-label="Demo"><span><b>Demo</b> with sample data</span>'
    '<button type="button" data-tour-start>Take the tour</button>'
    '<button type="button" data-looks>See the visualizer</button><a href="../">About Echolot</a>'
    "</div>"
)


DRAWN = re.compile(r'src="(data:image/(svg\+xml|jpeg)[,;][^"]*)"')


def drawn(text: str, covers: dict[str, bytes]) -> str:
    """The page with its drawn covers (data URIs, the same ones on hundreds of pages) as files in covers/."""

    def file(m: re.Match) -> str:
        url = html.unescape(m[1])
        name = f"{fnv(url)}.{'svg' if m[2] == 'svg+xml' else 'jpg'}"
        body = url.partition(",")[2]
        covers[name] = unquote(body).encode() if m[2] == "svg+xml" else base64.b64decode(body)
        return f'src="covers/{name}"'

    return DRAWN.sub(file, text)


def rewrite(text: str, pages: dict[str, str], swap: dict[str, str], page: bool) -> str:
    """A page or panel as a file: links to the files (or marked as not in the demo), polling stopped, the URL left
    alone, this machine's paths and the session's token replaced (swap); a page gets the demo's bar and script."""

    def link(m: re.Match) -> str:
        attr, url = m[1], html.unescape(m[2])
        if "${" in url:  # (a script's template: demo.js maps it when it is followed)
            return m[0]
        if url.startswith("/static/"):
            return f'{attr}="{html.escape(url[1:])}"'
        if attr == "href" and name(url) in pages:
            return f'href="{name(url)}"'
        return f'{attr}="#" data-demo-off="{html.escape(url)}"' if attr == "href" else m[0]

    text = re.sub(r'(data-\w+)="/static/', r'\1="static/', text)  # (the scripts the visualizer loads: demo.js)
    text = LINK.sub(link, text).replace("--mask: url(/static/", "--mask: url(")  # (resolved in style.css)
    text = AWAY.sub(r'href="#" data-demo-off="\1"', text)
    text = re.sub(r'hx-trigger="[^"]*\bevery [^"]*"', f'hx-trigger="{NEVER}"', text)
    text = re.sub(r'\s(hx-push-url|hx-replace-url)="[^"]*"', "", text)
    for old, new in swap.items():
        text = text.replace(old, new)
    if page:
        text = text.replace("</head>", HEAD, 1)
        text = re.sub(r"(<body[^>]*>)", lambda m: m[1] + BAR, text, count=1)
    return text


def linked(out: Path) -> None:
    """The README's links into the demo (the website's address, then demo/<file>) must find their page."""
    files = set(re.findall(r"\.github\.io/echolot/demo/([^\"?#)]+)", README.read_text()))
    gone = sorted(f for f in files if not (out / "demo" / f).is_file())
    if gone:
        raise SystemExit(f"the README links to demo pages that were not built: {', '.join(gone)}")


def into(url: str, pages: dict[str, str]) -> str:
    """A landing page's link into the demo ({{demo:/library}}): the page's file, which must be there."""
    if name(url) not in pages:
        raise SystemExit(f"the landing page links to {url}, which the demo does not have")
    return "demo/" + name(url)


def private(out: Path, words: list[str]) -> None:
    """Fails when a file names this machine: its paths, its user's home, its name, its network (an address of it
    and the other ones on its /24)."""
    try:
        addresses = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
    except OSError:
        addresses = []
    words += [a.rsplit(".", 1)[0] + "." for a in addresses if a.count(".") == 3 and not a.startswith("172.")]
    host = re.compile(rf"\b{re.escape(socket.gethostname())}\b")
    for p in sorted(out.rglob("*")):
        if p.suffix not in (".html", ".js", ".css", ".svg", ".json", ".txt", ".xml", ".webmanifest"):
            continue
        text = p.read_text(errors="ignore")
        if hit := next((w for w in words if w in text), None) or (host.search(text) or [None])[0]:
            raise SystemExit(f"{p.relative_to(out)} names this machine ({hit!r}): not published")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--work", type=Path, help="the demo data's folder (default: a temporary one)")
    ap.add_argument("--reuse", action="store_true", help="the data already in --work, as it is")
    args = ap.parse_args()
    out, mark = args.out.resolve(), ".echolot-site"
    if out.exists() and any(out.iterdir()) and not (out / mark).exists():
        raise SystemExit(f"{out} has files this did not make: name an empty or new folder")
    with tempfile.TemporaryDirectory(prefix="echolot-site-") as temp:
        work = (args.work or Path(temp)).resolve()
        work.mkdir(parents=True, exist_ok=True)
        if not (args.reuse and (work / "data" / "echolot.db").is_file()):
            subprocess.run([sys.executable, str(ROOT / "tools" / "demo" / "data.py"), str(work), "--fast"], check=True)
        pages, panels, posts, queue = crawl(work)
    shutil.rmtree(out, ignore_errors=True)
    demo = out / "demo"
    (demo / "_x").mkdir(parents=True)
    (demo / "_post").mkdir()
    (out / mark).touch()
    token = re.search(r'"X-CSRF-Token": "([^"]+)"', pages["library.html"])
    swap = {str(work / "music"): "/music", str(work / "data"): "/data", str(work): "/srv/echolot"}
    swap |= {token[1]: "demo"} if token else {}
    covers: dict[str, bytes] = {}
    for file, text in pages.items():
        (demo / file).write_text(drawn(rewrite(text, pages, swap, page=True), covers))
    for folder, parts in (("_x", panels), ("_post", posts)):
        for file, text in parts.items():
            (demo / folder / file).write_text(drawn(rewrite(text, pages, swap, page=False), covers))
    (demo / "covers").mkdir()
    for file, body in covers.items():
        (demo / "covers" / file).write_bytes(body)
    shutil.copytree(STATIC, demo / "static")
    for file in ("demo.js", "demo.css"):
        shutil.copy(HERE / file, demo / file)
    shutil.copytree(HERE / "looks", demo / "looks")
    play_files(demo, queue)
    shutil.copytree(SITE, out, dirs_exist_ok=True)
    for svg in (ROOT / "docs").glob("how-it-works-*.svg"):
        shutil.copy(svg, out / "img" / svg.name)
    for page in out.glob("*.html"):
        page.write_text(re.sub(r"\{\{demo:([^}]+)\}\}", lambda m: into(m[1], pages), page.read_text()))
    private(out, [str(work), str(Path.home()), f"/home/{getpass.getuser()}/", str(ROOT)])
    linked(out)
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"{len(pages)} pages, {len(panels)} panels, {len(posts)} answers, {size / 1e6:.1f} MB: {out}")


if __name__ == "__main__":
    main()
