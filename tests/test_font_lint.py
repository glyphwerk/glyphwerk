"""Tests for GBA 2bpp 16x16 font glyph codec, vertical-clipping linter, and CLI."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from glyphwerk.cli import main as cli_main
from glyphwerk.gfx.font_lint import (
    GLYPH_BYTES_16X16_2BPP,
    check_2bpp_glyph_clipping,
    decode_2bpp_16x16_glyph,
    encode_2bpp_16x16_glyph,
    lint_2bpp_font_table,
    measure_glyph_bounds,
)


def _blank_grid() -> list[list[int]]:
    return [[0] * 16 for _ in range(16)]


class TestFontLint2bpp(unittest.TestCase):
    def test_encode_decode_roundtrip(self) -> None:
        grid = _blank_grid()
        for y in range(16):
            for x in range(16):
                grid[y][x] = (x + 2 * y) % 4
        raw = encode_2bpp_16x16_glyph(grid)
        self.assertEqual(len(raw), GLYPH_BYTES_16X16_2BPP)
        decoded = decode_2bpp_16x16_glyph(raw)
        self.assertEqual(decoded, grid)

    def test_top_row_umlaut_clipping_detected(self) -> None:
        grid = _blank_grid()
        grid[0][3] = 1
        grid[0][6] = 1
        grid[0][4] = 2
        for y in range(3, 12):
            grid[y][2] = 1
            grid[y][7] = 1
        raw = encode_2bpp_16x16_glyph(grid)

        findings = check_2bpp_glyph_clipping(
            raw, 0, codepoint=0x01, label="A_umlaut", forbidden_top_rows=(0,)
        )
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f.zone, "top")
        self.assertEqual(f.row, 0)
        self.assertEqual(f.active_pixels, 3)
        self.assertEqual(f.ink_pixels, 2)
        self.assertEqual(f.shadow_pixels, 1)

        bounds = measure_glyph_bounds(raw, 0, codepoint=0x01, label="A_umlaut")
        self.assertEqual(bounds.min_y, 0)
        self.assertEqual(bounds.max_y, 11)

    def test_clean_shifted_umlaut_passes(self) -> None:
        grid = _blank_grid()
        grid[1][3] = 1
        grid[1][6] = 1
        for y in range(4, 13):
            grid[y][2] = 1
            grid[y][7] = 1
        raw = encode_2bpp_16x16_glyph(grid)

        findings = check_2bpp_glyph_clipping(
            raw, 0, codepoint=0x01, label="A_umlaut_fixed", forbidden_top_rows=(0,)
        )
        self.assertEqual(findings, [])

    def test_table_lint_and_bottom_descender_check(self) -> None:
        table = bytearray(GLYPH_BYTES_16X16_2BPP * 4)
        g_clean = _blank_grid()
        g_clean[4][4] = 1
        table[1 * 64 : 2 * 64] = encode_2bpp_16x16_glyph(g_clean)
        g_desc = _blank_grid()
        g_desc[15][5] = 1
        table[2 * 64 : 3 * 64] = encode_2bpp_16x16_glyph(g_desc)

        findings = lint_2bpp_font_table(
            bytes(table),
            table_offset=0,
            codepoints={1: "clean", 2: "descender"},
            forbidden_top_rows=(0,),
            forbidden_bottom_rows=(15,),
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].codepoint, 2)
        self.assertEqual(findings[0].zone, "bottom")
        self.assertEqual(findings[0].row, 15)

    def test_out_of_bounds_raises_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            decode_2bpp_16x16_glyph(bytes(32), 0)
        with self.assertRaises(ValueError):
            check_2bpp_glyph_clipping(bytes(64), 0, codepoint=0, forbidden_top_rows=(16,))

    def test_cli_gfx_font_lint_pass_and_fail(self) -> None:
        table = bytearray(GLYPH_BYTES_16X16_2BPP * 3)
        g_ok = _blank_grid()
        g_ok[2][4] = 1
        table[1 * 64 : 2 * 64] = encode_2bpp_16x16_glyph(g_ok)
        g_clip = _blank_grid()
        g_clip[0][4] = 1
        table[2 * 64 : 3 * 64] = encode_2bpp_16x16_glyph(g_clip)

        with tempfile.TemporaryDirectory() as tmp:
            rom_path = Path(tmp) / "synthetic.bin"
            report_path = Path(tmp) / "report.json"
            rom_path.write_bytes(bytes(table))

            buf_ok = io.StringIO()
            with contextlib.redirect_stdout(buf_ok):
                rc_ok = cli_main(
                    [
                        "gfx",
                        "font-lint",
                        "--rom",
                        str(rom_path),
                        "--table-offset",
                        "0x0",
                        "--codepoints",
                        "0x01",
                    ]
                )
            self.assertEqual(rc_ok, 0)
            self.assertTrue(json.loads(buf_ok.getvalue())["ok"])

            buf_fail = io.StringIO()
            with contextlib.redirect_stdout(buf_fail):
                rc_fail = cli_main(
                    [
                        "gfx",
                        "font-lint",
                        "--rom",
                        str(rom_path),
                        "--table-offset",
                        "0x0",
                        "--codepoints",
                        "0x01,0x02",
                        "--report",
                        str(report_path),
                    ]
                )
            self.assertEqual(rc_fail, 1)
            parsed = json.loads(buf_fail.getvalue())
            self.assertFalse(parsed["ok"])
            self.assertEqual(len(parsed["findings"]), 1)
            self.assertEqual(parsed["findings"][0]["codepoint"], 2)
            self.assertTrue(report_path.is_file())


if __name__ == "__main__":
    unittest.main()
