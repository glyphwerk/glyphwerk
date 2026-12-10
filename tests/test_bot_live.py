"""Tests for the live map reader (synthetic buffers, no game data)."""
from __future__ import annotations

import json
import struct

import pytest

from glyphwerk.bot.live import (
    CFRU_BEHAVIOR_OFFSET,
    EWRAM_BASE,
    ROM_BASE,
    DumpError,
    MemoryDump,
    find_header,
    format_map,
    read_live_map,
)
from glyphwerk.bot.world import World

LAYOUT = 0x08001000
BORDER = 0x08002000
BLOCKS = 0x08002100
PRIMARY = 0x08003000
SECONDARY = 0x08003400
METATILES_PRIMARY = 0x08003800
ATTRS_PRIMARY = 0x08003900
METATILES_SECONDARY = 0x08003A00
ATTRS_SECONDARY = 0x08003B00
EVENTS = 0x08004000
OBJECTS = 0x080040E0
WARPS = 0x08004100
COORDS = 0x08004120
BGS = 0x08004140
CONNECTIONS = 0x08004200
CONNECTION_ARRAY = 0x08004220
HEADER_OFF = 0x1234


def _off(ptr: int) -> int:
    return ptr - ROM_BASE


def _put32(rom: bytearray, ptr: int, value: int) -> None:
    struct.pack_into("<I", rom, _off(ptr), value)


def _make_rom() -> bytes:
    rom = bytearray(0x6000)
    # MapLayout: width, height, border, blocks, primary, secondary.
    struct.pack_into("<iiIIII", rom, _off(LAYOUT), 5, 4, BORDER, BLOCKS, PRIMARY, SECONDARY)
    # Collision: (1,1) blocked, the rest free.
    blocks = [(1 << 10) if (x, y) == (1, 1) else 0 for y in range(4) for x in range(5)]
    struct.pack_into("<20H", rom, _off(BLOCKS), *blocks)
    # Block (4,0) is metatile 7, whose behaviour is 0x65 (south arrow warp).
    struct.pack_into("<H", rom, _off(BLOCKS) + 2 * 4, 7)
    struct.pack_into("<I", rom, _off(ATTRS_PRIMARY) + 7 * 4, 0x65)
    _put32(rom, PRIMARY + 0x0C, METATILES_PRIMARY)
    _put32(rom, PRIMARY + CFRU_BEHAVIOR_OFFSET, ATTRS_PRIMARY)
    _put32(rom, SECONDARY + 0x0C, METATILES_SECONDARY)
    _put32(rom, SECONDARY + CFRU_BEHAVIOR_OFFSET, ATTRS_SECONDARY)
    # MapEvents: 1 object, 2 warps, 1 coord, 1 bg.
    rom[_off(EVENTS):_off(EVENTS) + 4] = bytes([1, 2, 1, 1])
    struct.pack_into("<4I", rom, _off(EVENTS) + 4, OBJECTS, WARPS, COORDS, BGS)
    # ObjectEvent: local 3, graphics 61, at (2,1), trainer with sight 3.
    obj = bytearray(24)
    obj[0] = 3
    obj[1] = 61
    obj[2] = 0
    struct.pack_into("<hh", obj, 4, 2, 1)
    obj[8] = 3
    obj[9] = 7
    obj[12] = 1
    obj[13] = 3
    struct.pack_into("<I", obj, 16, 0x08005020)
    struct.pack_into("<H", obj, 20, 0x0123)
    rom[_off(OBJECTS):_off(OBJECTS) + 24] = obj
    struct.pack_into("<hhBBBB", rom, _off(WARPS), 4, 0, 3, 0, 1, 0)
    struct.pack_into("<hhBBBB", rom, _off(WARPS) + 8, 2, 3, 0, 2, 0, 4)
    # CoordEvent: x, y, elevation, trigger, index, padding, script.
    struct.pack_into("<hhHHH", rom, _off(COORDS), 3, 1, 0, 0x4050, 1)
    struct.pack_into("<I", rom, _off(COORDS) + 12, 0x08005000)
    # BgEvent: x, y, elevation, kind, padding, script.
    struct.pack_into("<hhBBH", rom, _off(BGS), 0, 2, 0, 5, 0)
    struct.pack_into("<I", rom, _off(BGS) + 8, 0x08005010)
    # MapConnections (CFRU): s32 count, pointer, then 12-byte entries:
    # u8 direction (1=south, 2=north, 3=west, 4=east), pad3, s32 offset,
    # map group, map num, pad2.
    struct.pack_into("<iI", rom, _off(CONNECTIONS), 2, CONNECTION_ARRAY)
    struct.pack_into("<B3xiBB2x", rom, _off(CONNECTION_ARRAY), 1, 12, 3, 20)
    struct.pack_into("<B3xiBB2x", rom, _off(CONNECTION_ARRAY) + 12, 4, 10, 3, 21)
    return bytes(rom)


def _make_dump(*, events: int = EVENTS, connections: int = 0,
               ewram_extra_off: int | None = None) -> MemoryDump:
    rom = bytearray(_make_rom())
    # A second layout whose block table does not fit: 500x500 blocks need more
    # ROM than exists, so it must never be mistaken for a live map.
    rom.extend(bytes(0x7000 - len(rom)))
    bad_layout = 0x08006800
    struct.pack_into("<iiIIII", rom, _off(bad_layout), 500, 500, BORDER, BLOCKS, PRIMARY, SECONDARY)
    ewram = bytearray(0x40000)
    iwram = bytearray(0x8000)
    if ewram_extra_off is not None:
        struct.pack_into("<I", ewram, ewram_extra_off, bad_layout)
    struct.pack_into("<4I", ewram, HEADER_OFF, LAYOUT, events, 0, connections)
    return MemoryDump(rom=bytes(rom), ewram=bytes(ewram), iwram=bytes(iwram))


def test_reads_layout_collision_and_events() -> None:
    live = read_live_map(_make_dump())
    assert (live.width, live.height) == (5, 4)
    assert live.rows == [".....", ".#...", ".....", "....."]
    assert live.header_addr == EWRAM_BASE + HEADER_OFF
    assert live.layout_addr == LAYOUT

    first = live.warps[0]
    assert (first.x, first.y) == (4, 0)
    assert (first.elevation, first.warp_id) == (3, 0)
    assert (first.map_group, first.map_num) == (0, 1)
    assert first.metatile == 7
    assert first.behavior == 0x65
    assert (live.warps[1].map_group, live.warps[1].map_num) == (4, 0)

    assert [(c.x, c.y, c.trigger, c.index) for c in live.coords] == [(3, 1, 0x4050, 1)]
    assert live.coords[0].script == 0x08005000
    assert [(b.x, b.y, b.kind) for b in live.bgs] == [(0, 2, 5)]
    assert live.bgs[0].script == 0x08005010
    assert live.issues == []


def test_reads_object_events() -> None:
    live = read_live_map(_make_dump())
    assert len(live.objects) == 1
    obj = live.objects[0]
    assert (obj.x, obj.y, obj.local_id, obj.graphics) == (2, 1, 3, 61)
    assert (obj.kind, obj.elevation, obj.movement) == (0, 3, 7)
    assert (obj.trainer_type, obj.trainer_sight) == (1, 3)
    assert obj.script == 0x08005020
    assert obj.flag == 0x0123
    payload = live.to_dict()
    assert payload["objects"][0]["graphics"] == 61
    assert payload["objects"][0]["flag"] == 0x0123


def test_skips_decoy_header_with_bad_events() -> None:
    live = read_live_map(_make_dump(ewram_extra_off=0x100))
    assert live.header_addr == EWRAM_BASE + HEADER_OFF


def test_reports_out_of_rom_event_table() -> None:
    live = read_live_map(_make_dump(events=0x0800FFFC))
    assert live.warps == [] and live.coords == [] and live.bgs == []
    assert any("event pointer" in issue for issue in live.issues)


def test_missing_header_raises() -> None:
    dump = MemoryDump(rom=bytes(0x6000), ewram=bytes(0x100), iwram=bytes(0x100))
    with pytest.raises(DumpError, match="gMapHeader"):
        find_header(dump)


def test_bad_layout_pointer_is_not_a_header() -> None:
    rom = bytearray(0x6000)
    # width/height plausible, but the tileset pointers are outside the ROM.
    struct.pack_into("<iiIIII", rom, _off(LAYOUT), 5, 4, BORDER, BLOCKS, 0x09000000, SECONDARY)
    ewram = bytearray(0x40000)
    struct.pack_into("<4I", ewram, HEADER_OFF, LAYOUT, EVENTS, 0, 0)
    with pytest.raises(DumpError):
        find_header(MemoryDump(bytes(rom), bytes(ewram), bytes(0x8000)))


def test_to_world_is_one_map_and_notes_unresolved_warps() -> None:
    world = read_live_map(_make_dump()).to_world()
    assert world.maps[(0, 0)] == [".....", ".#...", ".....", "....."]
    assert world.npc_flags[(0, 0, 2, 1)] == [0x0123]
    assert any("unresolved" in issue for issue in world.issues)


def test_to_world_blocks_object_tiles_until_their_flag_is_set() -> None:
    from glyphwerk.bot.router import LiveFlags

    world = read_live_map(_make_dump()).to_world()
    static = world.to_graph()
    assert static.is_walkable(0, 0, 2, 1) is False
    assert static.is_walkable(0, 0, 3, 1) is True
    with_flag = world.to_graph(LiveFlags(overrides={0x0123: True}))
    assert with_flag.is_walkable(0, 0, 2, 1) is True


def _rebuild(dump: MemoryDump, mutate) -> MemoryDump:
    rom = bytearray(dump.rom)
    mutate(rom)
    return MemoryDump(bytes(rom), dump.ewram, dump.iwram)


def test_reads_border_connections() -> None:
    live = read_live_map(_make_dump(connections=CONNECTIONS))
    assert [(c.direction_key, c.offset, c.map_group, c.map_num)
            for c in live.connections] == [("D", 12, 3, 20), ("R", 10, 3, 21)]
    assert live.issues == []
    assert live.to_dict()["connections"][0]["direction_key"] == "D"
    assert "connection R offset 10 -> map 3.21" in format_map(live)


def test_negative_connection_offset_is_signed() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        struct.pack_into("<i", rom, _off(CONNECTION_ARRAY) + 4, -10)

    live = read_live_map(_rebuild(dump, mutate))
    assert live.connections[0].offset == -10


def test_the_connection_struct_is_the_one_pret_declares() -> None:
    """pret/pokefirered ``include/global.fieldmap.h``: u8 direction, u32 offset
    at +4, u8 mapGroup at +8, u8 mapNum at +9, 12 bytes. The same header is
    used by Emerald and CFRU, so there is no second layout to select."""
    dump = _make_dump(connections=0x08004280)

    def mutate(rom: bytearray) -> None:
        struct.pack_into("<iI", rom, _off(0x08004280), 2, 0x08004290)
        struct.pack_into("<B3xiBB2x", rom, _off(0x08004290), 1, -3, 4, 7)
        struct.pack_into("<B3xiBB2x", rom, _off(0x08004290) + 12, 4, 5, 4, 8)

    live = read_live_map(_rebuild(dump, mutate))
    assert [(c.direction_key, c.offset, c.map_group, c.map_num)
            for c in live.connections] == [("D", -3, 4, 7), ("R", 5, 4, 8)]


def test_a_layout_flag_that_no_longer_exists_is_refused() -> None:
    """A caller that asks for a second layout must not be served garbage."""
    with pytest.raises(TypeError):
        read_live_map(_make_dump(connections=CONNECTIONS), connection_layout="vanilla")  # type: ignore[call-arg]


def test_to_world_keeps_connections_for_a_merged_world() -> None:
    world = read_live_map(_make_dump(connections=CONNECTIONS)).to_world()
    assert world.connections[(0, 0)] == [("D", 12, 3, 20), ("R", 10, 3, 21)]
    # A seam to another map is expected when the caller merges, not an error.
    assert not any("border connection" in issue for issue in world.issues)
    assert any("border connection" in note for note in world.notes)


def test_to_world_routes_across_a_seam_in_both_directions() -> None:
    """The offset is subtracted, so a shifted seam still comes out aligned."""
    here = [".....", ".....", "....."]          # 3.20, 5 wide
    there = [".....", ".....", ".....", "....."]  # 3.21, 4 rows
    world = World(
        maps={(3, 20): here, (3, 21): there},
        connections={(3, 20): [("U", -2, 3, 21)], (3, 21): [("D", 2, 3, 20)]},
    )
    graph = world.to_graph()
    up = graph.find_path((3, 20, 2, 0), (3, 21, 4, 3))
    assert up is not None and [(s.kind, s.direction) for s in up] == [("connection", "U")]
    assert up[0].dest == (3, 21, 4, 3)
    down = graph.find_path((3, 21, 4, 3), (3, 20, 2, 0))
    assert down is not None and [(s.kind, s.direction) for s in down] == [("connection", "D")]
    assert down[0].dest == (3, 20, 2, 0)


def test_a_dive_connection_is_named_instead_of_silently_dropped() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        rom[_off(CONNECTION_ARRAY)] = 5  # CONNECTION_DIVE

    world = read_live_map(_rebuild(dump, mutate)).to_world()
    assert [c.direction_key for c in read_live_map(_rebuild(dump, mutate)).connections]         == ["dive", "R"]
    assert any("dive/emerge" in note for note in world.notes)
    assert not any("dive" in issue for issue in world.issues)


def test_connection_pointer_outside_rom_is_reported() -> None:
    live = read_live_map(_make_dump(connections=0x09000000))
    assert live.connections == []
    assert any("connection table" in issue for issue in live.issues)


def test_connection_count_that_does_not_fit_is_reported() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        struct.pack_into("<i", rom, _off(CONNECTIONS), 65)

    live = read_live_map(_rebuild(dump, mutate))
    assert live.connections == []
    assert any("claims 65" in issue for issue in live.issues)


def test_direction_zero_is_none_not_an_unknown_seam() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        rom[_off(CONNECTION_ARRAY)] = 0

    live = read_live_map(_rebuild(dump, mutate))
    assert [c.direction_key for c in live.connections] == ["R"]
    assert live.issues == []


def test_unknown_connection_direction_is_not_guessed() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        rom[_off(CONNECTION_ARRAY)] = 9

    live = read_live_map(_rebuild(dump, mutate))
    assert [c.direction_key for c in live.connections] == ["R"]
    assert any("unknown direction 9" in issue for issue in live.issues)




def test_cli_writes_json(tmp_path, capsys) -> None:
    from glyphwerk.cli import main

    dump = _make_dump()
    prefix = tmp_path / "state"
    (tmp_path / "state_ROM.bin").write_bytes(dump.rom)
    (tmp_path / "state_EWRAM.bin").write_bytes(dump.ewram)
    (tmp_path / "state_IWRAM.bin").write_bytes(dump.iwram)
    out = tmp_path / "map.json"
    assert main(["bot", "live", "--dump", str(prefix), "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "warp (4,0)" in text and "behavior 0x065" in text
    assert "object (2,1)" in text and "graphics 61" in text
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["width"] == 5 and payload["warps"][0]["behavior"] == 0x65
    assert payload["objects"][0]["trainer_sight"] == 3
    assert main(["bot", "live", "--dump", str(prefix), "--player-pointer", "none"]) == 0


def _make_dump_with_player(
    *, x: int = 3, y: int = 2, map_group: int = 4, map_num: int = 5
) -> MemoryDump:
    base = _make_dump()
    ewram = bytearray(base.ewram)
    iwram = bytearray(base.iwram)
    struct.pack_into("<HHBB", ewram, 0x2000, x, y, map_group, map_num)
    struct.pack_into("<I", iwram, 0x5008, EWRAM_BASE + 0x2000)
    return MemoryDump(rom=base.rom, ewram=bytes(ewram), iwram=bytes(iwram))


def test_reads_player_position_and_map_identity() -> None:
    live = read_live_map(_make_dump_with_player())
    assert (live.player_x, live.player_y) == (3, 2)
    assert (live.map_group, live.map_num) == (4, 5)
    payload = live.to_dict()
    assert (payload["player_x"], payload["player_y"]) == (3, 2)
    world = live.to_world()
    assert (4, 5) in world.maps
    assert world.npc_flags[(4, 5, 2, 1)] == [0x0123]
    assert "player (3,2) map 4.5" in format_map(live)


def test_player_pointer_outside_ewram_is_reported() -> None:
    dump = _make_dump_with_player()
    iwram = bytearray(dump.iwram)
    struct.pack_into("<I", iwram, 0x5008, ROM_BASE)
    live = read_live_map(MemoryDump(rom=dump.rom, ewram=dump.ewram, iwram=bytes(iwram)))
    assert live.player_x is None
    assert any("outside EWRAM" in issue for issue in live.issues)


def test_player_outside_the_map_is_rejected() -> None:
    live = read_live_map(_make_dump_with_player(x=9))
    assert live.player_x is None
    assert (live.map_group, live.map_num) == (0, 0)
    assert any("outside map" in issue for issue in live.issues)


def test_player_pointer_none_skips_the_read() -> None:
    live = read_live_map(_make_dump_with_player(), player_pointer=None)
    assert live.player_x is None
    assert live.issues == []


def test_a_connection_count_past_the_limit_is_reported() -> None:
    """The count is signed, so a hack's stray byte cannot pose as 200 seams."""
    dump = _make_dump(connections=0x08004280)

    def mutate(rom: bytearray) -> None:
        struct.pack_into("<i", rom, _off(0x08004280), 200)

    live = read_live_map(_rebuild(dump, mutate))
    assert live.connections == []
    assert any("claims 200" in issue for issue in live.issues)


def test_to_world_only_notes_seams_to_other_maps() -> None:
    dump = _make_dump(connections=CONNECTIONS)

    def mutate(rom: bytearray) -> None:
        # Point every connection back at the dumped map itself.
        for index in range(2):
            rom[_off(CONNECTION_ARRAY) + index * 12 + 8] = 0
            rom[_off(CONNECTION_ARRAY) + index * 12 + 9] = 0

    world = read_live_map(_rebuild(dump, mutate)).to_world()
    assert world.connections[(0, 0)][0] == ("D", 12, 0, 0)
    assert not any("border connection" in note for note in world.notes)
