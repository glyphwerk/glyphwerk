"""The battle move table is plain binary data and must not guess."""
from __future__ import annotations

import pytest

from glyphwerk.rom.moves import (
    MOVE_COUNT,
    MOVE_SIZE,
    MOVE_TABLE_OFFSET,
    MoveTableError,
    read_move,
)

OFFSET = 0x40
COUNT = 3


def image(*entries: tuple[int, ...]) -> bytes:
    """A small ROM stand-in whose table lives at ``OFFSET``."""
    rom = bytearray(OFFSET + COUNT * MOVE_SIZE)
    for index, entry in enumerate(entries):
        at = OFFSET + index * MOVE_SIZE
        rom[at:at + len(entry)] = bytes(entry)
    return bytes(rom)


def test_reads_power_type_accuracy_and_pp():
    rom = image((0, 40, 12, 100, 25, 0, 0, 0, 0, 0, 0, 0))
    move = read_move(rom, 1, offset=OFFSET, count=COUNT)
    assert (move.power, move.type_id, move.accuracy, move.pp) == (40, 12, 100, 25)
    assert move.type_name == "grass"
    assert not move.is_status


def test_a_zero_power_move_is_a_status_move():
    rom = image(
        (0, 40, 12, 100, 25, 0, 0, 0, 0, 0, 0, 0),
        (45, 0, 0, 100, 40, 0, 0, 0, 0, 0, 0, 0),
    )
    growl = read_move(rom, 2, offset=OFFSET, count=COUNT)
    assert growl.is_status
    assert growl.effect == 45
    assert growl.type_name == "normal"


def test_the_secondary_bytes_are_reported():
    rom = image((19, 0, 3, 85, 10, 30, 8, 1, 0x10, 0x20, 0x00, 0x00))
    move = read_move(rom, 1, offset=OFFSET, count=COUNT)
    assert (move.effect_chance, move.target, move.priority) == (30, 8, 1)
    assert move.flags == 0x2010


def test_cfru_types_shift_fire_and_later_by_one():
    """Slot 9 is the unused Gen 3 type, so Water is 11 and Fairy is 18."""
    assert read_move(image((0, 40, 11, 100, 25, 0, 0, 0)), 1,
                     offset=OFFSET, count=COUNT).type_name == "water"
    assert read_move(image((0, 40, 10, 100, 25, 0, 0, 0)), 1,
                     offset=OFFSET, count=COUNT).type_name == "fire"
    assert read_move(image((0, 80, 18, 100, 10, 0, 0, 0)), 1,
                     offset=OFFSET, count=COUNT).type_name == "fairy"


def test_the_unused_type_slot_is_refused():
    move = read_move(image((0, 40, 9, 100, 25, 0, 0, 0)), 1,
                     offset=OFFSET, count=COUNT)
    with pytest.raises(MoveTableError, match="unused"):
        _ = move.type_name


def test_move_zero_and_ids_past_the_table_are_refused():
    rom = image((0, 40, 12, 100, 25, 0, 0, 0))
    with pytest.raises(MoveTableError, match="outside the table"):
        read_move(rom, 0, offset=OFFSET, count=COUNT)
    with pytest.raises(MoveTableError, match="outside the table"):
        read_move(rom, COUNT + 1, offset=OFFSET, count=COUNT)
    with pytest.raises(MoveTableError, match="must be an integer"):
        read_move(rom, "1", offset=OFFSET, count=COUNT)  # type: ignore[arg-type]


def test_a_short_image_is_refused():
    rom = image((0, 40, 12, 100, 25, 0, 0, 0))
    with pytest.raises(MoveTableError, match=r"at 0x40 is outside the 75-byte image"):
        read_move(rom[:OFFSET + 11], 1, offset=OFFSET, count=COUNT)


def test_an_entry_shorter_than_eight_bytes_is_refused():
    with pytest.raises(MoveTableError, match="at least 8 bytes"):
        read_move(image((0, 40, 12, 100, 25, 0, 0, 0)), 1,
                  offset=OFFSET, count=COUNT, size=4)


def test_the_layout_constants_describe_one_entry():
    """A guard against a silent change of the shipped numbers."""
    assert MOVE_SIZE == 12
    assert MOVE_TABLE_OFFSET == 0x250C10
    assert MOVE_COUNT == 355
