"""Short links on a song's SoundCloud page (lnk.to, bit.ly, ...): where they lead, so a Bandcamp page or a free
download behind one is found like a direct link. A redirect is followed until it reaches such a page; a smart link
page (Linkfire, Feature.fm, ...) names its destinations in the page itself. A link locker (a wait, ads or a captcha
before the link: Linkvertise, adf.ly, ...) is not followed, nor one that refuses Echolot (a bot check) or does not
answer: someone opens it and pastes where it leads (Buy page, table short_links).

    shorts = [resolve(url) for url in find(buy, description)]
    buy, description = expand(buy, shorts), expand(description, shorts)   # then bandcamp.links, free_links.links
"""

import html
import http.client
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from echolot.services import bandcamp, free_links

# hosts (and their subdomains: artist.lnk.to) of links that only stand for another page
FOLLOW = {
    *("lnk.to", "lnkfi.re", "ffm.to", "smarturl.it", "found.ee", "hyperurl.co", "fanlink.to", "fanlink.tv"),
    *("orcd.co", "geni.us", "song.link", "album.link", "odesli.co"),
    *("bit.ly", "tinyurl.com", "t.ly", "cutt.ly", "is.gd", "rebrand.ly", "rb.gy", "shorturl.at", "ow.ly", "buff.ly"),
}
# link lockers: a wait, ads or a captcha before the link
LOCKERS = {
    *("linkvertise.com", "link-to.net", "direct-link.net", "link-center.net", "link-hub.net", "link-target.net"),
    *("up-to-down.net", "adf.ly", "ouo.io", "ouo.press", "shorte.st", "sh.st", "exe.io", "exey.io", "bc.vc"),
    *("shrinkme.io", "fc.lc", "adfoc.us", "boost.ink", "sub2unlock.com", "sub2unlock.net", "rekonise.com"),
}
GONE = (404, 410)  # a link that leads nowhere any more: nothing to paste
MAX_PAGE = 2 << 20
_NET = (OSError, http.client.HTTPException, ValueError)  # URLError, timeouts, resets, a bad address


@dataclass(frozen=True)
class Short:
    url: str
    host: str  # what the Buy page names it by: lnk.to, linkvertise.com
    targets: tuple[str, ...]  # the pages it leads to that Echolot uses: Bandcamp, a gate, Dropbox
    by_hand: bool  # Echolot can't follow it: someone opens it and pastes where it leads


def host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


def _of(name: str, hosts: set[str]) -> bool:
    return any(name == h or name.endswith("." + h) for h in hosts)


def find(*texts: str | None) -> list[str]:
    """The short links in texts (a SoundCloud track's buy link, its description), as https."""
    urls = (m.group().rstrip(".,;:!?") for t in texts if t for m in free_links.URL.finditer(t))
    found = (u.replace("http://", "https://", 1) for u in urls)
    return list(dict.fromkeys(u for u in found if _of(host(u), FOLLOW | LOCKERS)))


def targets(text: str) -> list[str]:
    """The pages in `text` Echolot uses (Bandcamp pages, gates, Dropbox), in the escapes pages write them in."""
    text = html.unescape(re.sub(r"\\u002[fF]", "/", text).replace("\\/", "/"))
    return list(dict.fromkeys([*bandcamp.links(text), *(link.url for link in free_links.links(None, None, text))]))


def resolve(url: str) -> Short:
    """Where a short link leads. A locker, a refusal (a bot check) or no answer: by hand. Gone, or leading only to
    pages Echolot doesn't use (stores, a profile): no targets."""
    name = host(url)
    if _of(name, LOCKERS):
        return Short(url, name, (), True)
    try:
        final, page = _get(url)
    except _Arrived as e:
        return Short(url, name, (e.url,), False)
    except urllib.error.HTTPError as e:
        return Short(url, name, (), e.code not in GONE)
    except _NET:
        return Short(url, name, (), True)
    if _of(host(final), LOCKERS):
        return Short(url, name, (), True)
    return Short(url, name, tuple(targets(final + "\n" + page)), False)


def expand(text: str | None, shorts: list[Short]) -> str | None:
    """`text` with each short link that leads somewhere replaced by its targets (written as http too)."""
    for s in shorts:
        if text and s.targets:
            to = " ".join(s.targets)
            text = text.replace(s.url, to).replace(s.url.replace("https://", "http://", 1), to)
    return text


class _Arrived(Exception):
    """A redirect to a page Echolot uses: its address, without asking that page."""

    def __init__(self, url: str) -> None:
        self.url = url


class _Follow(urllib.request.HTTPRedirectHandler):
    """Redirects on https only (an http one is asked as https), and none into a page Echolot uses: its address
    is the answer, so Bandcamp or Hypeddit are not asked here."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # (urllib's signature)
        newurl = newurl.replace("http://", "https://", 1) if newurl.lower().startswith("http://") else newurl
        if found := targets(newurl):
            raise _Arrived(found[0])
        if not newurl.lower().startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "a redirect off https", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_Follow)


def _get(url: str) -> tuple[str, str]:
    """The address a link ends at after its redirects, and that page (its first MAX_PAGE bytes)."""
    req = urllib.request.Request(url, headers={"User-Agent": bandcamp.USER_AGENT, "Accept-Language": "en"})
    with _OPENER.open(req, timeout=20) as r:
        return r.geturl(), r.read(MAX_PAGE).decode("utf-8", "replace")
