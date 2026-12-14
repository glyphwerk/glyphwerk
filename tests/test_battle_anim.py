"""Synthetic tests for glyphwerk.rom.battle_anim."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from glyphwerk.rom.battle_anim import (
    analyze_battle_anim,
    compile_battle_anim,
    disassemble_battle_anim,
    format_battle_anim,
    parse_battle_anim,
)
from glyphwerk.rom.battle_anim import main as anim_cli_main
from glyphwerk.rom.operations import apply_operations

CLEAN_ANIM_DSL = """\
@entry:
  loadspritegfx 0x2710
  monbg 0
  playse 0x008A
  createsprite 0x08200100, 2, [10, -20, 4]
  delay 12
  call @burst
  waitforvisualfinish
  clearmonbg 0
  unloadspritegfx 0x2710
  end

@burst:
  createvisualtask 0x08200200, 5, [3, 8]
  delay 8
  return
"""


def test_battle_anim_compile_disassemble_and_timeline_clean() -> None:
    base_rom = bytearray(b"\x00" * 0x400 + b"\xFF" * 0x1000)
    compiled = compile_battle_anim(CLEAN_ANIM_DSL, base_rom=base_rom)
    assert compiled.patched_rom is not None
    assert compiled.operations_spec is not None

    rebuilt, ops = apply_operations(bytes(base_rom), compiled.operations_spec)
    assert rebuilt == compiled.patched_rom
    assert len(ops) >= 1

    dis = disassemble_battle_anim(rebuilt, compiled.entry_offset)
    dsl_out = format_battle_anim(dis)
    assert "loadspritegfx 0x2710" in dsl_out
    assert "createsprite 0x08200100, 2, [10, -20, 4]" in dsl_out
    assert "unloadspritegfx 0x2710" in dsl_out

    recompiled = compile_battle_anim(dsl_out, base_offset=compiled.entry_offset)
    assert recompiled.payload == compiled.payload

    tl = analyze_battle_anim(dis)
    assert tl.min_frames == 20
    assert tl.sound_effects == (0x008A,)
    assert tl.loaded_gfx_tags == (0x2710,)
    assert tl.findings == ()


def test_battle_anim_linter_catches_leaks_and_missing_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    leaky_dsl = """\
@entry:
  loadspritegfx 0x2715
  monbg 1
  delay 5
"""
    prog = parse_battle_anim(leaky_dsl)
    tl = analyze_battle_anim(prog)
    codes = {f.code for f in tl.findings}
    assert "leaked_sprite_gfx" in codes
    assert "uncleared_monbg" in codes
    assert "missing_terminator" in codes

    f = tmp_path / "leaky.anim"
    f.write_text(leaky_dsl, encoding="utf-8")
    assert anim_cli_main([str(f)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["min_frames"] == 5
    assert len(out["findings"]) == 3


def test_handwritten_reference_bytes() -> None:
    # Handwritten Gen-3 battle animation bytes:
    # loadspritegfx 0x2710 -> 00 10 27
    # delay 10             -> 04 0A
    # playse 0x008A        -> 09 8A 00
    # unloadspritegfx 0x2710 -> 01 10 27
    # end                  -> 08
    expected = bytes.fromhex("00 10 27 04 0A 09 8A 00 01 10 27 08")
    dsl = """\
@entry:
  loadspritegfx 0x2710
  delay 10
  playse 0x008A
  unloadspritegfx 0x2710
  end
"""
    compiled = compile_battle_anim(dsl, base_offset=0x000100)
    assert compiled.payload == expected

    dis = disassemble_battle_anim(b"\x00" * 0x100 + expected, 0x100)
    tl = analyze_battle_anim(dis)
    assert tl.min_frames == 10
    assert tl.sound_effects == (0x008A,)
    assert tl.findings == ()


def test_cycle_detection_and_side_branch_missing_terminator() -> None:
    cyclic_dsl = """\
@entry:
  delay 4
  goto @loop

@loop:
  delay 2
  goto @entry
"""
    tl_cycle = analyze_battle_anim(parse_battle_anim(cyclic_dsl))
    codes = {f.code for f in tl_cycle.findings}
    assert "cycle" in codes
    assert "missing_terminator" in codes

    side_end_dsl = """\
@entry:
  call @sub
  delay 3

@sub:
  delay 2
  end
"""
    tl_side = analyze_battle_anim(parse_battle_anim(side_end_dsl))
    assert any(f.code == "missing_terminator" for f in tl_side.findings)
