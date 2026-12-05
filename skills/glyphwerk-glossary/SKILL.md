---
name: glyphwerk-glossary
description: Build and maintain a Glyphwerk term base (official names of species, moves, items, abilities, types, natures) from the PokeAPI CSV export, review it for the project, and enforce it in checks and AI drafts. Use when asked for official terms, a glossary, consistent names, or PokeAPI data in a translation.
---

# Build and enforce the glossary

## Steps

1. **Get the PokeAPI data** (CSV export, no API calls needed):
   ```bash
   git clone --depth 1 https://github.com/PokeAPI/pokeapi.git
   ```
   The files are in `pokeapi/data/v2/csv`.
2. **Build the term base** for the target language (PokeAPI language identifiers such as `de`, `fr`, `es`, `it`, `ja`, `ko`, `zh-hans`):
   ```bash
   glyphwerk l10n glossary --pokeapi-csv pokeapi/data/v2/csv --source-lang en --target-lang de --out terms_de.json
   ```
3. **Review it for the project.** ROM hacks rename things on purpose. Remove or change terms the hack does not use, and add project terms by hand: `{"source": "Bag", "target": "Beutel", "kind": "menu", "categories": ["menu"]}`.
4. **Enforce it** in every check and draft with `--glossary terms_de.json` (`l10n check`, `l10n stats`, `l10n review`, `ai suggest`).
5. **Report** the number of terms per kind and every term you changed by hand, with the reason.

## Rules

- Official terms win over a translator's preference, unless the project decided otherwise; write such decisions into the glossary, not into single entries.
- One source term may have several accepted targets (a type and a move with the same English name).
- Keep the PokeAPI license and attribution in the project's notices.
