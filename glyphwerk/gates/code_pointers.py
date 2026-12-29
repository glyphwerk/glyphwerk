"""Gate: detect unaligned pointer-like words rewritten inside code regions.

In ARM/Thumb ROMs (such as GBA), genuine pointers in code and literal-pool
sections are 4-byte aligned. When a relocation pass mistakes instruction bytes
for an unaligned ROM pointer and rewrites them, the resulting instruction is
corrupted and crashes at runtime.

Instruction bytes and number tables can look like a pointer on an aligned
address too. A real literal is always read by a PC-relative load, so
``require_literal_load=True`` also reports changed aligned words that no load
reads. Use it for the pure code region. Pointer tables inside that region have
no load either: check those findings by hand and pass them as allowed patches.
"""
from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

ROM_BASE = 0x08000000
DEFAULT_ROM_LIMIT = 0x0A000000


@dataclass(frozen=True)
class CodePointerFinding:
    offset: int
    base_bytes: bytes
    patched_bytes: bytes


@dataclass(frozen=True)
class CodePointerReport:
    aligned_pointers_changed: int
    text_words_changed: int
    allowed_patches_skipped: int
    findings: list[CodePointerFinding]

    @property
    def ok(self) -> bool:
        return not self.findings


def _is_pointer(rom: bytes | bytearray, offset: int, rom_base: int, rom_limit: int) -> bool:
    if offset < 0 or offset + 4 > len(rom):
        return False
    word = struct.unpack_from("<I", rom, offset)[0]
    return rom_base <= word < rom_limit


def _is_literal(rom: bytes | bytearray, offset: int) -> bool:
    """True when a Thumb or ARM PC-relative load reads the aligned word at offset."""
    for i in range(max(0, offset - 1024), min(offset, len(rom) - 1), 2):
        op = rom[i] | rom[i + 1] << 8
        if op & 0xF800 == 0x4800 and ((i + 4) & ~3) + 4 * (op & 0xFF) == offset:
            return True
    for i in range(max(0, offset - 8 - 4095) & ~3, min(offset + 4088, len(rom) - 3), 4):
        op = struct.unpack_from("<I", rom, i)[0]
        if op >> 28 != 0xF and op & 0x0F7F0000 == 0x051F0000:
            distance = op & 0xFFF
            if i + 8 + (distance if op & 0x00800000 else -distance) == offset:
                return True
    return False


def _is_allowed_word(
    base_rom: bytes | bytearray,
    patched_rom: bytes | bytearray,
    offset: int,
    allowed_patches: Mapping[int, bytes],
) -> bool:
    if not allowed_patches:
        return False
    covered: set[int] = set()
    for addr, expected in allowed_patches.items():
        if not expected:
            continue
        end = addr + len(expected)
        if end <= offset or addr >= offset + 4:
            continue
        if patched_rom[addr:end] != expected:
            return False
        for pos in range(max(offset, addr), min(offset + 4, end)):
            covered.add(pos)
    if not covered:
        return False
    return all(
        pos in covered or base_rom[pos] == patched_rom[pos]
        for pos in range(offset, offset + 4)
    )


def check_code_pointers(
    base_rom: bytes | bytearray,
    patched_rom: bytes | bytearray,
    *,
    code_start: int = 0,
    code_end: int | None = None,
    rom_base: int = ROM_BASE,
    rom_limit: int = DEFAULT_ROM_LIMIT,
    allowed_patches: Mapping[int, bytes] | None = None,
    require_literal_load: bool = False,
) -> CodePointerReport:
    """Scan [code_start, code_end) for rewritten unaligned pointer-like words.

    Args:
        base_rom: Original unpatched ROM bytes.
        patched_rom: Patched ROM bytes to verify.
        code_start: Inclusive start offset (aligned down to 4 bytes).
        code_end: Exclusive end offset. Defaults to min(len(base_rom), len(patched_rom)).
        rom_base: Start of mapped ROM address space (default 0x08000000).
        rom_limit: Exclusive end of mapped ROM address space (default 0x0A000000).
        allowed_patches: Optional mapping ``{offset: expected_patched_bytes}``
            for intentional code edits (e.g. unit formatting patches).
        require_literal_load: Also report changed aligned pointer-like words
            that no PC-relative load reads in either ROM.
    """
    common_len = min(len(base_rom), len(patched_rom))
    start = max(0, code_start) & ~3
    end = common_len if code_end is None else min(common_len, code_end)
    scan_end = end - 3
    allow = dict(allowed_patches or {})

    aligned_changed = 0
    text_changed = 0
    skipped = 0
    seen: set[int] = set()
    findings: list[CodePointerFinding] = []

    for i in range(start, max(start, scan_end), 4):
        if base_rom[i : i + 4] == patched_rom[i : i + 4]:
            continue
        base_word = struct.unpack_from("<I", base_rom, i)[0]
        patched_word = struct.unpack_from("<I", patched_rom, i)[0]
        if rom_base <= base_word < rom_limit and rom_base <= patched_word < rom_limit:
            if (
                not require_literal_load
                or _is_literal(base_rom, i)
                or _is_literal(patched_rom, i)
            ):
                aligned_changed += 1
            elif _is_allowed_word(base_rom, patched_rom, i, allow):
                skipped += 1
            else:
                findings.append(
                    CodePointerFinding(
                        offset=i,
                        base_bytes=bytes(base_rom[i : i + 4]),
                        patched_bytes=bytes(patched_rom[i : i + 4]),
                    )
                )
            continue

        unaligned = [
            o
            for o in range(max(start, i - 3), min(i + 4, scan_end))
            if (o & 3)
            and _is_pointer(base_rom, o, rom_base, rom_limit)
            and _is_pointer(patched_rom, o, rom_base, rom_limit)
            and base_rom[o : o + 4] != patched_rom[o : o + 4]
        ]
        if not unaligned:
            text_changed += 1
            continue
        for off in unaligned:
            if off in seen:
                continue
            seen.add(off)
            if _is_allowed_word(base_rom, patched_rom, off, allow):
                skipped += 1
                continue
            findings.append(
                CodePointerFinding(
                    offset=off,
                    base_bytes=bytes(base_rom[off : off + 4]),
                    patched_bytes=bytes(patched_rom[off : off + 4]),
                )
            )

    return CodePointerReport(
        aligned_pointers_changed=aligned_changed,
        text_words_changed=text_changed,
        allowed_patches_skipped=skipped,
        findings=findings,
    )


def restore_code_pointers(
    base_rom: bytes | bytearray,
    patched_rom: bytes | bytearray,
    findings: Iterable[CodePointerFinding],
) -> bytes:
    """Return a copy of patched_rom with flagged words restored from base_rom."""
    out = bytearray(patched_rom)
    for finding in findings:
        off = finding.offset
        out[off : off + 4] = base_rom[off : off + 4]
    return bytes(out)
