"""Prove which referenced graphics a RAM dump really has on screen.

A label is only allowed into a shipped manifest once its sheet was seen on a
real screen: live pointer, tiles present in VRAM, decoded sheet rendered 1:1.
That check used to be ad-hoc. This module is the reusable part of it - it
compares the tiles of a decoded sheet with the tiles a memory dump holds.

It deliberately leaves the ROM out of every result: the report names offsets
and counts, never pixels. A tile is only compared by its 32 (4bpp) or 64
(8bpp) bytes, which is enough to prove presence, not to reproduce artwork.

Two things make the comparison meaningful:

* only *useful* tiles count - a blank tile or a single flat colour is on every
  screen and proves nothing,
* tiles are aligned to their natural size, exactly as the PPU reads them, so a
  byte-shifted copy of a tile is not mistaken for the tile itself.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from glyphwerk.gfx.inventory import Stream
from glyphwerk.gfx.lz77 import decompress_lz77

TILE_4BPP = 32
TILE_8BPP = 64


def useful_tiles(data: bytes, *, size: int = TILE_4BPP) -> frozenset[bytes]:
    """Aligned tiles that carry shape: neither empty nor one flat colour.

    The last partial tile is ignored, as the PPU only reads whole tiles.
    """
    if size <= 0:
        raise ValueError("tile size must be positive")
    tiles: set[bytes] = set()
    for start in range(0, len(data) - size + 1, size):
        tile = data[start:start + size]
        if max(tile) == 0:
            continue
        if len(set(tile)) == 1:
            continue
        tiles.add(tile)
    return frozenset(tiles)


@dataclass(frozen=True)
class Match:
    """How many of a sheet's useful tiles the screen holds."""

    offset: int
    hits: int
    sheet_tiles: int
    vram_tiles: int
    unpacked_bytes: int = 0
    pointer_sites: int = 0
    bpp: int = 4

    @property
    def ratio(self) -> float:
        return self.hits / self.sheet_tiles if self.sheet_tiles else 0.0

    def as_dict(self) -> dict:
        return {
            "offset": f"0x{self.offset:07X}",
            "hits": self.hits,
            "sheet_tiles": self.sheet_tiles,
            "vram_tiles": self.vram_tiles,
            "ratio": round(self.ratio, 4),
            "unpacked_bytes": self.unpacked_bytes,
            "pointer_sites": self.pointer_sites,
            "bpp": self.bpp,
        }


def match_tiles(
    sheet: bytes,
    vram_tiles: Iterable[bytes] | frozenset[bytes],
    *,
    size: int = TILE_4BPP,
) -> tuple[int, int]:
    """Return ``(hits, useful sheet tiles)`` for one decoded sheet."""
    wanted = vram_tiles if isinstance(vram_tiles, frozenset) else frozenset(vram_tiles)
    sheet_tiles = useful_tiles(sheet, size=size)
    return len(sheet_tiles & wanted), len(sheet_tiles)


def match_sheet(
    sheet: bytes,
    vram: bytes,
    *,
    offset: int = 0,
    size: int = TILE_4BPP,
) -> Match:
    """Compare one decoded sheet against a raw VRAM dump."""
    screen = useful_tiles(vram, size=size)
    hits, total = match_tiles(sheet, screen, size=size)
    return Match(offset=offset, hits=hits, sheet_tiles=total,
                 vram_tiles=len(screen),
                 unpacked_bytes=len(sheet), bpp=size // 8)


def rank_streams(
    rom: bytes,
    streams: Sequence[Stream],
    vram: bytes,
    *,
    sizes: Sequence[int] = (TILE_4BPP,),
    min_hits: int = 1,
) -> list[Match]:
    """Rank referenced LZ77 streams by how many of their tiles are on screen.

    ``streams`` is what :func:`glyphwerk.gfx.inventory.scan` returns, so the
    caller decides which ROM and which pointer scan the ranking is based on.
    A broken stream is skipped, not fatal: one bad pointer must not hide the
    real match.
    """
    if min_hits < 0:
        raise ValueError("min_hits must not be negative")
    raw = [useful_tiles(vram, size=size) for size in sizes]
    ranked: list[Match] = []
    for stream in streams:
        try:
            unpacked, _ = decompress_lz77(rom, stream.offset)
        except (IndexError, ValueError):
            continue
        hits = 0
        tiles = 0
        screen_tiles = 0
        best_bpp = sizes[0] // 8
        for size, screen in zip(sizes, raw, strict=True):
            sheet_hits, sheet_tiles = match_tiles(unpacked, screen, size=size)
            if sheet_hits > hits:
                hits, tiles = sheet_hits, sheet_tiles
                screen_tiles, best_bpp = len(screen), size // 8
        if hits < min_hits:
            continue
        ranked.append(Match(
            offset=stream.offset,
            hits=hits,
            sheet_tiles=tiles,
            vram_tiles=screen_tiles,
            unpacked_bytes=stream.unpacked_bytes,
            pointer_sites=stream.pointer_sites,
            bpp=best_bpp,
        ))
    return sorted(ranked, key=lambda m: (m.hits, m.ratio), reverse=True)


@dataclass(frozen=True)
class ScreenSeen:
    """How far one referenced sheet got across a set of real screens."""

    offset: int
    sheet_tiles: int
    best_hits: int
    best_ratio: float
    screens_seen: int
    unpacked_bytes: int = 0
    pointer_sites: int = 0
    screens: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "offset": f"0x{self.offset:07X}",
            "best_hits": self.best_hits,
            "sheet_tiles": self.sheet_tiles,
            "best_ratio": round(self.best_ratio, 4),
            "screens_seen": self.screens_seen,
            "unpacked_bytes": self.unpacked_bytes,
            "pointer_sites": self.pointer_sites,
            "screens": list(self.screens),
        }


def coverage_across(
    rom: bytes,
    streams: Sequence[Stream],
    screens: Sequence[bytes],
    *,
    size: int = TILE_4BPP,
    min_ratio: float = 0.9,
    min_tiles: int = 1,
    names: Sequence[str] | None = None,
) -> list[ScreenSeen]:
    """Count, per referenced sheet, on how many real screens it was present.

    One VRAM dump answers "is this sheet loaded right now"; a set of dumps
    answers "was this sheet ever loaded", which is the question a coverage
    claim needs. A sheet counts for a screen when at least ``min_ratio`` of its
    useful tiles are in that screen's VRAM - a 560-tile tileset never sits
    completely in 798 tile slots, so a full match would hide it.

    ``names`` labels the dumps so each row can say *which* screens it was on;
    a hit count alone is not checkable by a reader.

    Only whole tiles are compared, so the result stays a presence proof and
    never a copy of the artwork.
    """
    if not 0.0 < min_ratio <= 1.0:
        raise ValueError("min_ratio must be in (0, 1]")
    if not screens:
        raise ValueError("coverage needs at least one screen")
    if names is not None and len(names) != len(screens):
        raise ValueError("names must label every screen")
    screen_tiles = [useful_tiles(vram, size=size) for vram in screens]
    rows: list[ScreenSeen] = []
    for stream in streams:
        try:
            unpacked, _ = decompress_lz77(rom, stream.offset)
        except (IndexError, ValueError):
            continue
        sheet = useful_tiles(unpacked, size=size)
        if len(sheet) < min_tiles:
            continue
        best_hits, seen, where = 0, 0, []
        for index, tiles in enumerate(screen_tiles):
            hits = len(sheet & tiles)
            best_hits = max(best_hits, hits)
            if hits / len(sheet) >= min_ratio:
                seen += 1
                if names is not None:
                    where.append(names[index])
        rows.append(ScreenSeen(
            offset=stream.offset,
            sheet_tiles=len(sheet),
            best_hits=best_hits,
            best_ratio=best_hits / len(sheet),
            screens_seen=seen,
            unpacked_bytes=stream.unpacked_bytes,
            pointer_sites=stream.pointer_sites,
            screens=tuple(where),
        ))
    return sorted(rows, key=lambda r: (r.screens_seen, r.best_ratio, r.best_hits),
                  reverse=True)


def coverage_summary(rows: Sequence[ScreenSeen], *, screened: int) -> dict:
    """Counts for a coverage claim: screened streams, seen sheets, gaps."""
    seen = [row for row in rows if row.screens_seen]
    return {
        "screened_streams": screened,
        "streams_with_tiles": len(rows),
        "seen_on_a_screen": len(seen),
        "seen_fully": sum(1 for row in seen if row.best_ratio >= 1.0),
        "never_seen": len(rows) - len(seen),
    }


def coverage_markdown(
    rows: Sequence[ScreenSeen],
    summary: dict,
    *,
    screens: Sequence[str],
    limit: int = 20,
) -> str:
    """Render the coverage numbers as a table a reviewer can check by hand.

    Each row names the dumps it was seen on, so the claim "this sheet is in the
    game" can be followed back to a specific savestate instead of trusting a
    total. Offsets and counts only, never pixels.
    """
    if limit < 0:
        raise ValueError("limit must not be negative")
    seen = [row for row in rows if row.screens_seen][:limit]
    lines = [
        "# Graphics coverage",
        "",
        f"Screened {summary['screened_streams']} referenced sheets against "
        f"{len(screens)} real screens: {summary['streams_with_tiles']} carry tiles, "
        f"{summary['seen_on_a_screen']} were seen on a screen "
        f"({summary['seen_fully']} completely), {summary['never_seen']} were not.",
        "",
        "| sheet | tiles | best | ratio | screens |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in seen:
        where = ", ".join(f"`{name}`" for name in row.screens) or "-"
        lines.append(
            f"| `0x{row.offset:07X}` | {row.sheet_tiles} | {row.best_hits} | "
            f"{row.best_ratio:.2f} | {where} |")
    if not seen:
        lines.append("| - | - | - | - | no sheet was seen |")
    lines.extend([
        "",
        "Screens: " + ", ".join(f"`{name}`" for name in screens) + ".",
        "",
        "Counts only; no pixels and no game bytes are stored here.",
    ])
    return "\n".join(lines) + "\n"
