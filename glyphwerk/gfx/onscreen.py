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


def check_sheet(
    rom: bytes | bytearray,
    vram: bytes,
    site: int,
    *,
    pointer: bool = False,
    sheet_bytes: int | None = None,
    size: int = TILE_4BPP,
    min_hits: int = 2,
    min_ratio: float | None = None,
) -> dict:
    """Prove one sheet: decode it and count how many of its tiles ``vram`` holds.

    This is ``gfx on-screen --sheet``; the studio runs the same check on the
    VRAM of the running game. ``pointer`` reads ``site`` as a pointer word
    first: the label jobs name the pointer *site*, and relocation moves the
    payload, so the live word decides where the sheet is. ``sheet_bytes``
    takes an uncompressed sheet of that size (the credits strip is one), which
    has no LZ77 header to say how long it is.

    ``ok`` needs ``min_hits`` matching tiles: one tile is a coincidence on a
    busy screen, so the CLI asks for two unless the caller lowers the bar.
    ``min_ratio`` raises the bar to a share of the sheet's useful tiles.
    """
    if min_hits < 0:
        raise ValueError("min_hits must not be negative")
    offset = site
    if pointer:
        if site < 0 or site + 4 > len(rom):
            raise ValueError(f"pointer site {site:#x} is past the ROM end")
        value = int.from_bytes(rom[site:site + 4], "little")
        if not 0x08000000 <= value < 0x0A000000:
            raise ValueError(f"pointer site {site:#x} holds {value:#010x}, "
                             "not a GBA ROM pointer")
        offset = value - 0x08000000
    if sheet_bytes:
        end = offset + sheet_bytes
        if end > len(rom):
            raise ValueError(f"the sheet runs past the ROM end at {end:#x}")
        sheet = bytes(rom[offset:end])
    else:
        sheet, _ = decompress_lz77(rom, offset)
    match = match_sheet(sheet, vram, offset=offset, size=size)
    payload = {"ok": match.hits >= min_hits, **match.as_dict()}
    if pointer:
        payload["pointer_site"] = f"0x{site:07X}"
        payload["sheet_offset"] = f"0x{offset:07X}"
    if payload["ok"] and min_ratio is not None:
        payload["ok"] = match.ratio >= min_ratio
        payload["min_ratio"] = min_ratio
    return payload


def rank(
    rom: bytes | bytearray,
    streams: Sequence[Stream],
    vram: bytes,
    *,
    size: int = TILE_4BPP,
    min_hits: int = 1,
    top: int = 10,
) -> dict:
    """Rank ``streams`` by their tiles in ``vram``: ``gfx on-screen`` without ``--sheet``.

    ``ok`` says that at least one stream reached ``min_hits``; ``top`` keeps the
    best matches, ``screened_streams`` says how many were looked at.
    """
    matches = rank_streams(rom, streams, vram, sizes=(size,), min_hits=min_hits)
    return {
        "ok": bool(matches),
        "screened_streams": len(streams),
        "matching_streams": len(matches),
        "top": [m.as_dict() for m in matches[:top]],
    }
