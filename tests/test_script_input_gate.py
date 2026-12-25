"""Unit tests for glyphwerk.gates.script_input."""
import struct

from glyphwerk.codec.pcs import encode
from glyphwerk.gates import check_script_inputs

ROM_BASE = 0x08000000


def _build_rom(text: str, *, follow_opcode: int = 0x25, text_off: int = 0x80) -> bytearray:
    rom = bytearray(b"\x00" * 0x100)
    raw, bad = encode(text, terminate=True)
    assert not bad
    rom[text_off : text_off + len(raw)] = raw
    # Script at 0x20: loadword 0x00 <u32 ptr> (6 bytes); <follow_opcode> (special/special2/callnative)
    rom[0x20:0x22] = b"\x0F\x00"
    struct.pack_into("<I", rom, 0x22, ROM_BASE + text_off)
    rom[0x26] = follow_opcode
    return rom


def test_detects_changed_and_unchanged_script_inputs():
    base = _build_rom("BUG", follow_opcode=0x25)
    same = bytearray(base)
    changed = bytearray(base)
    new_raw, bad = encode("KAEFER", terminate=True)
    assert not bad
    changed[0xC0 : 0xC0 + len(new_raw)] = new_raw
    struct.pack_into("<I", changed, 0x22, ROM_BASE + 0xC0)

    all_same = check_script_inputs(base, same)
    assert len(all_same) == 1
    assert all_same[0].base_text == "BUG"
    assert all_same[0].patched_text == "BUG"
    assert not all_same[0].changed
    assert check_script_inputs(base, same, only_changed=True) == []

    diff = check_script_inputs(base, changed, only_changed=True)
    assert len(diff) == 1
    assert diff[0].script_offset == 0x20
    assert diff[0].follow_opcode == 0x25
    assert diff[0].base_text == "BUG"
    assert diff[0].patched_text == "KAEFER"
    assert diff[0].changed


def test_ignores_non_matching_follow_opcodes():
    base = _build_rom("HELLO", follow_opcode=0x09)
    assert check_script_inputs(base, base) == []


def test_handles_broken_patched_pointer_safely():
    base = _build_rom("CODE", follow_opcode=0x26)
    broken = bytearray(base)
    struct.pack_into("<I", broken, 0x22, ROM_BASE + 0xFFF0)

    diff = check_script_inputs(base, broken, only_changed=True)
    assert len(diff) == 1
    assert diff[0].base_text == "CODE"
    assert diff[0].patched_text is None
    assert diff[0].changed
