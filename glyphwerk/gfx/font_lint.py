"""GBA 2bpp 16x16 font glyph decoder, encoder, and vertical-clipping linter.

GBA Gen-3 proportional fonts store each 16x16 glyph as four consecutive 8x8
2bpp tiles (64 bytes total) in row-major tile order:
    tile 0: top-left     (x=0..7,  y=0..7)
    tile 1: top-right    (x=8..15, y=0..7)
    tile 2: bottom-left  (x=0..7,  y=8..15)
    tile 3: bottom-right (x=8..15, y=8..15)

Within each 2bpp tile (16 bytes), each row occupies 2 bytes (4 pixels/byte,
LSB-first). Pixel values are 0 (transparent background), 1 (foreground ink),
2 (shadow), and 3 (alternate/outline depending on palette).

Diacritics such as umlauts (A/O/U with dots) frequently clip inside tight GBA
tile windows if foreground ink or shadow pixels appear in top rows (e.g. y=0)
or bottom rows (e.g. y=15). This linter detects those collisions statically
directly from raw 2bpp font tables without requiring an emulator.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

TILE_BYTES_2BPP = 16
GLYPH_BYTES_16X16_2BPP = 64


@dataclass(frozen=True)
class FontClipFinding:
    codepoint: int
    label: str
    offset: int
    zone: str  # "top" | "bottom"
    row: int
    active_pixels: int
    ink_pixels: int
    shadow_pixels: int


@dataclass(frozen=True)
class GlyphBounds:
    codepoint: int
    label: str
    offset: int
    min_y: int | None
    max_y: int | None
    min_x: int | None
    max_x: int | None
    active_pixels: int


def decode_2bpp_16x16_glyph(data: bytes | bytearray | memoryview, offset: int = 0) -> list[list[int]]:
    """Decode one 64-byte 16x16 2bpp GBA font glyph into a 16x16 pixel grid (values 0..3)."""
    if offset < 0 or offset + GLYPH_BYTES_16X16_2BPP > len(data):
        raise ValueError(
            f"2bpp glyph slice [0x{offset:X}..0x{offset + GLYPH_BYTES_16X16_2BPP:X}) "
            f"out of bounds for buffer of length {len(data)}"
        )
    grid = [[0] * 16 for _ in range(16)]
    for tile_idx in range(4):
        tx = (tile_idx & 1) * 8
        ty = (tile_idx >> 1) * 8
        tile_base = offset + tile_idx * TILE_BYTES_2BPP
        for row in range(8):
            b0 = data[tile_base + row * 2]
            b1 = data[tile_base + row * 2 + 1]
            y = ty + row
            for px in range(4):
                grid[y][tx + px] = (b0 >> (px * 2)) & 0x03
                grid[y][tx + 4 + px] = (b1 >> (px * 2)) & 0x03
    return grid


def encode_2bpp_16x16_glyph(grid: list[list[int]]) -> bytes:
    """Encode a 16x16 pixel grid (values 0..3) into a 64-byte GBA 2bpp font glyph."""
    if len(grid) != 16 or any(len(row) != 16 for row in grid):
        raise ValueError("Expected a 16x16 pixel grid")
    out = bytearray(GLYPH_BYTES_16X16_2BPP)
    for tile_idx in range(4):
        tx = (tile_idx & 1) * 8
        ty = (tile_idx >> 1) * 8
        tile_base = tile_idx * TILE_BYTES_2BPP
        for row in range(8):
            y = ty + row
            b0 = 0
            b1 = 0
            for px in range(4):
                v0 = grid[y][tx + px]
                v1 = grid[y][tx + 4 + px]
                if not (0 <= v0 <= 3 and 0 <= v1 <= 3):
                    raise ValueError(f"Pixel values must be in 0..3, got {v0}, {v1}")
                b0 |= v0 << (px * 2)
                b1 |= v1 << (px * 2)
            out[tile_base + row * 2] = b0
            out[tile_base + row * 2 + 1] = b1
    return bytes(out)


def measure_glyph_bounds(
    data: bytes | bytearray | memoryview,
    offset: int,
    *,
    codepoint: int = 0,
    label: str = "",
    active_values: Iterable[int] = (1, 2, 3),
) -> GlyphBounds:
    """Measure active pixel bounding box of a 16x16 2bpp glyph."""
    active = frozenset(active_values)
    grid = decode_2bpp_16x16_glyph(data, offset)
    xs: list[int] = []
    ys: list[int] = []
    for y in range(16):
        row = grid[y]
        for x in range(16):
            if row[x] in active:
                xs.append(x)
                ys.append(y)
    if not xs:
        return GlyphBounds(codepoint, label, offset, None, None, None, None, 0)
    return GlyphBounds(
        codepoint=codepoint,
        label=label,
        offset=offset,
        min_y=min(ys),
        max_y=max(ys),
        min_x=min(xs),
        max_x=max(xs),
        active_pixels=len(xs),
    )


def check_2bpp_glyph_clipping(
    data: bytes | bytearray | memoryview,
    offset: int,
    *,
    codepoint: int,
    label: str = "",
    forbidden_top_rows: Iterable[int] = (0,),
    forbidden_bottom_rows: Iterable[int] = (),
    active_values: Iterable[int] = (1, 2, 3),
    ink_value: int = 1,
) -> list[FontClipFinding]:
    """Return clipping findings for any active pixel falling inside forbidden rows."""
    active = frozenset(active_values)
    grid = decode_2bpp_16x16_glyph(data, offset)
    findings: list[FontClipFinding] = []

    for zone, rows in (("top", forbidden_top_rows), ("bottom", forbidden_bottom_rows)):
        for row_idx in sorted(set(rows)):
            if not (0 <= row_idx < 16):
                raise ValueError(f"Row index {row_idx} outside 0..15")
            row_vals = grid[row_idx]
            act_cnt = sum(1 for v in row_vals if v in active)
            if act_cnt > 0:
                ink_cnt = sum(1 for v in row_vals if v == ink_value)
                shd_cnt = act_cnt - ink_cnt
                findings.append(
                    FontClipFinding(
                        codepoint=codepoint,
                        label=label or f"0x{codepoint:02X}",
                        offset=offset,
                        zone=zone,
                        row=row_idx,
                        active_pixels=act_cnt,
                        ink_pixels=ink_cnt,
                        shadow_pixels=shd_cnt,
                    )
                )
    return findings


def lint_2bpp_font_table(
    rom: bytes | bytearray | memoryview,
    table_offset: int,
    *,
    codepoints: Iterable[int] | dict[int, str],
    glyph_stride: int = GLYPH_BYTES_16X16_2BPP,
    forbidden_top_rows: Iterable[int] = (0,),
    forbidden_bottom_rows: Iterable[int] = (),
    active_values: Iterable[int] = (1, 2, 3),
    ink_value: int = 1,
) -> list[FontClipFinding]:
    """Lint selected glyph codepoints inside a contiguous GBA 2bpp font table."""
    if glyph_stride < GLYPH_BYTES_16X16_2BPP:
        raise ValueError(f"glyph_stride must be >= {GLYPH_BYTES_16X16_2BPP}, got {glyph_stride}")

    if isinstance(codepoints, dict):
        items = list(codepoints.items())
    else:
        items = [(cp, f"0x{cp:02X}") for cp in codepoints]

    all_findings: list[FontClipFinding] = []
    for cp, label in items:
        if cp < 0:
            raise ValueError(f"Negative codepoint: {cp}")
        off = table_offset + cp * glyph_stride
        all_findings.extend(
            check_2bpp_glyph_clipping(
                rom,
                off,
                codepoint=cp,
                label=label,
                forbidden_top_rows=forbidden_top_rows,
                forbidden_bottom_rows=forbidden_bottom_rows,
                active_values=active_values,
                ink_value=ink_value,
            )
        )
    return all_findings
