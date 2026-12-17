---
name: glyphwerk-decomp
description: Translate a decomp-based ROM hack (pokeemerald, pokefirered and forks) with Glyphwerk - extract source text into a catalog, check and draft it, write approved targets back and build. Use when the hack ships as source code with a Makefile instead of a patch for a base ROM, or when someone asks to translate a decomp project.
---

# Translate a decomp hack

## Steps

1. **Confirm it is a decomp.** The checkout has a `Makefile`, `data/` with `*.inc` files and `src/*.c`. Build it once unchanged (`make`) and note the ROM checksum; if the original does not build, stop and report.
2. **Extract.**
   ```bash
   glyphwerk decomp extract . --out catalog.json --language LANG --window msgbox_standard
   ```
   Report the counts (assembler and C texts). Keep `catalog.json` out of public repositories.
3. **Glossary and checks.** Build the term base with the `glyphwerk-glossary` skill, then `glyphwerk l10n check --catalog catalog.json --profile PROFILE --glossary terms.json`.
4. **Draft** with the `glyphwerk-translate` skill (budget first, `--dry-run`, then real). Fix findings with `glyphwerk-check-fix`.
5. **Review.** People approve drafts (`glyphwerk-review`). Only approved entries are written.
6. **Write back and build.**
   ```bash
   glyphwerk decomp apply . --catalog catalog.json --dry-run
   glyphwerk decomp apply . --catalog catalog.json
   make
   ```
   Exit code 1 means `drift`: the source changed since extraction. Re-extract, carry the targets over by id and source, never force.
7. **Prove it in the game.** Boot the built ROM, take before/after screenshots of changed scenes, and run the bot if the project has one (`docs/BOT_HARNESS.md`).

## Rules

- Never edit `source`, `id` or `origin` in the catalog.
- Never pass `--include-ai` for a release; it is for local test builds only.
- Commit translated source files on a branch and open a pull request; do not push to the hack's main branch.
- Details: `docs/DECOMP.md`.
