# Hosted workshop: work package (#113)

Status: **work package for the hosted review workshop**, the online counterpart of the local [studio](STUDIO.md). Roadmap issue: #113. The tasks below are GitHub issues with the label `werkstatt`; this page is the map that holds them together.

## Goal

**One hosted workshop for every project that uses Glyphwerk.** A team that translates a ROM hack gets a place where its community reviews texts in a browser, without installing anything and without anyone writing code for that team.

Done when:
- a new project gets its own workshop from an atlas file and a config entry, with no code change;
- a reviewer sees each text with its context, window width and AI marker, and votes;
- accepted texts leave the workshop as an [exchange package](STUDIO.md#exchange-format-v1-with-the-online-workshop) that the local studio turns into a guarded build;
- two projects run on one server and cannot see each other's data.

### Not part of the workshop

- **No ROM, no build.** The server never holds a ROM or a patch, and it never writes operation files. Bytes are the studio's job, on the project owner's machine.
- **No AI calls on the server, no API keys.** AI drafts arrive marked (`machine = 1`) through imports. The workshop can offer a style package for download, so people can use their own AI.
- **No game text in this repository.** The server code, the schema and synthetic test data are public; every real atlas is private and lives only on the server and with the project owner.

## What already exists

| Piece | Where | Use it for |
|---|---|---|
| Atlas: one SQLite file per project, schema v0 | [ATLAS.md](ATLAS.md), `glyphwerk/atlas/` | the workshop's data: texts, context, suggestions, votes |
| Studio: the local workshop | [STUDIO.md](STUDIO.md), `glyphwerk/studio/` | the other end of the exchange format; security model to copy |
| Review page without installation (#152) | [REVIEW_WORKSHOP.md](REVIEW_WORKSHOP.md), `web/review/` | the "quick review" mode: ten cards, two verdicts, static page |
| Width audit and game font measurement | [LOCALIZATION_PIPELINE.md](LOCALIZATION_PIPELINE.md), `glyphwerk/l10n.py` | the window-width check on a card |
| Demo atlas | `glyphwerk atlas demo` (this package) | test data for everything below |

Start with #152: it is the smallest working workshop and already has the export contract, the demo-data rules and a Node self-test.
Task 1's reproducible synthetic Atlas → Studio → #152 smoke test is documented in
[REVIEW_WORKSHOP.md](REVIEW_WORKSHOP.md#task-156-repeatable-synthetic-atlas--studio--quick-review-smoke-test).

## Test data without a ROM

```
glyphwerk atlas demo demo.db --texts 300 --seed 1
glyphwerk atlas query demo.db --stats
glyphwerk atlas check demo.db
```

`glyphwerk atlas demo` writes a new atlas with one project (`demo-quest-de`) and invented texts:
- all four statuses (untranslated, translated, reviewed, final) and AI drafts (`machine = 1`);
- context for every text: event, place, and for spoken lines speaker, gender, tone and whether the line addresses the player;
- translated spoken lines without context: the "context missing" case a card must show;
- open suggestions, some marked as AI, with weighted votes (weight 2 for the two demo reviewers) and some negative votes.

The same seed gives the same rows. Use `--texts 20000` for load tests, and a different `--project` and `--target-language` for a second project. The demo never contains a ROM: the ROM row is registered from a short byte string so it has a hash, nothing else.

## Task 1: run the existing components together

Use a fresh temporary directory outside the checkout. Install the package
with `python -m pip install -e ".[dev]"` and have Node.js available.

```sh
work=$(mktemp -d)
glyphwerk atlas demo "$work/demo.db" --texts 300 --seed 1
glyphwerk atlas query "$work/demo.db" --stats
glyphwerk atlas check "$work/demo.db"
glyphwerk studio open "$work/demo.db" --rom-label "DEMO 1.0" --user smoke \
    --profile profiles/firered_bpre.json --exports "$work/exports"
```

Open the loopback URL printed by Studio. Inspect the translated and AI views
and the context warnings; the demo uses the profile's `msgbox_standard` and
`menu_compact` windows. Stop Studio with Ctrl+C before the next commands.
The atlas check warns that the pronoun lock was not checked unless an explicit
project word list is supplied; this is not proof that rule 8 passed.

```sh
glyphwerk studio export "$work/demo.db" catalog --rom-label "DEMO 1.0" \
    --user smoke --scope translated --exports "$work/exports"
glyphwerk l10n review-pack --catalog "$work/exports/catalog_translated_001.json" \
    --out "$work/cards.json"
node web/review/build-standalone.mjs "$work/cards.json" "$work/review.html"
node web/review/review.test.mjs
pytest tests/test_hosted_workshop_smoke.py -q
```

Open the generated `review.html` in a browser. It contains the translated
cards from the same atlas, not the bundled sample. No ROM file is needed;
the pack deliberately reports unknown ROM provenance rather than inventing
an origin. Exporting the translated scope omits untranslated rows, so the
pack's entry count is not the whole atlas's text count.

**Current limitations:** the static page and catalog export do not carry the
atlas's machine marker through to the cards. The atlas itself retains it.
The static page is a synthetic inspection only here, not a way to accept or
approve texts; do not apply its verdicts to an atlas. The marker on cards,
language, progress, error and storage follow-ups belong to task 15; hosted
acceptance rules belong to tasks 6 and 7. Nothing in this smoke test edits,
approves or accepts text. The demo DB, sidecar, exports and generated HTML
remain outside git. Delete the temporary directory when finished.

The automated test exercises the CLI, actual loopback Studio HTTP endpoints,
the existing review packer, Node self-test and standalone page generation
with the same synthetic data. It does not claim to be a browser UI test.

## Data model

### In the atlas (schema v0, per project)

The workshop reads and writes these tables; see [ATLAS.md](ATLAS.md) for every column.

| Table | Workshop reads | Workshop writes |
|---|---|---|
| `project` | name, languages, `player_gender_choice` | nothing |
| `rom`, `text` | source, target, status, `machine`, window, category | `target`, `status`, `machine` when a suggestion is accepted |
| `context` | place, event, speaker, gender, tone, `addresses_player`, note | speaker, gender, tone (reviewers, task 12) |
| `suggestion` | all | new suggestions; `state`, `decided_by`, `decided_at` |
| `vote` | all | one row per voter and suggestion; `weight` is the role at voting time |
| `evidence` | last rows | one row per accept and per export |

Atlas rules that the workshop must enforce, not only respect:
- **Rule 5, AI marker:** `machine = 1` is cleared only by a human action. An AI suggestion needs at least one human vote before it can be accepted.
- **Rule 7, required context:** a spoken line cannot move to `reviewed` without speaker, gender and tone.
- **Rule 8, pronoun lock:** with `player_gender_choice = 1`, a line that addresses the player must not use a gendered word from the project's word list.

### Outside the atlas (workshop store, one per server)

The atlas holds handles only, never accounts. The workshop keeps its own small database:

| Table | One row is |
|---|---|
| `account` | a handle, a login provider and its subject id, created and last seen. No e-mail address. |
| `membership` | an account in a project, with a role: `contributor`, `reviewer` or `lead`. Server admins are a flag on `account`. |
| `session` | a login session: random token, account, expiry |
| `audit` | every role change, accept, reject and export: who, when, what |

### Consensus (default, configurable per project)

| Role | Vote weight | May also |
|---|---|---|
| guest | none | read the project page |
| contributor | 1 | suggest, vote, comment |
| reviewer | 2 | set context fields; a reviewer's −1 blocks acceptance |
| lead | 2 | accept or reject one suggestion alone, export, assign roles |
| admin | none | create projects, backups |

A suggestion is accepted when its weighted sum is at least **+2** and no reviewer or lead voted −1. Two contributors agreeing are enough; one reviewer is enough. An AI suggestion needs at least one human vote on top. A spoken line without required context can collect votes but is not accepted until the context is complete.

## Tasks

Each task is one issue with the label `werkstatt` and one pull request. The numbers are an order, not a schedule: 1 to 5 make the atlas fit for a server, 6 to 7 are the rules as a library, 8 to 16 the server, 17 to 19 operation and later work.

| # | Task | Done when |
|---|---|---|
| 1 | **Run what exists.** Demo atlas, studio on it, #152 page with cards from it. Fix whatever this page gets wrong. | A PR with the fixes (documentation only is fine) and the commands you ran in its description. |
| 2 | **Schema migrations.** `glyphwerk atlas migrate ATLAS`: ordered migrations, a copy of the file before migrating, `connect()` names the command when the schema is older and refuses a newer one. | A v0 demo atlas migrates to the next version; row counts and a checksum of `text` are unchanged; running it twice changes nothing; a failing migration leaves the original file untouched (test with an injected error). |
| 3 | **Schema v1 content.** `suggestion.base_target_sha256` and `project.visibility` (proposed in the #119 review), added through task 2. | Migration and fresh `init` give the same schema (test compares `sqlite_master`); `docs/ATLAS.md` and `schema.py` stay identical (existing test). |
| 4 | **Concurrent writes (load test).** A connection mode for servers: WAL, `busy_timeout`, short write transactions. A load script with synthetic data only. | 8 writer processes × 500 votes, plus one long import, plus 4 readers: no lost write (count matches), no "database is locked", readers never see half an import, p95 write latency reported in the PR. Baseline today: 8 × 200 short vote writes over `atlas.connect()` all succeed (default 5 s timeout), about 80 writes/s; long transactions are not tested yet. |
| 5 | **Online backup.** `glyphwerk atlas backup ATLAS OUT` through SQLite's backup API, safe while the server writes. | A backup taken during the task 4 load passes `PRAGMA integrity_check` and opens with `connect()`. |
| 6 | **Workshop rules as a library** (`glyphwerk.workshop`, no web code): suggest, vote, consensus, accept, reject. | Unit tests on the demo atlas for: weight 2, reviewer veto, lead accepts alone, AI needs a human vote, rule 7 blocks acceptance, accept sets `target`, `status = reviewed`, `machine = 0`, `decided_by`, one evidence row. |
| 7 | **Pronoun lock on accept** (rule 8) with a per-project word list. | Accepting a suggestion with a listed word on a player-addressing line fails with the word named; without `player_gender_choice` it passes. |
| 8 | **Server skeleton with a project layer:** `/p/<project>/`, one atlas per project from a config file, JSON API, read-only card list. Pick the framework in the issue first (standard library like the studio, or a small dependency). | Serves the demo atlas; strict Content-Security-Policy, no external resources; tests for routing and for an unknown project (404). |
| 9 | **Accounts, sessions and roles** in the workshop store. Login provider is decided in the issue (Discord, GitHub or invite links for v1). | A contributor cannot do reviewer actions (403); role changes write an audit row; an e-mail address is refused as a handle. |
| 10 | **The card:** source, target, laid-out preview, window-width check, context, AI marker, open suggestions with their votes. | An AI draft is marked on the card; a line over the window width shows the excess in pixels; a spoken line without context shows "context missing". |
| 11 | **Suggest and vote in the browser**, wired to task 6. | A full round in a browser test: two contributors vote, the suggestion is accepted, the card shows the new target. |
| 12 | **Context editing for reviewers:** speaker, gender, tone. | Only reviewers and leads can edit; after editing, a blocked suggestion (rule 7) can be accepted. |
| 13 | **Admin dashboard, read-only:** projects, open votes, missing context, contributors, last export. The only write action is a role change. Take the principle of the earlier web dashboard (only GET, admin check on the server), not its code. | Every endpoint except the role change is GET; a non-admin gets 403; the dashboard on the demo atlas matches `atlas query --stats`. |
| 14 | **Export** of accepted texts as an exchange package v1 ([format](STUDIO.md#exchange-format-v1-with-the-online-workshop)). | The studio imports the package from the demo atlas: clean rows land in its inbox, a changed base is counted as a conflict (round-trip test with both sides). |
| 15 | **Quick review mode:** the #152 page served by the workshop with `cards.json` built from the atlas, plus the five follow-ups from the #152 review (AI marker on cards, language from the payload, progress over translated texts, visible error for a broken `cards.json`, storage access in `try`). | The Node self-test and `tests/test_review_cards.py` cover each follow-up. |
| 16 | **Two projects on one server.** | A vote in project A never changes project B (isolation test); the project list shows both with their own progress. |
| 17 | **Deployment recipe:** one container, one volume with the atlases and the workshop store, backups from task 5, `/healthz`. | `docker compose up` with two demo atlases answers `/healthz` and shows both projects; the recipe states that no ROM is ever copied to the server. |
| 18 | **Security pass:** CSRF protection, request size limits, rate limits for votes and suggestions, output escaping, session expiry. | One test per item; a reviewer from the maintainers signs off in the PR. |
| 19 | **Style package (later):** pairs of an AI draft and the accepted human version, per tone, for download. | The package from the demo atlas holds only accepted pairs; no AI call is made. |

## Rules

1. **No ROMs, patches or game text** in this repository, in issues, in PRs or in screenshots. Use the demo atlas. A real atlas is shared only by its project lead.
2. **Keep the AI marker.** Nothing clears `machine = 1` except a human decision; imports never do.
3. **Human approval.** Only people accept texts. An AI may draft code and suggestions, not decide.
4. **Handles, not e-mail addresses,** everywhere the atlas or the workshop store keeps a person.
5. **Small pull requests.** One task per PR; CI green (`pytest`, `ruff check .`); docs updated in the same PR.
6. **AI assistance is welcome and disclosed:** a short "AI assistance" section in the PR says which tool did what.
7. **`main` is protected:** every change goes through a PR with one approving review and green CI.

## Contact and review

The reviewer for this track is the maintainer account @NevioCore. Open a draft PR early; questions go into the task's issue or #113. Reviews usually come within a day.
