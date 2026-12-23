"""Account connections: each user's Spotify (OAuth through the admin's app; over plain http the final URL
is pasted back), SoundCloud (the browser's token), YouTube Music (the browser's cookie) and Deezer (a public
profile). Admins set up the Spotify app and Soulseek (Echolot writes the Sockseek daemon's login file)."""

import json
import logging
import secrets
import shutil
import sqlite3
import threading
import time
import urllib.parse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot import db
from echolot.jobs.artists import FOLLOWS
from echolot.services import deezer, slskd, soulseek, soundcloud, spotify, youtube
from echolot.settings import options, sources
from echolot.settings.vault import VaultError
from echolot.web.common import DB, back, page

log = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)
CALLBACK = "/accounts/spotify/callback"
STATE = "spotify_login_state"  # meta "<prefix>:<uid>": '<state> <unix time> <redirect URI>'
ONLINE_SECONDS = 600  # the sidebar's services renew their cached status after this
LOW_DISK = 20 * 2**30
SPOTIFY_ACCOUNT, SOUNDCLOUD_ACCOUNT = "/sync#spotify-account", "/sync#soundcloud-account"  # their dialogs
YOUTUBE_ACCOUNT, DEEZER_ACCOUNT = "/sync#youtube-account", "/sync#deezer-account"


def redirect_uri(request: Request) -> str:
    """Spotify accepts https or, over http, only the loopback address: over https (a trusted proxy) the login
    returns to Echolot; else to 127.0.0.1, which the user pastes back."""
    if request.url.scheme == "https":
        return f"https://{request.url.netloc}{CALLBACK}"
    return f"http://127.0.0.1:{request.app.state.settings.port}{CALLBACK}"


def status(request: Request, con: sqlite3.Connection, cached: bool = False) -> dict[str, Any]:
    """The user's Spotify, SoundCloud, YouTube Music and Deezer status and Soulseek's. The Soulseek client is
    asked every time; with `cached` the services' last answer is used, renewed in the background after
    ONLINE_SECONDS."""
    state, uid = request.app.state, request.state.user.id
    if not hasattr(state, "account_status"):
        state.account_status = {}
    last = state.account_status.get(uid)
    opts = options.get(con, options.Soulseek)
    slsk: dict[str, Any] = {
        "user": opts.user,
        "password": state.vault.has(con, "soulseek.password"),
        "backend": opts.backend,
        "slskd_url": opts.slskd_url,
        "slskd_user": opts.slskd_user,
        "slskd_downloads": opts.slskd_downloads,
        "slskd_secret": state.vault.has(con, slskd.SECRET),
    }
    client = slskd.connect(con, state.vault, opts, timeout=5) if opts.backend == "slskd" else None
    dz = sources.deezer_profile(con, uid)  # (only a public profile: nothing to ask Deezer)
    local = {"deezer": {"connected": dz is not None, "name": dz["name"] if dz else "", "id": dz["id"] if dz else ""}}
    if cached and last:
        if time.monotonic() - last[0] >= ONLINE_SECONDS:
            _ask_later(state, uid)
        return last[1] | local | {"soulseek": slsk | _daemon_status(opts.url, client)}
    with ThreadPoolExecutor(1) as pool:
        daemon = pool.submit(_daemon_status, opts.url, client)
        online = _online(state, con, uid)
        return online | local | {"soulseek": slsk | daemon.result()}


def _online(state: Any, con: sqlite3.Connection, uid: int) -> dict[str, Any]:
    """Ask Spotify, SoundCloud and YouTube Music now; cached for the line."""
    token, token_error = _stored(lambda: soundcloud.token_of(con, state.vault, uid))
    login, login_error = _stored(lambda: youtube.login_of(con, state.vault, uid))
    renews = state.vault.has(con, soundcloud.refresh_name(uid)) and state.vault.owns(con)
    with ThreadPoolExecutor(3) as pool:
        sp = pool.submit(_spotify_status, state, uid)
        sc = pool.submit(_soundcloud_status, token, token_error, renews)
        yt = pool.submit(_youtube_status, login, login_error)
        result = {"spotify": sp.result(), "soundcloud": sc.result(), "youtube": yt.result()}
    state.account_status[uid] = (time.monotonic(), result)
    return result


def _stored(read: Callable[[], Any]) -> tuple[Any, str | None]:
    """A stored login, or the error of one stored with another key (shown as the account's)."""
    try:
        return read(), None
    except VaultError as e:
        return None, str(e)


_asking: set[int] = set()  # users whose status is being renewed
_asking_lock = threading.Lock()


def _ask_later(state: Any, uid: int) -> None:
    """Renew the user's status in a thread (one at a time per user)."""
    with _asking_lock:
        if uid in _asking:
            return
        _asking.add(uid)

    def ask() -> None:
        con = db.connect(state.settings.db_path)
        try:
            _online(state, con, uid)
        except Exception:  # the old answer stays; the next load asks again
            log.exception("accounts: the status of user %s was not renewed", uid)
        finally:
            con.close()
            with _asking_lock:
                _asking.discard(uid)

    threading.Thread(target=ask, name=f"accounts-{uid}", daemon=True).start()


def _spotify_status(state: Any, uid: int) -> dict[str, Any]:
    sp: dict[str, Any] = {"app": False, "connected": False, "client_id": ""}
    con = db.connect(state.settings.db_path)  # own connection: it may store a new refresh token
    try:
        creds = spotify.Credentials.load(con, state.vault, uid)
        sp.update(app=creds.app, connected=creds.connected, client_id=creds.client_id)
        if creds.connected:
            if (until := spotify.resting_until(con)) > time.time():
                raise spotify.SpotifyResting(until)  # (me() would answer from its cache meanwhile)
            me = spotify.Spotify(con, state.vault, uid).me()
            sp.update(name=me.get("display_name") or me.get("id"), error=None)
    except spotify.SpotifyResting as e:  # the login is fine: Spotify asked to wait (no login error)
        sp.update(resting=str(e), until=e.when)
    except (spotify.SpotifyError, VaultError) as e:
        sp["error"] = str(e)
    finally:
        con.close()
    return sp


def _soundcloud_status(token: str | None, token_error: str | None, renews: bool = False) -> dict[str, Any]:
    """renews: a refresh token is stored."""
    if token_error or not token:
        return {"connected": False} | ({"error": token_error} if token_error else {})
    when = soundcloud.expires(token)
    try:
        me = soundcloud.me(token)
        return {"connected": True, "expires": when.astimezone() if when else None, "renews": renews, **me}
    except soundcloud.SoundCloudError as e:
        return {"connected": False, "error": str(e), "expired": soundcloud.expired(token)}


def _youtube_status(login: dict[str, str] | None, login_error: str | None) -> dict[str, Any]:
    if login_error or not login:
        return {"connected": False} | ({"error": login_error} if login_error else {})
    try:
        return {"connected": True} | youtube.me(login)
    except youtube.YouTubeError as e:
        return {"connected": False, "error": str(e)}


def _daemon_status(url: str, client: Any = None) -> dict[str, Any]:
    """The Soulseek client's state: `client` (slskd), else the Sockseek daemon at `url`."""
    try:
        return (client or soulseek.Daemon(url, timeout=5)).status() | {"reachable": True}
    except soulseek.DaemonError as e:
        return {"reachable": False, "ready": False, "error": str(e)}


@router.get("/accounts")
def accounts_redirect() -> RedirectResponse:
    return RedirectResponse("/sync", status_code=301)


def connections(request: Request, con: sqlite3.Connection) -> dict[str, Any]:
    """The Sync page's account sections."""
    return {
        "s": status(request, con),
        "market": options.get(con, options.Spotify).market,
        "redirect_uri": redirect_uri(request),
        "automatic": request.url.scheme == "https",
    }


@router.get("/accounts/line", response_class=HTMLResponse)
def connection_line(request: Request, con: DB) -> HTMLResponse:
    """The sidebar's services and free disk space, asked for once a page has loaded."""
    folder = request.app.state.settings.library_dir
    free = shutil.disk_usage(folder).free if folder and folder.is_dir() else None
    line = {"s": status(request, con, cached=True), "free": free, "low_disk": LOW_DISK}
    request.app.state.service_lines[request.state.user.id] = line  # the next page shows it at once (common.sidebar)
    return page(request, "_connections.html", **line)


@router.get("/accounts/soulseek", response_class=HTMLResponse)
def soulseek_fragment(request: Request, con: DB) -> HTMLResponse:
    """The Soulseek card (polled while the daemon logs in)."""
    has_daemon_dir = request.app.state.settings.daemon_dir is not None
    return page(request, "_soulseek.html", s=status(request, con), has_daemon_dir=has_daemon_dir)


# ------------------------------------------------------------ Spotify


@router.post("/accounts/spotify/app")
def spotify_app(
    request: Request,
    con: DB,
    client_id: Annotated[str, Form()],
    client_secret: Annotated[str, Form()] = "",
    market: Annotated[str, Form()] = "",
) -> RedirectResponse:
    client_id, client_secret, market = client_id.strip(), client_secret.strip(), market.strip().upper()
    if market and not (len(market) == 2 and market.isascii() and market.isalpha()):
        return back(SPOTIFY_ACCOUNT, error="Enter the country as two letters, like DE or US.")
    if len(client_id) != 32:
        return back(SPOTIFY_ACCOUNT, error="The client ID is the 32 characters under the app's name.")
    vault = request.app.state.vault
    if not client_secret and not vault.get(con, spotify.SECRET):
        return back(SPOTIFY_ACCOUNT, error="Paste the client secret too. It is in the app's Settings.")
    with con:
        options.update(con, options.Spotify, client_id=client_id)
        if market:
            options.update(con, options.Spotify, market=market)
        if client_secret:
            vault.set(con, spotify.SECRET, client_secret)
    return back(SPOTIFY_ACCOUNT, ok="Spotify app saved. Now connect your account.")


@router.post("/accounts/spotify/market")
def spotify_market(con: DB, market: Annotated[str, Form()]) -> RedirectResponse:
    """The country whose catalogue the availability check asks."""
    try:
        with con:
            options.update(con, options.Spotify, market=market.strip().upper())
    except options.OptionsError:
        return back(SPOTIFY_ACCOUNT, error="Enter the country as two letters, like DE or US.")
    return back(SPOTIFY_ACCOUNT, ok="Country saved. The next availability check asks there.")


@router.post("/accounts/spotify/login")
def spotify_login(request: Request, con: DB) -> Response:
    sp = options.get(con, options.Spotify)
    if not sp.client_id:
        return back(SPOTIFY_ACCOUNT, error="Save your Spotify app's client ID and secret first.")
    state, redirect = secrets.token_urlsafe(16), redirect_uri(request)
    with con:
        db.set_meta(con, f"{STATE}:{request.state.user.id}", f"{state} {int(time.time())} {redirect}")
    url = spotify.authorize_url(sp.client_id, redirect, state)
    return RedirectResponse(url, status_code=303)


STALE_LOGIN = (
    "That is not the address of the last Spotify login, or it is older than 30 min. Click Connect Spotify again."
)


def _finish_login(request: Request, con: sqlite3.Connection, query: dict[str, list[str]]) -> RedirectResponse:
    if error := (query.get("error") or [""])[0]:
        return back(SPOTIFY_ACCOUNT, error=f"Spotify: {error.replace('_', ' ')}.")
    code, state, uid = (query.get("code") or [""])[0], (query.get("state") or [""])[0], request.state.user.id
    expected, started, redirect = ([*db.get_meta(con, f"{STATE}:{uid}").split(" "), "", ""])[:3]
    if not code or not state or state != expected or not redirect or time.time() - int(started or 0) > 1800:
        return back(SPOTIFY_ACCOUNT, error=STALE_LOGIN)
    try:
        spotify.exchange(con, request.app.state.vault, code, redirect, uid)  # the URI the login used
    except spotify.SpotifyError as e:
        return back(SPOTIFY_ACCOUNT, error=str(e))
    with con:
        db.set_meta(con, f"{STATE}:{uid}", "")
        db.set_meta(con, f"{FOLLOWS}{uid}", "")  # (the artists the user follows there: read now)
    request.app.state.worker.trigger("artists")
    return back("/sync#spotify", ok="Spotify connected.")


@router.get(CALLBACK)
def spotify_callback(request: Request, con: DB) -> RedirectResponse:
    return _finish_login(request, con, urllib.parse.parse_qs(request.url.query))


@router.post("/accounts/spotify/paste")
def spotify_paste(request: Request, con: DB, url: Annotated[str, Form()]) -> RedirectResponse:
    """The URL the browser showed after the login (it could not open 127.0.0.1)."""
    query = urllib.parse.parse_qs(url.strip().partition("?")[2].partition("#")[0])
    if not query.get("code") and not query.get("error"):
        return back(SPOTIFY_ACCOUNT, error="Paste the whole address from the address bar. It contains ?code=.")
    return _finish_login(request, con, query)


@router.post("/accounts/spotify/disconnect")
def spotify_disconnect(request: Request, con: DB) -> RedirectResponse:
    with con:
        request.app.state.vault.delete(con, spotify.refresh_name(request.state.user.id))
    return back("/sync#spotify", ok="Spotify disconnected. Your playlists and songs stay.")


# ------------------------------------------------------------ SoundCloud


@router.post("/accounts/soundcloud")
def soundcloud_token(
    request: Request, con: DB, token: Annotated[str, Form()], refresh: Annotated[str, Form()] = ""
) -> RedirectResponse:
    """The browser's token and optional refresh token, renewed at once: it is then known to work and is
    Echolot's alone (the browser's copy is used up)."""
    token, refresh = token.strip().removeprefix("OAuth ").strip(), refresh.strip()
    try:
        if refresh:
            token, refresh = soundcloud.renew(token, refresh)
        me = soundcloud.me(token)
    except soundcloud.SoundCloudError as e:
        return back(SOUNDCLOUD_ACCOUNT, error=str(e))
    uid, vault = request.state.user.id, request.app.state.vault
    with con:
        vault.set(con, soundcloud.token_name(uid), token)
        if refresh:
            vault.set(con, soundcloud.refresh_name(uid), refresh)
            vault.claim(con, again=True)  # (a login made here: this Echolot renews it, in a copied database too)
        else:  # a refresh token of an earlier login no longer fits
            vault.delete(con, soundcloud.refresh_name(uid))
    sql = "SELECT enabled FROM sources WHERE user_id = ? AND service = 'soundcloud' AND likes = 1"
    likes = con.execute(sql, (uid,)).fetchone()
    try:  # the likes are the login's: their list follows (as the user name on the Sources page does)
        sources.set_likes(con, uid, "soundcloud", bool(likes and likes["enabled"]), me["user"])
    except sources.ConfigError as e:
        return back(SOUNDCLOUD_ACCOUNT, error=str(e))
    renews = " Echolot renews the login every day." if refresh else ""
    return back("/sync#soundcloud", ok=f"SoundCloud connected as {me['name']}.{renews}")


@router.post("/accounts/soundcloud/disconnect")
def soundcloud_disconnect(request: Request, con: DB) -> RedirectResponse:
    with con:
        request.app.state.vault.delete(con, soundcloud.token_name(request.state.user.id))
        request.app.state.vault.delete(con, soundcloud.refresh_name(request.state.user.id))
    return back("/sync#soundcloud", ok="SoundCloud disconnected. Your playlists and songs stay.")


# ------------------------------------------------------------ YouTube Music


@router.post("/accounts/youtube")
def youtube_login(request: Request, con: DB, login: Annotated[str, Form()]) -> RedirectResponse:
    """A browser login: the cookie of a request to YouTube Music (its value, the headers or cURL), kept if
    YouTube names its account."""
    try:
        found = youtube.parse_login(login)
        me = youtube.me(found)
    except youtube.YouTubeError as e:
        return back(YOUTUBE_ACCOUNT, error=str(e))
    with con:
        request.app.state.vault.set(con, youtube.login_name(request.state.user.id), json.dumps(found))
    return back("/sync#youtube", ok=f"YouTube Music connected as {me['name']}.")


@router.post("/accounts/youtube/disconnect")
def youtube_disconnect(request: Request, con: DB) -> RedirectResponse:
    with con:
        request.app.state.vault.delete(con, youtube.login_name(request.state.user.id))
    return back("/sync#youtube", ok="YouTube Music disconnected. Your playlists and songs stay.")


# ------------------------------------------------------------ Deezer


@router.post("/accounts/deezer")
def deezer_connect(request: Request, con: DB, profile: Annotated[str, Form()]) -> RedirectResponse:
    """A Deezer profile by its link: its public playlists show under Sync. No login: Deezer takes no new
    apps, so private playlists stay out."""
    try:
        pid = deezer.profile_id(deezer.full_link(profile))
        if not pid:
            raise deezer.DeezerError("Paste the link of your Deezer profile, like deezer.com/profile/123456.")
        me = deezer.user(pid)
    except deezer.DeezerError as e:
        return back(DEEZER_ACCOUNT, error=str(e))
    with con:
        sources.set_deezer_profile(con, request.state.user.id, me)
    return back("/sync#deezer", ok=f"Deezer connected as {me['name']}.")


@router.post("/accounts/deezer/disconnect")
def deezer_disconnect(request: Request, con: DB) -> RedirectResponse:
    with con:
        sources.set_deezer_profile(con, request.state.user.id, None)
    return back("/sync#deezer", ok="Deezer disconnected. Your playlists and songs stay.")


# ------------------------------------------------------------ Soulseek


@router.post("/accounts/soulseek")
def soulseek_account(
    request: Request, con: DB, user: Annotated[str, Form()], password: Annotated[str, Form()] = ""
) -> RedirectResponse:
    user = user.strip()
    vault = request.app.state.vault
    password = password or vault.get(con, "soulseek.password") or ""
    if not user or not password or any(c in user + password for c in "\n\r"):
        return back("/settings#soulseek-client", error="Soulseek needs a user name and a password.")
    folder = request.app.state.settings.daemon_dir
    if folder is None:
        return back("/settings#soulseek-client", error="Set ECHOLOT_DAEMON_DIR first.")
    try:
        soulseek.write_conf(folder, user, password)  # (first: one Echolot can't write leaves the settings as they were)
    except OSError as e:
        return back("/settings#soulseek-client", error=f"Not saved: Echolot can't write {folder} ({e.strerror}).")
    with con:
        options.update(con, options.Soulseek, user=user)
        vault.set(con, "soulseek.password", password)
    return back(
        "/settings#soulseek-client", ok="Soulseek account saved. The Soulseek client logs in with it in a moment."
    )


@router.post("/accounts/soulseek/backend")
def soulseek_backend(
    request: Request,
    con: DB,
    backend: Annotated[str, Form()],
    slskd_url: Annotated[str, Form()] = "",
    slskd_user: Annotated[str, Form()] = "",
    slskd_secret: Annotated[str, Form()] = "",
    slskd_downloads: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Sockseek daemon or slskd (address, login, downloads folder; an empty secret keeps the saved one)."""
    vault = request.app.state.vault
    fields: dict[str, Any] = {"backend": backend}
    if backend == "slskd":
        fields |= {
            "slskd_url": slskd_url.strip().rstrip("/"),
            "slskd_user": slskd_user.strip(),
            "slskd_downloads": slskd_downloads.strip().rstrip("/"),
        }
    try:
        with con:
            options.update(con, options.Soulseek, **fields)
            if backend == "slskd" and slskd_secret:
                vault.set(con, slskd.SECRET, slskd_secret)
    except options.OptionsError as e:
        return back("/settings#soulseek-client", error=str(e))
    name = "slskd" if backend == "slskd" else "the Sockseek daemon"
    return back("/settings#soulseek-client", ok=f"Soulseek through {name} from the next search on.")
