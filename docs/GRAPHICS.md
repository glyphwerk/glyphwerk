# Graphics: manifest, PNG round trip and labels in the game font

Text inside graphics (menu captions, title screens, signs) is where translations usually get stuck: someone has to find the bytes, decompress them, edit tiles and put them back without breaking anything. Glyphwerk does the byte work and refuses anything it cannot write safely.

```
ROM ──export──▶ caption.png ──artist edits (indexed mode)──▶ caption.png ──import──▶ ops.json ──operations──▶ ROM
                     │
                     └──label: set "BEUTEL" in the game font──▶ caption.png
```

## 1. Manifest

One JSON file per project lists the graphics you localise. It holds offsets and hashes only, never the graphics themselves.

```json
{"schema_version": 1, "rom_sha256": "<sha256 of the base ROM>", "assets": [
  {"name": "bag_caption", "offset": "0x1A2B3C", "compression": "lz77", "bpp": 4,
   "width_tiles": 8, "height_tiles": 2, "palette_offset": "0x1A3000", "capacity": 320,
   "source_sha256": "<from gfx describe>", "pointers": ["0x0801234"]}
]}
```

| Field | Meaning |
|---|---|
| `offset` | Where the tile data starts. |
| `compression` | `null` (raw tiles) or `"lz77"` (GBA BIOS type 0x10, written VRAM-safe). |
| `bpp`, `width_tiles`, `height_tiles` | 4 or 8 bits per pixel; size in 8x8 tiles, stored row by row. |
| `palette_offset` | Optional BGR555 palette (16 colours for 4bpp, 256 for 8bpp). Without it, the PNG gets a grey ramp. |
| `capacity` | Optional: bytes usable at `offset`. A recompressed block may grow into the space after it only if that space is all `00` or all `FF`. |
| `source_sha256` | SHA-256 of the stored bytes. Export and import refuse a ROM whose bytes differ. |
| `pointers` | ROM offsets of pointers to this asset; `describe` checks that they still point here. Needed for relocation. |
| `runtime_indices` | Optional: palette indices the game recolours at runtime, such as lit windows at night (day/night systems) or animated water. Import refuses edits that move pixels onto these indices; pixels that already used them may stay. |

```bash
glyphwerk gfx describe --rom base.gba --manifest gfx.json
```

`describe` measures `stored_bytes` and `source_sha256` for each asset and checks the pointers. Copy the hashes into the manifest to pin it.

## 2. Export, edit, import

```bash
glyphwerk gfx export --rom base.gba --manifest gfx.json --name bag_caption --out bag_caption.png
# edit in Aseprite, GIMP or Photoshop in indexed mode; keep the palette
glyphwerk gfx import --rom base.gba --manifest gfx.json --name bag_caption --png bag_caption.png --out bag_caption.ops.json
glyphwerk operations --base base.gba --operations bag_caption.ops.json --out patched.gba
```

Import writes nothing when:

- the image size differs from the asset,
- the palette was changed (edit pixels, not colours) or a pixel uses an index the format does not have (above 15 in 4bpp),
- the ROM bytes do not match `source_sha256`,
- an edited pixel now uses one of the asset's `runtime_indices`,
- the recompressed data does not fit where the original was stored, plus free `capacity`, and no `--relocate-to` was given.

### Relocation

`--relocate-to 0x1632920` moves a grown LZ77 block to free space and rewrites every pointer listed in the manifest. The target must be 4-byte aligned and all `FF`, with 16 bytes of `FF` before and after the block. The old block is left untouched, so anything that still reads it keeps working. Check the target with your project's free-space and pointer scan first: no table or code pointer may point into it.

### Why `runtime_indices` exists

A translated shop sign looked right by day and turned yellow at night. Its letters used the palette index that the day/night system swaps for lit Pokémon Center windows. Nothing in the tile data was wrong; only the index choice was. In CFRU-based ROMs those indices are listed in the day/night table (`gSpecificTilesetFades`: tileset, palette, indices); put them into `runtime_indices` and the mistake cannot be imported again.

If the pixels did not change, import writes nothing, even when another compressor packed the original differently. Glyphwerk's LZ77 writer is VRAM-safe; on a real FireRed-engine ROM it reproduced a 1,501-byte compressed block byte for byte, and a one-pixel edit fit into the block's 3 bytes of alignment padding (`capacity`) without touching the next block.

The result is an operations file with `input_sha256`, `output_sha256` and byte-guarded `ops`, the same format as every other Glyphwerk change. It goes through `glyphwerk operations` and the release gates like any text change.

Only indexed PNGs are read (colour type 3, 1/2/4/8 bit). An image saved as RGB is refused instead of being guessed back into palette indices.

## 3. Labels in the game font

This section needs the font sheet and width table. A label baked into a strip
with no font behind it is handled by
[baked strip fonts](STRIP_FONTS.md) instead.

```bash
glyphwerk gfx label --png bag_caption.png --font-sheet font_sheet.png --cell 16x16 \
  --text "BEUTEL" --box 4,2,56,12 --align center --map 1:3,2:4 --out bag_caption.png
```

- **Font sheet:** an indexed PNG with one glyph per cell in PCS byte order, 16 cells per row (cell `0xBB` is `A`). Export it once from your ROM or decomp project. Index `--sheet-background` (default 0) is transparent.
- **Widths:** each glyph advances by the game's width table (`--font-widths`, FireRed by default), so spacing matches the game.
- **Colours:** `--map` maps sheet indices to the image's palette indices, for example text and shadow.
- **Box:** cleared to `--background` first (or `--keep-background`). Text that is wider than the box, characters missing from the font, and control codes are refused.

Then `gfx import` as above. A caption change becomes three commands, with no drawing.

## 4. Inventory: what a graphics pass has to cover

"Every graphic is checked" is only true against a counted list. `gfx inventory` builds that list from the ROM itself:

```
glyphwerk gfx inventory --rom game.gba --window 256:32768 --out inventory.json
```

It scans every 4-byte aligned word, keeps the targets that validate as a GBA BIOS type-0x10 LZ77 stream, counts the pointer sites per stream and skips words inside a compressed payload (they are pixels, not pointers, even when they look like one).

`--window MIN:MAX` takes the size range a renderer or OCR pass actually covered and reports the gap: how many streams fell outside it, and how many of those are at least `--min-tiles` 8x8 tiles large - the ones that could hold a word.

The report holds offsets, sizes and pointer counts only, never ROM bytes or pixels, so it can be published next to a progress report.

```
{"referenced_lz77_assets": 10010, "pointer_sites": 12397,
 "size_buckets": {"<=512B": 5577, "<=4KiB": 4260, "<=16KiB": 170, ">16KiB": 3},
 "window": {"min_bytes": 256, "max_bytes": 32768, "covered": 5214,
            "outside": 4796, "outside_with_word_area": 447, "complete": false}}
```

A window that reports `"complete": true` means every referenced stream was inside it. It does not mean the streams contain readable text: OCR reads rendered glyph shapes, so a tileset or sprite sheet counts as "no layout text", not as "no text at all".

## 5. Labels baked into a compressed ROM sheet

Some menus draw a word as a fixed run of 4 bpp tiles inside an LZ77 sheet: no
string, no tilemap entry you can retarget, just pixels. `gfx sheet-label` edits
those without a script per label.

```json
{"schema_version": 1, "rom_sha256": "<sha256 of the input ROM>",
 "jobs": [{
   "name": "title_start", "sheet": "0xEAE0B4", "tiles": [21,22,23,24,25,26,53,54,55,56,57,58],
   "cols": 12, "source_sha256": "<sha256 of those tiles>", "pointers": ["0x78AB0"],
   "background": 6, "clear_rows": [0,7], "keep_rows": [1,7],
   "text": "PRESS START", "new_text": "DRÜCKE START",
   "glyphs": {"D": ["######.","##...##","##...##","##...##","######."],
              "Ü": [".#...#.",".......","##...##","##...##","##...##","##...##",".#####."]}}]}
```

```bash
glyphwerk gfx sheet-label --rom base.gba --job labels/title_start.json \
  --out-rom patched.gba --report label_report.json
```

- **Tiles and `cols`:** the run the screen shows, in tilemap order. The block is
  cut, repainted and written back as whole tiles, so no pixel outside the run
  can change.
- **`text`** is the English that is visible there. The font is measured from
  those pixels (box, pitch, word space, shades); `glyphs` supply the letterforms
  German needs but English never had. A strip with an outline or shadow row
  cannot be split into glyph runs, so it passes `font`
  (`{"top","height","shades","space","start"}`) plus every glyph instead.
- **Painting:** `clear_rows`/`clear_cols` say which rectangle is repainted;
  `keep_rows` protects a border that runs through the text band. Defaults are
  the measured text box, so a frame outside the band is never touched.
  `align: "center"` centres the line in `clear_cols` instead of starting at
  `start`. `clear: "ink"` repaints only pixels of the old letterforms (the
  font's shades plus every index found in the measured old art, so a fixed
  highlight index cannot survive as a ghost), which
  keeps a plaque's rounded corners and any scenery colour inside the box while
  a longer word may still grow over the background.
- **Shared letterforms:** `font` and `glyphs` at the top level are defaults for
  every job, because many plaques share one font and copied tables drift apart.
  A job field still overrides the default.
- **Safety:** `source_sha256` pins the original pixels, `pointers` check that the
  sheet is still addressed where the job expects. Both refuse a wrong ROM or a
  second run.
- **Fit:** the repainted sheet is recompressed and must fit in its old space.
  With `relocate` it may move into verified free `FF` space; only the job's
  listed `pointers` are rewritten, an unlisted aligned word that still
  addresses the old block fails the job by name, and the old block stays. The
  report names the new offset and the rewritten sites. All jobs on one sheet are painted before that sheet is
  compressed and placed **once**, so a label that shrinks the stream cannot
  make a later label look too big for a sheet whose final stream still fits.
  A growing sheet names every job that forgot `relocate`.
- **Chain:** repeat `--job` to apply several files in order. Every file pins the
  same input ROM; the intermediate pixels come from the previous job.

### Letterforms the sheet does not have

A sheet only contains the letters its English words use. The PC atlas in the
case study has `CANCEL`, `CLOSE` and `CLOSE BOX`, so German cannot spell
`SCHLIESSEN` there: `H` and `I` are missing. `gfx harvest-glyphs` measures
another strip of the same baked font and writes the fragment a job pastes into
`glyphs`:

```json
{"jobs": [{"name": "pc_close", "sheet": "0xE9C438", "tiles": [88,89,96,97],
           "cols": 2, "text": "CLOSE BOX", "new_text": "BOX ZU"}]}
```

```bash
glyphwerk gfx harvest-glyphs --rom base.gba --job donors/pokedex_ht.json \
  --letters HI --out glyphs_hi.json
```

- A donor is trusted only when its own visible English is reproduced pixel for
  pixel from the pixels it measured, so a borrowed glyph is a measurement, not
  a drawing.
- Two donors may not disagree about a letter's art; the widest advance wins,
  because a trailing glyph can only be measured with the minimum gap.
- A letter that no donor has is named and the command fails, instead of
  producing a blank cell.

Measured on the private Radical Red 4.1 build: three labels that each had a
hand-written script (`TRAINER CARD`→`TRAINERPASS`, `PRESS START`→`DRÜCKE START`,
`BADGES`→`ORDEN`) reproduce the scripts' ROM byte for byte from three job files,
including the relocation of the badge sheet that the script used to compute.
`tests/test_gfx_sheet.py` covers the same paths on generated tiles.

### Whole-screen baked text

A whole background is two LZ77 streams: one tile block and one 32x32 tilemap.
`python -m glyphwerk.gfx.screen` (not a `glyphwerk gfx` action yet) decodes both, measures
each line against its English text, replays the harvested alphabet, and
recomposes only the cells whose 8x8 pattern changed. The job pins the decoded
256x256 image by SHA-256, so a different English screen is refused instead of
repainted blindly.

A stream that grows only moves when the job sets `relocate: true` **and** lists
the pointer sites in `sheet_pointers` / `map_pointers`. Exactly those words are
rewritten; an aligned word outside the list that still points at the old block
fails the build by name. The report's `rewritten` field names the sites. Tile
indices stop at `0x3FF`: the next bit is the x-flip, so a full screen cannot
silently turn a tile into a mirrored one.

### Measure a baked line before translating it

A label whose text nobody has transcribed yet used to start with hand
measurement: where the line starts, how wide the letter gap is, which gaps are
word spaces, how tall the letters are. `glyphwerk.gfx.stripfont.inspect_strip`
reads those numbers from pixels alone, and `glyphwerk gfx stripfont-metrics`
prints them:

```bash
glyphwerk gfx stripfont-metrics --png sheet.png --box 0,0,616,8 [--rows 1:7]
{"start": 17, "runs": 71, "letter_gap": 1, "word_gaps": [4,4], "pitch": null,
 "top": 1, "glyph_height": 6, "shades": [15,9], "word_space": 3, "...": "..."}
```

`word_space` is the first word gap minus the letter gap, so it is directly the
`space` a recipe needs. `pitch` stays `null` when the gaps do not decide it,
which is the honest answer for a proportional line.

A sheet may paint a field behind the letters (the 616x8 copyright ribbon uses
palette 1 behind white ink). Then "everything but the background" cannot tell
field from letters, so `--ink` names the palette indices that draw:

```bash
glyphwerk gfx stripfont-metrics --png ribbon.png --box 0,0,616,8 --ink 15,9,13
{"start": 17, "runs": 102, "letter_gap": 1, "word_gaps": [4,4,...], "pitch": null,
 "top": 0, "glyph_height": 8, "shades": [15,...], "word_space": 3, ...}
```

Those are the two numbers the copyright recipe used to carry by hand: the line
starts at column 17, the word space is 3. Without `--ink` the same strip
measures as one run and the shade census ties instead of guessing.

`--blank 1` names the one index that is the painted field rather than the ink.
That is all a repaint needs to know: the harvested font keeps `blank` and fills
every empty cell with the field (`StripFont.fill`) instead of the background.
`--normalise 13:15` folds palette aliases that mean one colour, so a single
dimmed white pixel does not read as a second style and make the fit refuse.

Both together explain the whole German copyright sentence from its own pixels:

```bash
glyphwerk gfx stripfont-metrics --png ribbon.png --box 0,0,616,8 --ink 15,9,13 --blank 1
# start 17, 65 runs for 65 letters, letter gap 1, word space 3
glyphwerk gfx stripfont-fit --png ribbon.png --box 0,0,616,8 --ink 15,9,13 --blank 1 \
  --text "Alle Rechte an Spiel, Geschichte, Melodien und Programm, vorbehalten durch"
# model proportional, space 3, insets [(',', 1)], 25 glyphs, 348 text columns reproduced
```

The 348 columns are the sentence up to the last letter; the bold names behind
it are a second style and stay outside the measured box.

`glyphwerk.gfx.stripfont.fit` then removes the guess between the three layout
models: it tries one run per letter (`build_font`), a proportional line
(`fit_proportional`, with the word space and single-character insets searched)
and a monospaced grid (`fit_pitch`), and returns the first model whose
rendering reproduces every pixel and whose per-letter art is consistent. A
failure names what each model objected to instead of only the last one.

```bash
glyphwerk gfx stripfont-fit --png sheet.png --box 0,0,616,8 \
  --text "All Right, including the copyrights of Game, Scenario,"
```

Blank columns between two cells belong to neither the advance nor the space,
so more than one parameter set can reproduce the same pixels. `fit` returns the
first match in search order, reports the space and insets it used, and keeps
every refusal in `attempts`; pass `--fit-spaces` when the measured `word_space`
should win over the default `2,3,4,5`.

### Infer ink and field instead of naming them

`--ink` and `--blank` are knowledge about a sheet that a new ribbon does not
come with. `probe_strip` reads them from the pixels: the field is the one
non-background index that runs through *every* row of the band and covers at
least `field_coverage` of the columns (default 0.9), the ink is everything else
that appears. Indices that span the full height but too few columns are kept as
`rejected` with their count, so a full-height shadow column explains itself
instead of looking like a missing field.

```bash
glyphwerk gfx stripfont-probe --png ribbon.png --box 0,0,616,8
{"blank": 1, "ink": [9, 15], "field_columns": 608, "columns": 616,
 "rejected": [{"index": 9, "why": "every row but only 149 of 616 columns"}],
 "runs": 110, "start": 17, "letter_gap": 1, "word_space": 3, "pitch": 5}
```

The probe is a measurement, not a guess: when two indices both reach the
coverage bar it refuses to pick one and asks for `--blank`, and lowering
`--field-coverage` is the explicit way to say that a half-width band is a field.
`--field-coverage` applies wherever the probe runs: on `stripfont-probe` itself
and on `--probe` for `stripfont-metrics` and `stripfont-fit`, which use the same
inference and refuse to be combined with `--ink`/`--blank`; `fit` reports what
it assumed in `inferred`.

On the shipped German 616x8 copyright ribbon this needs no palette argument at
all: 616 columns, field 1 over 608 of them, ink 9 and 15, and
`fit --text "Alle Rechte an Spiel, …" --probe` returns the same proportional
model, space 3 and comma inset the hand-measured recipe carried, with every
pixel of the 348-column sentence reproduced. On the English ribbon the probe
finds the same field and ink; `fit` still refuses it, because that line kerns
(`t` is 6 and 5 px wide in different places) and no single advance per letter can
reproduce it.

## Tests

All tests use generated tiles, palettes and glyphs (`tests/test_gfx_automation.py`, `tests/test_gfx_sheet.py`). No game graphics are in the repository.
