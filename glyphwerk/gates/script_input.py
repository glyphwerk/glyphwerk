"""Gate: detect script loadword strings used directly before special/callnative calls.

In Gen-3 GBA scripts, ``0F 00 <u32 ptr>`` (``loadword``, 6 bytes total where
byte +5 is the ROM bank byte ``0x08`` or ``0x09``) followed immediately by a
``special`` / ``special2`` / ``callnative`` opcode (``0x25``, ``0x26``, ``0x23``)
may pass literal text into a password check, name comparison, or custom script
routine. If a translation rewrites that literal string without matching the
handler logic, comparisons can silently break.
"""
from __future__ import annotations

import struct
from collections.abc import Iterable
from dataclasses import dataclass

from glyphwerk.codec.pcs import decode

ROM_BASE = 0x08000000
DEFAULT_BANK_BYTES = (0x08, 0x09)
DEFAULT_FOLLOW_OPCODES = (0x23, 0x25, 0x26)


@dataclass(frozen=True)
class ScriptInputFinding:
    script_offset: int
    follow_opcode: int
    base_ptr: int
    patched_ptr: int
    base_text: str
    patched_text: str | None
    changed: bool


def _decode_at(rom: bytes | bytearray, ptr: int, *, rom_base: int, max_len: int) -> str | None:
    off = ptr - rom_base
    if off <= 0 or off >= len(rom):
        return None
    end = rom.find(b"\xFF", off, min(len(rom), off + max_len))
    if end < 0:
        return None
    try:
        return decode(bytes(rom[off : end + 1]))
    except Exception:
        return None


def check_script_inputs(
    base_rom: bytes | bytearray,
    patched_rom: bytes | bytearray,
    *,
    rom_base: int = ROM_BASE,
    max_text_len: int = 60,
    max_decoded_chars: int = 40,
    rom_bank_bytes: Iterable[int] = DEFAULT_BANK_BYTES,
    follow_opcodes: Iterable[int] = DEFAULT_FOLLOW_OPCODES,
    only_changed: bool = False,
) -> list[ScriptInputFinding]:
    """Scan ``base_rom`` for ``loadword`` patterns before special/callnative opcodes.

    Args:
        base_rom: Original unpatched ROM bytes.
        patched_rom: Patched ROM bytes to compare against.
        rom_base: Start of mapped ROM address space (default 0x08000000).
        max_text_len: Maximum raw bytes scanned for the 0xFF terminator.
        max_decoded_chars: Ignore decoded strings at or above this length.
        rom_bank_bytes: Allowed MSB values at offset +5 of the 4-byte pointer
            (default 0x08, 0x09 for 32 MiB GBA ROM space).
        follow_opcodes: Opcode byte values at offset +6 triggering inspection
            (default 0x23 callnative, 0x25 special, 0x26 special2).
        only_changed: If True, return only entries whose decoded text changed or broke.
    """
    banks = set(rom_bank_bytes)
    follows = set(follow_opcodes)
    findings: list[ScriptInputFinding] = []
    limit = min(len(base_rom), len(patched_rom))
    pos = -1
    while True:
        pos = base_rom.find(b"\x0F\x00", pos + 1)
        if pos < 0 or pos + 6 >= limit:
            break
        if base_rom[pos + 5] not in banks:
            continue
        follow = base_rom[pos + 6]
        if follow not in follows:
            continue
        base_ptr = struct.unpack_from("<I", base_rom, pos + 2)[0]
        patched_ptr = struct.unpack_from("<I", patched_rom, pos + 2)[0]
        base_text = _decode_at(base_rom, base_ptr, rom_base=rom_base, max_len=max_text_len)
        if not base_text or len(base_text) >= max_decoded_chars:
            continue
        patched_text = _decode_at(patched_rom, patched_ptr, rom_base=rom_base, max_len=max_text_len)
        changed = patched_text != base_text
        if only_changed and not changed:
            continue
        findings.append(
            ScriptInputFinding(
                script_offset=pos,
                follow_opcode=follow,
                base_ptr=base_ptr,
                patched_ptr=patched_ptr,
                base_text=base_text,
                patched_text=patched_text,
                changed=changed,
            )
        )
    return findings
