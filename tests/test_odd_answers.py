"""Services that answer oddly: a connection cut in the middle of the body (http.client.IncompleteRead, which is no
OSError) or a web page where JSON belongs. Each client raises its own error, the one its callers handle."""

import http.client
import io
import urllib.request
from pathlib import Path

import pytest

from echolot.library import covers, identity
from echolot.services import (
    beatport,
    catalogs,
    deezer,
    discogs,
    images,
    musicbrainz,
    navidrome,
    slskd,
    soulseek,
    spotify,
)
from echolot.services import soundcloud as sc_api
from echolot.web import sources

CREDS = spotify.Credentials("id", "secret", "refresh", 1)
CALLS = {
    "beatport": (lambda: beatport._queries("https://x"), beatport.BeatportError),
    "catalogs": (lambda: catalogs._get("https://x"), catalogs.CatalogError),
    "deezer": (lambda: deezer._get("https://x"), deezer.DeezerError),
    "discogs": (lambda: discogs._get("token", "/x"), discogs.DiscogsError),
    "musicbrainz": (lambda: musicbrainz._get("x", []), musicbrainz.MusicBrainzError),
    "navidrome": (lambda: navidrome.as_user("http://x", "me", "ping", None, 1), navidrome.NavidromeError),
    "slskd": (lambda: slskd.Slskd("http://x", Path(), "", "key").status(), soulseek.DaemonError),
    "slskd login": (lambda: slskd.Slskd("http://x", Path(), "me", "secret").status(), soulseek.DaemonError),
    "sockseek": (lambda: soulseek.Daemon("http://x").status(), soulseek.DaemonError),
    "soundcloud": (lambda: sc_api._get("token", "/me"), sc_api.SoundCloudError),
    "spotify login": (lambda: spotify._post_token(CREDS, {}), spotify.SpotifyError),
}


class Cut(io.BytesIO):
    def read(self, *a) -> bytes:
        raise http.client.IncompleteRead(b"{")


@pytest.fixture(params=["cut", "page"])
def answer(request, monkeypatch: pytest.MonkeyPatch) -> str:
    body = {"cut": lambda: Cut(), "page": lambda: io.BytesIO(b"<html>Welcome</html>")}[request.param]
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: body())
    for module in (beatport, deezer, discogs, musicbrainz):
        monkeypatch.setattr(module._PACE, "wait", lambda gap: None)
    return request.param


@pytest.mark.parametrize("name", CALLS)
def test_the_client_raises_its_own_error(name: str, answer: str) -> None:
    call, error = CALLS[name]
    with pytest.raises(error):
        call()


def test_a_cut_picture_is_no_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Cut())
    assert images.size("https://x/a.jpg") is None
    with pytest.raises(OSError):
        covers.download("https://x/a.jpg")
    assert identity.preview("DEA000000001") is None and sources.oembed("youtube", "https://x") == {}
