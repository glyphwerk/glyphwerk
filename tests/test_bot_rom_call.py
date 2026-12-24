"""Tests for the Thumb routine caller and the choice learner (hand-assembled code, no game data)."""
from __future__ import annotations

import struct

import pytest

from glyphwerk.bot.choices import ChoiceLearner
from glyphwerk.bot.rom_call import ROM_BASE, RomCall, RomCallError


def rom(*halfwords: int, literals: tuple[int, ...] = ()) -> bytes:
    code = struct.pack(f"<{len(halfwords)}H", *halfwords)
    code += b"\0" * (-len(code) % 4)
    return code + struct.pack(f"<{len(literals)}I", *literals)


def no_ram(addr: int) -> int:
    raise AssertionError(f"unexpected RAM read 0x{addr:08X}")


def test_returns_value_and_counts_steps() -> None:
    result = RomCall(rom(0x202A, 0x4770), no_ram).call(ROM_BASE | 1)  # movs r0,#42; bx lr
    assert (result.r0, result.steps) == (42, 2)


def test_reads_live_ram_and_keeps_stores_private() -> None:
    ram = {0x02000000: 5}
    # push {r4,lr}; ldr r4,=0x02000000; ldrb r1,[r4]; adds r1,#1; strb r1,[r4]; ldrb r2,[r4]; strh r2,[r0]; pop {r4,pc}
    code = rom(0xB510, 0x4C03, 0x7821, 0x3101, 0x7021, 0x7822, 0x8002, 0xBD10, literals=(0x02000000,))
    call = RomCall(code, ram.__getitem__)
    result = call.call(ROM_BASE, call.scratch)
    assert result.read(call.scratch, 2) == 6
    assert result.read(call.scratch, 4) is None
    assert ram == {0x02000000: 5}
    assert call.call(ROM_BASE, call.scratch).read(call.scratch, 2) == 6  # overlay starts empty again


@pytest.mark.parametrize(("value", "expected"), [(1, 0), (2, 7), (86, 7), (87, 0), (0, 0)])
def test_unsigned_range_check(value: int, expected: int) -> None:
    # subs r0,#2; cmp r0,#0x54; bls +2; movs r0,#0; bx lr; movs r0,#7; bx lr
    code = rom(0x3802, 0x2854, 0xD901, 0x2000, 0x4770, 0x2007, 0x4770)
    assert RomCall(code, no_ram).call(ROM_BASE, value).r0 == expected


@pytest.mark.parametrize(("a", "b", "less"), [(1, 2, 1), (2, 1, 0), (-1, 1, 1), (-0x80000000, 0x7FFFFFFF, 1), (3, 3, 0)])
def test_signed_compare(a: int, b: int, less: int) -> None:
    # cmp r0,r1; blt +2; movs r0,#0; bx lr; movs r0,#1; bx lr
    code = rom(0x4288, 0xDB01, 0x2000, 0x4770, 0x2001, 0x4770)
    assert RomCall(code, no_ram).call(ROM_BASE, a, b).r0 == less


def test_nested_call_with_bl() -> None:
    # push {lr}; bl f; adds r0,#1; pop {pc}; f: lsls r0,r0,#1; bx lr
    code = rom(0xB500, 0xF000, 0xF802, 0x3001, 0xBD00, 0x0040, 0x4770)
    assert RomCall(code, no_ram).call(ROM_BASE, 20).r0 == 41


def test_sign_extension_and_register_shift() -> None:
    # movs r1,#0; ldrsb r0,[r0,r1]; movs r1,#4; asrs r0,r1; bx lr
    code = rom(0x2100, 0x5640, 0x2104, 0x4108, 0x4770)
    assert RomCall(code, {0x03000010: 0x80}.__getitem__).call(ROM_BASE, 0x03000010).r0 == 0xFFFFFFF8


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (rom(0xDF05), "unsupported opcode"),  # swi
        (rom(0xE7FE), "no return"),  # b .
        (rom(0x2000, 0x4700), "ARM code"),  # bx to an even address
        (rom(0x2000, 0x6800), "read outside"),  # ldr from the BIOS area
    ],
)
def test_fails_closed(code: bytes, message: str) -> None:
    with pytest.raises(RomCallError, match=message):
        RomCall(code, no_ram).call(ROM_BASE, max_steps=50)


def test_too_many_arguments() -> None:
    with pytest.raises(ValueError):
        RomCall(b"", no_ram).call(ROM_BASE, 1, 2, 3, 4, 5)


def test_learner_tries_everything_then_keeps_progress() -> None:
    learner = ChoiceLearner()
    assert learner.choose("q", 2) == 0
    learner.record("q", 0, new_texts=9)
    assert learner.choose("q", 2) == 1
    learner.record("q", 1, progress=True)
    assert learner.choose("q", 2) == 1


def test_learner_prefers_new_text_without_progress() -> None:
    learner = ChoiceLearner()
    for answer, texts in enumerate((1, 6, 0)):
        learner.record("q", answer, new_texts=texts)
    assert learner.choose("q", 3) == 1


def test_learner_merge_and_json_roundtrip() -> None:
    a, b = ChoiceLearner(), ChoiceLearner()
    a.record("q", 0, new_texts=2)
    b.record("q", 0, new_texts=1, progress=True)
    b.record("p", 1)
    a.merge(b)
    assert a.to_json() == {"p": {"1": [1, 0, 0]}, "q": {"0": [2, 3, 1]}}
    assert ChoiceLearner.from_json(a.to_json()) == a


def test_learner_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        ChoiceLearner().choose("q", 0)
    with pytest.raises(ValueError):
        ChoiceLearner().record("q", -1)
