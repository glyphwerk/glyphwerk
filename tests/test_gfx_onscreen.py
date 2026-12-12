"""Synthetic tests for the on-screen tile proof (no game bytes)."""
from __future__ import annotations

import json
import struct

import pytest

from glyphwerk.cli import main
from glyphwerk.gfx.inventory import Stream
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.onscreen import (
    TILE_4BPP,
    TILE_8BPP,
    ScreenSeen,
    coverage_across,
    coverage_markdown,
    coverage_summary,
    match_sheet,
    match_tiles,
    rank_streams,
    useful_tiles,
)


def tile(fill: int | None = None, *, seed: int = 0) -> bytes:
    """One 8x8 4bpp tile; ``fill`` makes it flat, otherwise two colours."""
    if fill is not None:
        return bytes([fill]) * TILE_4BPP
    return bytes((seed + i) % 16 for i in range(TILE_4BPP))


def tile_8bpp(seed: int) -> bytes:
    return bytes((seed + i) % 256 for i in range(TILE_8BPP))


class TinyRom:
    """A byte buffer that holds a few compressed streams at fixed offsets."""

    def __init__(self, blobs: dict[int, bytes] | None = None) -> None:
        blobs = blobs or {}
        size = max([0x400, *(offset + len(blob) + 16 for offset, blob in blobs.items())])
        self.data = bytearray(b"\x00" * size)
        for offset, blob in blobs.items():
            self.data[offset:offset + len(blob)] = blob

    def put(self, offset: int, raw: bytes) -> TinyRom:
        blob = compress_lz77(raw)
        if offset + len(blob) > len(self.data):
            self.data.extend(b"\x00" * (offset + len(blob) - len(self.data)))
        self.data[offset:offset + len(blob)] = blob
        return self

    @property
    def bytes(self) -> bytes:
        return bytes(self.data)


def stream(offset: int, unpacked: int, *, sites: int = 1) -> Stream:
    return Stream(offset=offset, unpacked_bytes=unpacked,
                  compressed_bytes=0, pointer_sites=sites)


def test_useful_tiles_drops_blank_and_flat_tiles() -> None:
    vram = tile(0) + tile(7) + tile(seed=3) + b"\x01\x02\x03"
    assert useful_tiles(vram) == {tile(seed=3)}


def test_useful_tiles_needs_a_full_tile() -> None:
    assert useful_tiles(tile(seed=1)[:31]) == frozenset()
    assert useful_tiles(tile(seed=1) + tile(seed=2)[:16]) == {tile(seed=1)}


def test_useful_tiles_rejects_a_non_positive_size() -> None:
    with pytest.raises(ValueError, match="positive"):
        useful_tiles(b"\x01" * 8, size=0)


def test_match_tiles_counts_the_intersection_not_the_screen() -> None:
    sheet = tile(seed=1) + tile(seed=2) + tile(seed=3)
    screen = frozenset({tile(seed=2), tile(seed=3), tile(seed=9)})
    assert match_tiles(sheet, screen) == (2, 3)


def test_match_sheet_reports_hits_ratio_and_no_pixels() -> None:
    sheet = tile(seed=1) + tile(seed=2) + tile(0) + tile(5)
    vram = tile(seed=2) + tile(seed=1) + tile(seed=7)
    match = match_sheet(sheet, vram, offset=0x1234)
    # The flat tile is not a useful sheet tile, so the ratio is 2 of 2.
    assert (match.hits, match.sheet_tiles) == (2, 2)
    assert match.ratio == 1.0
    assert match.as_dict()["offset"] == "0x0001234"
    assert "pixels" not in json.dumps(match.as_dict())


def test_match_sheet_uses_eight_bpp_tiles() -> None:
    sheet = tile_8bpp(1) + tile_8bpp(2)
    vram = tile_8bpp(2)
    match = match_sheet(sheet, vram, size=TILE_8BPP)
    assert (match.hits, match.sheet_tiles, match.bpp) == (1, 2, 8)


def test_rank_streams_sorts_by_hits_and_skips_misses() -> None:
    rom = TinyRom({})
    hit_a = tile(seed=1) + tile(seed=2) + tile(seed=3)
    hit_b = tile(seed=3)
    miss = tile(seed=11) + tile(seed=12)
    rom.put(0x100, hit_a).put(0x200, hit_b).put(0x300, miss)
    vram = tile(seed=1) + tile(seed=2) + tile(seed=3)
    ranked = rank_streams(
        rom.bytes,
        [stream(0x100, len(hit_a)), stream(0x200, len(hit_b)), stream(0x300, len(miss))],
        vram,
    )
    assert [m.offset for m in ranked] == [0x100, 0x200]
    assert [m.hits for m in ranked] == [3, 1]


def test_rank_streams_honours_min_hits() -> None:
    rom = TinyRom({}).put(0x100, tile(seed=3))
    vram = tile(seed=3)
    assert rank_streams(rom.bytes, [stream(0x100, TILE_4BPP)], vram, min_hits=1)
    assert rank_streams(rom.bytes, [stream(0x100, TILE_4BPP)], vram, min_hits=2) == []


def test_rank_streams_skips_a_broken_pointer() -> None:
    rom = TinyRom({}).put(0x100, tile(seed=3))
    ranked = rank_streams(rom.bytes, [stream(0xFFFFFF, 0)], tile(seed=3))
    assert ranked == []


def test_rank_streams_rejects_negative_min_hits() -> None:
    with pytest.raises(ValueError, match="negative"):
        rank_streams(b"", [], b"", min_hits=-1)


def test_cli_proves_one_sheet_and_gates_on_min_ratio(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x100, sheet)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=1) + tile(seed=6))

    # Two of two is the default bar; the single-tile case below is the weaker
    # proof the caller has to ask for.
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x100", "--min-hits", "1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert (payload["hits"], payload["sheet_tiles"]) == (1, 2)

    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x100"]) == 1

    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x100", "--min-ratio", "0.75"]) == 1


def test_cli_ranks_streams_from_an_inventory(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x200, sheet)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=1) + tile(seed=2))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"assets": [
        {"offset": 0x200, "unpacked_bytes": len(sheet), "compressed_bytes": 8,
         "pointer_sites": 2},
        {"offset": 0x300, "unpacked_bytes": len(sheet), "compressed_bytes": 8,
         "pointer_sites": 1},
    ]}), encoding="utf-8")
    report = tmp_path / "onscreen.json"

    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--inventory", str(inventory), "--report", str(report)]) == 0
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["screened_streams"] == 2
    assert payload["top"][0]["hits"] == 2
    assert payload["top"][0]["offset"] == "0x0000200"


def test_cli_inventory_writes_every_asset_on_request(tmp_path, capsys) -> None:
    # A summary keeps only the busiest streams; --assets adds the full list the
    # ranking has to see, and the summary itself stays unchanged.
    rom = TinyRom({}).put(0x200, tile(seed=1)).put(0x300, tile(seed=2))
    struct.pack_into("<I", rom.data, 0x10, 0x08000000 + 0x200)
    struct.pack_into("<I", rom.data, 0x20, 0x08000000 + 0x300)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    report = tmp_path / "inventory.json"

    assert main(["gfx", "inventory", "--rom", str(rom_path),
                 "--top", "1", "--out", str(report)]) == 0
    summary = json.loads(report.read_text(encoding="utf-8"))
    assert "assets" not in summary
    assert len(summary["top_by_pointer_sites"]) == 1

    assert main(["gfx", "inventory", "--rom", str(rom_path),
                 "--top", "1", "--assets", "--out", str(report)]) == 0
    full = json.loads(report.read_text(encoding="utf-8"))
    assert [row["offset"] for row in full["assets"]] == [0x200, 0x300]
    assert len(full["top_by_pointer_sites"]) == 1
    assert full["assets"][0]["tiles_4bpp"] == len(tile(seed=1)) // 32


def test_the_inventory_command_feeds_the_ranking(tmp_path, capsys) -> None:
    # The documented pipeline has to work with the real output of the other
    # command, not with a probe written by hand for the test.
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x200, sheet)
    struct.pack_into("<I", rom.data, 0x10, 0x08000000 + 0x200)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(sheet)
    inventory = tmp_path / "nested" / "inventory.json"

    assert main(["gfx", "inventory", "--rom", str(rom_path),
                 "--assets", "--out", str(inventory)]) == 0
    capsys.readouterr()
    assert json.loads(inventory.read_text(encoding="utf-8"))["assets"]

    assert main(["gfx", "on-screen", "--rom", str(rom_path),
                 "--inventory", str(inventory), "--vram", str(vram_path)]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["screened_streams"] == 1
    assert payload["ok"] and payload["top"][0]["offset"] == "0x0000200"


def test_cli_ranking_refuses_a_summary_only_inventory(tmp_path, capsys) -> None:
    # The top-ten report of an older run is not a screen-wide screening; ranking
    # it would quietly claim to have looked at the whole ROM.
    rom = TinyRom({}).put(0x200, tile(seed=1))
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=1))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"top_by_pointer_sites": [
        {"offset": 0x200, "unpacked_bytes": 32, "compressed_bytes": 8,
         "pointer_sites": 1},
    ]}), encoding="utf-8")

    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--inventory", str(inventory)]) == 2
    assert "no 'assets' list" in capsys.readouterr().err


def test_cli_ranking_without_a_match_exits_one(tmp_path, capsys) -> None:
    rom = TinyRom({}).put(0x200, tile(seed=1))
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=9))
    assert main(["gfx", "on-screen", "--rom", str(rom_path),
                 "--vram", str(vram_path)]) == 1


def test_decompress_roundtrip_for_the_fixture() -> None:
    raw = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x100, raw)
    assert decompress_lz77(rom.bytes, 0x100)[0] == raw


def test_cli_reads_an_uncompressed_sheet(tmp_path, capsys) -> None:
    raw = tile(seed=1) + tile(seed=2)
    rom = bytearray(b"\x00" * 0x400)
    rom[0x180:0x180 + len(raw)] = raw
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(bytes(rom))
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=2))
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x180", "--sheet-bytes", str(len(raw)),
                 "--min-hits", "1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert (payload["hits"], payload["sheet_tiles"]) == (1, 2)


def test_cli_follows_a_pointer_site_after_relocation(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x300, sheet)
    # A label job names the pointer site; relocation changes what sits there.
    site = 0x40
    rom.data[site:site + 4] = (0x08000000 + 0x300).to_bytes(4, "little")
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=2) + tile(seed=1))

    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", str(site), "--pointer"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert (payload["hits"], payload["sheet_tiles"]) == (2, 2)
    assert payload["pointer_site"] == "0x0000040"
    assert payload["sheet_offset"] == "0x0000300"


def test_cli_rejects_a_pointer_site_without_a_rom_pointer(tmp_path, capsys) -> None:
    rom = TinyRom({}).put(0x300, tile(seed=1))
    rom.data[0x40:0x44] = (0x00120010).to_bytes(4, "little")
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=1))
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x40", "--pointer"]) == 2


def test_cli_refuses_sheet_only_flags_without_a_sheet(tmp_path, capsys) -> None:
    rom = TinyRom({}).put(0x100, tile(seed=1))
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(tile(seed=1))
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet-bytes", "32"]) == 2
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--min-ratio", "0.5"]) == 2


def test_cli_compares_eight_bpp_tiles_on_request(tmp_path, capsys) -> None:
    big = tile_8bpp(seed=3)
    rom = TinyRom({}).put(0x100, big)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(big)
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--sheet", "0x100", "--tile-size", "64", "--min-hits", "1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert (payload["hits"], payload["bpp"]) == (1, 8)


def test_cli_ranking_prints_the_matches_without_a_report(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x200, sheet)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(rom.bytes)
    vram_path = tmp_path / "state_VRAM.bin"
    vram_path.write_bytes(sheet)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"assets": [
        {"offset": 0x200, "unpacked_bytes": len(sheet), "compressed_bytes": 8,
         "pointer_sites": 1},
    ]}), encoding="utf-8")
    assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path),
                 "--inventory", str(inventory)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["top"][0]["offset"] == "0x0000200"
    assert payload["top"][0]["hits"] == 2


def test_coverage_across_counts_the_screens_a_sheet_appeared_on() -> None:
    sheet = tile(seed=1) + tile(seed=2) + tile(seed=3) + tile(seed=4)
    rom = TinyRom({}).put(0x100, sheet)
    # Two of three screens hold the sheet completely, the third only half.
    first = tile(seed=1) + tile(seed=2) + tile(seed=3) + tile(seed=4)
    second = tile(seed=9) + tile(seed=1) + tile(seed=2) + tile(seed=3) + tile(seed=4)
    half = tile(seed=1) + tile(seed=2) + tile(seed=50)
    rows = coverage_across(rom.bytes, [stream(0x100, len(sheet))],
                           [first, second, half])
    assert len(rows) == 1
    row = rows[0]
    assert (row.screens_seen, row.best_hits, row.sheet_tiles) == (2, 4, 4)
    assert row.best_ratio == 1.0
    assert "pixels" not in json.dumps(row.as_dict())


def test_coverage_across_names_the_screens_a_sheet_was_seen_on() -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x100, sheet)
    rows = coverage_across(rom.bytes, [stream(0x100, len(sheet))],
                           [sheet, tile(seed=7), sheet], names=["title", "menu", "card"])
    assert rows[0].screens == ("title", "card")
    assert rows[0].as_dict()["screens"] == ["title", "card"]


def test_coverage_across_rejects_names_that_do_not_cover_every_screen() -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom = TinyRom({}).put(0x100, sheet)
    with pytest.raises(ValueError):
        coverage_across(rom.bytes, [stream(0x100, len(sheet))], [sheet, sheet],
                        names=["only-one"])


def test_coverage_markdown_shows_the_dumps_behind_each_hit() -> None:
    rows = [
        ScreenSeen(offset=0x26D9C0, sheet_tiles=85, best_hits=85, best_ratio=1.0,
                   screens_seen=2, screens=("overworld_VRAM.bin", "menu_VRAM.bin")),
        ScreenSeen(offset=0xEA1D68, sheet_tiles=560, best_hits=523,
                   best_ratio=523 / 560, screens_seen=0),
    ]
    summary = coverage_summary(rows, screened=10010)
    text = coverage_markdown(rows, summary, screens=["overworld_VRAM.bin", "menu_VRAM.bin"])
    assert "0x026D9C0" in text and "`overworld_VRAM.bin`, `menu_VRAM.bin`" in text
    assert "0x0EA1D68" not in text  # never seen: counted, not listed as proof
    assert "Screened 10010 referenced sheets against 2 real screens" in text
    assert "no pixels" in text


def test_coverage_markdown_says_so_when_no_sheet_was_seen() -> None:
    summary = coverage_summary([], screened=4)
    text = coverage_markdown([], summary, screens=["a_VRAM.bin"])
    assert "no sheet was seen" in text


def test_coverage_across_skips_sheets_without_useful_tiles() -> None:
    rom = TinyRom({}).put(0x100, tile(0) + tile(3))
    rows = coverage_across(rom.bytes, [stream(0x100, 64)], [tile(seed=1)])
    assert rows == []


def test_coverage_summary_splits_seen_from_never_seen() -> None:
    rows = [
        ScreenSeen(offset=0x100, sheet_tiles=4, best_hits=4, best_ratio=1.0, screens_seen=2),
        ScreenSeen(offset=0x200, sheet_tiles=4, best_hits=3, best_ratio=0.75, screens_seen=0),
    ]
    summary = coverage_summary(rows, screened=10)
    assert summary == {"screened_streams": 10, "streams_with_tiles": 2,
                       "seen_on_a_screen": 1, "seen_fully": 1, "never_seen": 1}


def test_cli_screens_reads_a_directory_of_dumps(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(TinyRom({}).put(0x200, sheet).bytes)
    dumps = tmp_path / "dumps"
    dumps.mkdir()
    (dumps / "overworld_VRAM.bin").write_bytes(sheet)
    (dumps / "menu_VRAM.bin").write_bytes(tile(seed=7))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"assets": [
        {"offset": 0x200, "unpacked_bytes": len(sheet), "compressed_bytes": 8,
         "pointer_sites": 1},
    ]}), encoding="utf-8")
    assert main(["gfx", "screens", "--rom", str(rom_path), "--dump", str(dumps),
                 "--inventory", str(inventory)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["screens"] == ["menu_VRAM.bin", "overworld_VRAM.bin"]
    assert payload["screened_streams"] == 1
    assert payload["seen_on_a_screen"] == 1
    assert payload["top"][0]["screens_seen"] == 1


def test_cli_screens_writes_a_markdown_table_with_the_dump_names(tmp_path, capsys) -> None:
    sheet = tile(seed=1) + tile(seed=2)
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(TinyRom({}).put(0x200, sheet).bytes)
    dump = tmp_path / "title_VRAM.bin"
    dump.write_bytes(sheet)
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"assets": [
        {"offset": 0x200, "unpacked_bytes": len(sheet), "compressed_bytes": 8,
         "pointer_sites": 1},
    ]}), encoding="utf-8")
    table = tmp_path / "coverage.md"
    assert main(["gfx", "screens", "--rom", str(rom_path), "--dump", str(dump),
                 "--inventory", str(inventory), "--report-md", str(table)]) == 0
    text = table.read_text(encoding="utf-8")
    assert "`title_VRAM.bin`" in text
    assert "| `0x0000200` |" in text


def test_cli_screens_refuses_a_summary_only_inventory(tmp_path, capsys) -> None:
    rom_path = tmp_path / "rom.gba"
    rom_path.write_bytes(TinyRom({}).bytes)
    dump = tmp_path / "state_VRAM.bin"
    dump.write_bytes(tile(seed=1))
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"top_by_pointer_sites": []}), encoding="utf-8")
    assert main(["gfx", "screens", "--rom", str(rom_path), "--dump", str(dump),
                 "--inventory", str(inventory)]) == 2
    assert "no 'assets' list" in capsys.readouterr().err
