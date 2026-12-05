"""Tests for the byte scanner, free-space finder and PCS reader (issue #5)."""
import pytest

from glyphwerk.codec.pcs import encode
from glyphwerk.rom.byte_scan import find_free_runs, read_pcs_at, scan_bytes
from glyphwerk.rom.relocate import PoolAllocator


def test_scan_bytes_finds_overlapping_matches():
    assert scan_bytes(b"\xAA\xAA\xAA", b"\xAA\xAA") == [0, 1]


def test_scan_bytes_returns_empty_for_empty_needle():
    assert scan_bytes(b"\xAA\xAA\xAA", b"") == []


def test_scan_bytes_finds_multiple_separate_matches():
    assert scan_bytes(b"xABxABx", b"AB") == [1, 4]


def test_find_free_runs_exact_min_length_at_buffer_start():
    assert find_free_runs(b"\xFF" * 4, min_len=4) == [(0, 4)]


def test_find_free_runs_at_buffer_end_and_several_runs():
    rom = b"\x00\x00\x00" + b"\xFF" * 4 + b"\x00" + b"\xFF" * 6
    assert find_free_runs(rom, min_len=4) == [(3, 7), (8, 14)]
    assert find_free_runs(b"\x00\x00" + b"\xFF" * 6, min_len=6) == [(2, 8)]


def test_find_free_runs_just_below_min_length_is_ignored():
    assert find_free_runs(b"\x00" + b"\xFF" * 5, min_len=6) == []


def test_find_free_runs_honours_custom_fill_byte():
    assert find_free_runs(b"\xFF" + b"\x00" * 6, fill_byte=0x00, min_len=6) == [(1, 7)]


def test_pool_allocator_skips_terminator_guard_and_reserved_range():
    rom = bytearray(b"\xFF" * 128)
    previous, _ = encode("Prev", terminate=True)
    rom[0 : len(previous)] = previous
    start = len(previous)

    allocator = PoolAllocator(rom, min_run=64, terminator_guard=2, reserved_ranges=[(20, 30)])

    assert allocator.blocks
    # The run starts at the preceding terminator (offset 4); the guard keeps it and
    # one pad byte out of every candidate, so the first usable byte is offset 6.
    assert start == 5
    assert all(block_start >= start + 1 for block_start, _ in allocator.blocks)
    assert all(not (block_start < 30 and block_end > 20) for block_start, block_end in allocator.blocks)


def test_read_pcs_at_returns_text_and_length_including_terminator():
    raw, bad = encode("Hallo Welt", terminate=True)
    assert not bad
    rom = b"\x00\x01" + raw + b"\xFF\xFF"
    text, length = read_pcs_at(rom, 2)
    assert text == "Hallo Welt"
    assert length == len(raw)


def test_read_pcs_at_raises_when_terminator_is_missing():
    raw, _ = encode("No end", terminate=False)
    with pytest.raises(ValueError, match="Unterminated"):
        read_pcs_at(raw, 0, max_len=len(raw))
