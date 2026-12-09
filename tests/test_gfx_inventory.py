"""Tests for the referenced-graphics inventory (synthetic buffers, no game data)."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from glyphwerk.gfx.inventory import (
    TILE_4BPP,
    Coverage,
    SizeWindow,
    Stream,
    coverage,
    scan,
    size_buckets,
    summarize,
)

ROM_BASE = 0x08000000
STREAM_OFFSET = 0x200


def _literal_stream(payload: bytes) -> bytearray:
    """A valid LZ77 type-0x10 stream whose body is all literal bytes.

    Literal blocks make the payload addressable: a word can be placed in it
    without breaking the stream header or the compression structure.
    """
    if len(payload) % 8:
        raise ValueError("payload must be a multiple of 8 bytes")
    out = bytearray([0x10, len(payload) & 0xFF, (len(payload) >> 8) & 0xFF, 0])
    for start in range(0, len(payload), 8):
        out.append(0x00)  # eight literals follow
        out += payload[start:start + 8]
    return out


def _rom(streams: dict[int, bytes], sites: dict[int, int]) -> bytearray:
    rom = bytearray(0x1000)
    for offset, data in streams.items():
        rom[offset:offset + len(data)] = data
    for site, target in sites.items():
        struct.pack_into("<I", rom, site, ROM_BASE + target)
    return rom


def test_finds_one_referenced_stream() -> None:
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x01" * 32)}, {0x40: STREAM_OFFSET})
    streams = scan(bytes(rom))
    assert len(streams) == 1
    stream = streams[0]
    assert stream.offset == STREAM_OFFSET
    assert stream.unpacked_bytes == 32
    assert stream.compressed_bytes == len(_literal_stream(b"\x01" * 32))
    assert stream.pointer_sites == 1


def test_counts_every_pointer_site() -> None:
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x02" * 64)},
               {0x40: STREAM_OFFSET, 0x60: STREAM_OFFSET})
    streams = scan(bytes(rom))
    assert [s.pointer_sites for s in streams] == [2]


def test_streams_are_sorted_and_sized_in_tiles() -> None:
    second = 0x400
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x03" * 32),
                second: _literal_stream(b"\x04" * 96)},
               {0x40: second, 0x60: STREAM_OFFSET})
    streams = scan(bytes(rom))
    assert [s.offset for s in streams] == [STREAM_OFFSET, second]
    assert [s.tiles_4bpp for s in streams] == [1, 3]
    assert streams[1].unpacked_bytes == 3 * TILE_4BPP


def test_pointer_like_word_inside_a_payload_is_not_a_reference() -> None:
    # Stream A sits at 0x200, stream B at 0x400. B's literal payload holds a
    # word that looks exactly like a pointer to A. It is tile data, not a site.
    payload = bytearray(b"\x05" * 32)
    struct.pack_into("<I", payload, 8, ROM_BASE + STREAM_OFFSET)
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x06" * 32),
                0x400: _literal_stream(bytes(payload))},
               {0x40: STREAM_OFFSET, 0x60: 0x400})
    streams = {s.offset: s for s in scan(bytes(rom))}
    assert sorted(streams) == [STREAM_OFFSET, 0x400]
    assert streams[STREAM_OFFSET].pointer_sites == 1


def test_ignores_pointers_to_non_lz77_bytes() -> None:
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x07" * 32)}, {0x40: 0x800, 0x60: STREAM_OFFSET})
    assert [s.offset for s in scan(bytes(rom))] == [STREAM_OFFSET]


def test_window_coverage_names_every_miss() -> None:
    streams = [
        Stream(offset=0x200, unpacked_bytes=32, compressed_bytes=36, pointer_sites=1),
        Stream(offset=0x300, unpacked_bytes=0x200, compressed_bytes=40, pointer_sites=1),
        Stream(offset=0x400, unpacked_bytes=0x9000, compressed_bytes=80, pointer_sites=2),
    ]
    cov = coverage(streams, SizeWindow(0x100, 0x8000))
    assert isinstance(cov, Coverage)
    assert (cov.total, cov.inside, cov.outside) == (3, 1, 2)
    assert cov.outside_offsets == (0x200, 0x400)
    # 32 bytes cannot hold a word; 0x9000 bytes can.
    assert cov.outside_with_word_area == 1
    assert not cov.complete


def test_complete_coverage() -> None:
    streams = [Stream(0x200, 0x400, 0x40, 1)]
    assert coverage(streams, SizeWindow(0, 0x10000)).complete


def test_window_validation() -> None:
    with pytest.raises(ValueError):
        SizeWindow(0x8000, 0x100)
    with pytest.raises(ValueError):
        SizeWindow(-1, 0x100)


def test_size_buckets_and_boundaries() -> None:
    streams = [
        Stream(0x200, 0x200, 8, 1),
        Stream(0x300, 0x201, 8, 1),
        Stream(0x400, 0x3000, 8, 1),
        Stream(0x500, 0x4001, 8, 1),
    ]
    assert size_buckets(streams) == {
        "<=512B": 1, "<=4KiB": 1, "<=16KiB": 1, ">16KiB": 1,
    }


def test_summary_reports_counts_and_window_gap_only() -> None:
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x08" * 32)}, {0x40: STREAM_OFFSET, 0x60: STREAM_OFFSET})
    report = summarize(scan(bytes(rom)), window=SizeWindow(0x100, 0x8000), top=1)
    assert report["referenced_lz77_assets"] == 1
    assert report["pointer_sites"] == 2
    assert report["compressed_bytes"] == 40
    assert report["unpacked_bytes"] == 32
    assert report["window"]["covered"] == 0
    assert report["window"]["outside"] == 1
    assert report["window"]["complete"] is False
    assert report["top_by_pointer_sites"][0]["offset"] == STREAM_OFFSET
    # A published report carries numbers, never ROM bytes.
    assert "rom" not in report


def test_summary_without_window_has_no_window_block() -> None:
    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x09" * 32)}, {0x40: STREAM_OFFSET})
    assert "window" not in summarize(scan(bytes(rom)))


def test_cli_writes_a_report(tmp_path: Path) -> None:
    from glyphwerk.cli import main

    rom = _rom({STREAM_OFFSET: _literal_stream(b"\x0a" * 32)}, {0x40: STREAM_OFFSET})
    rom_path = tmp_path / "synthetic.gba"
    rom_path.write_bytes(bytes(rom))
    out = tmp_path / "inventory.json"

    rc = main(["gfx", "inventory", "--rom", str(rom_path),
               "--window", "256:32768", "--out", str(out)])
    assert rc == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["referenced_lz77_assets"] == 1
    assert report["rom_size"] == len(rom)
    assert len(report["rom_sha256"]) == 64
    assert report["window"]["covered"] == 0
    assert report["window"]["outside"] == 1
    assert report["window"]["outside_offsets"] == [STREAM_OFFSET]
