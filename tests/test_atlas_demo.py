"""The synthetic demo atlas: deterministic, schema-valid, no ROM bytes, rule 7 clean."""
import sqlite3

import pytest

from glyphwerk import atlas
from glyphwerk.atlas.demo import DEMO_ROM_LABEL, build_demo_atlas, demo_rows
from glyphwerk.cli import main

ROWS = "SELECT t.address, t.source, t.target, t.status, t.machine FROM text t ORDER BY t.address"
SUGGESTIONS = "SELECT text_id, target, author, machine FROM suggestion ORDER BY id"
VOTES = "SELECT suggestion_id, voter, value, weight FROM vote ORDER BY suggestion_id, voter"


def _dump(path):
    conn = atlas.connect(path, readonly=True)
    try:
        return [conn.execute(sql).fetchall() for sql in (ROWS, SUGGESTIONS, VOTES)]
    finally:
        conn.close()


def test_demo_atlas_has_every_workshop_case(tmp_path):
    counts = build_demo_atlas(tmp_path / "demo.db", texts=200, seed=3)
    assert counts["text_new"] == 200 and counts["context"] == 200
    assert counts["suggestion"] > 0 and counts["vote"] > 0

    conn = atlas.connect(tmp_path / "demo.db", readonly=True)
    statuses = {row[0] for row in conn.execute("SELECT DISTINCT status FROM text")}
    assert statuses == {"untranslated", "translated", "reviewed", "final"}
    assert conn.execute("SELECT count(*) FROM text WHERE machine = 1").fetchone()[0] > 0
    assert conn.execute("SELECT count(*) FROM suggestion WHERE machine = 1").fetchone()[0] > 0
    assert conn.execute("SELECT count(*) FROM vote WHERE weight = 2").fetchone()[0] > 0
    assert conn.execute("SELECT count(*) FROM vote WHERE value = -1").fetchone()[0] > 0
    # translated spoken lines without context: the "context missing" card
    assert conn.execute(
        "SELECT count(*) FROM text t JOIN context c ON c.text_id = t.id "
        "WHERE c.event = 'person' AND c.speaker IS NULL AND t.status = 'translated'").fetchone()[0] > 0
    # rule 7 holds for every reviewed or final line
    assert atlas.check(conn, "demo-quest-de")["missing_context"] == []
    assert tuple(conn.execute("SELECT label, size FROM rom").fetchone()) == (DEMO_ROM_LABEL, len(
        b"glyphwerk demo rom demo-quest-de 3"))
    conn.close()


def test_demo_atlas_is_deterministic(tmp_path):
    build_demo_atlas(tmp_path / "a.db", texts=120, seed=9)
    build_demo_atlas(tmp_path / "b.db", texts=120, seed=9)
    build_demo_atlas(tmp_path / "c.db", texts=120, seed=10)
    assert _dump(tmp_path / "a.db") == _dump(tmp_path / "b.db")
    assert _dump(tmp_path / "a.db") != _dump(tmp_path / "c.db")


def test_demo_rows_hold_no_game_vocabulary():
    text = " ".join(row.get("source", "") + row.get("target", "") for row in demo_rows(texts=400, seed=5))
    for word in ("Pokémon", "Pokemon", "Trainer", "Poké Ball", "Badge"):
        assert word not in text


def test_demo_refuses_an_existing_file(tmp_path):
    (tmp_path / "x.db").write_bytes(b"")
    with pytest.raises(atlas.AtlasError):
        build_demo_atlas(tmp_path / "x.db", texts=5)
    with pytest.raises(ValueError):
        demo_rows(texts=0)


def test_cli_atlas_demo(tmp_path, capsys):
    assert main(["atlas", "demo", str(tmp_path / "cli.db"), "--texts", "40", "--seed", "2"]) == 0
    assert "synthetic" in capsys.readouterr().out
    conn = sqlite3.connect(tmp_path / "cli.db")
    assert conn.execute("SELECT count(*) FROM text").fetchone()[0] == 40
    conn.close()
