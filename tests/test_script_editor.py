"""Synthetic unit and round-trip tests for glyphwerk.script."""
from __future__ import annotations

from pathlib import Path

import pytest

from glyphwerk.rom.operations import apply_operations
from glyphwerk.script import (
    OpcodeSpec,
    ScriptCompileError,
    apply_chat_edits,
    build_chat_graph,
    chat_to_dict,
    compile_script,
    decompile_script,
    format_script,
    parse_script,
    render_chat_markdown,
)
from glyphwerk.script.__main__ import main as script_cli_main

SAMPLE_DSL = """\
@entry:
  lock
  faceplayer
  if flag(0x0100) == 1 goto @already_done
  say "Hello traveler!\\nTake a Potion?" (kind=yesno)
  if last_result == 1 goto @accept
  say "Maybe next time." (kind=npc)
  release
  end

@accept:
  move 0x0001, [exclamation, face_down] wait
  giveitem 0x000D, 2, obtain_item
  setflag 0x0100
  say "Here you go!" (kind=npc)
  release
  end

@already_done:
  if var(0x4050) >= 3 call @bonus_note
  say "Good luck out there!" (kind=npc)
  release
  end

@bonus_note:
  bufferstring 0, "Star Badge"
  say "Your badge shines!" (kind=npc)
  return
"""


def _make_synthetic_rom(size: int = 0x4000) -> bytearray:
    rom = bytearray(b"\x00" * 0x400 + b"\xFF" * (size - 0x400))
    return rom


def test_compile_decompile_dsl_round_trip() -> None:
    rom = _make_synthetic_rom()
    compiled = compile_script(SAMPLE_DSL, base_rom=rom)
    assert compiled.entry_offset >= 0x400
    assert compiled.patched_rom is not None
    assert compiled.operations_spec is not None

    # Guarded operation spec reproduces the exact patched synthetic ROM
    rebuilt, ops = apply_operations(bytes(rom), compiled.operations_spec)
    assert rebuilt == compiled.patched_rom
    assert len(ops) >= 1

    # Decompile from binary back to AST -> DSL -> recompile at same offset -> byte-identical!
    decompiled = decompile_script(rebuilt, compiled.entry_offset)
    dsl_again = format_script(decompiled)
    assert 'say "Hello traveler!\\nTake a Potion?" (kind=yesno)' in dsl_again
    assert "giveitem 0x000D, 2, obtain_item" in dsl_again
    assert "move 0x0001, [exclamation, face_down] wait" in dsl_again
    assert "if flag(0x0100) == 1 goto" in dsl_again
    assert "if last_result == 1 goto" in dsl_again

    recompiled = compile_script(dsl_again, base_offset=compiled.entry_offset)
    assert recompiled.payload == compiled.payload


def test_trainerbattle_and_custom_opcode_round_trip() -> None:
    dsl = """\
@entry:
  trainerbattle kind=1, id=0x002A, local=3, intro="Ready to battle?", defeat="Well played!", after=@post
  end

@post:
  custom_ping 0x1234
  say "Let us train again." (kind=npc)
  end
"""
    extra = {0xF0: OpcodeSpec(0xF0, "custom_ping", ("u16",))}
    rom = _make_synthetic_rom()
    comp = compile_script(dsl, base_offset=0x0800, base_rom=rom, extra_opcodes=extra)
    assert comp.patched_rom is not None

    dec = decompile_script(comp.patched_rom, 0x0800, extra_opcodes=extra)
    text_out = format_script(dec)
    assert 'intro="Ready to battle?"' in text_out
    assert 'defeat="Well played!"' in text_out
    assert "custom_ping 0x1234" in text_out


def test_compile_enforces_width_and_byte_budget_gates() -> None:
    wide_dsl = """\
@entry:
  say "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW" (kind=npc)
  end
"""
    with pytest.raises(ScriptCompileError, match="width gate failed"):
        compile_script(wide_dsl, max_line_px=120)

    with pytest.raises(ScriptCompileError, match="exceeding max_bytes"):
        compile_script(SAMPLE_DSL, max_bytes=16)

    bad_label_dsl = """\
@entry:
  if flag(0x0100) == 1 goto @missing_target
  end
"""
    with pytest.raises(ScriptCompileError, match="Undefined target label"):
        compile_script(bad_label_dsl)


def test_chat_graph_projection_and_edit_round_trip() -> None:
    prog = parse_script(SAMPLE_DSL)
    graph = build_chat_graph(prog, speakers={"@entry": "Guide", "@accept": "Guide"})
    edge_labels = {(e.source, e.label) for e in graph.edges}

    # Verify Yes/No branch edges and condition edge exist
    assert any(lbl == "Yes" for _, lbl in edge_labels)
    assert any(lbl == "No" for _, lbl in edge_labels)
    assert any("flag(0x0100) == 1" in lbl for _, lbl in edge_labels)

    # Verify side-effect summarization on @accept bubble
    accept_nodes = [n for n in graph.nodes if n.block_label == "@accept"]
    assert len(accept_nodes) == 1
    assert any("giveitem 0x000D x2" in fx for fx in accept_nodes[0].effects)
    assert any("setflag 0x0100" in fx for fx in accept_nodes[0].effects)

    # Serialize to dict & Markdown
    as_dict = chat_to_dict(graph)
    assert as_dict["entry_node_id"] == graph.entry_node_id
    md = render_chat_markdown(graph)
    assert "Conversation Chat View" in md
    assert "**Yes**" in md

    # Edit a dialogue bubble through the chat layer and verify flags/items stay intact
    target_nid = accept_nodes[0].node_id
    edited_prog = apply_chat_edits(prog, {target_nid: "Enjoy those Potions!"})
    rom = _make_synthetic_rom()
    comp = compile_script(edited_prog, base_rom=rom)
    assert comp.patched_rom is not None
    re_dec = decompile_script(comp.patched_rom, comp.entry_offset)
    re_graph = build_chat_graph(re_dec)
    assert any(n.text == "Enjoy those Potions!" for n in re_graph.nodes)
    assert any("giveitem 0x000D x2" in fx for n in re_graph.nodes for fx in n.effects)

    # Width overflow in chat edit is rejected
    with pytest.raises(ScriptCompileError, match="exceeds box limits"):
        apply_chat_edits(prog, {target_nid: "W" * 60}, max_line_px=100)


def test_multichoice_and_battle_chat_edit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dsl = """\
@entry:
  say "Pick a path:" (kind=npc)
  multichoice 0, 0, 4, 0
  if last_result == 0 goto @left_path
  if last_result == 1 goto @right_path
  end

@left_path:
  trainerbattle kind=0, id=0x0010, local=1, intro="Halt!", defeat="You passed!"
  end

@right_path:
  say "A quiet road." (kind=npc)
  end
"""
    gws_file = tmp_path / "scene.gws"
    gws_file.write_text(dsl, encoding="utf-8")

    assert script_cli_main(["chat", str(gws_file), "--format", "json"]) == 0
    out_json = capsys.readouterr().out
    assert "Choice 0" in out_json
    assert "Choice 1" in out_json

    prog = parse_script(dsl)
    graph = build_chat_graph(prog)
    battle_node = next(n for n in graph.nodes if n.kind == "battle")
    edited = apply_chat_edits(
        prog,
        {
            battle_node.node_id: "Stop right there!",
            f"{battle_node.node_id}:defeat": "Impressive win!",
        },
    )
    graph2 = build_chat_graph(edited)
    b2 = next(n for n in graph2.nodes if n.kind == "battle")
    assert b2.text == "Stop right there!"
    assert b2.defeat_text == "Impressive win!"


def test_handwritten_reference_opcodes() -> None:
    # Verify exact Gen-3 event script bytecode against handwritten reference bytes at base 0x000100:
    # @entry (0x0100):
    #   lock                     -> 6A
    #   checkflag 0x0100         -> 2B 00 01
    #   if_goto == (@done=0x11A) -> 06 01 1A 01 00 08
    #   giveitem 0x000D, 1, 0    -> 1A 00 80 0D 00  1A 01 80 01 00  09 00
    #   end                      -> 02
    # @done (0x011A, 26 bytes after 0x0100):
    #   loadpointer 0, 0x08000123 -> 0F 00 23 01 00 08
    #   callstd 2 (npc)          -> 09 02
    #   end                      -> 02
    # PCS string "Hi" at 0x0123:  C2 DD FF
    dsl = """\
@entry:
  lock
  if flag(0x0100) == 1 goto @done
  giveitem 0x000D, 1, obtain_item
  end

@done:
  say "Hi" (kind=npc)
  end
"""
    comp = compile_script(dsl, base_offset=0x000100)
    expected_code = bytes.fromhex(
        "6A "
        "2B 00 01 "
        "06 01 17 01 00 08 "
        "1A 00 80 0D 00 "
        "1A 01 80 01 00 "
        "09 00 "
        "02 "
        "0F 00 20 01 00 08 "
        "09 02 "
        "02"
    )
    assert comp.block_offsets["@entry"] == 0x0100
    assert comp.block_offsets["@done"] == 0x0117
    assert comp.payload[: len(expected_code)] == expected_code

    dec = decompile_script(b"\x00" * 0x100 + comp.payload, 0x0100)
    assert 'say "Hi" (kind=npc)' in format_script(dec)
