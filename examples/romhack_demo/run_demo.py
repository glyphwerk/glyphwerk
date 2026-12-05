#!/usr/bin/env python3
"""Synthetic ROM-hack onboarding demo: plan, patch, relocate, gate, port (zero real ROMs)."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from glyphwerk.codec.pcs import decode, encode  # noqa: E402
from glyphwerk.codec.width import lint_text  # noqa: E402
from glyphwerk.demo_data import build_synthetic_rom  # noqa: E402
from glyphwerk.gates.gfx_pointers import check_gfx_pointers  # noqa: E402
from glyphwerk.gates.rom_header import check_rom_header_pointers  # noqa: E402
from glyphwerk.gates.strcpy_safety import check_strcpy_safety  # noqa: E402
from glyphwerk.onboard import draft_profile  # noqa: E402
from glyphwerk.porter.anchor_match import match_by_anchors  # noqa: E402
from glyphwerk.porter.tables import TableEntry, apply_table_entries  # noqa: E402
from glyphwerk.profile import GameProfile  # noqa: E402
from glyphwerk.rom.pointers import find_all_pointers  # noqa: E402
from glyphwerk.rom.relocate import PoolAllocator, graphic_lock_ranges, relocate_string  # noqa: E402


def main() -> int:
    layout = build_synthetic_rom()
    hack = bytearray(layout.rom)
    hack[0xAC:0xB0] = b"GLYP"  # make the synthetic build look like a custom hack
    hack = bytes(hack)

    # 1. Onboard the unknown hack: a planning profile plus a text-free report.
    onboarding = draft_profile(
        hack,
        profile_id="synthetic_romhack_draft",
        title="Synthetic ROM hack draft",
        min_run_bytes=64,
    )
    profile = GameProfile.from_dict(onboarding.profile)
    assert profile.status == "planning"
    assert profile.rom_game_code == "GLYP"
    assert onboarding.report["free_space"]["runs"] >= 1
    assert onboarding.report["lz77"]["referenced_valid_streams"] >= 1
    assert onboarding.report["pcs_candidates"]["candidates"] >= 1
    assert onboarding.report["pointers"]["xse_loadpointer_candidates"] >= 1
    try:
        profile.require_verified_rom(hack)
    except ValueError:
        pass
    else:
        raise AssertionError("planning profile must not pass the verified-ROM guard")

    # 2. Language check with the existing Western codec and width linter.
    de_text = "Willkommen, [#FD01]!\\nBereit fuer das Abenteuer?"
    width = lint_text(de_text, max_line_px=208, max_lines=2)
    assert width.ok, width
    de_raw, bad = encode(de_text, terminate=True)
    assert not bad

    # 3. Fixed-stride table patch in place.
    patched = bytearray(hack)
    table_report = apply_table_entries(
        patched,
        [
            TableEntry(layout.table_base, 12, "CHERI", "AMRENA"),
            TableEntry(layout.table_base + 12, 12, "ORAN", "SINEL"),
            TableEntry(layout.table_base + 24, 12, "LUM", "PRUNUS"),
        ],
    )
    assert table_report.ok, table_report.errors

    # 4. Relocate translated dialog across aligned and unaligned XSE pointers.
    allocator = PoolAllocator(patched, min_run=profile.min_run_bytes)
    locks = graphic_lock_ranges(hack)
    pointers = [hit.offset for hit in find_all_pointers(hack, layout.dialog_str_offset)]
    relocation = relocate_string(
        patched,
        layout.dialog_str_offset,
        de_raw,
        pointers,
        allocator,
        gfx_locks=locks,
    )
    assert decode(patched[relocation.target_offset : relocation.target_offset + len(de_raw)]) == de_text

    # 5. All binary gates stay green.
    assert check_gfx_pointers(hack, patched) == []
    assert check_rom_header_pointers(hack, patched) == []
    assert check_strcpy_safety(hack, patched, strcpy_addr=layout.strcpy_addr) == []

    # 6. Simulate a hack update that shifts the dialog string, then port by anchors.
    v2 = bytearray(hack)
    old_offset = layout.dialog_str_offset
    new_offset = old_offset + 0x40
    en_text = "Hello [#FD01]!"
    en_raw, _ = encode(en_text, terminate=True)
    v2[old_offset : old_offset + len(en_raw)] = b"\x00" * len(en_raw)
    v2[new_offset : new_offset + len(en_raw)] = en_raw
    for pointer_site in (layout.dialog_aligned_ptr, layout.dialog_xse_ptr):
        struct.pack_into("<I", v2, pointer_site, 0x08000000 + new_offset)
    matches = match_by_anchors(hack, v2, [{"offset": old_offset, "en": en_text}])
    assert len(matches) == 1 and matches[0].status == "unique"
    assert matches[0].new_offset == new_offset

    v2_patched = bytearray(v2)
    v2_allocator = PoolAllocator(v2_patched, min_run=profile.min_run_bytes)
    v2_pointers = [hit.offset for hit in find_all_pointers(v2, new_offset)]
    v2_relocation = relocate_string(
        v2_patched,
        new_offset,
        de_raw,
        v2_pointers,
        v2_allocator,
        gfx_locks=graphic_lock_ranges(v2),
    )
    assert check_gfx_pointers(v2, v2_patched) == []
    assert check_rom_header_pointers(v2, v2_patched) == []
    assert check_strcpy_safety(v2, v2_patched, strcpy_addr=layout.strcpy_addr) == []
    assert decode(
        v2_patched[v2_relocation.target_offset : v2_relocation.target_offset + len(de_raw)]
    ) == de_text

    free = onboarding.report["free_space"]
    print(
        "ROMHACK DEMO GREEN: "
        f"game_code={onboarding.report['rom']['game_code']} "
        f"free_runs={free['runs']} free_bytes={free['total_bytes']} "
        f"pcs_candidates={onboarding.report['pcs_candidates']['candidates']} "
        f"referenced_lz77={onboarding.report['lz77']['referenced_valid_streams']} "
        f"xse_candidates={onboarding.report['pointers']['xse_loadpointer_candidates']} "
        f"table_applied={table_report.applied} ptrs_updated={len(relocation.pointers_updated)} "
        f"port_status={matches[0].status} v2_ptrs_updated={len(v2_relocation.pointers_updated)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
