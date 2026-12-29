"""Unit tests for glyphwerk.gates.code_pointers."""
import struct

from glyphwerk.gates import (
    check_code_pointers,
    restore_code_pointers,
)

ROM_BASE = 0x08000000


def test_clean_aligned_pointer_and_text_changes_pass():
    base = bytearray(b"\x00" * 0x100)
    # Aligned pointer at 0x20
    struct.pack_into("<I", base, 0x20, ROM_BASE + 0x400)
    # In-place text bytes at 0x40
    base[0x40:0x44] = b"ABCD"

    patched = bytearray(base)
    struct.pack_into("<I", patched, 0x20, ROM_BASE + 0x900)
    patched[0x40:0x44] = b"WXYZ"

    report = check_code_pointers(base, patched, code_end=0x80)
    assert report.ok
    assert report.aligned_pointers_changed == 1
    assert report.text_words_changed == 1
    assert report.allowed_patches_skipped == 0
    assert report.findings == []


def test_unaligned_rewritten_pointer_is_flagged_and_restorable():
    base = bytearray(b"\x00" * 0x100)
    # Unaligned instruction bytes that happen to decode as a ROM pointer
    off = 0x32
    struct.pack_into("<I", base, off, ROM_BASE + 0x123456)
    patched = bytearray(base)
    struct.pack_into("<I", patched, off, ROM_BASE + 0x987654)

    report = check_code_pointers(base, patched, code_end=0x80)
    assert not report.ok
    assert len(report.findings) == 1
    assert report.findings[0].offset == off
    assert report.findings[0].base_bytes == bytes(base[off : off + 4])
    assert report.findings[0].patched_bytes == bytes(patched[off : off + 4])

    # Restoring flagged words returns the ROM to clean state
    repaired = restore_code_pointers(base, patched, report.findings)
    assert check_code_pointers(base, repaired, code_end=0x80).ok
    assert repaired[off : off + 4] == base[off : off + 4]


def test_allowed_patch_skips_only_exact_match():
    base = bytearray(b"\x00" * 0x100)
    off = 0x52
    struct.pack_into("<I", base, off, ROM_BASE + 0x1020B8)
    patched = bytearray(base)
    # Simulate a deliberate 2-byte movs immediate edit at offset 0x52
    patched[0x52:0x54] = bytes.fromhex("e120")
    # Ensure patched word still looks like a ROM pointer
    assert struct.unpack_from("<I", patched, off)[0] >= ROM_BASE

    # Without allowlist -> flagged
    assert not check_code_pointers(base, patched, code_end=0x80).ok

    # With exact allowlist -> skipped
    ok_report = check_code_pointers(
        base,
        patched,
        code_end=0x80,
        allowed_patches={0x52: bytes.fromhex("e120")},
    )
    assert ok_report.ok
    assert ok_report.allowed_patches_skipped == 1

    # Wrong expected bytes -> still flagged
    bad_report = check_code_pointers(
        base,
        patched,
        code_end=0x80,
        allowed_patches={0x52: bytes.fromhex("b820")},
    )
    assert not bad_report.ok

    # Extra unexpected byte modified inside the same 4-byte word -> still flagged
    extra = bytearray(patched)
    extra[0x54] ^= 0x01
    extra_report = check_code_pointers(
        base,
        extra,
        code_end=0x80,
        allowed_patches={0x52: bytes.fromhex("e120")},
    )
    assert not extra_report.ok


def test_changes_outside_code_region_are_ignored():
    base = bytearray(b"\x00" * 0x100)
    struct.pack_into("<I", base, 0x91, ROM_BASE + 0x111111)
    patched = bytearray(base)
    struct.pack_into("<I", patched, 0x91, ROM_BASE + 0x222222)

    assert check_code_pointers(base, patched, code_end=0x80).ok
    assert not check_code_pointers(base, patched, code_end=0x100).ok


def _aligned_change(offset=0x40):
    base = bytearray(0x100)
    struct.pack_into("<I", base, offset, 0x08C08D98)
    patched = bytearray(base)
    struct.pack_into("<I", patched, offset, 0x0906FEDF)
    return base, patched


def test_aligned_word_without_a_load_is_reported_and_restorable():
    base, patched = _aligned_change()
    assert check_code_pointers(base, patched).ok
    report = check_code_pointers(base, patched, require_literal_load=True)
    assert [f.offset for f in report.findings] == [0x40]
    assert report.aligned_pointers_changed == 0
    assert restore_code_pointers(base, patched, report.findings) == bytes(base)


def test_aligned_word_read_by_thumb_or_arm_load_is_a_pointer():
    base, patched = _aligned_change()
    for rom in (base, patched):
        struct.pack_into("<H", rom, 0x32, 0x4903)  # ldr r1, [pc, #12]
    report = check_code_pointers(base, patched, require_literal_load=True)
    assert report.ok and report.aligned_pointers_changed == 1

    for load, at in ((0xE59F1008, 0x30), (0xE51F1018, 0x50)):  # forwards, backwards
        base, patched = _aligned_change()
        for rom in (base, patched):
            struct.pack_into("<I", rom, at, load)
        assert check_code_pointers(base, patched, require_literal_load=True).ok


def test_known_aligned_table_can_be_allowed():
    base, patched = _aligned_change()
    allowed = {0x40: bytes(patched[0x40:0x44])}
    report = check_code_pointers(base, patched, require_literal_load=True, allowed_patches=allowed)
    assert report.ok and report.allowed_patches_skipped == 1
