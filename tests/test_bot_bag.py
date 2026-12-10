"""Tests for the bag reader (synthetic buffers, no game data)."""
from __future__ import annotations

import struct

import pytest

from glyphwerk.bot.bag import (
    ITEMS_OFFSET,
    KEY_ITEMS_OFFSET,
    MAX_STACK,
    MONEY_OFFSET,
    PC_ITEMS_OFFSET,
    POCKET_SLOTS,
    POKE_BALLS_OFFSET,
    VANILLA_FIRERED,
    read_items,
    read_items_from_dump,
    read_key_items,
    read_key_items_from_dump,
    read_money,
    read_money_from_dump,
    read_pocket,
    read_pocket_from_dump,
    read_pokeballs,
    read_pokeballs_from_dump,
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
    offset: int = KEY_ITEMS_OFFSET,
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
    items = read_pocket(bytes(ewram), save_block1=SAVE_BLOCK1,
                        offset=KEY_ITEMS_OFFSET)
    assert len(items) == 1
    assert items[0].slot == 0
    assert items[0].item == 13
    assert items[0].quantity == 1


def test_reads_several_in_order() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    _put(ewram, 1, 4, 10)
    _put(ewram, 2, 17, 3)
    items = read_pocket(bytes(ewram), save_block1=SAVE_BLOCK1,
                        offset=KEY_ITEMS_OFFSET)
    assert [i.item for i in items] == [13, 4, 17]
    assert [i.quantity for i in items] == [1, 10, 3]
    assert [i.slot for i in items] == [0, 1, 2]


def test_stops_at_terminator() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 1)
    _put(ewram, 1, 0, 0)
    _put(ewram, 2, 4, 10)  # beyond the terminator: not part of the pocket
    items = read_pocket(bytes(ewram), save_block1=SAVE_BLOCK1,
                        offset=KEY_ITEMS_OFFSET)
    assert [i.item for i in items] == [13]


def test_empty_pocket() -> None:
    assert read_pocket(bytes(_ewram()), save_block1=SAVE_BLOCK1,
                       offset=KEY_ITEMS_OFFSET) == []


def test_skips_impossible_quantity() -> None:
    ewram = _ewram()
    _put(ewram, 0, 13, 0)
    _put(ewram, 1, 4, MAX_STACK + 1)
    _put(ewram, 2, 17, 2)
    items = read_pocket(bytes(ewram), save_block1=SAVE_BLOCK1,
                        offset=KEY_ITEMS_OFFSET)
    assert [i.item for i in items] == [17]
    assert [i.slot for i in items] == [2]


def test_rejects_short_buffer() -> None:
    with pytest.raises(DumpError, match="outside"):
        read_pocket(bytearray(16), save_block1=SAVE_BLOCK1,
                    offset=KEY_ITEMS_OFFSET)


def test_pokeballs_pocket_is_read_from_its_own_offset() -> None:
    ewram = _ewram()
    _put(ewram, 0, 4, 29, offset=POKE_BALLS_OFFSET)
    _put(ewram, 1, 12, 1, offset=POKE_BALLS_OFFSET)
    # The key-items pocket stays untouched, so a wrong offset shows up as an
    # empty read instead of a plausible one.
    _put(ewram, 0, 366, 1)
    balls = read_pokeballs(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert [(b.item, b.quantity) for b in balls] == [(4, 29), (12, 1)]


def test_pockets_do_not_bleed_into_each_other() -> None:
    ewram = _ewram()
    _put(ewram, 0, 4, 5, offset=POKE_BALLS_OFFSET)
    _put(ewram, 0, 366, 1)
    _put(ewram, 1, 365, 1)
    key = read_key_items(bytes(ewram), save_block1=SAVE_BLOCK1)
    balls = read_pokeballs(bytes(ewram), save_block1=SAVE_BLOCK1)
    assert [i.item for i in key] == [366, 365]
    assert [i.item for i in balls] == [4]
    assert balls[0].quantity == 5


def test_pocket_geometry_is_the_measured_one() -> None:
    assert PC_ITEMS_OFFSET == 0x298
    assert ITEMS_OFFSET == 0x165F4
    assert KEY_ITEMS_OFFSET == 0x16CFC
    assert POKE_BALLS_OFFSET == 0x16E28
    assert MONEY_OFFSET == 0x290
    assert POCKET_SLOTS == 30
    # The PC box must never be mistaken for the bag again.
    assert PC_ITEMS_OFFSET != ITEMS_OFFSET
    assert PC_ITEMS_OFFSET != KEY_ITEMS_OFFSET
    assert PC_ITEMS_OFFSET != POKE_BALLS_OFFSET
    assert len({ITEMS_OFFSET, KEY_ITEMS_OFFSET, POKE_BALLS_OFFSET}) == 3


def test_a_purchase_grows_the_bag_but_not_the_pc() -> None:
    """The measured purchase: +12 potions at ``ITEMS_OFFSET``, PC unchanged.

    Twelve potions in the Violet City mart cost 900 and made the bag tab show
    "Big Nugget, Potion x12"; ``SaveBlock1 + 0x165F4`` turned from one slot
    into ``(115, 1), (13, 12)`` while ``+0x298`` stayed ``(13, 1)``.
    """
    before = _ewram()
    _put(before, 0, 115, 1, offset=ITEMS_OFFSET)
    _put(before, 0, 13, 1, offset=PC_ITEMS_OFFSET)
    after = bytearray(before)
    _put(after, 1, 13, 12, offset=ITEMS_OFFSET)

    bag = read_items(bytes(after), save_block1=SAVE_BLOCK1)
    pc = read_pocket(bytes(after), save_block1=SAVE_BLOCK1,
                     offset=PC_ITEMS_OFFSET)
    assert [(i.item, i.quantity) for i in bag] == [(115, 1), (13, 12)]
    assert [(i.item, i.quantity) for i in pc] == [(13, 1)]


def test_reads_items_from_dump() -> None:
    ewram = _ewram()
    _put(ewram, 0, 115, 1, offset=ITEMS_OFFSET)
    _put(ewram, 1, 13, 12, offset=ITEMS_OFFSET)
    items = read_items_from_dump(_dump(bytes(ewram)))
    assert [(i.item, i.quantity) for i in items] == [(115, 1), (13, 12)]


def test_reads_key_items_from_dump() -> None:
    ewram = _ewram()
    _put(ewram, 0, 366, 1, offset=KEY_ITEMS_OFFSET)
    dump = _dump(bytes(ewram))
    items = read_key_items_from_dump(dump)
    assert [(i.item, i.quantity) for i in items] == [(366, 1)]


def test_reads_pokeballs_from_dump() -> None:
    ewram = _ewram()
    _put(ewram, 0, 4, 29, offset=POKE_BALLS_OFFSET)
    dump = _dump(bytes(ewram))
    balls = read_pokeballs_from_dump(dump)
    assert [(b.item, b.quantity) for b in balls] == [(4, 29)]


def test_reads_arbitrary_pocket_from_dump() -> None:
    ewram = _ewram()
    _put(ewram, 0, 17, 3, offset=0x15000)
    dump = _dump(bytes(ewram))
    items = read_pocket_from_dump(dump, offset=0x15000)
    assert [(i.item, i.quantity) for i in items] == [(17, 3)]


def test_every_reader_takes_the_offset_it_was_given() -> None:
    # A hack that keeps the vanilla layout must not need a patched module: the
    # Poké Balls helper and the three dump wrappers all take an offset.
    ewram = _ewram()
    _put(ewram, 0, 4, 29, offset=VANILLA_FIRERED["poke_balls"])
    balls = read_pokeballs(bytes(ewram), save_block1=SAVE_BLOCK1,
                           offset=VANILLA_FIRERED["poke_balls"])
    assert [(b.item, b.quantity) for b in balls] == [(4, 29)]

    dump = _dump(bytes(ewram))
    assert [b.item for b in read_pokeballs_from_dump(
        dump, offset=VANILLA_FIRERED["poke_balls"])] == [4]

    _put(ewram, 0, 115, 1, offset=VANILLA_FIRERED["items"])
    _put(ewram, 1, 13, 12, offset=VANILLA_FIRERED["items"])
    dump = _dump(bytes(ewram))
    assert [(i.item, i.quantity) for i in read_items_from_dump(
        dump, offset=VANILLA_FIRERED["items"])] == [(115, 1), (13, 12)]

    _put(ewram, 0, 366, 1, offset=VANILLA_FIRERED["key_items"])
    dump = _dump(bytes(ewram))
    assert [i.item for i in read_key_items_from_dump(
        dump, offset=VANILLA_FIRERED["key_items"])] == [366]


def test_vanilla_offsets_are_the_decompilation_ones() -> None:
    # pret/pokefirered include/global.h, struct SaveBlock1. Not measured here,
    # so they are kept as their own table instead of replacing the measured
    # Radical Red constants.
    assert VANILLA_FIRERED["items"] == 0x0310
    assert VANILLA_FIRERED["key_items"] == 0x03B8
    assert VANILLA_FIRERED["poke_balls"] == 0x0430
    assert VANILLA_FIRERED["money"] == 0x0290
    assert VANILLA_FIRERED["items"] != ITEMS_OFFSET


def test_the_encryption_key_is_xored_out() -> None:
    # src/item.c: GetBagItemQuantity returns key ^ *ptr; the id is not XORed.
    key = 0x5A5A
    ewram = _ewram()
    _put(ewram, 0, 4, 29 ^ key, offset=POKE_BALLS_OFFSET)
    _put(ewram, 1, 13, 12 ^ key, offset=POKE_BALLS_OFFSET)

    plain = read_pokeballs(bytes(ewram), save_block1=SAVE_BLOCK1,
                           encryption_key=key)
    assert [(b.item, b.quantity) for b in plain] == [(4, 29), (13, 12)]

    # Without the key the count is garbage and the stack guard drops it, so a
    # forgotten key cannot invent an item.
    assert read_pokeballs(bytes(ewram), save_block1=SAVE_BLOCK1) == []


def test_a_dump_reader_passes_the_key_through() -> None:
    key = 0xBEEF
    ewram = _ewram()
    _put(ewram, 0, 13, 7 ^ key, offset=ITEMS_OFFSET)
    items = read_items_from_dump(_dump(bytes(ewram)), encryption_key=key)
    assert [(i.item, i.quantity) for i in items] == [(13, 7)]


def test_money_is_xored_by_the_key() -> None:
    key = 0x12345678
    ewram = _ewram()
    struct.pack_into("<I", ewram, SAVE_BLOCK1 + MONEY_OFFSET - EWRAM_BASE,
                     20312 ^ key)
    assert read_money(bytes(ewram), save_block1=SAVE_BLOCK1,
                      encryption_key=key) == 20312


def test_a_missing_key_is_named_instead_of_returning_a_fortune() -> None:
    key = 0x12345678
    ewram = _ewram()
    struct.pack_into("<I", ewram, SAVE_BLOCK1 + MONEY_OFFSET - EWRAM_BASE,
                     20312 ^ key)
    with pytest.raises(DumpError, match="encryption key"):
        read_money(bytes(ewram), save_block1=SAVE_BLOCK1)


def test_reads_money() -> None:
    ewram = _ewram()
    struct.pack_into("<I", ewram, SAVE_BLOCK1 + MONEY_OFFSET - EWRAM_BASE, 20312)
    assert read_money(bytes(ewram), save_block1=SAVE_BLOCK1) == 20312


def test_reads_money_from_dump() -> None:
    ewram = _ewram()
    struct.pack_into("<I", ewram, SAVE_BLOCK1 + MONEY_OFFSET - EWRAM_BASE, 312)
    assert read_money_from_dump(_dump(bytes(ewram))) == 312


def test_money_outside_dump_is_reported() -> None:
    with pytest.raises(DumpError, match="outside"):
        read_money(bytearray(16), save_block1=SAVE_BLOCK1)


def test_dump_with_null_pointer() -> None:
    dump = _dump(bytes(_ewram()), save_block1=0)
    with pytest.raises(DumpError, match="null"):
        read_items_from_dump(dump)


def test_zero_slots_is_rejected() -> None:
    with pytest.raises(ValueError, match="positive"):
        read_pocket(bytes(_ewram()), save_block1=SAVE_BLOCK1, offset=KEY_ITEMS_OFFSET, slots=0)


def test_save_block1_below_ewram_is_reported() -> None:
    # The dump check needs both bounds: a pointer under EWRAM_BASE is as broken
    # as one past the end, and must not read from the front of the buffer.
    with pytest.raises(DumpError, match="outside"):
        read_pocket(bytes(_ewram()), save_block1=EWRAM_BASE - 4, offset=0)
