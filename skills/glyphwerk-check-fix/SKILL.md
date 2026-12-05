---
name: glyphwerk-check-fix
description: Run Glyphwerk's game checks on a translation catalog and fix the findings (unencodable characters, control code mismatches, lines too wide, too many lines, byte budget, glossary, display forms, style). Use when a glyphwerk l10n check fails, CI shows glyphwerk annotations, or someone asks to make translations fit the game.
---

# Check a catalog and fix what fails

## Steps

1. **Run the checks.**
   ```bash
   glyphwerk l10n check --catalog catalog.json --profile PROFILE --glossary terms.json --style style.json
   ```
   The JSON output lists `findings` with `id`, `code`, `severity` and `message`. Errors block a build, warnings do not.
2. **Fix by code**, one entry at a time, changing only `target` (or `display`):

   | Code | Fix |
   |---|---|
   | `unencodable` | Replace the named characters with ones the game font has (for example `„“` → `""` if the font lacks them). |
   | `control-codes` | Put back exactly the codes the source has; do not add new ones. |
   | `line-too-wide` | Move the line break (`\n`) or choose a shorter word. Keep the meaning. |
   | `too-many-lines` | Start a new page with `\p` or shorten. Respect the window's line count. |
   | `byte-budget` | Shorten until the text plus terminator fits `max_bytes`. |
   | `glossary` | Use the official term from the message. Do not invent synonyms. |
   | `display-form` | Make `display` a real abbreviation of `target` (same first letter, letters in order). |
   | `style-*` | Warnings from the team's style rules: shorter sentences, avoid listed phrases. Follow them unless the character's voice needs otherwise. |
   | `untranslated` | Leave it, or draft it with the `glyphwerk-translate` skill. |

3. **Re-run** the check until `"ok": true`. Report what you changed per id.

## Rules

- Never edit `source` or `id`. A changed source means the export is stale; re-export instead.
- A fixed AI draft keeps `"review": "ai"`; people still have to approve it.
- Static checks are necessary, not sufficient: for a release, follow the project's native render proof (`docs/GUARDED_RELEASE.md`).
