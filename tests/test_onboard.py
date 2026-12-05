"""Tests for structural ROM-hack onboarding and its count-only report."""
from __future__ import annotations

import hashlib
import json

import pytest

from glyphwerk.cli import main
from glyphwerk.demo_data import build_synthetic_rom
from glyphwerk.onboard import draft_profile
from glyphwerk.profile import GameProfile


def _synthetic_hack() -> bytes:
    layout = build_synthetic_rom()
    layout.rom[0xAC:0xB0] = b"GLYP"
    return bytes(layout.rom)


def test_draft_profile_is_planning_and_report_has_only_structural_counts() -> None:
    rom = _synthetic_hack()
    result = draft_profile(
        rom,
        profile_id="synthetic_glyp_draft",
        title="Synthetic GLYP draft",
        min_run_bytes=64,
    )

    profile = GameProfile.from_dict(result.profile)
    assert profile.profile_id == "synthetic_glyp_draft"
    assert profile.status == "planning"
    assert profile.rom_game_code == "GLYP"
    assert profile.strcpy_addr is None
    assert profile.font_widths_table is None
    assert profile.script_banks == ()
    assert profile.windows == {}
    assert profile.wram_bpre == {}
    assert profile.min_run_bytes == 64
    assert profile.rom_max_size == 0x01000000
    assert profile.reserved_ranges == ((0, 0x200),)
    with pytest.raises(ValueError, match="planning profile"):
        profile.require_verified_rom(rom)

    report = result.report
    assert report["rom"]["size_bytes"] == len(rom)
    assert report["rom"]["game_code"] == "GLYP"
    assert report["rom"]["sha256"] == hashlib.sha256(rom).hexdigest()
    assert report["free_space"]["runs"] >= 1
    assert report["free_space"]["total_bytes"] >= 0x2000
    assert report["lz77"]["valid_streams"] >= 1
    assert report["lz77"]["referenced_valid_streams"] >= 1
    assert report["pcs_candidates"]["candidates"] >= 1
    assert report["pointers"]["aligned_rom_words"] > 0
    assert report["pointers"]["header_words"] >= 1
    assert report["pointers"]["xse_loadpointer_candidates"] >= 1
    assert report["remaining_manual_fields"] == [
        "strcpy_addr",
        "font_widths_table",
        "script_banks",
        "windows",
        "wram_bpre",
    ]

    rendered = json.dumps(report)
    assert "0x" not in rendered
    for sample_text in ("CHERI", "ORAN", "Hello", "Go back now", "Prev"):
        assert sample_text not in rendered


def test_draft_profile_rejects_mutated_game_code_after_promotion() -> None:
    rom = _synthetic_hack()
    result = draft_profile(rom, profile_id="synthetic_glyp_draft", title="Synthetic GLYP draft")

    promoted = GameProfile.from_dict({**result.profile, "status": "verified"})
    promoted.require_verified_rom(rom)

    mutated = GameProfile.from_dict(
        {**result.profile, "status": "verified", "rom_game_code": "ZZZZ"}
    )
    with pytest.raises(ValueError, match="game code"):
        mutated.require_verified_rom(rom)


def test_draft_profile_validates_inputs() -> None:
    rom = _synthetic_hack()
    with pytest.raises(ValueError, match="profile_id"):
        draft_profile(rom, profile_id="not a profile id", title="bad")
    with pytest.raises(ValueError, match="min_run_bytes"):
        draft_profile(rom, profile_id="synthetic_draft", title="bad", min_run_bytes=0)
    with pytest.raises(ValueError, match="empty"):
        draft_profile(b"", profile_id="synthetic_draft", title="empty")


def test_onboard_cli_writes_profile_and_report_and_needs_force_to_overwrite(tmp_path) -> None:
    rom_path = tmp_path / "synthetic_hack.gba"
    rom_path.write_bytes(_synthetic_hack())
    out = tmp_path / "draft.json"
    report = tmp_path / "report.json"

    argv = [
        "onboard",
        "--rom", str(rom_path),
        "--out", str(out),
        "--report", str(report),
        "--profile-id", "synthetic_glyp_draft",
        "--title", "Synthetic GLYP draft",
    ]
    assert main(argv) == 0
    assert out.is_file() and report.is_file()
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "planning"
    assert json.loads(report.read_text(encoding="utf-8"))["kind"] == "glyphwerk-rom-onboarding"

    out_before = out.read_text(encoding="utf-8")
    report_before = report.read_text(encoding="utf-8")
    assert main(argv) == 2
    assert out.read_text(encoding="utf-8") == out_before
    assert report.read_text(encoding="utf-8") == report_before

    forced = argv + ["--force", "--title", "Forced draft"]
    assert main(forced) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["title"] == "Forced draft"


def test_onboard_cli_rejects_same_output_and_report_path(tmp_path) -> None:
    rom_path = tmp_path / "synthetic_hack.gba"
    rom_path.write_bytes(_synthetic_hack())
    target = tmp_path / "same.json"
    rc = main([
        "onboard",
        "--rom", str(rom_path),
        "--out", str(target),
        "--report", str(target),
    ])
    assert rc == 2
    assert not target.exists()
