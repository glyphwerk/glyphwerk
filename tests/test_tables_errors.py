"""Error-path tests for the table patcher (issue #16)."""
from glyphwerk.codec.pcs import decode, encode
from glyphwerk.porter.tables import TableEntry, apply_table_entries
from glyphwerk.rom.relocate import PoolAllocator

ROM_BASE = 0x08000000
SLOT = 12


def _rom_with_entry(en: str, offset: int = 0x20) -> bytearray:
    rom = bytearray(b"\xFF" * 512)
    raw, bad = encode(en, terminate=True)
    assert not bad
    rom[offset : offset + len(raw)] = raw
    return rom


def test_translation_longer_than_slot_is_rejected_without_writing():
    rom = _rom_with_entry("CHERI")
    before = bytes(rom)
    report = apply_table_entries(rom, [TableEntry(0x20, SLOT, "CHERI", "SUPERLANGESWORT")])
    assert not report.ok
    assert any("exceeds slot" in error for error in report.errors)
    assert bytes(rom) == before


def test_reloc_ptr_without_allocator_is_rejected_without_writing():
    rom = _rom_with_entry("CHERI")
    before = bytes(rom)
    report = apply_table_entries(
        rom,
        [TableEntry(0x20, SLOT, "CHERI", "AMRENA", mode="reloc_ptr", pointers=(0x40,))],
    )
    assert not report.ok
    assert any("requires allocator" in error for error in report.errors)
    assert bytes(rom) == before


def test_reloc_ptr_with_wrong_pointer_is_rejected_without_writing():
    rom = _rom_with_entry("CHERI")
    before = bytes(rom)
    allocator = PoolAllocator(rom, min_run=32)
    report = apply_table_entries(
        rom,
        [TableEntry(0x20, SLOT, "CHERI", "AMRENA", mode="reloc_ptr", pointers=(0x40,))],
        allocator=allocator,
    )
    assert not report.ok
    assert any("pointer guard mismatch" in error for error in report.errors)
    assert bytes(rom) == before


def test_unknown_mode_is_rejected_without_writing():
    rom = _rom_with_entry("CHERI")
    before = bytes(rom)
    report = apply_table_entries(rom, [TableEntry(0x20, SLOT, "CHERI", "AMRENA", mode="magic")])
    assert not report.ok
    assert any("unknown mode" in error for error in report.errors)
    assert bytes(rom) == before


def test_english_guard_mismatch_is_rejected_without_writing():
    rom = _rom_with_entry("CHERI")
    before = bytes(rom)
    report = apply_table_entries(rom, [TableEntry(0x20, SLOT, "OTHER", "AMRENA")])
    assert not report.ok
    assert any("EN guard mismatch" in error for error in report.errors)
    assert bytes(rom) == before


def test_in_place_entry_that_fits_is_applied():
    rom = _rom_with_entry("CHERI")
    report = apply_table_entries(rom, [TableEntry(0x20, SLOT, "CHERI", "AMRENA")])
    assert report.ok and report.applied == 1 and report.relocated == 0
    assert decode(rom[0x20 : 0x20 + SLOT]) == "AMRENA"


def test_two_broken_entries_give_distinguishable_errors_and_leave_rom_unchanged():
    rom = _rom_with_entry("CHERI", 0x20)
    second = 0x40
    raw, _ = encode("ORAN", terminate=True)
    rom[second : second + len(raw)] = raw
    before = bytes(rom)
    allocator = PoolAllocator(rom, min_run=32)
    report = apply_table_entries(
        rom,
        [
            TableEntry(0x20, SLOT, "CHERI", "SUPERLANGESWORT"),
            TableEntry(second, SLOT, "ORAN", "SINEL", mode="reloc_ptr", pointers=(0x80,)),
        ],
        allocator=allocator,
    )
    assert not report.ok
    assert len(report.errors) == 2
    assert "exceeds slot" in report.errors[0]
    assert "pointer guard mismatch" in report.errors[1]
    assert bytes(rom) == before
