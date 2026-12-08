"""Append-only SQLite WAL learning journal with automatic loop-blocking.

Generalises the Spielwerk learning journal for any GBA ROM hack profile:
- Tracks generic ``progress_var`` / ``progress_value`` (no hard-coded game vars).
- Enforces append-only history via SQLite BEFORE UPDATE/DELETE triggers.
- Validates strict technical IDs so game dialogue or ROM bytes never enter the DB.
- Automatically blocks actions that fail ``block_threshold`` consecutive times on
  the same ``(profile_id, map_key, action_kind, action_id)``.
"""
from __future__ import annotations

import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

VALID_ACTION_KINDS = frozenset({"warp", "npc", "trigger", "skill", "battle", "explore", "fallback"})
VALID_OUTCOMES = frozenset({"progress", "partial", "stall", "defeat", "error", "blocked"})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,80}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    run_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    rom_sha256 TEXT NOT NULL,
    map_key TEXT NOT NULL,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    progress_var TEXT NOT NULL,
    progress_before INTEGER NOT NULL,
    progress_after INTEGER NOT NULL,
    action_kind TEXT NOT NULL,
    action_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    target_map_key TEXT NOT NULL DEFAULT '',
    new_texts INTEGER NOT NULL DEFAULT 0,
    new_map INTEGER NOT NULL DEFAULT 0,
    reward REAL NOT NULL DEFAULT 0.0,
    duration_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_bj_lookup
    ON bot_journal(profile_id, map_key, action_kind, action_id);
CREATE INDEX IF NOT EXISTS ix_bj_profile_time
    ON bot_journal(profile_id, recorded_at);

CREATE TRIGGER IF NOT EXISTS trg_bj_no_update
BEFORE UPDATE ON bot_journal
BEGIN
    SELECT RAISE(ABORT, 'bot_journal is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_bj_no_delete
BEFORE DELETE ON bot_journal
BEGIN
    SELECT RAISE(ABORT, 'bot_journal is append-only');
END;

CREATE TABLE IF NOT EXISTS bot_loop_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blocked_at TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    map_key TEXT NOT NULL,
    action_kind TEXT NOT NULL,
    action_id TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    successes INTEGER NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE(profile_id, map_key, action_kind, action_id)
);
"""


def _validate_id(value: str, field_name: str) -> str:
    cleaned = str(value or "").strip()
    if not _SAFE_ID_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid technical ID for {field_name}: {cleaned!r}")
    return cleaned


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class AttemptRecord:
    """One recorded action attempt (IDs and numbers only, never game text)."""

    run_id: str
    profile_id: str
    rom_sha256: str
    map_key: str
    x: int
    y: int
    progress_var: str
    progress_before: int
    progress_after: int
    action_kind: str
    action_id: str
    outcome: str
    target_map_key: str = ""
    new_texts: int = 0
    new_map: bool = False
    reward: float = 0.0
    duration_ms: int = 0
    recorded_at: str | None = None

    def __post_init__(self) -> None:
        _validate_id(self.run_id, "run_id")
        _validate_id(self.profile_id, "profile_id")
        _validate_id(self.rom_sha256, "rom_sha256")
        _validate_id(self.map_key, "map_key")
        _validate_id(self.progress_var, "progress_var")
        _validate_id(self.action_id, "action_id")
        if self.target_map_key:
            _validate_id(self.target_map_key, "target_map_key")
        if self.action_kind not in VALID_ACTION_KINDS:
            raise ValueError(f"Unknown action_kind {self.action_kind!r}")
        if self.outcome not in VALID_OUTCOMES:
            raise ValueError(f"Unknown outcome {self.outcome!r}")
        if self.new_texts < 0 or self.duration_ms < 0:
            raise ValueError("new_texts and duration_ms must be non-negative")


@dataclass(frozen=True)
class LoopBlock:
    """An automatically blocked action on a specific profile + map."""

    profile_id: str
    map_key: str
    action_kind: str
    action_id: str
    attempts: int
    successes: int
    reason: str
    blocked_at: str


class LearningJournal:
    """Append-only SQLite WAL journal + deterministic loop blocker."""

    def __init__(self, db_path: str | Path, *, block_threshold: int = 3) -> None:
        if block_threshold < 1:
            raise ValueError("block_threshold must be >= 1")
        self.db_path = Path(db_path)
        self.block_threshold = int(block_threshold)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    def record(self, attempt: AttemptRecord) -> tuple[int, LoopBlock | None]:
        """Append ``attempt`` and evaluate auto-blocking on zero-success loops."""
        ts = attempt.recorded_at or _utc_now()
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT INTO bot_journal (
                    recorded_at, run_id, profile_id, rom_sha256, map_key, x, y,
                    progress_var, progress_before, progress_after, action_kind,
                    action_id, outcome, target_map_key, new_texts, new_map,
                    reward, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    attempt.run_id,
                    attempt.profile_id,
                    attempt.rom_sha256,
                    attempt.map_key,
                    int(attempt.x),
                    int(attempt.y),
                    attempt.progress_var,
                    int(attempt.progress_before),
                    int(attempt.progress_after),
                    attempt.action_kind,
                    attempt.action_id,
                    attempt.outcome,
                    attempt.target_map_key,
                    int(attempt.new_texts),
                    1 if attempt.new_map else 0,
                    float(attempt.reward),
                    int(attempt.duration_ms),
                ),
            )
            row_id = int(cur.lastrowid or 0)
            block = self._maybe_block(conn, attempt, ts)
            conn.commit()
            return row_id, block

    def _maybe_block(self, conn: sqlite3.Connection, attempt: AttemptRecord, ts: str) -> LoopBlock | None:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS attempts,
                SUM(CASE WHEN outcome IN ('progress', 'partial')
                          OR progress_after > progress_before
                          OR new_texts > 0
                          OR new_map = 1 THEN 1 ELSE 0 END) AS successes
            FROM bot_journal
            WHERE profile_id = ? AND map_key = ? AND action_kind = ? AND action_id = ?
            """,
            (attempt.profile_id, attempt.map_key, attempt.action_kind, attempt.action_id),
        ).fetchone()
        attempts = int(row["attempts"] or 0)
        successes = int(row["successes"] or 0)
        if attempts >= self.block_threshold and successes == 0:
            reason = f"0_successes_after_{attempts}_attempts"
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO bot_loop_blocks
                    (blocked_at, profile_id, map_key, action_kind, action_id, attempts, successes, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, attempt.profile_id, attempt.map_key, attempt.action_kind, attempt.action_id, attempts, successes, reason),
            )
            if cur.rowcount == 1:
                return LoopBlock(
                    profile_id=attempt.profile_id,
                    map_key=attempt.map_key,
                    action_kind=attempt.action_kind,
                    action_id=attempt.action_id,
                    attempts=attempts,
                    successes=successes,
                    reason=reason,
                    blocked_at=ts,
                )
        return None

    def is_blocked(self, profile_id: str, map_key: str, action_kind: str, action_id: str) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT 1 FROM bot_loop_blocks
                WHERE profile_id = ? AND map_key = ? AND action_kind = ? AND action_id = ?
                """,
                (profile_id, map_key, action_kind, action_id),
            ).fetchone()
            return row is not None

    def blocked_actions(self, profile_id: str, map_key: str | None = None) -> list[LoopBlock]:
        with closing(self._connect()) as conn:
            if map_key is None:
                rows = conn.execute(
                    "SELECT * FROM bot_loop_blocks WHERE profile_id = ? ORDER BY id",
                    (profile_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM bot_loop_blocks WHERE profile_id = ? AND map_key = ? ORDER BY id",
                    (profile_id, map_key),
                ).fetchall()
            return [
                LoopBlock(
                    profile_id=r["profile_id"],
                    map_key=r["map_key"],
                    action_kind=r["action_kind"],
                    action_id=r["action_id"],
                    attempts=int(r["attempts"]),
                    successes=int(r["successes"]),
                    reason=r["reason"],
                    blocked_at=r["blocked_at"],
                )
                for r in rows
            ]

    def action_ucb_score(
        self,
        profile_id: str,
        map_key: str,
        action_kind: str,
        action_id: str,
        *,
        exploration: float = 1.25,
    ) -> float:
        """UCB1 score for ``(action_kind, action_id)`` on ``map_key``."""
        if self.is_blocked(profile_id, map_key, action_kind, action_id):
            return float("-inf")
        with closing(self._connect()) as conn:
            total_row = conn.execute(
                "SELECT COUNT(*) AS n FROM bot_journal WHERE profile_id = ? AND map_key = ?",
                (profile_id, map_key),
            ).fetchone()
            total = max(1, int(total_row["n"] or 0))
            act_row = conn.execute(
                """
                SELECT COUNT(*) AS n, AVG(reward) AS mean_reward
                FROM bot_journal
                WHERE profile_id = ? AND map_key = ? AND action_kind = ? AND action_id = ?
                """,
                (profile_id, map_key, action_kind, action_id),
            ).fetchone()
            n = int(act_row["n"] or 0)
            if n == 0:
                return float("inf")
            mean_reward = float(act_row["mean_reward"] or 0.0)
            return mean_reward + exploration * math.sqrt(math.log(total + 1.0) / n)

    def summary(self, profile_id: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS attempts,
                    SUM(CASE WHEN outcome IN ('progress', 'partial') THEN 1 ELSE 0 END) AS successes,
                    COUNT(DISTINCT map_key) AS maps,
                    MAX(progress_after) AS max_progress,
                    SUM(new_texts) AS total_new_texts
                FROM bot_journal
                WHERE profile_id = ?
                """,
                (profile_id,),
            ).fetchone()
            blocks = conn.execute(
                "SELECT COUNT(*) AS n FROM bot_loop_blocks WHERE profile_id = ?",
                (profile_id,),
            ).fetchone()
            return {
                "profile_id": profile_id,
                "attempts": int(row["attempts"] or 0),
                "successes": int(row["successes"] or 0),
                "maps": int(row["maps"] or 0),
                "max_progress": int(row["max_progress"] or 0),
                "total_new_texts": int(row["total_new_texts"] or 0),
                "blocked_loops": int(blocks["n"] or 0),
            }
