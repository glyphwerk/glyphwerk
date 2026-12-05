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
| `pointers` | ROM offsets of pointers to this asset; `describe` checks that they still point here. |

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
- the recompressed data does not fit where the original was stored, plus free `capacity`. Moving data elsewhere needs relocation and a pointer update, which this tool deliberately does not do.

If the pixels did not change, import writes nothing, even when another compressor packed the original differently. Glyphwerk's LZ77 writer is VRAM-safe; on a real FireRed-engine ROM it reproduced a 1,501-byte compressed block byte for byte, and a one-pixel edit fit into the block's 3 bytes of alignment padding (`capacity`) without touching the next block.

The result is an operations file with `input_sha256`, `output_sha256` and byte-guarded `ops`, the same format as every other Glyphwerk change. It goes through `glyphwerk operations` and the release gates like any text change.

Only indexed PNGs are read (colour type 3, 1/2/4/8 bit). An image saved as RGB is refused instead of being guessed back into palette indices.

## 3. Labels in the game font

```bash
glyphwerk gfx label --png bag_caption.png --font-sheet font_sheet.png --cell 16x16 \
  --text "BEUTEL" --box 4,2,56,12 --align center --map 1:3,2:4 --out bag_caption.png
```

- **Font sheet:** an indexed PNG with one glyph per cell in PCS byte order, 16 cells per row (cell `0xBB` is `A`). Export it once from your ROM or decomp project. Index `--sheet-background` (default 0) is transparent.
- **Widths:** each glyph advances by the game's width table (`--font-widths`, FireRed by default), so spacing matches the game.
- **Colours:** `--map` maps sheet indices to the image's palette indices, for example text and shadow.
- **Box:** cleared to `--background` first (or `--keep-background`). Text that is wider than the box, characters missing from the font, and control codes are refused.

Then `gfx import` as above. A caption change becomes three commands, with no drawing.

## Tests

All tests use generated tiles, palettes and glyphs (`tests/test_gfx_automation.py`). No game graphics are in the repository.
