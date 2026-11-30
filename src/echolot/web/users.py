"""Users page (admins): roles, permissions, what someone new gets, logging someone out everywhere. A change
saves at once: htmx sends the row and gets it back."""

from sqlite3 import Connection
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from echolot.settings import auth, options
from echolot.web.common import DB, back, page

router = APIRouter(include_in_schema=False)
USAGE = (
    "SELECT src.user_id, count(DISTINCT src.key), count(DISTINCT ls.song_key), count(DISTINCT CASE WHEN s.file "
    "IS NOT NULL THEN s.key END) FROM sources src LEFT JOIN list_songs ls ON ls.list_key = src.key "
    "LEFT JOIN songs s ON s.key = ls.song_key WHERE src.enabled GROUP BY src.user_id"
)
LOGINS = "SELECT user_id, count(*), max(last_seen) FROM sessions GROUP BY user_id"
TOKENS = "SELECT user_id, max(last_used) FROM api_tokens GROUP BY user_id"


def people(con: Connection, user_id: int | None = None) -> list[dict[str, Any]]:
    """Each user with their lists, songs (how many in the library), browser logins and when last seen."""
    usage = {r[0]: r[1:] for r in con.execute(USAGE)}
    logins = {r[0]: r[1:] for r in con.execute(LOGINS)}
    tokens = dict(con.execute(TOKENS).fetchall())
    out = []
    for u in auth.users(con):
        if user_id not in (None, u["id"]):
            continue
        lists, songs, have = usage.get(u["id"], (0, 0, 0))
        n, seen = logins.get(u["id"], (0, None))
        rights = {p for p in (u["permissions"] or "").split(",") if p in auth.PERMISSIONS}
        last = max(filter(None, (u["last_login"], seen, tokens.get(u["id"]))), default=None)
        admin = bool(u["admin"] or u["navidrome_admin"])
        out.append(dict(u=u, lists=lists, songs=songs, have=have, logins=n, seen=last, rights=rights, admin=admin))
    return out


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, con: DB) -> HTMLResponse:
    everyone, new = people(con), options.get(con, options.Auth).new_user_rights
    return page(request, "users.html", nav="users", people=everyone, permissions=auth.PERMISSIONS, new_rights=new)


@router.post("/users/new")
async def users_new(request: Request, con: DB) -> Response:
    form = await request.form()
    rights = [p for p in auth.PERMISSIONS if form.get(p) == "1"]
    with con:
        options.update(con, options.Auth, new_user_rights=rights)
    if request.headers.get("HX-Request"):
        return page(request, "_new_users.html", permissions=auth.PERMISSIONS, new_rights=rights, saved=True)
    return back("/users", ok="Saved for new users.")


@router.post("/users/{user_id}")
async def users_save(request: Request, con: DB, user_id: int) -> Response:
    """Only a Navidrome admin changes the admin flag. An admin's row has no permission boxes (locked=1): the
    stored ones stay, for when they are no admin any more."""
    htmx = bool(request.headers.get("HX-Request"))
    row = con.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        if htmx:
            raise HTTPException(404, "No such user.")
        return back("/users", error="No such user.")
    form = await request.form()
    keep = row["navidrome_admin"] or not request.state.user.navidrome_admin
    explicit = bool(row["admin"]) if keep else form.get("admin") == "1"
    stored = {p for p in (row["permissions"] or "").split(",") if p in auth.PERMISSIONS}
    locked = explicit or row["navidrome_admin"] or form.get("locked") == "1"
    permissions = stored if locked else {p for p in auth.PERMISSIONS if form.get(p) == "1"}
    try:
        auth.set_rights(con, user_id, explicit, permissions)
    except auth.AuthError as err:
        if htmx:
            raise HTTPException(400, str(err)) from err
        return back("/users", error=str(err))
    if htmx:
        context = dict(p=people(con, user_id)[0], permissions=auth.PERMISSIONS, saved=True)
        return page(request, "_user_row.html", **context)
    return back("/users", ok=f"Saved for {row['name']}.")


@router.post("/users/{user_id}/logout")
def users_logout(con: DB, user_id: int, name: Annotated[str, Form()] = "") -> RedirectResponse:
    n = auth.end_sessions(con, user_id)
    return back("/users", ok=f"{name or 'The user'}: {n} {'login' if n == 1 else 'logins'} ended.")
