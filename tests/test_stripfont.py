"""Tests for the baked strip-font harvester (``glyphwerk.gfx.stripfont``)."""
from __future__ import annotations

import json

import pytest

from glyphwerk.gfx.stripfont import (
    Glyph,
    Strip,
    StripFont,
    build_font,
    guess_background,
    render,
    render_ascii,
    scan_strips,
)

BACKGROUND = 0
GLYPHS = {
    "A": ["..###..", ".#...#.", "#######", "##...##", "##...##"],
    "E": ["#######", "##.....", "######.", "##.....", "#######"],
    "P": ["######.", "##...##", "######.", "##.....", "##....."],
    "R": ["######.", "##...##", "##.###.", "##..##.", "##...##"],
    "S": ["#######", "##.....", "#######", ".....##", "#######"],
    "T": ["#######", "..###..", "..###..", "..###..", "..###.."],
}
SHADES = (5, 4, 3, 2, 1)
TOP = 2
PITCH = 8
SPACE = 4
START = 4
WIDTH = 96
HEIGHT = 8


def make_strip(text: str, *, glyphs: dict[str, list[str]] | None = None,
               start: int = START) -> Strip:
    glyphs = glyphs or GLYPHS
    columns = [[BACKGROUND] * HEIGHT for _ in range(WIDTH)]
    x = start
    for char in text:
        if char == " ":
            x += SPACE
            continue
        for row, line in enumerate(glyphs[char]):
            for col, cell in enumerate(line):
                if cell == "#":
                    columns[x + col][TOP + row] = SHADES[row]
        x += PITCH
    return Strip(tuple(tuple(column) for column in columns), BACKGROUND)


def make_block(value: int = 0x3) -> bytes:
    """Twelve 4bpp tiles with distinct, background-free pixels."""
    block = bytearray(12 * 32)
    for tile in range(12):
        for i in range(32):
            block[tile * 32 + i] = ((tile + i) & 0x0F) or 0x1
    return bytes(block)


def test_infers_geometry_and_harvests_identical_glyphs() -> None:
    strip = make_strip("PRESS START")
    font = build_font(strip, "PRESS START")

    assert (font.top, font.height) == (TOP, 5)
    assert font.shades == SHADES
    assert font.space == SPACE
    assert font.start == START
    assert sorted(font.glyphs) == ["A", "E", "P", "R", "S", "T"]
    for char, rows in GLYPHS.items():
        assert font.glyphs[char].rows == tuple(rows), char
        assert font.glyphs[char].advance == PITCH, char


def test_repaint_is_byte_identical() -> None:
    strip = make_strip("PRESS START")
    font = build_font(strip, "PRESS START")
    patch = render(font, "PRESS START", width=WIDTH, height=HEIGHT)
    assert tuple(tuple(column) for column in patch) == strip.columns


def test_render_word_space_and_new_text() -> None:
    strip = make_strip("PRESS START")
    font = build_font(strip, "PRESS START").with_glyphs({
        "D": Glyph(("######.", "##...##", "##...##", "##...##", "######."), PITCH),
        "C": Glyph((".#####.", "##.....", "##.....", "##.....", ".#####."), PITCH),
        "K": Glyph(("##...##", "##..##.", "#####..", "##..##.", "##...##"), PITCH),
        "U": Glyph(("##...##", "##...##", "##...##", "##...##", ".#####."), PITCH),
        "Ü": Glyph((".#...#.", ".......", "##...##", "##...##", "##...##",
                    "##...##", ".#####."), PITCH),
    })
    patch = render(font, "DRÜCKE START", width=WIDTH, height=HEIGHT)
    # 6 + 5 letters with one 4 px word space on an 8 px pitch from x=4.
    assert font.measure("DRÜCKE START") == 11 * PITCH + SPACE
    assert max(x for x, column in enumerate(patch)
               if any(value != BACKGROUND for value in column)) == 94
    # The umlaut dots sit above the five-row box (absolute row 0) and take the
    # top shade. Ü is the third cell, so the dots land at x = 4 + 2*8 + 1/5.
    assert patch[START + 2 * PITCH + 1][0] == SHADES[0]
    assert patch[START + 2 * PITCH + 5][0] == SHADES[0]
    assert patch[START + 2 * PITCH + 1][1] == BACKGROUND


def test_missing_glyphs_are_reported_not_drawn() -> None:
    font = build_font(make_strip("PRESS START"), "PRESS START")
    assert font.missing("DRÜCKE") == ["D", "Ü", "C", "K"]
    with pytest.raises(KeyError, match="DÜCK"):
        render(font, "DRÜCKE")


def test_text_wider_than_the_strip_is_rejected() -> None:
    font = build_font(make_strip("PRESS START"), "PRESS START")
    with pytest.raises(ValueError, match="needs 176px"):
        render(font, "PRESS START PRESS START", width=WIDTH)


def test_proportional_and_mismatched_strips_are_rejected() -> None:
    touching = make_strip("PRESS", glyphs={k: ["########"] * 5 for k in GLYPHS}, start=0)
    # 8 px cells at an 8 px pitch merge into one run; the strip cannot be split
    # into glyphs, so measurement refuses instead of guessing a cell edge.
    with pytest.raises(ValueError, match="1 glyph runs"):
        build_font(touching, "PRESS")
    with pytest.raises(ValueError, match="glyph runs"):
        build_font(make_strip("PRESS START"), "PRESS")
    # Explicit positions bypass run detection; the count still has to match.
    with pytest.raises(ValueError, match="3 positions for 5 letters"):
        build_font(make_strip("PRESS START"), "PRESS", positions=[4, 12, 20])


def test_tile_round_trip() -> None:
    block = make_block()
    strip = Strip.from_tiles(block, list(range(12)), cols=12, background=BACKGROUND)
    assert strip.width == WIDTH and strip.height == HEIGHT
    assert strip.to_tiles(list(range(12)), cols=12) == block


def test_two_tile_rows_are_supported() -> None:
    block = make_block()
    # A 96x16 strip: tiles 0..11 on top, 12..23 on the bottom.
    two_rows = (block + bytes(12 * 32))
    strip = Strip.from_tiles(two_rows, list(range(24)), cols=12, background=BACKGROUND)
    assert strip.height == 16
    assert strip.to_tiles(list(range(24)), cols=12) == two_rows


def test_render_ascii_marks_background_and_ink() -> None:
    strip = make_strip("PRESS START")
    font = build_font(strip, "PRESS START")
    patch = render(font, "PRESS START", width=WIDTH, height=HEIGHT)
    view = render_ascii(patch, BACKGROUND, font.shades)
    assert view.splitlines()[TOP][START] == "#"
    assert view.splitlines()[TOP][START - 1] == "."


def test_font_geometry_guards() -> None:
    font = StripFont({"A": Glyph(("#",), 8)}, top=2, height=1, shades=(5,),
                     background=0, space=4, start=0)
    assert font.shade_at(0) == 5  # above the box clamps to the top shade
    assert font.shade_at(99) == 5
    with pytest.raises(ValueError, match="shades"):
        StripFont({"A": Glyph(("#",), 8)}, top=0, height=2, shades=(5,),
                  background=0, space=4, start=0)
    with pytest.raises(ValueError, match="narrower"):
        Glyph(("#######",), 6)


def test_proportional_strip_keeps_per_glyph_advances() -> None:
    """A wide T advances 10 px, a narrow A 8: inference must keep both."""
    columns = [[BACKGROUND] * HEIGHT for _ in range(WIDTH)]
    for char, start in (("T", 0), ("A", 10), ("E", 18)):
        for row, line in enumerate(GLYPHS[char]):
            for col, cell in enumerate(line):
                if cell == "#":
                    columns[start + col][TOP + row] = SHADES[row]
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)
    font = build_font(strip, "TAE")
    assert font.glyphs["T"].advance == 10
    assert font.glyphs["A"].advance == 8
    assert font.glyphs["T"].rows[0] == GLYPHS["T"][0]
    patch = render(font, "TAE", width=WIDTH, height=HEIGHT)
    assert tuple(tuple(column) for column in patch) == strip.columns


def test_explicit_positions_handle_a_gap_in_the_middle() -> None:
    """A decorative gap makes the runs unusable; positions still harvest."""
    columns = [[BACKGROUND] * HEIGHT for _ in range(WIDTH)]
    for char, start in (("P", 4), ("R", 12), ("S", 44)):
        for row, line in enumerate(GLYPHS[char]):
            for col, cell in enumerate(line):
                if cell == "#":
                    columns[start + col][TOP + row] = SHADES[row]
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)
    font = build_font(strip, "PRS", positions=[4, 12, 44])
    assert font.start == 4
    # The decorative gap becomes part of R's advance, so a plain re-render
    # reproduces it without inventing a word space.
    assert [font.glyphs[c].advance for c in "PRS"][:2] == [8, 32]
    patch = render(font, "PRS", width=WIDTH, height=HEIGHT)
    assert tuple(tuple(column) for column in patch) == strip.columns


class _FakeImage:
    """Minimal stand-in for ``glyphwerk.gfx.png.IndexedImage``."""

    def __init__(self, width, height, pixels):
        self.width, self.height = width, height
        self.pixels = pixels

    def at(self, x, y):
        return self.pixels[y * self.width + x]


def test_strip_from_image_round_trips() -> None:
    strip = make_strip("PRESS")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    image = _FakeImage(WIDTH, HEIGHT, pixels)
    cut = Strip.from_image(image, 0, 0, WIDTH, HEIGHT, background=BACKGROUND)
    assert cut.columns == strip.columns
    with pytest.raises(ValueError, match="multiple of 8"):
        Strip.from_image(image, 0, 0, WIDTH - 1, HEIGHT, background=BACKGROUND)
    with pytest.raises(ValueError, match="leaves"):
        Strip.from_image(image, 8, 0, WIDTH, HEIGHT, background=BACKGROUND)


def test_stripfont_cli_repaints_a_sheet(tmp_path) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, read_png, write_png

    strip = make_strip("PRESS START")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    sheet = IndexedImage(WIDTH, HEIGHT, pixels, palette)
    source = tmp_path / "sheet.png"
    source.write_bytes(write_png(sheet))
    out = tmp_path / "out.png"
    box = f"0,0,{WIDTH},{HEIGHT}"

    assert main(["gfx", "stripfont", "--png", str(source), "--text", "PRESS START",
                 "--box", box, "--out", str(out)]) == 0
    assert read_png(out.read_bytes()).pixels == pixels

    assert main(["gfx", "stripfont", "--png", str(source), "--text", "PRESS START",
                 "--new-text", "START", "--box", box, "--out", str(out)]) == 0
    assert read_png(out.read_bytes()).pixels != pixels

    assert main(["gfx", "stripfont", "--png", str(source), "--text", "PRESS START",
                 "--new-text", "PRESS STARTÖ", "--box", box, "--out", str(out)]) == 2


def _write_sheet(path, text: str):
    from glyphwerk.gfx.png import IndexedImage, write_png

    strip = make_strip(text)
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    path.write_bytes(write_png(IndexedImage(WIDTH, HEIGHT, pixels, palette)))
    return strip


def test_labelbatch_repaints_every_job_and_writes_a_report(tmp_path) -> None:
    from glyphwerk.gfx import labelbatch
    from glyphwerk.gfx.png import read_png

    _write_sheet(tmp_path / "a.png", "PRESS START")
    _write_sheet(tmp_path / "b.png", "PRESS START")
    _write_sheet(tmp_path / "plain.png", "PRESS")
    manifest = tmp_path / "labels.json"
    manifest.write_text(json.dumps({"jobs": [
        {"png": "a.png", "text": "PRESS START", "new_text": "START", "box": f"0,0,{WIDTH},{HEIGHT}"},
        {"png": "b.png", "text": "PRESS START", "new_text": "PRESS", "box": f"0,0,{WIDTH},{HEIGHT}",
         "out": "sub/b_de.png"},
    ]}), encoding="utf-8")

    jobs = labelbatch.load_manifest(manifest)
    assert [job.out.name for job in jobs] == ["a_de.png", "b_de.png"]
    results = labelbatch.run(jobs)
    data = labelbatch.report(results)
    assert data["ok"] and data["jobs"] == 2
    assert all(row["fits"] for row in data["labels"])
    assert read_png((tmp_path / "a_de.png").read_bytes()).pixels != read_png(
        (tmp_path / "a.png").read_bytes()).pixels
    assert read_png((tmp_path / "sub/b_de.png").read_bytes()).pixels == read_png(
        (tmp_path / "plain.png").read_bytes()).pixels


def test_labelbatch_rejects_the_whole_batch_before_writing(tmp_path) -> None:
    from glyphwerk.gfx import labelbatch

    _write_sheet(tmp_path / "a.png", "PRESS START")
    _write_sheet(tmp_path / "b.png", "PRESS START")
    jobs = [
        labelbatch.LabelJob(tmp_path / "a.png", (0, 0, WIDTH, HEIGHT), "PRESS START", "START",
                            tmp_path / "a_de.png"),
        labelbatch.LabelJob(tmp_path / "b.png", (0, 0, WIDTH, HEIGHT), "PRESS START", "PRESSÖ",
                            tmp_path / "b_de.png"),
    ]
    with pytest.raises(ValueError, match="no glyph for 'Ö'"):
        labelbatch.run(jobs)
    assert not (tmp_path / "a_de.png").exists()
    assert not (tmp_path / "b_de.png").exists()


def test_scan_strips_finds_tile_aligned_text_bands() -> None:
    width, height = 64, 40
    pixels = bytearray(width * height)
    for y in range(3, 8):
        for x in range(2, 7):
            pixels[y * width + x] = 1
        for x in range(10, 15):
            pixels[y * width + x] = 1
    pixels[30 * width + 20] = 1  # one-pixel speck, below min_height
    image = _FakeImage(width, height, bytes(pixels))

    candidates = scan_strips(image, min_height=5)
    assert len(candidates) == 1
    candidate = candidates[0]
    assert (candidate.x, candidate.y, candidate.width, candidate.height) == (0, 0, 16, 8)
    assert candidate.runs == 2
    assert candidate.box == "0,0,16,8"
    assert candidate.ink_pixels == 50
    assert candidate.fill == 50 / 128


def test_scan_strips_keeps_an_umlaut_dot_with_its_band() -> None:
    width, height = 32, 16
    pixels = bytearray(width * height)
    pixels[7 * width + 4] = 1  # dot in the tile row above the base
    for y in range(9, 14):
        for x in range(2, 7):
            pixels[y * width + x] = 1
    image = _FakeImage(width, height, bytes(pixels))

    candidates = scan_strips(image, min_height=5, row_gap=1)
    assert len(candidates) == 1
    assert candidates[0].box == "0,0,8,16"
    assert candidates[0].ink_pixels == 26
    without_dot = scan_strips(image, min_height=5, row_gap=0)
    assert len(without_dot) == 1
    assert without_dot[0].box == "0,8,8,8"
    assert without_dot[0].ink_pixels == 25


def test_guess_background_uses_the_most_common_index() -> None:
    image = _FakeImage(4, 2, bytes([5, 5, 1, 5, 5, 5, 1, 5]))
    assert guess_background(image) == 5
    with pytest.raises(ValueError, match="empty image"):
        guess_background(_FakeImage(0, 0, b""))


def test_scan_strips_filters_solid_bands_and_validates_options() -> None:
    width, height = 32, 8
    image = _FakeImage(width, height, bytes([1]) * (width * height))
    assert scan_strips(image)[0].runs == 1
    assert scan_strips(image, min_runs=2) == []
    with pytest.raises(ValueError, match="min_height"):
        scan_strips(image, min_height=0)
    with pytest.raises(ValueError, match="below min_height"):
        scan_strips(image, min_height=5, max_height=4)
    with pytest.raises(ValueError, match="min_runs"):
        scan_strips(image, min_runs=0)
    with pytest.raises(ValueError, match="row_gap"):
        scan_strips(image, row_gap=-1)


def test_stripfont_scan_cli_writes_candidates(tmp_path) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    width, height = 64, 40
    pixels = bytearray(width * height)
    for y in range(3, 8):
        for x in range(2, 7):
            pixels[y * width + x] = 1
        for x in range(10, 15):
            pixels[y * width + x] = 1
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "sheet.png"
    source.write_bytes(write_png(IndexedImage(width, height, bytes(pixels), palette)))
    report = tmp_path / "scan.json"

    assert main(["gfx", "stripfont-scan", "--png", str(source), "--min-height", "5",
                 "--report", str(report)]) == 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["ok"] is True
    assert data["size"] == [width, height]
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["box"] == "0,0,16,8"
    assert data["candidates"][0]["runs"] == 2


def test_stripfont_scan_cli_auto_background(tmp_path) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    width, height = 64, 24
    pixels = bytearray([5] * (width * height))
    for y in range(3, 8):
        for x in range(2, 7):
            pixels[y * width + x] = 1
        for x in range(10, 15):
            pixels[y * width + x] = 1
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "sheet.png"
    source.write_bytes(write_png(IndexedImage(width, height, bytes(pixels), palette)))
    report = tmp_path / "scan.json"

    assert main(["gfx", "stripfont-scan", "--png", str(source), "--auto-background",
                 "--report", str(report)]) == 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["background"] == 5
    assert data["candidates"][0]["box"] == "0,0,16,8"
    assert data["candidates"][0]["runs"] == 2


def test_stripfont_batch_cli_writes_pngs_and_report(tmp_path) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import read_png

    _write_sheet(tmp_path / "a.png", "PRESS START")
    manifest = tmp_path / "labels.json"
    manifest.write_text(json.dumps({"jobs": [
        {"png": "a.png", "text": "PRESS START", "new_text": "START",
         "box": f"0,0,{WIDTH},{HEIGHT}", "out": "out.png"},
    ]}), encoding="utf-8")
    report = tmp_path / "report.json"

    assert main(["gfx", "stripfont-batch", "--manifest", str(manifest),
                 "--report", str(report)]) == 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["ok"] and data["jobs"] == 1 and data["dry_run"] is False
    assert data["labels"][0]["advance_px"] > 0
    assert (tmp_path / "out.png").exists()

    before = read_png((tmp_path / "out.png").read_bytes()).pixels
    assert main(["gfx", "stripfont-batch", "--manifest", str(manifest),
                 "--report", str(report), "--dry-run"]) == 0
    assert json.loads(report.read_text(encoding="utf-8"))["dry_run"] is True
    assert read_png((tmp_path / "out.png").read_bytes()).pixels == before


def _tight_strip(text: str, advances: dict[str, int], *, start: int = 4) -> Strip:
    """A monospaced strip whose letters have no background column between them."""
    art = {
        "A": ["####", "##.#", "#..#", "####"],
        "B": ["###.", "#.#.", "###.", "###."],
        "C": [".###", "#...", "#...", ".###"],
    }
    columns = [[BACKGROUND] * 8 for _ in range(64)]
    x = start
    for char in text:
        for row, line in enumerate(art[char]):
            for col, cell in enumerate(line):
                if cell == "#":
                    columns[x + col][TOP + 1 + row] = SHADES[row]
        x += advances[char]
    return Strip(tuple(tuple(column) for column in columns), BACKGROUND)


def test_fit_pitch_recovers_a_touching_monospaced_line() -> None:
    strip = _tight_strip("ABCA", {c: 4 for c in "ABC"})
    with pytest.raises(ValueError, match="glyph runs"):
        build_font(strip, "ABCA")

    from glyphwerk.gfx.stripfont import fit_pitch

    font = fit_pitch(strip, "ABCA")
    assert font.start == 4 and font.space >= 1
    assert set(font.glyphs) == {"A", "B", "C"}
    patch = render(font, "ABCA", width=strip.width, height=strip.height)
    assert patch == strip.columns


def test_fit_pitch_refuses_a_proportional_line() -> None:
    from glyphwerk.gfx.stripfont import fit_pitch

    strip = _tight_strip("ABCA", {"A": 4, "B": 6, "C": 5})
    with pytest.raises(ValueError, match="no monospaced pitch"):
        fit_pitch(strip, "ABCA")


def test_fit_pitch_needs_a_known_text_that_matches() -> None:
    from glyphwerk.gfx.stripfont import fit_pitch

    strip = _tight_strip("ABCA", {c: 4 for c in "ABC"})
    with pytest.raises(ValueError, match="no monospaced pitch"):
        fit_pitch(strip, "ABCAB")


def _proportional_strip(text: str, *, advances: dict[str, int] | None = None,
                        override: dict[int, int] | None = None,
                        space: int = 3, start: int = 4) -> Strip:
    """A strip rendered from a known proportional font, for the fitter to recover."""
    art = {
        "a": (".#", "##"),
        "b": ("#.", "##"),
        "c": ("##", "#."),
        ",": (".#", ".."),
    }
    adv = advances or {"a": 3, "b": 3, "c": 3, ",": 2}
    glyphs = {char: Glyph(rows, adv[char]) for char, rows in art.items()}
    font = StripFont(glyphs, 2, 3, (SHADES[0], SHADES[1], SHADES[2]),
                     BACKGROUND, space, start)
    if not override:
        return Strip(render(font, text, width=64, height=8), BACKGROUND)

    columns = [[BACKGROUND] * 8 for _ in range(64)]
    x = start
    index = 0
    for char in text:
        if char == " ":
            x += space
            continue
        glyph = glyphs[char]
        y0 = font.top + font.height - len(glyph.rows)
        for gy, row in enumerate(glyph.rows):
            for gx, cell in enumerate(row):
                if cell == "#":
                    columns[x + gx][y0 + gy] = SHADES[gy]
        x += override.get(index, glyph.advance)
        index += 1
    return Strip(tuple(tuple(column) for column in columns), BACKGROUND)


def test_fit_proportional_recovers_a_spaced_line() -> None:
    from glyphwerk.gfx.stripfont import fit_proportional

    strip = _proportional_strip("ab, ba")
    font = fit_proportional(strip, "ab, ba", insets={",": 1})
    assert font.start == 4 and font.space == 3
    assert font.glyphs["a"].advance == 3
    assert font.glyphs[","].advance == 2
    assert render(font, "ab, ba", width=strip.width, height=strip.height) == strip.columns
    with pytest.raises(ValueError, match="differs between occurrences|advances"):
        build_font(strip, "ab, ba")


def test_fit_proportional_refuses_kerning() -> None:
    from glyphwerk.gfx.stripfont import fit_proportional

    # The first 'a' advances one pixel more than the second: kerning.
    strip = _proportional_strip("ab, ab", override={0: 4})
    with pytest.raises(ValueError, match="kerning"):
        fit_proportional(strip, "ab, ab", insets={",": 1})


def test_fit_proportional_needs_the_advance_of_the_last_letter() -> None:
    from glyphwerk.gfx.stripfont import fit_proportional

    strip = _proportional_strip("ab, ac")
    with pytest.raises(ValueError, match="final 'c'"):
        fit_proportional(strip, "ab, ac", insets={",": 1})
