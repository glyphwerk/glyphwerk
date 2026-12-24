"""Synthetic tests for glyphwerk.l10n_build (no game data, no copyrighted bytes)."""
from __future__ import annotations

import argparse
import json
import struct

import pytest

from glyphwerk.cli import _file_range
from glyphwerk.codec.pcs import encode
from glyphwerk.demo_data import ROM_BASE, build_synthetic_rom
from glyphwerk.l10n_build import build_rom


def catalog(*entries: dict) -> dict:
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": list(entries)}


def manifest(*entries: dict, rom_sha256: str | None = None) -> dict:
    data = {"schema_version": 1, "entries": list(entries)}
    if rom_sha256 is not None:
        data["rom_sha256"] = rom_sha256
    return data


def item(entry_id: str, source: str, target: str, offset: int, sites: list[int]) -> tuple[dict, dict]:
    return (
        {"id": entry_id, "source": source, "target": target},
        {
            "id": entry_id,
            "offset": offset,
            "sites": [{"offset": site, "kind": "aligned", "aligned": site % 4 == 0} for site in sites],
        },
    )


def test_in_place_write_uses_source_footprint_not_manifest_budget(synthetic_rom):
    cat_entry, man_entry = item("demo.inplace", "Go back now", "Zurück", synthetic_rom.strcpy_str_offset, [0x210C])
    man_entry["inplace_budget"] = 200  # must be ignored: only the source footprint is writable

    result = build_rom(synthetic_rom.rom, catalog(cat_entry), manifest(man_entry))

    assert result.ok
    target, _ = encode("Zurück", terminate=True)
    source, _ = encode("Go back now", terminate=True)
    written = result.rom[synthetic_rom.strcpy_str_offset : synthetic_rom.strcpy_str_offset + len(source)]
    assert written == target + b"\xFF" * (len(source) - len(target))
    assert result.report["counts"]["inplace_entries"] == 1
    assert result.report["counts"]["inplace_copies"] == 1
    assert result.report["counts"]["relocated_entries"] == 0


def test_grown_entry_relocates_once_and_skips_unsafe_sites(synthetic_rom):
    rom = bytearray(synthetic_rom.rom)
    expected = ROM_BASE + synthetic_rom.dialog_str_offset
    struct.pack_into("<I", rom, 0x100, expected)  # header site
    struct.pack_into("<I", rom, synthetic_rom.table_literal_site, expected)  # table-base literal
    assert struct.unpack_from("<I", rom, 0x4017)[0] == expected  # inside the LZ77 block
    struct.pack_into("<I", rom, 0x5060, 0)  # stale/wrong pointer

    sites = [
        0x5040,  # aligned script pointer: safe
        synthetic_rom.dialog_xse_ptr,  # unaligned XSE operand: safe
        0x100,  # ROM header
        synthetic_rom.table_literal_site,  # table base
        0x4017,  # inside an LZ77 graphic
        0x5060,  # does not point at the string
    ]
    cat_entry, man_entry = item(
        "demo.grow",
        "Hello [#FD01]!",
        "Hallo [#FD01], willkommen!",
        synthetic_rom.dialog_str_offset,
        sites,
    )

    result = build_rom(rom, catalog(cat_entry), manifest(man_entry))

    assert result.ok
    relocation = result.report["relocations"]["demo.grow"]
    destination = int(relocation["destination"], 16)
    target, _ = encode("Hallo [#FD01], willkommen!", terminate=True)
    assert result.rom[destination : destination + len(target)] == target
    assert struct.unpack_from("<I", result.rom, 0x5040)[0] == ROM_BASE + destination
    assert struct.unpack_from("<I", result.rom, synthetic_rom.dialog_xse_ptr)[0] == ROM_BASE + destination
    assert struct.unpack_from("<I", result.rom, 0x100)[0] == expected
    assert struct.unpack_from("<I", result.rom, synthetic_rom.table_literal_site)[0] == expected
    assert struct.unpack_from("<I", result.rom, 0x4017)[0] == expected
    assert struct.unpack_from("<I", result.rom, 0x5060)[0] == 0
    assert relocation["sites_updated"] == 2
    # Header, table base and the LZ77-embedded word are associated with the
    # copy but unsafe; 0x5060 is not a copy at all, so it never enters the map.
    assert relocation["sites_skipped"] == 3
    assert result.report["counts"]["relocated_sites_skipped"] == 3
    assert f"0x{synthetic_rom.table_literal_site:X}" in result.report["table_base_sites"]


def test_kept_range_never_receives_relocated_text(synthetic_rom):
    cat_entry, man_entry = item(
        "demo.grow", "Hello [#FD01]!", "Hallo [#FD01], willkommen!", synthetic_rom.dialog_str_offset, [0x5040]
    )
    args = (synthetic_rom.rom, catalog(cat_entry), manifest(man_entry))
    first = int(build_rom(*args).report["relocations"]["demo.grow"]["destination"], 16)
    end = first
    while end < len(synthetic_rom.rom) and synthetic_rom.rom[end] == 0xFF:
        end += 1

    kept = build_rom(*args, keep_ranges=[(first, end)])

    assert kept.rom[first:end] == synthetic_rom.rom[first:end]
    moved = kept.report["relocations"].get("demo.grow")
    assert moved is None or not first <= int(moved["destination"], 16) < end
    everything = build_rom(*args, keep_ranges=[(0, len(synthetic_rom.rom))])
    assert not everything.ok and everything.report["no_space_entries"]


def test_keep_argument_is_a_hex_range():
    assert _file_range("0-800000") == (0, 0x800000)
    for bad in ("800000", "10-10", "x-1"):
        with pytest.raises(argparse.ArgumentTypeError):
            _file_range(bad)


def test_grown_entry_without_mutable_site_is_reported_and_not_written(synthetic_rom):
    rom = bytearray(synthetic_rom.rom)
    struct.pack_into("<I", rom, 0x100, ROM_BASE + synthetic_rom.dialog_str_offset)
    cat_entry, man_entry = item(
        "demo.no_safe_site",
        "Hello [#FD01]!",
        "Hallo [#FD01], willkommen!",
        synthetic_rom.dialog_str_offset,
        [0x100],
    )

    result = build_rom(rom, catalog(cat_entry), manifest(man_entry))

    assert not result.ok
    assert result.report["skipped_entries"] == ["demo.no_safe_site"]
    assert any("no mutable pointer site" in problem for problem in result.problems)
    assert result.rom == bytes(rom)


def test_build_is_deterministic_and_does_not_mutate_input(synthetic_rom):
    first_entry, first_manifest = item(
        "demo.inplace", "Go back now", "Zurück", synthetic_rom.strcpy_str_offset, [0x210C]
    )
    second_entry, second_manifest = item(
        "demo.grow",
        "Hello [#FD01]!",
        "Hallo [#FD01], willkommen!",
        synthetic_rom.dialog_str_offset,
        [0x5040, synthetic_rom.dialog_xse_ptr],
    )
    cat = catalog(first_entry, second_entry)
    man = manifest(first_manifest, second_manifest)
    original = bytes(synthetic_rom.rom)

    one = build_rom(original, cat, man)
    two = build_rom(original, cat, man)

    assert one.ok and two.ok
    assert one.rom == two.rom
    assert one.report["output_sha256"] == two.report["output_sha256"]
    assert original == bytes(synthetic_rom.rom)


def test_manifest_hash_mismatch_is_a_problem_but_does_not_corrupt_build(synthetic_rom):
    cat_entry, man_entry = item("demo.inplace", "Go back now", "Zurück", synthetic_rom.strcpy_str_offset, [0x210C])
    result = build_rom(
        synthetic_rom.rom,
        catalog(cat_entry),
        manifest(man_entry, rom_sha256="0" * 64),
    )

    assert not result.ok
    assert any("rom_sha256" in problem for problem in result.problems)
    assert result.report["counts"]["inplace_entries"] == 1


def test_cli_build_writes_rom_and_report(tmp_path, capsys):
    from glyphwerk.cli import main

    synthetic = build_synthetic_rom()
    rom_path = tmp_path / "synthetic.gba"
    rom_path.write_bytes(synthetic.rom)
    cat_entry, man_entry = item("demo.inplace", "Go back now", "Zurück", synthetic.strcpy_str_offset, [0x210C])
    catalog_path = tmp_path / "catalog.json"
    manifest_path = tmp_path / "manifest.json"
    out_path = tmp_path / "out.gba"
    report_path = tmp_path / "report.json"
    catalog_path.write_text(json.dumps(catalog(cat_entry)), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest(man_entry)), encoding="utf-8")

    rc = main([
        "l10n", "build",
        "--catalog", str(catalog_path),
        "--rom", str(rom_path),
        "--manifest", str(manifest_path),
        "--out", str(out_path),
        "--report", str(report_path),
    ])

    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["problems"] == 0
    assert out_path.exists()
    assert report_path.exists()
    assert json.loads(report_path.read_text(encoding="utf-8"))["counts"]["inplace_entries"] == 1
    assert out_path.read_bytes()[synthetic.strcpy_str_offset : synthetic.strcpy_str_offset + 7] == encode(
        "Zurück", terminate=True
    )[0]
