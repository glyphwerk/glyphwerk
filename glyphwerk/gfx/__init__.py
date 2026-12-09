"""GBA graphics: LZ77 codec, tile helpers, indexed PNG, asset manifest and labels (see docs/GRAPHICS.md)."""

from glyphwerk.gfx.font_lint import (
    GLYPH_BYTES_16X16_2BPP,
    TILE_BYTES_2BPP,
    FontClipFinding,
    GlyphBounds,
    check_2bpp_glyph_clipping,
    decode_2bpp_16x16_glyph,
    encode_2bpp_16x16_glyph,
    lint_2bpp_font_table,
    measure_glyph_bounds,
)
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.sheet import Sheet, SheetLabel
from glyphwerk.gfx.sheet import apply as apply_sheet_labels
from glyphwerk.gfx.stripfont import (
    Glyph,
    Strip,
    StripCandidate,
    StripFont,
    build_font,
    fit_pitch,
    fit_proportional,
    guess_background,
    render,
    scan_strips,
)
from glyphwerk.gfx.tiles import diff_4bpp_tiles, remap_4bpp_tile

__all__ = [
    "GLYPH_BYTES_16X16_2BPP",
    "TILE_BYTES_2BPP",
    "FontClipFinding",
    "Glyph",
    "GlyphBounds",
    "Sheet",
    "SheetLabel",
    "Strip",
    "StripCandidate",
    "StripFont",
    "apply_sheet_labels",
    "build_font",
    "check_2bpp_glyph_clipping",
    "compress_lz77",
    "decode_2bpp_16x16_glyph",
    "decompress_lz77",
    "diff_4bpp_tiles",
    "encode_2bpp_16x16_glyph",
    "fit_pitch",
    "fit_proportional",
    "guess_background",
    "lint_2bpp_font_table",
    "measure_glyph_bounds",
    "remap_4bpp_tile",
    "render",
    "scan_strips",
]
