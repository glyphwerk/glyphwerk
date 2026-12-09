"""Retype one 8-pixel-high proportional ribbon, as data.

The copyright ribbon in the German Radical Red build (``0x0EAE548``) is not a
string: 77 tiles of one row-major 616x8 strip that the game draws in a single
run. Loading it as 16 tiles per row would cut words in half ("the co|pyrights"),
so it has to be decoded as one line:

* ink is palette 15 plus its shadow 9 (a few pixels use 13, a dimmer white);
  the retypeset part is drawn in one ink colour, so 13 normalises to 15,
* the field between glyphs is palette 1, the transparent border palette 0,
* the glyphs are proportional, so the advance cannot come from a grid: it is
  measured from the ink gap to the next letter, with one word space removed at
  a word boundary,
* a comma sits one pixel inside its cell; that inset is not part of the
  letter's advance,
* two spans are company names: proper nouns that stay English and are copied
  pixel for pixel instead of being retypeset.

Everything else about the ROM is data. A job names the stream, the palette
classes, the English source (which must retype to the original pixels), the
German pieces and the spans to copy. The module recompresses in place, proves
the round trip and refuses a ribbon that grows past its slot.

Usage::

    python -m glyphwerk.gfx.ribbon --rom IN.gba --job copyright_ribbon.json \
        --out-rom OUT.gba --report OUT.json
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.gfx.asset import decode_tiles, encode_tiles
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.stripfont import Glyph, StripFont, render

TILE = 8
TILE_BYTES = 32


def _offset(value: int | str) -> int:
    return value if type(value) is int else int(value, 0)


@dataclass(frozen=True)
class RibbonJob:
    """One ribbon: its stream, its palette classes and its German pieces."""

    name: str
    sheet: int
    source: str
    parts: tuple[dict, ...]
    start: int = 0
    space: int = 3
    ink: tuple[int, ...] = (15,)
    field: int = 1
    transparent: int = 0
    normalise: dict[int, int] | None = None
    inset: dict[str, int] | None = None
    extra_glyphs: tuple[tuple[str, int, int], ...] = ()
    #: Absolute ROM address where the sheet's slot ends (not a length); the
    #: report converts it to ``limit_bytes`` relative to the sheet.
    limit: int | None = None
    retype: str | None = None

    @classmethod
    def from_dict(cls, row: dict, where: str) -> RibbonJob:
        for key in ("name", "sheet", "source", "parts"):
            if key not in row:
                raise ValueError(f"{where}: missing {key!r}")
        normalise = {int(k, 0): int(v) for k, v in (row.get("normalise") or {}).items()}
        return cls(
            name=str(row["name"]), sheet=_offset(row["sheet"]),
            source=str(row["source"]),
            parts=tuple(dict(part) for part in row["parts"]),
            start=int(row.get("start", 0)), space=int(row.get("space", 3)),
            ink=tuple(int(v) for v in row.get("ink", (15,))),
            field=int(row.get("field", 1)), transparent=int(row.get("transparent", 0)),
            normalise=normalise or None,
            inset={str(k): int(v) for k, v in (row.get("inset") or {}).items()} or None,
            extra_glyphs=tuple((str(char), int(span[0]), int(span[1]))
                               for char, span in (row.get("extra_glyphs") or {}).items()),
            limit=_offset(row["limit"]) if row.get("limit") is not None else None,
            retype=row.get("retype"),
        )


def load_jobs_from_dict(data: dict, name: str = "jobs") -> tuple[dict, list[RibbonJob]]:
    defaults = {key: data[key] for key in
                ("start", "space", "ink", "field", "transparent", "normalise",
                 "inset", "extra_glyphs", "limit", "retype") if key in data}
    # A file that names one ribbon directly (no ``jobs`` wrapper) is a one-job
    # manifest; the wrapper is only needed to share defaults or chain several.
    rows = data["jobs"] if "jobs" in data else [data]
    jobs = []
    for index, row in enumerate(rows):
        merged = dict(defaults)
        merged.update(row)
        jobs.append(RibbonJob.from_dict(merged, f"{name}: job {index + 1}"))
    if not jobs:
        raise ValueError(f"{name}: no jobs")
    return data, jobs


def load_jobs(path: str | Path) -> tuple[dict, list[RibbonJob]]:
    source = Path(path)
    return load_jobs_from_dict(json.loads(source.read_text(encoding="utf-8")), source.name)


def load_ribbon(rom: bytes | bytearray, offset: int) -> tuple[bytearray, int]:
    """Decode the stream as one row-major ribbon; returns pixels and tile count."""
    raw, _consumed = decompress_lz77(rom, offset)
    if not raw or len(raw) % TILE_BYTES:
        raise ValueError(f"stream at {offset:#x} is not a whole number of 4bpp tiles")
    tiles = len(raw) // TILE_BYTES
    return bytearray(decode_tiles(raw, 4, tiles, 1)), tiles


def _ink(job: RibbonJob, value: int) -> bool:
    normalised = (job.normalise or {}).get(value, value)
    return normalised in job.ink


def ink_runs(pixels: bytes | bytearray, width: int, height: int, job: RibbonJob) \
        -> list[tuple[int, int]]:
    """Half-open column runs that hold ink anywhere in the ribbon."""
    runs: list[tuple[int, int]] = []
    start = None
    for x in range(width):
        inked = any(_ink(job, pixels[y * width + x]) for y in range(height))
        if inked and start is None:
            start = x
        elif not inked and start is not None:
            runs.append((start, x))
            start = None
    if start is not None:
        runs.append((start, width))
    return runs


def _art(pixels: bytes | bytearray, width: int, height: int, start: int, end: int,
         job: RibbonJob) -> tuple[str, ...]:
    """One letter cell: ``#`` for the redrawn ink, ``.`` for field, hex otherwise.

    Only ``ink[0]`` is the colour the retypeset text is painted with; a shadow
    (9) or a dimmed corner (13, normalised to 15) is a fixed palette index and
    stays exactly as measured.
    """
    rows = []
    for y in range(height):
        row = []
        for x in range(start, end):
            value = pixels[y * width + x]
            if (job.normalise or {}).get(value, value) == job.ink[0]:
                row.append("#")
            elif value == job.field:
                row.append(".")
            else:
                row.append(f"{value:x}")
        rows.append("".join(row))
    return tuple(rows)


def copied_start(job: RibbonJob, width: int) -> int:
    """Left edge of the first copied span, or the ribbon end."""
    return min((int(part["keep"][0]) for part in job.parts if "keep" in part),
               default=width)


def harvest(job: RibbonJob, pixels: bytes | bytearray, *, width: int,
            height: int) -> StripFont:
    """Measure the proportional advances and prove every letter is consistent.

    ``advance = ink + 1`` at a tight neighbour or as the last letter; at a word
    boundary the measured gap contains the word space, so the advance is
    ``ink + gap - space``. A letter listed in ``inset`` is shifted right by that
    many pixels and advances by the same amount, because the inset belongs to
    the letter's cell, not to the gap before it.
    """
    spans = ink_runs(pixels, width, height, job)
    letters = [char for char in job.source if char != " "]
    if not letters:
        raise ValueError(f"{job.source!r} has no letters to harvest")
    if len(spans) < len(letters):
        raise ValueError(f"{len(spans)} ink runs for {len(letters)} letters "
                         f"in {job.source!r}")
    # Runs after the sentence belong to the copied company names, so they are
    # not letters of ``source`` - but the sentence must end before the first
    # copied span, otherwise a letter would be silently dropped.
    left = copied_start(job, width)
    if spans[len(letters) - 1][1] > left:
        raise ValueError(f"{job.source!r} runs past the first copied span at {left}")
    glyphs: dict[str, Glyph] = {}
    for index, (letter, (start, end)) in enumerate(zip(letters, spans, strict=False)):
        ink_width = end - start
        if index + 1 == len(letters):
            advance = ink_width + 1
        else:
            gap = spans[index + 1][0] - end
            # A letter in front of an inset letter (the comma) keeps the tight
            # advance: the inset eats one pixel of the following word space.
            tight = gap <= 1 or letters[index + 1] in (job.inset or {})
            advance = ink_width + 1 if tight else ink_width + gap - job.space
        shifted = (job.inset or {}).get(letter, 0)
        art = _art(pixels, width, height, start, end, job)
        if shifted:
            art = tuple("." * shifted + row for row in art)
            advance += shifted
        glyph = Glyph(art, advance)
        if letter in glyphs and glyphs[letter] != glyph:
            raise ValueError(f"letter {letter!r} differs between occurrences "
                             f"(run {index} at {start})")
        glyphs[letter] = glyph

    for char, left, right in job.extra_glyphs:
        if not 0 <= left < right <= width:
            raise ValueError(f"extra glyph {char!r} spans {left}..{right}, "
                             f"ribbon is {width}px")
        art = _art(pixels, width, height, left, right, job)
        glyphs[char] = Glyph(art, len(art[0]) + 1)
    font = StripFont(glyphs, 0, height, (job.ink[0],) * height, job.field,
                     job.space, job.start)
    missing = font.missing("".join(str(part["text"]) for part in job.parts
                                   if "text" in part))
    if missing:
        # Compositing would die with a KeyError halfway through the line.
        raise ValueError(f"{job.name}: missing glyphs {''.join(missing)!r}")
    return font


def compose(font: StripFont, job: RibbonJob, pixels: bytes | bytearray, *,
            width: int, height: int) -> tuple[bytearray, int]:
    """Paint the German pieces left to right; ``keep`` copies a pixel span."""
    out = bytearray(pixels)
    for y in range(height):
        for x in range(width):
            if _ink(job, out[y * width + x]):
                out[y * width + x] = job.field

    x = job.start
    if not 0 <= x < width:
        raise ValueError(f"{job.name}: start {x} is outside the {width}px ribbon")

    def text(piece: str) -> None:
        nonlocal x
        # ``render`` fills a full-width canvas, so its length says nothing about
        # this piece. The cursor plus the layout width is the real bound; the
        # piece itself is rendered at the cursor, not at the ribbon start.
        wide = font.measure(piece)
        if x < 0 or x + wide > width:
            raise ValueError(f"{job.name}: text {piece!r} runs from x={x} "
                             f"to x={x + wide} outside the {width}px ribbon")
        columns = render(font, piece, width=width, height=height, start=x)
        for dx, column in enumerate(columns):
            for y, value in enumerate(column):
                if value != job.field:
                    out[y * width + dx] = value
        x += wide

    for part in job.parts:
        if "text" in part:
            text(str(part["text"]))
        elif "gap" in part:
            gap = int(part["gap"])
            if gap < 0:
                raise ValueError(f"{job.name}: negative gap {gap} would roll the "
                                 f"cursor back and overwrite earlier parts")
            x += gap
        elif "keep" in part:
            left, right = (int(v) for v in part["keep"])
            if not 0 <= left <= right <= width:
                raise ValueError(f"{job.name}: keep span {left}..{right} is not "
                                 f"inside the {width}px ribbon")
            if x < 0 or x + (right - left) > width:
                raise ValueError(f"{job.name}: copied span {left}..{right} would be "
                                 f"pasted at x={x} outside the {width}px ribbon")
            for dx in range(left, right):
                for y in range(height):
                    value = pixels[y * width + dx]
                    if _ink(job, value):
                        out[y * width + x + dx - left] = value
            x += right - left
        else:
            raise ValueError(f"{job.name}: unknown part {part!r}")
    return out, x


def self_check(font: StripFont, job: RibbonJob, pixels: bytes | bytearray,
               end: int, *, width: int, height: int) -> None:
    """The English text must retype the original up to the first copied span."""
    retype = job.retype if job.retype is not None else job.source
    left = copied_start(job, width)
    english = render(font, retype, width=width, height=height)
    for x, column in enumerate(english[:left]):
        for y, value in enumerate(column):
            original = pixels[y * width + x]
            if original in (job.transparent, job.field) and value == job.field:
                continue
            if (job.normalise or {}).get(original, original) != value:
                raise ValueError(f"{job.name}: english retype differs at x={x} y={y}: "
                                 f"{original:#x} != {value:#x}")
    if end > width:
        raise ValueError(f"{job.name}: german text ends at {end}, ribbon is {width}px")
    missing = font.missing("".join(str(part["text"]) for part in job.parts if "text" in part))
    if missing:
        raise ValueError(f"{job.name}: missing glyphs {''.join(missing)!r}")


@dataclass(frozen=True)
class RibbonReport:
    name: str
    sheet: int
    tiles: int
    end: int
    width: int
    compressed: int
    limit: int | None

    def row(self) -> dict:
        return {"name": self.name, "sheet": f"{self.sheet:#x}", "tiles": self.tiles,
                "end_px": self.end, "width_px": self.width,
                "compressed_bytes": self.compressed,
                "limit_bytes": self.limit}


def apply(rom: bytes, jobs: list[RibbonJob]) -> tuple[bytes, list[RibbonReport]]:
    """Repaint every ribbon in its original slot and prove the round trip."""
    patched = bytearray(rom)
    reports: list[RibbonReport] = []
    for job in jobs:
        pixels, tiles = load_ribbon(patched, job.sheet)
        width, height = tiles * TILE, TILE
        font = harvest(job, pixels, width=width, height=height)
        out, end = compose(font, job, pixels, width=width, height=height)
        self_check(font, job, pixels, end, width=width, height=height)

        blob = compress_lz77(encode_tiles(out, 4, tiles, 1))
        # Without an explicit limit the slot is the space the stored stream
        # occupies: writing past it would overwrite the next asset, and the
        # round-trip check below only reads the ribbon itself.
        _, stored = decompress_lz77(patched, job.sheet)
        if job.limit is not None and job.limit < job.sheet:
            raise ValueError(f"{job.name}: limit {job.limit:#x} is before the sheet "
                             f"at {job.sheet:#x}")
        limit = stored if job.limit is None else job.limit - job.sheet
        if len(blob) > limit:
            raise ValueError(f"{job.name}: compressed {len(blob)} bytes do not fit "
                             f"the {limit}-byte slot")
        patched[job.sheet:job.sheet + len(blob)] = blob
        back, _consumed = decompress_lz77(patched, job.sheet)
        if bytes(decode_tiles(back, 4, tiles, 1)) != bytes(out):
            raise ValueError(f"{job.name}: written ROM does not round-trip")
        reports.append(RibbonReport(job.name, job.sheet, tiles, end, width,
                                    len(blob), limit))
    return bytes(patched), reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--job", type=Path, action="append", required=True)
    parser.add_argument("--out-rom", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--check", action="store_true", help="measure only, write nothing")
    args = parser.parse_args(argv)

    jobs: list[RibbonJob] = []
    for path in args.job:
        _data, loaded = load_jobs(path)
        jobs.extend(loaded)
    if args.check:
        rom = args.rom.read_bytes()
        for job in jobs:
            pixels, tiles = load_ribbon(rom, job.sheet)
            font = harvest(job, pixels, width=tiles * TILE, height=TILE)
            out, end = compose(font, job, pixels, width=tiles * TILE, height=TILE)
            self_check(font, job, pixels, end, width=tiles * TILE, height=TILE)
            print(f"{job.name}: {tiles} tiles, german ends at {end}, "
                  f"{len(font.glyphs)} glyphs")
        return 0
    if not args.out_rom:
        parser.error("--out-rom is required unless --check is used")
    patched, reports = apply(args.rom.read_bytes(), jobs)
    from glyphwerk.cli import _out

    _out(args.out_rom).write_bytes(patched)
    for report in reports:
        print(f"{report.name}: {report.compressed}/{report.limit} compressed bytes, "
              f"german ends at {report.end}/{report.width}")
    if args.report:
        _out(args.report).write_text(json.dumps(
            {"ok": True, "ribbons": [row.row() for row in reports]},
            indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
