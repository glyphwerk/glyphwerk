"""Tests for ``glyphwerk tour build`` and ``glyphwerk tour delta`` on synthetic ROMs (issue #231)."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from glyphwerk.cli import main
from glyphwerk.codec.pcs import encode
from glyphwerk.profile import GameProfile
from glyphwerk.script.lang import SayStmt, decompile_script
from glyphwerk.tour import (
    build_tour,
    collect_script_texts,
    delta_tour,
    write_tour_outputs,
)

ROM_BASE = 0x08000000
SCRIPT_BANK = (0x0200, 0x0300)
TEXT_A_OFF = 0x0400
TEXT_B_OFF = 0x0500
TEXT_C_OFF = 0x0600
FREE_SPACE_START = 0x0800
ROM_SIZE = 0x1000

SHORT_TEXT = "Hello there, friend!"
LONG_TEXT = (
    "This synthetic dialogue line is deliberately far too wide to fit inside "
    "the standard message box window without overflowing."
)
UPDATED_TEXT = "Updated line."


def _encode(text: str) -> bytes:
    raw, bad = encode(text, terminate=True)
    assert not bad, f"Unexpected unencodable chars: {bad}"
    return raw


def _profile_dict(**tour_overrides) -> dict:
    data = {
        "schema_version": 1,
        "profile_id": "synthetic_tour_test",
        "title": "Synthetic Tour Test Profile",
        "status": "verified",
        "rom_base_addr": f"0x{ROM_BASE:08X}",
        "rom_max_size": ROM_SIZE,
        "header_guard_end": "0x0100",
        "free_space": {
            "fill_byte": "0xFF",
            "min_run_bytes": 64,
            "terminator_guard_bytes": 2,
            "reserved_ranges": [],
        },
        "script_banks": [[f"0x{SCRIPT_BANK[0]:04X}", f"0x{SCRIPT_BANK[1]:04X}"]],
        "windows": {
            "msgbox_standard": {"max_line_px": 208, "max_lines": 2},
            "menu_compact": {"max_line_px": 96, "max_lines": 1},
        },
        "wram_bpre": {
            "save_block_1_ptr": "0x03005008",
            "string_var4_addr": "0x02021D18",
        },
    }
    if tour_overrides:
        data["tour"] = tour_overrides
    return data


def _make_profile(**tour_overrides) -> GameProfile:
    return GameProfile.from_dict(_profile_dict(**tour_overrides))


def _make_synthetic_rom(
    text_a: str = SHORT_TEXT,
    text_b: str = LONG_TEXT,
    *,
    loadpointer_op: int = 0x0F,
    loadpointer_bank: int = 0x00,
    callstd_op: int = 0x09,
    callstd_kind: int = 0x04,
    msgbox_op: int = 0x67,
    use_msgbox_for_b: bool = False,
) -> bytearray:
    rom = bytearray(ROM_SIZE)
    # Place free space (0xFF) at the end of the synthetic ROM.
    rom[FREE_SPACE_START:] = b"\xFF" * (ROM_SIZE - FREE_SPACE_START)

    # Write PCS-encoded texts.
    raw_a = _encode(text_a)
    raw_b = _encode(text_b)
    rom[TEXT_A_OFF : TEXT_A_OFF + len(raw_a)] = raw_a
    rom[TEXT_B_OFF : TEXT_B_OFF + len(raw_b)] = raw_b

    # Script referencing text A via loadpointer + callstd.
    pos = SCRIPT_BANK[0]
    rom[pos] = loadpointer_op
    rom[pos + 1] = loadpointer_bank
    struct.pack_into("<I", rom, pos + 2, ROM_BASE + TEXT_A_OFF)
    rom[pos + 6] = callstd_op
    rom[pos + 7] = callstd_kind
    pos += 8

    # Script referencing text B via either msgbox or loadpointer + callstd.
    if use_msgbox_for_b:
        rom[pos] = msgbox_op
        struct.pack_into("<I", rom, pos + 1, ROM_BASE + TEXT_B_OFF)
        pos += 5
    else:
        rom[pos] = loadpointer_op
        rom[pos + 1] = loadpointer_bank
        struct.pack_into("<I", rom, pos + 2, ROM_BASE + TEXT_B_OFF)
        rom[pos + 6] = callstd_op
        rom[pos + 7] = callstd_kind
        pos += 8

    # End script.
    rom[pos] = 0x02

    # Duplicate reference to text A to verify deduplication by target offset.
    dup = pos + 2
    rom[dup] = loadpointer_op
    rom[dup + 1] = loadpointer_bank
    struct.pack_into("<I", rom, dup + 2, ROM_BASE + TEXT_A_OFF)
    rom[dup + 6] = callstd_op
    rom[dup + 7] = callstd_kind
    rom[dup + 8] = 0x02
    return rom


def test_tour_build_detects_overflow_and_writes_free_space_script():
    rom = bytes(_make_synthetic_rom(use_msgbox_for_b=True))
    profile = _make_profile()

    result = build_tour(rom, profile, out_dir="tour-out")

    assert result.mode == "build"
    assert len(result.entries) == 2
    assert result.overflow_count == 1
    assert result.script_offset is not None
    assert result.script_offset >= FREE_SPACE_START
    assert result.script_offset % 4 == 0
    assert result.script_pointer == ROM_BASE + result.script_offset
    assert result.patched_rom is not None

    by_offset = {entry.offset: entry for entry in result.entries}
    first = by_offset[TEXT_A_OFF]
    second = by_offset[TEXT_B_OFF]

    assert first.text_id == f"text_{TEXT_A_OFF:06X}"
    assert first.pointer == ROM_BASE + TEXT_A_OFF
    assert first.image == f"slots/{first.text_id}.png"
    assert first.overflow is False
    assert first.text == SHORT_TEXT

    assert second.text_id == f"text_{TEXT_B_OFF:06X}"
    assert second.pointer == ROM_BASE + TEXT_B_OFF
    assert second.image == f"slots/{second.text_id}.png"
    assert second.overflow is True
    assert second.overflow_lines
    assert second.kind == "msgbox"

    # The emitted setup script must decompile back cleanly into SayStmt entries.
    program = decompile_script(result.patched_rom, result.script_offset, rom_base=ROM_BASE)
    says = [st for st in program.blocks[0].statements if isinstance(st, SayStmt)]
    assert [st.text for st in says] == [SHORT_TEXT, LONG_TEXT]

    # Bot header reuses glyphwerk.bot.harness format.
    assert 'BOT_OUT = "tour-out/"' in result.bot_header
    assert "save_block_1_ptr = 0x03005008" in result.bot_header
    assert "string_var4_addr = 0x02021D18" in result.bot_header
    assert "BOT_TOUR = {" in result.bot_plan_lua
    assert f'id = "{first.text_id}"' in result.bot_plan_lua
    assert "overflow = true" in result.bot_plan_lua

    # Original ROM regions outside the allocated script stay untouched.
    assert result.patched_rom[:FREE_SPACE_START] == rom[:FREE_SPACE_START]


def test_tour_delta_emits_only_changed_text():
    old_rom = bytes(_make_synthetic_rom())
    new_buf = bytearray(old_rom)
    updated_raw = _encode(UPDATED_TEXT)
    new_buf[TEXT_B_OFF : TEXT_B_OFF + len(updated_raw)] = updated_raw
    new_rom = bytes(new_buf)
    profile = _make_profile()

    result = delta_tour(old_rom, new_rom, profile)

    assert result.mode == "delta"
    assert len(result.entries) == 1
    entry = result.entries[0]
    assert entry.offset == TEXT_B_OFF
    assert entry.pointer == ROM_BASE + TEXT_B_OFF
    assert entry.text == UPDATED_TEXT
    assert entry.overflow is False
    assert entry.change == "modified"
    assert result.script_offset is not None
    assert result.script_offset >= FREE_SPACE_START

    # Identical ROMs produce an empty delta without allocating script space.
    same = delta_tour(old_rom, old_rom, profile)
    assert len(same.entries) == 0
    assert same.script_offset is None
    assert same.patched_rom is None


def test_tour_uses_profile_opcodes_and_min_free_space_offset():
    rom = bytes(
        _make_synthetic_rom(
            loadpointer_op=0x11,
            loadpointer_bank=0x02,
            callstd_op=0x0C,
            callstd_kind=0x07,
            msgbox_op=0x69,
            use_msgbox_for_b=True,
        )
    )
    default_profile = _make_profile()
    assert collect_script_texts(rom, default_profile) == []

    custom_profile = _make_profile(
        loadpointer_opcode="0x11",
        loadpointer_bank="0x02",
        callstd_opcode="0x0C",
        callstd_kind="0x07",
        msgbox_opcode="0x69",
        end_opcode="0x03",
        min_free_space_offset="0x0A00",
    )
    result = build_tour(rom, custom_profile)

    assert len(result.entries) == 2
    assert result.script_offset is not None
    assert result.script_offset >= 0x0A00
    assert result.patched_rom is not None
    script_tail = result.patched_rom[result.script_offset : result.script_offset + result.script_bytes]
    assert script_tail[0:2] == b"\x11\x02"
    assert script_tail[6:8] == b"\x0C\x07"
    assert script_tail[-1] == 0x03


def test_tour_rejects_bad_profile_and_missing_window():
    with pytest.raises(ValueError, match="unknown fields"):
        _make_profile(bogus_key=1)
    with pytest.raises(ValueError, match="0x00..0xFF"):
        _make_profile(msgbox_opcode="0x100")
    with pytest.raises(ValueError, match="0x00..0xFF"):
        _make_profile(callstd_kind=True)

    rom = bytes(_make_synthetic_rom())
    profile = _make_profile()
    with pytest.raises(ValueError, match="not defined"):
        build_tour(rom, profile, window="missing_window")


def test_tour_fails_loudly_when_no_free_space():
    rom = bytearray(_make_synthetic_rom())
    rom[FREE_SPACE_START:] = b"\xAA" * (ROM_SIZE - FREE_SPACE_START)
    profile = _make_profile()
    with pytest.raises(MemoryError):
        build_tour(bytes(rom), profile)


def test_tour_handles_multipage_text_without_false_line_overflow():
    multipage = "Short first line\\nSecond line\\pThird line\\nFourth line"
    rom = bytes(_make_synthetic_rom(text_a=multipage, text_b="Tiny"))
    profile = _make_profile()
    result = build_tour(rom, profile)
    first = {e.offset: e for e in result.entries}[TEXT_A_OFF]
    assert first.overflow is False
    assert len(first.line_widths) == 2
    assert first.line_count == 4


def test_tour_cli_build_and_delta_write_outputs(tmp_path: Path, capsys):
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(_profile_dict()), encoding="utf-8")

    old_rom = _make_synthetic_rom()
    new_rom = bytearray(old_rom)
    raw_c = _encode("Brand new line.")
    new_rom[TEXT_C_OFF : TEXT_C_OFF + len(raw_c)] = raw_c
    # Add a new msgbox pointer in the script bank.
    new_site = SCRIPT_BANK[0] + 0x40
    new_rom[new_site] = 0x67
    struct.pack_into("<I", new_rom, new_site + 1, ROM_BASE + TEXT_C_OFF)

    old_path = tmp_path / "old.gba"
    new_path = tmp_path / "new.gba"
    old_path.write_bytes(bytes(old_rom))
    new_path.write_bytes(bytes(new_rom))

    build_dir = tmp_path / "build_out"
    rc = main(["tour", "build", str(old_path), "--profile", str(profile_path), "--out-dir", str(build_dir)])
    assert rc == 0
    build_summary = json.loads(capsys.readouterr().out)
    assert build_summary["entries"] == 2
    assert build_summary["overflow"] == 1
    assert (build_dir / "slots").is_dir()
    assert (build_dir / "header.lua").is_file()
    assert (build_dir / "tour_plan.lua").is_file()
    assert (build_dir / "tour.gba").is_file()

    table = json.loads((build_dir / "tour.json").read_text(encoding="utf-8"))
    assert len(table["entries"]) == 2
    assert {row["overflow"] for row in table["entries"]} == {False, True}
    tsv_lines = (build_dir / "tour.tsv").read_text(encoding="utf-8").splitlines()
    assert tsv_lines[0].startswith("text_id\tpointer\timage\toverflow\t")
    assert len(tsv_lines) == 3

    delta_dir = tmp_path / "delta_out"
    rc = main([
        "tour", "delta", str(old_path), str(new_path),
        "--profile", str(profile_path),
        "--out-dir", str(delta_dir),
    ])
    assert rc == 0
    delta_summary = json.loads(capsys.readouterr().out)
    assert delta_summary["mode"] == "delta"
    assert delta_summary["entries"] == 1
    delta_table = json.loads((delta_dir / "tour.json").read_text(encoding="utf-8"))
    assert delta_table["entries"][0]["offset"] == f"0x{TEXT_C_OFF:06X}"
    assert delta_table["entries"][0]["change"] == "added"


def test_write_tour_outputs_uses_lf_endings(tmp_path: Path):
    rom = bytes(_make_synthetic_rom())
    result = build_tour(rom, _make_profile(), out_dir=str(tmp_path / "out"))
    written = write_tour_outputs(result, tmp_path / "out")
    for key in ("table_json", "table_tsv", "header_lua", "tour_plan_lua"):
        assert b"\r\n" not in Path(written[key]).read_bytes()
