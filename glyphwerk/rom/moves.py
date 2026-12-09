"""The battle move table: power, type, accuracy and PP per move id.

The bot has to choose a move while the game is running. Feeding it a hand-made
table of "the moves an early starter knows" breaks as soon as another Pokémon
is on the field, so this module reads the numbers out of the ROM image itself.
Nothing here draws or decodes graphics: a move entry is plain binary data.

Layout (verified against ten moves whose power, type, accuracy and PP are
published for the Radical Red 4.1 build):

===========  ====================================================
byte 0       effect id
byte 1       power in HP, ``0`` for a status move
byte 2       type id, see :data:`TYPE_NAMES`
byte 3       accuracy in percent, ``0`` for "cannot miss"
byte 4       PP
byte 5       secondary effect chance in percent
byte 6       target id
byte 7       priority
byte 8..11    flags, not interpreted yet
===========  ====================================================

The table ends at move 355 in this build; the bytes behind it are a different
table (the ids stop looking like moves), so :func:`read_move` refuses an id it
cannot vouch for instead of returning nonsense.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

#: File offset of move id 1 in the Radical Red 4.1 build (CFRU).
MOVE_TABLE_OFFSET = 0x250C10

#: One entry is twelve bytes (see the module docstring).
MOVE_SIZE = 12

#: Highest move id the table holds in this build.
MOVE_COUNT = 355

#: Type id to name. CFRU keeps the unused Gen 3 slot 9 (the so-called "bird"
#: type), so Fire stays at 10 and Water at 11 exactly as in plain Gen 3; Fairy
#: is appended at 18.
TYPE_NAMES: tuple[str | None, ...] = (
    "normal",     # 0
    "fighting",   # 1
    "flying",     # 2
    "poison",     # 3
    "ground",     # 4
    "rock",       # 5
    "bug",        # 6
    "ghost",      # 7
    "steel",      # 8
    None,         # 9 - unused in Gen 3, never on a move
    "fire",       # 10
    "water",      # 11
    "grass",      # 12
    "electric",   # 13
    "psychic",    # 14
    "ice",        # 15
    "dragon",     # 16
    "dark",       # 17
    "fairy",      # 18
)


class MoveTableError(ValueError):
    """The id or the ROM image cannot be answered from this table."""


@dataclass(frozen=True)
class MoveEntry:
    """One row of the battle move table."""

    move_id: int
    effect: int
    power: int
    type_id: int
    accuracy: int
    pp: int
    effect_chance: int
    target: int
    priority: int
    flags: int

    @property
    def type_name(self) -> str:
        """The type as the damage chart spells it (``"grass"``, ...)."""
        if self.type_id >= len(TYPE_NAMES):
            raise MoveTableError(f"move {self.move_id}: unknown type {self.type_id}")
        name = TYPE_NAMES[self.type_id]
        if name is None:
            raise MoveTableError(f"move {self.move_id}: type slot {self.type_id} is unused")
        return name

    @property
    def is_status(self) -> bool:
        """A move with no power does not attack, whatever its effect id says."""
        return self.power == 0


def _entry_offset(
    move_id: int,
    *,
    offset: int,
    count: int,
    size: int,
) -> int:
    if isinstance(move_id, bool) or not isinstance(move_id, int):
        raise MoveTableError(f"move id must be an integer, not {move_id!r}")
    if not 1 <= move_id <= count:
        raise MoveTableError(
            f"move id {move_id} is outside the table (1..{count}); "
            "this build stores the newer moves elsewhere"
        )
    return offset + (move_id - 1) * size


def read_move(
    rom: bytes,
    move_id: int,
    *,
    offset: int = MOVE_TABLE_OFFSET,
    count: int = MOVE_COUNT,
    size: int = MOVE_SIZE,
) -> MoveEntry:
    """Return the battle numbers of one move.

    ``offset``, ``count`` and ``size`` exist so a test can use a synthetic
    buffer and so another build can be described without copying this module.
    """
    if size < 8:
        # Checked first: a tiny entry size would otherwise turn every id into
        # the same offset and the bound error would blame the ROM image.
        raise MoveTableError(f"an entry needs at least 8 bytes, not {size}")
    at = _entry_offset(move_id, offset=offset, count=count, size=size)
    if at < 0 or at + size > len(rom):
        raise MoveTableError(
            f"move {move_id} at 0x{at:X} is outside the {len(rom)}-byte image"
        )
    (
        effect,
        power,
        type_id,
        accuracy,
        pp,
        effect_chance,
        target,
        priority,
    ) = struct.unpack_from("<8B", rom, at)
    flags = int.from_bytes(rom[at + 8:at + size], "little") if size > 8 else 0
    return MoveEntry(
        move_id=move_id,
        effect=effect,
        power=power,
        type_id=type_id,
        accuracy=accuracy,
        pp=pp,
        effect_chance=effect_chance,
        target=target,
        priority=priority,
        flags=flags,
    )
