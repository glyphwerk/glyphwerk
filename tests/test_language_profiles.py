"""Tests for language profiles, coverage checks and one-byte remap planning."""
import json
from pathlib import Path

import pytest

from glyphwerk.cli import main
from glyphwerk.language import (
    LanguageProfile,
    check_catalog,
    check_text,
    free_text_slots,
    load_language_profile,
    plan_single_byte_remap,
)

PROFILES = Path(__file__).resolve().parents[1] / "profiles" / "languages"
SUPPORTED = ("en", "de", "fr", "it", "es")


def _load(tag: str) -> LanguageProfile:
    return load_language_profile(PROFILES / f"{tag}.json")


@pytest.mark.parametrize("path", sorted(PROFILES.glob("*.json")), ids=lambda path: path.name)
def test_every_shipped_language_profile_loads(path):
    profile = load_language_profile(path)
    assert profile.language_tag == path.stem
    assert profile.status in {"supported", "planning"}


@pytest.mark.parametrize("tag", SUPPORTED)
def test_supported_profiles_cover_their_first_probes(tag):
    profile = _load(tag)
    assert profile.usable and profile.character_table == "gen3_pcs_western"
    assert profile.first_probe
    for text in profile.first_probe:
        assert check_text(text, profile).ok, text


@pytest.mark.parametrize("tag", ["ru", "zh-Hans"])
def test_planning_profiles_are_not_usable(tag):
    profile = _load(tag)
    assert profile.status == "planning" and not profile.usable


@pytest.mark.parametrize("mutation, message", [
    ({"schema_version": 2}, "schema_version"),
    ({"language_tag": "not a tag!"}, "language_tag"),
    ({"status": "done"}, "status"),
    ({"unsupported_policy": "ignore"}, "unsupported_policy"),
    ({"unicode_normalization": "NFX"}, "unicode_normalization"),
    ({"status": "supported", "alphabet": "", "character_table": "gen3_pcs_western"}, "alphabet"),
    ({"status": "supported", "alphabet": "ABC", "character_table": None}, "character_table"),
    ({"status": "supported", "alphabet": "ABC", "character_table": "x", "encoding": {"bytes_per_glyph": 2}},
     "one-byte"),
    ({"status": "supported", "alphabet": "АБВ", "character_table": "gen3_pcs_western"}, "outside the codec"),
])
def test_invalid_profiles_are_rejected(mutation, message):
    base = json.loads((PROFILES / "en.json").read_text(encoding="utf-8"))
    base.update(mutation)
    with pytest.raises(ValueError, match=message):
        LanguageProfile.from_dict(base)


def test_missing_optional_normalization_is_allowed():
    data = json.loads((PROFILES / "en.json").read_text(encoding="utf-8"))
    del data["unicode_normalization"]
    assert LanguageProfile.from_dict(data).unicode_normalization is None


def test_check_text_reports_missing_letters_and_unencodable_characters():
    german = _load("de")
    assert check_text("Grüße", german).ok
    missing = check_text("Привет", german)
    assert not missing.ok and "П" in missing.missing
    english = _load("en")
    result = check_text("Grüße", english)
    assert not result.ok and set(result.missing) == {"ü", "ß"}


def test_source_notation_does_not_count_as_missing_letters():
    result = check_text("[#FD01] {PLAYER}\\nHallo!", _load("de"))
    assert result.ok, result


def test_decomposed_unicode_is_reported_as_not_normalized():
    result = check_text("Gru\u0308ße", _load("de"))
    assert not result.normalized and not result.ok


def test_check_catalog_checks_targets_and_skips_untranslated_entries():
    catalog = {
        "schema_version": 1,
        "entries": [
            {"id": "a", "source": "Hello", "target": "Hallo"},
            {"id": "b", "source": "Hello", "target": "Привет"},
            {"id": "c", "source": "Hello", "target": ""},
        ],
    }
    result = check_catalog(catalog, _load("de"))
    assert result["checked"] == 2
    assert not result["ok"]
    assert [finding["id"] for finding in result["findings"]] == ["b"]


def test_one_byte_plan_for_russian_fits_and_uses_unique_free_slots():
    plan = plan_single_byte_remap(_load("ru"))
    assert plan.applicable and plan.fits
    assert plan.needing_slot == 69  # 66 Cyrillic letters + em dash, guillemets
    assert plan.free_slots >= plan.needing_slot
    assert len(set(plan.mapping.values())) == len(plan.mapping)
    assert plan.mapping["А"] in free_text_slots()


def test_two_byte_plan_is_not_applicable():
    plan = plan_single_byte_remap(_load("zh-Hans"))
    assert not plan.applicable and plan.as_dict()["ok"] is True


def test_free_text_slots_skip_used_control_and_ligature_bytes():
    slots = free_text_slots()
    for byte in (0x00, 0xBB, 0x53, 0x54, 0xF7, 0xFA, 0xFD, 0xFF):
        assert byte not in slots


def test_plan_reports_unmapped_characters_when_the_alphabet_is_too_large():
    alphabet = "".join(chr(code) for code in range(0x0400, 0x0400 + 200))
    profile = LanguageProfile(language_tag="xx", status="planning", alphabet=alphabet)
    plan = plan_single_byte_remap(profile)
    assert not plan.fits
    assert plan.unmapped
    assert not plan.as_dict()["ok"]


def test_cli_language_list(capsys):
    rc = main(["language", "list", "--dir", str(PROFILES)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert {row["language_tag"] for row in data["profiles"]} == {"en", "de", "fr", "it", "es", "ru", "zh-Hans"}


def test_cli_language_check_ok_and_missing(capsys):
    rc = main(["language", "check", "--profile", str(PROFILES / "de.json"), "--text", "Grüße"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["checks"][0]["ok"] is True

    rc = main(["language", "check", "--profile", str(PROFILES / "de.json"), "--text", "Привет"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1 and data["ok"] is False


def test_cli_language_plan_writes_mapping(tmp_path, capsys):
    out = tmp_path / "ru-plan.json"
    rc = main(["language", "plan", "--profile", str(PROFILES / "ru.json"), "--out", str(out)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["fits"] is True
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["mapping"]["А"].startswith("0x")


def test_cli_language_plan_for_two_byte_profile_is_not_an_error(capsys):
    rc = main(["language", "plan", "--profile", str(PROFILES / "zh-Hans.json")])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["applicable"] is False
