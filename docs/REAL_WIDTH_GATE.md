# Real-Width Dialog Gate

`glyphwerk real-width` is a hard quality gate that checks live script dialogs
against the pixel width of their dialog window using the actual resolved names
from the ROM.

Fixed worst-case placeholder estimates often work well for player names or short
species names, but item names and buffered labels can be significantly wider.
This gate scans backward from each script text pointer slot for `buffer_item`
and `buffer_string` commands, reads the referenced bytes from the ROM, measures
their exact advance width with `FontWidths`, and substitutes those exact widths
when measuring dialog lines.

Every visual line of every checked dialog is measured, including lines that do
not contain any buffer placeholder. Only a line that contains a buffer
placeholder whose runtime value could not be resolved is skipped so it does not
cause false positives.

## CLI Usage

```bash
glyphwerk real-width <rom.gba> --profile profiles/example.json
```

Options:

- `--window <name>`: Window name from `profile.windows` (overrides `profile.real_width.window`).
- `--max-px <int>`: Explicit maximum line width in pixels (overrides the window limit).
- `--item-table <hex>`: Override `real_width.item_table_offset`.
- `--item-entry-size <int>`: Override `real_width.item_entry_size`.
- `--item-name-offset <int>`: Override `real_width.item_name_offset`.
- `--item-name-max-len <int>`: Override `real_width.item_name_max_len`.
- `--item-count <int>`: Override `real_width.item_count`.
- `--font-widths <path>`: Custom font advance-width JSON file.
- `--base-rom <path>`: Optional base ROM. When provided, only dialogs whose pointer, text bytes, or resolved buffer bytes changed are checked.
- `--format text|json`: Output format (default: `text`).

Exit codes:

- `0`: GREEN (no line exceeds `max_px`).
- `1`: RED (one or more lines exceed `max_px`).
- `2`: Configuration or I/O error.

## Profile Configuration

Add an optional `real_width` block to a game profile JSON. See
[`docs/GAME_PROFILE_SCHEMA.md`](GAME_PROFILE_SCHEMA.md#real-width-dialog-gate)
for the full field reference.

```json
{
  "windows": {
    "msgbox_standard": {"max_line_px": 208, "max_lines": 2}
  },
  "real_width": {
    "window": "msgbox_standard",
    "item_table_offset": "0x00800000",
    "item_entry_size": 44,
    "item_name_offset": 0,
    "item_name_max_len": 14,
    "item_count": 800,
    "item_name_pointer": "auto",
    "buffer_opcodes": {
      "buffer_item": "0x80",
      "buffer_string": "0x85",
      "load_pointer": "0x0F",
      "callstd": "0x09",
      "lookback_bytes": 96
    }
  }
}
```

## Resolution Rules

1. Script dialog candidates are discovered via `glyphwerk.extract.discover_pointer_targets`
   (restricted to `profile.script_banks` when non-empty). Custom `load_pointer`
   opcodes are also scanned directly.
2. A site is checked when it matches `load_pointer 0x00 <ptr>` followed by
   `callstd`, or when at least one buffer placeholder in the target text
   resolves to a name in the preceding lookback window.
3. Within `lookback_bytes` before the pointer slot, `buffer_item` (`<op> <slot> <u16 id>`)
   and `buffer_string` (`<op> <slot> <u32 ptr>`) writes are tracked for slots
   `0..2` (`FD02..FD04`). The last write for a given slot wins.
4. For `item_name_pointer: "auto"`, a 4-byte field pointing inside the ROM
   address space and decoding as valid PCS text is dereferenced; otherwise the
   field is read inline up to `item_name_max_len` bytes.
5. Each visual line separated by `0xFE`, `0xFA`, or `0xFB` is measured via
   `FontWidths`. Lines with an unresolved `0xFD xx` placeholder are skipped and
   counted in `skipped_unresolved_lines`.
6. When `window` specifies `reserve_px`, the effective limit is
   `max_line_px - reserve_px` unless `--max-px` overrides it.
