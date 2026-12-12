"""Patches from Glyphwerk's writer before #89 (LEB128 numbers) still apply, and convert to standard BPS.

The old writer shipped from 6 to 12 December 2026; patches built with it exist in the wild. No other
patcher reads them, so Glyphwerk keeps a reader for them, says so, and can rewrite them.
"""
import struct
import warnings
import zlib

import pytest

from glyphwerk import release
from glyphwerk.cli import main
from glyphwerk.porter.bps import (
    BpsError,
    LegacyBpsWarning,
    _read_varint,
    _signed,
    _varint,
    convert_legacy_bps,
    decode_bps,
    encode_bps,
    is_legacy_bps,
)

BASE = bytes(range(256)) * 2
LIT = b"Glyphwerk" * 20  # 180 bytes: the action header needs two LEB128 bytes
TARGET = BASE[:100] + LIT + BASE[400:450] + BASE[0:20] + BASE[350:512]
META = b'{"name":"Probe","version":"1.0.12"}'


def _leb(value: int) -> bytes:
    """The old writer's numbers: LEB128, bit 7 set while more bytes follow."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value == 0:
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def _legacy(base: bytes = BASE, target: bytes = TARGET, meta: bytes = META) -> bytes:
    """What the pre-#89 writer produced for TARGET: SourceRead, TargetRead and two SourceCopy actions."""
    body = bytearray()
    body += _leb((100 - 1) << 2 | 0)  # SourceRead 100
    body += _leb((len(LIT) - 1) << 2 | 1) + LIT  # TargetRead
    body += _leb((50 - 1) << 2 | 2) + _leb(400 << 1)  # SourceCopy 50 from +400
    body += _leb((20 - 1) << 2 | 2) + _leb(450 << 1 | 1)  # SourceCopy 20 from -450 (cursor stood at 450)
    body += _leb((162 - 1) << 2 | 0)  # SourceRead 162
    patch = b"BPS1" + _leb(len(base)) + _leb(len(target)) + _leb(len(meta)) + meta + bytes(body)
    patch += struct.pack("<II", _crc(base), _crc(target))
    return patch + struct.pack("<I", _crc(patch))


def test_a_legacy_patch_still_applies_with_a_warning():
    with pytest.warns(LegacyBpsWarning, match="convert"):
        assert decode_bps(BASE, _legacy()) == TARGET


def test_strict_reading_refuses_a_legacy_patch():
    with pytest.raises(BpsError):
        decode_bps(BASE, _legacy(), legacy=False)


def test_standard_patches_never_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert decode_bps(BASE, encode_bps(BASE, TARGET)) == TARGET


def test_is_legacy_only_for_a_complete_legacy_patch_of_this_base():
    assert is_legacy_bps(BASE, _legacy())
    assert not is_legacy_bps(BASE, encode_bps(BASE, TARGET))
    assert not is_legacy_bps(BASE[::-1], _legacy())  # another ROM: the source CRC differs


def test_a_damaged_legacy_patch_names_the_real_fault():
    patch = bytearray(_legacy())
    start = patch.index(LIT)
    patch[start] ^= 0xFF  # one wrong byte in the literal run
    patch[-4:] = struct.pack("<I", _crc(bytes(patch[:-4])))
    with pytest.raises(BpsError, match=r"target CRC32 .*pre-#89"):
        decode_bps(BASE, bytes(patch))


def test_a_legacy_patch_on_the_wrong_rom_says_so():
    other = BASE[:-1] + b"\x00"  # same size, other bytes
    with pytest.raises(BpsError, match=r"source CRC32 .*pre-#89"):
        decode_bps(other, _legacy())
    with pytest.raises(BpsError, match=r"source size mismatch: patch wants 512, got 100 .*pre-#89"):
        decode_bps(BASE[:100], _legacy())


def test_a_standard_patch_on_the_wrong_rom_keeps_its_error():
    with pytest.raises(BpsError, match=r"source size mismatch: patch wants 512, got 100$"):
        decode_bps(BASE[:100], encode_bps(BASE, TARGET))


def test_convert_writes_a_standard_patch_with_the_same_metadata():
    fresh = convert_legacy_bps(BASE, _legacy())
    assert decode_bps(BASE, fresh, legacy=False) == TARGET
    assert not is_legacy_bps(BASE, fresh)
    pos = 4
    for _ in range(2):
        _, pos = _read_varint(fresh, pos)
    size, pos = _read_varint(fresh, pos)
    assert fresh[pos : pos + size] == META


def test_convert_refuses_a_standard_patch():
    with pytest.raises(BpsError):
        convert_legacy_bps(BASE, encode_bps(BASE, TARGET))


def test_source_copy_before_the_start_is_an_error():
    """A negative cursor used to slice from the end of the source; now it is refused."""
    body = _varint((4 - 1) << 2 | 2) + _signed(-1)
    target = BASE[-1:] + BASE[:3]
    patch = b"BPS1" + _varint(len(BASE)) + _varint(len(target)) + _varint(0) + body
    patch += struct.pack("<II", _crc(BASE), _crc(target))
    patch += struct.pack("<I", _crc(patch))
    with pytest.raises(BpsError, match="before the start"):
        decode_bps(BASE, patch)


def test_release_check_names_the_old_format(tmp_path):
    (tmp_path / "base.bin").write_bytes(BASE)
    (tmp_path / "alt.bps.bin").write_bytes(_legacy())
    report = release.verify_release(tmp_path / "base.bin", tmp_path / "alt.bps.bin")
    assert report["ok"] is False and "before #89" in report["error"]


def test_cli_convert_and_apply(tmp_path, capsys):
    (tmp_path / "base.bin").write_bytes(BASE)
    (tmp_path / "alt.bps.bin").write_bytes(_legacy())
    assert main(["bps", "apply", str(tmp_path / "base.bin"), str(tmp_path / "alt.bps.bin"),
                 str(tmp_path / "out.bin")]) == 0
    assert (tmp_path / "out.bin").read_bytes() == TARGET
    assert "note: " in capsys.readouterr().err
    assert main(["bps", "convert", str(tmp_path / "base.bin"), str(tmp_path / "alt.bps.bin"),
                 str(tmp_path / "neu" / "std.bps.bin")]) == 0
    assert decode_bps(BASE, (tmp_path / "neu" / "std.bps.bin").read_bytes(), legacy=False) == TARGET
    # converting a standard patch is refused, nothing is written
    assert main(["bps", "convert", str(tmp_path / "base.bin"), str(tmp_path / "neu" / "std.bps.bin"),
                 str(tmp_path / "zweimal.bps.bin")]) == 1
    assert not (tmp_path / "zweimal.bps.bin").exists()
