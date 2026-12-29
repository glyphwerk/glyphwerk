# Changelog

## Unreleased

### Fixes from a review of the whole core
- `gates.check_code_pointers` takes `require_literal_load=True`: it also reports machine code on an aligned address that was rewritten as a text pointer. In one hack, such a word froze a battle.
- `decomp`: `_()` inside a comment or a string literal is no longer read as game text, so `apply` cannot rewrite a comment. `\pk\mn` is never split across two `.string` lines.
- `gates.pool_targets`: text that starts in a free byte but runs into live data is reported.
- `workflow`: a block rule with `^` also catches the command on a later line of a script. A check rule without `forbid` or `require` is refused.
- `flow`: an info page with the `\pk\mn` ligature counts as one page again.
- `bot`: profiles reject addresses outside 32 bits everywhere and store hex strings as numbers.
- `ai`: an address such as `127.0.0.1.example.com` no longer counts as a local service. Text meant for a local model could have left the computer.
- `ai`: a provider that answers without choices or content now counts as failed and the next one takes over. The run used to stop.
- `atlas`: a read-only atlas opens with `#`, `?` or `%` in its path. An import with an invalid value reports an error instead of dropping the row. `atlas check` also lists reviewed lines without any context.
- `bot live`: trainer sight is read from the right field, a map header in IWRAM works, and a warp outside the map is reported.
- `bot`: the route planner no longer walks through a person standing on a door, and the battle probe finds the open menu when the two cursors are in different rows.

### Build: ranges that stay untouched
- `glyphwerk l10n build --keep START-END` (and `keep_ranges` in `build_rom`) keeps relocated text out of a file range. Blank tiles are `0xFF` as well; in one hack, text had landed in a help window's picture.
- `glyphwerk.flow` no longer reads the `\pk` of `\pk\mn` as a page break.

### AI drafts for whole games
- `glyphwerk ai suggest --brief FILE` puts a note about the game (cast, tone, form of address) into every prompt.
- `--flow PX` (and `glyphwerk.flow`) sends running text with `¶` for pages and sets the line breaks afterwards by measured width.
- `retries` per API provider waits and asks again on 429 and 5xx, following `Retry-After`, instead of giving up on the provider.
- A model answer with broken JSON (single backslashes before game codes, stray quotes, cut off at the end) is read row by row. Only unreadable rows are asked again.
- A run stopped by its budget or quota now writes the drafts accepted so far. They used to be lost.

### Decomp: no silent gaps
- `decomp extract` and `decomp apply` read Poryscript (`*.pory`): `.string` lines in `raw` blocks and `format("...")`. The generated `.inc` next to a `.pory` is left alone. In one Emerald hack this found 5,331 texts, almost the whole story, that were missed without a word.
- `decomp extract` now reads `_()` and `COMPOUND_STRING()` calls with comments or `#if` branches between the literals (one entry per branch piece), ends an assembler text at its `$` even without a blank line, and lists calls it cannot read under `skipped` instead of dropping them (#242, #244). The top-level `test` folder is left out by default; `--include-tests` and `--exclude PATH` control that (#243).
- `decomp apply` escapes a quote after an even number of backslashes and refuses a target that ends with a single backslash; both used to write invalid source (#241). It keeps the spacing and comments around a C text.

### Bot: ask the ROM, learn the answers
- `glyphwerk.bot.rom_call.RomCall` runs a short Thumb lookup routine of the ROM against live RAM and keeps every store in a private overlay. A hack's own mission log can tell the bot where the next objective is. Unsupported code raises `RomCallError`.
- `glyphwerk.bot.choices.ChoiceLearner` learns yes/no and option-list answers: try each one once, keep the one that led to progress, otherwise prefer the one that revealed the most new text. Runs can be merged and stored as JSON.

### Text tour (`tour build`, `tour delta`)
- `glyphwerk tour build` and `glyphwerk tour delta OLD NEW` (and `glyphwerk.tour`) collect message box script texts using profile-driven opcodes (`GameProfile.tour`), write a linear setup script into verified free space via `PoolAllocator`, and emit the existing `bot` harness header (`header.lua`), `tour_plan.lua`, a `slots/` screenshot directory, and `tour.json` / `tour.tsv` tables (`text_id`, `pointer`, `image`, `overflow`). `tour delta` includes only texts whose bytes changed or were added. See `docs/TEXT_TOUR.md`.

### Release acceptance
- `glyphwerk release accept` (and `release.accept_release`) accepts or rejects a release candidate: every changed byte lies inside an operation (stray offsets are reported), every operation's expected bytes match the base and its replacement the candidate, and every patch applied with the built-in BPS reader gives exactly the candidate while wrong bases are rejected. GREEN/RED, exit code 0/1, optional JSON report. `release verify` and `info` still take one `--patch`. See `docs/GUARDED_RELEASE.md`.

### `rom diff-inventory`
- `glyphwerk rom diff-inventory OLD NEW` lists every changed region between two builds, with old and new string for text (decoded by the PCS codec) and offset, length and a hex view for data. `--merge-distance`, `--ops` (marks coverage by an operations file), `--json` and `--md`. Different ROM lengths end in a tail region. See `docs/ROM_DIFF_INVENTORY.md`.

### Working rules as data
- `glyphwerk workflow rules|check|hook` and `glyphwerk.workflow`: rules carry `when` (actions, keywords, tool + command pattern), `unless` and `enforce` (`block`, `check`, `remind`). Packs layer (default, team, project); `supersedes` retires old rules. The hook answers Claude Code `UserPromptSubmit` and `PreToolUse` events by denying or adding context, never by granting. Default pack `glyphwerk/workflow_rules.json` with 15 rules from a finished translation. See `docs/AI_WORKFLOW.md`.

### Decomp hacks and the team workflow as skills
- `glyphwerk decomp extract` reads the text of a pokeemerald/pokefirered-style source tree (`.string` blocks in `*.inc`/`*.s`, `_()` and `COMPOUND_STRING()` in C) into a normal catalog, so checks, AI drafts, PO/XLIFF and review work unchanged. `glyphwerk decomp apply` writes approved targets back, keeps line endings and refuses any entry whose source text changed since extraction (`drift`, exit 1). AI drafts are only written with `--include-ai`. See `docs/DECOMP.md`.
- New agent skills: `glyphwerk-decomp`, `glyphwerk-lead` (several agents, one human owner) and `glyphwerk-release` (byte acceptance, title version, before/after images, readback). `skills/AGENTS.md` carries the same rules for Codex, Gemini CLI and others.

### Patches from before #89 still apply, and convert to standard BPS
- Patches written by Glyphwerk between 6 and 12 December 2026 use LEB128 numbers. No other patcher reads them, and since #216 Glyphwerk did not either. `decode_bps` and `glyphwerk bps apply` read them again, with a `LegacyBpsWarning` and a note. The browser patcher applies them too and says so when the patch is opened.
- `glyphwerk bps convert BASE OLD.bps NEW.bps` (and `convert_legacy_bps`) rewrites such a patch as a standard BPS patch for the same base, target and metadata, and checks the result before writing it. A standard patch is refused.
- `release verify` and `create_release` stay strict: a shipped patch must work in every patcher, so the old format is an error there, named as such.
- The old format is recognised without a ROM (`is_legacy_bps`, `isLegacyBps`): the actions must end exactly at the checksums and add up to the target size. When both readings fail (wrong ROM, damaged patch), the error comes from the format the patch is really written in, so it shows real sizes.
- `decode_bps` refuses a `SourceCopy` before the start of the source; Python slicing used to wrap around to the end. The browser patcher refuses one past the end.

### BPS patches in the reference format (#89)
- `encode_bps` and `decode_bps` use the BPS number encoding of the reference (the last byte carries bit 7, one is subtracted after every byte) instead of LEB128; relative offsets stay sign and magnitude. A patch produced by Glyphwerk is no longer Glyphwerk-only: standard patchers can read it, and Glyphwerk can read patches from Floating IPS and other writers.
- `SourceCopy` and `TargetCopy` move running cursors as the format specifies. Two moved blocks used to point at the wrong place; a hand-built reference patch with four `SourceCopy` actions and a `TargetCopy` test pin the semantics, and golden byte strings from a Flips header (`00 7f 7e 8e` = 33554432) pin the encoding.
- `decode_bps` lets a `TargetCopy` repeat a run past the bytes written so far, as the reference RLE does; the browser patcher got the same bound.
- `tests/fixtures/bps/flips_linear.bps.bin` is a patch written by Floating IPS v198 (`--bps-linear`, libbps) from the two synthetic fixture files; Glyphwerk did not write it. `decode_bps` and `web/patcher.js` reproduce `target.bin` from it, and `node web/patcher.test.mjs` pins fixed byte vectors. The `.bin` suffix keeps `.gitignore` and `glyphwerk secret-scan` strict: no `.bps` file enters the repository.

### `gfx screen`: the review fixes from #141
- `harvest` takes the job's `field` (its background index) and refuses a letter cell that holds a third colour, by letter and position, instead of turning the gloss or mid tone into a hole. Callers that only measure art pass no field and keep working.
- The wide sentence period advances by its painted width plus the letter gap, so a line that ends past its box is caught; the last dot of an ellipsis stays a narrow dot, as in `replay`.
- The tile block is padded only up to the highest tile the tilemap shows, so an unchanged screen no longer grows when it is recompressed.
- Tests: a third colour inside a letter, harvest without a field, the wide period's width, a flipped cell written back unflipped, an unchanged screen written in place.

### Bot: the bag pockets and the wallet (#130)
- `glyphwerk.bot.bag` reads the Items, key-items and Poké Ball pockets plus the wallet out of an EWRAM dump: each pocket is a run of `u16 item id / u16 quantity` slots ending at a zero id, reached through the `SaveBlock1` pointer rather than a fixed address, and every check that fails is reported instead of read as garbage. The offsets were measured on Radical Red 4.1 and each one checked against the bag screen: Items at `0x165F4` (buying twelve Potions for 900 turned `(115, 1)` into `(115, 1), (13, 12)` while the screen showed Big Nugget then Potion x12, and money went 4232 → 4157 → 3332), key items at `0x16CFC` (Teachy TV, Berry Pouch, Exp. Share, Stat Scanner), Poké Balls at `0x16E28` (Poké Ball x2), money at `0x290`. The module no longer calls `0x298` the Items pocket: that slot held one Potion and stayed `(13, 1)` through the whole purchase, so it is the PC box, and reading it would have told the bot it owned an item it could not use in battle. Only the TM/HM and Berry pockets stay unread until their offsets are measured.
- Every reader takes `offset`, `slots` and `encryption_key`, so a hack with a moved or encrypted save is read without patching the module: `VANILLA_FIRERED` carries the plain FireRed offsets from `pret/pokefirered` `include/global.h` (marked as decompilation, not measured here), and `src/item.c` / `src/money.c` XOR the quantity and the wallet, which a test covers. A wallet above 999,999 is reported with the missing key named instead of returned as a fortune.

### Review workshop: a full demo round
- The public demo payload carries twelve invented cards instead of four, one per shape the page tells apart: `\n`/`\l` line breaks, `\p` page break, `[left]`/`[right]` and `{#0001}` tags, `{POKEMON}` placeholders, battle lines and a self-wrapped sentence. A round is now visible without a cards payload.

### `bot live`: border connections
- `read_live_map` now parses the header's `MapConnections` struct: direction, signed offset and destination map. FireRed, Emerald and CFRU share one layout (`s32` count, 12-byte entries, `SOUTH 1 ... EMERGE 6` per `pret/pokefirered`), so there is one reader and no layout flag; a wrong count, pointer or direction is reported instead of yielding plausible garbage. `to_world()` records the seams so a merged `World` can route across the border, and names seams it cannot cross (`dive`/`emerge`, missing destination rows) under the new `World.notes` field instead of `issues`. Measured on Pewter `3.2`: `D 12 -> 3.20`, `R 10 -> 3.21`.

### Bot: a misread battle screen can no longer fire a move
- `battle.menu_step_keys` now answers `("b",)` for a screen the probe calls `TEXT`. The probe decides by tapping Down and watching two cursor addresses; the move cursor lives at a per-build address, and where it does not match, the tap clamps and a move menu reads as `TEXT`. With A that step fired the highlighted move - in a measured Radical Red fight slot 0 every round, so a planned heal turned into a self-buff while the foe kept attacking. B advances a message box and cancels a move menu without spending PP, which took the measured loop from 35 key presses per battle round to 4.

### ROM: the battle move table is read, not guessed (#149)
- `glyphwerk.rom.moves.read_move` returns one entry of the battle move table: effect, power, type, accuracy, PP, effect chance, target, signed priority, the flags byte and the raw tail. The bot can then choose a move for any Pokémon instead of relying on a hand-made list. The built-in layout is the Radical Red 4.1 (CFRU) build: 12-byte entries, moves 1 to 355 at `0x250C10`.
- `check_table` pins three published moves far apart in the table (Pound, Thunderbolt, Earthquake), so another ROM image fails instead of answering with plausible numbers, and an id outside the table is refused. `offset`, `count` and `size` describe another build without copying the module. The tests use a synthetic table.

### Measure and fit a baked line without hand-tuned parameters
- `glyphwerk.gfx.stripfont.inspect_strip` measures a baked label from pixels alone: first and last inked column, ink runs, letter gap, word gaps, pitch, glyph box, shades and ink pixel count. `glyphwerk gfx stripfont-metrics` prints the numbers plus `word_space` (first word gap minus the letter gap), the value a recipe needs as `space`.
- `ink` (CLI `--ink 15,9,13`) names the palette indices that draw, so a sheet with a painted field behind the letters measures instead of collapsing into one run. On the 616x8 copyright ribbon that reads start 17, letter gap 1 and word space 3, exactly the `START`/`SPACE` the hand-written recipe carried; without it the same strip is one run and the shade census ties.
- `glyphwerk.gfx.stripfont.fit` tries the three layout models in order (one run per letter, proportional with searched word space and single-character insets, monospaced grid) and returns the first one that reproduces every pixel with one consistent art per letter. `glyphwerk gfx stripfont-fit` names the model, the space, the insets and every refusal; a failure lists what each model objected to instead of only the last.
- `blank` (CLI `--blank 1`) names the one palette index that is a painted field, so `--ink` can stay "everything else that draws". A harvested font then fills empty cells with the field (`StripFont.fill`) instead of the background, which is what repainting a ribbon needs; naming neither still measures one run, naming the background or an ink index is refused.
- `normalise` (CLI `--normalise 13:15`) folds palette aliases that mean one colour. A single dim white pixel otherwise reads as a second style and makes `build_font`/`fit` refuse; the whole German copyright sentence now fits that way.
- Blank columns between two cells can be read as part of the advance or of the word space, so several parameter sets may reproduce the same pixels; `fit` reports what it used, keeps the refusals and accepts a space hint when the measured `word_space` should decide. Tests pin the measured numbers and all three models on generated strips.
- Measured on the German 616x8 copyright ribbon: 65 runs for 65 letters, and `fit` reproduces all 348 text columns byte for byte with a harvested 25-glyph font (proportional, space 3, one-pixel comma inset).
- `glyphwerk.gfx.stripfont.probe_strip` (CLI `glyphwerk gfx stripfont-probe`) infers `blank` and `ink` from the pixels, so a sheet with a painted field needs no palette arguments either: the field is the non-background index that runs through every row and covers at least `field_coverage` (default 0.9) of the columns, full-height indices below that bar are reported as `rejected` with their column count, two qualifying bands are refused instead of guessed. `inspect_strip(probe=True)` and `fit(probe=True)` use it, take the same `field_coverage` bar and refuse a mixed call (pass `probe` or `ink`/`blank`, not both); `StripFit.inferred` records what was assumed. On the shipped German ribbon, `fit --probe` derives the hand-measured space 3 and comma inset from the pixels alone; on the English one the same probe finds field 1 and ink 9/15, and `fit` still refuses because that line kerns.

### Glossary: both sides of a term check are normalized the same way
- `glossary.TermBase.missing` compared a target the message box had split (`Prismania\nKaufhaus`, `Arena-\lLeiter`, `LEDYBAs`) against a glossary target written in one piece and reported a *missing term* although the translator had used it. The cause was asymmetric normalization: breaks and hyphens were stripped from the entry's target, the space inside `Prismania Kaufhaus` survived on the glossary side. `_plain` now removes breaks, `\.`, hyphens and spaces and case-folds, and both sides go through it.
- Measured on a shipped 12,780-entry German catalog: the same run reported 15 glossary errors before and 5 after; the 10 that disappeared are a term broken across a line break (7), a hyphenated compound whose second half is capitalized (2) and a Gen-3 species name in capitals (1). The remaining 5 are one real gap in the catalog and four English homographs (a dialogue `roar`, `Plus` the adverb, `Dark` inside a move name), which the caller has to scope; the comparison compares letters, not spelling, so `Vergiftung` satisfies `Gift`.
- Two tests pin the three split shapes and keep a wrong name reportable.

### `l10n build`: shared suffixes as their own entries (#139)
- A message that reuses the tail of a longer message is a catalog entry of its own. When the longer text changes, the shared tail takes a relocated copy and its pointer sites are retargeted instead of reading a cut fragment.
- The interior-reference scan now only treats a copy as its entry's reader after that copy really received the new bytes (it was written in place, or at least one of its pointers was retargeted). Copies that kept the source text still surface as interior references instead of hiding behind an older copy list.

### Report: numbers match the shipped build again
- [docs/REPORT_RADICAL_RED_2026-12.md](docs/REPORT_RADICAL_RED_2026-12.md) still carried the numbers of an earlier catalog and ROM. It now states what the shipped files actually contain: 12,780 entries (787,538 characters / 104,228 words), 235 translation batches, 7,976 entries that must move, 11,788 retargeted pointer sites, 577,795 relocated bytes of 1,375,712. Determinism is re-proven: two fresh builds and the shipped text ROM all hash to `9fa49531…d788`. Graphics: 6 of 8 text sheets proven on a native screen, 2 offline-only with their reason, `graphics_complete: false`. Bot coverage: 391 of 12,780 entries (3.059 %) over 103 traces.

### `gfx screens`: which referenced sheets were ever on a screen
- New `glyphwerk gfx screens` runs the on-screen tile comparison over a set of VRAM dumps (`--dump` repeatable, file or directory) instead of one, and reports coverage counts: `screened_streams`, `streams_with_tiles`, `seen_on_a_screen`, `seen_fully`, `never_seen`, plus the screens by name and the best rows. A sheet counts for a screen when `--min-ratio` (default `0.9`) of its useful tiles are present, because a 560-tile tileset never fits completely into the 798 available tile slots.
- `--inventory` needs the full `assets` list, exactly like `on-screen`: counting coverage from the ten-row summary would claim a ROM-wide result while seeing a fraction of the ROM. Reports offsets and counts only.
- Each row names the dumps it was seen on, and `--report-md` writes the coverage numbers as a Markdown table (`sheet`, `tiles`, `best`, `ratio`, `screens`). A total is not checkable on its own; the dump names lead back to a savestate. Never-seen sheets stay in the counts and are left out of the proof table.
- Measured on Radical Red 4.1 with eight dumps (overworld, battle, party list, party actions, item pocket, key-items pocket, Poké Ball pocket, Pokédex): 15 of 9,998 sheets with tiles on at least one screen, 14 of them completely; 9,983 never seen, which is expected because VRAM only holds one screen's worth of tiles.

### `gfx on-screen`: prove a sheet is loaded
- New `glyphwerk gfx on-screen` compares a decoded sheet with a VRAM dump and counts how many of its non-flat tiles are present. Used as the machine-checked half of "this label was seen on a real screen": `--sheet` gates one stream (optionally with `--min-ratio`), `--inventory` ranks every referenced stream, and `--sheet-bytes` reads the few uncompressed sheets that have no LZ77 header. Reports offsets and counts only, never pixels. On a Pewter City dump the top hit is the map tileset (519 of 560 tiles); a short cable-club dialog cannot fake a match because blank and flat tiles are ignored.
- One-sheet mode needs two matching tiles by default: a single non-flat tile occurs on any busy screen by accident. `--min-hits 1` lowers the bar for a genuinely one-tile sheet. `--tile-size 64` compares 8bpp tiles. `--pointer`, `--sheet-bytes`, `--min-ratio` and `--tile-size` are refused without `--sheet`, and the ranking now prints the same `top` list it writes into `--report` instead of dropping it.
- `gfx inventory --assets` writes every referenced stream as an `assets` list; the ranking refuses a summary-only inventory instead of screening ten rows while claiming the ROM.
- `--inventory` is one flag for two readers: `gfx on-screen` ranks the `assets` list and `gfx completion` reads the same report.

### `gfx screen --png`: look at a decoded screen without an emulator
- `python -m glyphwerk.gfx.screen --rom ROM --job JOB --png DIR` writes one 256x256 preview per screen job of the input ROM. With `--out-rom` the preview therefore shows the state before that run, never the patch. The pixels are the decoded 4 bpp palette indices, the palette is a grey ramp (index 0 white, higher indices darker) and not the game's colours. `--check` still measures only; `--png` may be combined with it or with `--out-rom`.
- The preview checks the job's listed pointer sites first, so a build that moved a sheet is refused with the site and both words instead of being previewed under the old name. `--check` uses the same guard.
- `examples/screen_preview_demo/run_demo.py` draws its own block letters into a synthetic 256x256 screen, compresses the tile block and tilemap, and shows the real CLI writing `demo.png`; `tests/test_screen_preview_demo.py` pins the indices. No game data.
- Tests in `tests/test_gfx_screen.py`: the round trip through `read_png` keeps the inked and the untouched index, a short buffer is refused, the CLI writes one file per job, a moved pointer fails by name, `--png` and `--check` run in one call, and a name that would leave the folder or repeat another job is refused.
- Job names are file names, not paths: `preview_path` rejects empty names, `.`/`..`, separators, null bytes and surrounding spaces, and two jobs with the same name are refused instead of overwriting each other. Names that differ only in case count as the same name, because macOS and Windows would write the same file.
- `--png` and `--read` are refused in one call: the preview shows the input ROM as measured, while `--read` follows the pointers of a built ROM.

### `gfx screen --read`: read a baked screen back to text
- `python -m glyphwerk.gfx.screen --check --alphabet out.json` writes the harvested letter art of a job; `--read --alphabet out.json --report r.json` transcribes every line band of a built ROM and compares it to the job's `new_text`. A run that matches no saved letter becomes `?` with its x position in `unknown`, and the command exits 1. A wrong or clipped glyph is named instead of read as "close enough".
- `alphabet_to_dict` / `alphabet_from_dict` keep the art as validated JSON: one-character keys plus `.final` (the wide sentence period, kept apart from the ellipsis dot), one width per art, only the three cells the model knows. `--height` sets the band rows (default 16, the ending screen's face is 20); `--read` refuses to be combined with `--check` or `--out-rom`.
- `harvest`, `replay` and `transcribe` agree on the game's clipped shadow column: only a line's last run may differ in that one column, and `harvest` keeps the fuller art regardless of line order. A clipped shadow mid-line still fails. The six Link screens now measure in one pass (19 lines, 41 arts) instead of one per screen.
- Tests in `tests/test_gfx_screen.py`: round trip through the alphabet, a painted space, an unmatched run at its x, the JSON guard, the CLI report with its exit codes, and both sides of the clipped-shadow rule.

### `gfx screen --scan`: find screens without an offset table
- `glyphwerk.gfx.screen.find_screens` and `python -m glyphwerk.gfx.screen --rom GAME.gba --scan` find a screen by its shape: two adjacent words that point at an LZ77 tile block and a 32x32 tilemap whose every entry names a tile the block holds. A lone pointer or a sheet without its map fails the check, so the pair is found without knowing where the record lives. On the Radical Red build the walk finds 18 screens, 7 of them draw text (all 7 are translated), where a sheet-at-a-time inventory of the same ROM reported 0 readable text sheets. The seven are also the only screens whose sheet holds a whole letterform family (20 or more distinct donor masks), so the two rules name the same seven.

### `gfx completion`: the graphics end state as one recomputed verdict
- `glyphwerk gfx completion --inventory … --coverage … --objects … --gate … --status … --out … --report …` joins the five audit reports (LZ77 inventory, OCR coverage, OBJ-frame screen, asset gate, text-sheet manifest) into one JSON record plus a Markdown table. Counts, offsets and flags only, no ROM bytes and no decoded pixels.
- The verdict is computed, not retyped: readable words left, text sheets proven only offline, dropped/added asset sites and unexpected gate changes each become a named open point. `--strict` exits `1` when the verdict is not complete, so a release script can stop on it.
- Every input is checked by key and version before use; a report from another schema is named by its own key instead of reading as a zero. A payload written before the field existed is read as version 1 and listed under `report_versions`, so a mixed report set stays visible.
- `asset_set_carries_over` states whether the OCR counts measured on the base asset set apply to the patched build: only a gate with no dropped and no added site proves it.
- `tests/test_gfx_completion.py` pins the join on synthetic reports: one offline sheet blocks the complete flag, a dropped site blocks the carry-over, a missing key is refused by name, and `--strict` returns `1`/`0` as documented.

### Asset QA demo
- `examples/asset_qa_demo/run_demo.py` builds a synthetic 64 KiB image (own block-letter sign and icons, GBA addressing, no ROM) and patches it twice. The careless build writes a grown sign in place and destroys the badge icons behind it. Both builds pass size, self-decode and `gfx_pointers` checks; `glyphwerk.gfx.assetdiff --strict` passes the careful build and names both badge pointer sites as `dropped` in the careless one. See [docs/QA_DEMO.md](docs/QA_DEMO.md); `tests/test_asset_qa_demo.py` pins the result.

### Hosted workshop: work package and demo atlas (#113)
- [docs/HOSTED_WORKSHOP.md](docs/HOSTED_WORKSHOP.md) maps the hosted review workshop: goal and limits, what already exists, the data model inside and outside the atlas, the consensus rule and 19 numbered tasks with acceptance criteria, including schema migrations and a concurrent-write load test for the atlas.
- `glyphwerk atlas demo ATLAS [--texts N] [--seed S]` writes a synthetic atlas without a ROM: all text statuses, AI drafts, context with and without the required fields, open suggestions and weighted votes. Rows go through `import_jsonl`, the same seed gives the same rows.

### Zero-install review workshop
- `web/review/` is a static page for community review: ten cards, two verdicts (`Passt` / `Ändern`), no account, no download, no Python. Escapes and the game's line/page layout are shown side by side, the source is revealed on request, and a comment field opens on `Ändern`.
- The page holds no game text. It fetches `cards.json` built by `l10n review-pack` from the private catalog, and falls back to invented `demo-cards.json` when that file is missing. Verdicts stay in `localStorage`; the export is the same `catalog_sha256` + `decisions` shape the apply step already validates.
- Card order is a stable pseudo-random spread keyed by the catalog hash; `--skip` drops ids a previous export decided and `--limit` bounds the shipment.
- `web/review/build-standalone.mjs` builds the whole page into one HTML file with the payload inlined, so it opens from `file://` with no server and no `fetch`. The hosted variant is unchanged; verdicts still live in `localStorage` and leave only through the export button.
- See [docs/REVIEW_WORKSHOP.md](docs/REVIEW_WORKSHOP.md).

### `gfx ribbon`: repaint a proportional baked ribbon
- `glyphwerk gfx ribbon --rom IN.gba --job ribbons.json --out-rom OUT.gba [--check]` reads a baked copyright strip as one row-major line, measures the proportional advance from the ink gaps, harvests every letter and refuses a donor whose own text does not reproduce its pixels. English company names are copied as pixel spans.
- Without a `limit` in the job the slot is the length the stored stream occupies, so a grown German text cannot overwrite the asset behind it; the clear pass covers the whole strip including column 0.
- `limit` is an absolute ROM address; the report reports the remaining slot as `limit_bytes`. A `limit` before the sheet is refused instead of turning into a negative slot, and text or a copied span that would run past the strip is an error before any byte is written. A `null` limit means the stored slot, a negative `gap` is refused, and every `extra_glyphs` span must lie inside the ribbon.
- A job file may name one ribbon without the `jobs` wrapper, and top-level `extra_glyphs` reaches the job like the other manifest defaults. Every text part is rendered at the cursor, so a line made of several text/gap/keep parts works; copied spans land at the cursor, so the German text may reuse the columns the English name originally occupied, and only the strip width bounds the line.

### `l10n width`: pages taller than the window
- `width_audit` now also counts the lines of every page against the window's `max_lines` (or a `--max-lines` override). A fixed page (`\n`) does not scroll, so a third line is clipped; a page with `\l` scrolls on purpose and stays silent. Only growth over the source page is reported, so pre-existing English pages with more lines do not fail the audit. The report adds `overfull_page_entries` and `overfull_pages`.

### Studio: the local workshop (#114)
- `glyphwerk studio import | open | export | receive`: one atlas per hack project, edited in the browser on `127.0.0.1`. Texts and pointer sites are imported straight from the ROM, which is registered by hash only. See [docs/STUDIO.md](docs/STUDIO.md).
- Every save records its author, the target it was made against and whether it replaced an AI draft. A save against a stale base, and every row of an incoming exchange package, becomes an open suggestion that the owner takes over or rejects.
- The owner shares texts explicitly. `export exchange` writes only those, in the `glyphwerk-exchange` v1 format of the online workshop.
- `export ops` builds the selected texts with `l10n build` and its gates and returns a SHA-pinned operation file, checked by applying it again. `export style-pairs` writes human corrections of AI drafts for a style learner.
- `glyphwerk.rom.operations.operations_from_diff`: an operation file from two ROMs of the same size; nearby changes are merged into one operation.

### `l10n build` pool gates (#87)
- A full free-space pool no longer crashes the build with `MemoryError`. Each entry that does not fit becomes a problem, is listed in `no_space_entries`, and the build goes on, so one run shows every entry that needs space. No ROM is written; the report is.
- New gate `glyphwerk.gates.pool_targets`: every retargeted pointer must land inside a declared pool and on bytes that were free (`0xFF`) in the base ROM. `l10n build` runs it on its own relocations (`gates.pool_targets`); other build tools can pass their changed sites and pools. Reviewed exceptions must still match.

### `l10n build` pointer gates (#86, #88, #42)
- Interior references: before writing, the build lists every ROM word that points *into* a changed string (in-place copies and copies left behind by a relocation). Each one is a problem unless `--pointer-review` classifies it as incidental `data`; real readers and stale reviews keep blocking (#86).
- A word that points at the first byte of another catalog entry is that entry's own reader, not an interior reference. Shared suffixes can therefore be translated as their own entry: the word keeps pointing at the suffix, the containing string grows and moves.
- A shared suffix is relocated when the containing string stays in place. Two entries whose copies nest cannot both be written where they are: the containing string writes over the suffix. The inner entry now always takes a relocated copy, its sites are retargeted, and the readback checks its new home.
- Skipped pointer sites are listed per entry with their reason (`header`, `table_base`, `gfx`, `stale`). Skipped sites that the game still reads are reported as `missing_relocations`; `--strict-relocations` turns them into problems for release builds (#88).
- `docs/GUARDED_RELEASE.md` shows one script operand and one incidental data pattern with the same target, and a test proves that only the reviewed data case passes (#42).

## 1.0.0 (2026-12-08)

The localization release. Glyphwerk is now a full pipeline for translation teams: standard exchange formats, official terms, AI drafts with your own API key or a local model, human review with consensus, coverage per kind of text, progress you can see, and graphics without hex work. Everything is checked against the game's font, windows and byte budget. No breaking changes for existing profiles, operations files or gates.

### Translators work in the tools they know (#43, #44)
- `glyphwerk l10n export` / `import`: gettext PO and XLIFF 2.0 for Weblate, Crowdin, Lokalise, Phrase, memoQ, Trados and Poedit.
- The import refuses entries whose source changed, unknown ids and unconfirmed (fuzzy/initial) translations. Unsafe XML (DOCTYPE, entities, inline markup) is rejected.
- `glyphwerk l10n check` checks every string: font encodability, control-code parity, width and lines per page, byte budget. With `--format github` the findings appear as PR annotations.
- `placement: "relocate"` marks a string the project has decided to move; an over-budget string then gives a `relocation` warning instead of a `byte-budget` error (#70, Maria).

### Audit line widths (#77)
- `glyphwerk l10n width` measures every translated entry against a window, even when the catalog has no `window` fields: a default window, per-entry overrides, a pixel-limit override, category exclusions, per-category counts and the widest entries.
- `--strict` fails CI on overflow. Line counts are not audited, because scrolling texts may use more lines than the box shows at once.
- Native calibration: the standard message box fits 208 px per line; a 241 px German line was clipped mid-word on hardware-accurate mGBA. Full-screen help text is audited separately at 232 px.

### Official terms (#46, #48, #68, #69, #73)
- `glyphwerk l10n glossary` builds a term base from the PokeAPI CSV export (species, moves, items, abilities, types, natures).
- The glossary records the SHA-256 of every CSV file it read. `--write-pin` / `--pin` pin the PokeAPI snapshot, so a later build refuses changed, missing or extra files (#73).
- `l10n check --glossary` enforces the term base, optionally per category. Spaces and hyphens count as the same separator, so a longer name masks the shorter one inside it (#69, Maria).
- `glyphwerk l10n fill` prefills entries whose whole source is one unambiguous term and marks them as AI drafts (#68, Maria).
- `display` forms for fixed slots, such as a full name plus the short form that fits; a display that is not a real abbreviation gives a warning.
- `glyphwerk dex-official` fills Pokédex entries with the official PokeAPI flavor texts that fit the Pokédex window: the version of the source text first, then other versions, repairs listed per entry, never a silent shortening, and a `--check` gate. Offline from the CSV export by default, online with a cache on request ([docs](docs/POKEDEX_OFFICIAL.md)).
- Dev container for a zero-setup start.

### Build the checked catalog (#76)
- `glyphwerk l10n build` writes a catalog into a base ROM from the pointer-site manifest: in-place inside each string's own source footprint, one shared relocated stream per grown entry, retargeting only safe pointer sites, byte-exact readback and the binary gates.
- Manifest budgets such as `max_bytes` are never trusted for writes; the encoded source length decides the footprint. Header, table-base and LZ77-graphic sites are skipped, and a grown entry with no safe site fails the build.
- `--dry-run` verifies, reports and hashes without writing a ROM. The JSON report is deterministic.

### Release patches without an external tool (#81)
- `glyphwerk release create | verify | info` builds `<id>-<version>.bps` with a pure-Python BPS writer, decodes the patch again before writing it, and merges a deterministic `index.json`.
- The reader checks source size and the source, patch and target CRC32.
- `web/patcher.html` applies a patch in the browser, locally, with no upload. A Node self-test checks it against the Python writer.
- `glyphwerk bps create | apply` uses the same pure-Python code; with `--flips-bin` it calls an installed Floating IPS instead. No GPLv3 binary is bundled.

### Runtime text coverage from traces (#82)
- `glyphwerk bot coverage --catalog … --trace …` reads both trace layouts of the mGBA instruments and matches visible lines against a catalog.
- Matching is strict: whole lines only, short labels must fill a line, and placeholders such as `[#FD01]` are wildcards.
- The report gives totals per category, covered and missing ids, and strings that were seen but are not in the catalog, as leads for extraction gaps or tile graphics.

### Coverage per kind of text (#71)
- `glyphwerk l10n coverage --by-category` checks a catalog against a list of 58 Gen-3 text categories (name tables, descriptions, dialogue, menus) and reports each one as missing, incomplete or complete.
- Expected counts come from `{"category": n}` or from a reference catalog, so a half-extracted table shows up as incomplete. Output as JSON or a Markdown table; `--strict` for CI.

### Windows and placeholders (#72)
- Profiles can keep a reserve per window (`reserve_px`) and give each window its own placeholder sizes (`placeholders`): a length limit times the widest glyph, a measured maximum, prefixes and extra room. The width check then measures every line with the longest possible names.

### Text extraction and new games (#63, #66)
- `glyphwerk extract` turns pointer-referenced text into a private catalog plus a pointer-site manifest, with strict validation and deduplication. The output stays in your private project (#66, Maria).
- A script-referenced field prompt directly behind a bytecode operand is extracted as its own message when it starts like a sentence and no longer accepted string covers it. `0x02` is both an operand and the letter `Á`, so the old boundary check dropped such text.
- `glyphwerk onboard` drafts a planning profile for a ROM hack from structural facts. The report holds only counts, sizes and the input SHA-256; planning profiles cannot patch a ROM (#63, Maria).

### Languages (#45, #62)
- GBA game and language planning profiles: CFRU and Gen-3 bases (#45).
- Language profiles for English, German, French, Italian and Spanish; `glyphwerk language list | check | plan` checks a text or a catalog against a target alphabet. Russian and Simplified Chinese stay planning profiles; `language plan` drafts a one-byte remap from free slots without recycling Latin glyphs (#62, Maria).

### AI drafts with your own API key or a local model (#47, #53, #57, #65)
- `glyphwerk ai suggest` drafts untranslated entries through an API with your own key (Anthropic, any OpenAI-compatible endpoint) or through a local model. The key is read from an environment variable and never stored.
- Local models: Ollama, a llama.cpp server or a GGUF file loaded in-process, pinned with SHA-256. Local endpoints must be loopback unless `allow_remote` is set (#65).
- Every draft passes the game checks. Failing drafts get one retry with the findings. Accepted drafts stay marked `review: ai` until a person confirms them.
- Routing over several providers, accounts and instances: provider chains, own call caps, failover, a circuit breaker, parallel batches, and quota stops from a usage file per account. `routing.strategy: "quota"` sends each batch to the account furthest from its stop threshold.
- `--style` puts the review team's house style into the prompt.
- Agent skills for Claude Code (`skills/*/SKILL.md`) and `skills/AGENTS.md` for Codex and other agents: translate a batch, fix check findings, build the glossary, prepare review.

### Review and progress (#55, #56)
- `glyphwerk l10n review` is a local browser workshop on 127.0.0.1:
  - cards with live checks, comments and approvals by name;
  - `--consensus 2` for two-person sign-off; entries with errors cannot be approved;
  - team style rules (sentence length, phrases to avoid, preferred words). The German example rules were measured from 309 reviewer edits.
- `glyphwerk l10n stats` reports coverage per group, AI drafts waiting, errors per rule, contributions per person, achievements and next steps. Output as JSON, a static HTML page and a shields.io badge; `--previous` shows the change since an earlier run.

### Graphics without hex work (#58, #60)
- `glyphwerk gfx describe | export | import | label` with an asset manifest (offset, LZ77, 4/8bpp, palette, capacity, source hash, pointers).
- Indexed PNG round trip. Import writes byte-guarded operations and refuses size, palette, index-range, hash and space violations. Unchanged pixels never rewrite stored bytes.
- `gfx label` sets a caption with the game font and width table.
- `runtime_indices`: import refuses pixels on palette indices the game recolours at runtime, such as lit windows at night (#60).
- `gfx import --relocate-to`: a grown LZ77 block moves to free space with a 16-byte margin, listed pointers are rewritten, the old block stays untouched (#60).
- `gfx inventory` counts every LZ77 graphic the ROM really references and, with `--window MIN:MAX`, the share a renderer or OCR pass never looked at - so "no text graphics left" is a number instead of an assumption.
- `gfx sheet-label` repaints words that are pixels inside a compressed sheet: the font is measured from the visible English, `glyphs` supply letterforms German needs, `source_sha256` pins the strip and `relocate` moves a grown sheet with its pointers.
- `gfx harvest-glyphs` collects those missing letterforms from another measured strip and writes a `glyphs` fragment a job can paste: a donor only counts when its own text is reproduced pixel for pixel, two donors may not disagree about a letter's art, and the widest advance wins because a trailing glyph can only be measured with the minimum gap.
- `gfx sheet-label` now batches a sheet: every job on it is painted before the sheet is compressed and placed once, so a label that shrinks the stream no longer makes a later label look too big for a sheet that still fits. `align: "center"` centres a word in a fixed plaque, `clear: "ink"` repaints only the old letterforms so a frame and the scenery inside it survive, and top-level `font`/`glyphs` are shared defaults for many labels on one sheet.
- `clear_rows`/`clear_cols` are documented and enforced as `[start, end)`: centring uses the same exclusive end as painting, so a centred word is no longer one pixel off and a word wider than its clear range is refused instead of silently cut. `proportional: true` exposes the proportional-line fitter (mixed letter and word gaps, `insets` for cells that start left of their ink) as a job field; `monospace` and `proportional` are mutually exclusive, and a `capacity` written as hex no longer crashes the sheet reader. A relocation that finds no free block reports the sheet names instead of a bare `MemoryError`.

### Safety, bot and project
- Guarded in-place ROM operations with interior-reference checks, plus native print evidence (#37).
- `glyphwerk bot header` builds the mGBA harness header from a profile; `wram_bpre` values now reach the Lua script (#64, Maria).
- Issue forms for language requests, game and ROM-hack profiles and starter tasks (#39).
- CI checks relative Markdown links (#54, thanks @NginxL).
- Tests: CLI smoke tests, Western romance letters, LZ77 and 4bpp edge cases (#32, #33, #34, thanks @zzheng0823-lgtm); a one-line error for invalid hex in `glyphwerk decode` (#36, thanks @Iamgs05); LZ77, byte scanning, repository scan, BPS wrapper and table errors (#61, Maria).
- A planning profile for a 32 MB FireRed hack. Its header still says BPRE, but no address is carried over until it is measured against a pinned build, so `require_verified_rom()` rejects the profile (#78, Maria).
- A case study of that hack: what the toolchain gained, the first natively verified text-graphic edits, and an honest progress report with the weights behind the estimate. Counts only, no ROM, save, patch or game text (#78, #79, #80, Maria).

### Known issues
Found while checking this release; each is tracked as an issue and is due before or right after the tag.
- **BPS (#81, fixed in #89):** the number encoding and the SourceCopy/TargetCopy offsets did not follow the BPS format. Patches from `glyphwerk release` round-tripped in Glyphwerk and in the web patcher, but Floating IPS and other BPS patchers rejected them, and Glyphwerk could not read their patches. Fixed after 1.0.0; until you are on that commit, build public patches with `glyphwerk bps create --flips-bin …`.
- **`l10n build` (#76):**
  - An in-place write does not yet check pointers that reach into the middle of a string.
  - A full free-space pool raises an error instead of reporting the entry.
  - Pointer sites that are skipped on relocation appear only as a count in the report.

### Thanks
Maria (@mariaacore) wrote the tests of #61, the language profiles, text extraction, ROM-hack onboarding, the harness fix, planned relocation, the glossary improvements, the catalog build (#76), the release patches and web patcher (#81), runtime trace coverage (#82) and the case study (#78–#80) in this release. Thanks also to DMkiller, Leitplanke and Fabian (see the README).

**Full changelog:** v0.1.2...v1.0.0
