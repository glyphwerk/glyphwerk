"""Focused tests for the ROM-header pointer safety gate."""

import struct

from glyphwerk.gates.rom_header import check_rom_header_pointers


def _rom_with_word(offset: int, value: int, size: int = 64) -> bytearray:
    rom = bytearray(size)
    struct.pack_into("<I", rom, offset, value)
    return rom


def test_identical_inputs_have_no_changed_header_pointers() -> None:
    # Both 64-byte synthetic ROMs contain the same pointer to header offset 0x10.
    base = _rom_with_word(8, 0x08000010)
    patched = bytearray(base)

    assert check_rom_header_pointers(base, patched) == []


def test_changed_pointer_within_header_is_reported() -> None:
    # The word at offset 8 changes from header address 0x08000010 to 0x08000020.
    base = _rom_with_word(8, 0x08000010)
    patched = _rom_with_word(8, 0x08000020)

    assert check_rom_header_pointers(base, patched) == [8]


def test_changed_word_that_no_longer_looks_like_rom_pointer_is_ignored() -> None:
    # The original header pointer is replaced with 0x07000020, outside ROM pointer prefixes.
    base = _rom_with_word(8, 0x08000010)
    patched = _rom_with_word(8, 0x07000020)

    assert check_rom_header_pointers(base, patched) == []


def test_header_guard_end_controls_the_protected_range() -> None:
    # The pointer moves from 0x08000300 to 0x08000304, beyond the default 0x200-byte guard.
    base = _rom_with_word(8, 0x08000300)
    patched = _rom_with_word(8, 0x08000304)

    assert check_rom_header_pointers(base, patched) == []
    assert check_rom_header_pointers(base, patched, header_guard_end=0x400) == [8]


def test_different_input_lengths_scan_only_the_common_region() -> None:
    # Both buffers share the changed pointer at offset 8; the longer buffer has extra trailing bytes.
    base = _rom_with_word(8, 0x08000010, size=64)
    patched = _rom_with_word(8, 0x08000020, size=12)

    assert check_rom_header_pointers(base, patched) == [8]
