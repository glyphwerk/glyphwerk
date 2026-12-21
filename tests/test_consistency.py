"""Tests for the warn-only spelling consistency gate (issue #234)."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from glyphwerk.cli import main
from glyphwerk.codec.pcs import encode
from glyphwerk.gates import (
    ConsistencyReport,
    check_consistency,
    check_rom_consistency,
)
from glyphwerk.language import LanguageProfile, load_language_profile

PROFILES = Path(__file__).resolve().parents[1] / "profiles" / "languages"
ROM_BASE = 0x08000000


def _load(tag: str) -> LanguageProfile:
    return load_language_profile(PROFILES / f"{tag}.json")


def _build_synthetic_rom(
    live_texts: list[tuple[int, str]],
    *,
    dead_texts: list[tuple[int, str]] = (),
    size: int = 0x10000,
) -> bytes:
    """Create a 64-KB synthetic ROM with 4-byte aligned pointers to live PCS strings."""
    rom = bytearray(b"\xFF" * size)
    for index, (offset, text) in enumerate(live_texts):
        encoded, bad = encode(text, terminate=True)
        assert not bad, f"Unencodable synthetic text: {text!r} ({bad})"
        rom[offset : offset + len(encoded)] = encoded
        struct.pack_into("<I", rom, 0x100 + index * 4, ROM_BASE + offset)
    for offset, text in dead_texts:
        encoded, bad = encode(text, terminate=True)
        assert not bad, f"Unencodable synthetic dead text: {text!r} ({bad})"
        rom[offset : offset + len(encoded)] = encoded
    return bytes(rom)


def test_detects_hyphen_space_and_joined_variants():
    report = check_consistency(
        [
            ("s1", "Use the X-Y device here."),
            ("s2", "Look at the X Y unit."),
            ("s3", "This XY model works."),
        ],
        _load("en"),
    )

    assert isinstance(report, ConsistencyReport)
    assert report.ok is True
    assert report.texts_scanned == 3
    assert len(report.findings) == 1

    finding = report.findings[0]
    assert finding.key == "xy"
    assert finding.total_count == 3
    by_form = {v.form: v for v in finding.variants}
    assert set(by_form) == {"x-y", "x y", "xy"}
    assert by_form["x-y"].kind == "hyphen"
    assert by_form["x y"].kind == "space"
    assert by_form["xy"].kind == "joined"
    assert by_form["x-y"].sources == ("s1",)
    assert by_form["x y"].sources == ("s2",)
    assert by_form["xy"].sources == ("s3",)
    assert "X-Y" in by_form["x-y"].examples[0]


def test_detects_pairwise_combinations_and_counts():
    report = check_consistency(
        [
            "Try a fire-ball.",
            "Another fire-ball and one more fire-ball.",
            "Watch out for the fireball!",
            "Use stone-wall twice: stone-wall.",
            "Behind the stone wall.",
            "See the star gate.",
            "Enter the stargate.",
        ],
        _load("en"),
    )

    by_key = {f.key: f for f in report.findings}
    assert set(by_key) == {"fireball", "stonewall", "stargate"}

    fb = {v.form: v for v in by_key["fireball"].variants}
    assert fb["fire-ball"].count == 3
    assert fb["fireball"].count == 1
    assert by_key["fireball"].total_count == 4

    sw = {v.form: v for v in by_key["stonewall"].variants}
    assert {v.kind for v in sw.values()} == {"hyphen", "space"}

    sg = {v.form: v for v in by_key["stargate"].variants}
    assert {v.kind for v in sg.values()} == {"space", "joined"}


def test_detects_three_part_compound_variants():
    report = check_consistency(
        [
            "Open the foo-bar-baz menu.",
            "Then check foo bar baz again.",
            "Or press foobarbaz now.",
        ],
        _load("en"),
    )

    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.key == "foobarbaz"
    assert {v.kind for v in finding.variants} == {"hyphen", "space", "joined"}


def test_similar_words_and_non_separator_differences_are_not_reported():
    report = check_consistency(
        [
            "The fireball and the firebolt are different.",
            "Compare stark with mark in the dark.",
            "A Waldweg is not a Feldweg.",
            "Moon-Stone here and moon-stone there.",
            "Left side: X, Y is separated by a comma.",
            "Super {PLAYER} Ball is split by a buffer.",
            "A single pause [#FD01] token keeps X [#FD01] Y apart.",
            "A dash - clause keeps alpha - beta apart.",
            "Single XY stays consistent everywhere.",
        ],
        _load("de"),
    )

    assert report.ok is True
    assert report.findings == ()


def test_letter_classes_come_from_language_profile():
    german_report = check_consistency(
        [
            "In der Groß-Stadt lebt jemand.",
            "Die Groß Stadt ist laut.",
            "Ab in die Großstadt!",
        ],
        _load("de"),
    )
    assert [f.key for f in german_report.findings] == ["grossstadt"]

    russian_report = check_consistency(
        [
            "Возьми синий-шар здесь.",
            "Синий шар светится.",
            "Это синийшар.",
        ],
        _load("ru"),
    )
    assert [f.key for f in russian_report.findings] == ["синийшар"]
    assert all(not f.likely_source for f in russian_report.findings)

    # Profile with no alphabet letters must fail clearly instead of using a fixed charset.
    with pytest.raises(ValueError, match="no alphabet letters"):
        check_consistency(["foo-bar", "foo bar"], _load("zh-Hans"))


def test_source_language_heuristic_uses_language_profiles():
    # Foreign script letters detected from target vs source profile alphabets.
    ru_report = check_consistency(
        ["Take the power-orb.", "A power orb drops here."],
        _load("ru"),
        source_profile=_load("en"),
    )
    assert len(ru_report.findings) == 1
    assert ru_report.findings[0].likely_source is True
    assert any(r.startswith("foreign_letters:") for r in ru_report.findings[0].source_reasons)

    # Common marker words come from the source profile's common_words field.
    source_with_markers = LanguageProfile(
        language_tag="en",
        status="supported",
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        common_words=("the", "with"),
    )
    de_with_markers = LanguageProfile(
        language_tag="de",
        status="supported",
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜabcdefghijklmnopqrstuvwxyzäöüß",
        common_words=("der", "die", "das"),
    )
    de_report = check_consistency(
        [
            "Check the-gate now.",
            "Open the gate soon.",
            "Teste das Tor-Haus.",
            "Im Torhaus warten.",
        ],
        de_with_markers,
        source_profile=source_with_markers,
    )
    by_key = {f.key: f for f in de_report.findings}
    assert by_key["thegate"].likely_source is True
    assert by_key["thegate"].source_reasons == ("source_words:the",)
    assert by_key["torhaus"].likely_source is False
    assert by_key["torhaus"].source_reasons == ()


    # Invalid common_words rejected cleanly by LanguageProfile.from_dict.
    base = json.loads((PROFILES / "en.json").read_text(encoding="utf-8"))
    base["common_words"] = ["the", ""]
    with pytest.raises(ValueError, match="common_words"):
        LanguageProfile.from_dict(base)

    # Valid common_words loaded normalized (lowercased, deduplicated).
    base["common_words"] = ["The", "the", "With"]
    loaded = LanguageProfile.from_dict(base)
    assert loaded.common_words == ("the", "with")


def test_rom_scan_collects_only_live_pointer_texts_and_handles_breaks():
    rom = _build_synthetic_rom(
        live_texts=[
            (0x400, "Take the X-Y key."),
            (0x440, "Use X\\nY now."),
            (0x480, "A [#FD01] XY tool."),
            (0x4C0, "Keep alpha {PLAYER} beta apart."),
        ],
        dead_texts=[
            (0x800, "Only dead-word here."),
            (0x840, "And deadword without pointer."),
            (0x880, "And alphabeta without pointer."),
        ],
    )

    report = check_rom_consistency(rom, _load("en"))
    assert report.ok is True
    assert report.texts_scanned == 4
    assert [f.key for f in report.findings] == ["xy"]

    finding = report.findings[0]
    assert {v.kind for v in finding.variants} == {"hyphen", "space", "joined"}
    all_sources = {src for v in finding.variants for src in v.sources}
    assert all_sources == {"0x400", "0x440", "0x480"}


def test_cli_consistency_is_warn_only_for_rom_and_catalog(tmp_path: Path, capsys):
    rom_path = tmp_path / "synthetic.gba"
    rom_path.write_bytes(
        _build_synthetic_rom(
            [
                (0x400, "Find the sun-stone."),
                (0x440, "Use the sun stone."),
            ]
        )
    )

    rc = main(
        [
            "consistency",
            "--rom",
            str(rom_path),
            "--language-profile",
            str(PROFILES / "en.json"),
        ]
    )
    out = capsys.readouterr().out
    data = json.loads(out)
    assert rc == 0
    assert data["gate"] == "consistency"
    assert data["warn_only"] is True
    assert data["ok"] is True
    assert data["finding_count"] == 1
    assert data["findings"][0]["key"] == "sunstone"

    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "language": "de",
                "entries": [
                    {"id": "e1", "source": "Sky tower", "target": "Himmels-Turm"},
                    {"id": "e2", "source": "Sky tower", "target": "Himmelsturm"},
                    {"id": "e3", "source": "Untranslated", "target": ""},
                ],
            }
        ),
        encoding="utf-8",
    )

    rc = main(
        [
            "consistency",
            "--catalog",
            str(catalog_path),
            "--language-profile",
            str(PROFILES / "de.json"),
            "--format",
            "text",
        ]
    )
    text_out = capsys.readouterr().out
    assert rc == 0
    assert "WARN himmelsturm:" in text_out
    assert "(warn-only) -> WARN" in text_out

    # Invalid invocation (both --rom and --catalog) exits cleanly with code 2.
    rc = main(
        [
            "consistency",
            "--rom",
            str(rom_path),
            "--catalog",
            str(catalog_path),
            "--language-profile",
            str(PROFILES / "en.json"),
        ]
    )
    assert rc == 2
