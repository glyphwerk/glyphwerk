# Glyphwerk for coding agents (Codex, Gemini CLI and others)

Copy this file into your project as `AGENTS.md` (or append it). The same workflows exist as Claude Code skills in `skills/*/SKILL.md`.

## Ground rules

- Game text and ROMs stay private. Never commit them, never paste them into issues or chats.
- Every translation passes `glyphwerk l10n check` before it counts. Errors block, warnings guide.
- AI drafts carry `"review": "ai"`. Only people approve them (`glyphwerk l10n review` or the team's translation tool). Never set `reviewed_by` or remove the mark yourself.
- Stay inside the team's budget: plan with `--dry-run`, respect `--limit`, and stop when `glyphwerk ai providers` shows every provider at its quota stop.

## Tasks

| Task | Commands | Done when |
|---|---|---|
| Translate a batch | `glyphwerk ai providers --config C`; `glyphwerk ai suggest --config C --catalog K --profile P --glossary G --style S --limit N --dry-run`, then without `--dry-run` and with `--out K` | exit 0, or rejected ids reported with reasons |
| Fix check findings | `glyphwerk l10n check --catalog K --profile P --glossary G --style S`, edit `target`/`display` per finding, re-run | `"ok": true` |
| Build the glossary | `glyphwerk l10n glossary --pokeapi-csv pokeapi/data/v2/csv --source-lang en --target-lang LANG --out G`, then review project renames | terms reviewed, hand changes listed |
| Prepare review | `glyphwerk l10n stats ... --html progress.html`; group AI drafts by errors, style hints, clean; propose human wording | report with next steps |

Details: `skills/glyphwerk-translate/SKILL.md`, `skills/glyphwerk-check-fix/SKILL.md`, `skills/glyphwerk-glossary/SKILL.md`, `skills/glyphwerk-review/SKILL.md`.
