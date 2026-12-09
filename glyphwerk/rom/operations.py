"""Apply byte-guarded in-place operations to a pinned GBA ROM."""
from __future__ import annotations

import bisect
import hashlib
import re
import struct
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

POINTER_CLASSES = {"table", "script", "literal", "data", "entry"}


@dataclass(frozen=True)
class Operation:
    offset: int
    expected: bytes
    replacement: bytes


@dataclass(frozen=True)
class InteriorReference:
    source: int
    target: int
    classification: str


def sha256(data: bytes | bytearray) -> str:
    return hashlib.sha256(data).hexdigest()


def offset(value: int | str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"Invalid offset: {value!r}")


def _digest(spec: Mapping, field: str, data: bytes | bytearray) -> None:
    expected = spec.get(field)
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError(f"{field} must be a lowercase SHA-256")
    if sha256(data) != expected:
        raise ValueError(f"{field} does not match")


def apply_operations(base: bytes, spec: Mapping, *, header_end: int = 0x200) -> tuple[bytes, tuple[Operation, ...]]:
    _digest(spec, "input_sha256", base)
    rows = spec["ops"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("ops must be a non-empty list")
    operations = []
    for row in rows:
        at = offset(row["offset"])
        old = bytes.fromhex(row["expected_hex"])
        new = bytes.fromhex(row["replace_hex"])
        if not old or len(old) != len(new) or old == new:
            raise ValueError(f"Expected a non-empty, changed in-place operation at {at:#x}")
        if at < max(header_end, 0xC0) or at + len(old) > len(base):
            raise ValueError(f"Operation outside the writable range at {at:#x}")
        if base[at:at + len(old)] != old:
            raise ValueError(f"Old bytes differ at {at:#x}")
        operations.append(Operation(at, old, new))
    operations.sort(key=lambda operation: operation.offset)
    patched = bytearray(base)
    previous_end = 0
    for operation in operations:
        if operation.offset < previous_end:
            raise ValueError(f"Overlapping operation at {operation.offset:#x}")
        previous_end = operation.offset + len(operation.expected)
        patched[operation.offset:previous_end] = operation.replacement
    _digest(spec, "output_sha256", patched)
    return bytes(patched), tuple(operations)


def operations_from_diff(base: bytes, patched: bytes, *, max_gap: int = 4) -> dict:
    """A SHA-pinned operation file that turns ``base`` into ``patched`` (same size).

    Runs of changed bytes become one operation each; runs separated by at most ``max_gap`` equal bytes are
    merged, so a rewritten string is one operation and not one per changed letter."""
    if len(base) != len(patched):
        raise ValueError("base and patched must have the same size")
    if max_gap < 0:
        raise ValueError("max_gap must be >= 0")
    runs: list[list[int]] = []
    chunk = 0x10000
    for start in range(0, len(base), chunk):
        if base[start:start + chunk] == patched[start:start + chunk]:
            continue  # most of a ROM is unchanged; compare it a chunk at a time
        for index in range(start, min(start + chunk, len(base))):
            if base[index] == patched[index]:
                continue
            if runs and index - runs[-1][1] <= max_gap:
                runs[-1][1] = index + 1
            else:
                runs.append([index, index + 1])
    ops = [{"offset": f"0x{start:X}", "expected_hex": base[start:end].hex(), "replace_hex": patched[start:end].hex()}
           for start, end in runs]
    return {"input_sha256": sha256(base), "output_sha256": sha256(patched), "ops": ops}


def pointer_words(rom: bytes | bytearray, rom_base: int = 0x08000000) -> Iterator[tuple[int, int]]:
    """Yield ``(site, target_offset)`` for every word at any alignment whose high byte is a ROM bank."""
    return _pointer_words(bytes(rom), rom_base)


def _pointer_words(rom: bytes, rom_base: int) -> Iterator[tuple[int, int]]:
    # A GBA little-endian ROM address is identified by its high byte. Scan all
    # alignments because script operands can start at any byte.
    first_bank = rom_base >> 24
    last_bank = (rom_base + len(rom) - 1) >> 24
    for match in re.finditer(rb"[" + bytes(range(first_bank, last_bank + 1)) + rb"]", rom):
        start = match.start() - 3
        if start >= 0:
            yield start, struct.unpack_from("<I", rom, start)[0] - rom_base


def interior_references(
    patched: bytes,
    operations: tuple[Operation, ...],
    reviewed: Mapping[tuple[int, int], str],
    *,
    rom_base: int = 0x08000000,
) -> list[InteriorReference]:
    if rom_base != 0x08000000 or not 0 < len(patched) <= 0x02000000:
        raise ValueError("Expected a GBA ROM mapped at 0x08000000 with at most 32 MiB")
    starts = [operation.offset for operation in operations]
    hits = []
    used = set()
    for source, target in _pointer_words(patched, rom_base):
        index = bisect.bisect_right(starts, target) - 1
        if index < 0 or target >= starts[index] + len(operations[index].replacement):
            continue
        pair = (source, target)
        classification = reviewed.get(pair, "unknown")
        if pair in reviewed:
            if classification not in POINTER_CLASSES:
                raise ValueError(f"Invalid pointer class: {classification}")
            if classification == "entry" and target != starts[index]:
                raise ValueError(f"Reviewed entry is not at the start of an operation: {pair!r}")
            used.add(pair)
        hits.append(InteriorReference(source, target, classification))
    if unused := reviewed.keys() - used:
        raise ValueError(f"Reviewed pointer no longer matches: {min(unused)!r}")
    return sorted(hits, key=lambda hit: (hit.source, hit.target))
