"""Decomp text round trip on a tiny invented source tree (no game text, no ROM)."""

import json

import pytest

from glyphwerk import decomp
from glyphwerk.cli import main
from glyphwerk.l10n import validate_catalog

ASM = """MapDemo_EventScript_Guide::
\tmsgbox MapDemo_Text_Welcome, MSGBOX_NPC
\tend

MapDemo_Text_Welcome:
\t.string "Welcome to the demo town!\\n"
\t.string "Say hi to {RIVAL}.\\p"
\t.string "The \\"old\\" road is closed.$"

MapDemo_Text_Short::
\t.string "Bye!$"
"""

C_SRC = """static const u8 sText_Yes[] = _("YES");
static const u8 sText_Long[] = _("Choose "
                                 "a team.");
const u8 *const gMenu[] = { COMPOUND_STRING("Bag"), COMPOUND_STRING("Exit") };
"""


@pytest.fixture()
def tree(tmp_path):
    (tmp_path / "data" / "maps" / "Demo").mkdir(parents=True)
    (tmp_path / "data" / "maps" / "Demo" / "scripts.inc").write_text(ASM, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "menu.c").write_text(C_SRC, encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "ignored.inc").write_text('X::\n\t.string "build output$"\n', encoding="utf-8")
    return tmp_path


def by_id(catalog):
    return {e["id"]: e for e in catalog["entries"]}


def test_extract_reads_asm_blocks_and_c_literals(tree):
    cat = decomp.extract(tree)
    validate_catalog(cat)
    entries = by_id(cat)
    welcome = entries["data/maps/Demo/scripts.inc:MapDemo_Text_Welcome"]
    assert welcome["source"] == 'Welcome to the demo town!\\nSay hi to {RIVAL}.\\pThe \\"old\\" road is closed.'
    assert welcome["origin"] == {"file": "data/maps/Demo/scripts.inc", "line": 6, "kind": "asm", "terminator": "$"}
    assert entries["data/maps/Demo/scripts.inc:MapDemo_Text_Short"]["source"] == "Bye!"
    assert entries["src/menu.c:sText_Yes"]["source"] == "YES"
    assert entries["src/menu.c:sText_Long"]["source"] == "Choose a team."
    assert [e["source"] for e in cat["entries"] if e["id"].startswith("src/menu.c:L")] == ["Bag", "Exit"]
    assert not any("build output" in e["source"] for e in cat["entries"])


def test_ids_are_unique_for_repeated_lines(tree):
    ids = [e["id"] for e in decomp.extract(tree)["entries"]]
    assert len(ids) == len(set(ids))
    assert "src/menu.c:L4.2" in ids


def test_apply_writes_back_and_reextract_matches(tree):
    cat = decomp.extract(tree)
    entries = by_id(cat)
    entries["data/maps/Demo/scripts.inc:MapDemo_Text_Welcome"]["target"] = (
        'Willkommen in der Demostadt!\\nGrüß {RIVAL}.\\pDie "alte" Straße ist zu.')
    entries["src/menu.c:sText_Long"]["target"] = "Wähle ein Team."
    entries["src/menu.c:sText_Yes"]["target"] = "JA"
    report = decomp.apply(tree, cat)
    assert report["ok"] and sorted(report["written"]) == sorted([
        "data/maps/Demo/scripts.inc:MapDemo_Text_Welcome", "src/menu.c:sText_Long", "src/menu.c:sText_Yes"])
    asm = (tree / "data" / "maps" / "Demo" / "scripts.inc").read_text(encoding="utf-8")
    assert '\t.string "Willkommen in der Demostadt!\\n"' in asm
    assert '\t.string "Die \\"alte\\" Straße ist zu.$"' in asm
    assert 'MapDemo_Text_Short::\n\t.string "Bye!$"' in asm
    again = by_id(decomp.extract(tree))
    assert again["data/maps/Demo/scripts.inc:MapDemo_Text_Welcome"]["source"].startswith("Willkommen")
    assert again["src/menu.c:sText_Long"]["source"] == "Wähle ein Team."
    assert again["src/menu.c:sText_Yes"]["source"] == "JA"


def test_apply_is_fail_closed_on_drift_and_skips_ai(tree):
    cat = decomp.extract(tree)
    entries = by_id(cat)
    entries["data/maps/Demo/scripts.inc:MapDemo_Text_Short"]["target"] = "Tschüss!"
    entries["src/menu.c:sText_Yes"].update(target="JA", review="ai")
    path = tree / "data" / "maps" / "Demo" / "scripts.inc"
    path.write_text(ASM.replace("Bye!", "See you!"), encoding="utf-8")
    report = decomp.apply(tree, cat)
    assert report["drift"] == ["data/maps/Demo/scripts.inc:MapDemo_Text_Short"]
    assert report["ai_skipped"] == ["src/menu.c:sText_Yes"]
    assert report["ok"] is False
    assert "See you!" in path.read_text(encoding="utf-8")
    assert '_("YES")' in (tree / "src" / "menu.c").read_text(encoding="utf-8")


def test_apply_keeps_crlf_and_dry_run_writes_nothing(tree):
    path = tree / "data" / "maps" / "Demo" / "scripts.inc"
    path.write_bytes(ASM.replace("\n", "\r\n").encode("utf-8"))
    cat = decomp.extract(tree)
    by_id(cat)["data/maps/Demo/scripts.inc:MapDemo_Text_Short"]["target"] = "Tschüss!"
    before = path.read_bytes()
    assert decomp.apply(tree, cat, dry_run=True)["written"]
    assert path.read_bytes() == before
    decomp.apply(tree, cat)
    after = path.read_bytes()
    assert b'.string "Tsch\xc3\xbcss!$"\r\n' in after
    assert b"\n" not in after.replace(b"\r\n", b"")


def test_real_line_break_in_target_is_refused(tree):
    cat = decomp.extract(tree)
    by_id(cat)["src/menu.c:sText_Yes"]["target"] = "JA\nNEIN"
    with pytest.raises(ValueError):
        decomp.apply(tree, cat)


def test_cli_extract_check_apply(tree, tmp_path, capsys):
    out = tmp_path / "catalog.json"
    assert main(["decomp", "extract", str(tree), "--out", str(out), "--language", "de"]) == 0
    cat = json.loads(out.read_text(encoding="utf-8"))
    by_id(cat)["src/menu.c:sText_Yes"]["target"] = "JA"
    out.write_text(json.dumps(cat, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert main(["decomp", "apply", str(tree), "--catalog", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["written"] == ["src/menu.c:sText_Yes"]
    assert '_("JA")' in (tree / "src" / "menu.c").read_text(encoding="utf-8")
