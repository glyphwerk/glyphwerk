"""Hosted workshop access layer: config, Discord login, membership gate and routes.

Discord is faked: the opener answers the three calls the login makes, so no test
touches the network. The atlas is the synthetic demo atlas.
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from glyphwerk.atlas.demo import build_demo_atlas
from glyphwerk.hosted.app import make_app
from glyphwerk.hosted.config import ConfigError, load_config
from glyphwerk.hosted.store import Store

ORIGIN = "https://werkstatt.example.org"
HOST = "werkstatt.example.org"
MEMBER_ID = "123456789012345678"
# Invented values with spaces: they must never be mistaken for real credentials.
ACCESS_TOKEN = "fake access token, never stored"
SECRET = "fake client secret from a file"


def write_config(tmp_path: Path, **changes) -> Path:
    data = {"format": "glyphwerk-hosted/0", "public_origin": ORIGIN, "base_path": "",
            "store": "store.sqlite3",
            "discord": {"client_id": "1234567890", "guild_id": "9876543210",
                        "guild_invite": "https://discord.gg/example"},
            "hacks": [{"id": "demo-quest", "name": "Demo Quest", "base_game": "FireRed",
                       "languages": [{"code": "de", "atlas": "demo-de.atlas"}, {"code": "fr"}]}]}
    data.update(changes)
    path = tmp_path / "server.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def secret_env(tmp_path: Path) -> dict:
    path = tmp_path / "discord_secret.txt"
    path.write_text(SECRET + "\n", encoding="utf-8")
    return {"GLYPHWERK_DISCORD_CLIENT_SECRET_FILE": str(path)}


class FakeDiscord:
    """Answers token, profile and membership like Discord does."""

    def __init__(self, *, member: bool = True, scope: str = "identify guilds.members.read"):
        self.member, self.scope, self.requests = member, scope, []

    def __call__(self, request):
        self.requests.append(request)
        url = request.full_url
        if url.endswith("/oauth2/token"):
            body = {"token_type": "Bearer", "access_token": ACCESS_TOKEN, "scope": self.scope}
        elif url.endswith("/users/@me"):
            body = {"id": MEMBER_ID, "username": "tester", "global_name": "Tester"}
        elif "/guilds/9876543210/member" in url:
            if not self.member:
                raise HTTPError(url, 404, "Unknown Member", {}, None)
            body = {"joined_at": "2026-01-01T00:00:00+00:00"}
        else:
            raise AssertionError(f"unexpected call {url}")
        return io.BytesIO(json.dumps(body).encode("utf-8"))


class Client:
    """A tiny WSGI client that keeps cookies (paths are ignored)."""

    def __init__(self, app, host: str = HOST):
        self.app, self.host, self.cookies = app, host, {}

    def request(self, method: str, path: str, *, headers: dict | None = None, host: str | None = None):
        path, _, query = path.partition("?")
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "HTTP_HOST": host or self.host, "REMOTE_ADDR": "203.0.113.5",
                   "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0"}
        if self.cookies:
            environ["HTTP_COOKIE"] = "; ".join(f"{key}={value}" for key, value in self.cookies.items())
        for key, value in (headers or {}).items():
            environ["HTTP_" + key.upper().replace("-", "_")] = value
        seen: dict = {}

        def start_response(status, response_headers):
            seen["status"], seen["headers"] = int(status.split()[0]), response_headers

        body = b"".join(self.app(environ, start_response))
        for name, value in seen["headers"]:
            if name == "Set-Cookie":
                cookie, _, rest = value.partition("=")
                if "Max-Age=0" in value:
                    self.cookies.pop(cookie, None)
                else:
                    self.cookies[cookie] = rest.split(";", 1)[0]
        return seen["status"], seen["headers"], body

    def json(self, method: str, path: str, **kw):
        status, _headers, body = self.request(method, path, **kw)
        return status, json.loads(body)


def header(headers, name: str) -> list[str]:
    return [value for key, value in headers if key == name]


def member_client(tmp_path: Path, *, member: bool = True, **config_changes):
    build_demo_atlas(tmp_path / "demo-de.atlas", texts=30)
    config = load_config(write_config(tmp_path, **config_changes), secret_env(tmp_path))
    fake = FakeDiscord(member=member)
    client = Client(make_app(config, opener=fake))
    status, headers, _ = client.request("GET", "/auth/discord/start")
    assert status == 302
    state = parse_qs(urlsplit(header(headers, "Location")[0]).query)["state"][0]
    status, headers, _ = client.request("GET", f"/auth/discord/callback?state={state}&code=abc")
    return client, fake, status, headers


def test_config_keeps_the_secret_out_of_the_file(tmp_path):
    path = write_config(tmp_path, discord={"client_id": "1", "guild_id": "2", "client_secret": "x",
                                           "guild_invite": "https://discord.gg/example"})
    with pytest.raises(ConfigError, match="does not belong in the config"):
        load_config(path, {})
    config = load_config(write_config(tmp_path), secret_env(tmp_path))
    assert config.discord.client_secret == SECRET and config.discord.configured


def test_config_needs_https_outside_a_local_server(tmp_path):
    with pytest.raises(ConfigError, match="https"):
        load_config(write_config(tmp_path, public_origin="http://werkstatt.example.org"), {})
    local = load_config(write_config(tmp_path, public_origin="http://127.0.0.1:8790"), {})
    assert local.loopback and local.redirect_uri == "http://127.0.0.1:8790/auth/discord/callback"
    with pytest.raises(ConfigError, match="language code"):
        load_config(write_config(tmp_path, hacks=[{"id": "x", "name": "X", "languages": [{"code": "German"}]}]),
                    {})


def test_login_is_off_without_a_secret(tmp_path):
    client = Client(make_app(load_config(write_config(tmp_path), {})))
    assert client.json("GET", "/healthz") == (200, {"ok": True, "login_configured": False})
    assert client.json("GET", "/auth/discord/start")[0] == 503


def test_start_sends_the_right_scopes_and_a_safe_state_cookie(tmp_path):
    config = load_config(write_config(tmp_path), secret_env(tmp_path))
    client = Client(make_app(config, opener=FakeDiscord()))
    status, headers, _ = client.request("GET", "/auth/discord/start")
    location = urlsplit(header(headers, "Location")[0])
    query = parse_qs(location.query)
    assert status == 302 and location.netloc == "discord.com" and location.path == "/oauth2/authorize"
    assert query["scope"] == ["identify guilds.members.read"]
    assert query["redirect_uri"] == [ORIGIN + "/auth/discord/callback"]
    assert query["state"] == [client.cookies["glyphwerk_oauth_state"]]
    cookie = header(headers, "Set-Cookie")[0]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" in cookie


def test_a_member_logs_in_and_sees_the_hacks(tmp_path):
    client, fake, status, headers = member_client(tmp_path)
    assert status == 302 and header(headers, "Location") == ["/"]
    assert "glyphwerk_oauth_state" not in client.cookies
    assert urlencode({"client_secret": SECRET}).encode() in fake.requests[0].data
    status, me = client.json("GET", "/api/me")
    assert status == 200 and me["member"] is True and me["name"] == "Tester" and me["csrf"]
    status, data = client.json("GET", "/api/hacks")
    languages = data["hacks"][0]["languages"]
    assert status == 200 and languages[0]["atlas"] == "ok" and languages[0]["texts"] == 30
    assert languages[1] == {"code": "fr", "atlas": "missing"}
    status, one = client.json("GET", "/api/p/demo-quest/de/status")
    assert status == 200 and one["texts"] == 30 and one["language"] == "de"
    assert client.json("GET", "/api/p/demo-quest/it/status")[0] == 404
    assert client.json("GET", "/api/p/nothing/de/status")[0] == 404


def test_the_store_keeps_no_token_in_clear(tmp_path):
    client, _fake, _status, _headers = member_client(tmp_path)
    raw = (tmp_path / "store.sqlite3").read_bytes()
    assert ACCESS_TOKEN.encode() not in raw and SECRET.encode() not in raw
    assert client.cookies["glyphwerk_session"].encode() not in raw
    conn = sqlite3.connect(tmp_path / "store.sqlite3")
    assert conn.execute("SELECT discord_id, member FROM account").fetchall() == [(MEMBER_ID, 1)]
    conn.close()


def test_a_non_member_is_told_to_join_first(tmp_path):
    client, _fake, status, headers = member_client(tmp_path, member=False)
    assert status == 302 and header(headers, "Location") == ["/#beitreten"]
    status, me = client.json("GET", "/api/me")
    assert me["logged_in"] is True and me["member"] is False and me["invite"] == "https://discord.gg/example"
    assert client.json("GET", "/api/hacks") == (403, {"error": "not_member",
                                                      "invite": "https://discord.gg/example"})
    assert client.json("GET", "/api/p/demo-quest/de/status")[0] == 403


def test_missing_scopes_refuse_the_login(tmp_path):
    config = load_config(write_config(tmp_path), secret_env(tmp_path))
    client = Client(make_app(config, opener=FakeDiscord(scope="identify")))
    _status, headers, _ = client.request("GET", "/auth/discord/start")
    state = parse_qs(urlsplit(header(headers, "Location")[0]).query)["state"][0]
    status, body = client.json("GET", f"/auth/discord/callback?state={state}&code=abc")
    assert status == 400 and body["error"] == "login_refused"
    assert "glyphwerk_session" not in client.cookies


def test_a_wrong_reused_or_old_state_is_refused(tmp_path):
    now = [1_000_000.0]
    config = load_config(write_config(tmp_path), secret_env(tmp_path))
    store = Store(config.store, clock=lambda: now[0])
    client = Client(make_app(config, store=store, opener=FakeDiscord()))
    client.request("GET", "/auth/discord/start")
    state = client.cookies["glyphwerk_oauth_state"]
    assert client.json("GET", "/auth/discord/callback?state=" + "x" * 43 + "&code=abc")[1]["error"] == \
        "login_state_invalid"
    now[0] += 601                                   # ten minutes and one second
    assert client.json("GET", f"/auth/discord/callback?state={state}&code=abc")[1]["error"] == "login_expired"
    client.request("GET", "/auth/discord/start")
    state = client.cookies["glyphwerk_oauth_state"]
    assert client.request("GET", f"/auth/discord/callback?state={state}&code=abc")[0] == 302
    client.cookies["glyphwerk_oauth_state"] = state  # replay the same state
    assert client.json("GET", f"/auth/discord/callback?state={state}&code=abc")[1]["error"] == "login_expired"


def test_logout_needs_the_origin_and_the_csrf_token(tmp_path):
    client, _fake, _status, _headers = member_client(tmp_path)
    csrf = client.json("GET", "/api/me")[1]["csrf"]
    assert client.json("POST", "/auth/logout")[1]["error"] == "origin_invalid"
    assert client.json("POST", "/auth/logout", headers={"Origin": ORIGIN})[1]["error"] == "csrf_invalid"
    assert client.json("POST", "/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}) == \
        (200, {"ok": True})
    assert client.json("GET", "/api/me")[1]["logged_in"] is False


def test_host_static_files_and_base_path(tmp_path):
    config = load_config(write_config(tmp_path, base_path="/werkstatt"), secret_env(tmp_path))
    client = Client(make_app(config, opener=FakeDiscord()))
    assert client.json("GET", "/werkstatt/healthz", host="evil.example") == (400, {"error": "host_invalid"})
    assert client.json("GET", "/healthz")[0] == 404
    status, headers, body = client.request("GET", "/werkstatt/")
    assert status == 200 and b'content="/werkstatt"' in body
    assert "default-src 'none'" in header(headers, "Content-Security-Policy")[0]
    assert client.request("GET", "/werkstatt/static/app.js")[0] == 200
    assert client.request("GET", "/werkstatt/static/../config.py")[0] == 404
    _status, headers, _ = client.request("GET", "/werkstatt/auth/discord/start")
    query = parse_qs(urlsplit(header(headers, "Location")[0]).query)
    assert query["redirect_uri"] == [ORIGIN + "/werkstatt/auth/discord/callback"]


def test_the_login_start_is_rate_limited(tmp_path):
    config = load_config(write_config(tmp_path), secret_env(tmp_path))
    store = Store(config.store, clock=lambda: 1_000_000.0)    # one fixed minute, no flaky window edge
    client = Client(make_app(config, store=store, opener=FakeDiscord()))
    statuses = [client.request("GET", "/auth/discord/start")[0] for _ in range(13)]
    assert statuses[:12] == [302] * 12 and statuses[12] == 429


def test_the_fake_login_runs_on_a_local_server_only(tmp_path):
    with pytest.raises(ConfigError, match="local test server"):
        make_app(load_config(write_config(tmp_path), {}), fake_login=True)
    config = load_config(write_config(tmp_path, public_origin="http://127.0.0.1:8790"), {})
    client = Client(make_app(config, fake_login=True), host="127.0.0.1:8790")
    _status, headers, _ = client.request("GET", "/auth/discord/start")
    location = header(headers, "Location")[0]
    assert location.startswith("/auth/fake?state=")
    assert "Secure" not in header(headers, "Set-Cookie")[0]
    state = client.cookies["glyphwerk_oauth_state"]
    assert client.request("GET", f"/auth/fake/done?member=1&state={state}")[0] == 302
    assert client.json("GET", "/api/me")[1]["member"] is True
