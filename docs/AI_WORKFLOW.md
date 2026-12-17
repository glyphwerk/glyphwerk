# AI workflow: rules, skills and hooks

Glyphwerk projects are run by people with AI agents. Agents do not forget rules because rules are wrong; they forget them because rules live in long texts that are read once at the start, spread over several files, and have no "when" and no "unless". Glyphwerk keeps the working rules as data and puts the right rule in front of the agent at the moment of action.

## Four layers, each with one job

| Layer | What it is | When it acts | Example |
|---|---|---|---|
| **Rule** (`workflow_rules.json`, project packs) | one sentence, with `when`, `unless` and `enforce` | the moment an action, keyword or command matches | "Never delete; move to archive/." |
| **Skill** (`skills/*/SKILL.md`) | a procedure of steps for one kind of task | when the agent starts that task | `glyphwerk-release`, `glyphwerk-decomp` |
| **Gate** (`glyphwerk gate`, `l10n check`, `workflow check`) | a program that fails on bad output | before a build or a publish | width, control codes, dashes in public text |
| **Hook** (`glyphwerk workflow hook`) | the bridge from rules into the agent runtime | before each prompt and each shell command | refuses `rm -rf`, reminds of merge policy |

Rule of thumb: what a program can decide becomes `block` or `check`; what needs judgement stays `remind`, with its exception written next to it.

## Rule format

```json
{"id": "never-delete", "enforce": "block",
 "rule": "Never delete files; move them to archive/ instead.",
 "unless": "the owner explicitly asks for one named deletion in this session",
 "when": {"tools": ["Bash"], "command": "(^|[;&|]\\s*)(rm\\s+-[a-zA-Z]*[rf]|Remove-Item\\b)"}}
```

- `when.actions`: named moments (`publish`, `merge`, `release`, `report`, `fix`, `ask`, `block-end`).
- `when.keywords`: words in the request, case-insensitive.
- `when.tools` + `when.command`: a regular expression on the command an agent is about to run.
- `enforce`: `block` (hook denies), `check` (`check.forbid` / `check.require` patterns on files), `remind`.
- `supersedes`: ids this rule retires, so a changed decision never stands next to its old version.

Packs layer in order: `glyphwerk-default`, then the team's pack, then the project's pack. Later ids win.

## Commands

```bash
glyphwerk workflow rules --for release                     # brief of the rules for an action
glyphwerk workflow rules --text "is it visible on the site?"
glyphwerk workflow check --for publish --files news.md README.md   # exit 1 on findings
glyphwerk workflow hook --pack glyphwerk-default --pack team_rules.json   # reads a hook event on stdin
```

## Claude Code

In `.claude/settings.json` of a project:

```json
{"hooks": {
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "glyphwerk workflow hook --pack glyphwerk-default --pack rules.json"}]}],
  "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "glyphwerk workflow hook --pack glyphwerk-default --pack rules.json"}]}]
}}
```

The hook only ever denies or adds context. It never grants a permission.

## Other runtimes (Studio, API loops, local models)

Call `workflow.load(packs)`, then `workflow.select(rules, action=..., text=..., tool=..., command=...)` and put `workflow.brief(hits)` into the model's context for that step; refuse the step when a `block` rule matches. The same pack therefore steers Claude Code, a hosted API agent and a local model in the Studio.

## Your own rules and skills

Teams add a pack file and skills next to the defaults; nothing in Glyphwerk needs to change. Keep each rule to one sentence, give it a trigger, and write its exception. A rule without a trigger is a wish, not a rule.
