# Glyphwerk (GBA)

**Safety-first localization, version-porting, quality-gate, and deterministic QA-bot toolkit for Game Boy Advance (Gen-3 engine) ROM projects.**

> **Deutsch:** Siehe [README.de.md](README.de.md) für die vollständige deutsche Dokumentation.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)

---

## Why Glyphwerk?

Translating large GBA Gen-3 projects (vanilla FireRed/LeafGreen or expanded CFRU-based builds) quickly runs into subtle binary hazards that simple text injectors miss:
- **Accidental pointer retargeting inside LZ77 graphics or map borders** causing silent tile corruption
- **Table-base literals mistaken for text pointers** (`ldr rB, =sTable` + `lsls`/`adds`), breaking entire struct arrays
- **`libc strcpy` stopping on `0x00` (Gen-3 space)** when a translation shifts where the first space appears
- **Unaligned XSE script pointers (`loadpointer`, `msgbox`, `bufferstring`, `trainerbattle`)** missed by 4-byte-aligned scanners
- **Pixel-width box overflows** in 208 px dialog boxes or 230 px Pokédex frames
- **Painful version ports** when upstream releases a new base ROM build

Glyphwerk packages the **codec, profile-driven relocator, version-porting matcher, binary safety gates, LZ77 tile tools, and deterministic mGBA QA-bot router** into one zero-dependency MIT-licensed Python toolkit.

---

## Core Architecture

```
Translation JSON/CSV + Game Profile (profiles/*.json)
          │
          ▼
 ┌──────────────────────┐    ┌──────────────────────────┐
 │ glyphwerk.codec      │───▶│ glyphwerk.gates          │
 │ PCS codec + px width │    │ text_diff, terminology   │
 └──────────┬───────────┘    └──────────────────────────┘
            ▼
 ┌──────────────────────┐    ┌──────────────────────────┐
 │ glyphwerk.rom        │───▶│ glyphwerk.gates (binary) │
 │ in-place-first, pool │    │ gfx_pointers, strcpy,    │
 │ alloc, table_guard,  │    │ rom_header, secret_scan  │
 │ 4B + XSE ptrs, locks │    └──────────────────────────┘
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐    ┌──────────────────────────┐
 │ glyphwerk.porter     │    │ glyphwerk.bot            │
 │ anchor_match,        │    │ Flag-aware BFS router +  │
 │ dex_wrap, tables,    │    │ mGBA explorer.lua        │
 │ external flips BPS   │    └──────────────────────────┘
 └──────────────────────┘
```

## Quickstart (Zero Real ROMs Required)

```bash
pip install -e ".[dev]"

# Run all 10 synthetic unit & integration test suites
pytest -v

# Run the self-contained 64-KB synthetic ROM build + safety-gate demo
python examples/minimal_synthetic_demo/run_demo.py

# Encode/decode Gen-3 PCS strings & measure pixel widths from the CLI
glyphwerk encode "Pokéball-Größe\nZeile 2"
glyphwerk width "Hallo Welt!\nDas passt sauber." --max-px 208
glyphwerk secret-scan .
```

## Key Features
- **Zero-Dependency Gen-3 PCS Codec (`glyphwerk.codec.pcs`)**: Full EN/DE/FR/IT/ES character map, `FC` argument-length awareness, `FD`/`F7`/`F8`/`F9` tokens, `\p` vs `\pk\mn` protection, `[#HHHH]` lossless raw-byte roundtrip.
- **Pixel-Accurate Width Linter & Balanced Wrapper (`glyphwerk.codec.width`, `glyphwerk.porter.dex_wrap`)**: Uses BPRE advance widths + worst-case buffer expansion (`FD xx`), plus optimal balanced N-line wrapping (e.g. `<= 230 px` for Pokédex boxes).
- **In-Place-First Relocator with Graphic & Table Guards (`glyphwerk.rom`)**: Protects preceding `0xFF` terminators (`+2 B`), locks all referenced GBA BIOS `0x10` LZ77 streams (`graphic_lock_ranges`), detects Thumb `ldr`+`lsls`/`adds` table-base literals (`table_guard`), tracks both 4B-aligned and unaligned XSE script pointers, and supports fail-closed pointer lock lists.
- **Hard Binary Quality Gates (`glyphwerk.gates`)**:
  - `gfx_pointers`: zero retargeted pointer-like words inside LZ77 graphic blocks
  - `strcpy_safety`: Thumb `BL strcpy` literal-source scanner catching `0x00` space-length shifts
  - `rom_header`: zero modified pointers referencing `0x08000000..0x080001FF`
  - `text_diff` & `terminology`: control-code parity, `\ll` scroll typos, glued buffers, blocklist enforcement
  - `secret_scan`: prevents committing ROMs, saves, credentials, or local machine paths
- **External BPS Wrapper (`glyphwerk.porter.bps`)**: Calls user-installed `flips` externally without vendoring GPLv3 code.
- **Deterministic Bot Harness (`glyphwerk.bot`)**: Flag-aware BFS world router (`LiveFlags` + fail-closed verified script warps) + BPRE mGBA `explorer.lua`.

## FAQ

### Which languages and games?

**Games:** Glyphwerk is built for the Gen-3 GBA engine. It ships one complete profile, [`profiles/firered_bpre.json`](profiles/firered_bpre.json) (FireRed BPRE Rev 0), and a template for expanded 32 MB CFRU-style builds, [`profiles/cfru_template.json`](profiles/cfru_template.json), whose addresses you fill in for your own project. Other Gen-3 games need their own profile; none has been tested yet. The mGBA bot script (`explorer.lua`) defaults to FireRed RAM addresses; other addresses can be passed in (`BOT_WRAM`).

**What does not depend on the language:** pointer scanning (4-byte and unaligned XSE), free-space allocation, the binary gates (`gfx_pointers`, `rom_header`, the table guard) and version porting between base-ROM builds work on bytes and addresses, not on words.

**What depends on the language:** the character table and the glyph widths.
- The codec ([`glyphwerk/codec/pcs.py`](glyphwerk/codec/pcs.py)) has the Western Gen-3 character table built in (English, German, French, Italian, Spanish).
- Glyph widths come from [`glyphwerk/codec/font_widths_bpre.json`](glyphwerk/codec/font_widths_bpre.json) (FireRed's Western font). `FontWidths.load(path)` accepts another width file.
- The game profile ([schema](docs/GAME_PROFILE_SCHEMA.md)) records box sizes (`windows`) and worst-case buffer widths (`buffer_max_px`). The width linter takes the box limit as an argument (`max_line_px`, CLI `--max-px`).

**Japanese:** not supported today, and we have not tested a Japanese ROM. Japanese Gen-3 ROMs use their own character table and font. Support would need a Japanese character table, Japanese glyph widths, and a way to choose table and widths per profile (today the table is fixed in the codec).

**Contributions welcome:** if you want to add a profile for another game, region or language, please open an issue first and say which ROM (game code from the header at `0xAC`) it is for and where your offsets come from. Profiles contain offsets and sizes only: never attach ROMs, saves or dumped game text.

## Documentation
- [Architecture (EN)](docs/ARCHITECTURE.md) · [Architektur (DE)](docs/ARCHITECTURE.de.md)
- [Game Profile Schema](docs/GAME_PROFILE_SCHEMA.md)
- [Engineering Lessons Learned (DE/EN)](docs/ERKENNTNISSE.md)
- [Bot Harness Guide](docs/BOT_HARNESS.md)
- [Multi-Agent Review Workflow](docs/MULTI_AGENT_WORKFLOW.md)
- [Legal Notice](LEGAL_NOTICE.md)

## License
MIT — see [LICENSE](LICENSE) and [LEGAL_NOTICE.md](LEGAL_NOTICE.md).
