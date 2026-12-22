# Game Profile Schema (`schema_version: 1`)

All ROM-specific offsets live in JSON profiles under `profiles/`. Never hardcode project offsets in Python modules.

## Fields

| Field | Type | Required | Description |
|---|---|---:|---|
| `schema_version` | `int` | Yes | Must be `1`. |
| `profile_id` | `string` | Yes | Machine-readable profile identifier (e.g. `firered_bpre_rev0`). |
| `title` | `string` | No | Human-readable label. |
| `status` | `string` | No | `verified` (default for existing profiles) or `planning`. Mutation and native print gates reject planning profiles. |
| `character_table` | `string` | No | Inventory identifier. `gen3_pcs_western` is currently the implemented codec. |
| `pointer_kinds` | `array` | No | Expected families to survey: `aligned_4b`, `xse_script`, `thumb_literal`. These are not assertions about any given offset. |
| `rom_base_addr` | `hex/int` | No | GBA ROM bus mapping base (default `"0x08000000"`). |
| `rom_max_size` | `int` | No | Maximum ROM size in bytes (`16777216` for 16 MB, `33554432` for 32 MB). |
| `header_guard_end` | `hex/int` | No | End of protected GBA ROM header (default `"0x00000200"`). |
| `strcpy_addr` | `hex/int \| null` | No | ROM address of `libc strcpy` for `glyphwerk.gates.strcpy_safety`. |
| `font_widths_table` | `hex/int \| null` | No | Offset of font glyph advance widths table in base ROM. |
| `free_space.fill_byte` | `hex/int` | No | Free-space fill byte (default `"0xFF"`). |
| `free_space.min_run_bytes` | `int` | No | Minimum contiguous run length eligible for pool allocation (default `64`). |
| `free_space.terminator_guard_bytes` | `int` | No | Leading bytes skipped at the start of every `0xFF` run (default `2`, protects preceding string's `0xFF` terminator). |
| `free_space.reserved_ranges` | `[[hex, hex], ...]` | No | Explicit `[start, end)` intervals excluded from pool allocation. |
| `script_banks` | `[[hex, hex], ...]` | No | ROM `[start, end)` intervals scanned for unaligned XSE script text pointers. |
| `windows` | `object` | No | Named UI box specs: `{"max_line_px": int, "max_lines": int, "reserve_px": int, "placeholders": string}`. `reserve_px` (default 0) keeps pixels free in every line; `placeholders` names a set from `placeholders`. See [window reserves](#window-reserves-and-worst-case-placeholders). |
| `buffer_max_px` | `object` | No | Worst-case pixel expansion per buffer ID (`"FD01"`, `"FD06"`, `"default"`). |
| `placeholders` | `object` | No | Named sets of placeholder sizes per window type: `{"set": {"FD0F": {"max_chars": 10, "prefix_px": 30}}}`. Inside a window that uses the set, these sizes replace `buffer_max_px`. |
| `real_width` | `object` | No | Optional settings for `glyphwerk real-width`. See [real-width dialog gate](#real-width-dialog-gate). |
| `wram_bpre` | `object` | No | WRAM/SaveBlock addresses consumed by `glyphwerk/bot/explorer.lua`. |
| `tour` | `object` | No | Event script opcodes and window settings for `glyphwerk tour`: `loadpointer_opcode` (default `"0x0F"`), `loadpointer_bank` (default `"0x00"`), `msgbox_opcode` (default `"0x67"`), `callstd_opcode` (default `"0x09"`), `callstd_kind` (default `"0x04"`), `end_opcode` (default `"0x02"`), `window` (default `"msgbox_standard"`), `min_free_space_offset` (default `0`). |
| `rom_game_code` | `string` | No | 4-character game code from the ROM header at `0xAC` (e.g. `"BPRE"`). |
| `display.width_px`, `display.height_px`, `display.frame_rate_hz` | `int`, `int`, `float` | No | Screen size and refresh rate of the console (GBA: 240 × 160 at 59.7275 Hz). |

## Window reserves and worst-case placeholders

Placeholders such as `FDxx` are filled at runtime, and their meaning depends on the window: in battle messages the same code can stand for a nickname, a name with a wild or foe prefix, a move or an item. A line that fits with a short name can overflow with the longest one. A window can therefore name its own placeholder set and keep a reserve:

```json
{
  "windows": {
    "battle_message": {"max_line_px": 208, "max_lines": 2, "reserve_px": 4, "placeholders": "battle"}
  },
  "placeholders": {
    "battle": {
      "FD05": {"max_chars": 10, "char_px": 6},
      "FD0F": {"max_chars": 10, "char_px": 6, "prefix_px": 30},
      "FD14": {"max_px": 71},
      "FD16": {"max_px": 93, "reserve_px": 6}
    }
  }
}
```

- `max_chars`: length limit of the value (for example 10 characters for a nickname). The check counts every character as the widest glyph of the font, so the result is a true worst case. If players can only type part of the font (on a naming screen, for example), set `char_px` to the widest character they can enter.
- `max_px`: a measured maximum, for example the widest name in the game's own move table. When both are given, the larger one counts.
- `prefix_px`: the widest prefix the game puts in front of the value. Measure your translated prefixes with `glyphwerk width`.
- `reserve_px`: extra room for this placeholder. The window's `reserve_px` keeps room in every line instead.
- Codes that are not in the set fall back to `buffer_max_px`. List every code the window uses if field and battle codes mean different things.

`glyphwerk l10n check`, the review workshop and AI drafts measure every entry of such a window with these sizes, and they compare against `max_line_px - reserve_px`.

## Real-width dialog gate

The optional `real_width` object configures `glyphwerk real-width` without hardcoding project offsets in Python:

| Field | Type | Default | Description |
|---|---|---|---|
| `window` | `string \| null` | `null` | Default window name from `windows` (uses `max_line_px - reserve_px`). |
| `item_table_offset` | `hex/int \| null` | `null` | ROM offset of the item table used to resolve `buffer_item`. |
| `item_entry_size` | `int` | `44` | Byte stride of each item table entry. |
| `item_name_offset` | `int` | `0` | Byte offset of the inline name or name pointer within each entry. |
| `item_name_max_len` | `int` | `14` | Maximum inline name length in bytes (including `0xFF` terminator). |
| `item_count` | `int \| null` | `null` | Optional upper bound on item IDs (`0 < id < item_count`). |
| `item_name_pointer` | `bool \| "auto"` | `"auto"` | `true` for pointer-to-PCS names, `false` for inline PCS names, `"auto"` to detect valid ROM pointers first. |
| `buffer_opcodes.buffer_item` | `hex/int` | `"0x80"` | Opcode byte for buffering an item name (`<op> <slot> <u16 id>`). |
| `buffer_opcodes.buffer_string` | `hex/int` | `"0x85"` | Opcode byte for buffering a string pointer (`<op> <slot> <u32 ptr>`). |
| `buffer_opcodes.load_pointer` | `hex/int` | `"0x0F"` | Opcode byte for loading a dialog text pointer (`<op> 0x00 <u32 ptr>`). |
| `buffer_opcodes.callstd` | `hex/int` | `"0x09"` | Opcode byte expected immediately after a dialog `load_pointer`. |
| `buffer_opcodes.lookback_bytes` | `int` | `96` | Bytes scanned backward before each pointer slot for buffer writes. |

See [`docs/REAL_WIDTH_GATE.md`](REAL_WIDTH_GATE.md) for usage details.

Machine-specific settings (emulator path, runtime folder, start state, capture size) do not belong in a profile, which is public and describes the game. Pass them as environment variables instead.

See [`profiles/firered_bpre.json`](../profiles/firered_bpre.json) and [`profiles/cfru_template.json`](../profiles/cfru_template.json) for complete examples.

The [Emerald template](../profiles/emerald_bpee_template.json), the CFRU template and the [Radical Red 4.1 template](../profiles/radicalred_v41_template.json) are planning inputs. The Radical Red template shows the honest shape of a hack profile: the ROM header still says `BPRE`, so the structure is FireRed, but `strcpy`, the font table, the script banks and the windows stay empty or `null` until they are measured against a pinned base build. Before validating a derivative, pin its exact base hash in an operations file and confirm the font tables, window dimensions and reference classes against that build. The [Russian](../profiles/languages/ru.json) and [Simplified Chinese](../profiles/languages/zh-Hans.json) JSON examples are engineering plans. The Western codec does not automatically implement those fonts or encodings. See [planning new languages](LANGUAGE_PROFILES.md).
