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


def test_inspect_measures_a_line_without_the_text() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    metrics = inspect_strip(make_strip("PRESS START"))
    assert metrics.start == START
    assert metrics.runs == 10
    assert metrics.letter_gap == 1
    # "PRESS START" has one word space; the gap is the space plus the letter gap.
    assert metrics.word_gaps == (SPACE + 1,)
    assert metrics.pitch == PITCH
    assert (metrics.top, metrics.glyph_height) == (TOP, 5)
    assert metrics.shades == SHADES
    assert metrics.ink_pixels == sum(
        1 for column in make_strip("PRESS START").columns for value in column if value)


def test_inspect_refuses_a_band_outside_the_strip() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    with pytest.raises(ValueError, match="row band"):
        inspect_strip(make_strip("PRESS START"), rows=(0, 9))


def test_inspect_does_not_invent_a_pitch_for_a_single_run() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    metrics = inspect_strip(make_strip("A"))
    assert metrics.runs == 1
    assert metrics.letter_gap is None and metrics.pitch is None
    assert metrics.word_gaps == ()


def test_fit_picks_the_model_that_reproduces_the_pixels() -> None:
    from glyphwerk.gfx.stripfont import fit

    spaced = make_strip("PRESS START")
    result = fit(spaced, "PRESS START")
    assert result.model == "runs" and result.space == SPACE
    assert render(result.font, "PRESS START", width=WIDTH, height=HEIGHT) == spaced.columns

    touching = _tight_strip("ABCA", {c: 4 for c in "ABC"})
    result = fit(touching, "ABCA")
    assert result.model == "pitch"
    assert render(result.font, "ABCA", width=touching.width, height=touching.height) == \
        touching.columns


def test_fit_searches_the_word_space_and_a_single_inset() -> None:
    from glyphwerk.gfx.stripfont import fit

    strip = _proportional_strip("ab, ba")
    result = fit(strip, "ab, ba", spaces=(3,))
    assert result.model == "proportional"
    assert result.params == {"model": "proportional", "space": 3, "insets": {",": 1}}
    assert result.font.glyphs["a"].advance == 3
    assert result.font.glyphs[","].advance == 2
    assert render(result.font, "ab, ba", width=strip.width, height=strip.height) == strip.columns


def test_fit_honours_a_space_hint_and_keeps_the_attempts() -> None:
    from glyphwerk.gfx.stripfont import fit

    strip = _proportional_strip("ab, ba", space=4)
    result = fit(strip, "ab, ba", spaces=(4,))
    assert result.space == 4
    assert result.insets == ((",", 1),)
    # The failed models are kept so a caller can see why they lost.
    assert {label.split(" ")[0] for label, _error in result.attempts} == {"runs", "proportional"}


def test_fit_names_every_model_that_refused() -> None:
    from glyphwerk.gfx.stripfont import fit

    with pytest.raises(ValueError,
                       match=r"Objections: runs: .*; proportional space=\d+: .*; pitch: "):
        fit(make_strip("PRESS START"), "PRESS SRART")


def test_stripfont_metrics_cli_reports_the_measured_layout(tmp_path, capsys) -> None:
    from glyphwerk.cli import main

    source = tmp_path / "sheet.png"
    _write_sheet(source, "PRESS START")
    box = f"0,0,{WIDTH},{HEIGHT}"

    assert main(["gfx", "stripfont-metrics", "--png", str(source), "--box", box]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["start"] == START and data["pitch"] == PITCH
    assert data["runs"] == 10 and data["word_space"] == SPACE
    assert data["shades"] == list(SHADES)


def test_stripfont_fit_cli_names_the_model(tmp_path, capsys) -> None:
    from glyphwerk.cli import main

    source = tmp_path / "sheet.png"
    _write_sheet(source, "PRESS START")
    box = f"0,0,{WIDTH},{HEIGHT}"

    assert main(["gfx", "stripfont-fit", "--png", str(source), "--box", box,
                 "--text", "PRESS START"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True and data["model"] == "runs"
    assert data["space"] == SPACE and data["insets"] == {}
    assert data["advance_px"] == 10 * PITCH + SPACE


def make_fielded_strip(text: str, *, field: int = 1, ink: int = 15,
                       start: int = 5, pitch: int = 9, space: int = 3) -> Strip:
    """A strip like a copyright ribbon: a painted field with white glyphs."""
    columns = [[field] * HEIGHT for _ in range(WIDTH)]
    x = start
    for char in text:
        if char == " ":
            x += space
            continue
        for row, line in enumerate(GLYPHS[char]):
            for col, cell in enumerate(line):
                if cell == "#":
                    columns[x + col][TOP + row] = ink
        x += pitch
    return Strip(tuple(tuple(column) for column in columns), BACKGROUND)


def test_inspect_refuses_a_painted_field_without_ink() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    # Every column of the field is painted, so "not background" cannot tell the
    # field from the letters: the shade census ties instead of guessing.
    with pytest.raises(ValueError, match="cannot infer shade"):
        inspect_strip(make_fielded_strip("PRESS START"))


def test_inspect_reads_runs_through_a_painted_field_with_ink() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    metrics = inspect_strip(make_fielded_strip("PRESS START"), ink=15)
    assert metrics.runs == 10
    assert metrics.start == 5
    assert metrics.letter_gap == 2
    assert metrics.word_gaps == (2 + 3,)
    assert metrics.pitch == 9
    assert metrics.shades == (15, 15, 15, 15, 15)
    assert metrics.ink_pixels == sum(
        1 for column in make_fielded_strip("PRESS START").columns
        for value in column if value == 15)


def test_inspect_accepts_several_ink_shades() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    strip = make_strip("PRESS START")
    assert inspect_strip(strip, ink=SHADES).runs == 10
    assert inspect_strip(strip, ink={SHADES[0]}).runs == 10


def test_inspect_refuses_ink_that_is_not_4bpp_or_is_the_background() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    strip = make_strip("PRESS START")
    with pytest.raises(ValueError, match="not 4bpp"):
        inspect_strip(strip, ink=16)
    with pytest.raises(ValueError, match="at least one palette index"):
        inspect_strip(strip, ink=[])
    with pytest.raises(ValueError, match="must not contain the background"):
        inspect_strip(strip, ink=[BACKGROUND, 5])


def test_stripfont_metrics_cli_passes_the_ink_indices(tmp_path, capsys) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    strip = make_fielded_strip("PRESS START")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "field.png"
    source.write_bytes(write_png(IndexedImage(WIDTH, HEIGHT, pixels, palette)))
    box = f"0,0,{WIDTH},{HEIGHT}"

    assert main(["gfx", "stripfont-metrics", "--png", str(source), "--box", box,
                 "--background", "0"]) == 2
    assert "cannot infer shade" in capsys.readouterr().err

    assert main(["gfx", "stripfont-metrics", "--png", str(source), "--box", box,
                 "--background", "0", "--ink", "15"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["runs"] == 10 and data["start"] == 5
    assert data["letter_gap"] == 2 and data["word_space"] == 3


def test_build_font_separates_a_painted_field_with_blank() -> None:
    from glyphwerk.gfx.stripfont import reproduces

    strip = make_fielded_strip("PRESS START")
    font = build_font(strip, "PRESS START", ink=15, blank=1)

    wide = Strip(strip.columns + ((1,) * HEIGHT,) * 8, BACKGROUND)
    assert (font.start, font.space) == (5, 3)
    assert font.background == BACKGROUND and font.blank == 1
    assert font.fill == 1
    # The last letter has no trailing advance in the strip; the padded copy
    # gives render() the room that the bake did not need.
    assert reproduces(wide, font, "PRESS START", (0, HEIGHT))
    assert all("1" not in row for glyph in font.glyphs.values() for row in glyph.rows)


def test_blank_alone_is_enough_to_cut_runs_through_a_field() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    # The field is the only other colour, so naming it is as good as naming
    # the ink; naming neither leaves the shade census without an answer.
    with pytest.raises(ValueError, match="cannot infer shade"):
        inspect_strip(make_fielded_strip("PRESS START"))
    metrics = inspect_strip(make_fielded_strip("PRESS START"), blank=1)
    assert metrics.runs == 10 and metrics.start == 5
    assert metrics.shades == (15, 15, 15, 15, 15)
    assert metrics.ink_pixels == sum(
        1 for column in make_fielded_strip("PRESS START").columns
        for value in column if value == 15)


def test_a_default_font_fills_with_its_background() -> None:
    font = build_font(make_strip("PRESS START"), "PRESS START")
    assert font.blank is None and font.fill == BACKGROUND


def test_fit_threads_the_field_through_every_model() -> None:
    from glyphwerk.gfx.stripfont import fit

    result = fit(make_fielded_strip("PRESS START"), "PRESS START", ink=15, blank=1)
    assert result.model == "runs"
    assert result.font.fill == 1
    assert result.font.start == 5 and result.font.space == 3


def test_blank_must_be_a_field_not_the_background_or_the_ink() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    strip = make_fielded_strip("PRESS START")
    with pytest.raises(ValueError, match="is the background index"):
        inspect_strip(strip, blank=BACKGROUND)
    with pytest.raises(ValueError, match="must not be one of the ink indices"):
        inspect_strip(strip, ink=15, blank=15)
    with pytest.raises(ValueError, match="not 4bpp"):
        inspect_strip(strip, blank=16)


def test_stripfont_metrics_cli_accepts_a_blank_field(tmp_path, capsys) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    strip = make_fielded_strip("PRESS START")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "field.png"
    source.write_bytes(write_png(IndexedImage(WIDTH, HEIGHT, pixels, palette)))

    assert main(["gfx", "stripfont-metrics", "--png", str(source),
                 "--box", f"0,0,{WIDTH},{HEIGHT}", "--background", "0",
                 "--blank", "1"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["runs"] == 10 and data["start"] == 5
    assert data["shades"] == [15] * data["glyph_height"]


def test_stripfont_fit_cli_reports_the_field_fill(tmp_path, capsys) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    strip = make_fielded_strip("PRESS START")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "field.png"
    source.write_bytes(write_png(IndexedImage(WIDTH, HEIGHT, pixels, palette)))

    assert main(["gfx", "stripfont-fit", "--png", str(source),
                 "--box", f"0,0,{WIDTH},{HEIGHT}", "--background", "0",
                 "--text", "PRESS START", "--ink", "15", "--blank", "1"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["model"] == "runs" and data["fill"] == 1
    assert data["glyphs"] == len(set("PRESSSTART"))


def test_normalise_folds_a_dimmed_shade_into_the_row_shade() -> None:
    from glyphwerk.gfx.stripfont import reproduces

    strip = make_strip("PRESS START")
    columns = [list(column) for column in strip.columns]
    # S occurs three times, so one dim pixel must be folded or the three
    # harvests disagree: the first S starts at START + 3 * PITCH.
    columns[START + 3 * PITCH + 1][TOP] = 13
    dimmed = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    with pytest.raises(ValueError, match="differs between occurrences"):
        build_font(dimmed, "PRESS START")

    font = build_font(dimmed, "PRESS START", normalise={13: SHADES[0]})
    assert font.shades == SHADES
    assert font.glyphs["S"].rows[0] == "#######"
    assert reproduces(dimmed, font, "PRESS START", (0, HEIGHT), {13: SHADES[0]})
    with pytest.raises(ValueError, match="is not 4bpp"):
        build_font(dimmed, "PRESS START", normalise={13: 16})


def test_probe_reads_the_field_and_the_ink_from_the_pixels() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    strip = make_fielded_strip("PRESS START")
    found = probe_strip(strip)

    assert (found.background, found.blank, found.ink) == (BACKGROUND, 1, (15,))
    assert found.columns == WIDTH and found.field_columns == WIDTH
    assert found.ink_pixels == sum(
        1 for column in strip.columns for value in column if value == 15)
    assert found.rejected == ()


def test_probe_leaves_a_transparent_strip_without_a_field() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    found = probe_strip(make_strip("PRESS START"))

    assert found.blank is None and found.field_columns == 0
    # Every row shade draws; none of them spans the full height, so none can be
    # mistaken for a field and nothing has to be rejected.
    assert found.ink == tuple(sorted(SHADES))
    assert found.rejected == ()


def test_probe_names_the_full_height_index_it_did_not_take_for_a_field() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    columns = [list(column) for column in make_fielded_strip("PRESS START").columns]
    # A shadow column like the copyright ribbon's index 9: it runs from the top
    # row to the bottom row, but only in every eighth column.
    for x in range(0, WIDTH, 16):
        for y in range(HEIGHT):
            columns[x][y] = 9
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    found = probe_strip(strip)

    assert found.blank == 1 and found.ink == (9, 15)
    assert found.rejected == ((9, f"every row but only {WIDTH // 16} of {WIDTH} columns"),)


def test_probe_refuses_two_full_height_bands() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    columns = [[1 if x % 2 == 0 else 2 for _ in range(HEIGHT)] for x in range(WIDTH)]
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    # At the default coverage neither band qualifies, so the honest answer is
    # "no field" instead of picking the more frequent half at random.
    found = probe_strip(strip)
    assert found.blank is None and found.ink == (1, 2)
    # Lowering the bar makes both qualify; then the tool refuses to choose.
    with pytest.raises(ValueError, match="cannot tell the field from another full-height band"):
        probe_strip(strip, field_coverage=0.5)


def test_probe_folds_aliases_before_counting_coverage() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    columns = [list(column) for column in make_fielded_strip("PRESS START").columns]
    columns[20][TOP] = 13
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    assert probe_strip(strip).ink == (13, 15)
    assert probe_strip(strip, normalise={13: 15}).ink == (15,)


def test_probe_validates_its_coverage_decision() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    strip = make_fielded_strip("PRESS START")
    for bad in (0, -0.5, 1.5):
        with pytest.raises(ValueError, match="field_coverage must be inside"):
            probe_strip(strip, field_coverage=bad)
    with pytest.raises(ValueError, match="row band 4:2"):
        probe_strip(strip, rows=(4, 2))


def test_inspect_measures_a_field_without_palette_hints() -> None:
    from glyphwerk.gfx.stripfont import inspect_strip

    metrics = inspect_strip(make_fielded_strip("PRESS START"), probe=True)

    assert metrics.runs == 10 and metrics.start == 5
    assert metrics.shades == (15, 15, 15, 15, 15)
    with pytest.raises(ValueError, match="pass neither"):
        inspect_strip(make_fielded_strip("PRESS START"), probe=True, ink=15)


def test_fit_needs_only_a_strip_and_a_text_with_a_field() -> None:
    from glyphwerk.gfx.stripfont import fit

    result = fit(make_fielded_strip("PRESS START"), "PRESS START", probe=True)

    assert result.model == "runs" and result.font.fill == 1
    assert (result.font.start, result.font.space) == (5, 3)
    assert result.inferred is not None and result.inferred.blank == 1
    assert result.inferred.ink == (15,)


def test_stripfont_probe_cli_needs_no_palette_arguments(tmp_path, capsys) -> None:
    from glyphwerk.cli import main
    from glyphwerk.gfx.png import IndexedImage, write_png

    strip = make_fielded_strip("PRESS START")
    pixels = bytes(strip.pixel(x, y) for y in range(HEIGHT) for x in range(WIDTH))
    palette = tuple((i * 17, i * 17, i * 17) for i in range(16))
    source = tmp_path / "probe.png"
    source.write_bytes(write_png(IndexedImage(WIDTH, HEIGHT, pixels, palette)))

    assert main(["gfx", "stripfont-probe", "--png", str(source),
                 "--box", f"0,0,{WIDTH},{HEIGHT}", "--background", "0"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["blank"], data["ink"]) == (1, [15])
    assert data["field_columns"] == WIDTH and data["runs"] == 10
    # 7-px art on a 9-px pitch leaves a 2-px letter gap; the word space is the
    # 3 px the bake adds on top of it.
    assert (data["start"], data["letter_gap"], data["word_space"]) == (5, 2, 3)

    assert main(["gfx", "stripfont-fit", "--png", str(source),
                 "--box", f"0,0,{WIDTH},{HEIGHT}", "--background", "0",
                 "--text", "PRESS START", "--probe"]) == 0
    fitted = json.loads(capsys.readouterr().out)
    assert fitted["model"] == "runs" and fitted["inferred"]["blank"] == 1


def test_probe_reads_the_field_inside_a_row_band() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    # A painted band in the upper six rows with two ink pixels in it. "Every
    # row" has to mean every row *of the band*: the same strip has no field
    # once the two background rows below it count too.
    columns = [[1] * 6 + [BACKGROUND] * 2 for _ in range(WIDTH)]
    columns[4][3] = columns[5][4] = 15
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    found = probe_strip(strip, rows=(0, 6))
    assert (found.blank, found.field_columns, found.ink) == (1, WIDTH, (15,))

    whole = probe_strip(strip)
    assert whole.blank is None and 1 in whole.ink and whole.rejected == ()


def test_probe_folds_field_aliases_before_counting_coverage() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    columns = [list(column) for column in make_fielded_strip("PRESS START").columns]
    for x in range(WIDTH // 2, WIDTH):
        for y in range(HEIGHT):
            if columns[x][y] == 1:
                columns[x][y] = 2
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    # Two halves of one field: neither reaches the bar alone, the alias does.
    assert probe_strip(strip).blank is None
    assert probe_strip(strip).ink == (1, 2, 15)
    found = probe_strip(strip, normalise={2: 1})
    assert (found.blank, found.field_columns, found.ink) == (1, WIDTH, (15,))


def test_probe_does_not_call_a_partial_height_band_a_field() -> None:
    from glyphwerk.gfx.stripfont import probe_strip

    columns = [list(column) for column in make_fielded_strip("PRESS START").columns]
    for column in columns:
        for y in (HEIGHT - 2, HEIGHT - 1):
            if column[y] == 1:
                column[y] = BACKGROUND
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    found = probe_strip(strip)

    # It spans the whole width but not the whole height, so it is painted
    # content, not a field - and there is no honest "rejected" entry either.
    assert found.blank is None and 1 in found.ink and found.rejected == ()


def test_field_coverage_reaches_the_probe_from_inspect_and_fit() -> None:
    from glyphwerk.gfx.stripfont import fit, inspect_strip

    columns = [list(column) for column in make_fielded_strip("PRESS START").columns]
    for x in range(66, WIDTH):  # the field stops at 69 % of the columns
        for y in range(HEIGHT):
            if columns[x][y] == 1:
                columns[x][y] = BACKGROUND
    strip = Strip(tuple(tuple(column) for column in columns), BACKGROUND)

    # At the default the field reads as ink and the letters merge into four
    # blocks; the relaxed bar is the only way to get the ten runs back.
    assert inspect_strip(strip, probe=True).runs == 4
    relaxed = inspect_strip(strip, probe=True, field_coverage=0.65)
    assert (relaxed.runs, relaxed.start) == (10, 5)
    with pytest.raises(ValueError):
        fit(strip, "PRESS START", probe=True)
