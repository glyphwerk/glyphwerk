# Atlas: one database for the whole pipeline (schema v0, draft)

Status: **schema v0, under review** (roadmap issue #112). Implemented in `glyphwerk.atlas` with the CLI `glyphwerk atlas init | import | query`; the open questions at the end are still open.

## Why

Today every part of a translation project keeps its own files: the review workshop has its export, the build has operation files, the bot has a world database and a learning journal, the gates have allow lists, and context (who says a line, on which map) lives in yet another index. The same address is described five times, in five formats, and nothing tells you which description is current.

The atlas is a single SQLite file per project. The workshop, the local studio, the bot, the gates and the decompile tools read from it and write to it. It holds **facts about a ROM and decisions about its text**, never the ROM itself.

## Rules

1. **No ROM bytes.** ROMs are registered by hash. Operation files keep their `expected_hex` and `replace_hex`, exactly like the operation files they come from; everything else is text, offsets and metadata.
2. **An atlas with game text is private.** It belongs in your private project repository or on your machine, like a catalog. This repository only contains the schema, the importers and synthetic test data.
3. **Addresses are file offsets** (`INTEGER`), never bus addresses. Importers accept `0x...` strings and `0x08...` bus addresses and convert them.
4. **Every row belongs to exactly one ROM** (or one project, for evidence). The same line in two ROM versions is two rows, joined by `text_link`.
5. **AI drafts stay marked.** `machine = 1` on a text or suggestion is cleared only by a human action (review or vote), never by an import.
6. **Append, don't rewrite history.** Runs, coverage, evidence and votes are only added. Texts and pointers are updated in place, and each import run leaves an `evidence` row that says what it changed.
7. **Speaker, speaker gender and tone are required before review.** Imports may leave them empty. A line that is spoken (`context.event` is not `sign` or `menu`) only moves to `reviewed` once its context names `speaker`, `speaker_gender` and `tone`. Translators need them for forms of address, gender agreement and register.
8. **Pronoun lock.** When the player picks a gender (`project.player_gender_choice = 1`), a line that addresses or describes the player (`context.addresses_player = 1`) must not use a gendered word for the player; it uses the game's placeholder or a neutral wording. A gate reports every such line that does.

## Entities

```
project ─┬─ rom ─┬─ text ─┬─ context
         │       │        ├─ suggestion ── vote
         │       │        └─ text_link (to the same line in another rom)
         │       ├─ pointer
         │       ├─ map ── event ── script ── script_flagvar ── flagvar
         │       ├─ symbol
         │       └─ run ── coverage
         ├─ operation_set ── operation
         └─ evidence ── evidence_link (to any row above)
```

| Table | One row is | Written by | Read by |
|---|---|---|---|
| `project` | a translation project (hack + target language) | `atlas init` | everyone |
| `rom` | a ROM file, by hash: base, build, candidate or release | `atlas import rom` | everyone |
| `text` | one string at one address, with source, target and status | catalog / operations import, workshop | workshop, studio, build, gates, bot |
| `context` | where a string appears: map, place, event, speaker, speaker gender, tone, whether it addresses the player | script analysis, context index | workshop (shown next to the line), AI drafts |
| `suggestion`, `vote` | a proposed target text and the votes on it | workshop online, studio | workshop, export |
| `text_link` | the same string in another ROM version | porter (`anchor_match`) | workshop, port builds |
| `pointer` | one pointer site and its target, with a class | `extract` manifest, pointer scan, decompile | gates, relocation, build |
| `map`, `event` | a map header and an object/sign/trigger/warp on it | map scan, bot world database | bot router, context |
| `script` | an event script and its decoded commands | script scan | context, bot, gates |
| `flagvar`, `script_flagvar` | a flag or var, and which script sets, clears or checks it | script scan, decompile | bot router, story-path checks |
| `symbol` | a named function or table from a decompile | Ghidra / REA import | gates (reader evidence), bot (crash triage) |
| `run`, `coverage` | a bot run or a manual test pass, and the texts it saw | bot, testers | coverage reports, release gates |
| `operation_set`, `operation` | one SHA-pinned operation file and its byte edits | build, workshop export | build, gates, audit |
| `evidence`, `evidence_link` | something that proves a decision: gate run, screenshot, reader analysis, review, crash | gates, bot, reviewers | everyone; release notes |

## Schema v0

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);  -- schema_version = '0', created_by = 'glyphwerk <version>'

CREATE TABLE project (
  id              TEXT PRIMARY KEY,            -- slug, e.g. 'my-hack-de'
  name            TEXT NOT NULL,
  base_game       TEXT,                        -- game code of the base ROM, e.g. 'BPRE'
  source_language TEXT NOT NULL DEFAULT 'en',
  target_language TEXT NOT NULL,
  profile         TEXT,                        -- game profile id or path
  player_gender_choice INTEGER NOT NULL DEFAULT 0 CHECK (player_gender_choice IN (0, 1))
                                               -- 1 = the player picks a gender; see rule 8
);

CREATE TABLE rom (
  id         INTEGER PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES project(id),
  label      TEXT NOT NULL,                    -- 'EN 1.0', 'DE v1.1.0'
  sha256     TEXT NOT NULL,
  md5        TEXT,
  size       INTEGER,
  role       TEXT NOT NULL CHECK (role IN ('base', 'build', 'candidate', 'release')),
  parent_id  INTEGER REFERENCES rom(id),       -- the ROM this one was built from
  UNIQUE (project_id, sha256),
  UNIQUE (project_id, label)
);

CREATE TABLE text (
  id          INTEGER PRIMARY KEY,
  rom_id      INTEGER NOT NULL REFERENCES rom(id),
  address     INTEGER NOT NULL,                -- file offset of the first byte
  key         TEXT,                            -- catalog id, e.g. 'str.1a2b3c'
  source      TEXT NOT NULL,                   -- source text, Glyphwerk notation
  target      TEXT,                            -- NULL = untranslated
  status      TEXT NOT NULL DEFAULT 'untranslated'
              CHECK (status IN ('untranslated', 'fuzzy', 'translated', 'reviewed', 'final')),
  machine     INTEGER NOT NULL DEFAULT 0 CHECK (machine IN (0, 1)),
  origin      TEXT,                            -- 'catalog', 'operations', 'workshop', 'ai', 'official'
  category    TEXT,
  window_name TEXT,                            -- window name from the game profile
  byte_length INTEGER,                         -- source bytes including the terminator
  max_bytes   INTEGER,                         -- in-place budget
  UNIQUE (rom_id, address)
);

CREATE TABLE text_link (
  from_id INTEGER NOT NULL REFERENCES text(id),
  to_id   INTEGER NOT NULL REFERENCES text(id),
  method  TEXT NOT NULL CHECK (method IN ('exact', 'anchor', 'pointer_site', 'manual')),
  PRIMARY KEY (from_id, to_id)
);

CREATE TABLE context (
  id      INTEGER PRIMARY KEY,
  text_id INTEGER NOT NULL REFERENCES text(id),
  map_id  INTEGER REFERENCES map(id),
  place   TEXT,                                -- human-readable place name
  event   TEXT,                                -- 'person', 'sign', 'trigger', 'battle', 'menu', ...
  speaker TEXT,
  speaker_gender TEXT CHECK (speaker_gender IN ('female', 'male', 'neutral', 'unknown')),
  tone    TEXT,                                -- register, e.g. 'friendly', 'formal', 'mysterious', 'menacing'
  addresses_player INTEGER CHECK (addresses_player IN (0, 1)),
  note    TEXT,                                -- age, role, atmosphere: further hints for translators
  origin  TEXT NOT NULL                        -- 'script', 'manual', 'index'
);

CREATE TABLE suggestion (
  id         INTEGER PRIMARY KEY,
  text_id    INTEGER NOT NULL REFERENCES text(id),
  target     TEXT NOT NULL,
  author     TEXT NOT NULL,                    -- handle, never an e-mail address
  machine    INTEGER NOT NULL DEFAULT 0 CHECK (machine IN (0, 1)),
  state      TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'rejected', 'withdrawn')),
  created_at TEXT NOT NULL,                    -- ISO 8601, UTC
  decided_by TEXT,                             -- handle that accepted or rejected it (vote result or editor)
  decided_at TEXT
);

CREATE TABLE vote (
  suggestion_id INTEGER NOT NULL REFERENCES suggestion(id),
  voter         TEXT NOT NULL,
  value         INTEGER NOT NULL CHECK (value IN (-1, 1)),
  weight        INTEGER NOT NULL DEFAULT 1 CHECK (weight IN (1, 2)),  -- 2 = reviewer role at voting time
  created_at    TEXT NOT NULL,
  PRIMARY KEY (suggestion_id, voter)
);

CREATE TABLE pointer (
  id     INTEGER PRIMARY KEY,
  rom_id INTEGER NOT NULL REFERENCES rom(id),
  site   INTEGER NOT NULL,                     -- file offset of the pointer word or script operand
  target INTEGER NOT NULL,                     -- file offset it points to
  kind   TEXT NOT NULL,                        -- 'aligned', 'loadpointer', 'msgbox', 'bufferstring', 'trainerbattle', 'literal'
  class  TEXT NOT NULL DEFAULT 'unknown'       -- reviewed classes of the guarded-operations gates included
         CHECK (class IN ('text', 'text_interior', 'table', 'script', 'literal', 'data', 'entry',
                          'graphic', 'sound', 'code', 'dead', 'unknown')),
  UNIQUE (rom_id, site)
);

CREATE TABLE map (
  id     INTEGER PRIMARY KEY,
  rom_id INTEGER NOT NULL REFERENCES rom(id),
  map_key TEXT NOT NULL,                       -- 'bank.number', e.g. '3.0'
  bank    INTEGER,
  number  INTEGER,
  name    TEXT,
  width   INTEGER,
  height  INTEGER,
  header  INTEGER,                             -- file offset of the map header
  UNIQUE (rom_id, map_key)
);

CREATE TABLE script (
  id       INTEGER PRIMARY KEY,
  rom_id   INTEGER NOT NULL REFERENCES rom(id),
  address  INTEGER NOT NULL,
  commands TEXT,                               -- JSON array of decoded commands
  UNIQUE (rom_id, address)
);

CREATE TABLE event (
  id        INTEGER PRIMARY KEY,
  map_id    INTEGER NOT NULL REFERENCES map(id),
  kind      TEXT NOT NULL CHECK (kind IN ('person', 'sign', 'trigger', 'warp', 'map_script')),
  ordinal   INTEGER,
  x         INTEGER,
  y         INTEGER,
  script_id INTEGER REFERENCES script(id)
);

CREATE TABLE flagvar (
  id     INTEGER PRIMARY KEY,
  rom_id INTEGER NOT NULL REFERENCES rom(id),
  kind   TEXT NOT NULL CHECK (kind IN ('flag', 'var')),
  number INTEGER NOT NULL,
  name   TEXT,
  note   TEXT,
  UNIQUE (rom_id, kind, number)
);

CREATE TABLE script_flagvar (
  script_id  INTEGER NOT NULL REFERENCES script(id),
  flagvar_id INTEGER NOT NULL REFERENCES flagvar(id),
  op         TEXT NOT NULL CHECK (op IN ('set', 'clear', 'check', 'write', 'compare')),
  PRIMARY KEY (script_id, flagvar_id, op)
);

CREATE TABLE symbol (
  id        INTEGER PRIMARY KEY,
  rom_id    INTEGER NOT NULL REFERENCES rom(id),
  address   INTEGER NOT NULL,
  size      INTEGER,
  name      TEXT NOT NULL,
  subsystem TEXT,
  origin    TEXT NOT NULL,                     -- 'ghidra', 'rea', 'manual'
  UNIQUE (rom_id, address)
);

CREATE TABLE run (
  id          INTEGER PRIMARY KEY,
  rom_id      INTEGER NOT NULL REFERENCES rom(id),
  kind        TEXT NOT NULL CHECK (kind IN ('bot', 'tester')),
  label       TEXT NOT NULL,
  started_at  TEXT NOT NULL,
  finished_at TEXT
);

CREATE TABLE coverage (
  run_id  INTEGER NOT NULL REFERENCES run(id),
  address INTEGER NOT NULL,                    -- text address in the run's ROM
  text_id INTEGER REFERENCES text(id),         -- resolved when the address is a known text
  seen_at TEXT NOT NULL,
  map_key TEXT,
  PRIMARY KEY (run_id, address)                -- first sighting per run
);

CREATE TABLE operation_set (
  id            INTEGER PRIMARY KEY,
  project_id    TEXT NOT NULL REFERENCES project(id),
  name          TEXT NOT NULL,                 -- file name of the operation file
  file_sha256   TEXT NOT NULL,
  input_rom_id  INTEGER REFERENCES rom(id),    -- resolved from input_sha256 when that ROM is registered
  output_rom_id INTEGER REFERENCES rom(id),
  position      INTEGER,                       -- order in a build chain
  UNIQUE (project_id, file_sha256)
);

CREATE TABLE operation (
  id           INTEGER PRIMARY KEY,
  set_id       INTEGER NOT NULL REFERENCES operation_set(id),
  address      INTEGER NOT NULL,               -- 'offset' in the operation file
  expected_hex TEXT NOT NULL,
  replace_hex  TEXT NOT NULL,
  reason       TEXT,
  guard        INTEGER GENERATED ALWAYS AS (expected_hex = replace_hex) VIRTUAL
);

CREATE TABLE evidence (
  id         INTEGER PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES project(id),
  rom_id     INTEGER REFERENCES rom(id),
  kind       TEXT NOT NULL CHECK (kind IN ('gate', 'screenshot', 'reader', 'review', 'decision', 'bot', 'crash', 'import')),
  result     TEXT NOT NULL CHECK (result IN ('green', 'red', 'info')),
  summary    TEXT NOT NULL,
  ref        TEXT,                             -- path, URL, commit or file hash
  created_at TEXT NOT NULL
);

CREATE TABLE evidence_link (
  evidence_id INTEGER NOT NULL REFERENCES evidence(id),
  entity      TEXT NOT NULL CHECK (entity IN ('rom', 'text', 'pointer', 'script', 'symbol', 'operation_set', 'operation', 'suggestion')),
  entity_id   INTEGER NOT NULL,
  PRIMARY KEY (evidence_id, entity, entity_id)
);

CREATE INDEX text_status   ON text (rom_id, status);
CREATE INDEX pointer_target ON pointer (rom_id, target);
CREATE INDEX context_text  ON context (text_id);
CREATE INDEX coverage_text ON coverage (text_id);
CREATE INDEX operation_address ON operation (set_id, address);
```

## Commands

```
glyphwerk atlas init  ATLAS --project my-hack-de --name "My Hack DE" --target-language de [--base-game BPRE]
glyphwerk atlas import ATLAS rom        ROM.gba --label "EN 1.0" --role base     # hashes only
glyphwerk atlas import ATLAS catalog    catalog.json --manifest manifest.json --rom "EN 1.0"
glyphwerk atlas import ATLAS operations ops.json [--position N]
glyphwerk atlas import ATLAS jsonl      rows.jsonl                               # one {"table": ..., ...} per line
glyphwerk atlas query  ATLAS --stats
glyphwerk atlas query  ATLAS "SELECT status, count(*) FROM text GROUP BY status"   # read-only connection
glyphwerk atlas check  ATLAS [--gendered-words words_de.txt]                      # rules 7 and 8, exit 1 on findings
```

- `import catalog` takes the catalog and manifest written by `glyphwerk extract`: one `text` row per entry, one `pointer` row per site. When extract merged identical texts, each site keeps the copy its word points at (`target` in the manifest site). A re-import only sets the class of `unknown` pointers; a reviewed class stays.
- `import operations` takes any SHA-pinned operation file (see [Guarded release](GUARDED_RELEASE.md)). The input and output ROMs are linked when their hashes are registered.
- `import jsonl` is the adapter for everything project-specific: a private script turns your own databases into JSON lines, and the atlas checks every row against the schema. A row names its ROM by `rom` (label or sha256) and its table by `table`. Raw foreign keys (`rom_id`, `text_id`, ...) are refused: references are resolved inside the named project only.
- `query` opens the file read-only. `--stats` prints counts per table, text status per ROM, coverage per run and the last ten evidence rows.
- `check` opens the file read-only. It lists reviewed or final spoken lines without speaker, speaker gender or tone (rule 7). With `init --player-gender-choice` and a word list for the target language, it also lists lines that address the player with a gendered word (rule 8). The word list is project data, one word per line; Glyphwerk ships none.

Imports protect decisions: they never lower a text's status, never clear an AI mark, and never replace the target of a reviewed or final text (that is counted as a conflict). An AI target (`machine = 1`) never replaces a human target at all: it is filed as an open `suggestion` with `machine = 1` and counted as `kept_human`, so a batch run cannot overwrite people's work. Every import is one transaction: one bad row and nothing is written.

### A query that pays off at once

With the base game and the hack in one atlas, one statement shows how much of a hack still uses base-game text, and so how much an existing official translation could prefill:

```sql
SELECT count(*) AS hack_texts,
       sum(EXISTS (SELECT 1 FROM text b WHERE b.rom_id = 1 AND b.source = h.source)) AS same_as_base
FROM text h WHERE h.rom_id = 2;
```

On a 16 MB FireRed hack this gave 4,161 of 10,678 texts (39 %) word for word as in FireRed. On a 32 MB hack ported from one version to the next, 72 % of the new version's texts already had a translation in the old one.

### Probes (no data in this repository)

| ROM | Texts | Pointer sites | Time |
|---|---|---|---|
| FireRed (USA) 1.0 | 7,909 | 10,923 | under 2 s |
| a FireRed hack, 16 MB | 10,678 | 16,166 | under 2 s |
| a 32 MB hack, two versions, plus build chain, context, maps and symbols | 33,717 | 30,000+ | 14 s |

## What this replaces

| Today | In the atlas |
|---|---|
| catalog + manifest from `extract` | `text`, `pointer` |
| operation files of a build chain | `operation_set`, `operation`; `rom.parent_id` for the chain |
| context index (map, place, event, speaker per address) | `context` |
| bot world database (maps, events, pointers with reachability) | `map`, `event`, `script`, `pointer.class` |
| bot runtime observations and crashes | `run`, `coverage`, `evidence` (kind `crash`) |
| decompile function lists | `symbol` |
| gate allow lists with a written reason | `evidence` (kind `reader` or `decision`) linked to the pointer or operation |
| review workshop export | `suggestion`, `vote`, `text.status` |

Not in v0: the bot's learning journal and token usage (they stay in the bot module for now), graphics, and per-user accounts. The online workshop keeps accounts in its own store and writes only handles into the atlas.

## Open questions for review

1. Should `text` carry the source bytes' hash as well, so a changed source in a new ROM version is detected without re-reading the ROM?
2. Is `pointer.class` enough, or do gates need a separate `reader` table (function → table it reads) now, rather than evidence rows?
3. One atlas per project, or one per ROM? v0 says per project, so that `text_link` and operation chains stay inside one file.
