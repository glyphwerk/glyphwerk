"""The battle move table: power, type, accuracy and PP per move id.

The bot has to choose a move while the game is running. Feeding it a hand-made
table of "the moves an early starter knows" breaks as soon as another Pokémon
is on the field, so this module reads the numbers out of the ROM image itself.
Nothing here draws or decodes graphics: a move entry is plain binary data.

Layout, read out of the Radical Red 4.1 build (CFRU):

===========  ====================================================
byte 0       effect id
byte 1       power in HP; ``0`` for a status move, ``1`` for a move that
             deals fixed or effect-driven damage (Sonic Boom, Seismic Toss,
             Dragon Rage, Night Shade, Psywave, Counter, Bide, Super Fang,
             Endeavor)
byte 2       type id, see :data:`TYPE_NAMES`
byte 3       accuracy in percent, ``0`` for "cannot miss"
byte 4       PP
byte 5       secondary effect chance in percent
byte 6       target id
byte 7       priority, **signed**: Roar stores ``0xFA`` (-6), Counter
             ``0xFB`` (-5), Focus Punch ``0xFD`` (-3), Vital Throw ``0xFF``
byte 8       flags (one byte): ``0x33`` Pound, ``0x32`` Earthquake,
             ``0x12`` Thunderbolt, ``0x16`` Growl. The bits are the game's,
             so they are reported as a number instead of being decoded here
byte 9..11    zero for all 355 entries of this build, although the entry is
             twelve bytes; kept verbatim as :attr:`MoveEntry.tail` so a build
             that fills them (CFRU's z-move power / split) is not dropped
===========  ====================================================

Power, type, accuracy and PP were checked against published values for Pound
(1), Thunderbolt (85) and Earthquake (89) — the three entries
:data:`MOVE_ANCHORS` pins — and the power byte was read back for the
fixed-damage moves named above and for Growl (45), Leer (43) and Thunder Wave
(86), which store ``0``.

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

#: Moves whose published numbers pin the table: id -> (power, type, accuracy, PP).
#: Pound, Thunderbolt and Earthquake are far apart in the table, so a wrong
#: offset cannot satisfy all three by accident.
MOVE_ANCHORS: dict[int, tuple[int, int, int, int]] = {
    1: (40, 0, 100, 35),    # Pound
    85: (95, 13, 100, 15),  # Thunderbolt
    89: (100, 4, 100, 10),  # Earthquake
}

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
    tail: bytes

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
        """The table stores no power, so the move attacks nothing by itself.

        Measured on this build: a true status move stores ``0`` (Growl, Leer,
        Thunder Wave), while a move that deals fixed or effect-driven damage
        stores ``1`` (Sonic Boom, Seismic Toss, Dragon Rage, Night Shade,
        Psywave, Counter, Bide, Super Fang, Endeavor). So ``0`` is exactly the
        non-attacking row and no move with damage potential hides behind it.
        """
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
    verify: bool = True,
) -> MoveEntry:
    """Return the battle numbers of one move.

    ``offset``, ``count`` and ``size`` exist so a test can use a synthetic
    buffer and so another build can be described without copying this module.
    ``verify`` checks :data:`MOVE_ANCHORS` at the built-in offset first, so a
    foreign image fails instead of answering with plausible numbers; a test
    that builds its own table passes ``verify=False``.
    """
    if size < 8:
        # Checked first: a tiny entry size would otherwise turn every id into
        # the same offset and the bound error would blame the ROM image.
        raise MoveTableError(f"an entry needs at least 8 bytes, not {size}")
    if verify and offset == MOVE_TABLE_OFFSET and count >= max(MOVE_ANCHORS):
        # Only the built-in offset is checked: a caller who names another
        # offset is describing another image on purpose.
        check_table(rom, offset=offset, count=count, size=size)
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
    ) = struct.unpack_from("<7Bb", rom, at)
    # Byte 8 is the flags byte; folding bytes 9..11 into it hid a split/z-power
    # field on CFRU builds that use them, so the tail stays separate and raw.
    flags = rom[at + 8] if size > 8 else 0
    tail = bytes(rom[at + 9:at + size])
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
        tail=tail,
    )


def check_table(
    rom: bytes,
    *,
    offset: int = MOVE_TABLE_OFFSET,
    count: int = MOVE_COUNT,
    size: int = MOVE_SIZE,
) -> None:
    """Raise unless the anchors of the move table hold at ``offset``.

    The offset is a constant for one build. Without this check a different ROM
    image would answer every id with plausible-looking numbers instead of
    failing, which is the worst outcome for a bot: a wrong move, silently.
    """
    if size < 8:
        raise MoveTableError(f"an entry needs at least 8 bytes, not {size}")
    for move_id, expected in sorted(MOVE_ANCHORS.items()):
        if move_id > count:
            continue
        at = offset + (move_id - 1) * size
        if at < 0 or at + 5 > len(rom):
            raise MoveTableError(
                f"move {move_id} at 0x{at:X} is outside the {len(rom)}-byte image")
        # power, type, accuracy, PP; the effect id in front is not pinned.
        got = struct.unpack_from("<4B", rom, at + 1)
        if got != expected:
            raise MoveTableError(
                f"move {move_id} reads {got} but the build has {expected}: "
                f"0x{offset:X} is not this image's move table")
