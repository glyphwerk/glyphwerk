"""Pool gates: full pool in ``l10n build`` (#87) and the pool-target gate. Synthetic data only."""
from __future__ import annotations

import json
import struct

from glyphwerk.codec.pcs import encode
from glyphwerk.demo_data import ROM_BASE, build_synthetic_rom
from glyphwerk.gates.pool_targets import changed_pointer_sites, check_pool_targets
from glyphwerk.l10n_build import build_rom


def catalog(*entries: dict) -> dict:
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": list(entries)}


def manifest(*entries: dict) -> dict:
    return {"schema_version": 1, "entries": list(entries)}


def item(entry_id: str, source: str, target: str, offset: int, sites: list[int]) -> tuple[dict, dict]:
    return (
        {"id": entry_id, "source": source, "target": target},
        {"id": entry_id, "offset": offset,
         "sites": [{"offset": site, "kind": "aligned", "aligned": site % 4 == 0} for site in sites]},
    )


# --- l10n build: a full pool is a reported problem, not a crash (#87) ---------------------------

def test_full_pool_is_reported_per_entry_and_the_build_goes_on(synthetic_rom):
    grow, grow_man = item("demo.grow", "Hello [#FD01]!", "Hallo [#FD01], willkommen und noch viel mehr Text!",
                          synthetic_rom.dialog_str_offset, [synthetic_rom.dialog_aligned_ptr])
    inplace, inplace_man = item("demo.inplace", "Go back now", "Zurück", synthetic_rom.strcpy_str_offset, [0x210C])

    result = build_rom(synthetic_rom.rom, catalog(grow, inplace), manifest(grow_man, inplace_man), min_run=1 << 30)

    target, _ = encode("Hallo [#FD01], willkommen und noch viel mehr Text!", terminate=True)
    assert not result.ok
    assert f"demo.grow: no free space for {len(target)} bytes" in result.problems
    assert result.report["no_space_entries"] == [{"entry": "demo.grow", "bytes": len(target)}]
    assert result.report["counts"]["no_space_entries"] == 1
    assert result.report["counts"]["inplace_entries"] == 1  # the other entry was still processed
    pointer = struct.unpack_from("<I", result.rom, synthetic_rom.dialog_aligned_ptr)[0]
    assert pointer == ROM_BASE + synthetic_rom.dialog_str_offset  # nothing half-relocated


def test_every_entry_without_space_is_listed_in_one_run(synthetic_rom):
    first, first_man = item("demo.a", "Hello [#FD01]!", "Hallo [#FD01], willkommen!",
                            synthetic_rom.dialog_str_offset, [synthetic_rom.dialog_aligned_ptr])
    second, second_man = item("demo.b", "Go back now", "Geh jetzt bitte wieder zurück",
                              synthetic_rom.strcpy_str_offset, [0x210C])

    result = build_rom(synthetic_rom.rom, catalog(first, second), manifest(first_man, second_man), min_run=1 << 30)

    assert [row["entry"] for row in result.report["no_space_entries"]] == ["demo.a", "demo.b"]


def test_cli_writes_the_report_but_no_rom_when_the_pool_is_full(tmp_path, monkeypatch):
    from glyphwerk import l10n_build
    from glyphwerk.cli import main

    layout = build_synthetic_rom()
    entry, man = item("demo.grow", "Hello [#FD01]!", "Hallo [#FD01], willkommen und noch viel mehr Text!",
                      layout.dialog_str_offset, [layout.dialog_aligned_ptr])
    paths = {name: tmp_path / name for name in ("in.gba", "cat.json", "man.json", "out.gba", "report.json")}
    paths["in.gba"].write_bytes(layout.rom)
    paths["cat.json"].write_text(json.dumps(catalog(entry)), encoding="utf-8")
    paths["man.json"].write_text(json.dumps(manifest(man)), encoding="utf-8")
    original = l10n_build.build_rom
    monkeypatch.setattr(l10n_build, "build_rom", lambda *a, **k: original(*a, **{**k, "min_run": 1 << 30}))

    rc = main(["l10n", "build", "--catalog", str(paths["cat.json"]), "--rom", str(paths["in.gba"]),
               "--manifest", str(paths["man.json"]), "--out", str(paths["out.gba"]),
               "--report", str(paths["report.json"])])

    assert rc == 1
    assert not paths["out.gba"].exists()
    assert json.loads(paths["report.json"].read_text(encoding="utf-8"))["no_space_entries"][0]["entry"] == "demo.grow"


def test_build_runs_the_pool_target_gate_on_its_own_relocations(synthetic_rom):
    entry, man = item("demo.grow", "Hello [#FD01]!", "Hallo [#FD01], willkommen!",
                      synthetic_rom.dialog_str_offset, [synthetic_rom.dialog_aligned_ptr])

    result = build_rom(synthetic_rom.rom, catalog(entry), manifest(man))

    assert result.ok
    assert result.report["gates"]["pool_targets"] == 0


# --- pool-target gate -----------------------------------------------------------------------------

def _retarget(rom, site, target):
    out = bytearray(rom)
    struct.pack_into("<I", out, site, ROM_BASE + target)
    return out


def _base():
    rom = bytearray(0x1000)
    rom[0x800:0x900] = b"\xFF" * 0x100
    rom[0x300:0x305] = b"text\xFF"
    struct.pack_into("<I", rom, 0x200, ROM_BASE + 0x300)
    return bytes(rom)


def test_retarget_into_the_free_pool_passes():
    base = _base()
    patched = _retarget(base, 0x200, 0x820)

    assert changed_pointer_sites(base, patched) == [0x200]
    assert check_pool_targets(base, patched, [0x200], [(0x800, 0x900)]) == []


def test_retarget_outside_the_pool_or_onto_used_bytes_is_a_finding():
    base = _base()

    outside = _retarget(base, 0x200, 0x904)
    finding, = check_pool_targets(base, outside, [0x200], [(0x800, 0x900)])
    assert (finding.site, finding.target, finding.reason) == (0x200, 0x904, "outside_pool")

    used = bytearray(base)
    used[0x840] = 0x01  # not free in the base ROM, although inside the declared range
    used = bytes(used)
    finding, = check_pool_targets(used, _retarget(used, 0x200, 0x840), [0x200], [(0x800, 0x900)])
    assert finding.reason == "not_free"


def test_reviewed_exception_must_still_match():
    base = _base()
    outside = _retarget(base, 0x200, 0x904)

    assert check_pool_targets(base, outside, [0x200], [(0x800, 0x900)], exceptions={(0x200, 0x904)}) == []
    stale, = check_pool_targets(base, outside, [0x200], [(0x800, 0x900)],
                                exceptions={(0x200, 0x904), (0x204, 0x820)})
    assert (stale.site, stale.reason) == (0x204, "stale_exception")


def test_unchanged_and_non_pointer_words_are_ignored():
    base = _base()
    patched = bytearray(base)
    patched[0x300:0x304] = b"TEXT"  # in-place text change, no pointer involved

    assert changed_pointer_sites(base, bytes(patched)) == []
    assert check_pool_targets(base, bytes(patched), [0x200], [(0x800, 0x900)]) == []
