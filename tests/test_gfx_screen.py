"""Tests for the full-screen baked-text job (``glyphwerk.gfx.screen``).

Every fixture is synthetic: two 256x256 palette-index images, a two-colour
baked alphabet with a one-pixel drop shadow, a compressed tile block, a 32x32
tilemap and a 256-KB ROM of free ``FF`` space. No game data is involved.
"""
from __future__ import annotations

import json
import struct

import pytest

from glyphwerk.gfx.lz77 import compress_lz77
from glyphwerk.gfx.png import read_png
from glyphwerk.gfx.screen import (
    TILE_BYTES,
    Line,
    ScreenJob,
    _expect_pointer,
    _verify_pointers,
    advances,
    apply,
    compose_tiles,
    core_runs,
    decode_screen,
    harvest,
    load_jobs_from_dict,
    main,
    merge,
    preview_path,
    render_line,
    screen_png,
)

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


def test_a_decoded_screen_writes_as_a_png() -> None:
    """A preview keeps every palette index, so the art can be looked at."""
    rom, meta = _rom([_image()])
    pixels, _stored, _map_stored = decode_screen(rom, meta[0][0], meta[0][1])
    blob = screen_png(pixels)
    assert blob.startswith(b"\x89PNG\r\n\x1a\n")
    image = read_png(blob)
    assert (image.width, image.height) == (SIZE, SIZE)
    assert image.at(8, 8) == GREY          # first inked pixel of "AAF"
    assert image.at(0, 0) == BACKGROUND    # untouched corner keeps its index


def test_the_preview_refuses_a_short_screen() -> None:
    with pytest.raises(ValueError, match="expected 65536"):
        screen_png(b"\x01" * 16)


def test_the_preview_refuses_a_moved_pointer(tmp_path) -> None:
    """A build that moved the sheet must not be previewed under the old name."""
    rom, meta = _rom([_image()])
    sheet, map_offset, sheet_site, map_site = meta[0]
    struct.pack_into("<I", rom, sheet_site, 0x08000000 + map_offset)
    job = _job("warn", sheet, map_offset, _lines(), sheet_site=sheet_site,
               map_site=map_site)
    with pytest.raises(ValueError, match="pointer at"):
        _verify_pointers(bytes(rom), job)


def test_the_cli_writes_one_png_per_screen(tmp_path) -> None:
    rom, meta = _rom([_image()])
    sheet, map_offset, sheet_site, map_site = meta[0]
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"jobs": [{
        "name": "warn", "sheet": hex(sheet), "map": hex(map_offset),
        "sheet_pointers": [hex(sheet_site)], "map_pointers": [hex(map_site)],
        "background": BACKGROUND, "space": 6, "start": 8, "gap": 1,
        "box": [8, 232],
        "lines": [{"top": 8, "core": GREY, "edge": GREY_SHADOW,
                   "text": "AAF", "new_text": "AAF"}],
    }]}), encoding="utf-8")
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(bytes(rom))
    out = tmp_path / "png"
    assert main(["--rom", str(rom_path), "--job", str(jobs), "--png", str(out)]) == 0
    written = sorted(path.name for path in out.glob("*.png"))
    assert written == ["warn.png"]
    image = read_png((out / "warn.png").read_bytes())
    assert image.at(8, 8) == GREY


def test_the_preview_and_the_check_can_run_together(tmp_path) -> None:
    """Both flags in one call: preview first, then the measuring pass."""
    rom, meta = _rom([_image()])
    sheet, map_offset, sheet_site, map_site = meta[0]
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"jobs": [{
        "name": "warn", "sheet": hex(sheet), "map": hex(map_offset),
        "sheet_pointers": [hex(sheet_site)], "map_pointers": [hex(map_site)],
        "background": BACKGROUND, "space": 6, "start": 8, "gap": 1,
        "box": [8, 232],
        "lines": [{"top": 8, "core": GREY, "edge": GREY_SHADOW,
                   "text": "AAF", "new_text": "AAF"}],
    }]}), encoding="utf-8")
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(bytes(rom))
    out = tmp_path / "png"
    assert main(["--rom", str(rom_path), "--job", str(jobs), "--png", str(out),
                 "--check"]) == 0
    assert (out / "warn.png").is_file()


def test_a_job_name_cannot_leave_the_preview_folder(tmp_path) -> None:
    """A name from the job file is a file name, not a path."""
    assert preview_path(tmp_path, "warn") == tmp_path / "warn.png"
    for bad in ("", ".", "..", "../warn", "sub/warn", " warn",
                "warn\\evil", "war\0n"):
        with pytest.raises(ValueError, match="is not a file name"):
            preview_path(tmp_path, bad)


def test_two_jobs_with_the_same_name_are_refused(tmp_path) -> None:
    """Case counts: macOS and Windows would write the same file."""
    rom, meta = _rom([_image()])
    sheet, map_offset, sheet_site, map_site = meta[0]
    row = {"name": "warn", "sheet": hex(sheet), "map": hex(map_offset),
           "sheet_pointers": [hex(sheet_site)], "map_pointers": [hex(map_site)],
           "background": BACKGROUND, "space": 6, "start": 8, "gap": 1,
           "box": [8, 232],
           "lines": [{"top": 8, "core": GREY, "edge": GREY_SHADOW,
                      "text": "AAF", "new_text": "AAF"}]}
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps({"jobs": [row, dict(row, name="Warn")]}),
                    encoding="utf-8")
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(bytes(rom))
    with pytest.raises(ValueError, match="two job files"):
        main(["--rom", str(rom_path), "--job", str(jobs),
              "--png", str(tmp_path / "png")])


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
