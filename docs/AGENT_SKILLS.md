# Agent skills: Glyphwerk workflows for Claude Code, Codex and others

Teams that work with AI agents get the Glyphwerk workflows as ready-made instructions. The agent then runs the right commands in the right order, stays inside the budget and leaves approvals to people.

| Skill | What the agent does |
|---|---|
| [`glyphwerk-translate`](../skills/glyphwerk-translate/SKILL.md) | Checks providers and quota, plans with `--dry-run`, drafts with glossary and house style, reports accepted and rejected drafts per provider. |
| [`glyphwerk-check-fix`](../skills/glyphwerk-check-fix/SKILL.md) | Runs `l10n check` and fixes each finding code (font, control codes, width, lines, bytes, glossary, display forms, style). |
| [`glyphwerk-glossary`](../skills/glyphwerk-glossary/SKILL.md) | Builds the term base from the PokeAPI CSV export, reviews project renames, enforces it everywhere. |
| [`glyphwerk-review`](../skills/glyphwerk-review/SKILL.md) | Reports progress, pre-sorts AI drafts, proposes more natural wording, starts the review workshop for a named person. |
| [`glyphwerk-decomp`](../skills/glyphwerk-decomp/SKILL.md) | Translates a decomp hack: extracts source text into a catalog, checks and drafts it, writes approved targets back fail-closed, builds with the hack's own `make`. |
| [`glyphwerk-lead`](../skills/glyphwerk-lead/SKILL.md) | Leads several agents for one human owner: decisions file, budget, kickoffs, backups, gates before anything public, honest reports. |
| [`glyphwerk-release`](../skills/glyphwerk-release/SKILL.md) | Accepts a build byte by byte against the last release, checks the title version and every after-image, publishes and reads back every file, archives older releases. |

The last two describe the working rules that took the German Pokémon Unbound translation to its final release; they fit any team that works with AI agents and one person who decides.

## Install

- **Claude Code:** copy the folders to `.claude/skills/` in your project (or `~/.claude/skills/` for all projects).
  ```bash
  mkdir -p .claude/skills && cp -r path/to/glyphwerk/skills/glyphwerk-* .claude/skills/
  ```
- **Codex, Gemini CLI and other agents that read `AGENTS.md`:** copy [`skills/AGENTS.md`](../skills/AGENTS.md) into your project or append it to your existing `AGENTS.md`.

## Spending a team's budget wisely

Several providers (for example two API keys and a local model) can share one role. With `"routing": {"strategy": "quota"}` each batch goes to the account that is furthest from its stop threshold, measured from the team's quota file; providers without quota data (an API with only its own `max_calls`, a local model) come after them. Details in [AI_PROVIDERS.md](AI_PROVIDERS.md).

## House style in drafts

`glyphwerk ai suggest --style style.json` puts the review team's style rules into the prompt and sends a draft back once if it still trips a rule. Style never blocks a draft; people decide in review. The German example [`examples/l10n/style_de.json`](../examples/l10n/style_de.json) was measured from 309 reviewer edits.
