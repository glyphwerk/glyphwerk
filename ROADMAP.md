# Roadmap: Glyphwerk 1.0

Glyphwerk 1.0 turns today's separate tools into one pipeline that shares a single source of truth.
Five building blocks get us there. Each one has its own tracking issue, where scope and progress are discussed.

| # | Building block | Tracking issue | Depends on |
|---|----------------|----------------|------------|
| 1 | Atlas, one shared database | [#112](https://github.com/glyphwerk/glyphwerk/issues/112) | nothing |
| 2 | Hosted review workshop | [#113](https://github.com/glyphwerk/glyphwerk/issues/113) | Atlas |
| 3 | Glyphwerk Studio, the local workshop | [#114](https://github.com/glyphwerk/glyphwerk/issues/114) | Atlas |
| 4 | Game-playing bot as a module | [#115](https://github.com/glyphwerk/glyphwerk/issues/115) | Atlas |
| 5 | Decompiler knowledge as generic tooling | [#116](https://github.com/glyphwerk/glyphwerk/issues/116) | Atlas |

## 1. Atlas: one shared database

Today the review workshop, the build, the bot and the gates each keep their own files. The Atlas replaces them with one SQLite file that every part reads and writes.

- Atlas v0 covers project and ROM version, texts, pointers, scripts, maps, flags and vars, coverage (which text a bot or tester really saw) and evidence (what proves a decision).
- First PRs: the schema as a documentation PR for review, then `glyphwerk atlas init | import | query`, then importers for existing operations files and catalogs.
- Tests use synthetic data only.

**Done when** the review workshop, the studio, the bot and the gates work from the same atlas file, and the same commands work on two different hacks.

## 2. Hosted review workshop

One hosted workshop for every project that uses Glyphwerk, instead of one workshop per hack.

- Projects with their own roles: lead and reviewers.
- Every text shows its window width, a preview in the game font and the context it appears in.
- Human review with consensus. AI drafts stay marked until a person confirms them.
- Export as Glyphwerk operations, which the build consumes directly.

**Done when** a new team can get a workshop for their hack without anyone writing code for them.

## 3. Glyphwerk Studio

The workshop as a local tool for developers: no account, no server, your own ROM.

- `glyphwerk studio` starts a local web view on the atlas.
- Per text: width in the real window, preview, history, consensus and gate results.
- The first PR is a read-only view. Editing and export follow later.

**Done when** a developer can review and export a full text set locally with the same building blocks as the hosted workshop.

## 4. Game-playing bot

A bot that sees translated text where players see it, before release.

- ROM profiles instead of hard-coded addresses: memory layout, story vars, menus.
- Modules: navigator, learning journal, battle choice.
- Coverage is written to the atlas, so the workshop knows which texts were really seen in the game.

**Done when** the same bot code runs on two different hacks and reports its coverage as a number.

## 5. Decompiler knowledge as generic tooling

- Symbol import from Ghidra or similar tools, from the user's own analysis of their own ROM.
- Reader analysis: for every pointer table, find the code that reads it, so gates can prove an entry is never loaded.
- Script and var analysis: story variables and their state machines, for the bot and the workshop's context view.

**Done when** a gate can rely on reader analysis instead of a hand-written exception list.

## Ground rules for all five

- No ROMs, savestates, game text, decompiled code or output from any game in this repository. Profiles describe where to look, not what is there.
- Every building block lands in small PRs, schema and documentation first.
- Tests use synthetic data.

## How to help

Pick a tracking issue, say in a comment what you want to take on, and open a draft PR early. See [CONTRIBUTING.md](CONTRIBUTING.md).
