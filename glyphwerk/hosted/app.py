"""The hosted workshop as a WSGI app: login, membership gate, hack and language.

Routes (below ``base_path``):

* ``GET  /``                       the page that picks a hack and a language
* ``GET  /healthz``                liveness plus whether the login is configured
* ``GET  /auth/discord/start``     redirect to Discord (state cookie, ten minutes)
* ``GET  /auth/discord/callback``  check the state, exchange the code, open a session
* ``POST /auth/logout``            needs the session, the Origin and the CSRF token
* ``GET  /api/me``                 who is logged in, member or not, the invite link
* ``GET  /api/hacks``              members only: every hack with its languages and progress
* ``GET  /api/p/<hack>/<lang>/status``  members only: the read-only state of one atlas

A logged-in account that is not a member of the Discord server gets ``403`` with
``"error": "not_member"`` and the invite link, and the page says "join first".
Cards, suggestions and votes are tasks 10 to 12 in docs/HOSTED_WORKSHOP.md.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import sqlite3
from collections.abc import Callable, Iterable
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, quote
from urllib.request import urlopen

from glyphwerk.hosted.config import Config, ConfigError, load_config
from glyphwerk.hosted.discord import LoginError, authorize_url, exchange_code
from glyphwerk.hosted.store import SESSION_AGE, STATE_AGE, RateLimited, Store

STATIC = Path(__file__).with_name("static")
STATIC_FILES = {"app.js": "text/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8"}
SESSION_COOKIE = "glyphwerk_session"
STATE_COOKIE = "glyphwerk_oauth_state"
FAKE_IDS = {"1": "100000000000000001", "0": "100000000000000002"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

StartResponse = Callable[..., object]


class HttpError(Exception):
    def __init__(self, status: int, error: str, **extra: object):
        super().__init__(error)
        self.status = status
        self.body = {"error": error, **extra}


def _cookies(environ: dict) -> dict[str, str]:
    parsed = SimpleCookie()
    try:
        parsed.load(environ.get("HTTP_COOKIE", ""))
    except Exception:
        return {}
    return {key: morsel.value for key, morsel in parsed.items()}


def _client(environ: dict) -> str:
    # The reverse proxy sets this header; it is only trusted from a loopback peer.
    peer = environ.get("REMOTE_ADDR", "")
    address = environ.get("HTTP_X_GLYPHWERK_CLIENT_IP", "") if peer in {"127.0.0.1", "::1"} else ""
    address = (address or peer or "unknown")[:64]
    return hashlib.sha256(address.encode("utf-8", "replace")).hexdigest()


def atlas_progress(path: Path | None) -> dict:
    """Read-only counts of one atlas; a missing file is a state, not an error."""
    if path is None or not path.is_file():
        return {"atlas": "missing"}
    try:
        conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            texts, reviewed, ai_marked = conn.execute(
                "SELECT count(*), coalesce(sum(status IN ('reviewed', 'final')), 0), "
                "coalesce(sum(machine = 1), 0) FROM text").fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return {"atlas": "unreadable", "detail": str(exc)[:120]}
    return {"atlas": "ok", "texts": texts, "reviewed": reviewed, "ai_marked": ai_marked}


def make_app(config: Config, *, store: Store | None = None, opener: Callable = urlopen,
             fake_login: bool = False) -> Callable[[dict, StartResponse], Iterable[bytes]]:
    """Build the WSGI callable. ``fake_login`` is for a local test server only."""
    if fake_login and not config.loopback:
        raise ConfigError("the fake login only runs on a local test server (http://127.0.0.1)")
    store = store or Store(config.store)
    base = config.base_path
    secure = "" if config.loopback else "; Secure"

    def cookie(name: str, value: str, *, age: int, path: str) -> tuple[str, str]:
        return ("Set-Cookie", f"{name}={value}; Path={path}; HttpOnly; SameSite=Lax{secure}; Max-Age={age}")

    def respond(start_response: StartResponse, status: int, body: object,
                content_type: str = "application/json; charset=utf-8",
                headers: Iterable[tuple[str, str]] = ()) -> list[bytes]:
        if isinstance(body, (dict, list)):
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = bytes(body)  # type: ignore[arg-type]
        start_response(f"{status} {HTTPStatus(status).phrase}", [
            ("Content-Type", content_type), ("Content-Length", str(len(raw))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"),
            ("Content-Security-Policy", CSP), *headers])
        return [raw]

    def redirect(start_response: StartResponse, location: str, headers: Iterable = ()) -> list[bytes]:
        return respond(start_response, 302, b"", "text/plain", [("Location", location), *headers])

    def current(environ: dict) -> dict | None:
        return store.session(_cookies(environ).get(SESSION_COOKIE, ""))

    def member(environ: dict) -> dict:
        user = current(environ)
        if user is None:
            raise HttpError(401, "login_required", login=base + "/auth/discord/start")
        if not user["member"]:
            raise HttpError(403, "not_member", invite=config.discord.guild_invite)
        return user

    def page() -> str:
        text = (STATIC / "index.html").read_text(encoding="utf-8")
        return text.replace("{{BASE}}", html.escape(base, quote=True))

    def login_done(start_response: StartResponse, discord_id: str, name: str, is_member: bool) -> list[bytes]:
        token, _csrf = store.login(discord_id, name, is_member)
        target = base + "/" + ("" if is_member else "#beitreten")
        return redirect(start_response, target, [
            cookie(SESSION_COOKIE, token, age=SESSION_AGE, path=base + "/"),
            cookie(STATE_COOKIE, "", age=0, path=base + "/auth/")])

    def check_state(environ: dict, state: str) -> None:
        expected = _cookies(environ).get(STATE_COOKIE, "")
        if not 24 <= len(state) <= 128 or not hmac.compare_digest(state, expected):
            raise HttpError(400, "login_state_invalid")
        if not store.take_state(state):
            raise HttpError(400, "login_expired")

    def route(environ: dict, start_response: StartResponse, path: str, method: str) -> list[bytes]:
        query = parse_qs(environ.get("QUERY_STRING", ""))
        if path == "/healthz":
            return respond(start_response, 200, {"ok": True,
                                                 "login_configured": config.discord.configured or fake_login})
        if path == "/" and method == "GET":
            return respond(start_response, 200, page(), "text/html; charset=utf-8")
        if path.startswith("/static/") and method == "GET":
            name = path.removeprefix("/static/")
            if name not in STATIC_FILES:
                raise HttpError(404, "not_found")
            return respond(start_response, 200, (STATIC / name).read_bytes(), STATIC_FILES[name])
        if path == "/auth/discord/start" and method == "GET":
            if not (config.discord.configured or fake_login):
                raise HttpError(503, "login_not_configured")
            store.limit("oauth-start:" + _client(environ), 12)
            state = store.new_state()
            target = (base + "/auth/fake?state=" + quote(state)) if fake_login else authorize_url(config, state)
            return redirect(start_response, target, [cookie(STATE_COOKIE, state, age=STATE_AGE,
                                                            path=base + "/auth/")])
        if path == "/auth/discord/callback" and method == "GET":
            if not config.discord.configured:
                raise HttpError(503, "login_not_configured")
            store.limit("oauth-callback:" + _client(environ), 24)
            state, code = query.get("state", [""])[0], query.get("code", [""])[0]
            if not 1 <= len(code) <= 2048:
                raise HttpError(400, "login_code_missing")
            check_state(environ, state)
            try:
                user = exchange_code(config, code, opener=opener)
            except LoginError as exc:
                raise HttpError(400, "login_refused", detail=str(exc)) from exc
            return login_done(start_response, user.id, user.name, user.member)
        if fake_login and path == "/auth/fake" and method == "GET":
            state = html.escape(query.get("state", [""])[0], quote=True)
            links = "".join(f'<p><a href="{html.escape(base)}/auth/fake/done?member={flag}&amp;state={state}">'
                            f"{label}</a></p>" for flag, label in (("1", "Log in as a member"),
                                                                    ("0", "Log in as a non-member")))
            return respond(start_response, 200,
                           "<!doctype html><title>Test login</title><h1>Local test login</h1>" + links,
                           "text/html; charset=utf-8")
        if fake_login and path == "/auth/fake/done" and method == "GET":
            flag = query.get("member", [""])[0]
            if flag not in FAKE_IDS:
                raise HttpError(400, "login_code_missing")
            check_state(environ, query.get("state", [""])[0])
            return login_done(start_response, FAKE_IDS[flag],
                              "Test member" if flag == "1" else "Test guest", flag == "1")
        if path == "/auth/logout" and method == "POST":
            user = current(environ)
            if user is None:
                raise HttpError(401, "login_required")
            if environ.get("HTTP_ORIGIN", "") != config.public_origin:
                raise HttpError(403, "origin_invalid")
            if not hmac.compare_digest(environ.get("HTTP_X_CSRF_TOKEN", ""), user["csrf_token"]):
                raise HttpError(403, "csrf_invalid")
            store.logout(_cookies(environ).get(SESSION_COOKIE, ""))
            return respond(start_response, 200, {"ok": True},
                           headers=[cookie(SESSION_COOKIE, "", age=0, path=base + "/")])
        if path == "/api/me" and method == "GET":
            user = current(environ)
            if user is None:
                return respond(start_response, 200, {"logged_in": False,
                                                     "login": base + "/auth/discord/start"})
            return respond(start_response, 200, {
                "logged_in": True, "name": user["display_name"], "member": bool(user["member"]),
                "invite": config.discord.guild_invite, "csrf": user["csrf_token"],
                "login": base + "/auth/discord/start"})
        if path == "/api/hacks" and method == "GET":
            member(environ)
            return respond(start_response, 200, {"hacks": [{
                "id": hack.id, "name": hack.name, "base_game": hack.base_game,
                "languages": [{"code": lang.code, **atlas_progress(lang.atlas)} for lang in hack.languages],
            } for hack in config.hacks]})
        parts = path.split("/")
        if len(parts) == 6 and parts[:3] == ["", "api", "p"] and parts[5] == "status" and method == "GET":
            member(environ)
            hack = config.hack(parts[3])
            language = hack.language(parts[4]) if hack else None
            if hack is None or language is None:
                raise HttpError(404, "not_found")
            return respond(start_response, 200, {"hack": hack.id, "name": hack.name,
                                                 "language": language.code, **atlas_progress(language.atlas)})
        raise HttpError(404, "not_found")

    def application(environ: dict, start_response: StartResponse) -> Iterable[bytes]:
        if environ.get("HTTP_HOST", "").lower() != config.host:
            return respond(start_response, 400, {"error": "host_invalid"})
        path = environ.get("PATH_INFO", "/") or "/"
        if base:
            if path != base and not path.startswith(base + "/"):
                return respond(start_response, 404, {"error": "not_found"})
            path = path[len(base):] or "/"
        try:
            return route(environ, start_response, path, environ.get("REQUEST_METHOD", "GET"))
        except HttpError as exc:
            return respond(start_response, exc.status, exc.body)
        except RateLimited as exc:
            return respond(start_response, 429, {"error": "rate_limited", "detail": str(exc)})

    return application


def from_env() -> Callable[[dict, StartResponse], Iterable[bytes]]:
    """WSGI factory for a server process: ``gunicorn 'glyphwerk.hosted.app:from_env()'``.

    Reads the config named in ``GLYPHWERK_HOSTED_CONFIG``; the client secret comes from the
    file named in ``GLYPHWERK_DISCORD_CLIENT_SECRET_FILE``.
    """
    return make_app(load_config(os.environ["GLYPHWERK_HOSTED_CONFIG"], os.environ))
