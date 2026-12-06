"""Name and leftover checks (synthetic sentences, official names from the public term lists only)."""
import json

import pytest

from glyphwerk.cli import main
from glyphwerk.l10n import quote_problem
from glyphwerk.codec.pcs import encode
from glyphwerk.names import NameRules, check_names, plain

TERMS = [
    {"source": "Glare", "target": "Schlangenblick", "kind": "move"},
    {"source": "Rest", "target": "Erholung", "kind": "move"},
    {"source": "Spotlight", "target": "Rampenlicht", "kind": "move"},
    {"source": "Follow Me", "target": "Spotlight", "kind": "move"},
    {"source": "Pikachu", "target": "Pikachu", "kind": "species"},
    {"source": "Poison Barb", "target": "Giftstachel", "kind": "item"},
    {"source": "Silph Scope", "target": "Silph Scope", "kind": "item"},
    {"source": "Mega Bracelet", "target": "Mega-Armreif", "kind": "item"},
    {"source": "Pallet Town", "target": "Alabastia", "kind": "place"},
]
RULES = NameRules(keep_source_names=frozenset({"rest"}), inflections=("n", "s", "e", "es", "en"),
                  word_guard=frozenset({"eher"}), suggest={"autumn": "Herbst", "door": "Tür"},
                  keep_words=frozenset({"team", "item"}))


def catalog(*pairs):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"e{n}", "source": s, "target": t} for n, (s, t) in enumerate(pairs, 1)]}


def found(*pairs, rules=RULES):
    return sorted((f.id, f.code) for f in check_names(catalog(*pairs), TERMS, rules))


def test_source_name_left_in_the_target_is_an_error():
    findings = check_names(catalog(("Use Glare now.", "Setze Glare ein."),
                                   ("Back to Pallet Town.", "Zurück nach Pallet Town.")), TERMS, RULES)
    assert [(f.id, f.code, f.severity) for f in findings] == [("e1", "source-name", "error"),
                                                              ("e2", "source-name", "error")]
    assert "Schlangenblick" in findings[0].message


def test_identical_colliding_and_everyday_names_are_skipped():
    assert found(("Pikachu used Rest!", "Pikachu setzt Erholung ein. Der Rest ist egal."),
                 ("It uses Follow Me!", "Es setzt Spotlight ein!"),
                 ("A Silph Scope.", "Ein Silph Scope.")) == []


def test_near_miss_spelling_is_a_warning_with_inflection_and_guard():
    assert found(("Use Glare!", "Setze Schlangenbilck ein!")) == [("e1", "name-typo")]   # swapped letters
    assert found(("Use Glare!", "Setze Schlangenblik ein!")) == [("e1", "name-typo")]    # missing letter
    assert found(("Use Glare!", "Setze Schlangenbliick ein!")) == [("e1", "name-typo")]  # extra letter
    assert found(("Use Glare!", "Setze Schlangenbilk ein!")) == []                       # two edits
    assert found(("Two Poison Barbs.", "Zwei Giftstacheln."),            # inflection
                 ("Rather not.", "Eher nicht."),                         # real word, title case
                 ("A Silph Scope.", "Ein Silph-Scope.")) == []           # hyphen variant
    assert found(("Mega Bracelets!", "Mega-Armreife!")) == []            # plural via inflection list
    assert found(("Mega Bracelet!", "Mega-Armreit!")) == [("e1", "name-typo")]


def test_frequent_word_is_not_a_typo():
    rows = [("Glare.", "Schlangenbilck.")] * 4
    assert found(*rows) == []
    assert len(found(*rows[:3])) == 3


def test_source_words_need_a_curated_hint_and_skip_kept_words():
    findings = check_names(catalog(("Open the door in autumn.", "Öffne the door im Autumn.")), TERMS, RULES)
    assert [(f.code, f.message.split(" (")[0]) for f in findings] == [
        ("source-words", "Source-language words 'the door'"), ("source-words", "Source-language word 'Autumn'")]
    assert found(("Open the door.", "Öffne die door.")) == []  # a lone lower-case word needs a dictionary
    assert found(("The Team Item door.", "Das Team Item.")) == []
    assert found(("In Autumn we meet.", "Im Autumn treffen wir uns.")) == [("e1", "source-words")]
    assert found(("In Autumn we meet.", "Im Autumn treffen wir uns."), rules=NameRules()) == []


def test_same_as_source_is_classified_by_length():
    findings = check_names(catalog(("Smogon!", "Smogon!"), ("See you soon, trainer.", "See you soon, trainer."),
                                   ("Hi\\nthere", "Hi\\pthere")), TERMS, RULES)
    assert [(f.id, f.code) for f in findings] == [("e1", "same-as-source"), ("e2", "same-as-source"),
                                                  ("e3", "same-as-source")]
    assert "(word, 1 words)" in findings[0].message and "(sentence, 4 words)" in findings[1].message
    assert plain("A\\n[FD01]{PLAYER}B") == "A B"


def test_quote_balance():
    assert quote_problem(encode('Er sagt "Hallo" und "Tschüss".')[0]) is None
    assert quote_problem(encode("\\qoHallo\\qc")[0]) is None
    assert quote_problem(encode("Hallo\\qc")[0]) == "closing quote without an opening one"
    assert quote_problem(encode('Er sagt "Hallo')[0]) == "quote is not closed"


def test_rules_file_and_cli(tmp_path, capsys):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"schema_version": 1, "keep_source_names": ["rest"], "suggest": {"door": "Tür"}}))
    assert NameRules.load(rules).suggest == {"door": "Tür"}
    rules_bad = tmp_path / "bad.json"
    rules_bad.write_text(json.dumps({"schema_version": 1, "inflections": "n"}))
    with pytest.raises(ValueError, match="inflections"):
        NameRules.load(rules_bad)
    cat, glo = tmp_path / "cat.json", tmp_path / "glo.json"
    glo.write_text(json.dumps({"terms": TERMS}))
    cat.write_text(json.dumps(catalog(("Use Glare!", "Setze Schlangenbilck ein!"))))
    cmd = ["l10n", "names", "--catalog", str(cat), "--glossary", str(glo), "--name-rules", str(rules)]
    assert main(cmd) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["counts"] == {"name-typo": 1}
    assert main(cmd + ["--strict"]) == 1
    capsys.readouterr()
    cat.write_text(json.dumps(catalog(("Use Glare!", "Setze Glare ein!"))))
    assert main(cmd + ["--format", "github"]) == 1
    assert capsys.readouterr().out.startswith("::error ")
    with pytest.raises(SystemExit):
        main(["l10n", "names", "--catalog", str(cat)])


def test_bundled_example_rules_load():
    rules = NameRules.load("examples/l10n/name_rules_de.json")
    assert "rest" in rules.keep_source_names and rules.suggest["autumn"] == "Herbst"
