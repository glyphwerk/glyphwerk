"""Deterministic playtest phase analyzer and stall detector.

Ingests JSONL playtest streams (for example ``runs.jsonl`` / ``milestones.jsonl``) or
:class:`~glyphwerk.bot.journal.BotJournal` SQLite databases, groups runtime
steps by story phase (``story_value`` / ``progress_before``), detects stalls,
regressions, runtime errors, and unreached expected phases, and produces a
deterministic JSON + Markdown QA report.

Never stores or accepts raw game dialogue or ROM bytes.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,80}$")
_FORBIDDEN_KEYS = frozenset({"dialogue", "raw_text", "rom_bytes", "savestate_bytes"})


class LedgerError(ValueError):
    """Raised when a playtest ledger row violates schema or hygiene rules."""


@dataclass(frozen=True)
class LedgerStep:
    run_id: str
    phase_before: int
    phase_after: int
    map_key: str
    x: int
    y: int
    action_kind: str
    action_id: str
    outcome: str
    new_texts: int = 0
    frames: int = 0
    duration_ms: int = 0


@dataclass(frozen=True)
class PhaseStats:
    phase: int
    steps: int
    frames: int
    duration_ms: int
    unique_maps: tuple[str, ...]
    new_texts: int
    advances: int
    errors: int
    max_consecutive_stalls: int
    status: str  # "GREEN" | "YELLOW" | "RED"


@dataclass(frozen=True)
class PhaseFinding:
    severity: str  # "RED" | "YELLOW"
    code: str  # "stall" | "regression" | "runtime_error" | "missing_phase"
    phase: int
    map_key: str
    x: int
    y: int
    action_id: str
    message: str


@dataclass(frozen=True)
class PhaseCheckReport:
    verdict: str  # "GREEN" | "YELLOW" | "RED"
    total_steps: int
    total_new_texts: int
    phases: tuple[PhaseStats, ...]
    findings: tuple[PhaseFinding, ...]


def _check_safe_token(val: object, field: str, *, allow_empty: bool = False) -> str:
    s = str(val if val is not None else "").strip()
    if not s and allow_empty:
        return ""
    if not _SAFE_ID_RE.fullmatch(s):
        raise LedgerError(f"Unsafe or invalid technical identifier in {field}: {val!r}")
    return s


def _parse_int(val: object, field: str, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, bool):
        raise LedgerError(f"Invalid integer value in {field}: {val!r}")
    try:
        return int(val)  # type: ignore[arg-type]
    except (ValueError, TypeError) as exc:
        raise LedgerError(f"Invalid integer value in {field}: {val!r}") from exc


def normalize_ledger_row(row: Mapping[str, object]) -> LedgerStep:
    """Validate and normalize one JSONL / journal playtest step."""
    leaked = _FORBIDDEN_KEYS.intersection(row.keys())
    if leaked:
        raise LedgerError(f"Forbidden raw payload keys in ledger row: {sorted(leaked)}")

    run_id = _check_safe_token(row.get("run_id", "run_0"), "run_id")
    map_key = _check_safe_token(row.get("map_key", "0.0"), "map_key")
    action_kind = _check_safe_token(row.get("action_kind", "explore"), "action_kind")
    action_id = _check_safe_token(row.get("action_id", "step"), "action_id")
    outcome = _check_safe_token(row.get("outcome", "partial"), "outcome")

    if "phase_before" in row or "progress_before" in row:
        raw_before = row.get("phase_before", row.get("progress_before", 0))
        p_before = _parse_int(raw_before, "phase_before", 0)
        raw_after = row.get("phase_after", row.get("progress_after", p_before))
        p_after = _parse_int(raw_after, "phase_after", p_before)
    else:
        sv = _parse_int(row.get("story_value", 0), "story_value", 0)
        p_before = sv
        p_after = _parse_int(row.get("story_after", sv), "story_after", sv)

    return LedgerStep(
        run_id=run_id,
        phase_before=p_before,
        phase_after=p_after,
        map_key=map_key,
        x=_parse_int(row.get("x", 0), "x", 0),
        y=_parse_int(row.get("y", 0), "y", 0),
        action_kind=action_kind,
        action_id=action_id,
        outcome=outcome,
        new_texts=max(0, _parse_int(row.get("new_texts", 0), "new_texts", 0)),
        frames=max(0, _parse_int(row.get("frames", 0), "frames", 0)),
        duration_ms=max(0, _parse_int(row.get("duration_ms", 0), "duration_ms", 0)),
    )


def load_ledger_jsonl(paths: str | Path | Sequence[str | Path]) -> list[LedgerStep]:
    """Load and validate playtest steps from one or more JSONL files."""
    file_list = [Path(paths)] if isinstance(paths, (str, Path)) else [Path(p) for p in paths]
    steps: list[LedgerStep] = []
    for path in file_list:
        for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise LedgerError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
            if not isinstance(obj, Mapping):
                raise LedgerError(f"{path}:{lineno}: expected JSON object")
            steps.append(normalize_ledger_row(obj))
    return steps


def load_ledger_from_journal(db_path: str | Path, *, profile_id: str | None = None) -> list[LedgerStep]:
    """Read playtest steps directly from a :class:`~glyphwerk.bot.journal.BotJournal` SQLite DB."""
    query = (
        "SELECT run_id, progress_before, progress_after, map_key, x, y, "
        "action_kind, action_id, outcome, new_texts, duration_ms "
        "FROM bot_journal"
    )
    params: tuple[object, ...] = ()
    if profile_id is not None:
        query += " WHERE profile_id = ?"
        params = (profile_id,)
    query += " ORDER BY id ASC"

    with closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute(query, params).fetchall()
    return [
        normalize_ledger_row(
            {
                "run_id": r[0],
                "progress_before": r[1],
                "progress_after": r[2],
                "map_key": r[3],
                "x": r[4],
                "y": r[5],
                "action_kind": r[6],
                "action_id": r[7],
                "outcome": r[8],
                "new_texts": r[9],
                "frames": 0,
                "duration_ms": r[10],
            }
        )
        for r in rows
    ]


def check_phases(
    steps: Iterable[LedgerStep | Mapping[str, object]],
    *,
    stall_threshold: int = 8,
    warn_stall_threshold: int = 4,
    expected_phases: Iterable[int] | None = None,
) -> PhaseCheckReport:
    """Analyze playtest steps per story phase and detect stalls, regressions, and errors."""
    if stall_threshold < 1 or warn_stall_threshold < 1:
        raise ValueError("Stall thresholds must be >= 1")

    norm_steps = [s if isinstance(s, LedgerStep) else normalize_ledger_row(s) for s in steps]

    by_phase: dict[int, list[LedgerStep]] = {}
    findings: list[PhaseFinding] = []

    for st in norm_steps:
        by_phase.setdefault(st.phase_before, []).append(st)
        if st.phase_after > st.phase_before:
            by_phase.setdefault(st.phase_after, [])

        if st.phase_after < st.phase_before:
            findings.append(
                PhaseFinding(
                    severity="RED",
                    code="regression",
                    phase=st.phase_before,
                    map_key=st.map_key,
                    x=st.x,
                    y=st.y,
                    action_id=st.action_id,
                    message=f"Story phase regressed from {st.phase_before} to {st.phase_after}",
                )
            )
        if st.outcome == "error":
            findings.append(
                PhaseFinding(
                    severity="RED",
                    code="runtime_error",
                    phase=st.phase_before,
                    map_key=st.map_key,
                    x=st.x,
                    y=st.y,
                    action_id=st.action_id,
                    message=f"Runtime error on {st.map_key} ({st.x},{st.y}) during {st.action_id}",
                )
            )

    phase_stats: list[PhaseStats] = []
    seen_phases = set(by_phase.keys())

    for phase in sorted(by_phase):
        p_steps = by_phase[phase]
        maps = sorted({s.map_key for s in p_steps})
        new_texts = sum(s.new_texts for s in p_steps)
        frames = sum(s.frames for s in p_steps)
        dur = sum(s.duration_ms for s in p_steps)
        advances = sum(1 for s in p_steps if s.phase_after > s.phase_before)
        errors = sum(1 for s in p_steps if s.outcome == "error")

        cur_stall = 0
        max_stall = 0
        worst_step: LedgerStep | None = None
        for s in p_steps:
            progressed = (s.phase_after > s.phase_before) or (s.new_texts > 0) or (s.outcome == "progress")
            if progressed:
                cur_stall = 0
            else:
                cur_stall += 1
                if cur_stall > max_stall:
                    max_stall = cur_stall
                    worst_step = s

        p_has_regression = any(f.phase == phase and f.code == "regression" for f in findings)
        if errors > 0 or p_has_regression or (max_stall >= stall_threshold and advances == 0):
            p_status = "RED"
        elif max_stall >= warn_stall_threshold:
            p_status = "YELLOW"
        else:
            p_status = "GREEN"

        if worst_step is not None and max_stall >= stall_threshold and advances == 0:
            findings.append(
                PhaseFinding(
                    severity="RED",
                    code="stall",
                    phase=phase,
                    map_key=worst_step.map_key,
                    x=worst_step.x,
                    y=worst_step.y,
                    action_id=worst_step.action_id,
                    message=(
                        f"Phase {phase} stalled for {max_stall} consecutive steps without progress "
                        f"(last at {worst_step.map_key} ({worst_step.x},{worst_step.y}), action={worst_step.action_id})"
                    ),
                )
            )
        elif worst_step is not None and max_stall >= warn_stall_threshold:
            findings.append(
                PhaseFinding(
                    severity="YELLOW",
                    code="stall",
                    phase=phase,
                    map_key=worst_step.map_key,
                    x=worst_step.x,
                    y=worst_step.y,
                    action_id=worst_step.action_id,
                    message=f"Phase {phase} had {max_stall} consecutive dry steps before continuing",
                )
            )

        phase_stats.append(
            PhaseStats(
                phase=phase,
                steps=len(p_steps),
                frames=frames,
                duration_ms=dur,
                unique_maps=tuple(maps),
                new_texts=new_texts,
                advances=advances,
                errors=errors,
                max_consecutive_stalls=max_stall,
                status=p_status,
            )
        )

    if expected_phases is not None:
        for req in sorted(set(expected_phases)):
            if req not in seen_phases:
                findings.append(
                    PhaseFinding(
                        severity="RED",
                        code="missing_phase",
                        phase=req,
                        map_key="-",
                        x=0,
                        y=0,
                        action_id="-",
                        message=f"Expected story phase {req} was never reached",
                    )
                )

    if any(f.severity == "RED" for f in findings):
        verdict = "RED"
    elif any(f.severity == "YELLOW" for f in findings):
        verdict = "YELLOW"
    else:
        verdict = "GREEN"

    return PhaseCheckReport(
        verdict=verdict,
        total_steps=len(norm_steps),
        total_new_texts=sum(s.new_texts for s in norm_steps),
        phases=tuple(phase_stats),
        findings=tuple(findings),
    )


def report_to_dict(report: PhaseCheckReport) -> dict[str, object]:
    """Serialize a :class:`PhaseCheckReport` into a JSON-compatible dictionary."""
    return {
        "verdict": report.verdict,
        "total_steps": report.total_steps,
        "total_new_texts": report.total_new_texts,
        "phases": [asdict(p) for p in report.phases],
        "findings": [asdict(f) for f in report.findings],
    }


def render_phase_report_markdown(report: PhaseCheckReport) -> str:
    """Format a :class:`PhaseCheckReport` as a concise Markdown summary."""
    lines = [
        f"# Playtest Phase Check: {report.verdict}",
        "",
        f"- **Total steps:** {report.total_steps}",
        f"- **Total new texts seen:** {report.total_new_texts}",
        f"- **Phases observed:** {len(report.phases)}",
        "",
        "## Per-Phase Summary",
        "",
        "| Phase | Status | Steps | Maps | New Texts | Advances | Max Stall |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in report.phases:
        lines.append(
            f"| {p.phase} | {p.status} | {p.steps} | {len(p.unique_maps)} | "
            f"{p.new_texts} | {p.advances} | {p.max_consecutive_stalls} |"
        )
    if report.findings:
        lines.extend(["", "## Findings", ""])
        for f in report.findings:
            lines.append(f"- **[{f.severity}] `{f.code}` (phase {f.phase})**: {f.message}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.bot.phase_check")
    parser.add_argument("inputs", nargs="+", type=Path, help="JSONL ledger file(s) or SQLite BotJournal (.db)")
    parser.add_argument("--stall-threshold", type=int, default=8)
    parser.add_argument("--warn-stall-threshold", type=int, default=4)
    parser.add_argument("--expected-phases", default="", help="Comma-separated expected integer phases")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    all_steps: list[LedgerStep] = []
    try:
        for p in args.inputs:
            if p.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                all_steps.extend(load_ledger_from_journal(p))
            else:
                all_steps.extend(load_ledger_jsonl(p))
        exp = [int(x.strip()) for x in args.expected_phases.split(",") if x.strip()] or None
        rep = check_phases(
            all_steps,
            stall_threshold=args.stall_threshold,
            warn_stall_threshold=args.warn_stall_threshold,
            expected_phases=exp,
        )
    except (LedgerError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(report_to_dict(rep), indent=2))
    else:
        sys.stdout.write(render_phase_report_markdown(rep))
    return 1 if rep.verdict == "RED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
