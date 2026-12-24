# Localization pipeline: PO exchange and game checks

Translators work in the tools they already know (Weblate, Crowdin, Lokalise, Poedit). Glyphwerk keeps the game rules: every string is checked against the target game's font, windows and byte budget before anything is built.

```
catalog.json ──export──▶ de.po ──translators (Weblate/Crowdin/Poedit)──▶ de.po
     ▲                                                                   │
     └──────────────────────────── import ◀──────────────────────────────┘
                                     │
                                   check ──▶ CI annotations, coverage
                                     │
                         build (encode, in-place ops, gates, BPS)
```

## 1. Catalog

Your project extracts its strings into a JSON catalog. Glyphwerk never ships game text; the catalog lives in your own private repository. `glyphwerk extract` performs a conservative loop over aligned and XSE pointers; see [Text extraction](TEXT_EXTRACTION.md) for its validation rules and pointer-site manifest.

```json
{
  "schema_version": 1,
  "source_language": "en",
  "language": "de",
  "entries": [
    {"id": "intro.oak.01", "source": "Hello, {PLAYER}!\\nWelcome!", "target": "",
     "window": "msgbox_standard", "max_bytes": 40, "context": "Professor, first meeting"}
  ]
}
```

| Field | Meaning |
| --- | --- |
| `id` | Stable key (letters, digits, `_ . : / -`). Becomes `msgctxt` in PO. |
| `source`, `target` | Text in Glyphwerk source notation: `{PLAYER}`, `[#FC0104]`, `\n` line, `\l` scroll, `\p` new page. |
| `window` | A window name from the game profile; sets the pixel width and line count per page. |
| `max_bytes` | Optional in-place budget, terminator included. |
| `placement` | `in-place` (default) or `relocate`. A `relocate` entry may exceed `max_bytes`; `check` reports the warning `relocation` instead of the error `byte-budget`. Use it when a string is too long for its original slot and a pointer-rewriting build step is planned. It never hides font, control-code, window or glossary findings. |
| `context` | Hint for translators, exported as a PO comment. |
| `category` | Optional group such as `move_names` or `menu`; glossary terms can be limited to categories. |
| `display` | Optional short form that the game shows when the full `target` does not fit a fixed slot (`Schlangenblick` → `Schlangenbl.`). Width, lines, bytes, encoding and control codes are checked on `display`; the glossary is checked on `target`. A `display` that is not an abbreviation of `target` gives the warning `display-form`. |
| `translated_by` | Optional name of the person who wrote the current `target`; credited in `l10n stats`. |
| `reviewed_by` | Optional list of people who approved the entry; credited in `l10n stats`. |

A synthetic example is in [`examples/l10n/catalog.json`](../examples/l10n/catalog.json).

## 2. Export, translate, import

```bash
glyphwerk l10n export --catalog catalog.json --out de.po
# translators work on de.po
glyphwerk l10n import --catalog catalog.json --po de.po --out catalog.json
```

The import is strict:

- `source-changed`: the English text changed after the export, so the translation is not imported. Re-export and review.
- `unknown-id`: the PO has an entry the catalog does not know.
- `fuzzy`: fuzzy translations are skipped unless you pass `--keep-fuzzy`.
- Plural forms are rejected, because Gen-3 text has no plural engine.

## 3. Check

```bash
glyphwerk l10n check --catalog catalog.json --profile profiles/firered_bpre.json
```

| Code | Severity | Rule |
| --- | --- | --- |
| `unencodable` | error | Character is not in the game's character table. |
| `control-codes` | error | Buffers, colours and other control codes differ from the source. They are compared as bytes, so `{PLAYER}` and `[player]` count as the same code. Line and page breaks may differ. |
| `line-too-wide` | error | A line is wider than the window, measured with the profile's font and worst-case buffer widths. |
| `too-many-lines` | error | A page has more lines than the window. `\p` starts a new page. |
| `byte-budget` | error | The encoded text plus terminator exceeds `max_bytes` on an `in-place` entry. |
| `relocation` | warning | The text exceeds the original slot, but the entry is marked `placement: "relocate"`; a pointer-rewriting build step is planned. |
| `unknown-window` | error | The window is not in the profile. |
| `glossary` | error | A glossary term in the source is not translated with its required target (only with `--glossary`). |
| `display-form` | warning | `display` does not abbreviate `target` (letters in order, same first letter). |
| `untranslated` | warning | The target is empty. |

The exit code is 1 when there are errors. JSON output includes coverage (`total`, `translated`, `percent`).


## 4. Build

`l10n build` writes the checked catalog into a ROM. It needs the base ROM and the pointer-site manifest from [`glyphwerk extract`](TEXT_EXTRACTION.md), because only the manifest knows which words point at a string:

```bash
glyphwerk l10n build \
  --catalog catalog.json \
  --rom game.gba --manifest pointers.json \
  --out game.de.gba --report build.json

# Analyse, verify and hash without writing the ROM
glyphwerk l10n build --catalog catalog.json --rom game.gba --manifest pointers.json \
  --out game.de.gba --dry-run
```

The policy is **in-place first, relocate only what grew**:

| Situation | What happens |
| --- | --- |
| Target encodes to the same length or shorter than its source | Written at every pointer-derived copy, padded with `0xFF` inside the string's **own** source footprint. |
| Target is longer | One shared stream per catalog entry is allocated in a free ROM region; every safe pointer site of every copy is retargeted to it. |
| Copy bytes differ from the catalog `source` | The build stops with a problem instead of overwriting a neighbour. |
| A run of `0xFF` is a blank picture, not free space | The tool cannot tell them apart. Give known ranges with `--keep START-END` (hex, repeatable). In a hack that was expanded beyond 16 MB with its own data in the upper half, `--keep 0-800000` keeps text out of the original graphics area. Check the finished build on screen. |
| The free-space pool cannot fit a grown entry | The entry becomes a problem (`<id>: no free space for N bytes`) and is listed in `no_space_entries`. The build goes on with the other entries, so one run shows every entry that needs space; no ROM is written, the report is. |
| A retargeted pointer lands outside the pools found at the start, or on bytes that were not `0xFF` in the base ROM | The `pool_targets` gate reports it (`outside_pool`, `not_free`). `glyphwerk.gates.pool_targets` can also check builds made with other tools: pass the changed sites (`changed_pointer_sites` finds aligned ones) and the declared pools; reviewed exceptions that no longer match are findings too. |
| Pointer site is in the ROM header, a detected table-base literal or an LZ77 graphic block | The site is skipped and listed per entry with its reason (`relocations.<id>.skipped`: `header`, `table_base`, `gfx`, `stale`); a grown entry with no safe site is an error. |
| A skipped site is still read by the game (`header`, `table_base`) | It keeps pointing at the old copy, which still holds the source text. It is listed in `missing_relocations` (entry, site, reason, copy). With `--strict-relocations` each one is a problem; use that switch for release builds. Words inside LZ77 graphics are not readers and are not listed. |
| Another ROM word points *into* a changed string (not at its first byte) | Listed in `interior_references` and a problem, because that reader would get a cut or untranslated tail. This covers in-place copies and copies left behind by a relocation. Review a proven incidental byte pattern as `data` with `--pointer-review review.json` (format as in [`GUARDED_RELEASE.md`](GUARDED_RELEASE.md)); real readers (`script`, `table`, `literal`) and unreviewed words keep blocking, and a review that no longer matches is a problem. A word at the **first byte of another catalog entry** is not an interior reference: it is that entry's reader. Give the shared suffix its own catalog entry and the word stays valid while the containing string moves. If the containing string stays in place, the suffix is written to a relocated copy and its sites are retargeted, because two nesting copies cannot share the same bytes. |

Manifest budgets such as `max_bytes` or `inplace_budget` are **not** trusted for writes: for merged duplicate strings they can come from a larger copy and reach into the next string. Only the encoded source length is used. Every changed entry is read back byte for byte afterwards, and `gfx_pointers`, `rom_header` and `pool_targets` run as binary gates.

The report is deterministic JSON: input/output SHA-256, per-category counts, allocator bytes, relocation destinations, skipped sites, table-base findings and the problem list. Two builds from the same input produce the same output hash.

## 5. Audit line widths

`l10n check` measures an entry only when it names a `window`. A catalog can be complete without any `window` fields, so `l10n width` measures every translated entry against a default window:

```bash
glyphwerk l10n width \
  --catalog catalog.json --profile profiles/firered_bpre.json \
  --window msgbox_standard --exclude-category rom_text \
  --out width.json
```

| Option | Meaning |
| --- | --- |
| `--window NAME` | Window for entries without a `window` field. An entry's own window still wins. |
| `--limit-px N` | Overrides the usable width for every entry, for calibrating a box against a screenshot. |
| `--max-lines N` | Overrides the line limit for every entry, for calibrating a box against a screenshot. |
| `--exclude-category NAME` | Skips a category (repeatable), for example untranslated binary text. |
| `--worst N` | How many of the widest entries the report lists (default 25). |
| `--strict` | Exit 1 when any line is too wide, a window is unknown or a character is unencodable. |

The JSON report groups overflows by category and lists the widest entries with page, line and pixel width. It also counts pages that hold more lines than the window shows (`overfull_page_entries`, listed in `overfull_pages`): a fixed page written with `\n` does not scroll, so a third line is simply cut off. A page that contains `\l` scrolls on purpose and is never flagged. A page is only flagged when it holds more lines than the source page at the same position, so an English page that already uses more lines shows what the box can display.

```bash
glyphwerk l10n width --catalog catalog.json --profile profile.json \
  --limit-px 208 --max-lines 2 --exclude-category item_descriptions \
  --exclude-category move_descriptions --out width.json
```

A native screen test calibrates the threshold: in FireRed the standard message box draws text from x=16 to about x=224, so a line may be 208 px wide. A 241 px German line was cut mid-word at the box edge on hardware-accurate mGBA. Keep full-screen help text below its own wider limit; audit it with `--limit-px 232`.

## 6. In CI

```yaml
- run: python -m pip install glyphwerk-gba
- run: glyphwerk l10n check --catalog l10n/de.json --profile profiles/my_game.json --format github
```

`--format github` prints workflow annotations, so every finding shows up on the pull request with its id and message.

## Progress and achievements

```bash
glyphwerk l10n stats --catalog catalog.json --profile profiles/firered_bpre.json --glossary terms_de.json --out stats.json --html progress.html --badge badge.json --previous last-stats.json
```

- **Numbers:** translated, reviewed by people, AI drafts still waiting (`review: ai`), entries with check errors, and findings per rule. All counts come from the same checks as `l10n check`.
- **Groups:** coverage per `category` (or per `window`, or per id prefix), so a team sees which menus or chapters are closest to done.
- **People:** strings written (`translated_by`) and approved (`reviewed_by`) per person.
- **Achievements:** first string, a quarter, halfway, every string translated, 100 % reviewed by people, zero check errors, everything fits the game, glossary clean, team of three, and one per group. Each has a progress value between 0 and 1.
- **Next steps:** the shortest list of what to do next, for example "Review 12 AI drafts" or the group with the fewest strings left.
- **Change:** with `--previous` the report shows the difference to an earlier run, for example per release or per week.

`progress.html` is one static page without scripts or external files, so it can be published with GitHub Pages or attached to a CI run. `badge.json` is a [shields.io endpoint](https://shields.io/badges/endpoint-badge) for a README badge.

## Coverage per text category

A percentage alone hides whole kinds of text that were never extracted, such as Easy Chat words, berry tags or battle facility lines. `l10n coverage --by-category` checks the catalog against a list of text categories and says which ones are missing or incomplete.

```bash
glyphwerk l10n coverage --catalog catalog.json --by-category --game frlg --expected source_catalog.json --format markdown
```

- **Category list:** Glyphwerk ships a Gen-3 list (`glyphwerk/categories_gen3.json`) with 58 categories in four groups: name tables, descriptions, dialogue and menus. Each category says where the text lives and which engine family has it (`frlg`, `rse`, or `expanded` for data that engine expansions add). Use `--categories` for your own list in the same format.
- **Catalog field:** each entry names its kind in `category`, for example `pokedex_entries` or `battle_messages`. `l10n fill` already sets `species_names`, `move_names` and the other name tables. A few common alternative names are accepted as aliases (`pokemon_names`, `trainer_classes`, `location_names`, `dex_entries`, `battle_strings`).
- **Status:** `missing` (no entry of this category), `incomplete` (untranslated entries, or fewer entries than expected) or `complete`.
- **Expected counts:** `--expected` takes `{"category": count}` or a reference catalog, usually the source-language extraction. A table that was only half extracted then shows up as incomplete, even if every extracted entry is translated.
- **Not counted silently:** entries without `category` are reported as uncategorized, entries with a category that is not in the list as unlisted.
- **Exit code:** 0 by default, so the report can run in every CI job; with `--strict` it is 1 unless every listed category is complete.

## Review workshop: make AI drafts read like people wrote them

```bash
glyphwerk l10n review --catalog catalog.json --profile profiles/firered_bpre.json --glossary terms_de.json --style examples/l10n/style_de.json --reviewer ana --consensus 2 --out catalog.json --open
```

A small local web app for the team, started on `127.0.0.1` only. No account, no internet, nothing loaded from outside.

- **One card per entry:** source, current draft, context and window. Filters for AI drafts, entries with errors, untranslated entries, and a search.
- **Live checks while typing:** font, control codes, width and lines per page, byte budget, glossary, plus the team's style rules.
- **Approve with consensus:** an approval is recorded in `reviewed_by`. With `--consensus 2` an AI draft loses `review: ai` only after two different people approved it. Entries with check errors cannot be approved. Changing the wording clears earlier approvals.
- **Comments** are stored with the entry, and `translated_by` records who changed the text.
- **Saved after every action** to `--out` in the normal catalog format, so `export`, `check` and `stats` keep working.

Each reviewer starts their own session with their own `--reviewer` name. The page carries a per-session token and the server only answers local requests, so other websites open in the same browser cannot change the catalog.

### Style rules

Style rules turn what reviewers keep correcting into warnings that appear before anyone has to say it again:

```json
{"max_sentence_words": 16,
 "avoid":  [{"pattern": "\\bEs ist wichtig\\b", "hint": "Sag es direkt."}],
 "prefer": [{"from": "Sie", "to": "du", "hint": "Die Figuren duzen die Spielfigur."}]}
```

`avoid` entries are case-insensitive regular expressions; `prefer` matches whole words by default (`"whole_word": false` to match inside words). Control codes and line breaks are ignored for these checks. Style findings are warnings: they guide, they never block. `l10n check --style` reports them in CI as well. A German example is in [`examples/l10n/style_de.json`](../examples/l10n/style_de.json).

## Glossary: official terms

Keep official names consistent across thousands of strings with a term base:

```bash
# once: build a glossary from the PokeAPI CSV export (github.com/PokeAPI/pokeapi, data/v2/csv)
glyphwerk l10n glossary --pokeapi-csv path/to/data/v2/csv --source-lang en --target-lang de --out terms_de.json
# every PR: enforce it together with the game rules
glyphwerk l10n check --catalog catalog.json --profile profiles/firered_bpre.json --glossary terms_de.json --format github
```

The builder pairs official names by id for species, moves, items, abilities, types and natures. Review the generated file before enforcing it, because a ROM hack may rename things on purpose.

Pokédex entries are whole texts, not terms: `glyphwerk dex-official` fills them with the official flavor text that fits the Pokédex window, see [Official Pokédex texts](POKEDEX_OFFICIAL.md).

### Pin the PokeAPI snapshot

PokeAPI keeps changing, and a term base should only change when the team decides so. Every generated glossary records the SHA-256 of each CSV file it read (`pokeapi_snapshot.files`) and one digest over all of them (`snapshot_sha256`). Pin that snapshot once and build against the pin afterwards:

```bash
# once, after reviewing the export: record the hashes (and the PokeAPI commit you used)
glyphwerk l10n glossary --pokeapi-csv path/to/data/v2/csv --out terms_de.json --write-pin pokeapi_pin.json --pokeapi-ref <commit>
# every later build: refuse a different snapshot
glyphwerk l10n glossary --pokeapi-csv path/to/data/v2/csv --out terms_de.json --pin pokeapi_pin.json
```

With `--pin` the build stops (exit code 2) if a pinned file is missing, a hash differs, or a file is read that the pin does not list. Commit `pokeapi_pin.json` next to the glossary. To update, review the new export and write a new pin in a pull request of its own.

Prefill what the term base already answers exactly, so translators spend their time on sentences:

```bash
glyphwerk l10n fill --catalog catalog.json --glossary terms_de.json --out catalog.json
```

Only an entry whose entire source is a glossary term is filled. A term with several targets (`Psychic` as a type and a move) is skipped rather than guessed, and an existing target is kept unless `--overwrite` is given. Filled entries carry `translated_by: "PokeAPI glossary"` and `review: "ai"`: they still need a person to confirm them, and the normal `l10n review` workflow removes that marker.

You can also write terms by hand:

```json
{"language": "de", "terms": [
  {"source": "Glare", "target": "Schlangenblick", "kind": "move"},
  {"source": "Bag", "target": "Beutel", "kind": "menu", "categories": ["menu"]}
]}
```

A term applies when its source appears as a whole word in the entry's source text. Spaces and hyphens count as the same separator, so an official `Savage Spin-Out` also matches `Savage Spin Out` in game text. If the term lists `categories`, it applies only to entries with a matching `category` field. The translation must then contain the target, otherwise `glossary` is reported as an error. Longer terms take precedence over terms they contain (`Mega Punch` before `Punch`, `Never-Ending Nightmare` before `Nightmare`). If one source term has several targets (`Psychic` is a type and a move), any of them is accepted.

## XLIFF 2.0

Use a `.xlf` or `.xliff` file name and the same commands write and read XLIFF 2.0 (`--in` is an alias of `--po`):

```bash
glyphwerk l10n export --catalog catalog.json --out de.xlf
glyphwerk l10n import --catalog catalog.json --in de.xlf --out catalog.json
```

`unit/@name` carries the id; context, window and byte budget are `note`s. Segments in state `translated`, `reviewed` or `final` are imported; a target in state `initial` counts as unconfirmed, like a fuzzy PO entry. Documents with a DOCTYPE or entities, and inline markup such as `<ph>`, are rejected. Control codes stay plain text, so the parity check still sees them.

## What this does not do yet

- Native render proof. Static width checks are necessary but not sufficient; see [GUARDED_RELEASE.md](GUARDED_RELEASE.md) for native print evidence.
