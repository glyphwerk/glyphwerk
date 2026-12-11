"""Tests for the proportional ribbon job (``glyphwerk.gfx.ribbon``).

Every fixture is synthetic: a 96-pixel-wide, 8-pixel-high strip of palette
indices, two hand-drawn letters plus a comma and a period, one compressed LZ77
stream and 64 KB of FF space. No game data is involved.
"""
from __future__ import annotations

import json

import pytest

from glyphwerk.gfx.asset import decode_tiles, encode_tiles
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.ribbon import (
    RibbonJob,
    apply,
    compose,
    harvest,
    ink_runs,
    load_jobs_from_dict,
    load_ribbon,
    self_check,
)

WIDTH, HEIGHT = 96, 8
FIELD, WHITE, SHADOW, DIM, BORDER = 1, 15, 9, 13, 0


def _job(**overrides) -> RibbonJob:
    row = {
        "name": "ribbon", "sheet": 0x1000,
        "source": "AB A",
        "parts": [{"text": "AB"}],
        "start": 4, "space": 3,
        "ink": [WHITE, SHADOW, DIM], "field": FIELD, "transparent": BORDER,
        "normalise": {"13": 15},
    }
    row.update(overrides)
    return RibbonJob.from_dict(row, "test")


#: letter -> (ink rows, cell advance); ``#`` is white, ``s`` the shadow.
#: Only ``#``/``s`` are ink, a gap column in the art is part of the cell.
LETTERS = {
    "A": (("##", "#s", "##"), 3),
    "B": (("##", "##", "##"), 3),
    ",": ((".", ".", "."), 3),
    ".": (("###", "...", "..."), 4),
}

#: The comma sits one pixel inside its cell, so its measured run starts late.
COMMA_ROWS = (".#", ".#", ".#")
PERIOD_ROWS = ("###", "...", "...")


def _draw(pixels: bytearray, x0: int, text: str, *, space: int = 3) -> int:
    """Paint ``text`` from ``x0`` and return the x after the last cell."""
    x = x0
    for char in text:
        if char == " ":
            x += space
            continue
        rows, advance = LETTERS[char]
        if char == ",":
            rows = COMMA_ROWS
        elif char == ".":
            rows = PERIOD_ROWS
        for y, row in enumerate(rows):
            for dx, cell in enumerate(row):
                if cell == ".":
                    continue
                pixels[y * WIDTH + x + dx] = WHITE if cell == "#" else SHADOW
        # The comma's advance includes its one-pixel inset.
        x += advance + (1 if char == "," else 0)
    return x


def _image(text: str = "AB A", **kwargs) -> bytearray:
    pixels = bytearray([FIELD] * (WIDTH * HEIGHT))
    pixels[0] = BORDER
    _draw(pixels, 4, text, **kwargs)
    return pixels


def _rom(pixels: bytearray, *, sheet: int = 0x1000, size: int = 0x10000) -> bytearray:
    rom = bytearray(b"\xff" * size)
    blob = compress_lz77(encode_tiles(bytes(pixels), 4, WIDTH // 8, 1))
    rom[sheet:sheet + len(blob)] = blob
    return rom


def _decompose(rom: bytes, sheet: int = 0x1000) -> bytes:
    raw, _ = decompress_lz77(rom, sheet)
    return bytes(decode_tiles(raw, 4, len(raw) // 32, 1))


def test_harvest_reads_the_proportional_advance_from_the_gap() -> None:
    job = _job(source="AB A", parts=[{"text": ""}])
    pixels = _image("AB A")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    # A is two pixels of ink and touches B, so it advances two plus one.
    assert font.glyphs["A"].advance == 3
    assert font.glyphs["B"].advance == 3
    # The shadow is art at its fixed palette index, not the redrawn ink.
    assert any("9" in row for row in font.glyphs["A"].rows)


def test_a_word_boundary_does_not_widen_the_advance() -> None:
    tight = _image("AB")
    wide = _image("AB A")
    job = _job(source="AB", parts=[{"text": ""}])
    assert harvest(job, tight, width=WIDTH, height=HEIGHT).glyphs["B"].advance == 3
    job = _job(source="AB A", parts=[{"text": ""}])
    # B is followed by a word space of three plus the usual one-pixel gap; the
    # space is removed from the advance, so it stays three.
    assert harvest(job, wide, width=WIDTH, height=HEIGHT).glyphs["B"].advance == 3


def test_an_inset_letter_is_shifted_and_advances_wider() -> None:
    job = _job(source="A,", parts=[{"text": ""}], inset={",": 1})
    pixels = _image("A,")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    assert font.glyphs[","].rows[0].startswith(".")
    assert font.glyphs[","].advance == len(font.glyphs[","].rows[0]) + 1
    # A in front of the inset comma keeps the tight advance.
    assert font.glyphs["A"].advance == 3


def test_two_arts_for_one_letter_are_refused() -> None:
    pixels = _image("AB A")
    # Damage the second A at x=13: same letter, different art.
    pixels[4 * WIDTH + 13] = WHITE
    job = _job(source="AB A", parts=[{"text": ""}])
    with pytest.raises(ValueError, match="differs between occurrences"):
        harvest(job, pixels, width=WIDTH, height=HEIGHT)


def test_a_letter_may_not_overrun_the_first_copied_span() -> None:
    pixels = _image("AB A")
    job = _job(source="AB A", parts=[{"keep": [8, 12]}])
    with pytest.raises(ValueError, match="runs past the first copied span"):
        harvest(job, pixels, width=WIDTH, height=HEIGHT)


def test_an_extra_glyph_comes_from_a_measured_span() -> None:
    pixels = _image("AB A")
    _draw(pixels, 40, ".")
    job = _job(source="AB A", parts=[{"text": "AB."}], extra_glyphs={".": [40, 43]})
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    assert font.glyphs["."].advance == 4


def test_self_check_rejects_a_source_that_does_not_match() -> None:
    job = _job(source="AB A", parts=[{"text": ""}])
    pixels = _image("AB A")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    out, end = compose(font, job, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="english retype differs"):
        self_check(font, _job(source="BA A", parts=[{"text": ""}]), pixels, end,
                   width=WIDTH, height=HEIGHT)


def test_apply_retypes_in_place_and_keeps_the_copied_span() -> None:
    pixels = _image("AB A")
    _draw(pixels, 40, "A")
    job = _job(source="AB A", parts=[{"text": "AB"}, {"gap": 3}, {"keep": [40, 43]}],
               limit=0x2000)
    rom = _rom(pixels)
    patched, reports = apply(bytes(rom), [job])
    assert len(reports) == 1
    assert reports[0].end == 16          # "AB" + gap 3 + the three kept pixels
    assert reports[0].limit == 0x1000    # absolute 0x2000 minus the sheet
    back, tiles = load_ribbon(patched, 0x1000)
    assert tiles == WIDTH // 8
    # "A" starts at 4, "B" at 7: ink and shadow are really in the stream.
    assert back[0 * WIDTH + 4] == WHITE
    assert back[1 * WIDTH + 5] == SHADOW
    assert back[2 * WIDTH + 7] == WHITE
    # The gap between "AB" and the copied span stays field colour.
    assert back[0 * WIDTH + 10] == FIELD
    assert back[0 * WIDTH + 12] == FIELD
    # The copied span survives exactly, even though the clear pass wiped the ink:
    # it is pasted at x=13 after "AB" and the gap of three.
    assert back[2 * WIDTH + 13] == WHITE
    assert back[1 * WIDTH + 14] == SHADOW
    assert back[0 * WIDTH + 15] == FIELD


def test_apply_refuses_a_ribbon_that_outgrows_the_slot() -> None:
    pixels = _image("AB A")
    job = _job(source="AB A", parts=[{"text": "AB A"}], limit=0x1001)
    with pytest.raises(ValueError, match="do not fit"):
        apply(bytes(_rom(pixels)), [job])


def test_apply_without_a_limit_uses_the_stored_slot() -> None:
    """No ``limit`` in the job must not mean "write into the next asset".

    The English strip compresses to 69 bytes; "ABAB" needs 70, so the default
    slot is the stored length and the grown ribbon is refused.
    """
    pixels = _image("AB A")
    job = _job(source="AB A", parts=[{"text": "ABAB"}])
    with pytest.raises(ValueError, match="do not fit the 69-byte slot"):
        apply(bytes(_rom(pixels)), [job])


def test_apply_never_writes_past_the_stored_slot() -> None:
    """The neighbour bytes behind the stream's slot survive every write."""
    pixels = _image("AB A")
    rom = _rom(pixels)
    stored = compress_lz77(encode_tiles(bytes(pixels), 4, WIDTH // 8, 1))
    end = 0x1000 + len(stored)
    sentinel = b"\x5a" * 32
    rom[end:end + len(sentinel)] = sentinel
    job = _job(source="AB A", parts=[{"text": "AB"}])
    patched, _ = apply(bytes(rom), [job])
    assert patched[0x1000:end] != bytes(rom[0x1000:end])
    assert patched[end:end + len(sentinel)] == sentinel


def test_a_null_limit_means_the_stored_slot() -> None:
    job = _job(source="AB A", parts=[{"text": "AB"}], limit=None)
    patched, reports = apply(bytes(_rom(_image("AB A"))), [job])
    assert reports[0].limit == len(compress_lz77(
        encode_tiles(bytes(_image("AB A")), 4, WIDTH // 8, 1)))
    assert _decompose(patched) != _decompose(bytes(_rom(_image("AB A"))))


def test_harvest_refuses_a_source_without_letters() -> None:
    job = _job(source="   ", parts=[{"text": ""}])
    with pytest.raises(ValueError, match="has no letters"):
        harvest(job, _image("AB"), width=WIDTH, height=HEIGHT)


def test_harvest_refuses_an_extra_glyph_outside_the_ribbon() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}], extra_glyphs={"!": [80, 120]})
    with pytest.raises(ValueError, match="extra glyph"):
        harvest(job, _image("AB"), width=WIDTH, height=HEIGHT)


def test_compose_refuses_a_negative_gap() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}, {"gap": -1}, {"text": "B"}])
    pixels = _image("AB")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="negative gap"):
        compose(font, job, pixels, width=WIDTH, height=HEIGHT)


def test_compose_clears_ghost_ink_in_column_zero() -> None:
    """The clear pass covers the whole strip, not only from ``field`` on."""
    job = _job(source="AB A", parts=[{"text": "AB"}], start=8)
    clean = _image("AB A")
    font = harvest(job, clean, width=WIDTH, height=HEIGHT)
    dirty = bytearray(clean)
    dirty[3 * WIDTH] = WHITE
    out, _end = compose(font, job, dirty, width=WIDTH, height=HEIGHT)
    assert out[3 * WIDTH] == FIELD



def test_manifest_defaults_reach_the_job() -> None:
    data = {
        "start": 7, "space": 4, "limit": "0x2000", "ink": [15, 9],
        "jobs": [{"name": "one", "sheet": "0x1000", "source": "A",
                  "parts": [{"text": "A"}]}],
    }
    _manifest, jobs = load_jobs_from_dict(data, "test.json")
    assert jobs[0].start == 7
    assert jobs[0].space == 4
    assert jobs[0].limit == 0x2000
    assert jobs[0].ink == (15, 9)


def test_ink_runs_ignore_blank_columns() -> None:
    pixels = _image("AB")
    assert ink_runs(pixels, WIDTH, HEIGHT, _job()) == [(4, 6), (7, 9)]


def test_a_tile_short_stream_is_refused() -> None:
    rom = bytearray(b"\xff" * 0x1000)
    blob = compress_lz77(b"\x01\x02\x03")
    rom[0x100:0x100 + len(blob)] = blob
    with pytest.raises(ValueError, match="whole number of 4bpp tiles"):
        load_ribbon(rom, 0x100)


def test_self_check_accepts_german_text_past_the_original_span() -> None:
    """The copied span is pasted at the cursor, so its old place may be used.

    The line grows over the English name's original columns; the name itself is
    copied out and still arrives intact at the end of the gap.
    """
    job = _job(source="AB", parts=[{"text": "AB"}, {"gap": 36}, {"keep": [40, 43]}])
    pixels = _image("AB")
    _draw(pixels, 40, "A")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    out, end = compose(font, job, pixels, width=WIDTH, height=HEIGHT)
    self_check(font, job, pixels, end, width=WIDTH, height=HEIGHT)
    assert end > 40
    # ``start`` is 4: "AB" is six pixels, the gap adds 36, so the kept "A"
    # lands at x=46 and the cursor ends at 49.
    assert end == 49
    assert out[1 * WIDTH + 46] == WHITE
    assert out[1 * WIDTH + 47] == SHADOW


def test_compose_paints_a_second_text_after_a_gap() -> None:
    """Every text part is rendered at the cursor, not at the ribbon start."""
    job = _job(source="AB", parts=[{"text": "AB"}, {"gap": 3}, {"text": "AB"}])
    pixels = _image("AB")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    out, end = compose(font, job, pixels, width=WIDTH, height=HEIGHT)
    assert end == 4 + 6 + 3 + 6
    assert out[0 * WIDTH + 13] == WHITE  # first column of the second "AB"
    assert out[1 * WIDTH + 14] == SHADOW
    assert out[2 * WIDTH + 14] == WHITE


def test_compose_refuses_text_that_runs_past_the_ribbon() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}, {"gap": 91}, {"text": "AB"}])
    pixels = _image("AB")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="runs from x=101 to x=107 outside"):
        compose(font, job, pixels, width=WIDTH, height=HEIGHT)


def test_compose_refuses_a_start_outside_the_ribbon() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}], start=WIDTH)
    pixels = _image("AB")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="start 96 is outside the 96px ribbon"):
        compose(font, job, pixels, width=WIDTH, height=HEIGHT)


def test_compose_refuses_a_kept_span_that_does_not_fit() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}, {"keep": [40, 50]}], start=88)
    pixels = _image("AB")
    font = harvest(job, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="copied span 40..50 would be pasted at x=94"):
        compose(font, job, pixels, width=WIDTH, height=HEIGHT)
    outside = _job(source="AB", parts=[{"text": "AB"}, {"keep": [90, 100]}])
    font = harvest(outside, pixels, width=WIDTH, height=HEIGHT)
    with pytest.raises(ValueError, match="keep span 90..100 is not inside"):
        compose(font, outside, pixels, width=WIDTH, height=HEIGHT)


def test_harvest_names_a_glyph_the_german_line_needs() -> None:
    job = _job(source="AB", parts=[{"text": "ABZ"}])
    with pytest.raises(ValueError, match="missing glyphs 'Z'"):
        harvest(job, _image("AB"), width=WIDTH, height=HEIGHT)


def test_apply_refuses_a_limit_before_the_sheet() -> None:
    job = _job(source="AB", parts=[{"text": "AB"}], limit=0x800)
    with pytest.raises(ValueError, match="limit 0x800 is before the sheet at 0x1000"):
        apply(bytes(_rom(_image("AB"))), [job])


def test_a_job_file_without_a_jobs_key_is_one_job() -> None:
    data = {"name": "one", "sheet": "0x1000", "source": "A",
            "parts": [{"text": "A"}], "start": 4, "space": 3}
    _manifest, jobs = load_jobs_from_dict(data, "test.json")
    assert [job.name for job in jobs] == ["one"]
    assert jobs[0].start == 4


def test_extra_glyphs_reach_the_job_from_manifest_defaults() -> None:
    data = {"start": 4, "space": 3, "extra_glyphs": {".": [20, 24]},
            "jobs": [{"name": "one", "sheet": "0x1000", "source": "A",
                      "parts": [{"text": "A"}]}]}
    _manifest, jobs = load_jobs_from_dict(data, "test.json")
    assert jobs[0].extra_glyphs == ((".", 20, 24),)


def _job_json(**overrides) -> dict:
    row = {
        "name": "ribbon", "sheet": "0x1000", "source": "AB A",
        "parts": [{"text": "AB"}], "start": 4, "space": 3,
        "ink": [WHITE, SHADOW, DIM], "field": FIELD, "transparent": BORDER,
        "normalise": {"13": 15},
    }
    row.update(overrides)
    return {"jobs": [row]}


def test_the_cli_runs_the_ribbon_check(tmp_path, capsys) -> None:
    """``glyphwerk gfx ribbon --check`` is the documented entry point."""
    from glyphwerk.cli import main

    (tmp_path / "rom.gba").write_bytes(_rom(_image()))
    (tmp_path / "job.json").write_text(json.dumps(_job_json()), encoding="utf-8")

    code = main(["gfx", "ribbon", "--rom", str(tmp_path / "rom.gba"),
                 "--job", str(tmp_path / "job.json"), "--check"])

    assert code == 0
    assert "glyphs" in capsys.readouterr().out


def test_the_cli_ribbon_needs_an_output_rom_without_check(tmp_path) -> None:
    from glyphwerk.cli import main

    (tmp_path / "rom.gba").write_bytes(_rom(_image()))
    (tmp_path / "job.json").write_text(json.dumps(_job_json()), encoding="utf-8")

    with pytest.raises(SystemExit):
        main(["gfx", "ribbon", "--rom", str(tmp_path / "rom.gba"),
              "--job", str(tmp_path / "job.json")])
