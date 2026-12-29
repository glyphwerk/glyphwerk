"""Gate: every retargeted pointer must land in declared free space.

A build that moves a string writes it into a free-space pool and retargets the
pointers to it. If a retargeted pointer lands outside the declared pools, or on
bytes that were not free (``0xFF``) in the base ROM, the build has overwritten
live data or points at something it did not write. This gate checks exactly the
pointer sites the caller changed; ``changed_pointer_sites`` finds aligned ones
by comparing the two ROMs. Unaligned script operands are passed explicitly,
because a byte-shifted window of a pointer table looks like a pointer too.
"""
from __future__ import annotations

import struct
from collections.abc import Iterable
from dataclasses import dataclass

ROM_BASE = 0x08000000
FREE_BYTE = 0xFF


@dataclass(frozen=True)
class PoolTargetFinding:
    site: int
    target: int
    reason: str  # outside_pool, not_free, stale_exception


def _is_rom_pointer(word: int, size: int, rom_base: int) -> bool:
    return rom_base <= word < rom_base + size


def changed_pointer_sites(
    base_rom: bytes | bytearray, patched_rom: bytes | bytearray, *, rom_base: int = ROM_BASE
) -> list[int]:
    """Aligned words that hold a ROM address in both ROMs and were retargeted."""
    if len(base_rom) != len(patched_rom):
        raise ValueError("base and patched ROM differ in size")
    size = len(base_rom)
    sites = []
    chunk = 0x10000
    for block in range(0, size, chunk):
        if base_rom[block : block + chunk] == patched_rom[block : block + chunk]:
            continue
        for site in range(block, min(block + chunk, size - 3), 4):
            if base_rom[site : site + 4] == patched_rom[site : site + 4]:
                continue
            old = struct.unpack_from("<I", base_rom, site)[0]
            new = struct.unpack_from("<I", patched_rom, site)[0]
            if _is_rom_pointer(old, size, rom_base) and _is_rom_pointer(new, size, rom_base):
                sites.append(site)
    return sites


def _overwrites(base_rom: bytes | bytearray, patched_rom: bytes | bytearray, target: int) -> bool:
    """True if the data written at ``target`` runs past the free bytes into live data."""
    for before, after in zip(memoryview(base_rom)[target:], memoryview(patched_rom)[target:], strict=False):
        if before == after:
            return False
        if before != FREE_BYTE:
            return True
    return False


def check_pool_targets(
    base_rom: bytes | bytearray,
    patched_rom: bytes | bytearray,
    sites: Iterable[int],
    pools: Iterable[tuple[int, int]],
    *,
    exceptions: Iterable[tuple[int, int]] = (),
    rom_base: int = ROM_BASE,
) -> list[PoolTargetFinding]:
    """Check retargeted ``sites``: the new target must lie in a pool and be free in the base ROM.

    ``pools`` are ``[start, end)`` file offsets. ``exceptions`` are reviewed
    ``(site, target)`` pairs; an exception that matches no finding is itself a
    finding (``stale_exception``), so reviews cannot outlive the build they were
    written for. Unchanged sites are ignored.
    """
    size = len(base_rom)
    pool_list = sorted(pools)
    allowed = set(exceptions)
    used: set[tuple[int, int]] = set()
    findings = []
    for site in sorted(set(sites)):
        if site < 0 or site + 4 > size or base_rom[site : site + 4] == patched_rom[site : site + 4]:
            continue
        word = struct.unpack_from("<I", patched_rom, site)[0]
        if not _is_rom_pointer(word, size, rom_base):
            continue
        target = word - rom_base
        if not any(start <= target < end for start, end in pool_list):
            reason = "outside_pool"
        elif base_rom[target] != FREE_BYTE or _overwrites(base_rom, patched_rom, target):
            reason = "not_free"
        else:
            continue
        if (site, target) in allowed:
            used.add((site, target))
            continue
        findings.append(PoolTargetFinding(site, target, reason))
    for site, target in sorted(allowed - used):
        findings.append(PoolTargetFinding(site, target, "stale_exception"))
    return sorted(findings, key=lambda finding: (finding.site, finding.target))
