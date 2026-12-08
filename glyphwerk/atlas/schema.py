"""Atlas schema v0. The same SQL is printed in docs/ATLAS.md; a test keeps both identical."""

SCHEMA_VERSION = "0"

SCHEMA_SQL = """\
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
"""
