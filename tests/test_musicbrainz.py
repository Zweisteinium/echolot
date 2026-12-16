"""MusicBrainz: the artists a page on Spotify or Deezer is linked to, an artist's pages elsewhere."""

import email.message
import io
import json
import urllib.error
from types import SimpleNamespace

import pytest

from echolot.services import musicbrainz

DEEZER, SPOTIFY = "https://www.deezer.com/artist/1", "https://open.spotify.com/artist/7c4fOBUstnjfbvSwtOJSiA"


def relation(artist: str, ended: bool = False) -> dict:
    return {"type": "free streaming", "ended": ended, "artist": {"id": artist, "name": "Odymel"}}


@pytest.fixture
def mb(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """answers: what MusicBrainz answers, in turn (a dict as JSON, or an HTTP status); asked: the requests; waits:
    the seconds waited."""
    out = SimpleNamespace(answers=[], asked=[], waits=[])

    def urlopen(request, timeout):
        out.asked.append(request.full_url)
        answer = out.answers.pop(0)
        if isinstance(answer, int):
            headers = email.message.Message()
            headers["Retry-After"] = "2"
            raise urllib.error.HTTPError(request.full_url, answer, "x", headers, io.BytesIO(b"{}"))
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr(musicbrainz.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(musicbrainz, "PAUSE", 0)
    monkeypatch.setattr(musicbrainz.time, "sleep", out.waits.append)
    return out


def test_the_artists_of_pages_and_an_artists_pages(mb: SimpleNamespace) -> None:
    """Several pages come in one request; a page it doesn't know or whose link ended is left out, one page alone
    comes as itself, 404 is nothing known. Its links elsewhere, those that ended left out. A busy answer (503)
    is asked again after its Retry-After."""
    pages = [
        {"resource": DEEZER, "relations": [relation("mb1")]},
        {"resource": SPOTIFY, "relations": [relation("mb2")]},
    ]
    old = {"resource": "https://www.deezer.com/artist/2", "relations": [relation("mb3", ended=True)]}
    mb.answers.extend([503, {"urls": [*pages, old]}, {"resource": DEEZER, "relations": [relation("mb1")]}, 404])
    got = musicbrainz.artists_of([DEEZER, SPOTIFY, "https://www.deezer.com/artist/2"])
    assert got == {DEEZER: {"mb1"}, SPOTIFY: {"mb2"}} and mb.waits == [2]
    assert (
        "resource=https%3A%2F%2Fwww.deezer.com%2Fartist%2F1&resource=" in mb.asked[1]
        and "inc=artist-rels" in mb.asked[1]
    )
    assert musicbrainz.artists_of([DEEZER]) == {DEEZER: {"mb1"}} and musicbrainz.artists_of([SPOTIFY]) == {}
    links = [{"url": {"resource": SPOTIFY}}, {"url": {"resource": DEEZER}, "ended": True}]
    mb.answers.append({"relations": [*links, {"type": "member of band", "artist": {"id": "x"}}]})
    assert musicbrainz.pages_of("mb1") == [SPOTIFY] and mb.asked[-1].endswith("/artist/mb1?inc=url-rels&fmt=json")


def test_musicbrainz_failing(mb: SimpleNamespace) -> None:
    """Busy TRIES times, or another error: MusicBrainzError."""
    mb.answers.extend([503] * musicbrainz.TRIES + [500])
    with pytest.raises(musicbrainz.MusicBrainzError, match="busy"):
        musicbrainz.artists_of([DEEZER])
    with pytest.raises(musicbrainz.MusicBrainzError, match="HTTP 500"):
        musicbrainz.pages_of("mb1")
