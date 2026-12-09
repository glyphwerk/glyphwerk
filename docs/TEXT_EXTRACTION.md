# Text extraction: pointer-referenced PCS strings

`glyphwerk extract` turns the text that a ROM itself points at into a private
catalog and a pointer-site manifest. It is the first step of a localization
pipeline, not a text dumper: every candidate must be reachable through a known
pointer shape and must survive strict Gen-3 PCS validation.

```bash
glyphwerk extract game.gba \
  --out private/catalog.json \
  --manifest private/pointers.json
```

> **Keep the output private.** The catalog contains game text derived from the
> ROM. Never commit catalogs, manifests or ROMs to a public repository. The
> extractor itself ships no game data.

## What counts as a string

A pointer target is accepted only when all of these hold:

1. A 4-byte aligned word or a known XSE operand holds `0x08000000 + target`.
2. No longer accepted string covers the target, and the target is not a cut
   into a sentence. A hack may keep a field prompt right after a script operand;
   such a target is accepted when an XSE site points at it, it starts like a
   sentence (capital letter and a space) and no other message covers it.
3. The run is valid PCS: known characters and control codes, exact `0xFC`
   argument lengths, and a `0xFF` terminator within `--max-bytes`.
4. It has at least `--min-letters` letters (default 3).
5. At least `--min-core-share` percent of its text bytes are core characters
   (default 70). Runs dominated by layout or directive bytes are binary noise.

The defaults are conservative. Lower them only after inspecting a report:

```bash
glyphwerk extract game.gba --out private/catalog.json --min-offset 0x100000
```

`--min-offset` and `--max-offset` restrict targets when a ROM keeps code and
data in separate regions. Offsets accept decimal or `0x` notation.

### Strings that are longer than `--max-bytes`

`--max-bytes` (default 512) is a window, not a judgement about the text. When
the window ends before the `0xFF` terminator while every byte so far was a
plausible character, the summary reports it as `rejected_too_long` instead of
just adding it to `rejected_invalid`. That number is the one to look at when a
screen still shows English: raise the window and rerun.

```bash
glyphwerk extract game.gba --out private/catalog.json \
  --min-offset 0x100000 --budget slot --max-bytes 1024
```

The Radical Red catalog needed exactly this: six pointer-referenced dialogues
measured 543 to 743 bytes, including the Union Room tour that a player sees on
the second floor of every Pokémon Center. They were not binary noise; the
default window was simply smaller than the text.

`rejected_too_long` is a subset of `rejected_invalid`, so both numbers stay
comparable with older reports.

### Budgets: source bytes or table slots

By default `max_bytes` is the original string length including the terminator.
Name tables usually pad short entries with `0x00`, so a longer German name may
still fit in place. `--budget slot` extends the budget over a pure zero run up
to the next accepted string, capped by `--slot-cap` (default 255):

```bash
glyphwerk extract game.gba --out private/catalog.json --manifest private/pointers.json --budget slot
```

The extension is only used when every byte between the two strings is `0x00`
and the next byte starts another accepted string. Any other gap keeps the
source length. Both numbers stay visible: the catalog stores the chosen
`max_bytes`, the manifest stores `byte_length` and `inplace_budget` next to the
pointer sites. Review the boundary once per table; switch back to `source` for
a ROM where the zero runs are not padding.

## Pointer shapes

| Kind | Evidence |
| --- | --- |
| `aligned` | A 4-byte aligned little-endian ROM address. |
| `xse_loadpointer` | `0F xx` with `xx <= 03`, followed by the address. |
| `xse_bufferstring` | `85 xx` with `xx <= 03`, followed by the address. |
| `xse_msgbox` | `67`, followed by the address. |
| `xse_trainerbattle` | `5C ...`, with the intro/defeat address at a known delta. |

Use `--pointer-kinds xse_loadpointer,xse_msgbox` for a high-confidence script
pass, or leave the option out to include aligned data-table pointers too.

## Deduplication and the manifest

Identical decoded strings become one catalog entry. Every pointer site is kept
in the manifest so in-place edits, relocation and version ports can find all
references later:

```json
{
  "schema_version": 1,
  "tool": "glyphwerk extract",
  "rom_sha256": "...",
  "rom_size": 33554432,
  "pointer_targets": 97455,
  "entries": [
    {
      "id": "str.172315",
      "offset": 1516309,
      "byte_length": 54,
      "inplace_budget": 54,
      "sites": [
        {"offset": 1269764, "kind": "xse_loadpointer", "aligned": false}
      ]
    }
  ]
}
```

Catalog ids are `str.<hex offset>` and stay stable for one ROM build. The
catalog's `max_bytes` is the chosen in-place budget (source length by default,
or the padded slot with `--budget slot`), so `glyphwerk l10n check` reports
every translation that would grow past it. A relocation plan can relax that
budget later.

Use `--no-dedupe` when two identical strings need different translations by
context; the manifest still lists one entry per pointer target.

## Next steps

```bash
# 1. Build an official term base from the PokeAPI CSV export once.
glyphwerk l10n glossary --pokeapi-csv data/v2/csv --source-lang en --target-lang de \
  --out private/terms_de.json

# 2. Translate the private catalog in PO or XLIFF.
glyphwerk l10n export --catalog private/catalog.json --out private/de.po

# 3. Import and check against the game profile, font and glossary.
glyphwerk l10n import --catalog private/catalog.json --po private/de.po \
  --out private/catalog.de.json
glyphwerk l10n check --catalog private/catalog.de.json \
  --profile profiles/firered_bpre.json --glossary private/terms_de.json
```

## Limits

- Extraction is heuristic. Review counts and samples before treating a catalog
  as complete; not every text table has a discoverable pointer.
- Menu labels, compression dictionaries and graphics are separate work.
- A custom control code that is not in the PCS table is rejected on purpose.
  Add it to the codec with synthetic tests before extraction, rather than
  lowering the validation until binary data passes.
