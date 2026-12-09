"""Read the bag pockets and the wallet out of an EWRAM dump.

The party reader (:mod:`glyphwerk.bot.party`) answers "what is in the team";
the bot also has to answer "what can I use and what should I buy". The bag
lives in ``SaveBlock1``. ``SaveBlock1`` is allocated at runtime, so a pocket is
reached through the pointer in IWRAM (``live.SAVE_BLOCK1_POINTER``) plus a
fixed struct offset.

Radical Red 4.1 (FireRed/CFRU) stores each pocket as a fixed array of ``4``
byte slots::

    u16 itemId;   // 0 marks the end of the pocket
    u16 quantity;

The offsets below were measured on the running game, not copied from a
decompilation, and each was checked against what the bag screen shows:

====================  ==========  =========================================
pocket                offset      screen check
====================  ==========  =========================================
Items                 ``0x165F4`` bag tab "Items": Big Nugget, then Potion
                                  x12 after buying twelve (900 spent); the
                                  RAM grew from ``(115, 1)`` to
                                  ``(115, 1), (13, 12)``
PC items (not bag)    ``0x298``   Potion x1 - stayed ``(13, 1)`` through
                                  the purchase, so this is the PC box
key items             ``0x16CFC`` Teachy TV, Berry Pouch, Exp. Share,
                                  Stat Scanner - all x1
Poké Balls            ``0x16E28`` Poké Ball x2 (or x29 on a full save)
money                 ``0x290``   u32, matched every purchase and sale
                                  (4232 -> 4157 -> 3332 at 75 each)
====================  ==========  =========================================

``0x298`` is the trap this module used to fall into: it *looks* like a bag
pocket because it holds one item that the bag screen can also show. Twelve
Potions bought in the Violet City mart left it at ``(13, 1)`` while the new
stack appeared at ``0x165F4`` - so ``0x298`` is the PC box and reading it
would have told the bot it owned an item it could not use in battle. The two
pockets are now asserted apart by a test.

The TM/HM and Berry pockets are **not** covered: their offsets were never
verified against the bag screen, and a guessed offset would answer "you own a
TM" from unrelated bytes. :func:`read_pocket` takes any offset, so a measured
one can be passed in without touching this module.

Item *names* are not shipped with this module on purpose - the reader reports
ids and quantities only, the same way the party reader reports species and move
ids. The tests build small synthetic buffers.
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
PC_ITEMS_OFFSET = 0x0298
ITEMS_OFFSET = 0x165F4
KEY_ITEMS_OFFSET = 0x16CFC
POKE_BALLS_OFFSET = 0x16E28
MONEY_OFFSET = 0x0290

#: Pockets are read with the bag's maximum slot count; the ``0`` id still ends
#: the list early, so a smaller pocket costs nothing.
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


def read_pocket(
    ewram: bytes,
    *,
    save_block1: int,
    offset: int,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return every populated slot of one pocket in ``ewram``.

    ``save_block1`` is the runtime address of ``SaveBlock1`` (read it from
    IWRAM, or pass :func:`read_pocket_from_dump` a whole dump). An empty pocket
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


def read_items(
    ewram: bytes,
    *,
    save_block1: int,
    offset: int = ITEMS_OFFSET,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return the Items pocket (bag tab "Items")."""
    return read_pocket(
        ewram, save_block1=save_block1, offset=offset, slots=slots
    )


def read_key_items(
    ewram: bytes,
    *,
    save_block1: int,
    offset: int = KEY_ITEMS_OFFSET,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return the key-items pocket (bag tab "Basisitems")."""
    return read_pocket(
        ewram, save_block1=save_block1, offset=offset, slots=slots
    )


def read_pokeballs(
    ewram: bytes,
    *,
    save_block1: int,
    slots: int = POCKET_SLOTS,
) -> list[ItemSlot]:
    """Return the Poké Balls pocket (bag tab "Pokébälle")."""
    return read_pocket(
        ewram, save_block1=save_block1, offset=POKE_BALLS_OFFSET, slots=slots
    )


def _save_block1(dump: MemoryDump, pointer_slot: int) -> int:
    slot = pointer_slot - IWRAM_BASE
    if slot < 0 or slot + 4 > len(dump.iwram):
        raise DumpError(
            f"SaveBlock1 pointer {pointer_slot:#010X} is outside IWRAM"
        )
    save_block1 = struct.unpack_from("<I", dump.iwram, slot)[0]
    if save_block1 == 0:
        raise DumpError("SaveBlock1 pointer is null; the overworld is not loaded")
    if not EWRAM_BASE <= save_block1 < EWRAM_BASE + len(dump.ewram):
        raise DumpError(
            f"SaveBlock1 {save_block1:#010X} is outside the EWRAM dump"
        )
    return save_block1


def read_pocket_from_dump(
    dump: MemoryDump,
    *,
    offset: int,
    slots: int = POCKET_SLOTS,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
) -> list[ItemSlot]:
    """Return one pocket from a three-buffer dump."""
    return read_pocket(
        dump.ewram,
        save_block1=_save_block1(dump, save_block1_pointer),
        offset=offset,
        slots=slots,
    )


def read_items_from_dump(
    dump: MemoryDump,
    *,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
) -> list[ItemSlot]:
    """Return the Items pocket of a three-buffer dump."""
    return read_pocket_from_dump(
        dump, offset=ITEMS_OFFSET, save_block1_pointer=save_block1_pointer
    )


def read_key_items_from_dump(
    dump: MemoryDump,
    *,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
) -> list[ItemSlot]:
    """Return the key-items pocket of a three-buffer dump."""
    return read_pocket_from_dump(
        dump, offset=KEY_ITEMS_OFFSET, save_block1_pointer=save_block1_pointer
    )


def read_pokeballs_from_dump(
    dump: MemoryDump,
    *,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
) -> list[ItemSlot]:
    """Return the Poké Balls pocket of a three-buffer dump."""
    return read_pocket_from_dump(
        dump, offset=POKE_BALLS_OFFSET, save_block1_pointer=save_block1_pointer
    )


def read_money(
    ewram: bytes,
    *,
    save_block1: int,
) -> int:
    """Return the wallet (``SaveBlock1 + 0x290``) as an unsigned 32-bit value."""
    start = save_block1 + MONEY_OFFSET - EWRAM_BASE
    if start < 0 or start + 4 > len(ewram):
        raise DumpError(
            f"money slot 0x{save_block1 + MONEY_OFFSET:08X} is outside the "
            f"{len(ewram)}-byte EWRAM dump"
        )
    return struct.unpack_from("<I", ewram, start)[0]


def read_money_from_dump(
    dump: MemoryDump,
    *,
    save_block1_pointer: int = SAVE_BLOCK1_POINTER,
) -> int:
    """Return the wallet from a three-buffer dump."""
    return read_money(
        dump.ewram, save_block1=_save_block1(dump, save_block1_pointer)
    )
