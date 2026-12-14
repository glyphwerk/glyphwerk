"""Synthetic tests for glyphwerk.gfx.stamps."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from glyphwerk.gfx.stamps import (
    MapGrid,
    apply_stamp,
    find_stamp_matches,
    infer_ground_metatiles,
    learn_stamps_from_grids,
    load_stamp_library,
    pack_blockword,
    save_stamp_library,
    unpack_blockword,
)
from glyphwerk.gfx.stamps import main as stamps_cli_main

GRASS = pack_blockword(0x001, collision=0, elevation=3)
PATH = pack_blockword(0x002, collision=0, elevation=3)
ROOF_L = pack_blockword(0x100, collision=1, elevation=0)
ROOF_R = pack_blockword(0x101, collision=1, elevation=0)
WALL_L = pack_blockword(0x110, collision=1, elevation=0)
DOOR = pack_blockword(0x111, collision=0, elevation=3)
TREE_TOP = pack_blockword(0x200, collision=1, elevation=0)
TREE_BOT = pack_blockword(0x201, collision=1, elevation=0)


def _blank_map(name: str, w: int = 10, h: int = 8, fill: int = GRASS) -> MapGrid:
    return MapGrid(name=name, width=w, height=h, words=tuple([fill] * (w * h)))


def _put_rect(grid: MapGrid, x: int, y: int, rows: list[list[int | None]]) -> MapGrid:
    buf = list(grid.words)
    for dy, row in enumerate(rows):
        for dx, val in enumerate(row):
            if val is not None:
                buf[(y + dy) * grid.width + (x + dx)] = val
    return MapGrid(name=grid.name, width=grid.width, height=grid.height, words=tuple(buf))


def test_blockword_pack_unpack_and_grid_bytes_round_trip() -> None:
    word = pack_blockword(0x2AB, collision=2, elevation=9)
    blk = unpack_blockword(word)
    assert blk.metatile_id == 0x2AB
    assert blk.collision == 2
    assert blk.elevation == 9

    grid = _blank_map("town_a", 4, 3)
    raw = grid.to_bytes()
    assert len(raw) == 4 * 3 * 2
    assert MapGrid.from_bytes("town_a", 4, 3, raw) == grid


def test_learn_houses_and_apply_masked_stamp(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A 3x2 house with a transparent top-left corner (masked ground cell)
    house_rows: list[list[int | None]] = [
        [None, ROOF_L, ROOF_R],
        [WALL_L, DOOR, WALL_L],
    ]
    tree_rows: list[list[int | None]] = [
        [TREE_TOP, TREE_TOP],
        [TREE_BOT, TREE_BOT],
    ]

    map_a = _blank_map("map_a", 12, 10)
    map_a = _put_rect(map_a, 1, 1, house_rows)
    map_a = _put_rect(map_a, 7, 2, house_rows)
    map_a = _put_rect(map_a, 2, 6, tree_rows)

    map_b = _blank_map("map_b", 12, 10)
    map_b = _put_rect(map_b, 4, 3, house_rows)

    ground = infer_ground_metatiles([map_a, map_b])
    assert 0x001 in ground

    stamps = learn_stamps_from_grids([map_a, map_b], ground_metatiles=ground, min_occurrences=2)
    assert len(stamps) == 1
    house_stamp = stamps[0]
    assert house_stamp.width == 3
    assert house_stamp.height == 2
    assert house_stamp.occurrences == 3
    assert house_stamp.source_maps == ("map_a", "map_b")
    assert house_stamp.cells[0] is None  # transparent corner preserved!

    # Find occurrences on map_a
    assert find_stamp_matches(map_a, house_stamp) == [(1, 1), (7, 2)]

    # Stamp onto a map filled with PATH tiles: masked corner stays PATH!
    target = _blank_map("new_town", 8, 6, fill=PATH)
    stamped = apply_stamp(target, house_stamp, 2, 2)
    assert stamped.at(2, 2) == PATH  # transparent corner untouched
    assert stamped.at(3, 2) == ROOF_L
    assert stamped.at(3, 3) == DOOR
    assert find_stamp_matches(stamped, house_stamp) == [(2, 2)]

    # With respect_mask=False, masked cells are overwritten with fill_word
    stamped_unmasked = apply_stamp(target, house_stamp, 2, 2, respect_mask=False, fill_word=GRASS)
    assert stamped_unmasked.at(2, 2) == GRASS
    assert stamped_unmasked.at(3, 2) == ROOF_L

    # Out-of-bounds stamp raises ValueError
    with pytest.raises(ValueError, match="exceeds map bounds"):
        apply_stamp(target, house_stamp, 7, 5)

    # Save/load JSON library + CLI check
    lib_path = tmp_path / "stamps.json"
    save_stamp_library(lib_path, stamps)
    reloaded = load_stamp_library(lib_path)
    assert reloaded == stamps

    assert stamps_cli_main([str(lib_path)]) == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["count"] == 1


def test_handwritten_reference_blockword_bytes() -> None:
    """Verify Gen-3 little-endian 16-bit blockword bit layout against handwritten reference bytes.

    Word 0: metatile=0x001, collision=0, elevation=3 -> 0x3001 -> LE bytes 01 30
    Word 1: metatile=0x100, collision=1, elevation=0 -> 0x0500 -> LE bytes 00 05
    Word 2: metatile=0x100, collision=1, elevation=4 -> 0x4500 -> LE bytes 00 45
    Word 3: metatile=0x2AB, collision=2, elevation=9 -> 0x9AAB -> LE bytes AB 9A
    """
    ref_bytes = bytes.fromhex("01 30 00 05 00 45 AB 9A")
    grid = MapGrid.from_bytes("ref_map", 2, 2, ref_bytes)
    assert grid.words == (0x3001, 0x0500, 0x4500, 0x9AAB)
    b0 = unpack_blockword(grid.at(0, 0))
    b1 = unpack_blockword(grid.at(1, 0))
    b2 = unpack_blockword(grid.at(0, 1))
    b3 = unpack_blockword(grid.at(1, 1))
    assert (b0.metatile_id, b0.collision, b0.elevation) == (0x001, 0, 3)
    assert (b1.metatile_id, b1.collision, b1.elevation) == (0x100, 1, 0)
    assert (b2.metatile_id, b2.collision, b2.elevation) == (0x100, 1, 4)
    assert (b3.metatile_id, b3.collision, b3.elevation) == (0x2AB, 2, 9)
    assert grid.to_bytes() == ref_bytes
