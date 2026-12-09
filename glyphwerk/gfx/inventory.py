"""Inventory of the LZ77 graphics a ROM really references.

A graphics pass ("translate every image that carries text") is only complete
against a counted list. Hand-written asset tables miss streams, and a rendered
OCR pass always has a size window: whatever falls outside it was never looked
at. This module produces the list and the gap.

It scans every 4-byte aligned word, keeps the targets that validate as a GBA
BIOS type-0x10 LZ77 stream, and counts how many pointer sites reference each
one. Words inside a compressed payload are ignored: they are tile data, not
pointers, even when they happen to look like one.

The output holds offsets, sizes and pointer counts only - no ROM bytes and no
decoded pixels, so a report is safe to publish.

    from glyphwerk.gfx.inventory import scan, summarize
    streams = scan(rom_bytes)
    summarize(streams, window=SizeWindow(0x100, 0x8000))
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

from glyphwerk.rom.relocate import (
    ROM_BASE,
    graphic_lock_ranges,
    lz77_stream_length,
)

#: One 8x8 4bpp tile. Sizes are reported in tiles as well as in bytes.
TILE_4BPP = 32


@dataclass(frozen=True)
class Stream:
    """One referenced LZ77 stream."""

    offset: int
    unpacked_bytes: int
    compressed_bytes: int
    pointer_sites: int

    @property
    def tiles_4bpp(self) -> int:
        return self.unpacked_bytes // TILE_4BPP

    def as_dict(self) -> dict:
        return {
            "offset": self.offset,
            "unpacked_bytes": self.unpacked_bytes,
            "compressed_bytes": self.compressed_bytes,
            "pointer_sites": self.pointer_sites,
            "tiles_4bpp": self.tiles_4bpp,
        }


def asset_rows(streams: list[Stream]) -> list[dict]:
    """Every stream as a JSON row, sorted by ROM offset.

    ``summarize`` deliberately keeps only the busiest streams: a report with
    10,000 rows is not what a person reads. A consumer that needs all of them
    (``gfx on-screen --inventory`` ranks every referenced stream, not the top
    ten) has to ask for the full list separately, so the two shapes never mix.
    """
    return [stream.as_dict() for stream in sorted(streams, key=lambda s: s.offset)]


@dataclass(frozen=True)
class SizeWindow:
    """The size range a renderer or OCR pass really looked at."""

    min_bytes: int = 0x100
    max_bytes: int = 0x8000

    def __post_init__(self) -> None:
        if self.min_bytes < 0 or self.max_bytes < self.min_bytes:
            raise ValueError("window needs 0 <= min_bytes <= max_bytes")

    def contains(self, stream: Stream) -> bool:
        return self.min_bytes <= stream.unpacked_bytes <= self.max_bytes


@dataclass(frozen=True)
class Coverage:
    """How many referenced streams a window covered, and what it missed."""

    total: int
    inside: int
    outside: int
    outside_with_word_area: int
    outside_offsets: tuple[int, ...]

    @property
    def complete(self) -> bool:
        return self.outside == 0


def _in_ranges(position: int, starts: list[int], ranges: list[tuple[int, int]]) -> bool:
    import bisect

    index = bisect.bisect_right(starts, position) - 1
    return index >= 0 and position < ranges[index][1]


def scan(rom: bytes | bytearray, *, rom_base: int = ROM_BASE) -> list[Stream]:
    """Return every referenced LZ77 stream in ``rom``, sorted by offset.

    A stream counts as referenced when at least one aligned pointer word outside
    another stream's payload points at its first byte.
    """
    data = bytes(rom)
    locks = graphic_lock_ranges(data, rom_base=rom_base)
    lock_starts = [start for start, _ in locks]
    valid: dict[int, int | None] = {}
    sites: dict[int, int] = {}

    for position in range(0, len(data) - 3, 4):
        if _in_ranges(position, lock_starts, locks):
            continue
        value = struct.unpack_from("<I", data, position)[0]
        if not rom_base <= value < rom_base + len(data):
            continue
        target = value - rom_base
        if target not in valid:
            valid[target] = lz77_stream_length(data, target)
        if valid[target] is not None:
            sites[target] = sites.get(target, 0) + 1

    streams = []
    for offset in sorted(sites):
        unpacked = data[offset + 1] | (data[offset + 2] << 8) | (data[offset + 3] << 16)
        streams.append(Stream(
            offset=offset,
            unpacked_bytes=unpacked,
            compressed_bytes=valid[offset] or 0,
            pointer_sites=sites[offset],
        ))
    return streams


def coverage(
    streams: list[Stream],
    window: SizeWindow,
    *,
    min_tiles_for_word: int = 3,
) -> Coverage:
    """Count what ``window`` covered and what it never rendered.

    ``min_tiles_for_word`` separates the misses that *could* hold a word from
    the padded ones: a stream below three 8x8 tiles has no room for one.
    """
    threshold = min_tiles_for_word * TILE_4BPP
    outside = [s for s in streams if not window.contains(s)]
    return Coverage(
        total=len(streams),
        inside=len(streams) - len(outside),
        outside=len(outside),
        outside_with_word_area=sum(1 for s in outside if s.unpacked_bytes >= threshold),
        outside_offsets=tuple(s.offset for s in outside),
    )


def size_buckets(streams: list[Stream]) -> dict[str, int]:
    """Count streams by unpacked size, in the buckets a graphics pass plans with."""
    bounds = (
        ("<=512B", 0x200),
        ("<=4KiB", 0x1000),
        ("<=16KiB", 0x4000),
    )
    buckets = {name: 0 for name, _ in bounds}
    buckets[">16KiB"] = 0
    for stream in streams:
        for name, limit in bounds:
            if stream.unpacked_bytes <= limit:
                buckets[name] += 1
                break
        else:
            buckets[">16KiB"] += 1
    return buckets


def summarize(
    streams: list[Stream],
    *,
    window: SizeWindow | None = None,
    min_tiles_for_word: int = 3,
    top: int = 10,
) -> dict:
    """JSON-ready report: counts, size buckets, coverage and the busiest streams.

    Pass ``window`` to see the gap between "all referenced streams" and "what a
    renderer with that size range actually looked at".
    """
    report: dict = {
        "ok": True,
        "referenced_lz77_assets": len(streams),
        "pointer_sites": sum(s.pointer_sites for s in streams),
        "compressed_bytes": sum(s.compressed_bytes for s in streams),
        "unpacked_bytes": sum(s.unpacked_bytes for s in streams),
        "size_buckets": size_buckets(streams),
        "top_by_pointer_sites": [
            {
                "offset": s.offset,
                "unpacked_bytes": s.unpacked_bytes,
                "compressed_bytes": s.compressed_bytes,
                "pointer_sites": s.pointer_sites,
            }
            for s in sorted(
                streams, key=lambda s: (s.pointer_sites, s.unpacked_bytes), reverse=True
            )[:top]
        ],
    }
    if window is not None:
        cov = coverage(streams, window, min_tiles_for_word=min_tiles_for_word)
        report["window"] = {
            "min_bytes": window.min_bytes,
            "max_bytes": window.max_bytes,
            "covered": cov.inside,
            "outside": cov.outside,
            "outside_with_word_area": cov.outside_with_word_area,
            "complete": cov.complete,
            "outside_offsets": list(cov.outside_offsets),
        }
    return report
