"""The battle move table is plain binary data and must not guess."""
from __future__ import annotations

import pytest

from glyphwerk.rom.moves import (
    MOVE_ANCHORS,
    MOVE_COUNT,
    MOVE_SIZE,
    MOVE_TABLE_OFFSET,
    MoveTableError,
    check_table,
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
    # Byte 8 is the flags byte; bytes 9..11 are a separate, unread field.
    assert move.flags == 0x10
    assert move.tail == b"\x20\x00\x00"


def test_a_negative_priority_stays_negative():
    """Roar stores 0xFA: read unsigned it would sort ahead of every attack."""
    rom = image((0, 0, 0, 100, 20, 0, 0, 0xFA, 0x12, 0, 0, 0))
    assert read_move(rom, 1, offset=OFFSET, count=COUNT).priority == -6
    rom = image((0, 0, 0, 100, 20, 0, 0, 0xFB, 0x11, 0, 0, 0))
    assert read_move(rom, 1, offset=OFFSET, count=COUNT).priority == -5


def test_cfru_keeps_the_unused_slot_and_appends_fairy():
    """Slot 9 stays unused, so Fire is still 10 and Water 11; Fairy is 18."""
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


def test_the_default_table_bounds_are_inclusive():
    rom = bytearray(MOVE_TABLE_OFFSET + MOVE_COUNT * MOVE_SIZE)
    rom[MOVE_TABLE_OFFSET + (MOVE_COUNT - 1) * MOVE_SIZE] = 52
    assert read_move(bytes(rom), MOVE_COUNT, verify=False).effect == 52
    with pytest.raises(MoveTableError, match="outside the table"):
        read_move(bytes(rom), MOVE_COUNT + 1, verify=False)


def test_a_table_offset_past_the_image_is_reported_as_such():
    with pytest.raises(MoveTableError, match="outside the .*-byte image"):
        read_move(b"\x00" * 16, 1, verify=False)


def test_an_entry_smaller_than_the_eight_header_bytes_is_refused():
    with pytest.raises(MoveTableError, match="at least 8 bytes"):
        read_move(b"\x00" * 64, 1, offset=0, count=4, size=4)


def test_the_last_id_of_the_default_range_is_readable_and_the_next_is_not():
    """The bound is the table's, not the caller's: 355 in, 356 out."""
    entries = [(0, 40, 0, 100, 35, 0, 0, 0)] * 355
    rom = b"\0" * OFFSET + b"".join(bytes(e) + b"\0" * (MOVE_SIZE - len(e))
                                   for e in entries)
    assert read_move(rom, 355, offset=OFFSET).power == 40
    with pytest.raises(MoveTableError, match="outside the table"):
        read_move(rom, MOVE_COUNT + 1, offset=OFFSET)


def test_check_table_accepts_the_three_anchor_moves():
    rom = bytearray(OFFSET + MOVE_COUNT * MOVE_SIZE)
    for move_id, (power, type_id, accuracy, pp) in MOVE_ANCHORS.items():
        at = OFFSET + (move_id - 1) * MOVE_SIZE
        rom[at:at + 8] = bytes((0, power, type_id, accuracy, pp, 0, 0, 0))
    check_table(bytes(rom), offset=OFFSET, count=MOVE_COUNT)


def test_check_table_refuses_a_table_that_does_not_hold_pound():
    rom = bytearray(OFFSET + MOVE_COUNT * MOVE_SIZE)
    for move_id, (power, type_id, accuracy, pp) in MOVE_ANCHORS.items():
        at = OFFSET + (move_id - 1) * MOVE_SIZE
        rom[at:at + 8] = bytes((0, power, type_id, accuracy, pp, 0, 0, 0))
    rom[OFFSET + 3] = 90  # Pound's accuracy changed: this is another image
    with pytest.raises(MoveTableError, match="is not this image's move table"):
        check_table(bytes(rom), offset=OFFSET, count=MOVE_COUNT)


def test_a_fixed_damage_move_stores_one_and_is_not_a_status_move():
    """Measured rows: Sonic Boom, Seismic Toss and friends carry power 1."""
    rom = image((0x82, 1, 0, 90, 20, 0, 0, 0),
                (0x12, 0, 0, 100, 40, 0, 8, 0))
    sonic_boom = read_move(rom, 1, offset=OFFSET, count=COUNT)
    growl = read_move(rom, 2, offset=OFFSET, count=COUNT)
    assert (sonic_boom.power, sonic_boom.is_status) == (1, False)
    assert (growl.power, growl.is_status) == (0, True)


def test_the_default_offset_refuses_an_image_that_does_not_hold_pound():
    """A foreign image must not answer with numbers that merely look like moves."""
    blank = bytes(MOVE_TABLE_OFFSET + MOVE_COUNT * MOVE_SIZE)
    with pytest.raises(MoveTableError, match="is not this image's move table"):
        read_move(blank, 1)
