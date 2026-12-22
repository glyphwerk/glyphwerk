# Text Tour (`glyphwerk tour`)

`glyphwerk tour` collects script message box texts from a ROM, places a compact linear setup script into free space (located with `glyphwerk.rom.relocate.PoolAllocator`), and emits the existing bot-harness Lua header alongside a screenshot slot directory and a structured table.

```
glyphwerk tour build game.gba --profile profiles/firered_bpre.json --out-dir tour-out
glyphwerk tour delta old.gba new.gba --profile profiles/firered_bpre.json --out-dir tour-delta
```

- **`tour build`** scans the profile's `script_banks` (or the whole ROM if empty) for message box commands (`loadpointer <bank>, <ptr>` followed by `callstd <message-kind>`, and the single-pointer `msgbox_opcode <ptr>`), deduplicates targets, and writes a setup script that displays each text in sequence.
- **`tour delta OLD NEW`** uses the exact same pipeline and output format, but keeps only texts whose raw bytes differ from `OLD` (`modified`) or whose target offset was not present in `OLD` (`added`). If nothing changed, no setup script is written and the table contains zero rows.
- **Profile-driven.** All game-specific values live in the game profile: `tour.loadpointer_opcode`, `tour.loadpointer_bank`, `tour.msgbox_opcode`, `tour.callstd_opcode`, `tour.callstd_kind`, `tour.end_opcode`, `tour.window`, optional `tour.min_free_space_offset`, `script_banks`, `free_space`, `windows`, and `wram_bpre`. See [GAME_PROFILE_SCHEMA.md](GAME_PROFILE_SCHEMA.md).
- **Encoding & overflow.** Text is decoded and encoded through `glyphwerk.codec.pcs` and checked page-by-page against the selected profile window (including worst-case placeholders and reserves). Each row records `text_id`, `pointer`, `image` slot path (`slots/<text_id>.png`), `overflow` flag, pixel widths, and `change` status.
- **Outputs.** Inside `--out-dir`:
  - `tour.json`: full structured table and metadata
  - `tour.tsv`: flat tab-separated table (`text_id`, `pointer`, `image`, `overflow`, `max_line_px`, `line_count`, `change`, `text`)
  - `header.lua`: mGBA harness header from `glyphwerk.bot.harness`
  - `tour_plan.lua`: companion `BOT_TOUR` entry list for the emulator driver
  - `slots/`: screenshot slot directory referenced by the table
  - `tour.gba` (or `--out-rom`): copy of the input ROM containing the setup script in free space (omitted when zero texts are selected)

Input ROMs are only read and never modified in place.
