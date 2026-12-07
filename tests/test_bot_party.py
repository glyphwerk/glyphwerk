"""Tests for the party reader (synthetic buffers, no game data)."""
from __future__ import annotations

import struct

import pytest

from glyphwerk.bot.live import EWRAM_BASE, DumpError
from glyphwerk.bot.party import PARTY_SLOTS, PLAYER_PARTY_ADDR, SLOT_SIZE, read_party


def _ewram() -> bytearray:
    return bytearray(0x30000)


def _slot(
    ewram: bytearray,
    index: int,
    *,
    pid: int = 0xBFF37867,
    level: int = 8,
    hp: int = 25,
    max_hp: int = 25,
    species: int = 152,
    moves: tuple[int, int, int, int] = (33, 45, 75, 77),
    pp: tuple[int, int, int, int] = (35, 15, 25, 35),
    status: int = 0,
    item: int = 0,
    experience: int = 381,
    nickname: bytes = b"\xad\xff",
) -> None:
    start = PLAYER_PARTY_ADDR - EWRAM_BASE + index * SLOT_SIZE
    struct.pack_into("<I", ewram, start, pid)
    ewram[start + 0x08:start + 0x12] = nickname.ljust(10, b"\x00")[:10]
    struct.pack_into("<I", ewram, start + 0x50, status)
    ewram[start + 0x54] = level
    struct.pack_into("<H", ewram, start + 0x56, hp)
    struct.pack_into("<H", ewram, start + 0x58, max_hp)
    data = start + 0x20
    struct.pack_into("<HHI", ewram, data, species, item, experience)
    struct.pack_into("<4H", ewram, data + 12, *moves)
    ewram[data + 20:data + 24] = bytes(pp)


def test_reads_one_member() -> None:
    ewram = _ewram()
    _slot(ewram, 0)
    members = read_party(bytes(ewram))
    assert len(members) == 1
    member = members[0]
    assert member.slot == 0
    assert member.species == 152
    assert member.level == 8
    assert member.hp == 25
    assert member.max_hp == 25
    assert member.moves == (33, 45, 75, 77)
    assert member.pp == (35, 15, 25, 35)
    assert member.nickname == b"\xad"
    assert member.fainted is False


def test_skips_empty_slots() -> None:
    ewram = _ewram()
    _slot(ewram, 0)
    _slot(ewram, 2, pid=0xBFF37868, level=9, hp=0, max_hp=27, species=153)
    members = read_party(bytes(ewram))
    assert [member.slot for member in members] == [0, 2]
    assert members[1].fainted is True


def test_skips_implausible_slots() -> None:
    ewram = _ewram()
    _slot(ewram, 0, level=0)
    _slot(ewram, 1, max_hp=0)
    _slot(ewram, 2, hp=30, max_hp=25)
    _slot(ewram, 3, level=101)
    assert read_party(bytes(ewram)) == []


def test_empty_party() -> None:
    assert read_party(_ewram()) == []


def test_rejects_short_buffer() -> None:
    with pytest.raises(DumpError, match="outside"):
        read_party(bytearray(16))


def test_custom_base_and_slot_count() -> None:
    ewram = _ewram()
    base = 0x02010000
    start = base - EWRAM_BASE
    struct.pack_into("<I", ewram, start, 0x12345678)
    ewram[start + 0x54] = 5
    struct.pack_into("<H", ewram, start + 0x56, 19)
    struct.pack_into("<H", ewram, start + 0x58, 19)
    members = read_party(bytes(ewram), base=base, slots=1)
    assert len(members) == 1
    assert members[0].slot == 0
    assert members[0].hp == 19


def test_slot_count_is_six() -> None:
    assert PARTY_SLOTS == 6
