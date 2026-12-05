"""Draft a planning game profile for an unknown Gen-3 ROM hack.

The scanner deliberately reads only structural facts: ROM size, the four-character
header game code, free ``0xFF`` runs, valid LZ77 streams, PCS-like terminated byte
runs and pointer-shaped words. It never copies text into the report and it never
guesses game-specific addresses.

A profile produced here always has ``status: "planning"``. Mutation and native-print
gates reject planning profiles until a maintainer fills in the addresses from their
own analysis and verifies them against the pinned build.
"""
from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass
from typing import Any

from glyphwerk.codec.pcs import PCS_BYTE_TO_CHAR, TERMINATOR
from glyphwerk.rom.byte_scan import find_free_runs
from glyphwerk.rom.relocate import lz77_stream_length

ROM_BASE = 0x08000000
MAX_ROM_SIZE = 0x02000000
HEADER_GUARD_END = 0x200
GAME_CODE_OFFSET = 0xAC
GAME_CODE_SIZE = 4

_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_GAME_CODE_RE = re.compile(rb"^[A-Z0-9]{4}$")

# Bytes that a Western Gen-3 PCS string can contain without argument parsing.
# Control codes with arguments (FC/FD/F7/F8/F9) are intentionally excluded so the
# count stays a conservative lower bound rather than decoding arbitrary binary.
_PCS_TEXT_BYTES = frozenset(PCS_BYTE_TO_CHAR) | frozenset({0xFA, 0xFB, 0xFE})
_PCS_LETTER_BYTES = frozenset(byte for byte, char in PCS_BYTE_TO_CHAR.items() if char.isalpha())
_PCS_WORD_BYTES = _PCS_LETTER_BYTES | frozenset(range(0xA1, 0xAB))  # A-Z plus 0-9
_TERMINATOR_BYTES = bytes([TERMINATOR])

_MIN_PCS_CANDIDATE_BYTES = 4
_MIN_PCS_LETTERS = 3
_MAX_PCS_CANDIDATE_BYTES = 1024
_MIN_PCS_LETTER_PERCENT = 40
_MAX_WINDOW_SIZES = 10


@dataclass(frozen=True)
class OnboardingResult:
    """A draft profile plus a text-free structural discovery report."""

    profile: dict[str, Any]
    report: dict[str, Any]


def _game_code(rom: bytes | bytearray) -> str | None:
    if len(rom) < GAME_CODE_OFFSET + GAME_CODE_SIZE:
        return None
    raw = bytes(rom[GAME_CODE_OFFSET : GAME_CODE_OFFSET + GAME_CODE_SIZE])
    if not _GAME_CODE_RE.fullmatch(raw):
        return None
    return raw.decode("ascii")


def _rom_max_size(size: int) -> int:
    if size <= 0x01000000:
        return 0x01000000
    if size <= MAX_ROM_SIZE:
        return MAX_ROM_SIZE
    raise ValueError("ROM is larger than the 32 MB GBA address space")


def _aligned_word_counts(
    rom: bytes | bytearray,
    *,
    rom_base: int,
) -> tuple[int, int, set[int]]:
    """Return aligned ROM-word count, header-word count and referenced LZ77 targets."""
    aligned = 0
    header = 0
    lz77_targets: set[int] = set()
    limit = rom_base + len(rom)
    header_limit = rom_base + HEADER_GUARD_END
    n_words = len(rom) // 4
    for (value,) in struct.iter_unpack("<I", bytes(rom[: n_words * 4])):
        if not rom_base <= value < limit:
            continue
        aligned += 1
        if value < header_limit:
            header += 1
        target = value - rom_base
        if rom[target] == 0x10:
            lz77_targets.add(target)
    return aligned, header, lz77_targets


def _xse_loadpointer_count(rom: bytes | bytearray, *, rom_base: int) -> int:
    """Count ``0F 00 <ROM pointer>`` loadpointer operands."""
    needle = b"\x0f\x00"
    limit = rom_base + len(rom)
    count = 0
    pos = 0
    while True:
        idx = rom.find(needle, pos)
        if idx < 0 or idx + 6 > len(rom):
            break
        (value,) = struct.unpack_from("<I", rom, idx + 2)
        if rom_base <= value < limit:
            count += 1
        pos = idx + 1
    return count


def _lz77_counts(
    rom: bytes | bytearray,
    referenced: set[int],
) -> dict[str, int]:
    referenced_valid = 0
    referenced_bytes = 0
    for offset in referenced:
        length = lz77_stream_length(rom, offset)
        if length is not None:
            referenced_valid += 1
            referenced_bytes += length

    valid = 0
    total_bytes = 0
    pos = 0
    while True:
        idx = rom.find(b"\x10", pos)
        if idx < 0:
            break
        length = lz77_stream_length(rom, idx)
        if length is not None:
            valid += 1
            total_bytes += length
        pos = idx + 1
    return {
        "valid_streams": valid,
        "valid_bytes": total_bytes,
        "referenced_valid_streams": referenced_valid,
        "referenced_bytes": referenced_bytes,
    }


def _pcs_candidate_counts(rom: bytes | bytearray) -> dict[str, int]:
    """Count terminated PCS-like byte runs without decoding or storing their text.

    For every ``0xFF`` terminator, walk back at most 1 KiB through PCS-text bytes,
    trim leading padding/spaces to the first word byte, then require at least three
    letters and a 40 % letter share. This finds strings behind long ``0x00`` padding
    while rejecting binary runs that merely happen to end in ``0xFF``.
    """
    count = 0
    total_bytes = 0
    ge_16 = 0
    ge_64 = 0
    largest = 0
    pos = 0
    while True:
        terminator = rom.find(_TERMINATOR_BYTES, pos)
        if terminator < 0:
            break
        start = terminator
        floor = max(0, terminator - _MAX_PCS_CANDIDATE_BYTES)
        while start > floor and rom[start - 1] in _PCS_TEXT_BYTES:
            start -= 1
        while start < terminator and rom[start] not in _PCS_WORD_BYTES:
            start += 1
        length = terminator - start
        if _MIN_PCS_CANDIDATE_BYTES <= length <= _MAX_PCS_CANDIDATE_BYTES:
            letters = sum(byte in _PCS_LETTER_BYTES for byte in rom[start:terminator])
            if letters >= _MIN_PCS_LETTERS and letters * 100 >= length * _MIN_PCS_LETTER_PERCENT:
                count += 1
                total_bytes += length + 1
                ge_16 += length + 1 >= 16
                ge_64 += length + 1 >= 64
                largest = max(largest, length + 1)
        pos = terminator + 1
    return {
        "candidates": count,
        "candidate_bytes": total_bytes,
        "candidates_ge_16_bytes": ge_16,
        "candidates_ge_64_bytes": ge_64,
        "largest_bytes": largest,
    }


def _free_space_counts(runs: list[tuple[int, int]], *, min_run_bytes: int) -> dict[str, Any]:
    sizes = sorted((end - start for start, end in runs), reverse=True)
    return {
        "min_run_bytes": min_run_bytes,
        "runs": len(sizes),
        "total_bytes": sum(sizes),
        "largest_bytes": sizes[0] if sizes else 0,
        "runs_ge_256_bytes": sum(size >= 256 for size in sizes),
        "runs_ge_1024_bytes": sum(size >= 1024 for size in sizes),
        "runs_ge_4096_bytes": sum(size >= 4096 for size in sizes),
        "largest_runs_bytes": sizes[:_MAX_WINDOW_SIZES],
    }


def draft_profile(
    rom: bytes | bytearray,
    *,
    profile_id: str,
    title: str,
    min_run_bytes: int = 64,
    rom_base: int = ROM_BASE,
) -> OnboardingResult:
    """Build a ``status: planning`` profile and a count-only discovery report."""
    data = bytes(rom)
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise ValueError("profile_id must start with a letter or digit and contain only letters, digits, '_', '.' or '-'")
    if min_run_bytes < 1:
        raise ValueError("min_run_bytes must be at least 1")
    if not data:
        raise ValueError("ROM is empty")
    if rom_base < 0:
        raise ValueError("rom_base must not be negative")
    rom_max_size = _rom_max_size(len(data))

    game_code = _game_code(data)
    aligned, header_words, lz77_targets = _aligned_word_counts(data, rom_base=rom_base)
    xse_loadpointers = _xse_loadpointer_count(data, rom_base=rom_base)
    lz77 = _lz77_counts(data, lz77_targets)
    pcs = _pcs_candidate_counts(data)
    free_space = _free_space_counts(
        find_free_runs(data, fill_byte=0xFF, min_len=min_run_bytes),
        min_run_bytes=min_run_bytes,
    )

    profile: dict[str, Any] = {
        "schema_version": 1,
        "profile_id": profile_id,
        "title": title,
        "status": "planning",
        "character_table": "gen3_pcs_western",
        "pointer_kinds": ["aligned_4b", "xse_script", "thumb_literal"],
        "rom_base_addr": f"0x{rom_base:08X}",
        "rom_max_size": rom_max_size,
        "header_guard_end": f"0x{HEADER_GUARD_END:08X}",
        "strcpy_addr": None,
        "font_widths_table": None,
        "free_space": {
            "fill_byte": "0xFF",
            "min_run_bytes": min_run_bytes,
            "terminator_guard_bytes": 2,
            "reserved_ranges": [[f"0x{0:08X}", f"0x{HEADER_GUARD_END:08X}"]],
        },
        "script_banks": [],
        "windows": {},
        "buffer_max_px": {"FD01": 42, "FD06": 42, "default": 60},
        "wram_bpre": {},
        "display": {"width_px": 240, "height_px": 160, "frame_rate_hz": 59.7275},
    }
    if game_code is not None:
        profile["rom_game_code"] = game_code

    warnings: list[str] = []
    if game_code is None:
        warnings.append("ROM header has no valid four-character game code.")
    if free_space["runs"] == 0:
        warnings.append("No free 0xFF runs at or above the requested minimum.")
    if lz77["referenced_valid_streams"] == 0:
        warnings.append("No referenced LZ77 graphics were found.")
    if pcs["candidates"] == 0:
        warnings.append("No PCS-like terminated strings were found; confirm the character table.")

    report: dict[str, Any] = {
        "schema_version": 1,
        "kind": "glyphwerk-rom-onboarding",
        "profile_id": profile_id,
        "rom": {
            "size_bytes": len(data),
            "game_code": game_code,
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        "free_space": free_space,
        "lz77": lz77,
        "pcs_candidates": pcs,
        "pointers": {
            "aligned_rom_words": aligned,
            "header_words": header_words,
            "xse_loadpointer_candidates": xse_loadpointers,
            "lz77_referenced_words": len(lz77_targets),
        },
        "remaining_manual_fields": [
            "strcpy_addr",
            "font_widths_table",
            "script_banks",
            "windows",
            "wram_bpre",
        ],
        "warnings": warnings,
    }
    return OnboardingResult(profile=profile, report=report)
