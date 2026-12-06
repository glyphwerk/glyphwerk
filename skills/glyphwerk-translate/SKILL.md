---
name: glyphwerk-translate
description: Draft translations for a Glyphwerk translation catalog (GBA ROM hacks and games) with the team's own API keys or local models, checked against the game's font, windows, byte budget, glossary and house style. Use when asked to translate a batch of catalog entries, fill untranslated strings, or run glyphwerk ai suggest.
---

# Draft a batch of translations with Glyphwerk

Glyphwerk checks every draft against the game. Your job is to plan the run, keep it inside the team's quota, and hand the drafts to people for review. Never mark AI drafts as reviewed yourself.

## Steps

1. **Find the inputs.** Ask for or locate: the catalog JSON (`entries` with `id`, `source`, `target`, `window`), the game profile (`profiles/*.json`), the AI config (`glyphwerk-ai.json`), and if present a glossary (`terms_*.json`) and style rules (`style_*.json`).
2. **Check what is usable.**
   ```bash
   glyphwerk ai providers --config glyphwerk-ai.json
   ```
   If every provider shows `quota_stop` or is not installed, stop and report the reasons. Do not switch to a paid API on your own.
3. **Plan without calls.**
   ```bash
   glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile PROFILE \
     --glossary terms.json --style style.json --limit 200 --dry-run
   ```
   Report the batch count and prompt size. Ask before a run that is larger than the user asked for.
4. **Draft.**
   ```bash
   glyphwerk ai suggest --config glyphwerk-ai.json --catalog catalog.json --profile PROFILE \
     --glossary terms.json --style style.json --limit 200 --out catalog.json
   ```
   Exit 0: all drafts accepted. Exit 1: some rejected (listed with their findings). Exit 3: budget or quota stopped the run; report which provider and why.
5. **Report.** Accepted count, rejected ids with the reason, `accepted_by_provider`, and `usage` per provider. Then point to review: `glyphwerk l10n review` or the team's translation tool.

## Rules

- Keep control codes (`{PLAYER}`, `[#..]`, `\n`, `\l`, `\p`) exactly. Glyphwerk rejects drafts that change them.
- Accepted drafts carry `"review": "ai"`. Only a person removes it, by approving in the review workshop or confirming in Weblate, Crowdin or Poedit.
- The catalog may hold game text. Do not paste it into issues, chats or public places.
- Respect `--limit` and the budget. Prefer `routing.strategy: "quota"` when the team has several accounts with quota data.
