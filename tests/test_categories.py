import json

import pytest

from glyphwerk import categories
from glyphwerk.cli import main

SMALL = {
    "schema_version": 1, "name": "small",
    "games": {"a": "Engine A", "b": "Engine B"},
    "groups": {"names": "Names", "dialogue": "Dialogue"},
    "categories": [
        {"id": "species_names", "group": "names", "games": ["a", "b"], "aliases": ["pokemon_names"]},
        {"id": "move_names", "group": "names", "games": ["a", "b"]},
        {"id": "field_dialogue", "group": "dialogue", "games": ["a", "b"]},
        {"id": "quest_log", "group": "dialogue", "games": ["a"]},
    ],
}


def entry(key, category, target="x", **extra):
    return {"id": key, "source": "Text", "target": target, "category": category, **extra}


def catalog(*entries):
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": list(entries)}


def test_bundled_gen3_list_is_valid_and_has_the_main_kinds():
    data = categories.load_categories()
    ids = [item["id"] for item in data["categories"]]
    assert len(ids) == len(set(ids)) >= 50
    for key in ("species_names", "move_names", "pokedex_entries", "battle_messages", "field_dialogue",
                "easy_chat_words", "graphics_text"):
        assert key in ids
    # every category the glossary prefill writes must be in the list
    for kind in ("species", "move", "item", "ability", "type", "nature"):
        assert f"{kind}_names" in ids


def test_status_missing_incomplete_complete_and_alias():
    cat = catalog(entry("s1", "pokemon_names"), entry("s2", "species_names"),
                  entry("m1", "move_names"), entry("m2", "move_names", target=""),
                  entry("d1", "field_dialogue", review="ai"))
    report = categories.coverage_by_category(cat, SMALL)
    rows = {row["id"]: row for row in report["categories"]}
    assert rows["species_names"]["status"] == "complete" and rows["species_names"]["entries"] == 2
    assert rows["move_names"]["status"] == "incomplete" and rows["move_names"]["percent"] == 50.0
    assert rows["field_dialogue"]["status"] == "complete" and rows["field_dialogue"]["ai_drafts"] == 1
    assert rows["quest_log"]["status"] == "missing"
    assert report["summary"] == {"categories": 4, "missing": 1, "incomplete": 1, "complete": 2,
                                 "uncategorized_entries": 0, "unlisted_entries": 0}


def test_expected_counts_make_a_short_table_incomplete():
    cat = catalog(entry("s1", "species_names"), entry("m1", "move_names"))
    report = categories.coverage_by_category(cat, SMALL, expected={"pokemon_names": 3, "move_names": 1})
    rows = {row["id"]: row for row in report["categories"]}
    assert rows["species_names"]["status"] == "incomplete"
    assert rows["species_names"]["expected"] == 3 and rows["species_names"]["percent"] == 33.33
    assert rows["move_names"]["status"] == "complete"


def test_expected_from_a_reference_catalog_and_from_counts():
    reference = catalog(entry("a", "species_names"), entry("b", "species_names"), entry("c", "move_names"),
                        {"id": "d", "source": "x"})
    assert categories.expected_counts(reference) == {"species_names": 2, "move_names": 1}
    assert categories.expected_counts({"counts": {"move_names": 4}}) == {"move_names": 4}
    with pytest.raises(ValueError, match="non-negative"):
        categories.expected_counts({"move_names": -1})


def test_counts_object_may_use_the_words_entries_and_counts():
    assert categories.expected_counts({"entries": 2, "move_names": 1}) == {"entries": 2, "move_names": 1}
    assert categories.expected_counts({"counts": 3}) == {"counts": 3}


def test_alias_and_category_counts_add_up():
    reference = catalog(entry("a", "pokemon_names"), entry("b", "species_names"))
    cat = catalog(entry("s1", "species_names"))
    report = categories.coverage_by_category(cat, SMALL, expected=categories.expected_counts(reference))
    species = next(row for row in report["categories"] if row["id"] == "species_names")
    assert species["expected"] == 2 and species["status"] == "incomplete"


def test_markdown_escapes_custom_ids():
    custom = json.loads(json.dumps(SMALL))
    custom["categories"][2]["id"] = "menu|help"
    report = categories.coverage_by_category(catalog(entry("x", "a|b")), custom)
    text = categories.render_markdown(report)
    assert "| menu\\|help | dialogue | missing |" in text
    assert "| a\\|b | (not in list) | unlisted | 1 |" in text


def test_game_filter_unlisted_and_uncategorized():
    cat = catalog(entry("s1", "species_names"), entry("r1", "rom_text"), {"id": "n1", "source": "x"})
    report = categories.coverage_by_category(cat, SMALL, game="b", expected={"unknown_kind": 2})
    assert [row["id"] for row in report["categories"]] == ["species_names", "move_names", "field_dialogue"]
    assert report["unlisted"] == [{"category": "rom_text", "entries": 1}]
    assert report["summary"]["uncategorized_entries"] == 1
    assert report["expected_without_category"] == ["unknown_kind"]
    with pytest.raises(ValueError, match="Unknown game"):
        categories.coverage_by_category(cat, SMALL, game="z")


def test_invalid_category_lists_are_rejected():
    bad = json.loads(json.dumps(SMALL))
    bad["categories"][1]["aliases"] = ["pokemon_names"]
    with pytest.raises(ValueError, match="Duplicate"):
        categories.validate_categories(bad)
    bad = json.loads(json.dumps(SMALL))
    bad["categories"][0]["group"] = "menus"
    with pytest.raises(ValueError, match="unknown group"):
        categories.validate_categories(bad)
    bad = json.loads(json.dumps(SMALL))
    bad["categories"][0]["games"] = ["c"]
    with pytest.raises(ValueError, match="games"):
        categories.validate_categories(bad)


def test_cli_coverage_by_category_json_markdown_and_strict(tmp_path, capsys):
    cat_path, list_path, exp_path = tmp_path / "cat.json", tmp_path / "list.json", tmp_path / "exp.json"
    cat_path.write_text(json.dumps(catalog(entry("s1", "species_names"))), encoding="utf-8")
    list_path.write_text(json.dumps(SMALL), encoding="utf-8")
    exp_path.write_text(json.dumps({"species_names": 1}), encoding="utf-8")
    base = ["l10n", "coverage", "--catalog", str(cat_path)]

    assert main(base) == 0
    assert json.loads(capsys.readouterr().out)["coverage"] == {"total": 1, "translated": 1, "percent": 100.0}

    assert main(base + ["--by-category", "--categories", str(list_path), "--expected", str(exp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["summary"]["missing"] == 3

    assert main(base + ["--by-category", "--categories", str(list_path), "--format", "markdown"]) == 0
    text = capsys.readouterr().out
    assert "| species_names | names | complete | 1 |" in text and "| quest_log | dialogue | missing | 0 |" in text

    assert main(base + ["--by-category", "--categories", str(list_path), "--strict"]) == 1
    capsys.readouterr()
    assert main(base + ["--by-category", "--game", "nope"]) == 2


def test_cli_coverage_with_bundled_list(capsys):
    assert main(["l10n", "coverage", "--catalog", "examples/l10n/catalog.json", "--by-category",
                 "--game", "frlg"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["categories_name"] == "gen3"
    ids = {row["id"] for row in out["categories"]}
    assert "quest_log" in ids and "decoration_names" not in ids and "form_names" not in ids
    assert out["summary"]["categories"] == len(out["categories"])
