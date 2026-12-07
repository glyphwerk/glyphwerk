# Official Pokédex texts

`glyphwerk dex-official` fills the Pokédex entries of a translation catalog with the official
flavor texts of the target language from [PokeAPI](https://pokeapi.co/). It picks the version
whose text fits the game's Pokédex window and never shortens a text on its own. No ROM is needed;
the input is a catalog whose `source` holds the game's Pokédex texts, for example from
`glyphwerk extract` (category `pokedex_entries`).

```bash
# offline (default): the CSV export from github.com/PokeAPI/pokeapi, folder data/v2/csv
glyphwerk dex-official --catalog dex_en.json --pokeapi-csv pokeapi/data/v2/csv \
    --profile profiles/firered_bpre.json --out dex_de.json --report dex_report.md

# gate for CI: exit 1 on findings
glyphwerk dex-official --catalog dex_de.json --profile profiles/firered_bpre.json --check
```

## How an entry is filled

1. **Match.** The source text is compared with every PokeAPI flavor text of the source language
   (`--source-lang`, default `en`). Comparison ignores case, punctuation, line breaks and Glyphwerk
   codes (`\n`, `\qo`, `[#..]`, `{NAME}`). The result is the species and the versions that use this
   text. An entry may carry `species` (National Pokédex number) to restrict the match.
2. **Choose.** The target-language texts of that species are tried in this order: first the
   version the source text comes from (newest first if several versions share it), then all
   other versions, newest first. Versions in `--never-source` are skipped; for German the default
   is Gold, Silver and Crystal, whose PokeAPI texts lost spaces at old line breaks. Texts with a
   defect pattern (a capital letter inside a word, no space after a full stop or comma) are skipped.
3. **Repair** without changing the wording, listed per entry: characters the font lacks
   (`„“` become `\qo`/`\qc`, `–` becomes `-`), invisible characters (soft hyphens U+00AD are
   removed, because the tool breaks lines itself; no-break spaces become spaces; zero-width and
   other format characters are removed), hyphens of old line breaks
   (`Ge- burt` becomes `Geburt`, `Ein- und Ausgang` stays), `POKéMON`, and names that old games
   wrote in capitals (`GEOROK` becomes `Georok`; abbreviations such as `KP`, `PKMN`, `LKW` stay).
4. **Fit.** The text must encode and wrap into the window (`--window`, default `pokedex_entry`
   of the profile; or `--max-px` and `--max-lines`) with the font metrics, and stay within
   `max_bytes` unless the entry has `placement: relocate`.

Each entry gets a `dex_official` record: status, species, version, the versions it skipped and
why, repairs, line widths and bytes.

| Status | Meaning |
| --- | --- |
| `same_version` | The official text of the source text's version fits 1:1. |
| `other_version` | Another version of the same species fits. |
| `needs_shortening` | No version fits. The target stays empty; `shortest` shows the shortest official text and its overflow. |
| `missing_glyphs` | Every candidate needs a character the font lacks. |
| `ambiguous` | Several species use this source text; add `species` to the entry. |
| `no_target_text` | PokeAPI has no target-language text for the species. |
| `no_match` | The source text is not in PokeAPI (text written for the game). |

Entries with a target are kept unless `--overwrite` is given.

## Shortening is always marked

A shortened text is a translation decision, not an official text. If you write one for a
`needs_shortening` entry, add `"shortened": true` and a `reviewed_by` list. `--check` reports
`unmarked` and `unreviewed` otherwise, together with encoding, window, scroll codes, defect
patterns, byte budget and missing provenance. `hidden` reports any invisible character in a
target (soft hyphen, zero-width or other format characters, no-break spaces), so none can reach
a catalog unseen, also not through a hand-written target.

## Sources and pinning

- **Offline** (`--pokeapi-csv`): reads `pokemon_species_flavor_text.csv` and `versions.csv`, and
  `languages.csv` and `version_groups.csv` when present. The report records the SHA-256 of every
  file. `--pin pin.json` (`{"files": {name: sha256}}`) refuses a different snapshot.
- **Online** (`--online`, `--cache DIR`): reads `pokeapi.co/api/v2`, one request at a time with a
  short pause, and caches every species as a JSON file. Later runs read the cache only.

The report names PokeAPI as the source. The filled catalog contains game text: keep it out of
public repositories, as with every catalog.
