# Asset QA demo: a graphics bug a normal build does not notice

A ROM hack that repaints graphics can break a graphic it never meant to touch, and every usual check still passes. This demo reproduces that bug class on fully synthetic data and shows how the asset diff (`glyphwerk.gfx.assetdiff`) catches it.

```bash
pip install -e .
python examples/asset_qa_demo/run_demo.py --out asset_qa_demo_out
```

No ROM is needed, and none is read or written. The script draws its own block-letter sign and icons into a 64 KiB image. The image uses GBA addressing: pointers are `0x08xxxxxx` words and graphics are BIOS LZ77 (type `0x10`) streams. It is not bootable and has no header.

## The setup

| Graphic | Size | Referenced by |
|---|---|---|
| title sign `PLAY` | 64×16 px, 16 tiles | one pointer (title screen) |
| badge icons | 32×8 px, 4 tiles | two pointers (title and pause screen) |
| menu bar | 64×8 px, 8 tiles | one pointer |

The three compressed streams sit back to back, the way packed graphics often do. Everything from `0x8000` on is `0xFF` free space.

The job: translate the sign to `SPIELEN`. The German sign has more ink, so it compresses to **174 bytes** instead of **132**. It no longer fits its old slot.

## Two patchers, one bug

- **Careful patcher:**
  1. Sees that the new stream is larger than the slot.
  2. Writes it to free space.
  3. Rewrites the one pointer the job lists.
- **Careless patcher:** writes the 174 bytes in place. The 42 extra bytes land on the start of the next stream, the badge icons, including their LZ77 header.

## What a normal build checks

Both builds pass all three checks:

| Check | careful | careless |
|---|---|---|
| File size unchanged | pass | pass |
| The sign decodes to exactly the pixels the job asked for | pass | pass |
| `gfx_pointers` gate: no pointer-like word inside a graphic was retargeted | pass | pass |

The patcher only re-reads what it wrote, and the gate only looks for retargeted pointers inside graphics. Nothing re-reads the badge icons. In the game, both the title screen and the pause menu would show garbage where the badges were.

## What the asset diff checks

The asset diff runs on the base image and each build. It reads every 4-byte aligned word that points at a valid LZ77 stream (a *pointer site*), decodes the stream, and compares what each site resolves to in both builds:

```bash
python -m glyphwerk.gfx.assetdiff --base base.bin --other careless.bin \
    --strict --expect-change 0x1000 --out assetdiff_careless.json
```

The demo prints:

```
English sign: 132 bytes in its slot; German sign: 174 bytes compressed
careful   build: normal checks pass, asset diff pass  counts={'identical': 3, 'moved': 0, 'repainted': 1, 'rewritten': 0, 'dropped': 0, 'added': 0}
careless  build: normal checks pass, asset diff FAIL  counts={'identical': 1, 'moved': 0, 'repainted': 0, 'rewritten': 1, 'dropped': 2, 'added': 0}
asset diff names: dropped sites 0x204, 0x20c; undeclared changes -
DEMO GREEN
```

How to read the counts:

- **careful:** the sign's site is `repainted` (new offset, new pixels). That change is declared with `--expect-change`. The other three sites are `identical`.
- **careless:** the sign's site is `rewritten` (same offset, new pixels), which is also declared. Both badge sites are `dropped`, because they no longer resolve to a valid graphic. A lost graphic always fails, `--strict` or not.

`--strict` covers the quieter case: a neighbour that still decodes, but to different pixels. Every payload change whose base offset is not listed with `--expect-change` fails, so "this job only touched the sign" becomes a checked claim instead of a hope.

## Output files

| File | Content |
|---|---|
| `base.bin`, `careful.bin`, `careless.bin` | the three synthetic images |
| `assetdiff_careful.json`, `assetdiff_careless.json` | full asset-diff reports (offsets, sizes and hashes only) |
| `summary.json` | layout, sizes and the result of every check |
| `title_en.png`, `title_de.png`, `badges_base.png` | 4× previews of the synthetic graphics |

`tests/test_asset_qa_demo.py` runs the demo in CI and asserts the result shown above, so this page cannot silently drift from the code.

## Using it on your own build

```bash
python -m glyphwerk.gfx.assetdiff --base original.gba --other patched.gba \
    --strict --expect-change <offset of each graphic your job repaints>
```

The report contains offsets, sizes and SHA-256 hashes only, never pixels or ROM bytes. That makes it safe to attach to a public issue or progress report. The `gfx inventory` section of [GRAPHICS.md](GRAPHICS.md) counts the referenced graphics the same way.
