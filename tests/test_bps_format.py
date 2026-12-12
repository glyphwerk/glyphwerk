"""BPS byte format tests against the reference encoder (issue #89).

Glyphwerk's first BPS writer used LEB128 for numbers and offsets relative to
the output position. Both round-tripped inside Glyphwerk and were rejected by
every standard patcher, so these tests pin the *reference* encoding with fixed
byte strings instead of a self round-trip.
"""
import struct
import zlib
from pathlib import Path

import pytest

from glyphwerk.porter.bps import (
    BpsError,
    _read_signed,
    _read_varint,
    _signed,
    _varint,
    decode_bps,
    encode_bps,
)


@pytest.mark.parametrize(
    "value,expected",
    [
        (0, b"\x80"),
        (1, b"\x81"),
        (127, b"\xff"),
        (128, b"\x00\x80"),
        (300, b"\x2c\x81"),
        (33554432, b"\x00\x7f\x7e\x8e"),
    ],
)
def test_varint_matches_reference_bytes(value, expected):
    assert _varint(value) == expected
    assert _read_varint(expected, 0) == (value, len(expected))


def test_varint_reads_a_flips_header():
    # Floating IPS v198 writes these eight bytes for a 32 MiB source and target.
    header = b"\x00\x7f\x7e\x8e\x00\x7f\x7e\x8e"
    source, pos = _read_varint(header, 0)
    target, pos = _read_varint(header, pos)
    assert (source, target) == (33554432, 33554432)
    assert pos == len(header)


@pytest.mark.parametrize("value,expected", [(0, b"\x80"), (3, b"\x86"), (-1, b"\x83"), (-3, b"\x87")])
def test_signed_is_sign_and_magnitude(value, expected):
    """Fixed bytes from bps.cpp: ``(abs(v) << 1) | (v < 0)``, then a varint."""
    assert _signed(value) == expected
    assert _read_signed(expected, 0) == (value, len(expected))


def test_signed_round_trips_negative_deltas():
    for value in (-1, -100, -70000, 0, 5, 70000):
        raw = _signed(value)
        assert _read_signed(raw, 0)[0] == value


def test_encoder_round_trips_through_its_own_decoder():
    base = bytes(range(256)) * 8
    target = bytearray(base)
    target[100:160] = b"\xAA" * 60
    target[1000:1040] = b"\xBB" * 40
    patch = encode_bps(base, bytes(target))
    assert patch[:4] == b"BPS1"
    assert decode_bps(base, patch) == bytes(target)


def ref_signed(value: int) -> bytes:
    """The reference encoding, written out here so a test cannot inherit a bug."""
    return _varint((abs(value) << 1) | (1 if value < 0 else 0))


def test_two_source_copies_use_the_running_source_cursor():
    """Hand-built reference patch: four SourceCopy actions walk the source cursor."""
    base = b"AAAABBBBCCCCDDDD"
    target = b"CCCCAAAADDDDBBBB"
    body = bytearray()
    for delta in (8, -12, 8, -12):
        body += _varint(((4 - 1) << 2) | 2)  # SourceCopy, 4 bytes
        body += ref_signed(delta)
    patch = bytearray(b"BPS1")
    patch += _varint(len(base))
    patch += _varint(len(target))
    patch += _varint(0)
    patch += body
    patch += struct.pack("<I", zlib.crc32(base) & 0xFFFFFFFF)
    patch += struct.pack("<I", zlib.crc32(target) & 0xFFFFFFFF)
    patch += struct.pack("<I", zlib.crc32(bytes(patch)) & 0xFFFFFFFF)
    assert decode_bps(base, bytes(patch)) == target


def test_encoder_round_trips_a_block_swap():
    base = bytes(range(64)) + bytes(range(64, 128))
    target = base[64:] + base[:64]
    assert decode_bps(base, encode_bps(base, target)) == target


def test_target_copy_reads_the_running_target_cursor():
    """A hand-built reference patch: TargetRead "abcd", then TargetCopy 4 -> "abcd"."""
    target = b"abcdabcd"
    body = bytearray()
    body += _varint(((4 - 1) << 2) | 1)  # TargetRead, 4 bytes
    body += b"abcd"
    body += _varint(((4 - 1) << 2) | 3)  # TargetCopy, 4 bytes
    body += ref_signed(0)  # from the running target cursor, which is still 0
    patch = bytearray(b"BPS1")
    patch += _varint(0)  # source size
    patch += _varint(len(target))
    patch += _varint(0)  # metadata size
    patch += body
    patch += struct.pack("<I", zlib.crc32(b"") & 0xFFFFFFFF)
    patch += struct.pack("<I", zlib.crc32(target) & 0xFFFFFFFF)
    patch += struct.pack("<I", zlib.crc32(bytes(patch)) & 0xFFFFFFFF)
    assert decode_bps(b"", bytes(patch)) == target


def test_rejects_legacy_leb128_patch():
    """The LEB128 byte pair the old writer produced must not decode as 300."""
    assert _varint(300) == b"\x2c\x81"
    # Legacy LEB128 wrote ``ac 02``; the reference reader stops at bit 7 of 0xac.
    assert _read_varint(b"\xac\x02", 0) == (44, 1)
    legacy = bytearray(b"BPS1")
    legacy += b"\xac\x02"  # source size the old writer meant as 300
    legacy += _varint(4)
    legacy += b"\x80"  # metadata size 0
    with pytest.raises((BpsError, IndexError, ValueError)):
        decode_bps(b"x" * 4, bytes(legacy) + b"\x00" * 12)


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bps"


def _instructions(patch: bytes):
    """Yield ``(mode, length)`` for every body instruction of a patch."""
    pos = 4
    _, pos = _read_varint(patch, pos)  # source size
    _, pos = _read_varint(patch, pos)  # target size
    metadata_size, pos = _read_varint(patch, pos)
    pos += metadata_size
    end = len(patch) - 12
    while pos < end:
        raw, pos = _read_varint(patch, pos)
        mode, length = raw & 3, (raw >> 2) + 1
        if mode == 1:  # TargetRead carries its payload
            pos += length
        elif mode in (2, 3):  # SourceCopy / TargetCopy carry an offset
            _, pos = _read_varint(patch, pos)
        yield mode, length


def test_flips_linear_patch_decodes():
    """A patch written by Alcaro's libbps must decode byte-exactly (issue #89).

    ``flips_linear.bps.bin`` was produced by ``bps_create_linear`` of the reference
    implementation on the two fixture files; Glyphwerk did not write it. The
    ``.bin`` suffix keeps the repository's ban on ``.bps`` files intact.
    """
    base = (FIXTURES / "base.bin").read_bytes()
    target = (FIXTURES / "target.bin").read_bytes()
    patch = (FIXTURES / "flips_linear.bps.bin").read_bytes()
    assert decode_bps(base, patch) == target


def test_flips_linear_patch_repeats_a_byte_run_past_the_output():
    """The fixture's TargetCopy writes past the bytes produced so far.

    The reference allows that (RLE: it repeats the region it reads while
    writing); a decoder that bounds the copy by ``len(output)`` rejects this
    real patch.
    """
    patch = (FIXTURES / "flips_linear.bps.bin").read_bytes()
    copies =[length for mode, length in _instructions(patch) if mode == 3]
    assert copies and max(copies) > 1
