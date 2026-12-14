"""Synthetic tests for glyphwerk.bot.phase_check."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from glyphwerk.bot.journal import AttemptRecord, LearningJournal
from glyphwerk.bot.phase_check import (
    LedgerError,
    check_phases,
    load_ledger_from_journal,
    load_ledger_jsonl,
    render_phase_report_markdown,
    report_to_dict,
)
from glyphwerk.bot.phase_check import main as phase_cli_main


def test_healthy_progression_is_green(tmp_path: Path) -> None:
    jsonl = tmp_path / "runs.jsonl"
    rows = [
        {"run_id": "r1", "story_value": 10, "story_after": 10, "map_key": "3.1", "x": 4, "y": 5, "action_kind": "npc", "action_id": "npc_1", "outcome": "partial", "new_texts": 3, "frames": 600},
        {"run_id": "r1", "story_value": 10, "story_after": 11, "map_key": "3.1", "x": 4, "y": 6, "action_kind": "warp", "action_id": "door_0", "outcome": "progress", "new_texts": 1, "frames": 300},
        {"run_id": "r1", "story_value": 11, "story_after": 12, "map_key": "3.2", "x": 8, "y": 2, "action_kind": "trigger", "action_id": "trig_0", "outcome": "progress", "new_texts": 4, "frames": 900},
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    steps = load_ledger_jsonl(jsonl)
    rep = check_phases(steps, expected_phases=[10, 11, 12])
    assert rep.verdict == "GREEN"
    assert rep.total_steps == 3
    assert rep.total_new_texts == 8
    assert [p.phase for p in rep.phases] == [10, 11, 12]
    assert not rep.findings

    md = render_phase_report_markdown(rep)
    assert "Playtest Phase Check: GREEN" in md
    d = report_to_dict(rep)
    assert d["verdict"] == "GREEN"


def test_stall_regression_and_missing_phase_detected() -> None:
    rows = [
        {"run_id": "r2", "phase_before": 20, "phase_after": 20, "map_key": "7.4", "x": 10, "y": 10, "action_id": "wall_bump", "outcome": "stall", "new_texts": 0}
        for _ in range(6)
    ]
    rows.append(
        {"run_id": "r2", "phase_before": 20, "phase_after": 19, "map_key": "7.4", "x": 10, "y": 11, "action_id": "bad_warp", "outcome": "stall", "new_texts": 0}
    )

    rep = check_phases(rows, stall_threshold=5, warn_stall_threshold=3, expected_phases=[20, 21])
    assert rep.verdict == "RED"
    codes = {f.code for f in rep.findings}
    assert "stall" in codes
    assert "regression" in codes
    assert "missing_phase" in codes


def test_hygiene_rejects_raw_dialogue_or_unsafe_ids() -> None:
    with pytest.raises(LedgerError, match="Forbidden raw payload keys"):
        check_phases([{"run_id": "r1", "story_value": 1, "dialogue": "Secret game text"}])

    with pytest.raises(LedgerError, match="Unsafe or invalid technical identifier"):
        check_phases([{"run_id": "r1", "story_value": 1, "action_id": "npc speaks spaces and quotes!"}])


def test_bot_journal_sqlite_adapter_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "journal.db"
    journal = LearningJournal(db_path)
    rom_sha = "a" * 64
    journal.record(
        AttemptRecord(
            run_id="run_a",
            profile_id="synthetic_bpre",
            rom_sha256=rom_sha,
            map_key="1.0",
            x=2,
            y=3,
            progress_var="story_main",
            progress_before=1,
            progress_after=2,
            action_kind="npc",
            action_id="elder_0",
            outcome="progress",
            new_texts=2,
            duration_ms=150,
        )
    )

    steps = load_ledger_from_journal(db_path, profile_id="synthetic_bpre")
    assert len(steps) == 1
    assert steps[0].phase_before == 1
    assert steps[0].phase_after == 2

    rc = phase_cli_main([str(db_path), "--expected-phases", "1,2", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "GREEN"


def test_invalid_integer_fields_raise_ledger_error() -> None:
    with pytest.raises(LedgerError, match="Invalid integer value in story_value"):
        check_phases([{"run_id": "r1", "story_value": "not_an_int"}])

    with pytest.raises(LedgerError, match="Invalid integer value in frames"):
        check_phases([{"run_id": "r1", "story_value": 1, "frames": True}])


def test_cli_returns_exit_2_on_ledger_error_and_supports_warn_threshold(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"run_id": "r1", "story_value": 1, "dialogue": "leak"}\n', encoding="utf-8")
    rc = phase_cli_main([str(bad)])
    assert rc == 2
    assert "Forbidden raw payload keys" in capsys.readouterr().err

    warn_file = tmp_path / "warn.jsonl"
    warn_file.write_text(
        "\n".join(
            [
                '{"run_id":"ref1","phase_before":5,"phase_after":5,"map_key":"2.0","x":1,"y":1,"action_id":"a0","outcome":"stall","new_texts":0,"frames":60}',
                '{"run_id":"ref1","phase_before":5,"phase_after":5,"map_key":"2.0","x":1,"y":2,"action_id":"a1","outcome":"stall","new_texts":0,"frames":60}',
                '{"run_id":"ref1","phase_before":5,"phase_after":6,"map_key":"2.0","x":1,"y":3,"action_id":"a2","outcome":"progress","new_texts":2,"frames":120}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    rc_warn = phase_cli_main([str(warn_file), "--stall-threshold", "5", "--warn-stall-threshold", "2", "--format", "json"])
    assert rc_warn == 0
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "YELLOW"
    assert out["phases"][0]["frames"] == 240
    assert out["phases"][0]["max_consecutive_stalls"] == 2


def test_journal_loader_enforces_token_hygiene(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "unsafe.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE bot_journal (id INTEGER PRIMARY KEY, profile_id TEXT, run_id TEXT, "
            "progress_before INTEGER, progress_after INTEGER, map_key TEXT, x INTEGER, y INTEGER, "
            "action_kind TEXT, action_id TEXT, outcome TEXT, new_texts INTEGER, duration_ms INTEGER)"
        )
        conn.execute(
            "INSERT INTO bot_journal VALUES (1, 'p', 'run_bad', 1, 1, '1.0', 0, 0, 'npc', 'unsafe spaces!', 'stall', 0, 10)"
        )
        conn.commit()
    with pytest.raises(LedgerError, match="Unsafe or invalid technical identifier"):
        load_ledger_from_journal(db_path)
