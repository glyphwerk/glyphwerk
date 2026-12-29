"""Read the live map out of a memory dump, without a Porymap project.

The router in :mod:`glyphwerk.bot.router` can plan on a collision grid, but a
Porymap project only exists while the hack is being edited. During play there
is just the running game: ``gMapHeader`` in EWRAM points at the current
``MapLayout`` and ``MapEvents`` in ROM. This module finds that header in a
three-buffer dump (ROM, EWRAM, IWRAM), validates every pointer before reading
it, and returns one map with

* the collision grid (bit 10-11 of each block),
* the warp events (tile, elevation, warp id, destination map),
* the object events (tile, graphics, movement, trainer sight, script, flag),
* the coord events (trigger, index, script pointer),
* the background events (kind, script pointer),
* the border connections (direction, signed offset, destination map),
* the player position and the live map identity,

plus the metatile behaviour of warp and event tiles when the tileset exposes
it. Nothing is guessed: a pointer outside the ROM is reported as an issue and
the field stays empty.

The dump is exactly what the native tools write::

    mgba_vramdump ROM STATE FRAME PREFIX

writes ``PREFIX_ROM.bin``, ``PREFIX_EWRAM.bin`` and ``PREFIX_IWRAM.bin``.
No game data is shipped with this module; tests build small synthetic buffers.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk.bot.world import World

ROM_BASE = 0x08000000
EWRAM_BASE = 0x02000000
IWRAM_BASE = 0x03000000

# CFRU (Radical Red) keeps ``metatileAttributes`` at +0x14. Vanilla BPRE uses
# +0x10 and puts a callback at +0x14, so the offset is passed explicitly
# instead of being guessed from two plausible pointers.
CFRU_BEHAVIOR_OFFSET = 0x14
VANILLA_BEHAVIOR_OFFSET = 0x10

# ``MapConnection`` direction byte, from pret/pokefirered
# ``include/constants/global.h``: SOUTH 1, NORTH 2, WEST 3, EAST 4, DIVE 5,
# EMERGE 6. There is no zero-based variant in the pret source: FireRed and
# CFRU share the same struct (``include/global.fieldmap.h``: u8 direction,
# u32 offset, u8 mapGroup, u8 mapNum = 12 bytes) and the same ``s32 count``.
# The router works with "U"/"D"/"L"/"R"; dive/emerge are named instead of
# silently dropped, because a water route can use them.
CONNECTION_DIRECTIONS = {1: "D", 2: "U", 3: "L", 4: "R", 5: "dive", 6: "emerge"}

# FireRed/CFRU keep the pointer to SaveBlock1 in this IWRAM slot (the same
# address the profile calls ``save_block_1_ptr``). The first six bytes of
# SaveBlock1 are ``x``, ``y``, ``map group``, ``map num``. Measured on Radical
# Red 4.1: one 1-frame ``Up`` on map 3.1 changed ``(24, 38)`` to ``(24, 37)``.
# A hack that moves SaveBlock1 can pass ``player_pointer=None`` or its own slot.
SAVE_BLOCK1_POINTER = 0x03005008

_MAX_MAP_SIDE = 512
_MAX_CONNECTIONS = 64
CONNECTION_ENTRY_SIZE = 12


class DumpError(ValueError):
    """The dump cannot be parsed; the message names the failed check."""


@dataclass(frozen=True)
class MemoryDump:
    rom: bytes
    ewram: bytes
    iwram: bytes

    @classmethod
    def load(cls, prefix: str | Path) -> MemoryDump:
        """Read ``<prefix>_ROM.bin``, ``<prefix>_EWRAM.bin`` and ``<prefix>_IWRAM.bin``."""
        root = Path(prefix)
        try:
            return cls(
                rom=Path(f"{root}_ROM.bin").read_bytes(),
                ewram=Path(f"{root}_EWRAM.bin").read_bytes(),
                iwram=Path(f"{root}_IWRAM.bin").read_bytes(),
            )
        except OSError as exc:
            raise DumpError(f"cannot read dump {root}: {exc}") from exc


@dataclass(frozen=True)
class LiveWarp:
    x: int
    y: int
    elevation: int
    warp_id: int
    map_num: int
    map_group: int
    metatile: int | None = None
    behavior: int | None = None


@dataclass(frozen=True)
class LiveObject:
    x: int
    y: int
    local_id: int
    graphics: int
    kind: int
    elevation: int
    movement: int
    trainer_type: int
    trainer_sight: int
    script: int
    flag: int


@dataclass(frozen=True)
class LiveCoord:
    x: int
    y: int
    elevation: int
    trigger: int
    index: int
    script: int


@dataclass(frozen=True)
class LiveBg:
    x: int
    y: int
    elevation: int
    kind: int
    script: int


@dataclass(frozen=True)
class LiveConnection:
    """One ``MapConnection``: which border of this map leads to which map.

    ``offset`` is the signed shift of the joined edge; the router subtracts it
    when it crosses (a positive south offset means the neighbour starts that
    many tiles further right).
    """

    direction: int
    direction_key: str
    offset: int
    map_group: int
    map_num: int


@dataclass
class LiveMap:
    map_group: int
    map_num: int
    width: int
    height: int
    rows: list[str]
    header_addr: int
    layout_addr: int
    blockdata_addr: int
    primary_tileset: int
    secondary_tileset: int
    player_x: int | None = None
    player_y: int | None = None
    warps: list[LiveWarp] = field(default_factory=list)
    objects: list[LiveObject] = field(default_factory=list)
    coords: list[LiveCoord] = field(default_factory=list)
    bgs: list[LiveBg] = field(default_factory=list)
    connections: list[LiveConnection] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "map_group": self.map_group,
            "map_num": self.map_num,
            "width": self.width,
            "height": self.height,
            "rows": list(self.rows),
            "header_addr": self.header_addr,
            "layout_addr": self.layout_addr,
            "blockdata_addr": self.blockdata_addr,
            "primary_tileset": self.primary_tileset,
            "secondary_tileset": self.secondary_tileset,
            "player_x": self.player_x,
            "player_y": self.player_y,
            "warps": [
                {
                    "x": w.x, "y": w.y, "elevation": w.elevation,
                    "warp_id": w.warp_id, "map_num": w.map_num,
                    "map_group": w.map_group, "metatile": w.metatile,
                    "behavior": w.behavior,
                }
                for w in self.warps
            ],
            "objects": [
                {
                    "x": o.x, "y": o.y, "local_id": o.local_id,
                    "graphics": o.graphics, "kind": o.kind,
                    "elevation": o.elevation, "movement": o.movement,
                    "trainer_type": o.trainer_type,
                    "trainer_sight": o.trainer_sight,
                    "script": o.script, "flag": o.flag,
                }
                for o in self.objects
            ],
            "coords": [
                {
                    "x": c.x, "y": c.y, "elevation": c.elevation,
                    "trigger": c.trigger, "index": c.index, "script": c.script,
                }
                for c in self.coords
            ],
            "bgs": [
                {
                    "x": b.x, "y": b.y, "elevation": b.elevation,
                    "kind": b.kind, "script": b.script,
                }
                for b in self.bgs
            ],
            "connections": [
                {
                    "direction": c.direction, "direction_key": c.direction_key,
                    "offset": c.offset, "map_group": c.map_group,
                    "map_num": c.map_num,
                }
                for c in self.connections
            ],
            "issues": list(self.issues),
        }

    def to_world(self, name: str = "live") -> World:
        """Return a one-map :class:`World` for local path planning.

        Warp target *coordinates* are not part of the graph: they live in the
        destination map's warp table, which this dump does not contain. Border
        connections are recorded with their direction and offset, so merging two
        live maps in one ``World`` is enough to route across the seam; with a
        single map the router simply has no destination rows to step into.
        """
        key = (self.map_group, self.map_num)
        issues = list(self.issues)
        notes: list[str] = []
        if self.warps:
            issues.append(
                f"{len(self.warps)} warp target(s) unresolved: only map "
                f"{self.map_group}.{self.map_num} is in the dump"
            )
        connections: dict[tuple[int, int], list[tuple[str, int, int, int]]] = {}
        if self.connections:
            connections[key] = [
                (c.direction_key, c.offset, c.map_group, c.map_num)
                for c in self.connections
            ]
            # Only a seam to a *different* map needs the other map's rows, and
            # even then it is not an error: the caller is expected to merge the
            # destination map. So this is a note, not an issue.
            elsewhere = [
                c for c in self.connections
                if (c.map_group, c.map_num) != key
            ]
            if elsewhere:
                notes.append(
                    f"{len(elsewhere)} border connection(s) to another map; a "
                    f"route across the seam needs the destination map in the same world"
                )
            # The router knows "U"/"D"/"L"/"R". A dive or emerge seam is kept
            # in the graph but cannot be crossed without a waterfall/surface
            # step, so naming it here is better than a silent no-op.
            water = [c for c in self.connections if c.direction_key not in ("U", "D", "L", "R")]
            if water:
                notes.append(
                    f"{len(water)} connection(s) need dive/emerge and are not "
                    f"routable by the grid router"
                )
        npc_flags: dict[tuple[int, int, int, int], list[int | str]] = {}
        for obj in self.objects:
            npc_flags[(self.map_group, self.map_num, obj.x, obj.y)] = [obj.flag]
        return World(maps={key: list(self.rows)}, names={key: name},
                     npc_flags=npc_flags, connections=connections, issues=issues,
                     notes=notes)


def _rom_offset(ptr: int, rom_len: int) -> int | None:
    if ROM_BASE <= ptr < ROM_BASE + rom_len:
        return ptr - ROM_BASE
    return None


def _is_rom_pointer(ptr: int, rom_len: int, *, allow_null: bool = False) -> bool:
    if allow_null and ptr == 0:
        return True
    return _rom_offset(ptr, rom_len) is not None


def _layout_is_plausible(rom: bytes, ptr: int) -> bool:
    off = _rom_offset(ptr, len(rom))
    if off is None or off + 0x18 > len(rom):
        return False
    width, height = struct.unpack_from("<ii", rom, off)
    if not (1 <= width <= _MAX_MAP_SIDE and 1 <= height <= _MAX_MAP_SIDE):
        return False
    border, blocks, primary, secondary = struct.unpack_from("<IIII", rom, off + 8)
    if not all(_is_rom_pointer(p, len(rom)) for p in (border, blocks, primary, secondary)):
        return False
    blocks_off = _rom_offset(blocks, len(rom))
    assert blocks_off is not None
    if blocks_off + width * height * 2 > len(rom):
        return False
    for tileset in (primary, secondary):
        ts_off = _rom_offset(tileset, len(rom))
        assert ts_off is not None
        if ts_off + 0x18 > len(rom):
            return False
        metatiles = struct.unpack_from("<I", rom, ts_off + 0x0C)[0]
        if metatiles and not _is_rom_pointer(metatiles, len(rom)):
            return False
    return True


def find_header(dump: MemoryDump) -> tuple[int, bytes]:
    """Return ``(address, buffer)`` of the first valid ``gMapHeader``.

    EWRAM is searched first because the game keeps the active header there.
    Every candidate must point at a layout that passes
    :func:`_layout_is_plausible`. Random EWRAM data almost never satisfies the
    size and four-pointer checks, and a broken event table is still reported by
    :func:`read_live_map` instead of hiding the header.
    """
    for base, buf in ((EWRAM_BASE, dump.ewram), (IWRAM_BASE, dump.iwram)):
        for off in range(0, len(buf) - 15, 4):
            layout = struct.unpack_from("<I", buf, off)[0]
            if not _layout_is_plausible(dump.rom, layout):
                continue
            return base + off, buf
    raise DumpError("no gMapHeader found in EWRAM or IWRAM")


def _behavior_pointer(rom: bytes, tileset: int, offset: int) -> tuple[int | None, str | None]:
    ts_off = _rom_offset(tileset, len(rom))
    if ts_off is None or ts_off + offset + 4 > len(rom):
        return None, f"tileset {tileset:#010x} is outside the ROM"
    pointer = struct.unpack_from("<I", rom, ts_off + offset)[0]
    if _rom_offset(pointer, len(rom)) is None:
        return None, f"tileset {tileset:#010x} has no behaviour table at +{offset:#x}"
    return pointer, None


def _tile_behavior(
    rom: bytes, block: int, primary: int, secondary: int, offset: int
) -> tuple[int | None, int | None, str | None]:
    metatile = block & 0x3FF
    tileset = primary if metatile < 512 else secondary
    index = metatile if metatile < 512 else metatile - 512
    pointer, issue = _behavior_pointer(rom, tileset, offset)
    if pointer is None:
        return metatile, None, issue
    off = _rom_offset(pointer + index * 4, len(rom))
    if off is None or off + 4 > len(rom):
        return metatile, None, f"behaviour entry {index} of tileset {tileset:#010x} is outside the ROM"
    attr = struct.unpack_from("<I", rom, off)[0]
    return metatile, attr & 0x1FF, None


def _read_player(
    dump: MemoryDump, pointer_addr: int
) -> tuple[tuple[int, int, int, int] | None, str | None]:
    """Read ``(x, y, map_group, map_num)`` from the start of SaveBlock1.

    The pointer slot is the profile's ``save_block_1_ptr``; on FireRed/CFRU
    SaveBlock1 begins with the player position and map id. A null slot is
    normal for dumps taken before the overworld is loaded, so it returns
    ``(None, None)`` without an issue. A non-null but unusable pointer is
    reported instead of being ignored.
    """
    off = pointer_addr - IWRAM_BASE
    if off < 0 or off + 4 > len(dump.iwram):
        return None, f"player pointer {pointer_addr:#010x} is outside IWRAM"
    pointer = struct.unpack_from("<I", dump.iwram, off)[0]
    if pointer == 0:
        return None, None
    if not EWRAM_BASE <= pointer < EWRAM_BASE + len(dump.ewram):
        return None, f"player struct {pointer:#010x} is outside EWRAM"
    pos = pointer - EWRAM_BASE
    if pos + 6 > len(dump.ewram):
        return None, f"player struct {pointer:#010x} has no x/y/map bytes"
    x, y, map_group, map_num = struct.unpack_from("<HHBB", dump.ewram, pos)
    return (x, y, map_group, map_num), None


def _read_connections(rom: bytes, off: int, live: LiveMap) -> None:
    """Fill ``live.connections`` from a ``MapConnections`` struct at ``off``.

    One layout covers FireRed, Emerald and CFRU (pret/pokefirered
    ``include/global.fieldmap.h``): an ``s32 count``, a pointer to the entries,
    then 12 bytes per entry — ``u8 direction``, ``u32 offset`` at +4, map group
    and map number at +8/+9. The offset is signed: ``-1`` is a normal shifted
    seam, not a broken entry.
    """
    count = struct.unpack_from("<i", rom, off)[0]
    size = CONNECTION_ENTRY_SIZE
    if not 0 <= count <= _MAX_CONNECTIONS:
        live.issues.append(
            f"connection table {off + ROM_BASE:#010x} claims {count} entries"
        )
        return
    if count == 0:
        return
    pointer = struct.unpack_from("<I", rom, off + 4)[0]
    array = _rom_offset(pointer, len(rom))
    if array is None or array + count * size > len(rom):
        live.issues.append(
            f"connection array {pointer:#010x} with {count} entries is outside the ROM"
        )
        return
    for i in range(count):
        base = array + i * size
        direction = rom[base]
        offset = struct.unpack_from("<i", rom, base + 4)[0]
        map_group, map_num = rom[base + 8], rom[base + 9]
        if direction == 0:
            # CONNECTION_NONE in include/constants/global.h: an entry without a
            # direction names no seam, so it is skipped instead of reported.
            continue
        key = CONNECTION_DIRECTIONS.get(direction)
        if key is None:
            live.issues.append(f"connection {i} has unknown direction {direction}")
            continue
        if not -0x8000 <= offset <= 0x7FFF:
            live.issues.append(f"connection {i} has implausible offset {offset}")
            continue
        live.connections.append(LiveConnection(direction, key, offset, map_group, map_num))


def read_live_map(
    dump: MemoryDump,
    *,
    behavior_offset: int = CFRU_BEHAVIOR_OFFSET,
    player_pointer: int | None = SAVE_BLOCK1_POINTER,
    name: str = "live",
) -> LiveMap:
    """Parse the active map from a dump.

    ``behavior_offset`` is tileset-specific: use :data:`VANILLA_BEHAVIOR_OFFSET`
    for an unmodified BPRE-based game and the default for CFRU/Radical Red.
    Border connections use the FireRed/CFRU struct; a dump from a hack with a
    different one would need its own reader rather than a flag, because a wrong
    struct yields plausible-looking garbage instead of failing.
    ``player_pointer`` is the IWRAM slot that holds the SaveBlock1 pointer;
    pass ``None`` for a game that moves SaveBlock1.
    """
    rom = dump.rom
    if not rom:
        raise DumpError("ROM dump is empty")
    header_addr, buf = find_header(dump)
    off = header_addr - (IWRAM_BASE if header_addr >= IWRAM_BASE else EWRAM_BASE)
    layout, events, _scripts, connections = struct.unpack_from("<4I", buf, off)

    layout_off = _rom_offset(layout, len(rom))
    if layout_off is None:
        raise DumpError(f"layout pointer {layout:#010x} is outside the ROM")
    width, height, _border, blocks, primary, secondary = struct.unpack_from(
        "<iiIIII", rom, layout_off
    )
    blocks_off = _rom_offset(blocks, len(rom))
    assert blocks_off is not None

    live = LiveMap(
        map_group=0,
        map_num=0,
        width=width,
        height=height,
        rows=[],
        header_addr=header_addr,
        layout_addr=layout,
        blockdata_addr=blocks,
        primary_tileset=primary,
        secondary_tileset=secondary,
    )

    if player_pointer is not None:
        player, problem = _read_player(dump, player_pointer)
        if problem is not None:
            live.issues.append(problem)
        elif player is not None:
            player_x, player_y, map_group, map_num = player
            if 0 <= player_x < width and 0 <= player_y < height:
                live.player_x, live.player_y = player_x, player_y
                live.map_group, live.map_num = map_group, map_num
            else:
                live.issues.append(
                    f"player ({player_x},{player_y}) is outside map {width}x{height}"
                )

    def block_at(x: int, y: int) -> int:
        return struct.unpack_from("<H", rom, blocks_off + 2 * (y * width + x))[0]

    for y in range(height):
        live.rows.append("".join("." if (block_at(x, y) >> 10) & 3 == 0 else "#" for x in range(width)))

    events_off = _rom_offset(events, len(rom)) if events else None
    if events and events_off is None:
        live.issues.append(f"event pointer {events:#010x} is outside the ROM")
    if events_off is not None:
        obj_n, warp_n, coord_n, bg_n = rom[events_off:events_off + 4]
        obj_p, warp_p, coord_p, bg_p = struct.unpack_from("<4I", rom, events_off + 4)

        def table_off(pointer: int, count: int, size: int, label: str) -> int | None:
            if not count:
                return None
            start = _rom_offset(pointer, len(rom))
            if start is None or start + count * size > len(rom):
                live.issues.append(f"{label} table {pointer:#010x} is outside the ROM")
                return None
            return start

        warp_off = table_off(warp_p, warp_n, 8, "warp")
        if warp_off is not None:
            for i in range(warp_n):
                x, y, elevation, warp_id, map_num, map_group = struct.unpack_from(
                    "<hhBBBB", rom, warp_off + i * 8
                )
                metatile = behavior = None
                if 0 <= x < width and 0 <= y < height:
                    metatile, behavior, issue = _tile_behavior(
                        rom, block_at(x, y), primary, secondary, behavior_offset
                    )
                else:
                    issue = f"outside the {width}x{height} map"
                if issue:
                    live.issues.append(f"warp {i} at ({x},{y}): {issue}")
                live.warps.append(
                    LiveWarp(x, y, elevation, warp_id, map_num, map_group, metatile, behavior)
                )

        obj_off = table_off(obj_p, obj_n, 24, "object")
        if obj_off is not None:
            for i in range(obj_n):
                base = obj_off + i * 24
                local_id = rom[base]
                graphics = rom[base + 1]
                kind = rom[base + 2]
                x, y = struct.unpack_from("<hh", rom, base + 4)
                elevation = rom[base + 8]
                movement = rom[base + 9]
                trainer_type, trainer_sight = struct.unpack_from("<HH", rom, base + 12)
                script = struct.unpack_from("<I", rom, base + 16)[0]
                flag = struct.unpack_from("<H", rom, base + 20)[0]
                live.objects.append(
                    LiveObject(
                        x, y, local_id, graphics, kind, elevation, movement,
                        trainer_type, trainer_sight, script, flag,
                    )
                )

        coord_off = table_off(coord_p, coord_n, 16, "coord")
        if coord_off is not None:
            for i in range(coord_n):
                base = coord_off + i * 16
                x, y, elevation, trigger, index = struct.unpack_from("<hhHHH", rom, base)
                script = struct.unpack_from("<I", rom, base + 12)[0]
                live.coords.append(LiveCoord(x, y, elevation, trigger, index, script))

        bg_off = table_off(bg_p, bg_n, 12, "bg")
        if bg_off is not None:
            for i in range(bg_n):
                base = bg_off + i * 12
                x, y, elevation, kind = struct.unpack_from("<hhBB", rom, base)
                script = struct.unpack_from("<I", rom, base + 8)[0]
                live.bgs.append(LiveBg(x, y, elevation, kind, script))

    # MapConnections: ``{count, pointer}`` (the pointer sits at +4 in both
    # layouts because it is 4-byte aligned). Vanilla entries are 4 packed bytes
    # with a 0-based direction; CFRU entries are the compiler layout of
    # ``{u8 direction; u32 offset; u8 mapGroup; u8 mapNum}``: 12 bytes with the
    # offset at +4 and 1-based directions. A zero pointer is an indoor map.
    if connections:
        conn_off = _rom_offset(connections, len(rom))
        if conn_off is None or conn_off + 8 > len(rom):
            live.issues.append(f"connection table {connections:#010x} is outside the ROM")
        else:
            _read_connections(rom, conn_off, live)

    return live


def format_map(live: LiveMap) -> str:
    """Human-readable report for the CLI; stable enough to paste into an issue."""
    lines = [
        f"map {live.width}x{live.height} header {live.header_addr:#010x} "
        f"layout {live.layout_addr:#010x} blocks {live.blockdata_addr:#010x}",
        f"tilesets primary {live.primary_tileset:#010x} secondary {live.secondary_tileset:#010x}",
    ]
    if live.player_x is not None and live.player_y is not None:
        lines.append(
            f"player ({live.player_x},{live.player_y}) map {live.map_group}.{live.map_num}"
        )
    lines.extend(live.rows)
    for warp in live.warps:
        behavior = "?" if warp.behavior is None else f"{warp.behavior:#05x}"
        lines.append(
            f"warp ({warp.x},{warp.y}) elev {warp.elevation} id {warp.warp_id} "
            f"-> map {warp.map_group}.{warp.map_num} "
            f"metatile {warp.metatile} behavior {behavior}"
        )
    for conn in live.connections:
        lines.append(
            f"connection {conn.direction_key} offset {conn.offset} "
            f"-> map {conn.map_group}.{conn.map_num}"
        )
    for coord in live.coords:
        lines.append(
            f"coord ({coord.x},{coord.y}) trigger {coord.trigger:#06x} "
            f"index {coord.index} script {coord.script:#010x}"
        )
    for obj in live.objects:
        lines.append(
            f"object ({obj.x},{obj.y}) local {obj.local_id} graphics {obj.graphics} "
            f"kind {obj.kind} elev {obj.elevation} move {obj.movement} "
            f"trainer {obj.trainer_type}/{obj.trainer_sight} "
            f"script {obj.script:#010x} flag {obj.flag:#06x}"
        )
    for bg in live.bgs:
        lines.append(
            f"bg ({bg.x},{bg.y}) kind {bg.kind} script {bg.script:#010x}"
        )
    for issue in live.issues:
        lines.append(f"issue: {issue}")
    return "\n".join(lines)
