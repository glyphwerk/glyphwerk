"""Read the player party out of an EWRAM dump.

Vanilla Gen 3 encrypts the four 12-byte substructs of every Pokémon and orders
them by ``PID % 24``. CFRU (Radical Red) instead keeps the substructs in the
fixed growth/attacks/EVs/misc order and stores them in plain text, which makes
the party readable without a decryption key. This module validates every slot
before reporting it: a slot is only returned when it has a non-zero PID, a
level in ``1..100`` and a non-zero maximum HP.

The base address is the vanilla FireRed/BPRE ``gPlayerParty`` EWRAM address
``0x02024284`` (not a ROM offset). It was verified on Radical Red 4.1: after
the Pokécenter healed the starter, that address held ``level 8``, ``25/25 HP``
and the moves ``Tackle/Growl/Razor Leaf/PoisonPowder``. A hack with a different
EWRAM layout passes its own ``base``. No game data is shipped with this
module; the tests build small synthetic buffers.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from glyphwerk.bot.live import EWRAM_BASE, DumpError

#: Measured on Radical Red 4.1 (FireRed/CFRU, EWRAM address).
PLAYER_PARTY_ADDR = 0x02024284
SLOT_SIZE = 100
PARTY_SLOTS = 6

_OFF_DATA = 0x20
_OFF_STATUS = 0x50
_OFF_LEVEL = 0x54
_OFF_HP = 0x56
_OFF_MAX_HP = 0x58

_DATA_GROWTH = 0
_DATA_MOVES = 12
_DATA_PP = 20


@dataclass(frozen=True)
class PartyMember:
    """One validated party slot."""

    slot: int
    species: int
    item: int
    experience: int
    level: int
    hp: int
    max_hp: int
    status: int
    moves: tuple[int, int, int, int]
    pp: tuple[int, int, int, int]
    nickname: bytes

    @property
    def fainted(self) -> bool:
        return self.hp == 0


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def read_party(
    ewram: bytes,
    *,
    base: int = PLAYER_PARTY_ADDR,
    slots: int = PARTY_SLOTS,
) -> list[PartyMember]:
    """Return every valid party slot in ``ewram`` (an EWRAM dump)."""
    if slots < 1:
        raise ValueError("slots must be positive")
    offset = base - EWRAM_BASE
    end = offset + slots * SLOT_SIZE
    if offset < 0 or end > len(ewram):
        raise DumpError(
            f"party 0x{base:08X} (+{slots} slots) is outside the {len(ewram)}-byte EWRAM dump"
        )

    members: list[PartyMember] = []
    for slot in range(slots):
        start = offset + slot * SLOT_SIZE
        pid = struct.unpack_from("<I", ewram, start)[0]
        if pid == 0:
            continue
        level = ewram[start + _OFF_LEVEL]
        max_hp = _u16(ewram, start + _OFF_MAX_HP)
        if not 1 <= level <= 100 or max_hp == 0:
            continue
        hp = _u16(ewram, start + _OFF_HP)
        if hp > max_hp:
            continue
        data = start + _OFF_DATA
        species = _u16(ewram, data + _DATA_GROWTH)
        item = _u16(ewram, data + _DATA_GROWTH + 2)
        experience = struct.unpack_from("<I", ewram, data + _DATA_GROWTH + 4)[0]
        moves = struct.unpack_from("<4H", ewram, data + _DATA_MOVES)
        pp = tuple(ewram[data + _DATA_PP + index] for index in range(4))
        nickname = ewram[start + 0x08:start + 0x12].split(b"\xff", 1)[0]
        members.append(
            PartyMember(
                slot=slot,
                species=species,
                item=item,
                experience=experience,
                level=level,
                hp=hp,
                max_hp=max_hp,
                status=struct.unpack_from("<I", ewram, start + _OFF_STATUS)[0],
                moves=(moves[0], moves[1], moves[2], moves[3]),
                pp=(pp[0], pp[1], pp[2], pp[3]),
                nickname=nickname,
            )
        )
    return members
