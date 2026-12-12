"""BPS patches: pure-Python create/apply, plus an optional external Flips wrapper.

Glyphwerk never bundles GPLv3 binaries. :func:`create_bps` and :func:`apply_bps`
work out of the box; the old ``--flips-bin`` path stays available for teams that
already have Floating IPS installed and want its smoother suffix-array patches.

The pure-Python writer is deliberately simple and deterministic: every stretch
that is identical to the source at the same offset becomes a ``SourceRead`` and
everything else becomes a literal ``TargetRead`` run (with a bounded
``SourceCopy`` attempt for moved blocks). It is a correct, dependency-free
encoder, not a byte-optimal one.

Patches written by Glyphwerk before #89 (6 to 12 December 2026) use LEB128
numbers; no other patcher can read them. :func:`decode_bps` still reads them,
with a :class:`LegacyBpsWarning`, and :func:`convert_legacy_bps` rewrites one
as a standard patch for the same base and target.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import warnings
import zlib
from pathlib import Path

MAGIC = b"BPS1"
SOURCE_READ = 0
TARGET_READ = 1
SOURCE_COPY = 2
TARGET_COPY = 3


class BpsError(ValueError):
    """A malformed patch, a checksum mismatch or an unsupported input."""


class LegacyBpsWarning(UserWarning):
    """The patch was written by Glyphwerk before #89: Glyphwerk reads it, other patchers cannot."""


LEGACY_NOTE = ("this patch was written by Glyphwerk before #89 (LEB128 numbers): Glyphwerk applies it, "
               "but Floating IPS, beat and browser patchers cannot. 'glyphwerk bps convert' writes a "
               "standard patch for the same ROMs")


# BPS does not use LEB128. The reference encoder marks the *last* byte with bit
# 7 and subtracts one from the remaining value after every byte; the decoder
# mirrors that by adding ``1 << shift`` before the next read. LEB128 happens to
# round-trip inside Glyphwerk (writer and reader shared the deviation) but no
# standard patcher (Flips, beat, ...) can read such a patch, and Glyphwerk could
# not read theirs - see issue #89.


def _varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("BPS varint must not be negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value == 0:
            out.append(0x80 | byte)
            return bytes(out)
        out.append(byte)
        value -= 1


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 1
    while True:
        if pos >= len(data):
            raise BpsError("truncated varint")
        byte = data[pos]
        pos += 1
        value += (byte & 0x7F) * shift
        if byte & 0x80:
            return value, pos
        shift <<= 7
        value += shift
        if shift > 1 << 63:
            raise BpsError("varint is too long")


def _signed(value: int) -> bytes:
    """Sign and magnitude, as bps.cpp writes a relative offset.

    The reference encoder uses ``(abs(offset) << 1) | (offset < 0)``, not
    zigzag: -1 becomes 3 (bytes ``83``), -3 becomes 7 (``87``). A zigzag
    encoder round-trips against itself but every standard patcher - and
    Glyphwerk's own ``web/patcher.js`` - reads the low bit as the sign.
    """
    return _varint((abs(value) << 1) | (1 if value < 0 else 0))


def _read_signed(data: bytes, pos: int, read=None) -> tuple[int, int]:
    raw, pos = (read or _read_varint)(data, pos)
    magnitude = raw >> 1
    return (-magnitude if raw & 1 else magnitude), pos


def _read_leb128(data: bytes, pos: int) -> tuple[int, int]:
    """The number encoding of Glyphwerk's writer before #89: plain LEB128 (bit 7 means *more* bytes follow)."""
    value = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise BpsError("truncated varint")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise BpsError("varint is too long")


def _equal_run(base: bytes, target: bytes, start: int) -> int:
    """Length of the run where ``base`` and ``target`` are equal at the same offset."""
    n = min(len(base), len(target))
    if start >= n or base[start] != target[start]:
        return 0
    end = start
    step = 4096
    while end < n:
        size = min(step, n - end)
        if base[end : end + size] != target[end : end + size]:
            lo, hi = 0, size
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if base[end : end + mid] == target[end : end + mid]:
                    lo = mid
                else:
                    hi = mid - 1
            first = end + lo
            while first < n and base[first] == target[first]:
                first += 1
            return first - start
        end += size
        step = min(step * 2, 65536)
    return n - start


def _chunks(base: bytes, target: bytes) -> list[tuple[str, int, int]]:
    """Split ``target`` into ``("src"|"lit", start, end)`` chunks.

    A run of at least eight identical bytes at the same offset becomes a
    ``src`` chunk; everything else is literal. Short equal runs stay literal
    because two action headers cost more than a few copied bytes.
    """
    plan: list[tuple[str, int, int]] = []
    n = min(len(base), len(target))
    pos = 0
    while pos < n:
        run = _equal_run(base, target, pos)
        if run >= 8:
            plan.append(("src", pos, pos + run))
            pos += run
            continue
        start = pos
        pos += 1
        while pos < n:
            run = _equal_run(base, target, pos)
            if run >= 8:
                break
            pos += 1
        plan.append(("lit", start, pos))
    if len(target) > n:
        plan.append(("lit", n, len(target)))
    return plan


def encode_bps(
    base: bytes,
    target: bytes,
    *,
    metadata: bytes = b"",
    source_copy_probe: int = 32,
    source_copy_window: int = 1 << 20,
) -> bytes:
    """Return a BPS patch that turns ``base`` into ``target``.

    ``source_copy_probe`` is the minimum literal block length tried as a moved
    block; set it to ``0`` to disable the (bounded) ``SourceCopy`` heuristic.
    """
    if not base and not target:
        raise ValueError("refusing to encode an empty patch")
    out = bytearray(MAGIC)
    out += _varint(len(base))
    out += _varint(len(target))
    out += _varint(len(metadata))
    out += metadata

    def emit(kind: int, length: int) -> None:
        out.extend(_varint(((length - 1) << 2) | kind))

    # SourceCopy moves a *running* cursor, not an offset relative to the output
    # position. The delta is always measured from where the previous copy left
    # the cursor, otherwise a second moved block points at the wrong place.
    source_relative = 0
    for kind, start, end in _chunks(base, target):
        if kind == "src":
            emit(SOURCE_READ, end - start)
            continue
        chunk = target[start:end]
        if source_copy_probe and len(chunk) >= source_copy_probe:
            found = base.find(chunk, max(0, start - source_copy_window),
                              min(len(base), end + source_copy_window))
            if found >= 0:
                emit(SOURCE_COPY, len(chunk))
                out.extend(_signed(found - source_relative))
                source_relative = found + len(chunk)
                continue
        emit(TARGET_READ, len(chunk))
        out += chunk

    out += struct.pack("<I", zlib.crc32(base) & 0xFFFFFFFF)
    out += struct.pack("<I", zlib.crc32(target) & 0xFFFFFFFF)
    out += struct.pack("<I", zlib.crc32(bytes(out)) & 0xFFFFFFFF)
    return bytes(out)


def decode_bps(base: bytes, patch: bytes, *, legacy: bool = True) -> bytes:
    """Apply a BPS patch in memory and verify every CRC it carries.

    With ``legacy`` (the default) a patch from Glyphwerk's writer before #89 is
    still applied, with a :class:`LegacyBpsWarning`; the CRCs decide, so a
    damaged standard patch is never mistaken for one. Release checks pass
    ``legacy=False``: a patch that is shipped must be readable everywhere.
    """
    try:
        return _decode(base, patch, legacy=False)[0]
    except BpsError as err:
        if not legacy:
            raise
        try:
            output = _decode(base, patch, legacy=True)[0]
        except BpsError as old:
            # Both readings failed (wrong ROM, damaged patch): report the reading the patch is
            # really written in, so an old patch does not show sizes read in the wrong format.
            if _well_formed(patch, _read_leb128) and not _well_formed(patch, _read_varint):
                raise BpsError(f"{old} (patch in the pre-#89 Glyphwerk format)") from None
            raise err from None
    warnings.warn(LEGACY_NOTE, LegacyBpsWarning, stacklevel=2)
    return output


def _well_formed(patch: bytes, read) -> bool:
    """Whether ``patch`` parses in this number format without any ROM: the actions end exactly
    at the checksums and add up to the target size. In the wrong format that practically never holds."""
    try:
        if patch[:4] != MAGIC:
            return False
        _, pos = read(patch, 4)
        target_size, pos = read(patch, pos)
        metadata_size, pos = read(patch, pos)
        pos += metadata_size
        end = len(patch) - 12
        total = 0
        while pos < end:
            raw, pos = read(patch, pos)
            length = (raw >> 2) + 1
            if raw & 3 == TARGET_READ:
                pos += length
            elif raw & 3 in (SOURCE_COPY, TARGET_COPY):
                _, pos = read(patch, pos)
            total += length
            if total > target_size:
                return False
        return pos == end and total == target_size
    except BpsError:
        return False


def is_legacy_bps(base: bytes, patch: bytes) -> bool:
    """True when ``patch`` is a complete, CRC-correct patch for ``base`` in the pre-#89 Glyphwerk format."""
    try:
        _decode(base, patch, legacy=True)
    except BpsError:
        return False
    return True


def convert_legacy_bps(base: bytes, patch: bytes) -> bytes:
    """Rewrite a pre-#89 Glyphwerk patch as a standard BPS patch: same base, same target, same metadata."""
    target, metadata = _decode(base, patch, legacy=True)
    fresh = encode_bps(base, target, metadata=metadata)
    if _decode(base, fresh, legacy=False)[0] != target:
        raise BpsError("the rewritten patch does not reproduce the target")
    return fresh


def _decode(base: bytes, patch: bytes, *, legacy: bool) -> tuple[bytes, bytes]:
    """Output and metadata of ``patch``; ``legacy`` reads the pre-#89 Glyphwerk format."""
    read = _read_leb128 if legacy else _read_varint
    if len(patch) < 4 + 12 + 4 or patch[:4] != MAGIC:
        raise BpsError("not a BPS patch")
    source_size, pos = read(patch, 4)
    target_size, pos = read(patch, pos)
    metadata_size, pos = read(patch, pos)
    metadata = patch[pos : pos + metadata_size]
    pos += metadata_size
    if source_size != len(base):
        raise BpsError(f"source size mismatch: patch wants {source_size}, got {len(base)}")

    expected_source_crc, expected_target_crc, expected_patch_crc = struct.unpack_from("<III", patch, len(patch) - 12)
    if zlib.crc32(base) & 0xFFFFFFFF != expected_source_crc:
        raise BpsError("source CRC32 does not match the patch")
    if zlib.crc32(patch[:-4]) & 0xFFFFFFFF != expected_patch_crc:
        raise BpsError("patch CRC32 is corrupt")

    output = bytearray()
    source_offset = 0
    target_offset = 0
    body_end = len(patch) - 12
    while pos < body_end:
        raw, pos = read(patch, pos)
        length = (raw >> 2) + 1
        mode = raw & 3
        if mode == SOURCE_READ:
            start = len(output)
            chunk = base[start : start + length]
            if len(chunk) != length:
                raise BpsError("SourceRead past the end of the source")
            output += chunk
        elif mode == TARGET_READ:
            chunk = patch[pos : pos + length]
            if len(chunk) != length:
                raise BpsError("truncated TargetRead")
            output += chunk
            pos += length
        elif mode == SOURCE_COPY:
            delta, pos = _read_signed(patch, pos, read)
            source_offset += delta
            if source_offset < 0:  # a negative slice start would wrap around to the end of the source
                raise BpsError("SourceCopy before the start of the source")
            chunk = base[source_offset : source_offset + length]
            if len(chunk) != length:
                raise BpsError("SourceCopy past the end of the source")
            output += chunk
            source_offset += length
        else:
            delta, pos = _read_signed(patch, pos, read)
            # the pre-#89 reader took the offset from the end of the output, not from a running cursor
            # (its writer never emitted a TargetCopy, so no such patch is known to exist)
            target_offset = len(output) + delta if legacy else target_offset + delta
            start = target_offset
            if start < 0 or start >= len(output):
                raise BpsError("TargetCopy before the start of the output")
            # A TargetCopy may read past the bytes written so far (RLE): it
            # repeats the region it reads while writing, so only the target
            # size bounds the end of the copy - the reference checks
            # ``outreadat + length > outend``, not the current output length.
            if start + length > target_size:
                raise BpsError("TargetCopy past the end of the output")
            # Byte-wise on purpose: copies may overlap the region being written.
            for index in range(length):
                output.append(output[start + index])
            target_offset += length
        if len(output) > target_size:
            raise BpsError("patch produced more bytes than the target size")

    if len(output) != target_size:
        raise BpsError(f"target size mismatch: patch says {target_size}, produced {len(output)}")
    if zlib.crc32(output) & 0xFFFFFFFF != expected_target_crc:
        raise BpsError("target CRC32 does not match the produced ROM")
    return bytes(output), metadata


# ---------------------------------------------------------------------------
# External Flips wrapper (unchanged behaviour, no bundled binary)
# ---------------------------------------------------------------------------


def find_flips(explicit: str | Path | None = None) -> Path:
    """Locate an externally installed ``flips`` executable."""
    if explicit is not None:
        p = Path(explicit)
        if p.is_file():
            return p
        raise FileNotFoundError(f"Configured flips binary not found: {p}")
    for candidate in ("flips", "flips.exe"):
        found = shutil.which(candidate)
        if found:
            return Path(found)
    raise FileNotFoundError(
        "External 'flips' binary not found on PATH. Install Floating IPS separately "
        "(https://github.com/Alcaro/Flips) or use the built-in pure-Python encoder."
    )


def create_bps(
    base_rom: str | Path,
    patched_rom: str | Path,
    out_bps: str | Path,
    *,
    flips_bin: str | Path | None = None,
    metadata: bytes = b"",
) -> Path:
    """Create a BPS patch, with Flips when configured and pure Python otherwise."""
    out = Path(out_bps)
    out.parent.mkdir(parents=True, exist_ok=True)
    if flips_bin is not None:
        exe = find_flips(flips_bin)
        subprocess.run(
            [str(exe), "--create", "--bps", str(base_rom), str(patched_rom), str(out)],
            check=True,
        )
        return out
    out.write_bytes(encode_bps(Path(base_rom).read_bytes(), Path(patched_rom).read_bytes(), metadata=metadata))
    return out


def apply_bps(
    base_rom: str | Path,
    patch_bps: str | Path,
    out_rom: str | Path,
    *,
    flips_bin: str | Path | None = None,
) -> Path:
    """Apply a BPS patch, with Flips when configured and pure Python otherwise."""
    out = Path(out_rom)
    out.parent.mkdir(parents=True, exist_ok=True)
    if flips_bin is not None:
        exe = find_flips(flips_bin)
        subprocess.run(
            [str(exe), "--apply", str(patch_bps), str(base_rom), str(out)],
            check=True,
        )
        return out
    out.write_bytes(decode_bps(Path(base_rom).read_bytes(), Path(patch_bps).read_bytes()))
    return out
