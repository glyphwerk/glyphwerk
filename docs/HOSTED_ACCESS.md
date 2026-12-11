# Hosted workshop: access (prototype)

The hosted workshop is one website for every Glyphwerk ROM hack: translators pick a hack and a language, then review cards, suggest and vote. This page covers the door: who gets in and how. The rest of the workshop is the work package in [HOSTED_WORKSHOP.md](HOSTED_WORKSHOP.md).

**Status:** prototype structure in `glyphwerk/hosted`, not deployed. It is the access part of tasks 8 and 9; cards, suggestions and votes (tasks 10 to 12) are not in it yet.

## Who gets in

| Visitor | Sees |
|---|---|
| Not logged in | A short welcome and "Log in with Discord". |
| Logged in, not a member of the Glyphwerk Discord | "Join the Glyphwerk Discord first", the invite link and "Log in again". The API answers `403` with `"error": "not_member"` and the invite link. |
| Logged in member | Every hack on the server with its languages and progress; one click opens the read-only status of that hack and language. |

Membership is checked at every login, with Discord's `guilds.members.read` scope. A member who leaves the server keeps access only until the session ends (7 days) and is then asked to join first.

## The login, step by step

1. `GET /auth/discord/start` makes a random state (stored as a hash, valid for 10 minutes, usable once), sets it as an `HttpOnly` cookie and redirects to Discord with the scopes `identify guilds.members.read`.
2. Discord redirects to `/auth/discord/callback`. The state in the URL must equal the cookie and the stored hash; a wrong, reused or older state is refused.
3. The server trades the code for a token, reads the account id and display name, and asks Discord whether this account is a member of the configured server (`404` means no).
4. The token is dropped. The server stores the account and a new session, sets the session cookie (`HttpOnly`, `Secure`, `SameSite=Lax`) and sends the browser to the page.
5. `POST /auth/logout` needs the session, the server's own `Origin` and the CSRF token from `/api/me`.

## What is stored

One SQLite file per server, the workshop store. No e-mail address, no avatar and no Discord token.

| Table | Content |
|---|---|
| `account` | Discord id, display name, member at last login (yes/no), time of last login |
| `session` | SHA-256 of the session token, CSRF token, expiry |
| `oauth_state` | SHA-256 of the state, expiry |
| `request_limit` | per-minute counters for the login routes (client address hashed) |

## Setting up Discord (server owner)

1. Create an application in the Discord Developer Portal. No bot is needed.
2. Under OAuth2, add the redirect `https://<your host>[base_path]/auth/discord/callback`.
3. Put the application id (`client_id`) and the id of the Discord server (`guild_id`) into the config, or into `GLYPHWERK_DISCORD_CLIENT_ID` and `GLYPHWERK_DISCORD_GUILD_ID`.
4. Write the client secret into a file **outside** the repository and name that file in `GLYPHWERK_DISCORD_CLIENT_SECRET_FILE`. A config file that contains `client_secret` is refused, so the secret cannot slip into a commit.

Without a secret the server still runs; `/healthz` reports `"login_configured": false` and the page says that login is not set up.

## Config

```json
{
  "format": "glyphwerk-hosted/0",
  "public_origin": "https://werkstatt.example.org",
  "base_path": "",
  "store": "data/workshop.sqlite3",
  "discord": {"client_id": "", "guild_id": "", "guild_invite": "https://discord.gg/f57UWx5xPc"},
  "hacks": [
    {"id": "demo-quest", "name": "Demo Quest (synthetic)", "base_game": "FireRed",
     "languages": [{"code": "de", "atlas": "data/demo-quest-de.atlas"}, {"code": "fr"}]}
  ]
}
```

Each language of a hack is one atlas (see [ATLAS.md](ATLAS.md)); a language without an atlas is listed as `missing`. Paths are relative to the config file. `public_origin` must be HTTPS except for a local test server on `127.0.0.1` or `localhost`.

## Run it locally

```bash
mkdir -p examples/hosted/data          # git ignores this folder
glyphwerk atlas demo examples/hosted/data/demo-quest-de.atlas
python -m glyphwerk.hosted --config examples/hosted/server.json --fake-login
```

Open `http://127.0.0.1:8790/`. `--fake-login` replaces Discord with a local page that logs in as a member or as a non-member, so both doors can be tried without an OAuth application. It is refused unless `public_origin` is a loopback address. The server binds `127.0.0.1` only.

A real server runs the WSGI factory behind HTTPS, for example `gunicorn 'glyphwerk.hosted.app:from_env()'` with `GLYPHWERK_HOSTED_CONFIG` set. Deployment is task 17.

## API

| Route | Who | Answer |
|---|---|---|
| `GET /healthz` | everyone | `ok`, `login_configured` |
| `GET /api/me` | everyone | `logged_in`; when logged in also `name`, `member`, `invite`, `csrf` |
| `GET /api/hacks` | members | every hack with its languages and `atlas`, `texts`, `reviewed`, `ai_marked` |
| `GET /api/p/<hack>/<lang>/status` | members | the same counts for one hack and language; `404` for an unknown pair |

## Protection already in the prototype

Host check, strict Content-Security-Policy without external resources, `HttpOnly` and `SameSite=Lax` cookies (`Secure` outside a local server), CSRF token plus Origin check for writes, one-time OAuth state with expiry, rate limits on the login routes, hashed session tokens, session expiry. Task 18 extends this to votes and suggestions.

## Tests

`tests/test_hosted.py` fakes Discord's three answers, so no test touches the network: config rules, scopes and state cookie, member and non-member login, missing scopes, wrong, reused and expired state, logout without Origin or CSRF token, host check, base path, static files, rate limit, and that no token is stored in clear.
