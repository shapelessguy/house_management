"""FastAPI entry point.

    uvicorn api.main:app --reload   (from the project root)

Serves the REST API under /api and, if react_ui/dist exists, the built SPA at /.
Every /api response carries X-<Service>-Version headers; clients also poll
GET /api/version to know when to refetch — a held request, answered when a
counter moves (api/longpoll.py).

Router modules under ``api/routers/`` are auto-discovered — a new service is
just a file there exposing ``router`` (and optionally ``init`` / ``versions``),
with no edit to this file. See ``routers/food.py`` for the template.
"""
import base64
import importlib
import pkgutil
import secrets
from contextlib import asynccontextmanager
from urllib.parse import unquote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from api import longpoll
from api import routers as _routers_pkg
from api.auth import (USERS, granted, has_password, is_admin, reload_users, require_panel, require_user,
                      set_password, token_for_password, visible_panels, watch_users)
from api.config import DEV_ORIGINS, FRONTEND_DIST
from api.db import connect, diary_version_key, get_version, init_db
from api.services import doc_bin, earth_dav, movie_prep, quota
from api.services import users as users_db


def _discover_router_modules() -> list:
    """Every importable module in api.routers that exposes a `router`."""
    mods = []
    for info in pkgutil.iter_modules(_routers_pkg.__path__):
        mod = importlib.import_module(f"{_routers_pkg.__name__}.{info.name}")
        if hasattr(mod, "router"):
            mods.append(mod)
    return mods


ROUTER_MODULES = _discover_router_modules()


def _collect_versions(user: str | None) -> dict[str, int]:
    """The diary counter is per-user (`"<user>:diary_version"`), weather is
    global; pluggable service modules report their own per-user counters via a
    module-level ``versions(user)`` function. Tolerant of a not-yet-initialised
    DB / missing user so it is safe before lifespan runs and on 401s."""
    out: dict[str, int] = {"diary": 0, "weather": 0}
    try:
        with connect() as conn:
            if user:
                out["diary"] = get_version(conn, diary_version_key(user))
            out["weather"] = get_version(conn, "weather_version")
    except Exception:
        pass
    for mod in ROUTER_MODULES:
        fn = getattr(mod, "versions", None)
        if callable(fn):
            try:
                out.update(fn(user))
            except Exception:
                for n in getattr(mod, "VERSION_NAMES", []):
                    out.setdefault(n, 0)
    return out


# Header names are static (don't touch the DB at import time).
_VERSION_NAMES = ["diary", "weather"]
for _m in ROUTER_MODULES:
    for _n in getattr(_m, "VERSION_NAMES", []):
        if _n not in _VERSION_NAMES:
            _VERSION_NAMES.append(_n)
EXPOSED_VERSION_HEADERS = [f"X-{name.capitalize()}-Version" for name in _VERSION_NAMES]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    watch_users()  # users.db, read again when something else changes it (api/auth.py)
    for mod in ROUTER_MODULES:
        init = getattr(mod, "init", None)
        if callable(init):
            init()
    yield


app = FastAPI(title="Cyan House API", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)

# Neither Swagger UI nor ReDoc ship a dark theme, and there's no supported
# hook to just add CSS on top of the default page — get_swagger_ui_html /
# get_redoc_html only let you swap the *whole* stylesheet, not extend it. So:
# default docs disabled above, replaced with these two routes that grab the
# normal generated HTML and splice one extra <style> tag into <head>. The
# actual dark effect is a CSS filter inverting the whole page then
# hue-rotating it back to sane colors (a standard trick for "dark-mode-ify an
# app you don't control the stylesheet of") — images/logos get re-inverted so
# they don't come out looking like photo negatives.
_DARK_MODE_CSS = """
<style>
  html { background: #1a1a1a; }
  body { filter: invert(92%) hue-rotate(180deg); background: #fff; }
  img, svg, .swagger-ui .topbar { filter: invert(100%) hue-rotate(180deg); }
</style>
"""


def _inject_dark_css(html: HTMLResponse) -> HTMLResponse:
    body = html.body.decode() if isinstance(html.body, bytes) else html.body
    return HTMLResponse(body.replace("</head>", _DARK_MODE_CSS + "</head>"))


@app.get("/docs", include_in_schema=False)
async def swagger_docs():
    return _inject_dark_css(get_swagger_ui_html(openapi_url=app.openapi_url, title=f"{app.title} - Docs"))


@app.get("/redoc", include_in_schema=False)
async def redoc_docs():
    return _inject_dark_css(get_redoc_html(openapi_url=app.openapi_url, title=f"{app.title} - ReDoc"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=DEV_ORIGINS,
    allow_credentials=True,  # the browser sends the diary_auth cookie
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=EXPOSED_VERSION_HEADERS,
)


@app.middleware("http")
async def version_headers(request, call_next):
    response = await call_next(request)
    path = request.url.path
    # Who this was, for nginx's access log (the monitor, api/services/access_log.py):
    # nginx logs it and drops it before the client.
    signed_in = getattr(request.state, "username", None)
    if signed_in:
        response.headers["X-Cyan-User"] = signed_in
    # Static asset responses (e.g. stored food images) don't need the version
    # headers and shouldn't pay for a DB read per request; skip them so their
    # own Cache-Control survives untouched.
    if path.startswith(("/api/qbt/", "/api/pyload/")):
        # Someone else's app passed through verbatim (api/services/webproxy.py): it
        # sets its own caching, and its UI polls every couple of seconds —
        # no point reading every version counter for each of those.
        pass
    elif path.startswith("/api") and "/images/" not in path:
        # Per-user data behind a same-origin cookie: never let the browser reuse
        # one user's API response for another (e.g. after logging out and back
        # in as someone else).
        response.headers["Cache-Control"] = "no-store"
        # Starlette's JSONResponse omits the charset; without it a UTF-8 client
        # (Ktor/Android) mis-decodes emoji/°/³ -> "illegal char in the json".
        if response.headers.get("content-type", "").strip().lower() == "application/json":
            response.headers["content-type"] = "application/json; charset=utf-8"
        user = getattr(request.state, "username", None)  # set by require_user
        for name, value in _collect_versions(user).items():
            response.headers[f"X-{name.capitalize()}-Version"] = str(value)
    elif path.startswith("/assets/") or path.startswith("/ui/assets/"):
        # Vite content-hashes these filenames, so a new build is always a new
        # URL -- safe to let the browser cache them forever.
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif not path.startswith("/api"):
        # The SPA shell (index.html, served here directly or as the html=True
        # fallback for client-side routes) has neither a hash nor an explicit
        # Cache-Control today, so browsers fall back to heuristic caching and
        # can keep serving a build whose bundled asset hashes no longer exist
        # -- the exact "stale Chrome, fine in Firefox" symptom seen after a
        # redeploy. Forcing revalidation on every load keeps it in sync while
        # still letting a 304 skip re-downloading the body.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.get("/api/version", tags=["meta"])
async def version(request: Request, since: str | None = None, wait: float = 25,
                  user: str = Depends(require_user)):
    """The counters. With `since` (the X-Tag of the last answer) the request
    is held until one of them moves, or `wait` seconds pass — see
    api/longpoll.py — so a client learns of a change at once without asking
    every second."""
    return await longpoll.hold(request, lambda: run_in_threadpool(_collect_versions, user), since, wait)


@app.get("/api/me", tags=["meta"])
def me(user: str = Depends(require_user)):
    """One-shot, not polled: a client calls this once (at login / app start)
    to learn what it's allowed to show, rather than every panel finding out
    the hard way from a 403 the first time it fetches its own data."""
    vis = visible_panels(user)
    if "media" in vis:
        vis = vis | {"movies"}   # the Media panel's old id, for apps built before the rename
    return {"username": user,
            "visible_panels": sorted(vis),
            "permissions": granted(user),
            "has_password": has_password(user),
            "avatar": users_db.avatar_url(user, USERS.get(user, {}).get("avatar_at"))}


# The browser's sign-in. The credential cookie is set here, by the server,
# so it can be HttpOnly: no script on the page -- a bug in one of ours, or in
# qBittorrent's or pyLoad's UIs proxied under /api -- can read it. The SPA
# learns who is signed in from `diary_user`, the name alone, readable.
AUTH_COOKIE, USER_COOKIE = "diary_auth", "diary_user"
AUTH_MAX_AGE = 60 * 60 * 24 * 365


class Login(BaseModel):
    # One of the two: the token itself, or a password exchanged for it.
    username: str
    token: str = ""
    password: str = ""


class PasswordLogin(BaseModel):
    username: str
    password: str


def _https(request: Request) -> bool:
    # Behind nginx the scheme arrives as a header; the backend itself is http.
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


@app.post("/api/login", tags=["meta"])
def login(body: Login, request: Request, response: Response):
    if body.password:
        body.token = token_for_password(body.username, body.password)
    cred = base64.b64encode(f"{body.username}:{body.token}".encode("utf-8")).decode("ascii")
    expected = (USERS.get(body.username) or {}).get("token")
    if not expected or not secrets.compare_digest(expected.encode("utf-8"), body.token.encode("utf-8")):
        raise HTTPException(401, "bad username or token")
    secure = _https(request)
    response.set_cookie(AUTH_COOKIE, cred, max_age=AUTH_MAX_AGE, path="/",
                        httponly=True, secure=secure, samesite="strict")
    response.set_cookie(USER_COOKIE, body.username, max_age=AUTH_MAX_AGE, path="/",
                        secure=secure, samesite="strict")
    return {"username": body.username}


# Android's sign-in with a password: it gets the token back and from then on
# sends `user:token` as Basic, exactly as if it had been typed in.
@app.post("/api/token", tags=["meta"])
def token(body: PasswordLogin):
    return {"token": token_for_password(body.username, body.password)}


# Earth's share as a WebDAV drive (EARTH.md): nginx's auth_request asks this
# before every request to /earth/, with the client's Basic header. Here and
# not in a router module, which would put require_user (the token only) in
# front of it. nginx keeps it internal: from outside, /api/earth/auth is a 404.
@app.get("/api/earth/auth", tags=["meta"], status_code=204)
def earth_auth(request: Request, response: Response):
    try:
        user = earth_dav.check(request.headers.get("authorization", ""))
    except HTTPException as exc:
        if exc.status_code == 401:
            exc.headers = {"WWW-Authenticate": 'Basic realm="Earth", charset="UTF-8"'}
        raise
    request.state.username = user  # X-Cyan-User, for nginx's log
    # Room for what is written (a PUT, by its size) or copied (a COPY, by
    # what it copies) in the user's Documents (api/services/quota.py).
    # nginx passes on only a 401 or a 403 of this answer.
    try:
        earth_dav.room(user, request.headers.get("x-original-method", ""),
                       request.headers.get("x-earth-path", ""), request.headers.get("x-upload-length", ""),
                       request.headers.get("destination", ""))
    except quota.QuotaError as e:
        raise HTTPException(403, str(e))
    # For nginx to send rclone instead of the client's own login: rclone gives
    # each user their own folder (EARTH.md, "WebDAV").
    response.headers["X-Earth-Auth"] = earth_dav.rclone_auth(user)


# A DELETE on the WebDAV drive, which nginx sends here instead of to rclone
# (docker/nginx.conf.template, `_earth_delete`): what it names goes to the
# user's bin (api/services/doc_bin.py), not away for good. The phone's sync
# deletes this way too. X-Earth-Path is the request's own path, /earth/...;
# the login is the client's, checked again here. From outside, a 404.
@app.delete("/api/earth/delete", tags=["meta"], status_code=204)
def earth_delete(request: Request):
    user = earth_dav.check(request.headers.get("authorization", ""))
    request.state.username = user
    raw = request.headers.get("x-earth-path", "").split("?", 1)[0]
    if not raw.startswith("/earth/"):
        raise HTTPException(400, "not a path of the drive")
    rel = unquote(raw[len("/earth/"):]).strip("/")
    parts = rel.split("/") if rel else []
    # What the drive does not show (docker-compose.yml, earth-dav) is not
    # there for it to delete either.
    if parts and (parts[0] == doc_bin.BIN or parts[-1] in movie_prep.SERVER_FILES):
        raise HTTPException(404, "no such file or folder")
    try:
        doc_bin.to_bin(user, rel)
    except doc_bin.BinError as e:
        raise HTTPException(e.status, str(e))
    movie_prep._bump(doc_bin.home(user))


# A PROPFIND on the WebDAV drive (a listing, or a client asking how much
# room there is), which nginx sends here (`_earth_propfind`) rather than
# straight to rclone: rclone knows nothing of the user's allocation and
# answers the quota properties 404. Its answer is taken and each folder in it
# given the room the page shows for Documents: the smaller of what is left
# of the user's allocation and of the disk (quota.free). From outside, a 404.
@app.api_route("/api/earth/propfind", methods=["PROPFIND"], include_in_schema=False)
async def earth_propfind(request: Request):
    user = await run_in_threadpool(earth_dav.check, request.headers.get("authorization", ""))
    request.state.username = user
    raw = request.headers.get("x-earth-path", "")
    if not raw.startswith("/earth/"):
        raise HTTPException(400, "not a path of the drive")
    headers = {"Authorization": earth_dav.rclone_auth(user)}
    for h in ("depth", "content-type"):
        if h in request.headers:
            headers[h] = request.headers[h]
    import httpx
    async with httpx.AsyncClient(timeout=300) as client:
        r = await client.request("PROPFIND", earth_dav.RCLONE_URL + raw, content=await request.body(),
                                 headers=headers)
    content = r.content
    if r.status_code == 207 and b"quota-" in content:
        room = await run_in_threadpool(quota.free, ":documents", user)
        content = await run_in_threadpool(earth_dav.with_quota, content, room["free"], room["used"])
    return Response(content, status_code=r.status_code,
                    media_type=r.headers.get("content-type", "application/xml; charset=utf-8"))


class NewPassword(BaseModel):
    password: str


# The signed-in user's own password: set or changed, or removed (after which
# only the token signs them in). Never anyone else's.
@app.put("/api/password", tags=["meta"])
def put_password(body: NewPassword, user: str = Depends(require_user)):
    set_password(user, body.password)
    return {"has_password": True}


@app.delete("/api/password", tags=["meta"])
def delete_password(user: str = Depends(require_user)):
    set_password(user, None)
    return {"has_password": False}


class NewAvatar(BaseModel):
    # base64 of the picture (Avatar.tsx cuts it to a small square), or null: the initials again.
    image: str | None


# The picture in the bar: any signed-in user sees anyone's (the admin page
# and the apartment show others'); only they themselves or an admin change it.
@app.get("/api/avatars", tags=["meta"])
def get_avatars(user: str = Depends(require_user)):
    """Every user's picture that is set, {name: URL}: the names beside them
    in the Apartment and the sharing dialog. Whoever is missing has initials."""
    return {name: url for name, u in USERS.items()
            if (url := users_db.avatar_url(name, u.get("avatar_at")))}


@app.get("/api/avatar/{name}", tags=["meta"])
def get_avatar(name: str, user: str = Depends(require_user)):
    data = users_db.avatar(name)
    if not data:
        raise HTTPException(404, "no picture")
    # Its URL changes with it (?v=), so the browser may keep it.
    return Response(data, media_type=users_db.image_type(data) or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.put("/api/avatar/{name}", tags=["meta"])
def put_avatar(name: str, body: NewAvatar, user: str = Depends(require_user)):
    if name != user and not is_admin(user):
        raise HTTPException(403, "only they or an admin can change it")
    data = None
    if body.image:
        try:
            data = base64.b64decode(body.image.split(",", 1)[-1], validate=True)
        except ValueError:
            raise HTTPException(400, "not a picture")
    users_db.set_avatar(name, data)
    # Moves the users' version: every open page asks /api/me again.
    reload_users(force=True)
    return {"avatar": users_db.avatar_url(name, USERS.get(name, {}).get("avatar_at"))}


@app.post("/api/logout", tags=["meta"])
def logout(response: Response):
    response.delete_cookie(AUTH_COOKIE, path="/")
    response.delete_cookie(USER_COOKIE, path="/")
    return {}


for _mod in ROUTER_MODULES:
    panel = getattr(_mod, "PANEL", None)
    dep = require_panel(panel) if panel else require_user
    app.include_router(_mod.router, dependencies=[Depends(dep)])

if FRONTEND_DIST.is_dir():
    # The SPA is built with vite `base: "/ui/"`, so index.html asks for
    # /ui/assets/... . In production nginx strips that prefix before proxying
    # (`location /ui/ { proxy_pass .../; }`), which is why the root mount
    # below is what serves those requests there.
    #
    # Hitting this port directly — no nginx, e.g. http://localhost:8000 while
    # developing — nothing strips the prefix, so the bundle 404s and the page
    # renders blank with a correct <title>. Mounting the same directory at
    # /ui as well makes both work: the root mount keeps serving nginx's
    # stripped paths, and this one answers the /ui/... URLs the HTML actually
    # contains. Registered first because Starlette matches mounts in order
    # and the "/" mount below would otherwise swallow everything.
    app.mount("/ui", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="spa-ui")
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="spa")
