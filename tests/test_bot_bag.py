"""Tests for the bag reader (synthetic buffers, no game data)."""
from __future__ import annotations

import struct

import pytest

from glyphwerk.bot.bag import (
    ITEMS_POCKET_OFFSET,
    MAX_STACK,
    POCKET_SLOTS,
    read_items,
    read_items_from_dump,
)
from glyphwerk.bot.live import (
    EWRAM_BASE,
    IWRAM_BASE,
    SAVE_BLOCK1_POINTER,
    DumpError,
    MemoryDump,
)

SAVE_BLOCK1 = 0x0202552C


def _ewram() -> bytearray:
    return bytearray(0x40000)


def _put(
    ewram: bytearray,
    slot: int,
    item: int,
    quantity: int,
    *,
    save_block1: int = SAVE_BLOCK1,
    offset: int = ITEMS_POCKET_OFFSET,
) -> None:
    start = save_block1 + offset - EWRAM_BASE + slot * 4
    struct.pack_into("<HH", ewram, start, item, quantity)


def _dump(ewram: bytes, *, save_block1: int = SAVE_BLOCK1) -> MemoryDump:
    iwram = bytearray(0x8000)
    struct.pack_into("<I", iwram, SAVE_BLOCK1_POINTER - IWRAM_BASE, save_block1)
    return MemoryDump(rom=b"\x00" * 16, ewram=ewram, iwram=bytes(iwram))


def test_reads_one_item() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    items = read_items(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert len(items) == 1
    assert items[0].slot == 0
    assert items[0].item == 13
    assert items[0].quantity == 1


def test_reads_several_in_order() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    _put(ewram, 1, 4, 10)
    _put(ewram, 2, 17, 3)
    items = read_items(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert [i.item for i in items] == [13, 4, 17]
    assert [i.quantity for i in items] == [1, 10, 3]
    assert [i.slot for i in items] == [0, 1, 2]


def test_stops_at_terminator() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    _put(ewram, 1, 0, 0)
    _put(ewram, 2, 4, 10)  # beyond the terminator: not part of the pocket
    items = read_items(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert [i.item for i in items] == [13]


def test_empty_pocket() -> None:
    assert read_items(bytes(_ewram()), save_block1=SAVE_BLOCK1) == []


def test_skips_impossible_quantity() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 0)
    _put(ewram, 1, 4, MAX_STACK + 1)
    _put(ewram, 2, 17, 2)
    items = read_items(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert [i.item for i in items] == [17]
    assert [i.slot for i in items] == [2]


def test_rejects_short_buffer() -> None:
    with pytest.raises(DumpError, match="outside"):
        read_items(bytearray(16), save_block1=SAVE_BLOCK1)


def test_custom_offset_and_slot_count() -> None:
    ewram = _ewram()
    _put(ewram, 0, 1, 5, offset=0x310)
    items = read_items(bytes(ewram), save_block1=SAVE_BLOCK1, offset=0x310, slots=1)
    assert [(i.item, i.quantity) for i in items] == [(1, 5)]


def test_pocket_geometry() -> None:
    assert ITEMS_POCKET_OFFSET == 0x298
    assert POCKET_SLOTS == 30


def test_reads_from_dump() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    dump = _dump(bytes(ewram))
    items = read_items_from_dump(dump)
    assert [(i.item, i.quantity) for i in items] == [(13, 1)]


def test_dump_with_null_pointer() -> None:
    dump = _dump(bytes(_ewram()), save_block1=0)
    with pytest.raises(DumpError, match="null"):
        read_items_from_dump(dump)


def test_dump_with_pointer_outside_ewram() -> None:
    dump = _dump(bytes(_ewram()), save_block1=0x03000000)
    with pytest.raises(DumpError, match="outside the EWRAM"):
        read_items_from_dump(dump)
