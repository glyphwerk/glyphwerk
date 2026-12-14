"""Synthetic tests for glyphwerk.wiki static Markdown/JSON exporter."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from glyphwerk.atlas.core import connect, import_jsonl
from glyphwerk.atlas.demo import DEMO_ROM_LABEL, build_demo_atlas
from glyphwerk.wiki import export_wiki
from glyphwerk.wiki import main as wiki_cli_main


def test_wiki_export_from_synthetic_atlas_never_leaks_dialogue(tmp_path: Path) -> None:
    db_path = tmp_path / "demo.db"
    build_demo_atlas(db_path, texts=40, seed=7)

    # Add synthetic map, event, flagvar, run, and coverage rows plus a canary dialogue string
    canary_source = "CANARY_SECRET_SOURCE_DIALOGUE_9911"
    canary_target = "CANARY_SECRET_TARGET_DIALOGUE_9922"
    extra_rows = [
        {"table": "map", "rom": DEMO_ROM_LABEL, "map_key": "3.0", "bank": 3, "number": 0, "name": "Harbor Town", "width": 24, "height": 20},
        {"table": "event", "rom": DEMO_ROM_LABEL, "map_key": "3.0", "kind": "person", "ordinal": 1, "x": 5, "y": 8},
        {"table": "event", "rom": DEMO_ROM_LABEL, "map_key": "3.0", "kind": "sign", "ordinal": 1, "x": 10, "y": 4},
        {"table": "flagvar", "rom": DEMO_ROM_LABEL, "kind": "flag", "number": 0x0100, "name": "FLAG_MET_CAPTAIN", "note": "Harbor intro"},
        {"table": "flagvar", "rom": DEMO_ROM_LABEL, "kind": "var", "number": 0x4050, "name": "VAR_MAIN_STORY", "note": "Chapter index"},
        {"table": "text", "rom": DEMO_ROM_LABEL, "address": "0x199000", "key": "str.canary", "source": canary_source, "target": canary_target, "status": "final", "category": "dialogue"},
        {"table": "run", "rom": DEMO_ROM_LABEL, "kind": "bot", "label": "synthetic-run-1", "started_at": "2026-01-02T00:00:00Z"},
        {"table": "coverage", "rom": DEMO_ROM_LABEL, "run": "synthetic-run-1", "address": "0x199000", "seen_at": "2026-01-02T00:01:00Z", "map_key": "3.0"},
    ]
    conn = connect(db_path)
    try:
        import_jsonl(
            conn,
            "demo-quest-de",
            (json.dumps(row, ensure_ascii=False) for row in extra_rows),
            source_name="wiki test",
        )
    finally:
        conn.close()

    glossary_file = tmp_path / "glossary.json"
    glossary_file.write_text(
        json.dumps(
            {
                "language": "de",
                "terms": [
                    {"source": "Harbor Town", "target": "Hafenstadt", "kind": "place", "categories": ["map_names"]},
                    {"source": "Lantern", "target": "Laterne", "kind": "item"},
                ],
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "wiki_out"
    res = export_wiki(db_path, out_dir, glossary=glossary_file)

    assert res.total_texts == 41
    assert res.covered_texts == 1
    assert res.maps_count == 1
    assert res.speakers_count >= 1
    assert res.glossary_terms_count == 2
    assert set(res.files_written) == {
        "index.md",
        "maps.md",
        "characters_and_places.md",
        "flags_and_vars.md",
        "glossary.md",
        "coverage.md",
        "wiki_index.json",
    }

    # Verify every relative Markdown link resolves inside out_dir and NO canary dialogue ever appears!
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for fname in res.files_written:
        content = (out_dir / fname).read_text(encoding="utf-8")
        assert canary_source not in content
        assert canary_target not in content
        if fname.endswith(".md"):
            for target_link in link_re.findall(content):
                assert (out_dir / target_link).exists(), f"Broken wiki link {target_link} in {fname}"

    bundle = json.loads((out_dir / "wiki_index.json").read_text(encoding="utf-8"))
    assert bundle["summary"]["total_texts"] == 41
    assert bundle["maps"][0]["map_key"] == "3.0"
    assert bundle["maps"][0]["events"]["person"] == 1
    assert bundle["flags_and_vars"][0]["id"] == "0x0100"


def test_wiki_cli_entrypoint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = tmp_path / "cli_demo.db"
    build_demo_atlas(db_path, texts=10, seed=3)
    out_dir = tmp_path / "cli_wiki"

    rc = wiki_cli_main([str(db_path), "--out", str(out_dir)])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["total_texts"] == 10
    assert (out_dir / "index.md").exists()


def test_wiki_escapes_table_cells_and_overwrites_stale_glossary(tmp_path: Path) -> None:
    db_path = tmp_path / "escape.db"
    build_demo_atlas(db_path, texts=5, seed=2)
    conn = connect(db_path)
    try:
        import_jsonl(
            conn,
            "demo-quest-de",
            [
                json.dumps(
                    {
                        "table": "map",
                        "rom": DEMO_ROM_LABEL,
                        "map_key": "9.1",
                        "bank": 9,
                        "number": 1,
                        "name": "Port | North\nDock",
                        "width": 16,
                        "height": 12,
                    }
                ),
                json.dumps(
                    {
                        "table": "flagvar",
                        "rom": DEMO_ROM_LABEL,
                        "kind": "flag",
                        "number": 0x0200,
                        "name": "FLAG_A|B",
                        "note": "Line1\nLine2 | Note",
                    }
                ),
            ],
            source_name="escape test",
        )
    finally:
        conn.close()

    out_dir = tmp_path / "out"
    # First run WITH glossary
    export_wiki(db_path, out_dir, glossary={"terms": [{"source": "A | B", "target": "X | Y", "kind": "term"}]})
    gl1 = (out_dir / "glossary.md").read_text(encoding="utf-8")
    assert r"A \| B" in gl1 and r"X \| Y" in gl1

    # Second run WITHOUT glossary must overwrite stale glossary.md deterministically
    res2 = export_wiki(db_path, out_dir)
    assert res2.glossary_terms_count == 0
    gl2 = (out_dir / "glossary.md").read_text(encoding="utf-8")
    assert gl2 == "# Canonical Name Directory (0 terms)\n\nBack to [Wiki Home](index.md).\n\nNo glossary supplied.\n"

    maps_md = (out_dir / "maps.md").read_text(encoding="utf-8")
    assert r"| `9.1` | Port \| North Dock | 16x12 | 0 | 0 | 0 | 0 |" in maps_md
    fv_md = (out_dir / "flags_and_vars.md").read_text(encoding="utf-8")
    assert r"| flag | `0x0200` | FLAG_A\|B | 0 | Line1 Line2 \| Note |" in fv_md
