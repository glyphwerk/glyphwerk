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


BRANCHES = """const u8 gDex[] = _(
#if REVISION == 0
    "Its leaves have the\\n"
#else
    "Its leaf has the\\n"
#endif
    "power to heal.");
const u8 gNote[] = COMPOUND_STRING(    //TODO
    "First line.\\n" /* keep me? */
    "Second line."); // after
const u8 gTurns[] = COMPOUND_STRING(
    "Hurts for\\n"
    TURNS" turns.");
#define _(x) (x)
const u8 gLast[] = _("End");
"""


def test_c_text_with_branches_and_comments(tmp_path):
    path = tmp_path / "dex.h"
    path.write_text(BRANCHES, encoding="utf-8")
    cat = decomp.extract(tmp_path)
    validate_catalog(cat)
    entries = by_id(cat)
    assert {k: e["source"] for k, e in entries.items()} == {
        "dex.h:gDex:piece1": "Its leaves have the\\n",
        "dex.h:gDex:piece2": "Its leaf has the\\n",
        "dex.h:gDex:piece3": "power to heal.",
        "dex.h:gNote": "First line.\\nSecond line.",
        "dex.h:gLast": "End",
    }
    assert [(s["file"], s["line"]) for s in cat["skipped"]] == [("dex.h", 11)]
    entries["dex.h:gDex:piece2"]["target"] = "Sein Blatt hat die\\n"
    entries["dex.h:gDex:piece3"]["target"] = "Kraft zu heilen."
    entries["dex.h:gNote"]["target"] = "Erste Zeile."
    entries["dex.h:gLast"]["target"] = "Ende"
    report = decomp.apply(tmp_path, cat)
    assert report["ok"] and len(report["written"]) == 4
    text = path.read_text(encoding="utf-8")
    assert '    "Its leaves have the\\n"\n#else\n    "Sein Blatt hat die\\n"\n#endif\n    "Kraft zu heilen.");' in text
    assert 'COMPOUND_STRING(    //TODO\n    "Erste Zeile."); // after' in text
    assert 'TURNS" turns."' in text and '_("Ende")' in text
    assert by_id(decomp.extract(tmp_path))["dex.h:gDex:piece2"]["source"] == "Sein Blatt hat die\\n"


def test_every_branch_may_close_the_call(tmp_path):
    path = tmp_path / "items.h"
    path.write_text(
        'x = {\n.a = _(\n#if NEW\n  "Sharply raises"),\n#else\n  "Raises"),\n#endif\n.b = _("Next"),\n'
        '.c = _(\n#if NEW\n  "One"), .d = _("Two"),\n#else\n  "Three"),\n#endif\n};\n', encoding="utf-8")
    cat = decomp.extract(tmp_path)
    assert [e["source"] for e in cat["entries"]][:3] == ["Sharply raises", "Raises", "Next"]
    assert [s["line"] for s in cat["skipped"]] == [9]  # two texts in one branch: reported, not guessed
    cat["entries"][1]["target"] = "Erhöht"
    assert decomp.apply(tmp_path, cat)["ok"]
    assert '#else\n  "Erhöht"),\n#endif' in path.read_text(encoding="utf-8")


def test_branch_piece_drifts_when_the_source_changed(tmp_path):
    path = tmp_path / "dex.h"
    path.write_text(BRANCHES, encoding="utf-8")
    cat = decomp.extract(tmp_path)
    by_id(cat)["dex.h:gDex:piece2"]["target"] = "Neu"
    path.write_text(BRANCHES.replace("Its leaf", "One leaf"), encoding="utf-8")
    before = path.read_bytes()
    assert decomp.apply(tmp_path, cat)["drift"] == ["dex.h:gDex:piece2"]
    assert path.read_bytes() == before


def test_asm_text_ends_at_its_terminator(tmp_path):
    path = tmp_path / "two.inc"
    path.write_text('LabelA::\n\t.string "One "\n\t.string "dollar\\\\$"\n\t.string "Second$"\n', encoding="utf-8")
    assert [e["source"] for e in decomp.extract(tmp_path)["entries"]] == ["One dollar\\\\", "Second"]
    path.write_text('LabelA::\n\t.string "First$"\n\t.string "Second$"\n', encoding="utf-8")
    cat = decomp.extract(tmp_path)
    assert [e["source"] for e in cat["entries"]] == ["First", "Second"]
    cat["entries"][0]["target"] = "Erster\\nText"
    cat["entries"][1]["target"] = "Zweiter"
    assert decomp.apply(tmp_path, cat)["ok"]
    assert path.read_text(encoding="utf-8") == (
        'LabelA::\n\t.string "Erster\\n"\n\t.string "Text$"\n\t.string "Zweiter$"\n')


@pytest.mark.parametrize("target, written", [
    (r'a"b', r'a\"b'), (r'a\"b', r'a\"b'), (r'a\\"b', r'a\\\"b'), (r'a\\\"b', r'a\\\"b'), ('"', r'\"')])
def test_quotes_are_escaped_after_any_number_of_backslashes(tmp_path, target, written):
    path = tmp_path / "esc.c"
    path.write_text('const u8 s[] = _("Hello");\n', encoding="utf-8")
    cat = decomp.extract(tmp_path)
    cat["entries"][0]["target"] = target
    decomp.apply(tmp_path, cat)
    assert path.read_text(encoding="utf-8") == f'const u8 s[] = _("{written}");\n'
    assert decomp.extract(tmp_path)["entries"][0]["source"] == written


def test_single_backslash_at_the_end_is_refused(tree):
    cat = decomp.extract(tree)
    by_id(cat)["src/menu.c:sText_Yes"]["target"] = "JA\\"
    with pytest.raises(ValueError):
        decomp.apply(tree, cat)


def test_test_folder_and_excludes(tree, tmp_path_factory, capsys):
    (tree / "test").mkdir()
    (tree / "test" / "battle.c").write_text('const u8 a[] = _("Fixture");\n', encoding="utf-8")
    (tree / "src" / "test").mkdir()
    (tree / "src" / "test" / "real.c").write_text('const u8 a[] = _("Real");\n', encoding="utf-8")

    def sources(**options):
        return {e["source"] for e in decomp.extract(tree, **options)["entries"]}

    assert "Fixture" not in sources() and "Real" in sources()
    assert "Fixture" in sources(include_tests=True)
    assert "Real" not in sources(exclude=["src/test"])
    with pytest.raises(ValueError):
        decomp.extract(tree, exclude=["../other"])
    (tree / "src" / "mix.c").write_text('const u8 m[] = _("for " TURNS " turns");\n', encoding="utf-8")
    out = tmp_path_factory.mktemp("out") / "catalog.json"
    assert main(["decomp", "extract", str(tree), "--out", str(out), "--exclude", "src/test"]) == 0
    assert "src/mix.c:1" in capsys.readouterr().err


PORY = """raw `
MapDemo_Text_Sign: @ 8123456
\t.string "A sign.\\n"
\t.string "Read me.$"
`

script MapDemo_EventScript_Leader {
\tmsgbox(format("Come back tomorrow, {PLAYER}."), MSGBOX_NPC)
\tmsgbox("Plain text")
}
"""


def _pory_tree(root):
    folder = root / "data" / "maps" / "Demo"
    folder.mkdir(parents=True)
    (folder / "scripts.pory").write_text(PORY, encoding="utf-8", newline="\n")
    (folder / "scripts.inc").write_text('MapDemo_Text_Sign:\n\t.string "generated$"\n', encoding="utf-8")
    return folder


def test_poryscript_is_read_and_its_generated_inc_is_not(tmp_path):
    _pory_tree(tmp_path)
    catalog = decomp.extract(tmp_path)
    assert [(e["id"], e["source"]) for e in catalog["entries"]] == [
        ("data/maps/Demo/scripts.pory:MapDemo_Text_Sign", "A sign.\\nRead me."),
        ("data/maps/Demo/scripts.pory:L8", "Come back tomorrow, {PLAYER}."),
    ]
    assert [(s["line"], s["reason"]) for s in catalog["skipped"]] == [(9, "Poryscript text outside a plain format() call")]


def test_poryscript_targets_are_written_back(tmp_path):
    folder = _pory_tree(tmp_path)
    catalog = decomp.extract(tmp_path)
    catalog["entries"][0]["target"] = "Ein Schild.\\nLies mich."
    catalog["entries"][1]["target"] = "Komm morgen wieder, {PLAYER}."
    report = decomp.apply(tmp_path, catalog)
    assert report["ok"] and len(report["written"]) == 2
    assert (folder / "scripts.pory").read_text(encoding="utf-8") == (
        PORY.replace("A sign.", "Ein Schild.").replace("Read me.", "Lies mich.").replace("Come back tomorrow", "Komm morgen wieder"))
    assert "generated" in (folder / "scripts.inc").read_text(encoding="utf-8")
