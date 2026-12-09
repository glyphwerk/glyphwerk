"""Tests for the uncompressed OBJ frame inventory (synthetic buffers only)."""
from __future__ import annotations

import struct

import pytest

from glyphwerk.gfx.objframes import ENTRY_BYTES, ROM_BASE, FrameTable, scan, summarize

FRAME_DATA = 0x1000
TABLE = 0x200


def _rom(entries: list[tuple[int, int, int]], size: int = 0x4000) -> bytearray:
    """A ROM with one frame table; entries are (file_offset, size, index)."""
    rom = bytearray(size)
    for i, (offset, frame_size, index) in enumerate(entries):
        struct.pack_into("<IHH", rom, TABLE + i * ENTRY_BYTES,
                         ROM_BASE + offset, frame_size, index)
    return rom


def _frame(index: int, *, tiles: int = 4, offset: int | None = None) -> tuple[int, int, int]:
    return (FRAME_DATA + index * 0x100 if offset is None else offset, tiles * 32, index)


def test_finds_a_table_and_counts_frames() -> None:
    rom = _rom([_frame(0, tiles=4), _frame(1, tiles=8), _frame(2, tiles=2)])
    tables = scan(bytes(rom))
    assert tables == [FrameTable(offset=TABLE, frames=3, bytes=(4 + 8 + 2) * 32)]


def test_reports_tiles() -> None:
    rom = _rom([_frame(0, tiles=4), _frame(1, tiles=4), _frame(2, tiles=4)])
    (table,) = scan(bytes(rom))
    assert table.tiles_4bpp == 12


def test_short_run_is_skipped_until_min_frames_allows_it() -> None:
    rom = _rom([_frame(0), _frame(1)])
    assert scan(bytes(rom)) == []
    assert scan(bytes(rom), min_frames=2) == [FrameTable(TABLE, 2, 8 * 32)]


def test_index_must_start_at_zero() -> None:
    rom = _rom([_frame(1), _frame(2), _frame(3)])
    assert scan(bytes(rom)) == []


def test_run_stops_at_index_gap() -> None:
    rom = _rom([_frame(0), _frame(1), _frame(2), _frame(5), _frame(6), _frame(7)])
    assert scan(bytes(rom)) == [FrameTable(TABLE, 3, 12 * 32)]


def test_size_must_be_whole_tiles() -> None:
    # A broken entry 0 breaks the run: the following entries are index 1, 2, 3
    # and never form a table that starts at zero.
    rom = _rom([(FRAME_DATA, 33, 0), _frame(1), _frame(2), _frame(3)])
    assert scan(bytes(rom)) == []


def test_zero_size_is_rejected() -> None:
    rom = _rom([(FRAME_DATA, 0, 0), _frame(1), _frame(2), _frame(3)])
    assert scan(bytes(rom)) == []


def test_pointer_outside_the_rom_is_rejected() -> None:
    rom = _rom([(_frame(0))])
    struct.pack_into("<I", rom, TABLE, ROM_BASE + len(rom) + 0x100)
    assert scan(bytes(rom)) == []


def test_frame_may_not_run_past_the_end() -> None:
    rom = _rom([(0x4000 - 32, 64, 0), _frame(1), _frame(2)])
    assert scan(bytes(rom)) == []


def test_does_not_report_a_table_twice() -> None:
    rom = _rom([_frame(0), _frame(1), _frame(2), _frame(3), _frame(4)])
    tables = scan(bytes(rom))
    assert len(tables) == 1
    assert tables[0].frames == 5


def test_min_frames_must_be_positive() -> None:
    with pytest.raises(ValueError):
        scan(bytes(0x4000), min_frames=0)


def test_summarize_adds_up() -> None:
    tables = [FrameTable(offset=TABLE, frames=3, bytes=96),
              FrameTable(offset=0x800, frames=2, bytes=64)]
    assert summarize(tables) == {"tables": 2, "frames": 5, "bytes": 160, "tiles_4bpp": 5}


def test_misaligned_scans_do_not_crash() -> None:
    rom = bytearray(b"\xff" * 0x4000)
    assert scan(bytes(rom)) == []
