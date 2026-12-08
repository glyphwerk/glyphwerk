"""Read the bag pockets out of an EWRAM dump.

The party reader (:mod:`glyphwerk.bot.party`) answers "what is in the team";
the bot also has to answer "what can I use and what should I buy". Both live
in ``SaveBlock1``. The party sits at a fixed EWRAM address, the bag does not:
``SaveBlock1`` is allocated at runtime, so the pocket is reached through the
pointer in IWRAM (``live.SAVE_BLOCK1_POINTER``) and an offset inside that
block.

FireRed/CFRU store every pocket as a fixed array of ``4``-byte slots::

    u16 itemId;   // 0 marks the end of the pocket
    u16 quantity;

``SaveBlock1 + 0x298`` is the Items pocket with 30 slots. Measured on Radical
Red 4.1: the bag screen showed exactly one item ("Big Nugget" x1) and the dump
held exactly one populated slot (``id 13``, ``quantity 1``) followed by 29
empty ones. Item *names* are not shipped with this module on purpose - the
reader reports ids and quantities only, the same way the party reader reports
species and move ids. The tests build small synthetic buffers.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from glyphwerk.bot.live import (
    EWRAM_BASE,
    IWRAM_BASE,
    SAVE_BLOCK1_POINTER,
    DumpError,
    MemoryDump,
)

#: Measured on Radical Red 4.1 (FireRed/CFRU), relative to ``SaveBlock1``.
ITEMS_POCKET_OFFSET = 0x298
POCKET_SLOTS = 30
SLOT_SIZE = 4

#: Gen 3 never stores more than 99 of one item in a bag pocket.
MAX_STACK = 99


@dataclass(frozen=True)
class ItemSlot:
    """One populated slot of a bag pocket."""

    slot: int
    item: int
    quantity: int


def read_items(
    ewram: bytes,
    *,
    save_block1: int,
    offset: int = ITEMS_POCKET_OFFSET,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return every populated slot of the Items pocket in ``ewram``.

    ``save_block1`` is the runtime address of ``SaveBlock1`` (read it from
    IWRAM, or pass :func:`read_items_from_dump` a whole dump). An empty pocket
    is not an error: its first slot has a zero id.
    """
    if slots < 1:
        raise ValueError("slots must be positive")
    start = save_block1 + offset - EWRAM_BASE
    end = start + slots * SLOT_SIZE
    if start < 0 or end > len(ewram):
        raise DumpError(
            f"bag pocket 0x{save_block1 + offset:08X} (+{slots} slots) is "
            f"outside the {len(ewram)}-byte EWRAM dump"
        )

    items: list[ItemSlot] = []
    for slot in range(slots):
        item, quantity = struct.unpack_from("<HH", ewram, start + slot * SLOT_SIZE)
        if item == 0:
            break
        if not 1 <= quantity <= MAX_STACK:
            # A populated id with an impossible count is a torn write, not an
            # item; skip it instead of reporting a bogus stack.
            continue
        items.append(ItemSlot(slot=slot, item=item, quantity=quantity))
    return items


def read_items_from_dump(
    dump: MemoryDump,
    *,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
    offset: int = ITEMS_POCKET_OFFSET,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return the Items pocket of a three-buffer dump.

    The IWRAM slot is validated first: a null slot means the overworld has not
    been loaded yet, and a non-EWRAM value means the game moved
    ``SaveBlock1``. Both are reported instead of being read as garbage.
    """
    slot = save_block1_pointer - IWRAM_BASE
    if slot < 0 or slot + 4 > len(dump.iwram):
        raise DumpError(
            f"SaveBlock1 pointer {save_block1_pointer:#010X} is outside IWRAM"
        )
    save_block1 = struct.unpack_from("<I", dump.iwram, slot)[0]
    if save_block1 == 0:
        raise DumpError("SaveBlock1 pointer is null; the overworld is not loaded")
    if not EWRAM_BASE <= save_block1 < EWRAM_BASE + len(dump.ewram):
        raise DumpError(
            f"SaveBlock1 {save_block1:#010X} is outside the EWRAM dump"
        )
    return read_items(
        dump.ewram, save_block1=save_block1, offset=offset, slots=slots
    )
