"""Tests for the graphics completion verdict (synthetic reports, no game data)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from glyphwerk.gfx.completion import (
    SCHEMA_VERSION,
    build,
    main,
    markdown,
    verdict,
)

SHA = "0" * 32 + "1" * 32


def _inventory(**over: object) -> dict:
    data = {
        "schema_version": SCHEMA_VERSION,
        "referenced_lz77_assets": 1000,
        "pointer_sites": 1400,
        "compressed_bytes": 4000,
        "unpacked_bytes": 9000,
        "rom_sha256": SHA,
        "rom_size": 33554432,
    }
    data.update(over)
    return data


def _coverage(**over: object) -> dict:
    data = {
        "schema_version": SCHEMA_VERSION,
        "earlier_ocr_window": {"min_bytes": 256, "max_bytes": 32768},
        "covered_by_earlier_run": 800,
        "outside_earlier_run": 200,
        "outside_rendered_by_second_pass": 200,
        "outside_with_word_sized_area": 40,
        "outside_readable_as_words": 0,
        "obj_frame_class": {
            "tables": 11,
            "frames_readable_as_words": 0,
            "skipped_species_frames": 3612,
            "screened_frames": 37,
            "frames_label_like": 9,
        },
        "rom_sha256": SHA,
    }
    data.update(over)
    return data


def _objects(**over: object) -> dict:
    data = {
        "schema_version": SCHEMA_VERSION,
        "tables": 11,
        "frames": 3649,
        "bytes": 7487392,
        "tiles_4bpp": 233981,
        "rom_sha256": SHA,
    }
    data.update(over)
    return data


def _gate(**over: object) -> dict:
    data = {
        "schema_version": SCHEMA_VERSION,
        "base": "base.gba",
        "other": "patched.gba",
        "sites": 12397,
        "counts": {
            "identical": 12388,
            "moved": 0,
            "repainted": 5,
            "rewritten": 4,
            "dropped": 0,
            "added": 0,
        },
        "payload_changed_streams": 9,
        "unexpected_changes": [],
    }
    data.update(over)
    return data


def _status(*assets: dict) -> dict:
    return {
        "assets": list(assets)
        or [
            {"offset": "0x0E991F8", "status": "done", "verified": True, "note": "a | b"},
            {"offset": "0x0EA467C", "status": "done", "verified": True, "note": "link"},
            {"offset": "0x0EAE548", "status": "done", "verified": False, "note": "strip"},
            {"offset": "0x0EA0000", "status": "skip", "note": "layout only"},
        ]
    }


def _build(**over: object) -> dict:
    parts = {
        "inventory": _inventory(),
        "coverage": _coverage(),
        "objects": _objects(),
        "gate": _gate(),
        "status": _status(),
    }
    parts.update(over)
    return build(**parts)


def test_a_report_without_a_version_is_read_as_version_one() -> None:
    # The production reports predate the field; refusing them would refuse the
    # tool's own inputs, while treating an explicit other version as v1 would
    # hide a real schema change.
    inventory = _inventory()
    del inventory["schema_version"]
    data = _build(inventory=inventory)
    assert data["report_versions"]["inventory"] == "unversioned (read as 1)"
    assert data["report_versions"]["objects"] == SCHEMA_VERSION


def test_reads_the_counts_from_the_reports() -> None:
    data = _build()
    assert data["rom_sha256"] == SHA
    assert data["lz77"]["referenced_assets"] == 1000
    assert data["lz77"]["ocr_window_bytes"] == [256, 32768]
    assert data["obj_frames"]["frames"] == 3649
    assert data["asset_gate"]["identical"] == 12388
    assert data["asset_gate"]["moved"] == 0
    assert data["asset_gate"]["sites"] == 12397


def test_one_offline_sheet_blocks_the_complete_flag() -> None:
    data = _build()
    assert data["text_sheets"]["translated"] == 3
    assert data["text_sheets"]["verified_on_screen"] == 2
    assert data["text_sheets"]["offline_only_offsets"] == ["0x0EAE548"]
    assert data["graphics_complete"] is False
    assert data["all_sheets_live_verified"] is False
    assert data["readable_text_open"] == 0


def test_every_sheet_on_screen_makes_it_complete() -> None:
    status = _status(
        {"offset": "0x0E991F8", "status": "done", "verified": True},
        {"offset": "0x0EAE548", "status": "done", "verified": True},
    )
    data = _build(status=status)
    assert data["graphics_complete"] is True
    assert verdict(data) == []


def test_a_readable_word_left_blocks_it() -> None:
    data = _build(coverage=_coverage(outside_readable_as_words=2))
    assert data["readable_text_open"] == 2
    assert data["graphics_complete"] is False
    assert any("readable word" in reason for reason in verdict(data))


def test_readable_obj_frames_count_into_the_open_total() -> None:
    coverage = _coverage(obj_frame_class={"frames_readable_as_words": 3})
    data = _build(coverage=coverage)
    assert data["readable_text_open"] == 3
    assert data["obj_frames"]["readable_as_words"] == 3


def test_a_dropped_site_blocks_the_carry_over() -> None:
    gate = _gate(
        counts={"identical": 1, "moved": 0, "repainted": 0, "rewritten": 0, "dropped": 1, "added": 0}
    )
    data = _build(gate=gate)
    assert data["asset_set_carries_over"] is False
    assert data["graphics_complete"] is False
    assert any("dropped" in reason for reason in verdict(data))


def test_an_unexpected_change_is_named_as_an_open_point() -> None:
    data = _build(gate=_gate(unexpected_changes=["0x0E991F8"]))
    assert data["graphics_complete"] is False
    assert any("unexpected" in reason for reason in verdict(data))


def test_a_sheet_without_a_verified_flag_is_not_screen_checked() -> None:
    status = _status({"offset": "0x0E991F8", "status": "done"})
    data = _build(status=status)
    assert data["text_sheets"]["verified_on_screen"] == 0
    assert data["text_sheets"]["offline_only_offsets"] == ["0x0E991F8"]


def test_markdown_names_the_open_points_and_the_offline_sheet() -> None:
    text = markdown(_build())
    assert "# Graphic end state" in text
    assert "proven offline only: 1 (0x0EAE548)" in text
    assert "## Sheets proven offline only" in text
    assert "`0x0EAE548`: strip" in text
    assert "**1 open point(s):**" in text


def test_markdown_says_complete_when_it_is() -> None:
    status = _status({"offset": "0x0E991F8", "status": "done", "verified": True})
    text = markdown(_build(status=status))
    assert "**Complete" in text
    assert "## Sheets proven offline only" not in text


def test_the_status_manifest_is_read_at_version_two_and_one() -> None:
    # It is typed by hand and its ``assets`` shape did not change between the
    # two versions; both are read, anything else is refused.
    assert _build(status={"schema_version": 1, "assets": []})["text_sheets"]["candidates"] == 0
    assert _build(status={"schema_version": 2, "assets": []})["text_sheets"]["candidates"] == 0


@pytest.mark.parametrize("name", ["inventory", "coverage", "objects", "gate", "status"])
def test_a_report_from_another_schema_is_refused(name: str) -> None:
    parts = {
        "inventory": _inventory(),
        "coverage": _coverage(),
        "objects": _objects(),
        "gate": _gate(),
        "status": _status(),
    }
    parts[name]["schema_version"] = 99
    with pytest.raises(ValueError, match=f"{name} report has schema_version"):
        build(**parts)


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("inventory", "pointer_sites"),
        ("coverage", "outside_readable_as_words"),
        ("objects", "tiles_4bpp"),
        ("gate", "sites"),
        ("status", "assets"),
    ],
)
def test_a_missing_key_is_named(name: str, key: str) -> None:
    parts = {
        "inventory": _inventory(),
        "coverage": _coverage(),
        "objects": _objects(),
        "gate": _gate(),
        "status": _status(),
    }
    # A report that dropped the key must not read as "zero": it is refused.
    del parts[name][key]
    with pytest.raises(ValueError, match=key):
        build(**parts)


def _write(tmp: Path, name: str, payload: dict) -> Path:
    path = tmp / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _args(tmp: Path, **payloads: dict) -> SimpleNamespace:
    paths = {name: _write(tmp, f"{name}.json", payload) for name, payload in payloads.items()}
    return SimpleNamespace(
        inventory=paths["inventory"],
        coverage=paths["coverage"],
        objects=paths["objects"],
        gate=paths["gate"],
        status=paths["status"],
        out=tmp / "completion.json",
        report=None,
        strict=False,
    )


def test_main_writes_the_record_and_the_report(tmp_path: Path) -> None:
    args = _args(
        tmp_path,
        inventory=_inventory(),
        coverage=_coverage(),
        objects=_objects(),
        gate=_gate(),
        status=_status(),
    )
    args.report = tmp_path / "completion.md"
    assert main(args) == 0
    data = json.loads(args.out.read_text(encoding="utf-8"))
    assert data["schema_version"] == SCHEMA_VERSION
    assert data["graphics_complete"] is False
    assert data["asset_set_carries_over"] is True
    assert args.report.read_text(encoding="utf-8").startswith("# Graphic end state")


def test_main_strict_exits_one_when_not_complete(tmp_path: Path) -> None:
    args = _args(
        tmp_path,
        inventory=_inventory(),
        coverage=_coverage(outside_readable_as_words=4),
        objects=_objects(),
        gate=_gate(),
        status=_status(),
    )
    args.strict = True
    assert main(args) == 1


def test_main_strict_exits_zero_when_complete(tmp_path: Path) -> None:
    args = _args(
        tmp_path,
        inventory=_inventory(),
        coverage=_coverage(),
        objects=_objects(),
        gate=_gate(),
        status=_status({"offset": "0x0E991F8", "status": "done", "verified": True}),
    )
    args.strict = True
    assert main(args) == 0


def test_reports_on_the_gated_pair_raise_no_provenance_point() -> None:
    # The OCR audit may render the shipped build, so both digests of the gate
    # are legal bases; only a third one is a question nobody can answer.
    other = "2" * 64
    data = _build(gate=_gate(base_sha256=SHA, other_sha256=other),
                  coverage=_coverage(rom_sha256=other))
    assert data["provenance"]["gate_names_the_pair"] is True
    assert data["provenance"]["not_measured_on_the_gated_pair"] == []


def test_a_report_from_a_third_build_is_named_and_blocks_completeness() -> None:
    other = "2" * 64
    status = _status({"offset": "0x0E991F8", "status": "done", "verified": True})
    data = _build(gate=_gate(base_sha256=SHA, other_sha256=other),
                  coverage=_coverage(rom_sha256="3" * 64), status=status)
    assert [item["report"] for item in data["provenance"]["not_measured_on_the_gated_pair"]] == [
        "coverage"
    ]
    assert data["graphics_complete"] is False
    reasons = verdict(data)
    assert any("coverage" in reason and "did not compare" in reason for reason in reasons)
    assert "Not every report was measured on the gated pair" in markdown(data)


def test_a_gate_without_digests_makes_no_provenance_claim() -> None:
    # Older gate reports name the files only. Saying "nothing proven" there
    # would turn a missing field into a finding.
    data = _build()
    assert data["provenance"]["gate_names_the_pair"] is False
    assert data["provenance"]["not_measured_on_the_gated_pair"] == []
    assert "names no digests" in markdown(data)


def test_the_markdown_says_when_the_ocr_pass_ran_on_the_shipped_build() -> None:
    other = "2" * 64
    data = _build(gate=_gate(base_sha256=SHA, other_sha256=other),
                  coverage=_coverage(rom_sha256=other))
    text = markdown(data)
    assert "ran on the shipped build" in text
    assert "carry over" not in text


def test_the_markdown_says_when_the_counts_only_carry_over() -> None:
    other = "2" * 64
    data = _build(gate=_gate(base_sha256=SHA, other_sha256=other))
    text = markdown(data)
    assert "no stream was dropped or added" in text


def test_a_changed_set_without_carry_over_is_named_as_such() -> None:
    data = _build(gate=_gate(counts={"identical": 12380, "moved": 0, "repainted": 5,
                                     "rewritten": 4, "dropped": 1, "added": 0}))
    assert "describe a build" in markdown(data)
