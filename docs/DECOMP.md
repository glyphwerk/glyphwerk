# Decomp projects

Many newer Gen-3 hacks are built from a decompilation (pokeemerald, pokefirered and their forks). Their text does not sit in a finished ROM but in source files, and the project's own `make` builds the ROM. Glyphwerk reads that text into a normal catalog, so every later step is the same as for a binary hack: checks, AI drafts, PO/XLIFF exchange, review workshop. Approved translations are written back into the source files; then you build as usual.

## What is read

| Where | Form | Catalog id |
|---|---|---|
| `*.inc`, `*.s` | a label line, then one or more `.string "..."` lines | `path:Label` |
| `*.c`, `*.h` | `_("...")` or `COMPOUND_STRING("...")`, also `_("a" "b")` | `path:VariableName`, else `path:L<line>` |
| `*.pory` | `.string` lines in `raw` blocks, and `format("...")` | `path:Label`, else `path:L<line>` |
| `*.c`, `*.h` | the same with `#if` / `#else` / `#endif` between the literals | one entry per piece: `path:VariableName:piece1`, `:piece2` |

Folders `build`, `tools`, `.git` and `node_modules` are skipped, and so is the top-level `test` folder (unit-test fixtures; `--include-tests` reads it). `--exclude PATH` leaves out more folders or files. A trailing `$` (end of string) is stored as terminator and not shown to translators. Text keeps the decomp notation, which is also Glyphwerk's codec notation: `\n` new line, `\l` scroll, `\p` new page, `{PLAYER}` and other placeholders.

## Steps

```bash
glyphwerk decomp extract path/to/hack --out catalog.json --language de --window msgbox_standard
glyphwerk l10n check --catalog catalog.json --profile PROFILE --glossary terms.json
glyphwerk ai suggest --config ai.json --catalog catalog.json --profile PROFILE --glossary terms.json --limit 50 --dry-run
glyphwerk l10n export --catalog catalog.json --out de.po           # or review in the workshop
glyphwerk decomp apply path/to/hack --catalog catalog.json --dry-run
glyphwerk decomp apply path/to/hack --catalog catalog.json
make                                                                  # the hack's own build
```

`extract` never overwrites an existing catalog. `apply` writes only entries with a `target` that differs from `source`. AI drafts (`"review": "ai"`) are skipped unless you pass `--include-ai`. File line endings (LF or CRLF) are kept.

## Safety

- **Fail-closed:** before writing, `apply` reads the text at the recorded place again. If it no longer equals the catalog's `source` (someone changed the file, or the line moved), the entry is reported under `drift` and nothing is written for it. Exit code 1. Re-extract and merge instead of guessing.
- **No real line breaks** in a target: use `\n`, `\l`, `\p`. A target with a raw line break is refused.
- **Width and lines** are checked by `l10n check` with the profile's font, exactly as for binary hacks. Decomp entries carry `"placement": "relocate"`: the build system places text, so there is no in-place byte budget.
- Game text stays in your checkout. Never commit the extracted catalog to a public repository unless the hack's authors allow it.

## Poryscript

Projects with [Poryscript](https://github.com/huderlem/poryscript) keep map scripts in `scripts.pory`; `make` generates `scripts.inc` from it. Glyphwerk reads and writes the `.pory` and leaves the generated `.inc` alone. `format("...")` wraps the text itself, so write its target without `\n`. Quoted text that is in neither form is printed and listed under `skipped`.

## Measured on pokeemerald

Tested on a shallow clone of `pret/pokeemerald` (December 2026):

- `decomp extract` found 17,233 texts (7,952 in assembler `.string` blocks, 9,281 in C) in 13 seconds, with no duplicate ids.
- `decomp apply` with five changed entries (a berry name, two multi-line signs, two battle messages with placeholders) changed exactly those five source lines. Control codes, `{B_BUFF1}`-style placeholders and the `$` terminator stayed intact; a multi-line block was written back line by line.

## Limits today

- Text built at run time from several pieces is extracted piece by piece; the context field is empty. Add context in review.
- Macros other than `_()` and `COMPOUND_STRING()` are not read yet. Open an issue with the macro name.
- A call that mixes text with another macro, such as `_("for " TURNS " turns")`, is not read. `extract` prints file and line and lists it under `skipped` in the catalog. Translate those by hand.
- Pieces of a text split by `#if` are parts of one sentence. Read them together in review, and check the line width in the game.
- Comments between two literals of the same text are lost when that text is translated. Comments before and after it stay.
- Graphics with baked-in text (title screens, signs) need the graphics tools (`docs/GRAPHICS.md`).
