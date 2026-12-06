# Baked strip fonts: reading a pixel label and writing a new one

Some labels are not text. They are pixels in a compressed tileset, shown by a
fixed run of tilemap entries, and no font or string table is involved. The
menu engine cannot re-typeset them, so a translation has to rewrite pixels —
and the two things that make that hard are finding the glyph grid and keeping
the original letterforms.

`glyphwerk.gfx.stripfont` turns the two hand-built Radical Red edits into a
reusable, testable step:

```python
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.stripfont import Strip, build_font, render

raw, consumed = decompress_lz77(rom, sheet_offset)
strip = Strip.from_tiles(raw, tiles, cols=12, background=background_index)
font = build_font(strip, "TRAINER CARD", rows=(4, 13))

patch = render(font, "TRAINERPASS", width=strip.width, height=strip.height)
edited = (strip.cleared(0, font.top, strip.width, font.height)  # clear the band
               .with_pixels(0, 0, patch))                      # blit ink only
block = edited.to_tiles(tiles, cols=12)
packed = compress_lz77(block)  # caller checks that it fits `consumed`
```

The module is pure data: no offsets, no compression, no file I/O. A caller that
already knows how to decompress a sheet and where the tilemap pulls its tiles
gets the pixel work for free.

## What it measures

`build_font` takes a strip and the English text that is currently on screen and
derives everything else:

| Property | How it is found |
| --- | --- |
| glyph runs | half-open column runs with a non-background pixel in the text band |
| pitch and gap | most common distance between neighbouring glyph starts / ends |
| word space | extra advance at a whitespace, minus the normal gap |
| glyph box | first and last inked row inside the band |
| row shades | most common ink colour per row of the box |
| per-glyph advance | measured start-to-start distance |
| glyph art | the inked cell, trailing blanks trimmed |

Two details matter in practice:

- **`rows=` is not optional for framed strips.** A horizontal border line spans
  every column, so without a band the whole strip looks like one glyph run. The
  band is the only thing the caller has to know that cannot be guessed.
- **Advances are per glyph, not one pitch.** Real strips drift by a pixel:
  a wide `T` can advance ten pixels where an `I` advances seven. Keeping the
  measured advance is what makes a re-render exact; forcing one pitch would
  shift everything after the first wide letter. The glyph art is the inked cell
  with trailing blanks trimmed, so art width and advance can differ.

If a strip is proportional in a way the runs cannot express — a decorative gap
in the middle of a logo, for example — pass `positions=[...]` with the left
edge of every non-space character. The module then harvests those cells and
never guesses a grid.

## What it refuses

Guessing is the failure mode this module exists to prevent, so it raises
instead:

- a different number of glyph runs than letters (a merged or proportional
  strip);
- two occurrences of the same letter with different pixels or advances
  (kerning, or a second style); one advance is stored per letter;
- pixels outside the 4bpp range;
- a target text with a character that has no glyph (`StripFont.missing`);
- a target text wider than the strip.

`render` also never invents a letterform. A language that needs `Ä`, `Ü`, `ß`
or a letter the source strip never used must supply that glyph explicitly.
`#` in a glyph means "the shade of this absolute row", so a glyph can extend
above the box (umlaut dots) or below it (descenders) on the same baseline.

## How it was validated

- Two real strips: a 96x8 title line (12 tiles, 5-row shaded glyphs) and a
  96x16 card caption (24 tiles across two rows, 9-row glyphs). Both are cut
  from a 32 MB FireRed-engine hack.
- For the card caption, `build_font` reproduces the English band
  **byte-identically**, including its per-glyph advances and its two-colour
  highlights. That is the check that the model matches the data instead of
  merely looking plausible.
- Twenty-three unit tests build synthetic strips and sheets from made-up
  glyphs: they assert the inferred space, box, shades and per-glyph advances,
  that repainting the same text is byte-identical, that a wide `T` keeps its
  ten-pixel advance next to an eight-pixel `A`, that a decorative gap can be
  passed as explicit positions, that new text and word spaces land on the right
  pixels, that an umlaut above the box takes the top shade, that the scan
  returns tile-aligned bands and keeps a detached dot with its base, and that
  every refusal above fires.

Nothing in the repository contains game graphics; the tests generate their
tiles and glyphs.

## Limits

- Fixed-height glyphs per font, one baseline. Multi-line labels need one strip
  per line or a taller box plus explicit positions.
- No glyph synthesis and no kerning. Both are deliberate: a wrong letter is
  worse than a reported gap.
- 4bpp only, the format of the strips this was built for. 8bpp would need a
  wider pixel accessor, not a new model.
- The caller still owns the ROM-level guards: pointer check, stream capacity,
  free-space scan and the native screenshot proof.

## Command line

The harvester is reachable without writing a script:

```sh
glyphwerk gfx stripfont \
  --png sheet.png --box 64,8,152,16 \
  --text "DRUCKE START" --new-text "DRUECKE START" \
  --rows 2:12 --out sheet_de.png
```

`sheet.png` is an indexed PNG that already contains the strip. `--box` is the
strip rectangle, `--rows` narrows the scan to the ink band when the strip has a
frame or shadow line, and `--positions` accepts explicit glyph edges for a
proportional strip. The command prints the inferred box, shades, space and
advance and refuses to draw when a glyph is missing or the new text does not
fit. When `--new-text` is omitted it repaints the known text, which is the
cheap proof that the harvested font is byte-exact.

### Finding a strip first

When the box is not known yet, `stripfont-scan` lists tile-aligned ink bands:

```sh
glyphwerk gfx stripfont-scan --png atlas.png --auto-background \
  --min-runs 2 --report scan.json
```

It groups rows that contain ink; one blank row stays inside a band, so an
umlaut dot is not split off. Every box is expanded to whole 8x8 tiles because
a strip can only be cut and written back tile-wise, and each candidate reports
its width, height, separated ink runs, ink pixels and fill. \`--background\`
names the empty index explicitly; \`--auto-background\` uses the most common
index instead. \`--min-height\`, \`--max-height\`, \`--min-runs\` and
\`--row-gap\` tune the filter.

The scan is a candidate finder, not a classifier: a frame, a gradient or a logo
can produce the same ink pattern. The proof is still the next step — run
`stripfont` with the known English text and check that the band is reproduced
byte-exactly. Only then is the box a real strip font.

### Many strips at once

A graphics pass is usually dozens of labels, not one. Write a manifest and let
the batch driver validate everything before it writes a single file:

```json
{"jobs": [
  {"png": "title.png", "box": "64,8,152,16", "text": "DRUCKE START",
   "new_text": "DRUECKE START", "rows": "2:12", "out": "title_de.png"},
  {"png": "card.png", "box": "0,0,96,8", "text": "PRESS START"}
]}
```

```sh
glyphwerk gfx stripfont-batch --manifest labels.json --report report.json
```

Relative paths resolve against the manifest, `out` defaults to `<name>_de.png`
next to the source, and `--dry-run` reports without writing. A missing glyph or
an over-wide replacement aborts the whole batch, so an interrupted run never
leaves half-updated sheets. The report lists the inferred box, shades, word
space and advance for every strip.
