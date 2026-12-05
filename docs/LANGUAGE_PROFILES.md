# Planning new game and language profiles

Select a game profile and a language profile independently. A profile starts in planning until the pinned build has proven glyph advances, window geometry and pointer ranges. Never copy offsets from FireRed into an Emerald build or assume a CFRU fork kept the same hooks.

| Target | First native fixtures | Promotion requirements |
| --- | --- | --- |
| FireRed | Dialogue, choice, Pokédex | Confirm the game code, revision and input SHA-256. Start with the existing Western table. |
| Emerald | Dialogue and Pokédex, then combat and item descriptions | Source-map the selected character table and font. Record actual widths and script pointer operands on the test build. |
| CFRU forks | Dialogue, battle, and any added menus | Pin the derivative and discover fonts, buffers and script banks from that exact build. Review each changed table, script operand and literal. |

The [FireRed](https://github.com/pret/pokefirered/blob/master/charmap.txt) and [Emerald](https://github.com/pret/pokeemerald/blob/master/charmap.txt) maps are useful references. The [Emerald text engine](https://github.com/pret/pokeemerald/blob/master/src/text.c) supplies the corresponding native printer and width logic.

## Language profiles in this repository

Select a language profile independently from the game profile. A language profile names the target alphabet, the baseline punctuation and probe strings; it never contains ROM data or game text.

| Profile | Status | Meaning |
| --- | --- | --- |
| [`en`](../profiles/languages/en.json), [`de`](../profiles/languages/de.json), [`fr`](../profiles/languages/fr.json), [`it`](../profiles/languages/it.json), [`es`](../profiles/languages/es.json) | `supported` | The Western PCS codec covers every character in the alphabet. The game's own font, windows and control codes still have to be checked with the game profile. |
| [`ru`](../profiles/languages/ru.json) | `planning` | 66 Cyrillic letters including Ё/ё. A one-byte remap candidate can be planned, but no font or engine proof exists yet. |
| [`zh-Hans`](../profiles/languages/zh-Hans.json) | `planning` | Two-byte encoding and a Han repertoire. The codec and remap planner do not implement this yet. |

Check a text or a whole catalog against a profile:

```bash
glyphwerk language list
glyphwerk language check --profile profiles/languages/de.json --text "Größe"
glyphwerk language check --profile profiles/languages/de.json --catalog l10n/de.json
```

`check` reports characters outside the alphabet, characters the codec cannot encode, and whether the text is NFC-normalized. Source notation such as `{PLAYER}`, `\n` or `[#FD01]` is skipped; only printed glyphs count. A `planning` profile reports `"usable": false` even when one probe string happens to fit.

Plan a one-byte remap from free PCS slots:

```bash
glyphwerk language plan --profile profiles/languages/ru.json --out ru-plan.json
```

The planner counts the free single-byte PCS slots, keeps the space, digits and punctuation that already exist, and assigns only otherwise unused bytes. It never recycles a Latin glyph by default. The output is a **candidate**: the font must draw those bytes, the engine must not use them for anything else, and the probe strings still have to be rendered in the native window before the profile can move from `planning` to `supported`.

## Russian first

With NFC, the upper- and lowercase alphabet needs 66 glyphs including Ё/ё. At 8×16 pixels and 2 bits per pixel they consume 2,112 bytes of raw bitmap storage plus the width table. Inventory punctuation, safe byte slots and all runtime buffers before choosing a mapping. The pilot succeeds when regular and worst-case text round-trips with zero missing characters and fits in three native windows. If the target does not have enough safe byte slots, use explicit engine support and run the same controls again. See the [Unicode Cyrillic chart](https://www.unicode.org/charts/PDF/U0400.pdf).

The `ru` planning profile keeps the Latin letters untouched. `glyphwerk language plan --profile profiles/languages/ru.json` currently finds enough unused PCS bytes for the 66 letters plus the punctuation that the Western table does not carry. That is a slot budget, not a working font: rendering Ё/ё, the worst-case width and the `0x00`-space `strcpy` rule still need native probes before the status can change.

## Simplified Chinese after the pilot

Count actual characters in the approved corpus first and include dynamic names, numbers and punctuation. The sample budgets 64 raw bytes for each padded 16×16, 2-bpp glyph. A corpus with 1,000 or 3,000 Han glyphs would need about 62.5 or 187.5 KiB before widths, index tables, alignment and any font compression. A two-byte scheme needs a renderer and width routine that agree on controls and how to consume both bytes. Compare dialogue, choice and Pokédex screenshots at native resolution before expanding the corpus. Keep Simplified and Traditional repertoire and typography independently reviewable. See [Unihan](https://www.unicode.org/reports/tr38/) and [Unicode Han guidance](https://www.unicode.org/faq/han_cjk.html).

Record the font's origin and license, selected glyphs, actual storage and advance widths. Translators should get exact character and window diagnostics from CI. Missing glyphs and unresolved controls block a supported profile.
