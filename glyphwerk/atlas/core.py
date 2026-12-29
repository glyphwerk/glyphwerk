"""Atlas v0: one SQLite file per project (docs/ATLAS.md).

The atlas stores facts about ROMs and decisions about their text, never ROM bytes. ROMs are registered by hash;
operation rows keep their expected/replace hex exactly as in the operation file.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path

from glyphwerk import __version__
from glyphwerk.atlas.schema import SCHEMA_SQL, SCHEMA_VERSION

GBA_BUS = 0x08000000
STATUS_RANK = {"untranslated": 0, "fuzzy": 1, "translated": 2, "reviewed": 3, "final": 4}
PROTECTED = ("reviewed", "final")

# Columns that hold file offsets: importers accept ints, "0x..." strings and 0x08... bus addresses.
ADDRESS_COLUMNS = {
    "text": {"address"}, "pointer": {"site", "target"}, "map": {"header"}, "script": {"address"},
    "symbol": {"address"}, "coverage": {"address"},
}

# Unique key per upsert table (besides rom_id). Rows in other tables are inserted.
UPSERT_KEYS = {
    "text": ("rom_id", "address"),
    "pointer": ("rom_id", "site"),
    "map": ("rom_id", "map_key"),
    "script": ("rom_id", "address"),
    "flagvar": ("rom_id", "kind", "number"),
    "symbol": ("rom_id", "address"),
}
JSONL_TABLES = {
    "text", "pointer", "map", "script", "flagvar", "symbol", "context", "event", "script_flagvar",
    "run", "coverage", "suggestion", "vote", "text_link", "evidence",
}


class AtlasError(ValueError):
    """Raised for rows or files that do not fit the atlas schema."""


# Foreign keys a JSON line may not set directly: they could name a row of another project. Lines use the
# readable references instead ("rom", "text_address", "map_key", ...), which are resolved inside the project.
RAW_KEYS = {"project_id", "rom_id", "text_id", "map_id", "script_id", "flagvar_id", "run_id", "from_id", "to_id",
            "suggestion_id", "evidence_id", "set_id", "parent_id", "input_rom_id", "output_rom_id"}
_IMPORT_ERRORS = (ValueError, TypeError, KeyError, sqlite3.IntegrityError)


def _atomic(conn: sqlite3.Connection, what: str, work):
    """Run one importer as a single transaction: any error rolls everything back and becomes an AtlasError."""
    try:
        return work()
    except _IMPORT_ERRORS as exc:
        conn.rollback()
        if isinstance(exc, AtlasError):
            raise
        raise AtlasError(f"{what}: {type(exc).__name__}: {exc}") from exc


def now() -> str:
    return _dt.datetime.now(_dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def to_offset(value: int | str) -> int:
    """File offset from an int, a decimal or 0x string, or a GBA bus address (0x08xxxxxx / 0x09xxxxxx)."""
    if isinstance(value, bool):
        raise AtlasError(f"not an address: {value!r}")
    try:
        number = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise AtlasError(f"not an address: {value!r}") from exc
    if GBA_BUS <= number < GBA_BUS + 0x02000000:
        number -= GBA_BUS
    if number < 0:
        raise AtlasError(f"negative address: {value!r}")
    return number


def connect(path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open an existing atlas. Read-only connections cannot write, whatever SQL they run."""
    path = Path(path)
    if not path.exists():
        raise AtlasError(f"atlas not found: {path} (run 'glyphwerk atlas init' first)")
    if readonly:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if version is None or version[0] != SCHEMA_VERSION:
        conn.close()
        raise AtlasError(f"{path}: atlas schema {version[0] if version else '?'} , this Glyphwerk reads {SCHEMA_VERSION}")
    return conn


def init(path: str | Path, *, project: str, name: str, target_language: str, source_language: str = "en",
         base_game: str | None = None, profile: str | None = None,
         player_gender_choice: bool = False) -> sqlite3.Connection:
    """Create a new atlas file with one project. Refuses to touch an existing file."""
    path = Path(path)
    if path.exists():
        raise AtlasError(f"{path} exists; the atlas is never overwritten")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", [
        ("schema_version", SCHEMA_VERSION), ("created_by", f"glyphwerk {__version__}"), ("created_at", now())])
    conn.execute(
        "INSERT INTO project (id, name, base_game, source_language, target_language, profile, player_gender_choice) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project, name, base_game, source_language, target_language, profile, int(player_gender_choice)))
    conn.commit()
    return conn


def project_id(conn: sqlite3.Connection, project: str | None = None) -> str:
    rows = [r[0] for r in conn.execute("SELECT id FROM project ORDER BY id")]
    if project is not None:
        if project not in rows:
            raise AtlasError(f"unknown project {project!r}; known: {', '.join(rows)}")
        return project
    if len(rows) != 1:
        raise AtlasError(f"the atlas holds {len(rows)} projects; name one with --project")
    return rows[0]


def rom_id(conn: sqlite3.Connection, project: str, ref: str | int) -> int:
    """A ROM by label, full sha256, or a sha256/md5 prefix of at least 8 characters."""
    ref = str(ref)
    row = conn.execute("SELECT id FROM rom WHERE project_id = ? AND (label = ? OR sha256 = ? OR md5 = ?)",
                       (project, ref, ref.lower(), ref.lower())).fetchone()
    if row:
        return row[0]
    if len(ref) >= 8:
        rows = conn.execute("SELECT id FROM rom WHERE project_id = ? AND (sha256 LIKE ? OR md5 LIKE ?)",
                            (project, ref.lower() + "%", ref.lower() + "%")).fetchall()
        if len(rows) == 1:
            return rows[0][0]
        if len(rows) > 1:
            raise AtlasError(f"ROM reference {ref!r} is ambiguous")
    raise AtlasError(f"unknown ROM {ref!r}; register it with 'glyphwerk atlas import ATLAS rom'")


def _evidence(conn: sqlite3.Connection, project: str, summary: str, *, rom: int | None = None,
              ref: str | None = None, result: str = "info") -> int:
    cur = conn.execute(
        "INSERT INTO evidence (project_id, rom_id, kind, result, summary, ref, created_at) VALUES (?, ?, 'import', ?, ?, ?, ?)",
        (project, rom, result, summary, ref, now()))
    return cur.lastrowid


# --- ROM -----------------------------------------------------------------------------------------------------

def import_rom(conn: sqlite3.Connection, project: str, data: bytes, *, label: str, role: str,
               parent: str | None = None, source_name: str | None = None) -> int:
    """Register a ROM by hash. The bytes are hashed and dropped; nothing of them is stored."""
    sha = hashlib.sha256(data).hexdigest()
    md5 = hashlib.md5(data).hexdigest()  # noqa: S324 - identification only, as patchers display it
    parent_id = rom_id(conn, project, parent) if parent else None
    old = conn.execute("SELECT id, label FROM rom WHERE project_id = ? AND sha256 = ?", (project, sha)).fetchone()
    if old:
        if old["label"] != label:
            raise AtlasError(f"this ROM is already registered as {old['label']!r}")
        return old["id"]
    cur = conn.execute(
        "INSERT INTO rom (project_id, label, sha256, md5, size, role, parent_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project, label, sha, md5, len(data), role, parent_id))
    _evidence(conn, project, f"ROM registered: {label} ({role}, {len(data)} bytes)", rom=cur.lastrowid,
              ref=source_name and Path(source_name).name)
    conn.commit()
    return cur.lastrowid


# --- texts and pointers --------------------------------------------------------------------------------------

def _upsert_text(conn: sqlite3.Connection, row: Mapping, counts: dict) -> int:
    """Insert or update one text. Imports never lower a status, never clear an AI mark, and never overwrite
    the target of a reviewed or final text with a different one (that counts as a conflict instead)."""
    old = conn.execute("SELECT id, target, status, machine FROM text WHERE rom_id = ? AND address = ?",
                       (row["rom_id"], row["address"])).fetchone()
    status = row.get("status") or ("translated" if row.get("target") else "untranslated")
    if status not in STATUS_RANK:
        raise AtlasError(f"text status {status!r} not in {sorted(STATUS_RANK)}")
    if old is None:
        cols = {k: v for k, v in row.items() if v is not None}
        cols["status"] = status
        cur = conn.execute(f"INSERT INTO text ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                           tuple(cols.values()))
        counts["text_new"] = counts.get("text_new", 0) + 1
        return cur.lastrowid
    target = row.get("target")
    machine = max(int(row.get("machine") or 0), old["machine"])
    if target is not None and old["target"] and target != old["target"] and row.get("machine") and not old["machine"]:
        # An AI draft never replaces a human target: it waits as an open suggestion for a person to decide.
        conn.execute("INSERT INTO suggestion (text_id, target, author, machine, state, created_at) "
                     "VALUES (?, ?, ?, 1, 'open', ?)", (old["id"], target, row.get("origin") or "import", now()))
        counts["kept_human"] = counts.get("kept_human", 0) + 1
        target, machine, status = old["target"], old["machine"], old["status"]
    elif target is not None and old["status"] in PROTECTED and target != old["target"]:
        counts["text_conflict"] = counts.get("text_conflict", 0) + 1
        target = old["target"]
    new_status = max(status, old["status"], key=STATUS_RANK.__getitem__)
    keep = {k: v for k, v in row.items() if v is not None and k not in ("rom_id", "address", "target", "status",
                                                                        "machine")}
    keep.update(status=new_status, machine=machine)
    if target is not None:
        keep["target"] = target
    conn.execute(f"UPDATE text SET {', '.join(f'{k} = ?' for k in keep)} WHERE id = ?",
                 (*keep.values(), old["id"]))
    counts["text_updated"] = counts.get("text_updated", 0) + 1
    return old["id"]


def _upsert(conn: sqlite3.Connection, table: str, row: Mapping) -> int:
    keys = UPSERT_KEYS[table]
    cols = {k: v for k, v in row.items() if v is not None}
    sets = [c for c in cols if c not in keys]
    sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
           f"ON CONFLICT ({', '.join(keys)}) DO " + (f"UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in sets)}"
                                                      if sets else "NOTHING"))
    conn.execute(sql, tuple(cols.values()))
    where = " AND ".join(f"{k} = ?" for k in keys)
    return conn.execute(f"SELECT id FROM {table} WHERE {where}", tuple(row[k] for k in keys)).fetchone()[0]


def import_catalog(conn: sqlite3.Connection, project: str, rom: str, catalog: Mapping,
                   manifest: Mapping | None = None, *, origin: str = "catalog") -> dict:
    """Texts from a Glyphwerk catalog; offsets and pointer sites from its extract manifest.

    Entries without an offset (no manifest, no ``offset`` field) are skipped and counted. A reviewed pointer
    class survives a re-import; only ``unknown`` rows take the class ``text``. All or nothing."""
    return _atomic(conn, "catalog import",
                   lambda: _import_catalog(conn, project, rom, catalog, manifest, origin=origin))


def _import_catalog(conn: sqlite3.Connection, project: str, rom: str, catalog: Mapping,
                    manifest: Mapping | None, *, origin: str) -> dict:
    rid = rom_id(conn, project, rom)
    where = {}
    for item in (manifest or {}).get("entries", []):
        where[item["id"]] = item
    counts: dict = {"skipped_no_offset": 0, "pointer": 0}
    for entry in catalog.get("entries", []):
        info = where.get(entry.get("id"), {})
        offset = info.get("offset", entry.get("offset"))
        if offset is None:
            counts["skipped_no_offset"] += 1
            continue
        address = to_offset(offset)
        target = entry.get("target") or None
        status = entry.get("status") or ("translated" if target else "untranslated")
        _upsert_text(conn, {
            "rom_id": rid, "address": address, "key": entry.get("id"), "source": entry.get("source", ""),
            "target": target, "status": status, "machine": 1 if entry.get("machine") or entry.get("ai") else 0,
            "origin": origin, "category": entry.get("category"), "window_name": entry.get("window"),
            "byte_length": info.get("byte_length"), "max_bytes": entry.get("max_bytes", info.get("inplace_budget")),
        }, counts)
        for site in info.get("sites", []):
            # A merged duplicate keeps one entry offset, but each site points at its own copy.
            conn.execute(
                "INSERT INTO pointer (rom_id, site, target, kind, class) VALUES (?, ?, ?, ?, 'text') "
                "ON CONFLICT (rom_id, site) DO UPDATE SET target = excluded.target, kind = excluded.kind, "
                "class = CASE WHEN pointer.class = 'unknown' THEN excluded.class ELSE pointer.class END",
                (rid, to_offset(site["offset"]), to_offset(site.get("target", address)),
                 site.get("kind", "aligned")))
            counts["pointer"] += 1
    _evidence(conn, project, "catalog import: " + json.dumps(counts, sort_keys=True), rom=rid)
    conn.commit()
    return counts


# --- operation files -----------------------------------------------------------------------------------------

def import_operations(conn: sqlite3.Connection, project: str, raw: bytes, *, name: str,
                      position: int | None = None) -> dict:
    """One SHA-pinned operation file. Input and output ROMs are linked when their hashes are registered."""
    return _atomic(conn, f"operation file {name}",
                   lambda: _import_operations(conn, project, raw, name=name, position=position))


def _import_operations(conn: sqlite3.Connection, project: str, raw: bytes, *, name: str,
                       position: int | None) -> dict:
    spec = json.loads(raw)
    rows = spec.get("ops")
    if not isinstance(rows, list):
        raise AtlasError(f"{name}: no 'ops' list")
    file_sha = hashlib.sha256(raw).hexdigest()
    if conn.execute("SELECT 1 FROM operation_set WHERE project_id = ? AND file_sha256 = ?",
                    (project, file_sha)).fetchone():
        return {"operations": 0, "already_imported": True}

    def linked(*fields: str) -> int | None:
        """Operation files pin ROMs by full hash or by a hash prefix of at least 8 hex digits."""
        for field in fields:
            value = str(spec.get(field) or "").lower()
            if len(value) >= 8:
                rows = conn.execute("SELECT id FROM rom WHERE project_id = ? AND (sha256 LIKE ? OR md5 LIKE ?)",
                                    (project, value + "%", value + "%")).fetchall()
                if len(rows) == 1:
                    return rows[0][0]
        return None

    cur = conn.execute(
        "INSERT INTO operation_set (project_id, name, file_sha256, input_rom_id, output_rom_id, position) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (project, name, file_sha, linked("input_sha256", "input_md5"), linked("output_sha256", "output_md5"),
         position))
    set_id = cur.lastrowid
    for row in rows:
        expected, replace = str(row["expected_hex"]).lower(), str(row["replace_hex"]).lower()
        if len(expected) != len(replace):
            raise AtlasError(f"{name}: operation at {row.get('offset')} changes length")
        conn.execute("INSERT INTO operation (set_id, address, expected_hex, replace_hex, reason) VALUES (?, ?, ?, ?, ?)",
                     (set_id, to_offset(row["offset"]), expected, replace, row.get("grund") or row.get("reason")))
    counts = {"operations": len(rows), "guards": sum(1 for r in rows if r["expected_hex"] == r["replace_hex"])}
    ev = _evidence(conn, project, f"operation file {name}: " + json.dumps(counts, sort_keys=True), ref=file_sha)
    conn.execute("INSERT INTO evidence_link (evidence_id, entity, entity_id) VALUES (?, 'operation_set', ?)",
                 (ev, set_id))
    conn.commit()
    return counts


# --- JSON lines (project-specific adapters) ------------------------------------------------------------------

def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _lookup(conn: sqlite3.Connection, sql: str, args: tuple, what: str) -> int:
    row = conn.execute(sql, args).fetchone()
    if row is None:
        raise AtlasError(f"unknown {what}: {args[-1]!r}")
    return row[0]


def _text_ref(conn: sqlite3.Connection, project: str, ref: Mapping) -> int:
    rid = rom_id(conn, project, ref["rom"])
    return _lookup(conn, "SELECT id FROM text WHERE rom_id = ? AND address = ?",
                   (rid, to_offset(ref["address"])), "text address")


def _resolve(conn: sqlite3.Connection, project: str, table: str, row: dict) -> dict:
    """Turn the readable references of a JSON line into foreign keys."""
    row = dict(row)
    if raw := sorted(RAW_KEYS & row.keys()):
        raise AtlasError(f"{table}: set {', '.join(raw)} through a readable reference such as 'rom' or "
                         f"'text_address', not directly")
    rid = None
    if "rom" in row:
        rid = rom_id(conn, project, row.pop("rom"))
        if "rom_id" in _columns(conn, table):
            row["rom_id"] = rid
    for col in ADDRESS_COLUMNS.get(table, set()) & row.keys():
        row[col] = to_offset(row[col])
    if "text_address" in row:
        if rid is None:
            raise AtlasError(f"{table}: text_address needs rom")
        address = to_offset(row.pop("text_address"))
        found = conn.execute("SELECT id FROM text WHERE rom_id = ? AND address = ?", (rid, address)).fetchone()
        if table == "coverage":
            row.setdefault("address", address)
            row["text_id"] = found[0] if found else None
        elif found is None:
            raise AtlasError(f"{table}: no text at 0x{address:X}")
        else:
            row["text_id"] = found[0]
    if "map_key" in row and table in ("context", "event"):
        row["map_id"] = _lookup(conn, "SELECT id FROM map WHERE rom_id = ? AND map_key = ?",
                                (rid, row.pop("map_key")), "map")
    if "script_address" in row:
        row["script_id"] = _lookup(conn, "SELECT id FROM script WHERE rom_id = ? AND address = ?",
                                   (rid, to_offset(row.pop("script_address"))), "script")
    if table == "script_flagvar":
        row["flagvar_id"] = _lookup(conn, "SELECT id FROM flagvar WHERE rom_id = ? AND kind = ? AND number = ?",
                                    (rid, row.pop("flagvar_kind"), row.pop("flagvar_number")), "flag/var")
    if table == "coverage" and "run" in row:
        row["run_id"] = _lookup(conn, "SELECT id FROM run WHERE rom_id = ? AND label = ?", (rid, row.pop("run")), "run")
    if table == "vote" and "suggestion" in row:
        row["suggestion_id"] = _lookup(
            conn, "SELECT s.id FROM suggestion s JOIN text t ON t.id = s.text_id JOIN rom r ON r.id = t.rom_id "
                  "WHERE r.project_id = ? AND s.id = ?", (project, int(row.pop("suggestion"))), "suggestion")
    if table == "text_link":
        row["from_id"] = _text_ref(conn, project, row.pop("from"))
        row["to_id"] = _text_ref(conn, project, row.pop("to"))
    if table == "evidence":
        row["project_id"] = project
        row.setdefault("created_at", now())
    if table in ("suggestion", "vote", "coverage") and "created_at" in _columns(conn, table):
        row.setdefault("created_at", now())
    if table == "coverage":
        row.setdefault("seen_at", now())
    if table == "run":
        row.setdefault("started_at", now())
    return row


def import_jsonl(conn: sqlite3.Connection, project: str, lines: Iterable[str], *, source_name: str = "jsonl") -> dict:
    """Rows from a project-specific adapter, one JSON object per line with a ``table`` field.

    Every row is checked against the schema (unknown table or column = error, nothing written)."""
    counts: dict = {}
    try:
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            data = json.loads(line)
            table = data.pop("table", None)
            if table not in JSONL_TABLES:
                raise AtlasError(f"line {number}: table {table!r} not importable; use one of {sorted(JSONL_TABLES)}")
            links = data.pop("links", []) if table == "evidence" else []
            row = _resolve(conn, project, table, data)
            unknown = set(row) - _columns(conn, table)
            if unknown:
                raise AtlasError(f"line {number}: unknown column(s) for {table}: {', '.join(sorted(unknown))}")
            if table == "text":
                _upsert_text(conn, row, counts)
                continue
            if table in UPSERT_KEYS:
                _upsert(conn, table, row)
            else:
                verb = "INSERT OR REPLACE" if table == "vote" else "INSERT"
                # Only a duplicate may be skipped. OR IGNORE would also swallow rows that break a CHECK.
                skip = " ON CONFLICT DO NOTHING" if table in ("coverage", "text_link") else ""
                cur = conn.execute(f"{verb} INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))}){skip}",
                                   tuple(row.values()))
                if table == "evidence":
                    for link in links:
                        _link(conn, project, cur.lastrowid, link)
            counts[table] = counts.get(table, 0) + 1
    except _IMPORT_ERRORS as exc:
        conn.rollback()
        kind = "" if isinstance(exc, AtlasError) else f"{type(exc).__name__}: "
        raise AtlasError(f"{source_name}: {kind}{exc}") from exc
    _evidence(conn, project, f"jsonl import {Path(source_name).name}: " + json.dumps(counts, sort_keys=True))
    conn.commit()
    return counts


def _link(conn: sqlite3.Connection, project: str, evidence: int, link: Mapping) -> None:
    entity = link["entity"]
    if entity == "rom":
        target = rom_id(conn, project, link["rom"])
    elif entity == "text":
        target = _text_ref(conn, project, link)
    elif entity == "pointer":
        target = _lookup(conn, "SELECT id FROM pointer WHERE rom_id = ? AND site = ?",
                         (rom_id(conn, project, link["rom"]), to_offset(link["site"])), "pointer site")
    elif entity == "operation_set":
        target = _lookup(conn, "SELECT id FROM operation_set WHERE project_id = ? AND name = ?",
                         (project, link["name"]), "operation file")
    else:
        target = int(link["id"])
    conn.execute("INSERT OR IGNORE INTO evidence_link (evidence_id, entity, entity_id) VALUES (?, ?, ?)",
                 (evidence, entity, target))


# --- queries -------------------------------------------------------------------------------------------------

def stats(conn: sqlite3.Connection) -> dict:
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    out: dict = {"schema_version": SCHEMA_VERSION,
                 "rows": {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}}
    out["roms"] = [dict(r) for r in conn.execute(
        "SELECT r.label, r.role, substr(r.sha256, 1, 12) AS sha256, "
        "(SELECT count(*) FROM text t WHERE t.rom_id = r.id) AS texts, "
        "(SELECT count(*) FROM text t WHERE t.rom_id = r.id AND t.status IN ('reviewed', 'final')) AS reviewed, "
        "(SELECT count(*) FROM text t WHERE t.rom_id = r.id AND t.machine = 1) AS ai_marked "
        "FROM rom r ORDER BY r.id")]
    out["coverage"] = [dict(r) for r in conn.execute(
        "SELECT run.label, run.kind, count(c.address) AS seen, count(c.text_id) AS known_texts "
        "FROM run LEFT JOIN coverage c ON c.run_id = run.id GROUP BY run.id ORDER BY run.id")]
    out["evidence"] = [dict(r) for r in conn.execute(
        "SELECT kind, result, summary, created_at FROM evidence ORDER BY id DESC LIMIT 10")]
    return out


SPOKEN_EXCLUDED = ("sign", "menu")
REQUIRED_CONTEXT = ("speaker", "speaker_gender", "tone")


def check(conn: sqlite3.Connection, project: str, gendered_words: Iterable[str] = ()) -> dict:
    """Rules 7 and 8 of docs/ATLAS.md for one project.

    ``missing_context``: reviewed or final lines that are spoken but lack speaker, speaker gender or tone.
    ``pronoun_lock``: lines that address the player and use one of ``gendered_words`` while the player picks
    a gender. The word list belongs to the target language and comes from the project, not from Glyphwerk.
    """
    choice = conn.execute("SELECT player_gender_choice FROM project WHERE id = ?", (project,)).fetchone()
    if choice is None:
        raise AtlasError(f"unknown project {project!r}")
    missing = []
    rows = conn.execute(
        "SELECT r.label, t.address, t.status, c.event, c.speaker, c.speaker_gender, c.tone "
        "FROM text t JOIN rom r ON r.id = t.rom_id LEFT JOIN context c ON c.text_id = t.id "
        "WHERE r.project_id = ? AND t.status IN ('reviewed', 'final') "
        f"AND coalesce(c.event, '') NOT IN ({', '.join('?' * len(SPOKEN_EXCLUDED))}) "
        "ORDER BY r.id, t.address", (project, *SPOKEN_EXCLUDED))
    for row in rows:
        absent = [name for name in REQUIRED_CONTEXT if not row[name]]
        if absent:
            missing.append({"rom": row["label"], "address": f"0x{row['address']:07X}", "status": row["status"],
                            "missing": absent})
    words = sorted({w.strip().lower() for w in gendered_words if w.strip()})
    locked = []
    if choice[0] and words:
        pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.I)
        for row in conn.execute(
                "SELECT DISTINCT r.label, t.address, t.target FROM text t JOIN rom r ON r.id = t.rom_id "
                "JOIN context c ON c.text_id = t.id WHERE r.project_id = ? AND c.addresses_player = 1 "
                "AND t.target IS NOT NULL ORDER BY r.id, t.address", (project,)):
            hits = sorted({m.group(1).lower() for m in pattern.finditer(row["target"])})
            if hits:
                locked.append({"rom": row["label"], "address": f"0x{row['address']:07X}", "words": hits})
    return {"project": project, "player_gender_choice": bool(choice[0]),
            "pronoun_lock_checked": bool(choice[0] and words),
            "missing_context": missing, "pronoun_lock": locked}


def query(conn: sqlite3.Connection, sql: str, params: Iterable = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(params))]
