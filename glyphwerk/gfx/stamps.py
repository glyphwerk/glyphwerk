"""Gen-3 metatile structure learner and map stamp engine.

Clean-room MIT implementation for discovering recurring foreground structures
(houses, trees, landmarks) across 2D Gen-3 16-bit metatile map layouts and
stamping them cleanly onto target map grids with transparent ground masks.

Ground detection (``infer_ground_metatiles`` and ``learn_stamps_from_grids``)
checks only the 10-bit ``metatile_id`` (``word & METATILE_MASK``), whereas
``find_stamp_matches`` compares full 16-bit blockwords (including collision and
elevation bits) so elevation/collision variants are kept distinct.

Gen-3 16-bit map blockword bit layout:
  - bits  0..9  (0x03FF): metatile_id (0..1023)
  - bits 10..11 (0x0C00): collision   (0..3)
  - bits 12..15 (0xF000): elevation   (0..15)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from collections import Counter, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

METATILE_MASK = 0x03FF
COLLISION_SHIFT = 10
COLLISION_MASK = 0x03
ELEVATION_SHIFT = 12
ELEVATION_MASK = 0x0F


@dataclass(frozen=True)
class MapBlock:
    metatile_id: int
    collision: int = 0
    elevation: int = 0


def unpack_blockword(word: int) -> MapBlock:
    """Decode one 16-bit Gen-3 map blockword into ``(metatile_id, collision, elevation)``."""
    if not (0 <= word <= 0xFFFF):
        raise ValueError(f"Blockword out of u16 range: {word}")
    return MapBlock(
        metatile_id=word & METATILE_MASK,
        collision=(word >> COLLISION_SHIFT) & COLLISION_MASK,
        elevation=(word >> ELEVATION_SHIFT) & ELEVATION_MASK,
    )


def pack_blockword(metatile_id: int, collision: int = 0, elevation: int = 0) -> int:
    """Encode ``(metatile_id, collision, elevation)`` into a 16-bit Gen-3 map blockword."""
    if not (0 <= metatile_id <= METATILE_MASK):
        raise ValueError(f"metatile_id out of 10-bit range: {metatile_id}")
    if not (0 <= collision <= COLLISION_MASK):
        raise ValueError(f"collision out of 2-bit range: {collision}")
    if not (0 <= elevation <= ELEVATION_MASK):
        raise ValueError(f"elevation out of 4-bit range: {elevation}")
    return metatile_id | (collision << COLLISION_SHIFT) | (elevation << ELEVATION_SHIFT)


@dataclass(frozen=True)
class MapGrid:
    """2D Gen-3 map layout stored in row-major order of 16-bit blockwords."""

    name: str
    width: int
    height: int
    words: tuple[int, ...]

    def __post_init__(self) -> None:
        if self.width < 1 or self.height < 1:
            raise ValueError(f"Invalid map dimensions {self.width}x{self.height}")
        if len(self.words) != self.width * self.height:
            raise ValueError(
                f"Expected {self.width * self.height} blockwords for {self.width}x{self.height}, "
                f"got {len(self.words)}"
            )

    def at(self, x: int, y: int) -> int:
        return self.words[y * self.width + x]

    @classmethod
    def from_bytes(cls, name: str, width: int, height: int, raw: bytes | bytearray) -> MapGrid:
        expected = width * height * 2
        if len(raw) != expected:
            raise ValueError(f"Expected {expected} bytes for {width}x{height} map, got {len(raw)}")
        words = struct.unpack(f"<{width * height}H", raw)
        return cls(name=name, width=width, height=height, words=words)

    def to_bytes(self) -> bytes:
        return struct.pack(f"<{len(self.words)}H", *self.words)


@dataclass(frozen=True)
class MapStamp:
    """A reusable 2D metatile stamp learned from map layouts.

    ``cells`` holds row-major 16-bit blockwords, or ``None`` for transparent
    ground cells that should leave the target map untouched when stamping.
    """

    stamp_id: str
    width: int
    height: int
    cells: tuple[int | None, ...]
    occurrences: int
    source_maps: tuple[str, ...]

    @property
    def solid_cells(self) -> int:
        return sum(1 for c in self.cells if c is not None)

    def to_dict(self) -> dict[str, object]:
        return {
            "stamp_id": self.stamp_id,
            "width": self.width,
            "height": self.height,
            "cells": list(self.cells),
            "occurrences": self.occurrences,
            "source_maps": list(self.source_maps),
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> MapStamp:
        raw_cells = data["cells"]
        if not isinstance(raw_cells, list):
            raise ValueError("Stamp cells must be a list")
        cells = tuple(None if v is None else int(v) for v in raw_cells)
        return cls(
            stamp_id=str(data["stamp_id"]),
            width=int(data["width"]),  # type: ignore[arg-type]
            height=int(data["height"]),  # type: ignore[arg-type]
            cells=cells,
            occurrences=int(data.get("occurrences", 1)),  # type: ignore[arg-type]
            source_maps=tuple(str(m) for m in data.get("source_maps", [])),  # type: ignore[union-attr]
        )


def infer_ground_metatiles(grids: Sequence[MapGrid], *, min_share: float = 0.20) -> set[int]:
    """Infer dominant background/ground metatile IDs from overall frequency across ``grids``."""
    counts: Counter[int] = Counter()
    total = 0
    for g in grids:
        for w in g.words:
            counts[w & METATILE_MASK] += 1
            total += 1
    if total == 0:
        return set()
    ground = {mid for mid, cnt in counts.items() if (cnt / total) >= min_share}
    if not ground:
        ground.add(counts.most_common(1)[0][0])
    return ground


def _stamp_signature(width: int, height: int, cells: tuple[int | None, ...]) -> str:
    h = hashlib.sha256()
    h.update(f"{width}x{height}:".encode("ascii"))
    for c in cells:
        h.update(b"." if c is None else struct.pack("<H", c))
    return f"stamp_{width}x{height}_{h.hexdigest()[:8]}"


def learn_stamps_from_grids(
    grids: Sequence[MapGrid],
    *,
    ground_metatiles: Iterable[int] | None = None,
    min_width: int = 2,
    min_height: int = 2,
    max_width: int = 12,
    max_height: int = 12,
    min_occurrences: int = 2,
) -> list[MapStamp]:
    """Discover recurring connected foreground structures across ``grids`` as reusable stamps."""
    if not grids:
        return []
    ground = set(ground_metatiles) if ground_metatiles is not None else infer_ground_metatiles(grids)

    buckets: dict[tuple[int, int, tuple[int | None, ...]], list[str]] = {}

    for grid in grids:
        w, h = grid.width, grid.height
        visited = [False] * (w * h)
        for sy in range(h):
            for sx in range(w):
                idx = sy * w + sx
                if visited[idx]:
                    continue
                if (grid.words[idx] & METATILE_MASK) in ground:
                    visited[idx] = True
                    continue

                # BFS 4-connected non-ground component
                comp: list[tuple[int, int]] = []
                q: deque[tuple[int, int]] = deque([(sx, sy)])
                visited[idx] = True
                while q:
                    cx, cy = q.popleft()
                    comp.append((cx, cy))
                    for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                        if 0 <= nx < w and 0 <= ny < h:
                            nidx = ny * w + nx
                            if not visited[nidx] and (grid.words[nidx] & METATILE_MASK) not in ground:
                                visited[nidx] = True
                                q.append((nx, ny))

                xs = [p[0] for p in comp]
                ys = [p[1] for p in comp]
                x0, x1 = min(xs), max(xs)
                y0, y1 = min(ys), max(ys)
                bw = x1 - x0 + 1
                bh = y1 - y0 + 1
                if not (min_width <= bw <= max_width and min_height <= bh <= max_height):
                    continue

                comp_set = set(comp)
                cells: list[int | None] = []
                for y in range(y0, y1 + 1):
                    for x in range(x0, x1 + 1):
                        if (x, y) in comp_set:
                            cells.append(grid.at(x, y))
                        else:
                            cells.append(None)

                key = (bw, bh, tuple(cells))
                buckets.setdefault(key, []).append(grid.name)

    stamps: list[MapStamp] = []
    for (bw, bh, cells), map_names in buckets.items():
        if len(map_names) < min_occurrences:
            continue
        sid = _stamp_signature(bw, bh, cells)
        stamps.append(
            MapStamp(
                stamp_id=sid,
                width=bw,
                height=bh,
                cells=cells,
                occurrences=len(map_names),
                source_maps=tuple(sorted(set(map_names))),
            )
        )

    stamps.sort(key=lambda s: (-s.occurrences * s.solid_cells, -s.occurrences, s.stamp_id))
    return stamps


def find_stamp_matches(grid: MapGrid, stamp: MapStamp) -> list[tuple[int, int]]:
    """Return every top-left ``(x, y)`` where ``stamp`` matches ``grid`` on all non-masked cells.

    Comparison is performed on full 16-bit blockwords (metatile ID, collision, and elevation).
    """
    matches: list[tuple[int, int]] = []
    if stamp.width > grid.width or stamp.height > grid.height:
        return matches
    for gy in range(grid.height - stamp.height + 1):
        for gx in range(grid.width - stamp.width + 1):
            ok = True
            for sy in range(stamp.height):
                for sx in range(stamp.width):
                    expected = stamp.cells[sy * stamp.width + sx]
                    if expected is not None and grid.at(gx + sx, gy + sy) != expected:
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                matches.append((gx, gy))
    return matches


def apply_stamp(
    grid: MapGrid,
    stamp: MapStamp,
    x: int,
    y: int,
    *,
    respect_mask: bool = True,
    fill_word: int = 0x0000,
) -> MapGrid:
    """Return a new :class:`MapGrid` with ``stamp`` placed at top-left ``(x, y)``.

    When ``respect_mask`` is True (default), ``None`` cells leave the underlying
    target map untouched. When ``respect_mask`` is False, ``None`` cells are
    overwritten with ``fill_word`` (validated as a 16-bit blockword).
    """
    if not (0 <= fill_word <= 0xFFFF):
        raise ValueError(f"fill_word out of u16 range: {fill_word}")
    if x < 0 or y < 0 or x + stamp.width > grid.width or y + stamp.height > grid.height:
        raise ValueError(
            f"Stamp {stamp.stamp_id} ({stamp.width}x{stamp.height}) at ({x},{y}) "
            f"exceeds map bounds {grid.width}x{grid.height}"
        )
    out = list(grid.words)
    for sy in range(stamp.height):
        for sx in range(stamp.width):
            val = stamp.cells[sy * stamp.width + sx]
            if val is None:
                if respect_mask:
                    continue
                out[(y + sy) * grid.width + (x + sx)] = fill_word
            else:
                out[(y + sy) * grid.width + (x + sx)] = val
    return MapGrid(name=grid.name, width=grid.width, height=grid.height, words=tuple(out))


def save_stamp_library(path: str | Path, stamps: Sequence[MapStamp]) -> None:
    payload = {"format": "glyphwerk-stamps", "version": 1, "stamps": [s.to_dict() for s in stamps]}
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def load_stamp_library(path: str | Path) -> list[MapStamp]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if raw.get("format") != "glyphwerk-stamps":
        raise ValueError(f"Unexpected stamp library format: {raw.get('format')!r}")
    return [MapStamp.from_dict(item) for item in raw.get("stamps", [])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.gfx.stamps")
    parser.add_argument("library", type=Path, help="Stamp library JSON to inspect")
    args = parser.parse_args(argv)
    stamps = load_stamp_library(args.library)
    print(json.dumps({"count": len(stamps), "stamps": [s.stamp_id for s in stamps]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
