"""Atlas v0 coverage interface for ``glyphwerk.bot`` (aligned with #119 / #120).

Emits schema-v0 JSONL records (``run``, ``coverage``, ``evidence``) ready for
``glyphwerk atlas import jsonl`` with zero ROM bytes and zero hard database
coupling.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{8,64}$")


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class AtlasRunRecord:
    """Maps 1:1 to Atlas v0 ``run`` table (``kind`` = ``'bot'`` or ``'tester'``)."""

    rom_sha256: str
    label: str
    profile_id: str
    started_at: str
    finished_at: str | None = None
    kind: str = "bot"

    def __post_init__(self) -> None:
        if not _HEX_SHA_RE.fullmatch(self.rom_sha256):
            raise ValueError(f"rom_sha256 must be 8..64 hex chars, got {self.rom_sha256!r}")
        if self.kind not in ("bot", "tester"):
            raise ValueError(f"Invalid Atlas run kind: {self.kind!r}")
        if not self.label.strip():
            raise ValueError("Atlas run label must not be empty")


@dataclass(frozen=True)
class CoverageSighting:
    """Maps 1:1 to Atlas v0 ``coverage`` table (first sighting per ``(run, address)``).

    ``text_key`` stays on the bot side (logs, metrics); the atlas links the sighting to its text through
    the address, so it is not written into the JSON line."""

    address: int
    seen_at: str
    map_key: str = ""
    text_key: str | None = None

    def __post_init__(self) -> None:
        if self.address < 0 or self.address > 0x0FFFFFFF:
            raise ValueError(f"ROM text offset out of range: {self.address:#x}")


class AtlasCoverageSink(Protocol):
    """Abstract sink so ``glyphwerk.bot`` can write JSONL files or direct Atlas rows."""

    def write_run(
        self,
        run: AtlasRunRecord,
        sightings: Iterable[CoverageSighting],
        *,
        catalog_total: int | None = None,
        crashes: int = 0,
        evidence_ref: str = "",
    ) -> dict[str, Any]:
        ...


def build_atlas_jsonl_rows(
    run: AtlasRunRecord,
    sightings: Iterable[CoverageSighting],
    *,
    catalog_total: int | None = None,
    crashes: int = 0,
    evidence_ref: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build deduplicated Atlas v0 JSONL rows (``run``, ``coverage``, ``evidence``) + metrics."""
    rows: list[dict[str, Any]] = [
        {
            "table": "run",
            "rom": run.rom_sha256,
            "kind": run.kind,
            "label": run.label,
            "started_at": run.started_at,
            "finished_at": run.finished_at or _utc_now(),
        }
    ]
    seen_addrs: dict[int, CoverageSighting] = {}
    for s in sightings:
        if s.address not in seen_addrs:
            seen_addrs[s.address] = s

    for addr in sorted(seen_addrs):
        s = seen_addrs[addr]
        # Readable references as ``atlas import jsonl`` resolves them: ``run`` is the run label and
        # ``text_address`` links the sighting to the text at that address (``text_id``) when one exists.
        rows.append({
            "table": "coverage",
            "rom": run.rom_sha256,
            "run": run.label,
            "text_address": f"0x{addr:X}",
            "seen_at": s.seen_at,
            "map_key": s.map_key or None,
        })

    unique_seen = len(seen_addrs)
    pct = round(100.0 * unique_seen / catalog_total, 2) if (catalog_total and catalog_total > 0) else None
    summary_parts = [f"profile={run.profile_id}", f"seen={unique_seen}"]
    if catalog_total:
        summary_parts.append(f"catalog={catalog_total}")
    if pct is not None:
        summary_parts.append(f"pct={pct:.2f}%")
    summary_parts.append(f"crashes={crashes}")

    rows.append(
        {
            "table": "evidence",
            "rom": run.rom_sha256,
            "kind": "crash" if crashes > 0 else "bot",
            "result": "red" if crashes > 0 else "green",
            "summary": " ".join(summary_parts),
            "ref": evidence_ref or run.label,
            "created_at": run.finished_at or _utc_now(),
        }
    )

    metrics = {
        "profile_id": run.profile_id,
        "rom_sha256": run.rom_sha256,
        "run_label": run.label,
        "unique_addresses_seen": unique_seen,
        "catalog_total": catalog_total,
        "coverage_pct": pct,
        "crashes": crashes,
        "jsonl_rows": len(rows),
    }
    return rows, metrics


def export_coverage_jsonl(
    out_path: str | Path,
    run: AtlasRunRecord,
    sightings: Iterable[CoverageSighting],
    *,
    catalog_total: int | None = None,
    crashes: int = 0,
    evidence_ref: str = "",
) -> dict[str, Any]:
    """Write Atlas v0 JSONL rows to ``out_path`` (UTF-8, LF) and return coverage metrics."""
    rows, metrics = build_atlas_jsonl_rows(
        run,
        sightings,
        catalog_total=catalog_total,
        crashes=crashes,
        evidence_ref=evidence_ref,
    )
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    metrics["output_path"] = str(target)
    return metrics


class JsonlAtlasSink:
    """File-backed ``AtlasCoverageSink`` ready for ``glyphwerk atlas import jsonl``."""

    def __init__(self, out_dir: str | Path) -> None:
        self.out_dir = Path(out_dir)

    def write_run(
        self,
        run: AtlasRunRecord,
        sightings: Iterable[CoverageSighting],
        *,
        catalog_total: int | None = None,
        crashes: int = 0,
        evidence_ref: str = "",
    ) -> dict[str, Any]:
        safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", run.label).strip("_") or "bot_run"
        out_file = self.out_dir / f"{safe_label}.atlas.jsonl"
        return export_coverage_jsonl(
            out_file,
            run,
            sightings,
            catalog_total=catalog_total,
            crashes=crashes,
            evidence_ref=evidence_ref,
        )
