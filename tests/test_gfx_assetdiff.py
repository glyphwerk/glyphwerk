"""Synthetic tests for the graphics diff between two ROM builds (no game bytes)."""
import struct

from glyphwerk.gfx.assetdiff import asset_map, compare, main
from glyphwerk.gfx.lz77 import compress_lz77

ROM_BASE = 0x08000000


def _rom() -> bytearray:
    return bytearray(0x1000)


def _stream(rom: bytearray, offset: int, raw: bytes) -> int:
    packed = compress_lz77(raw)
    rom[offset:offset + len(packed)] = packed
    return len(packed)


def _point(rom: bytearray, site: int, target: int) -> None:
    struct.pack_into("<I", rom, site, ROM_BASE + target)


def _pair(raw: bytes = b"\x01" * 32) -> tuple[bytearray, int, int]:
    rom = _rom()
    size = _stream(rom, 0x100, raw)
    _point(rom, 0x400, 0x100)
    return rom, 0x100, size


def test_identical_builds_report_only_identical_sites():
    rom, _target, _size = _pair()
    report = compare(rom, bytes(rom))
    assert report["ok"] is True
    assert report["counts"] == {"identical": 1, "moved": 0, "repainted": 0,
                                "rewritten": 0, "dropped": 0, "added": 0}
    assert report["streams"] == {"base": 1, "other": 1}
    assert report["payload_changed_streams"] == 0


def test_moved_stream_with_equal_payload_is_not_a_change():
    base, _target, _size = _pair()
    other = _rom()
    _stream(other, 0x200, b"\x01" * 32)
    _point(other, 0x400, 0x200)
    report = compare(base, other)
    assert report["ok"] is True
    assert report["counts"]["moved"] == 1
    assert report["samples"]["moved"] == [
        {"site": "0x400", "from": "0x100", "to": "0x200", "unpacked_bytes": 32}]
    assert report["payload_changed_streams"] == 0


def test_repainted_stream_is_fatal_in_strict_mode_until_declared():
    base, _target, _size = _pair()
    other = _rom()
    _stream(other, 0x200, b"\x02" * 32)
    _point(other, 0x400, 0x200)

    loose = compare(base, other)
    assert loose["ok"] is True
    assert loose["counts"]["repainted"] == 1
    assert loose["payload_changed_streams"] == 1

    strict = compare(base, other, strict=True)
    assert strict["ok"] is False
    assert strict["unexpected_changes"] == ["0x100"]

    declared = compare(base, other, strict=True, expect=[0x100])
    assert declared["ok"] is True
    assert declared["unexpected_changes"] == []
    assert declared["samples"]["repainted"][0]["declared"] is True


def test_in_place_change_passes_until_strict_and_undeclared():
    base, target, _size = _pair()
    other = bytearray(base)
    other[target:target + 0x100] = b"\x00" * 0x100
    _stream(other, target, b"\x03" * 32)

    loose = compare(base, other)
    assert loose["ok"] is True
    assert loose["counts"]["rewritten"] == 1
    assert loose["samples"]["rewritten"][0] == {
        "site": "0x400", "from": "0x100", "to": "0x100",
        "unpacked_bytes": 32, "declared": False}

    strict = compare(base, other, strict=True)
    assert strict["ok"] is False
    assert strict["unexpected_changes"] == ["0x100"]


def test_declared_in_place_change_passes_strict():
    base, target, _size = _pair()
    other = bytearray(base)
    other[target:target + 0x100] = b"\x00" * 0x100
    _stream(other, target, b"\x03" * 32)
    report = compare(base, other, strict=True, expect=[target])
    assert report["ok"] is True
    assert report["unexpected_changes"] == []
    assert report["samples"]["rewritten"][0]["declared"] is True


def test_dropped_pointer_fails_and_is_sampled():
    base, _target, _size = _pair()
    other = bytearray(base)
    struct.pack_into("<I", other, 0x400, 0)
    report = compare(base, other)
    assert report["ok"] is False
    assert report["counts"]["dropped"] == 1
    assert report["samples"]["dropped"][0]["to"] is None


def test_new_pointer_is_counted_but_not_fatal():
    base, _target, _size = _pair()
    other = bytearray(base)
    _stream(other, 0x300, b"\x04" * 32)
    _point(other, 0x404, 0x300)
    report = compare(base, other)
    assert report["ok"] is True
    assert report["counts"]["added"] == 1


def test_pointer_like_word_inside_a_compressed_stream_is_ignored():
    rom = _rom()
    fake = struct.pack("<I", ROM_BASE + 0x180)
    # stream at 0x100: header 0x100..0x103, then one flag byte and eight
    # literals per group -> literal data starts at 0x105, so raw[3:7] sits at
    # the 4-byte aligned 0x108 and reads as a pointer to the second stream.
    raw = bytearray(b"\x05" * 32)
    raw[3:7] = fake
    body = bytearray()
    for index in range(0, len(raw), 8):
        body.append(0x00)
        body += raw[index:index + 8]
    stream = bytes([0x10]) + len(raw).to_bytes(3, "little") + bytes(body)
    rom[0x100:0x100 + len(stream)] = stream
    _stream(rom, 0x180, b"\x06" * 32)
    _point(rom, 0x400, 0x100)
    _point(rom, 0x404, 0x180)

    sites = asset_map(rom)
    assert sorted(sites) == [0x400, 0x404]
    assert sites[0x400].offset == 0x100
    assert sites[0x404].offset == 0x180


def test_word_pointing_at_uncompressed_data_is_not_a_site():
    rom = _rom()
    rom[0x200:0x210] = b"plain text bytes"
    _point(rom, 0x400, 0x200)
    assert asset_map(rom) == {}


def test_cli_writes_report_and_sets_exit_code(tmp_path):
    base, _target, _size = _pair()
    other = bytearray(base)
    struct.pack_into("<I", other, 0x400, 0)
    base_path = tmp_path / "base.gba"
    other_path = tmp_path / "other.gba"
    out_path = tmp_path / "diff.json"
    base_path.write_bytes(base)
    other_path.write_bytes(other)

    assert main(["--base", str(base_path), "--other", str(other_path),
                 "--out", str(out_path), "--quiet"]) == 1
    assert main(["--base", str(base_path), "--other", str(other_path),
                 "--strict", "--quiet"]) == 1
    assert out_path.exists()
    assert '"dropped": 1' in out_path.read_text(encoding="utf-8")

    assert main(["--base", str(base_path), "--other", str(base_path), "--quiet"]) == 0

    repainted_path = tmp_path / "repainted.gba"
    repainted = bytearray(base)
    _stream(repainted, 0x100, b"\x07" * 32)
    repainted_path.write_bytes(repainted)
    assert main(["--base", str(base_path), "--other", str(repainted_path),
                 "--strict", "--quiet"]) == 1
    assert main(["--base", str(base_path), "--other", str(repainted_path),
                 "--strict", "--expect-change", "0x100", "--quiet"]) == 0
