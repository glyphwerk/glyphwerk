"""Tests for AlignedPointerIndex parity, edge cases, and speedup."""
from __future__ import annotations

import random
import struct
import time
import unittest

from glyphwerk.rom.pointers import (
    ROM_BASE,
    AlignedPointerIndex,
    find_aligned_pointers,
    find_aligned_pointers_bulk,
    find_all_pointers,
)


def _make_synthetic_rom(size_bytes: int, seed: int = 42) -> tuple[bytearray, list[int]]:
    rng = random.Random(seed)
    rom = bytearray(rng.randbytes(size_bytes))
    targets: list[int] = [0x0, 0x100, 0x1234, size_bytes - 4]
    for _ in range(196):
        targets.append(rng.randrange(0x200, size_bytes - 8, 4))

    for i, target in enumerate(targets[:150]):
        word = struct.pack("<I", ROM_BASE + target)
        for j in range(1 + (i % 3)):
            site = ((i * 4096 + j * 128 + 0x400) % (size_bytes - 16)) & ~3
            rom[site : site + 4] = word
        decoy = ((i * 2048 + 0x501) % (size_bytes - 16)) | 1
        rom[decoy : decoy + 4] = word
        if i < 20:
            xse_site = (i * 3072 + 0x802) % (size_bytes - 16)
            if (xse_site & 3) == 0:
                xse_site += 2
            rom[xse_site - 1] = 0x67
            rom[xse_site : xse_site + 4] = word
    return rom, targets


class TestAlignedPointerIndex(unittest.TestCase):
    def test_exact_parity_and_speedup(self) -> None:
        rom_bytes, targets = _make_synthetic_rom(2 * 1024 * 1024, seed=1337)
        rom = bytes(rom_bytes)

        t0 = time.perf_counter()
        expected = [find_aligned_pointers(rom, t) for t in targets]
        t_linear = time.perf_counter() - t0

        t1 = time.perf_counter()
        idx = AlignedPointerIndex(rom)
        t_build = time.perf_counter() - t1

        t2 = time.perf_counter()
        actual = [find_aligned_pointers(rom, t, index=idx) for t in targets]
        t_lookup = time.perf_counter() - t2

        self.assertEqual(actual, expected)
        self.assertGreater(idx.indexed_entries, 0)
        self.assertGreater(idx.unique_targets, 0)
        self.assertGreater(t_linear / max(t_lookup, 1e-9), 20.0)
        self.assertLess(t_build, 2.0)

    def test_find_all_pointers_parity(self) -> None:
        rom_bytes, targets = _make_synthetic_rom(256 * 1024, seed=7)
        rom = bytes(rom_bytes)
        idx = AlignedPointerIndex(rom)
        for target in targets[:30]:
            legacy = find_all_pointers(rom, target)
            indexed = find_all_pointers(rom, target, index=idx)
            self.assertEqual(indexed, legacy)

    def test_bulk_helper_and_non_multiple_of_4_tail(self) -> None:
        rom = bytearray(67)
        struct.pack_into("<I", rom, 8, ROM_BASE + 0x20)
        struct.pack_into("<I", rom, 24, ROM_BASE + 0x20)
        struct.pack_into("<I", rom, 13, ROM_BASE + 0x20)
        res = find_aligned_pointers_bulk(bytes(rom), [0x20, 0x30])
        self.assertEqual(res[0x20], [8, 24])
        self.assertEqual(res[0x30], [])

    def test_mismatch_index_raises_fail_closed(self) -> None:
        rom_a = bytes(64)
        rom_b = bytes(128)
        idx_a = AlignedPointerIndex(rom_a)
        with self.assertRaises(ValueError):
            find_aligned_pointers(rom_b, 0, index=idx_a)

    def test_same_length_patched_rom_is_refused_not_answered_from_the_old_index(self) -> None:
        rom = bytearray(64)
        struct.pack_into("<I", rom, 16, ROM_BASE + 0x20)
        idx = AlignedPointerIndex(bytes(rom))
        patched = bytearray(rom)
        patched[16:20] = b"\x00\x00\x00\x00"  # same length, the pointer is gone
        with self.assertRaises(ValueError):
            find_aligned_pointers(bytes(patched), 0x20, index=idx)
        self.assertEqual(find_aligned_pointers(bytes(rom), 0x20, index=idx), [16])  # equal bytes, other object
        self.assertEqual(find_aligned_pointers(idx.rom, 0x20, index=idx), [16])
        self.assertIs(AlignedPointerIndex(idx.rom).rom, idx.rom)  # bytes are kept, not copied

    def test_out_of_rom_target_falls_back_cleanly(self) -> None:
        rom = bytearray(64)
        struct.pack_into("<I", rom, 16, ROM_BASE + 0x1000)
        idx = AlignedPointerIndex(rom)
        self.assertEqual(find_aligned_pointers(bytes(rom), 0x1000, index=idx), [16])


if __name__ == "__main__":
    unittest.main()
