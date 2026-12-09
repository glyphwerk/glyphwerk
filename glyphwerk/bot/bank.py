"""Generic Go-Explore state bank and atomic job queue.

Generalises the Spielwerk coordinator bank for any GBA ROM hack profile:
- Deduplicates states by hash or ``(rom_sha256, map_key, flags_hash, progress_key)``.
- Leases jobs atomically (``BEGIN IMMEDIATE``) with configurable TTL and heartbeat.
- Stores only hashes, metadata and local runtime references (never ROMs or savestates in Git).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_LEASE_SEC = 20 * 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS states (
    state_hash TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    rom_sha256 TEXT NOT NULL,
    map_key TEXT NOT NULL,
    flags_hash TEXT NOT NULL DEFAULT '',
    progress_key TEXT NOT NULL DEFAULT '',
    progress_score REAL NOT NULL DEFAULT 0.0,
    visits INTEGER NOT NULL DEFAULT 0,
    parent_hash TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    artifact_ref TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_states_meta
    ON states(rom_sha256, map_key, flags_hash, progress_key);
CREATE INDEX IF NOT EXISTS ix_states_frontier
    ON states(profile_id, rom_sha256, progress_score DESC, visits ASC);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL,
    rom_sha256 TEXT NOT NULL,
    start_hash TEXT NOT NULL REFERENCES states(state_hash),
    target TEXT NOT NULL,
    priority REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'open',
    worker_id TEXT,
    lease_until REAL,
    heartbeat_at REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    finished_at REAL,
    result_json TEXT,
    UNIQUE(rom_sha256, start_hash, target)
);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status, priority DESC, id ASC);

CREATE TABLE IF NOT EXISTS seen_texts (
    rom_sha256 TEXT NOT NULL,
    address INTEGER NOT NULL,
    profile_id TEXT NOT NULL,
    first_job_id INTEGER,
    first_state_hash TEXT,
    seen_at REAL NOT NULL,
    map_key TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(rom_sha256, address)
);
"""


@dataclass(frozen=True)
class StateRecord:
    """One deduplicated Go-Explore cell in the state bank."""

    state_hash: str
    profile_id: str
    rom_sha256: str
    map_key: str
    flags_hash: str
    progress_key: str
    progress_score: float
    visits: int
    parent_hash: str
    source: str
    artifact_ref: str


@dataclass(frozen=True)
class JobRecord:
    """One leased or open exploration job."""

    job_id: int
    profile_id: str
    rom_sha256: str
    start_hash: str
    target: str
    priority: float
    status: str
    worker_id: str | None
    attempts: int
    artifact_ref: str


class StateBank:
    """Profile-agnostic SQLite WAL state bank and Go-Explore job queue."""

    def __init__(self, db_path: str | Path, *, lease_sec: int = DEFAULT_LEASE_SEC) -> None:
        if lease_sec < 1:
            raise ValueError("lease_sec must be >= 1")
        self.db_path = Path(db_path)
        self.lease_sec = int(lease_sec)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=60.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=60000")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)

    @staticmethod
    def hash_bytes(payload: bytes) -> str:
        return hashlib.sha256(payload).hexdigest()[:16]

    def register_state(
        self,
        *,
        state_hash: str,
        profile_id: str,
        rom_sha256: str,
        map_key: str,
        flags_hash: str = "",
        progress_key: str = "",
        progress_score: float = 0.0,
        parent_hash: str = "",
        source: str = "",
        artifact_ref: str = "",
    ) -> tuple[bool, str]:
        """Insert a Go-Explore state cell if neither hash nor metadata signature exists."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    """
                    SELECT state_hash FROM states
                    WHERE state_hash = ?
                       OR (rom_sha256 = ? AND map_key = ? AND flags_hash = ? AND progress_key = ?)
                    """,
                    (state_hash, rom_sha256, map_key, flags_hash, progress_key),
                ).fetchone()
                if existing:
                    conn.execute("COMMIT")
                    return False, str(existing["state_hash"])
                conn.execute(
                    """
                    INSERT INTO states (
                        state_hash, profile_id, rom_sha256, map_key, flags_hash,
                        progress_key, progress_score, visits, parent_hash, source,
                        artifact_ref, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        state_hash,
                        profile_id,
                        rom_sha256,
                        map_key,
                        flags_hash,
                        progress_key,
                        float(progress_score),
                        parent_hash,
                        source,
                        artifact_ref,
                        time.time(),
                    ),
                )
                conn.execute("COMMIT")
                return True, state_hash
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def pick_frontier_state(self, profile_id: str, rom_sha256: str) -> StateRecord | None:
        """Select the highest-value least-visited Go-Explore cell."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM states
                WHERE profile_id = ? AND rom_sha256 = ?
                ORDER BY ((progress_score + 1.0) / (visits + 1.0)) DESC, created_at ASC
                LIMIT 1
                """,
                (profile_id, rom_sha256),
            ).fetchone()
            if not row:
                return None
            return StateRecord(
                state_hash=row["state_hash"],
                profile_id=row["profile_id"],
                rom_sha256=row["rom_sha256"],
                map_key=row["map_key"],
                flags_hash=row["flags_hash"],
                progress_key=row["progress_key"],
                progress_score=float(row["progress_score"]),
                visits=int(row["visits"]),
                parent_hash=row["parent_hash"],
                source=row["source"],
                artifact_ref=row["artifact_ref"],
            )

    def enqueue_job(
        self,
        *,
        profile_id: str,
        rom_sha256: str,
        start_hash: str,
        target: str,
        priority: float = 0.0,
    ) -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO jobs
                    (profile_id, rom_sha256, start_hash, target, priority, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (profile_id, rom_sha256, start_hash, target, float(priority), time.time()),
            )
            return cur.rowcount == 1

    def lease_job(
        self,
        worker_id: str,
        *,
        profile_id: str | None = None,
        now: float | None = None,
    ) -> JobRecord | None:
        """Atomically lease the highest-priority open or expired job."""
        ts = time.time() if now is None else float(now)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                sql = "SELECT id FROM jobs WHERE (status = 'open' OR (status = 'leased' AND lease_until < ?))"
                params: list[Any] = [ts]
                if profile_id is not None:
                    sql += " AND profile_id = ?"
                    params.append(profile_id)
                row = conn.execute(sql + " ORDER BY priority DESC, id ASC LIMIT 1", params).fetchone()
                if not row:
                    conn.execute("COMMIT")
                    return None
                job_id = int(row["id"])
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'leased', worker_id = ?, lease_until = ?, heartbeat_at = ?, attempts = attempts + 1
                    WHERE id = ?
                    """,
                    (worker_id, ts + self.lease_sec, ts, job_id),
                )
                full = conn.execute(
                    """
                    SELECT j.*, COALESCE(s.artifact_ref, '') AS artifact_ref
                    FROM jobs j
                    LEFT JOIN states s ON s.state_hash = j.start_hash
                    WHERE j.id = ?
                    """,
                    (job_id,),
                ).fetchone()
                conn.execute("UPDATE states SET visits = visits + 1 WHERE state_hash = ?", (full["start_hash"],))
                conn.execute("COMMIT")
                return JobRecord(
                    job_id=int(full["id"]),
                    profile_id=full["profile_id"],
                    rom_sha256=full["rom_sha256"],
                    start_hash=full["start_hash"],
                    target=full["target"],
                    priority=float(full["priority"]),
                    status=full["status"],
                    worker_id=full["worker_id"],
                    attempts=int(full["attempts"]),
                    artifact_ref=full["artifact_ref"],
                )
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def heartbeat(self, job_id: int, worker_id: str, *, now: float | None = None) -> bool:
        ts = time.time() if now is None else float(now)
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE jobs SET lease_until = ?, heartbeat_at = ?
                WHERE id = ? AND worker_id = ? AND status = 'leased'
                """,
                (ts + self.lease_sec, ts, int(job_id), worker_id),
            )
            return cur.rowcount == 1

    def complete_job(
        self,
        job_id: int,
        worker_id: str,
        *,
        seen_addresses: list[tuple[int, str]] | None = None,
        summary: dict[str, Any] | None = None,
    ) -> tuple[bool, int]:
        """Complete a leased job (holder-only) and record newly seen text offsets."""
        ts = time.time()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                job = conn.execute("SELECT * FROM jobs WHERE id = ?", (int(job_id),)).fetchone()
                if not job or job["status"] != "leased" or job["worker_id"] != worker_id:
                    conn.execute("COMMIT")
                    return False, 0
                new_count = 0
                for addr, map_key in seen_addresses or ():
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO seen_texts
                            (rom_sha256, address, profile_id, first_job_id, first_state_hash, seen_at, map_key)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (job["rom_sha256"], int(addr), job["profile_id"], int(job_id), job["start_hash"], ts, map_key),
                    )
                    new_count += cur.rowcount
                payload = dict(summary or {})
                payload["seen_texts_total"] = len(seen_addresses or ())
                payload["seen_texts_new"] = new_count
                conn.execute(
                    "UPDATE jobs SET status = 'done', finished_at = ?, result_json = ? WHERE id = ?",
                    (ts, json.dumps(payload, ensure_ascii=False), int(job_id)),
                )
                conn.execute("COMMIT")
                return True, new_count
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def release_job(self, job_id: int, worker_id: str, *, reason: str = "") -> bool:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                UPDATE jobs SET status = 'open', worker_id = NULL, lease_until = NULL, result_json = ?
                WHERE id = ? AND worker_id = ? AND status = 'leased'
                """,
                (json.dumps({"released": reason}, ensure_ascii=False), int(job_id), worker_id),
            )
            return cur.rowcount == 1

    def stats(self, profile_id: str | None = None) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            where = "WHERE profile_id = ?" if profile_id else ""
            args = (profile_id,) if profile_id else ()
            states = conn.execute(f"SELECT COUNT(*) FROM states {where}", args).fetchone()[0]
            seen = conn.execute(f"SELECT COUNT(*) FROM seen_texts {where}", args).fetchone()[0]
            jobs = {
                r["status"]: int(r["n"])
                for r in conn.execute(f"SELECT status, COUNT(*) AS n FROM jobs {where} GROUP BY status", args)
            }
            return {"states": int(states), "seen_texts": int(seen), "jobs": jobs}
