"""Tests for the project-neutral real-width dialog gate using synthetic mini-ROMs."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from glyphwerk import cli
from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import FontWidths
from glyphwerk.gates import check_real_width
from glyphwerk.profile import GameProfile

ROM_BASE = 0x08000000
ROM_SIZE = 0x2000
SCRIPT_OFF = 0x0400
TEXT_OFF = 0x0800
ITEM_TABLE_OFF = 0x0C00
PTR_STR_OFF = 0x1000
STATIC_STR_OFF = 0x1400


def _pcs(text: str) -> bytes:
    raw, bad = encode(text, terminate=True)
    assert not bad, f"Unencodable synthetic text: {bad}"
    return raw


def _write(rom: bytearray, offset: int, payload: bytes) -> None:
    rom[offset : offset + len(payload)] = payload


def _ptr(offset: int) -> bytes:
    return struct.pack("<I", ROM_BASE + offset)


def _buffer_item(slot: int, item_id: int, opcode: int = 0x80) -> bytes:
    return bytes((opcode, slot)) + struct.pack("<H", item_id)


def _buffer_string(slot: int, target_offset: int, opcode: int = 0x85) -> bytes:
    return bytes((opcode, slot)) + _ptr(target_offset)


def _dialog_call(text_offset: int, *, load_op: int = 0x0F, callstd_op: int = 0x09) -> bytes:
    return bytes((load_op, 0x00)) + _ptr(text_offset) + bytes((callstd_op, 0x06))


def _make_profile(
    *,
    max_line_px: int = 120,
    reserve_px: int = 0,
    item_table_offset: int | None = ITEM_TABLE_OFF,
    item_entry_size: int = 44,
    item_name_offset: int = 0,
    item_name_max_len: int = 14,
    item_count: int | None = 16,
    item_name_pointer: bool | str = "auto",
    script_banks: list[list[str]] | None = None,
    buffer_opcodes: dict | None = None,
) -> GameProfile:
    rw: dict = {
        "window": "dialog",
        "item_table_offset": hex(item_table_offset) if item_table_offset is not None else None,
        "item_entry_size": item_entry_size,
        "item_name_offset": item_name_offset,
        "item_name_max_len": item_name_max_len,
        "item_count": item_count,
        "item_name_pointer": item_name_pointer,
    }
    if buffer_opcodes is not None:
        rw["buffer_opcodes"] = buffer_opcodes
    data: dict = {
        "schema_version": 1,
        "profile_id": "synthetic_real_width",
        "status": "verified",
        "rom_base_addr": hex(ROM_BASE),
        "rom_max_size": ROM_SIZE,
        "script_banks": script_banks if script_banks is not None else [["0x0300", "0x0600"]],
        "windows": {
            "dialog": {
                "max_line_px": max_line_px,
                "max_lines": 2,
                "reserve_px": reserve_px,
            }
        },
        "real_width": rw,
    }
    return GameProfile.from_dict(data)


def _write_profile_json(path: Path, profile_dict: dict) -> Path:
    path.write_text(json.dumps(profile_dict, indent=2), encoding="utf-8")
    return path


def _px(text: str) -> int:
    fw = FontWidths.load()
    return fw.measure_bytes(_pcs(text), expand_buffers=False)[0]


def test_inline_item_overflow_is_red_with_exact_details(tmp_path: Path) -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    long_item = "MegaWidgetXZ"
    _write(rom, ITEM_TABLE_OFF + 44 * 1, _pcs(long_item))
    dialog = "Hold [buffer1] now!"
    _write(rom, TEXT_OFF, _pcs(dialog))
    site_off = SCRIPT_OFF + 4 + 2
    _write(rom, SCRIPT_OFF, _buffer_item(0, 1) + _dialog_call(TEXT_OFF))

    expected_px = _px(f"Hold {long_item} now!")
    limit_px = expected_px - 1
    profile = _make_profile(max_line_px=limit_px, item_name_pointer=False)

    report = check_real_width(rom, profile)
    assert not report.ok
    assert report.checked_dialogs == 1
    assert report.with_resolved_names == 1
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.width_px == expected_px
    assert finding.max_px == limit_px
    assert finding.line_index == 0
    assert finding.resolved_names == (long_item,)
    assert finding.resolved_widths == {0x02: _px(long_item)}
    assert finding.text_offset == TEXT_OFF
    assert finding.site_offset == site_off
    assert finding.is_dialog_call is True

    rom_path = tmp_path / "mini.bin"
    rom_path.write_bytes(rom)
    prof_path = _write_profile_json(
        tmp_path / "profile.json",
        {
            "schema_version": 1,
            "profile_id": "synthetic_cli",
            "rom_base_addr": hex(ROM_BASE),
            "rom_max_size": ROM_SIZE,
            "script_banks": [["0x0300", "0x0600"]],
            "windows": {"dialog": {"max_line_px": limit_px, "max_lines": 2}},
            "real_width": {
                "window": "dialog",
                "item_table_offset": hex(ITEM_TABLE_OFF),
                "item_entry_size": 44,
                "item_name_pointer": False,
                "item_count": 16,
            },
        },
    )
    assert cli.main(["real-width", str(rom_path), "--profile", str(prof_path)]) == 1


def test_inline_item_short_name_is_green(tmp_path: Path) -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    short_item = "Pin"
    _write(rom, ITEM_TABLE_OFF + 44 * 1, _pcs(short_item))
    _write(rom, TEXT_OFF, _pcs("Hold [buffer1] now!"))
    _write(rom, SCRIPT_OFF, _buffer_item(0, 1) + _dialog_call(TEXT_OFF))

    expected_px = _px(f"Hold {short_item} now!")
    profile = _make_profile(max_line_px=expected_px, item_name_pointer=False)

    report = check_real_width(rom, profile)
    assert report.ok
    assert report.checked_dialogs == 1
    assert report.with_resolved_names == 1
    assert report.findings == ()
    assert "-> GREEN" in report.format_report()

    rom_path = tmp_path / "mini_ok.bin"
    rom_path.write_bytes(rom)
    prof_path = _write_profile_json(
        tmp_path / "profile_ok.json",
        {
            "schema_version": 1,
            "profile_id": "synthetic_ok",
            "rom_base_addr": hex(ROM_BASE),
            "rom_max_size": ROM_SIZE,
            "script_banks": [["0x0300", "0x0600"]],
            "windows": {"dialog": {"max_line_px": expected_px, "max_lines": 2}},
            "real_width": {
                "window": "dialog",
                "item_table_offset": hex(ITEM_TABLE_OFF),
                "item_entry_size": 44,
                "item_name_pointer": False,
                "item_count": 16,
            },
        },
    )
    assert cli.main(["real-width", str(rom_path), "--profile", str(prof_path)]) == 0


def test_pointer_based_item_table_measures_exact_width() -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    ptr_item = "QuantumCalibrationTool"
    _write(rom, PTR_STR_OFF, _pcs(ptr_item))
    _write(rom, ITEM_TABLE_OFF + 44 * 2, _ptr(PTR_STR_OFF))
    _write(rom, TEXT_OFF, _pcs("Got [buffer1]!"))
    _write(rom, SCRIPT_OFF, _buffer_item(0, 2) + _dialog_call(TEXT_OFF))

    expected_px = _px(f"Got {ptr_item}!")
    # Auto mode follows 0x08xxxxxx pointers.
    report_auto = check_real_width(rom, _make_profile(max_line_px=expected_px - 2, item_name_pointer="auto"))
    assert not report_auto.ok
    assert report_auto.findings[0].width_px == expected_px
    assert report_auto.findings[0].resolved_names == (ptr_item,)

    # Explicit pointer mode also resolves the exact same width.
    report_ptr = check_real_width(rom, _make_profile(max_line_px=expected_px, item_name_pointer=True))
    assert report_ptr.ok
    assert report_ptr.checked_dialogs == 1


def test_buffer_string_and_last_write_wins() -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    first_label = "LongFirstLabelValue"
    second_label = "Tiny"
    _write(rom, STATIC_STR_OFF, _pcs(first_label))
    _write(rom, STATIC_STR_OFF + 0x40, _pcs(second_label))
    _write(rom, TEXT_OFF, _pcs("Use [buffer2] here."))
    # Write slot 1 (FD03) twice: second shorter label must win.
    script = (
        _buffer_string(1, STATIC_STR_OFF)
        + _buffer_string(1, STATIC_STR_OFF + 0x40)
        + _dialog_call(TEXT_OFF)
    )
    _write(rom, SCRIPT_OFF, script)

    tiny_px = _px(f"Use {second_label} here.")
    profile = _make_profile(max_line_px=tiny_px)
    report = check_real_width(rom, profile)
    assert report.ok
    assert report.with_resolved_names == 1

    # Flip order so long label wins and overflows.
    rom2 = bytearray(b"\xFF" * ROM_SIZE)
    _write(rom2, STATIC_STR_OFF, _pcs(first_label))
    _write(rom2, STATIC_STR_OFF + 0x40, _pcs(second_label))
    _write(rom2, TEXT_OFF, _pcs("Use [buffer2] here."))
    script2 = (
        _buffer_string(1, STATIC_STR_OFF + 0x40)
        + _buffer_string(1, STATIC_STR_OFF)
        + _dialog_call(TEXT_OFF)
    )
    _write(rom2, SCRIPT_OFF, script2)

    report2 = check_real_width(rom2, profile)
    assert not report2.ok
    assert report2.findings[0].width_px == _px(f"Use {first_label} here.")
    assert report2.findings[0].resolved_names == (first_label,)


def test_dialog_line_without_buffer_is_checked() -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    line0 = "Ok"
    line1 = "This plain dialog line definitely overflows"
    _write(rom, TEXT_OFF, _pcs(f"{line0}\\n{line1}"))
    _write(rom, SCRIPT_OFF, _dialog_call(TEXT_OFF))

    limit_px = _px(line1) - 1
    report = check_real_width(rom, _make_profile(max_line_px=limit_px))
    assert not report.ok
    assert report.checked_dialogs == 1
    assert report.with_resolved_names == 0
    assert len(report.findings) == 1
    assert report.findings[0].line_index == 1
    assert report.findings[0].width_px == _px(line1)
    assert report.findings[0].resolved_names == ()


def test_unresolved_buffer_line_is_skipped_without_false_positive() -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    # Line 0 has unresolved [buffer1]; line 1 has static text that fits.
    _write(rom, TEXT_OFF, _pcs("Very long prefix [buffer1] suffix\\nShort line"))
    _write(rom, SCRIPT_OFF, _dialog_call(TEXT_OFF))

    report = check_real_width(rom, _make_profile(max_line_px=_px("Short line")))
    assert report.ok
    assert report.checked_dialogs == 1
    assert report.with_resolved_names == 0
    assert report.skipped_unresolved_lines == 1
    assert report.findings == ()

    # If line 1 overflows with no buffer, line 0 is still skipped and line 1 is caught.
    rom2 = bytearray(b"\xFF" * ROM_SIZE)
    long_line1 = "Plain second line overflows badly"
    _write(rom2, TEXT_OFF, _pcs(f"Unresolved [buffer1]\\n{long_line1}"))
    _write(rom2, SCRIPT_OFF, _dialog_call(TEXT_OFF))
    report2 = check_real_width(rom2, _make_profile(max_line_px=_px(long_line1) - 1))
    assert not report2.ok
    assert report2.skipped_unresolved_lines == 1
    assert len(report2.findings) == 1
    assert report2.findings[0].line_index == 1


def test_custom_entry_size_cli_overrides_and_json_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    entry_size = 28
    name_offset = 4
    custom_table = 0x0E00
    item_name = "CustomStrideBox"
    _write(rom, custom_table + entry_size * 3 + name_offset, _pcs(item_name))
    _write(rom, TEXT_OFF, _pcs("Got [buffer1]!"))
    _write(rom, SCRIPT_OFF, _buffer_item(0, 3) + _dialog_call(TEXT_OFF))

    rom_path = tmp_path / "custom.bin"
    rom_path.write_bytes(rom)
    # Profile intentionally lacks real_width to verify CLI overrides work standalone.
    prof_path = _write_profile_json(
        tmp_path / "minimal.json",
        {
            "schema_version": 1,
            "profile_id": "minimal_override",
            "rom_base_addr": hex(ROM_BASE),
            "rom_max_size": ROM_SIZE,
            "script_banks": [["0x0300", "0x0600"]],
            "windows": {
                "dialog": {"max_line_px": 208, "max_lines": 2},
                "compact": {"max_line_px": _px(f"Got {item_name}!") - 1, "max_lines": 2},
            },
        },
    )

    rc = cli.main(
        [
            "real-width",
            str(rom_path),
            "--profile",
            str(prof_path),
            "--window",
            "compact",
            "--item-table",
            hex(custom_table),
            "--item-entry-size",
            str(entry_size),
            "--item-name-offset",
            str(name_offset),
            "--item-name-max-len",
            "20",
            "--format",
            "json",
        ]
    )
    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["gate"] == "real_width"
    assert payload["ok"] is False
    assert payload["window"] == "compact"
    assert payload["checked_dialogs"] == 1
    assert payload["with_resolved_names"] == 1
    assert payload["finding_count"] == 1
    assert payload["findings"][0]["resolved_names"] == [item_name]
    assert payload["findings"][0]["width_px"] == _px(f"Got {item_name}!")
    assert payload["findings"][0]["overflow_px"] == 1

    # Override --max-px so the same dialog passes with rc=0.
    rc2 = cli.main(
        [
            "real-width",
            str(rom_path),
            "--profile",
            str(prof_path),
            "--window",
            "compact",
            "--max-px",
            str(_px(f"Got {item_name}!")),
            "--item-table",
            hex(custom_table),
            "--item-entry-size",
            str(entry_size),
            "--item-name-offset",
            str(name_offset),
            "--item-name-max-len",
            "20",
            "--format",
            "json",
        ]
    )
    assert rc2 == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["ok"] is True
    assert payload2["finding_count"] == 0


def test_base_rom_filters_unchanged_dialogs() -> None:
    base_rom = bytearray(b"\xFF" * ROM_SIZE)
    long_line = "Plain line exceeding limit"
    _write(base_rom, TEXT_OFF, _pcs(long_line))
    _write(base_rom, SCRIPT_OFF, _dialog_call(TEXT_OFF))

    profile = _make_profile(max_line_px=_px(long_line) - 1)
    # Identical base and target: unchanged dialog is skipped.
    report_same = check_real_width(base_rom, profile, base_rom=base_rom)
    assert report_same.ok
    assert report_same.checked_dialogs == 0

    # Modify text in target: dialog is now checked and caught.
    patched = bytearray(base_rom)
    longer_line = "Plain line exceeding limit!"
    _write(patched, TEXT_OFF, _pcs(longer_line))
    report_diff = check_real_width(patched, profile, base_rom=base_rom)
    assert not report_diff.ok
    assert report_diff.checked_dialogs == 1


def test_custom_opcodes_and_window_reserve() -> None:
    rom = bytearray(b"\xFF" * ROM_SIZE)
    item = "BetaBadge"
    _write(rom, ITEM_TABLE_OFF + 44 * 1, _pcs(item))
    _write(rom, TEXT_OFF, _pcs("Got [buffer1]!"))
    _write(
        rom,
        SCRIPT_OFF,
        _buffer_item(0, 1, opcode=0x90) + _dialog_call(TEXT_OFF, load_op=0x1F, callstd_op=0x19),
    )
    exact_px = _px(f"Got {item}!")
    profile = _make_profile(
        max_line_px=exact_px + 4,
        reserve_px=6,  # effective limit = exact_px - 2
        buffer_opcodes={
            "buffer_item": "0x90",
            "buffer_string": "0x95",
            "load_pointer": "0x1F",
            "callstd": "0x19",
            "lookback_bytes": 64,
        },
    )
    report = check_real_width(rom, profile)
    assert not report.ok
    assert report.max_px == exact_px - 2
    assert report.findings[0].width_px == exact_px


@pytest.mark.parametrize(
    "rw, match",
    [
        ({"window": "missing"}, "unknown window"),
        ({"item_entry_size": 0}, "item_entry_size"),
        ({"item_name_offset": 44, "item_entry_size": 44}, "smaller than item_entry_size"),
        ({"item_name_pointer": "maybe"}, "item_name_pointer"),
        ({"buffer_opcodes": {"buffer_item": "0x100"}}, "0..255"),
        ({"buffer_opcodes": {"lookback_bytes": 0}}, "lookback_bytes"),
        ({"bogus": 1}, "unknown fields"),
    ],
)
def test_profile_real_width_validation(rw: dict, match: str) -> None:
    data = {
        "schema_version": 1,
        "profile_id": "bad_rw",
        "rom_max_size": ROM_SIZE,
        "windows": {"dialog": {"max_line_px": 208, "max_lines": 2}},
        "real_width": rw,
    }
    with pytest.raises(ValueError, match=match):
        GameProfile.from_dict(data)
