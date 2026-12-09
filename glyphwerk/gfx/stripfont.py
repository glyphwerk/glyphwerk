"""Harvest a baked font from a strip and render new text with it.

Some GBA menus draw their labels as pixels, not as strings: the words live in
a compressed tileset, the tilemap shows a fixed run of tiles, and no text
engine is involved. Translating them means editing pixels, and the two hard
parts are knowing where each glyph sits and not losing the look.

This module generalises the two hand-written Radical Red recipes:

* :class:`Strip` reads a rectangle of 4bpp tiles as columns of palette indices
  and writes an edited rectangle back, so a strip may span several tile rows
  and use tiles in any map order.
* :func:`build_font` measures an existing strip together with its known
  English text. It finds the glyph runs, derives the pitch, the inter-glyph
  gap, the word-space advance, the glyph box and the per-row shades, then
  harvests the letterforms from the strip itself. Strips whose letters are not
  evenly spaced (a decorative gap between two halves of a logo, for example)
  take an explicit ``positions`` list instead of a guessed grid.
* :func:`render` lays out new text with that font. ``#`` means "the shade of
  this row"; an explicit hex digit keeps a highlight. Rows above the glyph box
  (an umlaut dot) take the top shade, rows below take the bottom shade, so a
  taller glyph sits on the same baseline.

Everything is pure data: no ROM offsets, no compression, no I/O. The caller
decompresses a sheet, cuts out the strip, replaces the text and writes the
tiles back. :meth:`StripFont.missing` reports which glyphs a target text still
needs before anything is drawn, so unsupported letters fail instead of turning
into blanks.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

TILE = 8
TILE_BYTES_4BPP = 32


def _mode(values: list[int], what: str) -> int:
    """Most common value; refuse to guess when two values tie."""
    if not values:
        raise ValueError(f"cannot infer {what}: no samples")
    counts: dict[int, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    best = max(counts.values())
    winners = [value for value, count in counts.items() if count == best]
    if len(winners) != 1:
        raise ValueError(f"cannot infer {what}: tie between {sorted(winners)}")
    return winners[0]


@dataclass(frozen=True)
class Strip:
    """A rectangle of 4bpp pixels: ``columns[x][y]`` holds palette indices."""

    columns: tuple[tuple[int, ...], ...]
    background: int

    def __post_init__(self) -> None:
        if not self.columns:
            raise ValueError("Strip needs at least one column")
        height = len(self.columns[0])
        if height < 1 or height % TILE:
            raise ValueError(f"Strip height {height} is not a multiple of {TILE}")
        if any(len(column) != height for column in self.columns):
            raise ValueError("Strip columns must all have the same height")
        if len(self.columns) % TILE:
            raise ValueError(f"Strip width {len(self.columns)} is not a multiple of {TILE}")
        if max(max(column) for column in self.columns) > 0xF:
            raise ValueError("Only 4bpp palette indices 0-15 are supported")

    @property
    def width(self) -> int:
        return len(self.columns)

    @property
    def height(self) -> int:
        return len(self.columns[0])

    def pixel(self, x: int, y: int) -> int:
        return self.columns[x][y]

    def values(self) -> list[int]:
        return [value for column in self.columns for value in column]

    @classmethod
    def from_tiles(cls, block: bytes | bytearray, tiles: list[int], *, cols: int,
                   background: int) -> Strip:
        """Cut a strip out of a tile block; ``tiles`` are read row-major."""
        if cols < 1 or len(tiles) % cols:
            raise ValueError(f"{len(tiles)} tiles do not fill {cols} columns")
        rows = len(tiles) // cols
        end = max(tiles) * TILE_BYTES_4BPP + TILE_BYTES_4BPP
        if min(tiles) < 0 or end > len(block):
            raise ValueError(f"tiles {min(tiles)}..{max(tiles)} outside a {len(block)}-byte block")
        columns: list[list[int]] = []
        for y in range(rows * TILE):
            tile_row = y // TILE
            row = y % TILE
            for tx in range(cols * TILE):
                tile = tiles[tile_row * cols + tx // TILE]
                col = tx % TILE
                byte = block[tile * TILE_BYTES_4BPP + row * 4 + col // 2]
                if len(columns) <= tx:
                    columns.append([])
                columns[tx].append((byte & 0xF) if col % 2 == 0 else (byte >> 4))
        return cls(tuple(tuple(column) for column in columns), background)

    @classmethod
    def from_image(cls, image, x: int, y: int, width: int, height: int, *,
                   background: int) -> Strip:
        """Cut a strip out of any object with ``width``, ``height`` and ``at(x, y)``.

        This is the bridge from an indexed PNG (``glyphwerk.gfx.png``) to the
        pure-data harvester: no tiles, no ROM offsets. ``width`` and ``height``
        must be multiples of 8 so the rectangle can be written back as tiles.
        """
        if width < TILE or height < TILE or width % TILE or height % TILE:
            raise ValueError(f"strip {width}x{height} must be at least 8x8 and a multiple of 8")
        if x < 0 or y < 0 or x + width > image.width or y + height > image.height:
            raise ValueError(f"strip {width}x{height} at {x},{y} leaves the "
                             f"{image.width}x{image.height} image")
        columns = tuple(tuple(image.at(x + dx, y + dy) for dy in range(height))
                        for dx in range(width))
        return cls(columns, background)

    def to_tiles(self, tiles: list[int], *, cols: int) -> bytes:
        """Write the strip back into ``tiles`` (same order as :meth:`from_tiles`)."""
        if cols < 1 or len(tiles) % cols:
            raise ValueError(f"{len(tiles)} tiles do not fill {cols} columns")
        rows = len(tiles) // cols
        if cols * TILE != self.width or rows * TILE != self.height:
            raise ValueError(f"strip {self.width}x{self.height} does not match "
                             f"{cols}x{rows} tiles")
        out = bytearray(len(tiles) * TILE_BYTES_4BPP)
        for index, _tile in enumerate(tiles):
            ty = (index // cols) * TILE
            tx = (index % cols) * TILE
            buf = bytearray(TILE_BYTES_4BPP)
            for row in range(TILE):
                for col in range(TILE):
                    value = self.columns[tx + col][ty + row] & 0xF
                    buf[row * 4 + col // 2] |= value << (0 if col % 2 == 0 else 4)
            out[index * TILE_BYTES_4BPP:(index + 1) * TILE_BYTES_4BPP] = buf
        return bytes(out)

    def ink_runs(self, *, rows: tuple[int, int] | None = None,
                 ink: int | Iterable[int] | None = None,
                 blank: int | None = None) -> list[tuple[int, int]]:
        """Half-open column runs that contain an inked pixel in ``rows``.

        Without ``ink`` every pixel that is neither the background nor ``blank``
        counts. A sheet that paints a field behind the letters (palette 1
        behind white glyphs) would otherwise look like one long run: ``blank``
        names that one empty index, ``ink`` names all the indices that draw
        (either a single index or a collection of them).
        """
        top, bottom = rows or (0, self.height)
        if not 0 <= top < bottom <= self.height:
            raise ValueError(f"row band {top}:{bottom} outside a {self.height}-row strip")
        inked_indices = _ink_indices(ink, self.background)
        blank = _blank_index(blank, self.background, inked_indices)
        runs: list[tuple[int, int]] = []
        start: int | None = None
        for x, column in enumerate(self.columns):
            inked = any(_is_ink(value, self.background, inked_indices, blank)
                        for value in column[top:bottom])
            if inked and start is None:
                start = x
            elif not inked and start is not None:
                runs.append((start, x))
                start = None
        if start is not None:
            runs.append((start, self.width))
        return runs

    def with_pixels(self, x: int, y: int, patch: tuple[tuple[int, ...], ...],
                    *, mask: bool = True) -> Strip:
        """Copy ``patch`` onto the strip at ``(x, y)``.

        With ``mask`` only non-background patch pixels are written, so a glyph
        never punches a hole into a border or a frame behind it.
        """
        columns = [list(column) for column in self.columns]
        for dy, row in enumerate(patch):
            if not 0 <= y + dy < self.height:
                continue
            for dx, value in enumerate(row):
                if not 0 <= x + dx < self.width:
                    continue
                if mask and value == self.background:
                    continue
                columns[x + dx][y + dy] = value
        return Strip(tuple(tuple(column) for column in columns), self.background)

    def cleared(self, x: int, y: int, width: int, height: int) -> Strip:
        """Fill a rectangle with the background colour."""
        patch = tuple(tuple(self.background for _ in range(width)) for _ in range(height))
        return self.with_pixels(x, y, patch, mask=False)


@dataclass(frozen=True)
class StripCandidate:
    """A rectangle that may hold baked text, aligned to whole 8 px tiles.

    A scan cannot prove that a band is text: a frame, a gradient or a logo can
    produce the same ink pattern. It only narrows a large sheet down to boxes
    that the caller can try with :func:`build_font`, which is where the real
    proof happens (a known text must split into exactly one run per letter).
    """

    x: int
    y: int
    width: int
    height: int
    runs: int
    ink_pixels: int

    @property
    def box(self) -> str:
        return f"{self.x},{self.y},{self.width},{self.height}"

    @property
    def fill(self) -> float:
        return self.ink_pixels / (self.width * self.height)


@dataclass(frozen=True)
class Glyph:
    """One harvested letter: cell art plus the advance to the next cell.

    ``rows`` uses ``.`` for background, ``#`` for the shade of that absolute
    row and a hex digit for a fixed palette index.
    """

    rows: tuple[str, ...]
    advance: int

    def __post_init__(self) -> None:
        if not self.rows:
            raise ValueError("glyph needs at least one row")
        width = len(self.rows[0])
        if width < 1 or any(len(row) != width for row in self.rows):
            raise ValueError("glyph rows must share one width")
        if self.advance < width:
            raise ValueError(f"advance {self.advance} is narrower than the {width}px cell")


@dataclass(frozen=True)
class StripFont:
    """Measured geometry plus harvested glyphs of one baked strip font.

    Glyph rows are bottom-aligned to ``top + height``, so a glyph may extend
    above the box (umlaut dots) or below it (descenders).
    """

    glyphs: dict[str, Glyph]
    top: int
    height: int
    shades: tuple[int, ...]
    background: int
    space: int
    start: int
    blank: int | None = None

    def __post_init__(self) -> None:
        if len(self.shades) != self.height:
            raise ValueError(f"{len(self.shades)} shades for a {self.height}-row box")
        if self.space < 1:
            raise ValueError("word space must advance at least one pixel")

    def shade_at(self, y: int) -> int:
        index = min(max(y - self.top, 0), self.height - 1)
        return self.shades[index]

    @property
    def fill(self) -> int:
        """Palette index of an empty cell: the painted field, else the background."""
        return self.background if self.blank is None else self.blank

    def missing(self, text: str) -> list[str]:
        """Characters of ``text`` that have no glyph yet, in first-use order."""
        seen: list[str] = []
        for char in text:
            if char != " " and char not in self.glyphs and char not in seen:
                seen.append(char)
        return seen

    def measure(self, text: str, *, start: int | None = None) -> int:
        """Pixels from the left edge of the first cell to the start of the last gap."""
        x = self.start if start is None else start
        begin = x
        for char in text:
            x += self.space if char == " " else self.glyphs[char].advance
        return x - begin

    def with_glyphs(self, extra: dict[str, Glyph]) -> StripFont:
        merged = dict(self.glyphs)
        merged.update(extra)
        return StripFont(merged, self.top, self.height, self.shades, self.background,
                         self.space, self.start, self.blank)


def _harvest(strip: Strip, rows: tuple[int, int],
             cells: list[tuple[str, int, int, int]],
             top: int, height: int, shades: list[int],
             blank: int | None = None,
             normalise: Mapping[int, int] | None = None) -> dict[str, Glyph]:
    table = _normalised(normalise)

    def encode(value: int, y: int) -> str:
        value = table.get(value, value)
        if value == strip.background or value == blank:
            return "."
        index = min(max(y - top, 0), height - 1)
        if value == shades[index]:
            return "#"
        if 0 <= value <= 0xF:
            return f"{value:x}"
        raise ValueError(f"palette index {value} is not 4bpp")

    glyphs: dict[str, Glyph] = {}
    for letter, start, advance, width in cells:
        # The art is the inked cell, without trailing blanks; the advance keeps
        # the spacing, so one letter may advance differently in two places.
        art = tuple("".join(encode(strip.columns[start + dx][y], y) for dx in range(width))
                    for y in range(rows[0], rows[1]))
        glyph = Glyph(art, advance)
        if letter in glyphs and glyphs[letter] != glyph:
            raise ValueError(f"letter {letter!r} differs between occurrences "
                             "(kerning or a second style)")
        glyphs[letter] = glyph
    return glyphs


def _ink_indices(ink: int | Iterable[int] | None, background: int) -> frozenset[int] | None:
    """Normalise ``ink`` to a set of palette indices, ``None`` meaning "not background"."""
    if ink is None:
        return None
    values = frozenset({ink}) if isinstance(ink, int) else frozenset(ink)
    if not values:
        raise ValueError("ink must name at least one palette index")
    if any(not 0 <= value <= 0xF for value in values):
        raise ValueError(f"ink {sorted(values)} is not 4bpp")
    if background in values:
        raise ValueError(f"ink must not contain the background index {background}")
    return values


def _blank_index(blank: int | None, background: int,
                 ink: frozenset[int] | None) -> int | None:
    """Validate the painted-field index; ``None`` stays "no field named"."""
    if blank is None:
        return None
    if not 0 <= blank <= 0xF:
        raise ValueError(f"blank {blank} is not 4bpp")
    if ink is not None and blank in ink:
        raise ValueError(f"blank {blank} must not be one of the ink indices")
    if blank == background:
        raise ValueError(f"blank {blank} is the background index")
    return blank


def _normalised(normalise: Mapping[int, int] | None) -> dict[int, int]:
    """Validate palette aliases (``{13: 15}``: a dimmed white counts as white)."""
    if not normalise:
        return {}
    table = {int(source): int(target) for source, target in normalise.items()}
    for source, target in table.items():
        if not 0 <= source <= 0xF or not 0 <= target <= 0xF:
            raise ValueError(f"normalise {source}->{target} is not 4bpp")
    return table


def _is_ink(value: int, background: int, ink: frozenset[int] | None,
            blank: int | None = None) -> bool:
    return value != background and value != blank if ink is None else value in ink


def _shape(strip: Strip, rows: tuple[int, int],
           ink: frozenset[int] | None = None,
           blank: int | None = None,
           normalise: Mapping[int, int] | None = None) -> tuple[int, int, list[int]]:
    table = _normalised(normalise)
    ink_rows = sorted({y for column in strip.columns for y in range(*rows)
                       if _is_ink(column[y], strip.background, ink, blank)})
    if not ink_rows:
        raise ValueError("no ink inside the row band")
    top, bottom = ink_rows[0], ink_rows[-1]
    height = bottom - top + 1
    shades: list[int] = []
    for y in range(top, bottom + 1):
        values = [table.get(column[y], column[y]) for column in strip.columns
                  if _is_ink(column[y], strip.background, ink, blank)]
        if values:
            shades.append(_mode(values, f"shade in row {y}"))
        else:  # a blank row inside the box: borrow the nearest defined shade
            shades.append(shades[-1] if shades else strip.background)
    return top, height, shades


def build_font(strip: Strip, text: str, *, rows: tuple[int, int] | None = None,
               positions: list[int] | None = None,
               ink: int | Iterable[int] | None = None,
               blank: int | None = None,
               normalise: Mapping[int, int] | None = None) -> StripFont:
    """Measure ``strip`` and harvest every glyph of the known ``text``.

    ``rows`` narrows the scan to the text band; pass it when the strip has a
    frame or padding rows, because a full-width border line makes every column
    look inked. ``positions`` lists the left edge of every non-space character
    for strips that are not evenly spaced; otherwise the grid is inferred and a
    proportional or merged strip is rejected rather than approximated.

    ``blank`` names the palette index of a painted field (a ribbon that fills
    its cells with palette 1 behind white letters), ``ink`` the indices that
    draw. Without them the field counts as ink and the whole line is one run.
    """
    letters = [char for char in text if char != " "]
    band = rows or (0, strip.height)

    entries: list[list[int]] = []  # [letter index, run index, spaces after]
    for char in text:
        if char == " ":
            if not entries:
                raise ValueError("text must not start with a space")
            entries[-1][2] += 1
        else:
            entries.append([len(entries), len(entries), 0])

    inked_indices = _ink_indices(ink, strip.background)
    blank = _blank_index(blank, strip.background, inked_indices)
    if positions is None:
        runs = strip.ink_runs(rows=band, ink=ink, blank=blank)
        if len(runs) != len(letters):
            raise ValueError(f"{len(runs)} glyph runs for {len(letters)} letters in {text!r}")
        starts = [start for start, _ in runs]
        ends = [end for _, end in runs]
    else:
        if len(positions) != len(letters):
            raise ValueError(f"{len(positions)} positions for {len(letters)} letters")
        starts = list(positions)
        ends = []
        for start in starts:
            end = start
            while end < strip.width and any(_is_ink(value, strip.background,
                                                    inked_indices, blank)
                                            for value in strip.columns[end][band[0]:band[1]]):
                end += 1
            if end == start:
                raise ValueError(f"no ink at position {start}")
            ends.append(end)
    ink_widths = [end - start for start, end in zip(starts, ends, strict=True)]

    # Letters that sit next to each other measure their advance directly; a
    # letter before a word space or at the end has no such neighbour and uses
    # its ink plus the smallest gap seen between letters.
    gaps = [starts[j + 1] - ends[j] for j in range(len(entries) - 1) if entries[j][2] == 0]
    gap = min(gaps) if gaps else 1
    if gap < 1:
        raise ValueError(f"glyphs touch (gap {gap}); pass positions= for a proportional strip")
    advances = [starts[j + 1] - starts[j]
                if j + 1 < len(letters) and entries[j][2] == 0 else ink_widths[j] + gap
                for j in range(len(letters))]
    extras = [starts[j + 1] - (starts[j] + advances[j])
              for j in range(len(entries) - 1) if entries[j][2] > 0]
    space = _mode(extras, "word space") if extras else 4

    top, height, shades = _shape(strip, band, inked_indices, blank, normalise)
    cells = [(letters[i], starts[i], advances[i], ink_widths[i]) for i in range(len(letters))]
    glyphs = _harvest(strip, (top, top + height), cells, top, height, shades, blank,
                      normalise)
    return StripFont(glyphs, top, height, tuple(shades), strip.background,
                     space, starts[0], blank)


def fit_proportional(strip: Strip, text: str, *, rows: tuple[int, int] | None = None,
                     space: int = 3,
                     insets: dict[str, int] | None = None,
                     ink: int | Iterable[int] | None = None,
                     blank: int | None = None,
                     normalise: Mapping[int, int] | None = None) -> StripFont:
    """Recover a proportional baked line that has one ink run per letter.

    :func:`build_font` measures the advance of a letter from the next ink run,
    which is only right when the text between the two runs is empty. A
    proportional line mixes letter gaps and word gaps, so the same gap means
    different things -- and in the Radical Red copyright ribbon one letter
    starts one pixel inside its cell, which shifts its left edge.

    This fitter separates the two: a gap with a space in the text loses
    ``space`` pixels before it becomes an advance, a gap without one is the
    advance itself, and ``insets`` says how far a character's cell starts left
    of its ink (the comma of the copyright line is one pixel). Every occurrence
    of a letter then has to agree on one art *and* one advance, otherwise the
    line has kerning and the fit is refused rather than approximated.

    The final letter has no neighbour to measure against, so its advance is
    taken from another occurrence of the same letter; a text whose last letter
    appears only once cannot be fitted and raises.

    ``rows`` narrows the scan to the text band, exactly like :func:`build_font`,
    and ``blank``/``ink`` separate a painted field from the letters.
    """
    band = rows or (0, strip.height)
    if any(not 0 <= value <= strip.height for value in band) or band[0] >= band[1]:
        raise ValueError(f"row band {band[0]}:{band[1]} outside a {strip.height}-row strip")
    insets = dict(insets or {})
    letters = [char for char in text if char != " "]
    if not letters:
        raise ValueError("text has no letters")
    inked_indices = _ink_indices(ink, strip.background)
    blank = _blank_index(blank, strip.background, inked_indices)

    runs = strip.ink_runs(rows=band, ink=ink, blank=blank)
    if len(runs) != len(letters):
        raise ValueError(f"{len(runs)} ink runs for {len(letters)} letters in {text!r}")

    # spaced[i] is True when a word space sits between letters[i] and letters[i+1].
    spaced: list[bool] = []
    pending = False
    seen = 0
    for char in text:
        if char == " ":
            pending = True
            continue
        if seen:
            spaced.append(pending)
        seen += 1
        pending = False
    if len(spaced) != len(letters) - 1:
        raise ValueError("text layout does not explain the letters")

    cells = [start - insets.get(letter, 0) for letter, (start, _end) in zip(letters, runs, strict=True)]
    widths = [end - cell for (cell, (_start, end)) in zip(cells, runs, strict=True)]
    if any(width < 1 for width in widths):
        raise ValueError("a cell would start after its ink")

    advance: dict[str, int] = {}
    bearing: dict[str, int] = {}
    for i in range(len(letters) - 1):
        step = cells[i + 1] - cells[i] - (space if spaced[i] else 0)
        if step < 1:
            raise ValueError(f"{letters[i]!r} would advance {step} px")
        previous = advance.get(letters[i])
        if previous is not None and previous != step:
            raise ValueError(f"{letters[i]!r} advances {previous} and {step} px; "
                             "kerning is not modelled")
        advance[letters[i]] = step
        bearing.setdefault(letters[i], step - widths[i])

    last = letters[-1]
    if last not in advance:
        if last not in bearing:
            raise ValueError(f"advance of the final {last!r} is unknown; it occurs once")
        advance[last] = widths[-1] + bearing[last]

    top, height, shades = _shape(strip, band, inked_indices, blank, normalise)
    cells_with_advance = [(letters[i], cells[i], advance[letters[i]], widths[i])
                          for i in range(len(letters))]
    glyphs = _harvest(strip, (top, top + height), cells_with_advance, top, height,
                      shades, blank, normalise)
    font = StripFont(glyphs, top, height, tuple(shades), strip.background, space,
                     cells[0], blank)
    if not reproduces(strip, font, text, band, normalise):
        raise ValueError(f"fitting {text!r} does not reproduce the strip")
    return font


def fit_pitch(strip: Strip, text: str, *, rows: tuple[int, int] | None = None,
              max_pitch: int = 8,
              ink: int | Iterable[int] | None = None,
              blank: int | None = None,
              normalise: Mapping[int, int] | None = None) -> StripFont:
    """Fit a monospaced baked line: try every pitch until the pixels match.

    Many GBA menus use a fixed 8-row bitmap font whose letters sit on a whole
    pixel grid. Those strips defeat :func:`build_font`: a shadow column or a
    detached dot makes the ink runs split or merge, so "one run per letter"
    never holds. The layout is still recoverable by brute force, and the match
    is exact rather than approximate: a candidate is accepted only when
    rendering the known text back over the strip reproduces every pixel of the
    text region, and every occurrence of a letter has the same art.

    A strip that cannot be explained that way (proportional font, kerning)
    raises instead of returning a font that would repaint the line wrongly.
    """
    band = rows or (0, strip.height)
    if any(not 0 <= value <= strip.height for value in band) or band[0] >= band[1]:
        raise ValueError(f"row band {band[0]}:{band[1]} outside a {strip.height}-row strip")
    inked_indices = _ink_indices(ink, strip.background)
    blank = _blank_index(blank, strip.background, inked_indices)
    top, height, shades = _shape(strip, band, inked_indices, blank, normalise)
    letters = [char for char in text if char != " "]
    if not letters:
        raise ValueError("text has no letters")
    # A line can start anywhere, but the first letter's left edge is an inked
    # column. Scanning only those keeps the brute force small without hiding
    # the answer.
    starts = [x for x in range(strip.width)
              if any(_is_ink(value, strip.background, inked_indices, blank)
                     for value in strip.columns[x][band[0]:band[1]])]
    spaces = range(1, max_pitch + 2) if " " in text else (1,)

    for pitch in range(2, max_pitch + 1):
        for width in (pitch, pitch - 1, pitch - 2):
            if width < 1:
                continue
            for start in starts:
                for space in spaces:
                    try:
                        cells, used = _pitch_cells(strip, text, start, pitch, space, width,
                                                   inked_indices, blank)
                    except ValueError:
                        continue
                    if used > strip.width:
                        continue
                    try:
                        glyphs = _harvest(strip, (top, top + height), cells, top, height,
                                          shades, blank, normalise)
                    except ValueError:
                        continue
                    font = StripFont(glyphs, top, height, tuple(shades), strip.background,
                                     space, start, blank)
                    if reproduces(strip, font, text, band, normalise):
                        return font
    raise ValueError(f"no monospaced pitch in 2..{max_pitch} reproduces {text!r}")


def _pitch_cells(strip: Strip, text: str, start: int, pitch: int, space: int,
                 width: int, ink: frozenset[int] | None = None,
                 blank: int | None = None) -> tuple[list[tuple[str, int, int, int]], int]:
    """Position every letter on the grid and keep the ink width of each cell."""
    cells: list[tuple[str, int, int, int]] = []
    x = start
    for char in text:
        if char == " ":
            x += space
            continue
        if x + width > strip.width:
            raise ValueError("line does not fit the strip")
        columns = strip.columns[x:x + width]
        inked = [dx for dx in range(width)
                 if any(_is_ink(value, strip.background, ink, blank) for value in columns[dx])]
        if not inked:
            raise ValueError(f"cell at {x} is blank")
        cells.append((char, x, pitch, max(inked) + 1))
        x += pitch
    return cells, x


@dataclass(frozen=True)
class StripMetrics:
    """Geometry of a baked line, measured without knowing its text.

    Every number here is read from the pixels, so it can be checked against the
    hand-written recipe it replaces: which column the line starts in, how wide
    the gap between two letters is, which gaps are word spaces, and how tall
    the letterforms are. A caller that wants to translate a label it cannot
    read yet starts from these numbers instead of trial and error.
    """

    width: int
    height: int
    band: tuple[int, int]
    start: int
    end: int
    runs: int
    letter_gap: int | None
    word_gaps: tuple[int, ...]
    pitch: int | None
    ink_pixels: int
    top: int
    glyph_height: int
    shades: tuple[int, ...]


def _plurality(values: list[int]) -> int | None:
    """Most common value, ``None`` when two values tie (a pitch is not a guess)."""
    if not values:
        return None
    counts: dict[int, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    best = max(counts.values())
    winners = [value for value, count in counts.items() if count == best]
    return winners[0] if len(winners) == 1 else None


@dataclass(frozen=True)
class StripProbe:
    """Which palette indices draw a strip, read from the pixels alone.

    A caller who knows neither the ink nor the field of a baked line has to
    guess both, and a wrong guess fails with a misleading message ("one run",
    "cannot infer shade"). This is the missing half of the measurement: the
    field is the one non-background index that runs through *every* row of the
    band and covers nearly the whole width, the ink is everything else that
    appears. ``rejected`` keeps the indices that span the full height but too
    few columns, so a caller can see why they were not taken for a field.
    """

    background: int
    blank: int | None
    ink: tuple[int, ...]
    columns: int
    field_columns: int
    ink_pixels: int
    rejected: tuple[tuple[int, str], ...]


def probe_strip(strip: Strip, *, rows: tuple[int, int] | None = None,
                normalise: Mapping[int, int] | None = None,
                field_coverage: float = 0.9) -> StripProbe:
    """Infer background, field and ink indices from a baked line's pixels.

    ``field_coverage`` is the fraction of the strip's columns a painted field
    has to reach. It is a *decision* and therefore a parameter: a field that
    only covers part of the line is not a field but a second glyph row, and
    two indices that both qualify are refused instead of guessed.
    """
    if not 0 < field_coverage <= 1:
        raise ValueError(f"field_coverage must be inside (0, 1], got {field_coverage}")
    band = rows or (0, strip.height)
    if any(not 0 <= value <= strip.height for value in band) or band[0] >= band[1]:
        raise ValueError(f"row band {band[0]}:{band[1]} outside a {strip.height}-row strip")
    table = _normalised(normalise)
    background = table.get(strip.background, strip.background)
    height = band[1] - band[0]

    rows_seen: dict[int, set[int]] = {}
    column_counts: dict[int, int] = {}
    pixel_counts: dict[int, int] = {}
    for column in strip.columns:
        seen: set[int] = set()
        for y in range(band[0], band[1]):
            value = table.get(column[y], column[y])
            rows_seen.setdefault(value, set()).add(y)
            pixel_counts[value] = pixel_counts.get(value, 0) + 1
            seen.add(value)
        for value in seen:
            column_counts[value] = column_counts.get(value, 0) + 1

    need = field_coverage * strip.width
    candidates = [value for value in sorted(rows_seen)
                  if value != background
                  and len(rows_seen[value]) == height
                  and column_counts[value] >= need]
    if len(candidates) > 1:
        names = ", ".join(str(value) for value in candidates)
        raise ValueError(
            f"cannot tell the field from another full-height band (indices {names} "
            f"both cover at least {field_coverage:.0%} of {strip.width} columns); "
            "lower field_coverage or pass blank explicitly to inspect_strip/fit")
    blank = candidates[0] if candidates else None
    rejected = tuple(
        (value, f"every row but only {column_counts[value]} of {strip.width} columns")
        for value in sorted(rows_seen)
        if value != background and value != blank
        and len(rows_seen[value]) == height and column_counts[value] < need)
    ink = tuple(sorted(value for value in rows_seen if value not in (background, blank)))
    if not ink:
        painted = (f"background {background} and field {blank}" if blank is not None
                   else f"background {background} only")
        raise ValueError(f"nothing draws in this band (every pixel is {painted})")
    return StripProbe(
        background=background,
        blank=blank,
        ink=ink,
        columns=strip.width,
        field_columns=column_counts.get(blank, 0) if blank is not None else 0,
        ink_pixels=sum(count for value, count in pixel_counts.items() if value in ink),
        rejected=rejected,
    )


def inspect_strip(strip: Strip, *, rows: tuple[int, int] | None = None,
                  ink: int | Iterable[int] | None = None,
                  blank: int | None = None,
                  normalise: Mapping[int, int] | None = None,
                  probe: bool = False,
                  field_coverage: float = 0.9) -> StripMetrics:
    """Measure a baked line from pixels alone: runs, gaps, pitch, glyph box.

    The gap between two ink runs is the letter gap when it repeats and a word
    space when it is larger; the pitch is the most common distance between two
    run starts *without* a word space in between. Both are ``None`` when the
    pixels do not decide it, which is the honest answer for a proportional
    line with kerning.

    ``ink`` names the palette indices that draw; ``blank`` names the one
    palette index of a painted field. Pass them for a sheet that paints a field
    behind the letters; without them, every non-background pixel counts and
    such a line measures as one run. ``probe=True`` infers both from the pixels
    (:func:`probe_strip`) instead, and refuses to mix inference with a hint;
    ``field_coverage`` is that probe's bar for a painted field.
    """
    band = rows or (0, strip.height)
    if any(not 0 <= value <= strip.height for value in band) or band[0] >= band[1]:
        raise ValueError(f"row band {band[0]}:{band[1]} outside a {strip.height}-row strip")
    if probe:
        if ink is not None or blank is not None:
            raise ValueError("probe=True infers ink and blank; pass neither")
        found = probe_strip(strip, rows=band, normalise=normalise,
                            field_coverage=field_coverage)
        ink, blank = found.ink, found.blank
    inked_indices = _ink_indices(ink, strip.background)
    blank = _blank_index(blank, strip.background, inked_indices)
    table = _normalised(normalise)
    runs = strip.ink_runs(rows=band, ink=ink, blank=blank)
    gaps = [runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1)]
    letter_gap = min(gaps) if gaps else None
    word_gaps = tuple(gap for gap in gaps if gap > (letter_gap or 0)) if gaps else ()
    pitches = [runs[i + 1][0] - runs[i][0] for i in range(len(runs) - 1)
               if gaps[i] == letter_gap]
    top, height, shades = _shape(strip, band, inked_indices, blank, normalise)
    ink_pixels = sum(
        1 for column in strip.columns for value in column[band[0]:band[1]]
        if _is_ink(table.get(value, value), strip.background, inked_indices, blank))
    return StripMetrics(
        width=strip.width,
        height=strip.height,
        band=band,
        start=runs[0][0] if runs else 0,
        end=runs[-1][1] if runs else 0,
        runs=len(runs),
        letter_gap=letter_gap,
        word_gaps=word_gaps,
        pitch=_plurality(pitches),
        ink_pixels=ink_pixels,
        top=top,
        glyph_height=height,
        shades=tuple(shades),
    )


@dataclass(frozen=True)
class StripFit:
    """The layout model that reproduced a strip, plus what the others said."""

    font: StripFont
    model: str
    space: int
    insets: tuple[tuple[str, int], ...]
    attempts: tuple[tuple[str, str], ...]
    inferred: StripProbe | None = None

    @property
    def params(self) -> dict[str, object]:
        return {"model": self.model, "space": self.space,
                "insets": dict(self.insets)}


def fit(strip: Strip, text: str, *, rows: tuple[int, int] | None = None,
        positions: tuple[int, ...] | None = None, max_pitch: int = 8,
        spaces: tuple[int, ...] = (2, 3, 4, 5),
        models: tuple[str, ...] = ("runs", "pitch", "proportional"),
        ink: int | Iterable[int] | None = None,
        blank: int | None = None,
        normalise: Mapping[int, int] | None = None,
        probe: bool = False,
        field_coverage: float = 0.9) -> StripFit:
    """Fit a baked line without being told which layout model it uses.

    Three models exist because real strips differ: one run per letter with
    proportional advances (:func:`build_font`), a monospaced grid
    (:func:`fit_pitch`), and a proportional line whose runs merge or whose
    cells are offset (:func:`fit_proportional`). Choosing between them by hand
    is trial and error, and the wrong guess fails with a message that names the
    wrong cause.

    This tries them in a fixed order and returns the first whose rendering
    reproduces every pixel *and* whose per-letter art is consistent. The word
    space and single-character insets of the proportional model are searched,
    so a new label needs a strip, a text and nothing else. When nothing fits,
    the error names what each model objected to instead of only the last one.

    ``probe=True`` additionally infers the drawing indices and the painted
    field from the pixels (:func:`probe_strip`), so a strip with a field behind
    its letters needs no palette knowledge either. The inference is kept in
    :attr:`StripFit.inferred` so a caller can print what was assumed;
    ``field_coverage`` is that probe's bar for a painted field.
    """
    attempts: list[tuple[str, str]] = []
    inferred: StripProbe | None = None
    if probe:
        if ink is not None or blank is not None:
            raise ValueError("probe=True infers ink and blank; pass neither")
        inferred = probe_strip(strip, rows=rows, normalise=normalise,
                               field_coverage=field_coverage)
        ink, blank = inferred.ink, inferred.blank

    def attempt(label: str, run) -> StripFit | None:
        try:
            font = run()
        except ValueError as exc:
            attempts.append((label, str(exc)))
            return None
        return StripFit(font=font, model=label.split(" ")[0], space=font.space,
                        insets=(), attempts=tuple(attempts), inferred=inferred)

    if "runs" in models:
        found = attempt("runs", lambda: build_font(strip, text, rows=rows,
                                                   positions=positions,
                                                   ink=ink, blank=blank,
                                                   normalise=normalise))
        if found:
            return found

    if "proportional" in models and positions is None:
        insets_variants = [()] + [(char,) for char in sorted(set(text) - {" "})]
        for space in spaces:
            for variant in insets_variants:
                insets = {char: 1 for char in variant}
                label = f"proportional space={space}" + (
                    f" insets={','.join(variant)}" if variant else "")
                found = attempt(label, lambda space=space, insets=insets:
                                fit_proportional(strip, text, rows=rows, space=space,
                                                 insets=insets, ink=ink, blank=blank,
                                                 normalise=normalise))
                if found:
                    return StripFit(font=found.font, model="proportional",
                                    space=found.space,
                                    insets=tuple(sorted(insets.items())),
                                    attempts=tuple(attempts), inferred=inferred)

    if "pitch" in models and positions is None:
        found = attempt("pitch", lambda: fit_pitch(strip, text, rows=rows,
                                                   max_pitch=max_pitch,
                                                   ink=ink, blank=blank,
                                                   normalise=normalise))
        if found:
            return found

    detail = []
    seen_models: set[str] = set()
    for label, error in attempts:
        model = label.split(" ")[0]
        if model in seen_models:
            continue
        seen_models.add(model)
        detail.append(f"{label}: {error}")
    raise ValueError(
        f"no layout model reproduces {text!r} on a {strip.width}x{strip.height} strip "
        f"({len(attempts)} attempts). Objections: {'; '.join(detail)}")


def reproduces(strip: Strip, font: StripFont, text: str,
               band: tuple[int, int],
               normalise: Mapping[int, int] | None = None) -> bool:
    """True when rendering ``text`` back reproduces the strip inside ``band``.

    The whole band is compared, not just the cells that were laid out: a
    candidate that starts too late leaves the original ink untouched and would
    otherwise look like a perfect match. Rows outside the band may hold a
    plaque frame, which this font does not own.
    """
    try:
        patch = render(font, text, width=strip.width, height=strip.height)
    except (KeyError, ValueError):
        return False
    table = _normalised(normalise)
    return all(patch[x][y] == table.get(strip.columns[x][y], strip.columns[x][y])
               for x in range(strip.width)
               for y in range(band[0], band[1]))


def render(font: StripFont, text: str, *, width: int | None = None,
           height: int | None = None, start: int | None = None) -> tuple[tuple[int, ...], ...]:
    """Lay out ``text`` as columns of palette indices, background-filled."""
    start = font.start if start is None else start
    missing = font.missing(text)
    if missing:
        raise KeyError(f"no glyph for {''.join(missing)!r}")
    needed = start + font.measure(text)
    width = needed if width is None else width
    height = font.top + font.height if height is None else height
    if needed > width:
        raise ValueError(f"text {text!r} needs {needed}px, strip is {width}px")

    columns = [[font.fill] * height for _ in range(width)]
    x = start
    for char in text:
        if char == " ":
            x += font.space
            continue
        glyph = font.glyphs[char]
        y0 = font.top + font.height - len(glyph.rows)
        for gy, row in enumerate(glyph.rows):
            y = y0 + gy
            if not 0 <= y < height:
                continue
            for gx, cell in enumerate(row):
                if cell == ".":
                    continue
                value = font.shade_at(y) if cell == "#" else int(cell, 16)
                columns[x + gx][y] = value
        x += glyph.advance
    return tuple(tuple(column) for column in columns)


def render_ascii(patch: tuple[tuple[int, ...], ...], background: int,
                 shades: tuple[int, ...] | None = None) -> str:
    """Debug view: ``#`` for the top shade, ``+`` lighter, ``-`` darker."""
    shades = shades or ()
    marks = {background: "."}
    for index, shade in enumerate(shades):
        marks.setdefault(shade, "#" if index == 0 else ("+" if index < len(shades) // 2 else "-"))
    height = len(patch[0]) if patch else 0
    return "\n".join("".join(marks.get(patch[x][y], "?") for x in range(len(patch)))
                     for y in range(height))


def guess_background(image) -> int:
    """Return the most common palette index of an indexed image.

    Scans and screenshots do not always use index 0 as their empty colour.
    Taking the mode is a heuristic, not a proof: a sheet that is mostly ink
    will guess wrongly, which is why the caller can still pass an explicit
    index to :func:`scan_strips`.
    """
    values = getattr(image, "pixels", None)
    if values is None:
        values = (image.at(x, y) for y in range(image.height) for x in range(image.width))
    counts: dict[int, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    if not counts:
        raise ValueError("cannot guess a background for an empty image")
    return max(counts, key=lambda value: counts[value])


def scan_strips(image, *, background: int = 0, min_height: int = 5,
                max_height: int | None = None, min_runs: int = 1,
                row_gap: int = 1) -> list[StripCandidate]:
    """Find tile-aligned bands of ink in an indexed image.

    ``image`` is anything with ``width``, ``height`` and ``at(x, y)``, such as
    :class:`glyphwerk.gfx.png.IndexedImage`. Rows with ink are grouped; a gap
    of at most ``row_gap`` blank rows stays inside one band so an umlaut dot
    does not become its own candidate. Every returned box is expanded to whole
    8 px tiles, because a strip can only be cut and written back tile-wise.

    The scan is a candidate finder, not a classifier. Call :func:`build_font`
    with the known text on a candidate to prove that it is a real strip.
    """
    if min_height < 1:
        raise ValueError("min_height must be at least 1 row")
    if max_height is not None and max_height < min_height:
        raise ValueError(f"max_height {max_height} is below min_height {min_height}")
    if min_runs < 1:
        raise ValueError("min_runs must be at least 1")
    if row_gap < 0:
        raise ValueError("row_gap must not be negative")
    width, height = image.width, image.height
    max_height = height if max_height is None else min(max_height, height)

    inked_rows = [y for y in range(height)
                  if any(image.at(x, y) != background for x in range(width))]
    bands: list[tuple[int, int]] = []
    for y in inked_rows:
        if bands and y - bands[-1][1] <= row_gap:
            bands[-1] = (bands[-1][0], y + 1)
        else:
            bands.append((y, y + 1))

    candidates: list[StripCandidate] = []
    for raw_top, raw_bottom in bands:
        if not min_height <= raw_bottom - raw_top <= max_height:
            continue
        inked_columns = [x for x in range(width)
                         if any(image.at(x, y) != background
                                for y in range(raw_top, raw_bottom))]
        if not inked_columns:
            continue
        x0 = max(0, (inked_columns[0] // TILE) * TILE)
        x1 = min(width, ((inked_columns[-1] // TILE) + 1) * TILE)
        y0 = max(0, (raw_top // TILE) * TILE)
        y1 = min(height, ((raw_bottom - 1) // TILE + 1) * TILE)
        runs = 0
        previous = False
        for x in range(x0, x1):
            inked = any(image.at(x, y) != background for y in range(y0, y1))
            if inked and not previous:
                runs += 1
            previous = inked
        if runs < min_runs:
            continue
        ink_pixels = sum(1 for x in range(x0, x1) for y in range(y0, y1)
                         if image.at(x, y) != background)
        candidates.append(StripCandidate(x0, y0, x1 - x0, y1 - y0, runs, ink_pixels))
    return candidates

