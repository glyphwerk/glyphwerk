"""Edge-case tests for LZ77 decompression and 4bpp tiles (issue #30)."""

import pytest

from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.tiles import diff_4bpp_tiles, remap_4bpp_tile


def test_wrong_lz77_header_byte_raises():
    with pytest.raises(ValueError):
        decompress_lz77(b"\x00\x00\x00\x00")


def test_lz77_decompress_with_offset():
    raw = bytes(range(64)) * 4
    comp = compress_lz77(raw)
    data = b"\xaa\xbb\xcc" + comp
    out, n = decompress_lz77(data, offset=3)
    assert out == raw
    assert 4 < n <= len(comp)


@pytest.mark.parametrize("vram_safe", [True, False])
def test_lz77_4kb_repeating_bytes_roundtrip(vram_safe):
    raw = b"X" * 4096
    comp = compress_lz77(raw, vram_safe=vram_safe)
    out, n = decompress_lz77(comp)
    assert out == raw
    assert n == len(comp)


def test_short_4bpp_tile_raises():
    with pytest.raises(ValueError):
        remap_4bpp_tile(b"\x00" * 31, {})


def test_identical_tilesets_diff_to_empty():
    t = bytes(range(64))
    assert diff_4bpp_tiles(t, t) == {}
