"""Atlas v0 with synthetic data only: no ROM bytes and no game text."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

import pytest

from glyphwerk import atlas
from glyphwerk.cli import main

ROOT = Path(__file__).resolve().parents[1]
MARKER = b"SYNTHETIC-ROM-BYTES-MUST-NOT-LAND-IN-THE-ATLAS"


def rom_bytes(variant: int = 0) -> bytes:
    return MARKER + bytes([variant]) * 64 + bytes(range(256)) * 4


def make(tmp_path: Path) -> tuple[sqlite3.Connection, Path]:
    path = tmp_path / "demo.atlas"
    conn = atlas.init(path, project="demo-de", name="Demo DE", target_language="de", base_game="BPRE")
    return conn, path


def catalog() -> tuple[dict, dict]:
    entries = [
        {"id": "str.100", "source": "Hello there!", "target": "Hallo!", "category": "dialog"},
        {"id": "str.140", "source": "Take this.", "target": "", "category": "dialog"},
        {"id": "str.180", "source": "No offset known", "target": ""},
    ]
    manifest = {"entries": [
        {"id": "str.100", "offset": 0x100, "byte_length": 13, "inplace_budget": 13,
         "sites": [{"offset": 0x20, "kind": "aligned", "aligned": True},
                   {"offset": 0x31, "kind": "loadpointer", "aligned": False}]},
        {"id": "str.140", "offset": 0x140, "byte_length": 11, "inplace_budget": 11,
         "sites": [{"offset": 0x24, "kind": "aligned", "aligned": True}]},
    ]}
    return {"schema_version": 1, "entries": entries}, manifest


def test_schema_matches_documentation():
    doc = (ROOT / "docs" / "ATLAS.md").read_text(encoding="utf-8")
    block = re.search(r"```sql\n(.*?)```", doc, re.S).group(1)
    assert block == atlas.SCHEMA_SQL


def test_init_creates_and_never_overwrites(tmp_path):
    conn, path = make(tmp_path)
    assert conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "0"
    conn.close()
    with pytest.raises(atlas.AtlasError, match="never overwritten"):
        atlas.init(path, project="x", name="x", target_language="de")


def test_rom_is_registered_by_hash_only(tmp_path):
    conn, path = make(tmp_path)
    data = rom_bytes()
    rid = atlas.import_rom(conn, "demo-de", data, label="EN 1.0", role="base")
    row = conn.execute("SELECT sha256, md5, size, role FROM rom WHERE id = ?", (rid,)).fetchone()
    assert row["sha256"] == hashlib.sha256(data).hexdigest()
    assert row["size"] == len(data) and row["role"] == "base"
    assert atlas.rom_id(conn, "demo-de", row["sha256"][:10]) == rid
    assert atlas.import_rom(conn, "demo-de", data, label="EN 1.0", role="base") == rid
    with pytest.raises(atlas.AtlasError, match="already registered"):
        atlas.import_rom(conn, "demo-de", data, label="other", role="base")
    conn.close()
    assert MARKER not in path.read_bytes()


def test_catalog_import_texts_pointers_and_protection(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    cat, man = catalog()
    counts = atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    assert counts["text_new"] == 2 and counts["skipped_no_offset"] == 1 and counts["pointer"] == 3
    rows = {r["address"]: dict(r) for r in conn.execute("SELECT * FROM text")}
    assert rows[0x100]["status"] == "translated" and rows[0x140]["status"] == "untranslated"
    kinds = {r["site"]: r["kind"] for r in conn.execute("SELECT site, kind FROM pointer")}
    assert kinds == {0x20: "aligned", 0x31: "loadpointer", 0x24: "aligned"}

    conn.execute("UPDATE text SET status = 'reviewed' WHERE address = 256")
    cat["entries"][0]["target"] = "Hallo, du!"
    cat["entries"][0]["status"] = "fuzzy"
    again = atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    assert again["text_conflict"] == 1
    kept = conn.execute("SELECT target, status FROM text WHERE address = 256").fetchone()
    assert tuple(kept) == ("Hallo!", "reviewed")


def test_import_never_clears_ai_mark(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    line = {"table": "text", "rom": "EN 1.0", "address": "0x08000200", "source": "Hi", "target": "Hi DE",
            "status": "fuzzy", "machine": 1}
    atlas.import_jsonl(conn, "demo-de", [json.dumps(line)])
    line.update(machine=0, status="translated")
    atlas.import_jsonl(conn, "demo-de", [json.dumps(line)])
    row = conn.execute("SELECT address, machine, status FROM text").fetchone()
    assert tuple(row) == (0x200, 1, "translated")


def test_operation_file_links_roms_and_counts_guards(tmp_path):
    conn, _ = make(tmp_path)
    base, built = rom_bytes(0), rom_bytes(1)
    atlas.import_rom(conn, "demo-de", base, label="EN 1.0", role="base")
    atlas.import_rom(conn, "demo-de", built, label="DE 1", role="build", parent="EN 1.0")
    spec = {"input_sha256": hashlib.sha256(base).hexdigest(), "output_sha256": hashlib.sha256(built).hexdigest(),
            "ops": [{"offset": "0x40", "expected_hex": "00", "replace_hex": "01", "grund": "synthetic"},
                    {"offset": "0x41", "expected_hex": "aabb", "replace_hex": "aabb"}]}
    raw = json.dumps(spec).encode()
    assert atlas.import_operations(conn, "demo-de", raw, name="ops.json", position=1) == {"operations": 2, "guards": 1}
    assert atlas.import_operations(conn, "demo-de", raw, name="ops.json")["already_imported"]
    s = conn.execute("SELECT input_rom_id, output_rom_id FROM operation_set").fetchone()
    assert tuple(s) == (1, 2)
    assert [tuple(r) for r in conn.execute("SELECT address, guard FROM operation ORDER BY address")] == [
        (0x40, 0), (0x41, 1)]
    bad = json.dumps({"ops": [{"offset": 1, "expected_hex": "00", "replace_hex": "0102"}]}).encode()
    with pytest.raises(atlas.AtlasError, match="changes length"):
        atlas.import_operations(conn, "demo-de", bad, name="bad.json")


def test_jsonl_world_context_coverage_and_evidence(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    rows = [
        {"table": "text", "rom": "EN 1.0", "address": 0x300, "source": "A sign."},
        {"table": "map", "rom": "EN 1.0", "map_key": "3.0", "bank": 3, "number": 0, "name": "Town"},
        {"table": "script", "rom": "EN 1.0", "address": "0x500", "commands": json.dumps(["msgbox", "end"])},
        {"table": "event", "rom": "EN 1.0", "map_key": "3.0", "kind": "sign", "x": 4, "y": 5,
         "script_address": "0x500"},
        {"table": "flagvar", "rom": "EN 1.0", "kind": "flag", "number": 0x200, "name": "FLAG_SYNTH"},
        {"table": "script_flagvar", "rom": "EN 1.0", "script_address": "0x500", "flagvar_kind": "flag",
         "flagvar_number": 0x200, "op": "set"},
        {"table": "context", "rom": "EN 1.0", "text_address": "0x300", "map_key": "3.0", "event": "sign",
         "origin": "script", "note": "calm, short"},
        {"table": "run", "rom": "EN 1.0", "kind": "bot", "label": "run-1"},
        {"table": "coverage", "rom": "EN 1.0", "run": "run-1", "text_address": "0x300", "map_key": "3.0"},
        {"table": "coverage", "rom": "EN 1.0", "run": "run-1", "text_address": "0x999"},
        {"table": "evidence", "kind": "gate", "result": "green", "summary": "synthetic gate",
         "links": [{"entity": "text", "rom": "EN 1.0", "address": "0x300"}]},
    ]
    counts = atlas.import_jsonl(conn, "demo-de", [json.dumps(r) for r in rows])
    assert counts["coverage"] == 2 and counts["evidence"] == 1
    summary = atlas.stats(conn)
    assert summary["coverage"] == [{"label": "run-1", "kind": "bot", "seen": 2, "known_texts": 1}]
    link = conn.execute("SELECT entity, entity_id FROM evidence_link WHERE entity = 'text'").fetchone()
    assert tuple(link) == ("text", 1)


def test_jsonl_rejects_unknown_columns_and_writes_nothing(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    good = {"table": "text", "rom": "EN 1.0", "address": 0x10, "source": "ok"}
    bad = {"table": "text", "rom": "EN 1.0", "address": 0x20, "source": "x", "rom_bytes": "00"}
    with pytest.raises(atlas.AtlasError, match="unknown column"):
        atlas.import_jsonl(conn, "demo-de", [json.dumps(good), json.dumps(bad)])
    assert conn.execute("SELECT count(*) FROM text").fetchone()[0] == 0
    with pytest.raises(atlas.AtlasError, match="not importable"):
        atlas.import_jsonl(conn, "demo-de", [json.dumps({"table": "meta", "key": "x", "value": "y"})])


def test_reimport_keeps_reviewed_pointer_class_and_accepts_gate_classes(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    cat, man = catalog()
    atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    for site, klass in ((0x20, "data"), (0x31, "literal"), (0x24, "entry")):
        line = {"table": "pointer", "rom": "EN 1.0", "site": site, "target": 0x100, "kind": "aligned", "class": klass}
        atlas.import_jsonl(conn, "demo-de", [json.dumps(line)])
    conn.execute("UPDATE pointer SET class = 'unknown' WHERE site = 0x24")
    conn.commit()
    atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    classes = {r["site"]: r["class"] for r in conn.execute("SELECT site, class FROM pointer")}
    assert classes == {0x20: "data", 0x31: "literal", 0x24: "text"}


def test_merged_duplicate_sites_point_at_their_own_copy(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    cat = {"schema_version": 1, "entries": [{"id": "str.100", "source": "Same text", "target": ""}]}
    man = {"entries": [{"id": "str.100", "offset": 0x100, "sites": [
        {"offset": 0x20, "kind": "aligned", "aligned": True, "target": 0x100},
        {"offset": 0x28, "kind": "aligned", "aligned": True, "target": 0x180}]}]}
    atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    targets = {r["site"]: r["target"] for r in conn.execute("SELECT site, target FROM pointer")}
    assert targets == {0x20: 0x100, 0x28: 0x180}


def test_jsonl_cannot_reach_into_another_project(tmp_path):
    conn, _ = make(tmp_path)
    conn.execute("INSERT INTO project (id, name, target_language) VALUES ('other-fr', 'Other', 'fr')")
    conn.execute("INSERT INTO rom (project_id, label, sha256, role) VALUES ('other-fr', 'EN', 'ab', 'base')")
    conn.commit()
    other = conn.execute("SELECT id FROM rom WHERE project_id = 'other-fr'").fetchone()[0]
    line = {"table": "text", "rom_id": other, "address": 0x10, "source": "x"}
    with pytest.raises(atlas.AtlasError, match="readable reference"):
        atlas.import_jsonl(conn, "demo-de", [json.dumps(line)])
    with pytest.raises(atlas.AtlasError, match="unknown ROM"):
        atlas.import_jsonl(conn, "demo-de", [json.dumps({"table": "text", "rom": "EN", "address": 1, "source": "x"})])
    assert conn.execute("SELECT count(*) FROM text").fetchone()[0] == 0


def test_import_errors_roll_back_and_become_atlas_errors(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    cat, man = catalog()
    man["entries"][1]["sites"] = [{"kind": "aligned"}]  # no offset: KeyError inside the importer
    with pytest.raises(atlas.AtlasError, match="KeyError"):
        atlas.import_catalog(conn, "demo-de", "EN 1.0", cat, man)
    assert conn.execute("SELECT count(*) FROM text").fetchone()[0] == 0
    assert not conn.in_transaction
    bad = json.dumps({"ops": [{"offset": 1, "expected_hex": None, "replace_hex": "01"}]}).encode()
    with pytest.raises(atlas.AtlasError):
        atlas.import_operations(conn, "demo-de", bad, name="bad.json")
    assert conn.execute("SELECT count(*) FROM operation_set").fetchone()[0] == 0
    with pytest.raises(atlas.AtlasError, match="TypeError"):
        atlas.import_jsonl(conn, "demo-de", [json.dumps({"table": "vote", "suggestion": [1], "author": "a",
                                                         "value": 1})])


def test_ai_draft_never_replaces_a_human_target(tmp_path):
    conn, _ = make(tmp_path)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    human = {"table": "text", "rom": "EN 1.0", "address": 0x200, "source": "Hi", "target": "Hallo", "machine": 0}
    atlas.import_jsonl(conn, "demo-de", [json.dumps(human)])
    draft = dict(human, target="Hi zusammen", machine=1, origin="gemini-batch")
    counts = atlas.import_jsonl(conn, "demo-de", [json.dumps(draft)])
    assert counts["kept_human"] == 1
    row = conn.execute("SELECT target, machine, status FROM text").fetchone()
    assert tuple(row) == ("Hallo", 0, "translated")
    sug = conn.execute("SELECT target, author, machine, state FROM suggestion").fetchone()
    assert tuple(sug) == ("Hi zusammen", "gemini-batch", 1, "open")


def test_offsets():
    assert atlas.to_offset("0x08001234") == 0x1234
    assert atlas.to_offset(0x09000010) == 0x1000010
    assert atlas.to_offset("4096") == 4096
    with pytest.raises(atlas.AtlasError):
        atlas.to_offset(-1)


def test_cli_round_trip_and_read_only_query(tmp_path, capsys):
    path = tmp_path / "cli.atlas"
    rom = tmp_path / "base.gba"
    rom.write_bytes(rom_bytes())
    cat, man = catalog()
    (tmp_path / "catalog.json").write_text(json.dumps(cat), encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps(man), encoding="utf-8")
    assert main(["atlas", "init", str(path), "--project", "demo-de", "--target-language", "de"]) == 0
    assert main(["atlas", "import", str(path), "rom", str(rom), "--label", "EN 1.0"]) == 0
    assert main(["atlas", "import", str(path), "catalog", str(tmp_path / "catalog.json"), "--rom", "EN 1.0",
                 "--manifest", str(tmp_path / "manifest.json")]) == 0
    capsys.readouterr()
    assert main(["atlas", "query", str(path), "--stats"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rows"]["text"] == 2 and out["roms"][0]["texts"] == 2
    assert main(["atlas", "query", str(path), "SELECT status, count(*) AS n FROM text GROUP BY status"]) == 0
    assert {r["status"]: r["n"] for r in json.loads(capsys.readouterr().out)} == {"translated": 1, "untranslated": 1}
    assert main(["atlas", "query", str(path), "DELETE FROM text"]) == 1
    assert "readonly" in capsys.readouterr().err
    assert main(["atlas", "import", str(path), "rom", str(rom), "--label", "again"]) == 1


def test_check_required_context_and_pronoun_lock(tmp_path, capsys):
    path = tmp_path / "gender.atlas"
    conn = atlas.init(path, project="demo-de", name="Demo DE", target_language="de", player_gender_choice=True)
    atlas.import_rom(conn, "demo-de", rom_bytes(), label="EN 1.0", role="base")
    rows = [
        {"table": "text", "rom": "EN 1.0", "address": 0x10, "source": "Hi!", "target": "Hallo, mein Junge!",
         "status": "reviewed"},
        {"table": "text", "rom": "EN 1.0", "address": 0x20, "source": "Hi!", "target": "Hallo, {PLAYER}!",
         "status": "reviewed"},
        {"table": "text", "rom": "EN 1.0", "address": 0x30, "source": "Shop", "target": "Laden", "status": "final"},
        {"table": "context", "rom": "EN 1.0", "text_address": "0x10", "event": "person", "origin": "manual",
         "speaker": "Mother", "speaker_gender": "female", "tone": "warm", "addresses_player": 1},
        {"table": "context", "rom": "EN 1.0", "text_address": "0x20", "event": "person", "origin": "manual",
         "speaker": "Rival", "addresses_player": 1},
        {"table": "context", "rom": "EN 1.0", "text_address": "0x30", "event": "sign", "origin": "manual"},
    ]
    atlas.import_jsonl(conn, "demo-de", [json.dumps(r) for r in rows])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO context (text_id, speaker_gender, origin) VALUES (1, 'x', 'manual')")
    result = atlas.check(conn, "demo-de", ["junge", "Mädchen"])
    assert result["missing_context"] == [
        {"rom": "EN 1.0", "address": "0x0000020", "status": "reviewed", "missing": ["speaker_gender", "tone"]}]
    assert result["pronoun_lock"] == [{"rom": "EN 1.0", "address": "0x0000010", "words": ["junge"]}]
    conn.close()
    words = tmp_path / "words.txt"
    words.write_text("Junge\nMädchen\n", encoding="utf-8")
    assert main(["atlas", "check", str(path), "--gendered-words", str(words)]) == 1
    assert json.loads(capsys.readouterr().out)["pronoun_lock_checked"] is True
    assert main(["atlas", "check", str(path)]) == 1
    assert "no --gendered-words" in capsys.readouterr().err
