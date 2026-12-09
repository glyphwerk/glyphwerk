"""Inventory the uncompressed OBJ (sprite) frames a ROM references.

The LZ77 inventory (``glyphwerk.gfx.inventory``) only sees *compressed*
streams. GBA games also store sprite tiles raw and reference them through a
frame table::

    struct { const u32 *tiles; u16 size_bytes; u16 index; } frames[];

Each entry is eight bytes, ``size_bytes`` is a whole number of 8x8 4bpp tiles
(32 bytes) and ``index`` counts up from zero. A graphics pass that only looks
at LZ77 streams therefore never touches these frames, even when they carry
every label on a screen.

The scan is a conservative pattern match: it keeps runs of at least
``min_frames`` valid entries whose indices are strictly ``0, 1, 2, ...`` and
skips past a table once it has been consumed, so the same frames are not
reported twice. A table that sits inside other data can still be mistaken for
one; the output is an inventory to check, not a proof of meaning.

The result holds offsets, frame counts and byte totals only - no ROM bytes and
no decoded pixels, so a report is safe to publish.

    from glyphwerk.gfx.objframes import scan, summarize
    tables = scan(rom_bytes)
    print(summarize(tables))
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

#: A GBA ROM pointer points into the cartridge address space.
ROM_BASE = 0x08000000
#: One 8x8 4bpp tile. Frame sizes are reported in these units.
TILE_4BPP = 32
#: One table entry: pointer, size in bytes, frame index.
ENTRY_BYTES = 8
#: Sanity limits, not hardware limits: a single frame is never larger than
#: 64 KiB here and the index field is a u16.
MAX_FRAME_BYTES = 0x10000
MAX_FRAMES = 0x1000


@dataclass(frozen=True)
class FrameTable:
    """One run of ``frames`` valid entries starting at ``offset``."""

    offset: int
    frames: int
    bytes: int

    @property
    def tiles_4bpp(self) -> int:
        return self.bytes // TILE_4BPP


def _entry(rom: bytes, offset: int) -> tuple[int, int, int] | None:
    """Return ``(file_offset, size, index)`` when the entry validates."""
    if offset < 0 or offset + ENTRY_BYTES > len(rom):
        return None
    pointer, size, index = struct.unpack_from("<IHH", rom, offset)
    start = pointer - ROM_BASE
    if not (0 <= start < len(rom)):
        return None
    if size == 0 or size % TILE_4BPP or size > MAX_FRAME_BYTES:
        return None
    if index >= MAX_FRAMES:
        return None
    if start + size > len(rom):
        return None
    return start, size, index


def scan(rom: bytes, *, min_frames: int = 3) -> list[FrameTable]:
    """Find every run of at least ``min_frames`` consecutive valid frames."""
    if min_frames < 1:
        raise ValueError("min_frames must be at least 1")
    tables: list[FrameTable] = []
    offset = 0
    limit = len(rom) - ENTRY_BYTES
    while offset <= limit:
        first = _entry(rom, offset)
        # The run must start at index 0 - a table entered in the middle is the
        # tail of a table we will meet (or already met) at its real start.
        if first is None or first[2] != 0:
            offset += 4
            continue
        frames = 0
        total = 0
        while True:
            entry = _entry(rom, offset + frames * ENTRY_BYTES)
            if entry is None or entry[2] != frames:
                break
            total += entry[1]
            frames += 1
        if frames >= min_frames:
            tables.append(FrameTable(offset=offset, frames=frames, bytes=total))
            offset += frames * ENTRY_BYTES
        else:
            offset += 4
    return tables


def summarize(tables: list[FrameTable]) -> dict[str, int]:
    """Totals for a scan result, suitable for a report."""
    return {
        "tables": len(tables),
        "frames": sum(table.frames for table in tables),
        "bytes": sum(table.bytes for table in tables),
        "tiles_4bpp": sum(table.tiles_4bpp for table in tables),
    }
