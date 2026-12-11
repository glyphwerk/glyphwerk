"""The workshop store: accounts, sessions, OAuth states and rate limits (one SQLite file per server).

Only what the access layer needs is kept: the Discord id, a display name, whether the
account was a member of the Discord server at its last login, and when that was. No
e-mail, no avatar, no Discord access token. Session and state tokens are stored as
SHA-256 hashes, so a copy of the file does not log anyone in.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

SESSION_AGE = 7 * 24 * 3600     # membership is checked again at the next login
STATE_AGE = 10 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (
    discord_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    member INTEGER NOT NULL DEFAULT 0,
    last_login INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS session (
    token_hash TEXT PRIMARY KEY,
    discord_id TEXT NOT NULL REFERENCES account(discord_id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_state (
    state_hash TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS request_limit (
    bucket TEXT PRIMARY KEY,
    window_start INTEGER NOT NULL,
    hits INTEGER NOT NULL
);
"""


class RateLimited(Exception):
    pass


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # ``with conn`` only commits; _write also closes, so no handle stays open.
        self._write(lambda conn: conn.executescript(SCHEMA))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _now(self) -> int:
        return int(self.clock())

    def _write(self, work: Callable[[sqlite3.Connection], object]) -> object:
        conn = self._connect()
        try:
            with conn:
                return work(conn)
        finally:
            conn.close()

    # OAuth state: one random value per login attempt, valid for ten minutes, usable once.
    def new_state(self) -> str:
        state = secrets.token_urlsafe(32)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM oauth_state WHERE expires_at <= ?", (now,))
            conn.execute("INSERT INTO oauth_state (state_hash, expires_at) VALUES (?, ?)",
                         (digest(state), now + STATE_AGE))
        self._write(work)
        return state

    def take_state(self, state: str) -> bool:
        now = self._now()

        def work(conn: sqlite3.Connection) -> bool:
            row = conn.execute("SELECT expires_at FROM oauth_state WHERE state_hash = ?",
                               (digest(state),)).fetchone()
            conn.execute("DELETE FROM oauth_state WHERE state_hash = ?", (digest(state),))
            return row is not None and row["expires_at"] > now
        return bool(self._write(work))

    def login(self, discord_id: str, display_name: str, member: bool) -> tuple[str, str]:
        """Record the login and open a session; returns (session token, CSRF token)."""
        token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO account (discord_id, display_name, member, last_login) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(discord_id) DO UPDATE SET display_name = excluded.display_name, "
                "member = excluded.member, last_login = excluded.last_login",
                (discord_id, display_name[:80], int(member), now))
            conn.execute("DELETE FROM session WHERE discord_id = ? OR expires_at <= ?", (discord_id, now))
            conn.execute("INSERT INTO session (token_hash, discord_id, csrf_token, expires_at) VALUES (?, ?, ?, ?)",
                         (digest(token), discord_id, csrf, now + SESSION_AGE))
        self._write(work)
        return token, csrf

    def session(self, token: str) -> dict | None:
        if not 24 <= len(token) <= 128:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT a.discord_id, a.display_name, a.member, s.csrf_token FROM session s "
                "JOIN account a USING (discord_id) WHERE s.token_hash = ? AND s.expires_at > ?",
                (digest(token), self._now())).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def logout(self, token: str) -> None:
        self._write(lambda conn: conn.execute("DELETE FROM session WHERE token_hash = ?", (digest(token),)))

    def limit(self, bucket: str, maximum: int, period: int = 60) -> None:
        """Fixed-window rate limit; raises RateLimited when ``bucket`` is over ``maximum``."""
        now = self._now()
        window = now - now % period

        def work(conn: sqlite3.Connection) -> int:
            conn.execute("DELETE FROM request_limit WHERE window_start < ?", (window - period,))
            return conn.execute(
                "INSERT INTO request_limit (bucket, window_start, hits) VALUES (?, ?, 1) "
                "ON CONFLICT(bucket) DO UPDATE SET window_start = excluded.window_start, "
                "hits = CASE WHEN request_limit.window_start = excluded.window_start "
                "THEN request_limit.hits + 1 ELSE 1 END RETURNING hits",
                (bucket, window)).fetchone()[0]
        if int(self._write(work)) > maximum:
            raise RateLimited("too many requests, please wait a minute")
