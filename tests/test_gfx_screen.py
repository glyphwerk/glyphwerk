"""Tests for the full-screen baked-text job (``glyphwerk.gfx.screen``).

Every fixture is synthetic: two 256x256 palette-index images, a two-colour
baked alphabet with a one-pixel drop shadow, a compressed tile block, a 32x32
tilemap and a 256-KB ROM of free ``FF`` space. No game data is involved.
"""
from __future__ import annotations

import struct

import pytest

from glyphwerk.gfx.lz77 import compress_lz77
from glyphwerk.gfx.screen import (
    TILE_BYTES,
    Line,
    ScreenJob,
    _expect_pointer,
    advances,
    apply,
    compose_tiles,
    core_runs,
    decode_screen,
    find_screens,
    harvest,
    load_jobs_from_dict,
    main,
    merge,
    render_line,
)

GBA_BASE = 0x08000000
SIZE = 256
BACKGROUND = 1
GREY, GREY_SHADOW = 2, 3
RED, RED_SHADOW = 4, 5


def _art(pattern: list[str], *, width: int | None = None) -> tuple[str, ...]:
    """Turn a core-only ``#`` sketch into 16-row art with a right drop shadow."""
    height = 16
    wide = width or max(len(row) for row in pattern) + 1
    grid = [["."] * wide for _ in range(height)]
    for y, row in enumerate(pattern):
        for x, cell in enumerate(row):
            if cell == "#":
                grid[y][x] = "1"
    for y in range(len(pattern)):
        for x in range(len(pattern[y])):
            if pattern[y][x] == "#" and x + 1 < wide and grid[y][x + 1] == ".":
                grid[y][x + 1] = "2"
    return tuple("".join(row) for row in grid)


LETTERS = {
    "A": _art(["##", "#.", "##"]),
    "B": _art(["##", "##", "##"]),
    ".": _art(["#"]),
    "F": _art(["##"]),          # the wide sentence period (harvested as ".final")
}


def _draw(pixels: bytearray, top: int, text: str, core: int, shadow: int,
          *, start: int = 8, space: int = 6) -> int:
    x = start
    for char in text:
        if char == " ":
            x += space
            continue
        art = LETTERS[char]
        for dy, row in enumerate(art):
            for dx, cell in enumerate(row):
                if cell == "1":
                    pixels[(top + dy) * SIZE + x + dx] = core
                elif cell == "2":
                    pixels[(top + dy) * SIZE + x + dx] = shadow
        x += len(art[0]) + 1
    return x


def _blank_pixels() -> bytearray:
    return bytearray([BACKGROUND] * (SIZE * SIZE))


def _image() -> bytearray:
    """Two lines: a sentence-final period and a three-dot ellipsis."""
    pixels = _blank_pixels()
    _draw(pixels, 8, "AAF", GREY, GREY_SHADOW)
    _draw(pixels, 32, "B...", RED, RED_SHADOW)
    return pixels


def _entries(tilemap: bytes) -> list[int]:
    return [struct.unpack_from("<H", tilemap, 2 * i)[0] for i in range(1024)]


def _streams(pixels: bytearray) -> tuple[bytes, bytes, int]:
    return compose_tiles(pixels, bytes([BACKGROUND * 0x11]) * 32, [0] * 1024, size=SIZE)


def _rom(images: list[bytearray], *, size: int = 0x40000) -> tuple[bytearray, list[tuple[int, int, int, int]]]:
    """Place each screen's two LZ77 streams with aligned pointer words."""
    rom = bytearray(b"\xff" * size)
    meta = []
    cursor = 0x2000
    for index, pixels in enumerate(images):
        tiles, tilemap, _added = _streams(pixels)
        packed, packed_map = compress_lz77(tiles), compress_lz77(tilemap)
        sheet = cursor
        rom[sheet:sheet + len(packed)] = packed
        map_offset = sheet + len(packed) + 0x80
        rom[map_offset:map_offset + len(packed_map)] = packed_map
        site = 0x200 + index * 8
        map_site = site + 4
        struct.pack_into("<I", rom, site, 0x08000000 + sheet)
        struct.pack_into("<I", rom, map_site, 0x08000000 + map_offset)
        meta.append((sheet, map_offset, site, map_site))
        cursor = map_offset + len(packed_map) + 0x200
    return rom, meta


def _job(name: str, sheet: int, map_offset: int, lines: list[Line], *,
         sheet_site: int, map_site: int, gap: int = 1,
         relocate: bool = False) -> ScreenJob:
    return ScreenJob(name, sheet, map_offset, tuple(lines),
                     sheet_pointers=(sheet_site,), map_pointers=(map_site,),
                     background=BACKGROUND, space=6, start=8, gap=gap,
                     box=(8, 232), relocate=relocate)


def _lines() -> list[Line]:
    return [
        Line(8, "AA.", "B...", GREY, GREY_SHADOW),
        Line(32, "B...", "AA.", RED, RED_SHADOW),
    ]


def test_harvest_splits_on_core_and_keeps_the_shadow() -> None:
    pixels = _image()
    assert len(core_runs(pixels, SIZE, 8, GREY)) == 3
    glyphs, measured = harvest([Line(8, "AA.", "AA.", GREY, GREY_SHADOW)], pixels)
    # The shadow column is part of the art, so A is wider than its core.
    assert "2" in "".join(glyphs["A"])
    assert len(measured) == 1


def test_period_pair_does_not_depend_on_merge_order() -> None:
    ellipsis = _blank_pixels()
    _draw(ellipsis, 8, "B...", RED, RED_SHADOW)
    narrow = harvest([Line(8, "B...", "", RED, RED_SHADOW)], ellipsis)[0]
    sentence = _blank_pixels()
    _draw(sentence, 8, "AAF", GREY, GREY_SHADOW)
    wide = harvest([Line(8, "AA.", "", GREY, GREY_SHADOW)], sentence)[0]
    assert ".final" not in wide          # one art only: the wide period is "."

    left: dict = {}
    merge(left, wide)
    merge(left, narrow)
    right: dict = {}
    merge(right, narrow)
    merge(right, wide)
    assert left == right
    assert len(left["."][0]) < len(left[".final"][0])


def test_a_final_period_uses_the_wide_art() -> None:
    glyphs, _measured = harvest(
        [Line(8, "AA.", "", GREY, GREY_SHADOW), Line(32, "B...", "", RED, RED_SHADOW)],
        _image())
    adv = advances(glyphs)
    pixels = _blank_pixels()
    render_line(glyphs, adv, pixels, Line(8, "AA.", "A.", GREY, GREY_SHADOW), "A.")
    # A advances three pixels of art plus the gap, so the period starts at x=12;
    # the wide final period has two core pixels and one shadow pixel.
    assert pixels[8 * SIZE + 12] == GREY and pixels[8 * SIZE + 13] == GREY
    assert pixels[8 * SIZE + 14] == GREY_SHADOW


def test_compose_tiles_reuses_an_existing_pattern() -> None:
    pixels = _image()
    tiles, tilemap, added = _streams(pixels)
    assert added > 0
    again, same_map, second = compose_tiles(pixels, tiles, _entries(tilemap), size=SIZE)
    assert second == 0
    assert again == tiles
    assert same_map == tilemap


def test_decode_screen_needs_a_full_tilemap() -> None:
    rom, meta = _rom([_image()])
    sheet, map_offset, _site, _map_site = meta[0]
    rom[map_offset:map_offset + 4] = compress_lz77(b"\0" * 8)
    with pytest.raises(ValueError, match="1024"):
        decode_screen(rom, sheet, map_offset)


def test_expect_pointer_rejects_a_stale_word() -> None:
    rom, meta = _rom([_image()])
    _sheet, _map, site, _map_site = meta[0]
    with pytest.raises(ValueError, match="pointer at"):
        _expect_pointer(rom, site, 0x123456)


def test_apply_repaints_relocates_and_round_trips() -> None:
    images = [_image(), _image()]
    rom, meta = _rom(images)
    jobs = [_job("warn", meta[0][0], meta[0][1], _lines(), sheet_site=meta[0][2],
                 map_site=meta[0][3], relocate=True),
            _job("error", meta[1][0], meta[1][1], _lines(), sheet_site=meta[1][2],
                 map_site=meta[1][3], relocate=True)]
    patched, reports = apply(bytes(rom), jobs)
    assert [report.name for report in reports] == ["warn", "error"]
    # The German text is longer than the English placeholder, so at least one
    # stream must have moved and its pointer word must follow.
    assert any("->" in report.sheet_place or "->" in report.map_place for report in reports)

    def target(place: str) -> int:
        return int(place.split("->")[1].strip().split(" ")[0], 16) if "->" in place \
            else int(place.split(" ")[0], 16)

    for report, (_sheet, _map, site, map_site) in zip(reports, meta, strict=True):
        sheet_target = target(report.sheet_place)
        map_target = target(report.map_place)
        assert int.from_bytes(patched[site:site + 4], "little") == 0x08000000 + sheet_target
        assert int.from_bytes(patched[map_site:map_site + 4], "little") == 0x08000000 + map_target
        # The report names the sites that were rewritten by the move.
        assert report.rewritten == {"sheet": [site] if "->" in report.sheet_place else [],
                                    "map": [map_site] if "->" in report.map_place else []}
        decoded, _stored, _map = decode_screen(patched, sheet_target, map_target)
        # The German line keeps the same number of ink runs as its letters.
        assert len(core_runs(decoded, SIZE, 8, GREY)) == len("B...")
        assert len(core_runs(decoded, SIZE, 32, RED)) == len("AA.")


def test_apply_refuses_missing_glyph() -> None:
    rom, meta = _rom([_image()])
    line = Line(8, "AA.", "Z.", GREY, GREY_SHADOW)
    jobs = [_job("bad", meta[0][0], meta[0][1], [line], sheet_site=meta[0][2],
                 map_site=meta[0][3])]
    with pytest.raises(ValueError, match="missing glyphs"):
        apply(bytes(rom), jobs)


def test_jobs_must_agree_on_the_gap() -> None:
    rom, meta = _rom([_image(), _image()])
    jobs = [_job("a", meta[0][0], meta[0][1], _lines(), sheet_site=meta[0][2],
                 map_site=meta[0][3], gap=1),
            _job("b", meta[1][0], meta[1][1], _lines(), sheet_site=meta[1][2],
                 map_site=meta[1][3], gap=2)]
    with pytest.raises(ValueError, match="disagree about the letter gap"):
        apply(bytes(rom), jobs)


def test_manifest_defaults_and_job_override() -> None:
    data = {
        "background": 1, "space": 6, "start": 8, "gap": 1, "box": [8, 232],
        "jobs": [{"name": "one", "sheet": "0x1000", "map": "0x2000",
                  "space": 4,
                  "lines": [{"top": 8, "core": 2, "edge": 3,
                             "text": "AA.", "new_text": "B."}]}],
    }
    _manifest, jobs = load_jobs_from_dict(data, "test.json")
    assert jobs[0].background == 1
    assert jobs[0].box == (8, 232)
    assert jobs[0].space == 4
    assert jobs[0].lines[0].new_text == "B."


def test_a_pinned_source_hash_is_enforced() -> None:
    rom, meta = _rom([_image()])
    line = Line(8, "AA.", "AA.", GREY, GREY_SHADOW)
    job = ScreenJob("warn", meta[0][0], meta[0][1], (line,), background=BACKGROUND,
                    source_sha256="0" * 64)
    with pytest.raises(ValueError, match="job expects"):
        apply(bytes(rom), [job])


def test_growth_without_relocate_is_refused() -> None:
    """A grown stream must not be moved by accident: the job has to opt in."""
    rom, meta = _rom([_image()])
    job = _job("warn", meta[0][0], meta[0][1], _lines(), sheet_site=meta[0][2],
               map_site=meta[0][3])
    with pytest.raises(ValueError, match="grows from .* to .*relocate"):
        apply(bytes(rom), [job])


def test_growth_without_listed_pointers_is_refused() -> None:
    """Relocation without a pointer list would rewrite nothing and orphan the text."""
    rom, meta = _rom([_image()])
    job = ScreenJob("warn", meta[0][0], meta[0][1], tuple(_lines()),
                    background=BACKGROUND, space=6, start=8,
                    box=(8, 232), relocate=True)
    with pytest.raises(ValueError, match="lists no sheet_pointers"):
        apply(bytes(rom), [job])


def test_relocation_refuses_a_decoy_word_equal_to_the_old_address() -> None:
    """A second aligned word on the old block means the inventory is incomplete."""
    rom, meta = _rom([_image()])
    sheet, _map_offset, site, map_site = meta[0]
    decoy = 0x180
    struct.pack_into("<I", rom, decoy, 0x08000000 + sheet)
    job = _job("warn", sheet, meta[0][1], _lines(), sheet_site=site,
               map_site=map_site, relocate=True)
    with pytest.raises(ValueError, match=f"word at {decoy:#x} also points at"):
        apply(bytes(rom), [job])


def test_compose_tiles_refuses_an_index_that_reaches_the_flip_bit() -> None:
    """Tile 0x400 would set the x-flip bit instead of a tile index."""
    pixels = bytearray(SIZE * SIZE)
    pixels[0] = 1
    tiles = bytes(0x00 for _ in range(1030 * TILE_BYTES))
    with pytest.raises(ValueError, match="10-bit"):
        compose_tiles(pixels, tiles, [0] * 1024, size=SIZE)


def test_find_screens_reads_a_record_by_its_shape() -> None:
    """The pair is two words: fine, but only if the map indexes real tiles."""
    rom, meta = _rom([_image()])
    sheet, map_offset, site, _map_site = meta[0]
    found = find_screens(rom)
    assert [(ref.sheet, ref.map, ref.pointer_site) for ref in found] == [
        (sheet, map_offset, site)]


def test_find_screens_refuses_a_map_that_points_past_the_sheet() -> None:
    """A word pair whose second stream is not a valid 32x32 map is not a screen."""
    pixels = _image()
    tiles, _tilemap, _added = _streams(pixels)
    packed, bogus_map = compress_lz77(tiles), compress_lz77(b"\xff" * 0x800)
    rom = bytearray(b"\xff" * 0x40000)
    rom[0x2000:0x2000 + len(packed)] = packed
    at = 0x3000
    rom[at:at + len(bogus_map)] = bogus_map
    struct.pack_into("<I", rom, 0x200, GBA_BASE + 0x2000)
    struct.pack_into("<I", rom, 0x204, GBA_BASE + at)
    assert find_screens(rom) == []


def test_find_screens_requires_the_configured_number_of_distinct_tiles() -> None:
    """One tile used 1024 times is a picture of nothing; the shape check is a filter."""
    rom, meta = _rom([_image()])
    assert len(find_screens(rom)) == 1
    assert find_screens(rom, min_tiles=10_000) == []


def test_find_screens_deduplicates_two_records_for_the_same_pair() -> None:
    """Two tables may share a screen; the reader returns it once, at its first site."""
    rom, meta = _rom([_image()])
    sheet, map_offset, site, _map_site = meta[0]
    struct.pack_into("<I", rom, 0x600, GBA_BASE + sheet)
    struct.pack_into("<I", rom, 0x604, GBA_BASE + map_offset)
    found = find_screens(rom)
    assert [(ref.sheet, ref.map, ref.pointer_site) for ref in found] == [
        (sheet, map_offset, site)]


def test_the_cli_lists_the_screens_it_finds(tmp_path, capsys) -> None:
    """`--scan` needs no job and prints the record it found as JSON."""
    rom, meta = _rom([_image()])
    path = tmp_path / "scan.gba"
    path.write_bytes(rom)
    assert main(["--rom", str(path), "--scan"]) == 0
    import json
    data = json.loads(capsys.readouterr().out)
    sheet, map_offset, site, _map_site = meta[0]
    assert data["count"] == 1
    assert data["screens"] == [{"sheet": f"0x{sheet:07X}", "map": f"0x{map_offset:07X}",
                                "pointer_site": f"0x{site:07X}"}]
