"""Gen-3 battle animation bytecode parser, timeline analyzer, linter & compiler.

Clean-room MIT implementation for disassembling, inspecting, linting, editing,
and compiling GBA Gen-3 battle animation scripts without any game-specific
hardcoded ROM addresses.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from glyphwerk.rom.byte_scan import find_free_runs
from glyphwerk.rom.operations import operations_from_diff

ROM_BASE = 0x08000000


class BattleAnimError(ValueError):
    """Raised on malformed battle animation bytecode, DSL syntax, or link errors."""


@dataclass(frozen=True)
class AnimSpec:
    code: int
    name: str
    params: tuple[str, ...] = ()  # "u8", "i8", "u16", "i16", "ptr", "sptr"
    var_i16: bool = False  # trailing u8 argc followed by argc * i16
    terminates: bool = False


# Format facts of the Gen-3 engine, compiled from public command references; no code copied.
# Note on omitted opcodes: 0x18 (changebg), 0x20 (playsewithpan_alt), and 0x21 (setbldcnt_alt)
# vary across Gen-3 engine revisions and are intentionally omitted here; the disassembler
# preserves unknown opcodes losslessly as ``raw`` bytes.
ANIM_SPECS: tuple[AnimSpec, ...] = (
    AnimSpec(0x00, "loadspritegfx", ("u16",)),
    AnimSpec(0x01, "unloadspritegfx", ("u16",)),
    AnimSpec(0x02, "createsprite", ("ptr", "u8"), var_i16=True),
    AnimSpec(0x03, "createvisualtask", ("ptr", "u8"), var_i16=True),
    AnimSpec(0x04, "delay", ("u8",)),
    AnimSpec(0x05, "waitforvisualfinish"),
    AnimSpec(0x06, "hang1", terminates=True),
    AnimSpec(0x07, "hang2", terminates=True),
    AnimSpec(0x08, "end", terminates=True),
    AnimSpec(0x09, "playse", ("u16",)),
    AnimSpec(0x0A, "monbg", ("u8",)),
    AnimSpec(0x0B, "clearmonbg", ("u8",)),
    AnimSpec(0x0C, "setalpha", ("u16",)),
    AnimSpec(0x0D, "blendoff"),
    AnimSpec(0x0E, "call", ("sptr",)),
    AnimSpec(0x0F, "return", terminates=True),
    AnimSpec(0x10, "setarg", ("u8", "i16")),
    AnimSpec(0x11, "choosetwoturnanim", ("sptr", "sptr"), terminates=True),
    AnimSpec(0x12, "jumpifmoveturn", ("u8", "sptr")),
    AnimSpec(0x13, "goto", ("sptr",), terminates=True),
    AnimSpec(0x14, "fadetobg", ("u8",)),
    AnimSpec(0x15, "restorebg"),
    AnimSpec(0x16, "waitbgfadeout"),
    AnimSpec(0x17, "waitbgfadein"),
    AnimSpec(0x19, "playsewithpan", ("u16", "i8")),
    AnimSpec(0x1A, "setpan", ("i8",)),
    AnimSpec(0x1B, "panse", ("u16", "i8", "i8", "i8", "u8")),
    AnimSpec(0x1C, "loopsewithpan", ("u16", "i8", "u8", "u8")),
    AnimSpec(0x1D, "waitplaysewithpan", ("u16", "i8", "u8")),
    AnimSpec(0x1E, "setbldcnt", ("u16",)),
    AnimSpec(0x1F, "createsoundtask", ("ptr",), var_i16=True),
    AnimSpec(0x22, "waitforse"),
)

SPECS_BY_CODE: dict[int, AnimSpec] = {s.code: s for s in ANIM_SPECS}
SPECS_BY_NAME: dict[str, AnimSpec] = {s.name: s for s in ANIM_SPECS}

_FMT = {"u8": "<B", "i8": "<b", "u16": "<H", "i16": "<h", "ptr": "<I", "sptr": "<I"}
_WIDTH = {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "ptr": 4, "sptr": 4}


@dataclass(frozen=True)
class AnimCmd:
    name: str
    args: tuple[int | str, ...] = ()
    var_args: tuple[int, ...] = ()


@dataclass
class AnimBlock:
    label: str
    commands: list[AnimCmd] = field(default_factory=list)
    origin_offset: int | None = None


@dataclass
class BattleAnimProgram:
    entry_label: str
    blocks: list[AnimBlock]

    def block_map(self) -> dict[str, AnimBlock]:
        return {b.label: b for b in self.blocks}


@dataclass(frozen=True)
class TimelineEvent:
    frame: int
    block_label: str
    command: str
    detail: str


@dataclass(frozen=True)
class AnimFinding:
    severity: str  # "RED" | "YELLOW"
    code: str  # "leaked_sprite_gfx" | "uncleared_monbg" | "missing_terminator" | "cycle"
    message: str


@dataclass(frozen=True)
class BattleAnimTimeline:
    min_frames: int
    sound_effects: tuple[int, ...]
    loaded_gfx_tags: tuple[int, ...]
    events: tuple[TimelineEvent, ...]
    findings: tuple[AnimFinding, ...]


@dataclass(frozen=True)
class CompiledBattleAnim:
    entry_offset: int
    total_bytes: int
    block_offsets: dict[str, int]
    payload: bytes
    patched_rom: bytes | None = None
    operations_spec: dict | None = None


def _decode_cmd(rom: bytes | bytearray, pos: int) -> tuple[AnimCmd, int, bool]:
    if pos >= len(rom):
        raise BattleAnimError(f"Offset out of range: 0x{pos:07X}")
    code = rom[pos]
    spec = SPECS_BY_CODE.get(code)
    if spec is None:
        return AnimCmd("raw", (code,)), 1, True
    cur = pos + 1
    args: list[int | str] = []
    for pt in spec.params:
        w = _WIDTH[pt]
        if cur + w > len(rom):
            raise BattleAnimError(f"Truncated operand {pt} for {spec.name} at 0x{pos:07X}")
        val = struct.unpack_from(_FMT[pt], rom, cur)[0]
        args.append(val)
        cur += w
    vargs: list[int] = []
    if spec.var_i16:
        if cur >= len(rom):
            raise BattleAnimError(f"Truncated var_i16 argc for {spec.name} at 0x{pos:07X}")
        argc = rom[cur]
        cur += 1
        if cur + argc * 2 > len(rom):
            raise BattleAnimError(f"Truncated var_i16 payload for {spec.name} at 0x{pos:07X}")
        for _ in range(argc):
            vargs.append(struct.unpack_from("<h", rom, cur)[0])
            cur += 2
    return AnimCmd(spec.name, tuple(args), tuple(vargs)), cur - pos, spec.terminates


def disassemble_battle_anim(
    rom: bytes | bytearray,
    entry_offset: int,
    *,
    rom_base: int = ROM_BASE,
    max_blocks: int = 64,
) -> BattleAnimProgram:
    """Disassemble a Gen-3 battle animation script graph starting at ``entry_offset``."""
    if not (0 <= entry_offset < len(rom)):
        raise BattleAnimError(f"Entry offset outside ROM: 0x{entry_offset:07X}")

    labels: dict[int, str] = {entry_offset: "@entry"}
    queue = [entry_offset]
    decoded: dict[int, tuple[AnimCmd, int, bool]] = {}
    visited: set[int] = set()

    while queue:
        start = queue.pop(0)
        if start in visited:
            continue
        visited.add(start)
        pos = start
        steps = 0
        while pos < len(rom) and steps < 256:
            steps += 1
            if pos != start and pos in labels and pos in decoded:
                break
            cmd, size, term = _decode_cmd(rom, pos)
            decoded[pos] = (cmd, size, term)
            spec = SPECS_BY_NAME.get(cmd.name)
            if spec is not None:
                for pt, val in zip(spec.params, cmd.args, strict=True):
                    if pt == "sptr" and isinstance(val, int):
                        toff = val - rom_base
                        if 0 <= toff < len(rom) and toff not in labels and len(labels) < max_blocks:
                            labels[toff] = f"@sub_{toff:06X}"
                            queue.append(toff)
            pos += size
            if term:
                break

    starts = sorted(off for off in labels if off in decoded)
    starts.sort(key=lambda o: (0 if o == entry_offset else 1, o))
    start_set = set(starts)

    blocks: list[AnimBlock] = []
    for boff in starts:
        cmds: list[AnimCmd] = []
        pos = boff
        while pos in decoded:
            if pos != boff and pos in start_set:
                cmds.append(AnimCmd("goto", (labels[pos],)))
                break
            cmd, size, term = decoded[pos]
            spec = SPECS_BY_NAME.get(cmd.name)
            if spec is not None:
                resolved_args: list[int | str] = []
                for pt, val in zip(spec.params, cmd.args, strict=True):
                    if pt == "sptr" and isinstance(val, int) and (val - rom_base) in labels:
                        resolved_args.append(labels[val - rom_base])
                    else:
                        resolved_args.append(val)
                cmds.append(AnimCmd(cmd.name, tuple(resolved_args), cmd.var_args))
            else:
                cmds.append(cmd)
            pos += size
            if term:
                break
        blocks.append(AnimBlock(label=labels[boff], commands=cmds, origin_offset=boff))

    return BattleAnimProgram(entry_label="@entry", blocks=blocks)


def format_battle_anim(program: BattleAnimProgram) -> str:
    """Format a :class:`BattleAnimProgram` into human-readable DSL text."""
    lines: list[str] = []
    for idx, blk in enumerate(program.blocks):
        if idx > 0:
            lines.append("")
        lines.append(f"{blk.label}:")
        for cmd in blk.commands:
            spec = SPECS_BY_NAME.get(cmd.name)
            parts: list[str] = []
            for p_idx, a in enumerate(cmd.args):
                if isinstance(a, str):
                    parts.append(a)
                elif spec and p_idx < len(spec.params) and spec.params[p_idx] in ("ptr", "sptr"):
                    parts.append(f"0x{a:08X}")
                elif spec and p_idx < len(spec.params) and spec.params[p_idx] == "u16":
                    parts.append(f"0x{a:04X}")
                else:
                    parts.append(str(a))
            if spec and spec.var_i16:
                vstr = ", ".join(str(v) for v in cmd.var_args)
                parts.append(f"[{vstr}]")
            lines.append(f"  {cmd.name}" + (f" {', '.join(parts)}" if parts else ""))
    return "\n".join(lines) + "\n"


def parse_battle_anim(source: str) -> BattleAnimProgram:
    """Parse Battle Animation DSL text into a :class:`BattleAnimProgram`."""
    blocks: list[AnimBlock] = []
    cur: AnimBlock | None = None

    for lineno, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if line.startswith("@") and line.endswith(":"):
            lbl = line[:-1].strip()
            if not re.fullmatch(r"@[A-Za-z0-9_]+", lbl):
                raise BattleAnimError(f"Line {lineno}: invalid label {lbl!r}")
            cur = AnimBlock(label=lbl)
            blocks.append(cur)
            continue
        if cur is None:
            cur = AnimBlock(label="@entry")
            blocks.append(cur)

        parts = line.split(None, 1)
        name = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ""
        var_args: tuple[int, ...] = ()

        if "[" in rest and rest.endswith("]"):
            br = rest.index("[")
            var_raw = rest[br + 1 : -1].strip()
            rest = rest[:br].rstrip(" ,")
            if var_raw:
                var_args = tuple(int(t.strip(), 0) for t in var_raw.split(",") if t.strip())

        args: list[int | str] = []
        if rest:
            for tok in rest.split(","):
                t = tok.strip()
                if not t:
                    continue
                args.append(t if t.startswith("@") else int(t, 0))
        cur.commands.append(AnimCmd(name=name, args=tuple(args), var_args=var_args))

    if not blocks:
        raise BattleAnimError("Battle animation program is empty")
    return BattleAnimProgram(entry_label=blocks[0].label, blocks=blocks)


def compile_battle_anim(
    program: BattleAnimProgram | str,
    *,
    base_offset: int | None = None,
    base_rom: bytes | bytearray | None = None,
    rom_base: int = ROM_BASE,
) -> CompiledBattleAnim:
    """Compile a :class:`BattleAnimProgram` (or DSL string) into binary bytecode + optional guarded ops."""
    prog = parse_battle_anim(program) if isinstance(program, str) else program
    known = {b.label for b in prog.blocks}

    rel_offsets: dict[str, int] = {}
    cursor = 0
    for blk in prog.blocks:
        rel_offsets[blk.label] = cursor
        for cmd in blk.commands:
            if cmd.name == "raw":
                cursor += len(cmd.args)
                continue
            spec = SPECS_BY_NAME.get(cmd.name)
            if spec is None:
                raise BattleAnimError(f"Unknown battle animation command: {cmd.name!r}")
            if len(cmd.args) != len(spec.params):
                raise BattleAnimError(f"{cmd.name} expects {len(spec.params)} args, got {len(cmd.args)}")
            cursor += 1
            for pt, arg in zip(spec.params, cmd.args, strict=True):
                if isinstance(arg, str) and (pt != "sptr" or arg not in known):
                    raise BattleAnimError(f"Undefined label {arg!r} in {cmd.name}")
                cursor += _WIDTH[pt]
            if spec.var_i16:
                cursor += 1 + 2 * len(cmd.var_args)

    total = cursor
    if base_offset is None:
        if base_rom is None:
            base_offset = 0x001000
        else:
            chosen: int | None = None
            for lo, hi in find_free_runs(base_rom, fill_byte=0xFF, min_len=total + 4):
                aligned_lo = max(0x200, (lo + 3) & ~3)
                if hi - aligned_lo >= total:
                    chosen = aligned_lo
                    break
            if chosen is None:
                raise BattleAnimError(f"No free 0xFF run in base_rom for {total} B")
            base_offset = chosen

    abs_offsets = {lbl: base_offset + rel for lbl, rel in rel_offsets.items()}
    out = bytearray()
    for blk in prog.blocks:
        for cmd in blk.commands:
            if cmd.name == "raw":
                for a in cmd.args:
                    out.append(int(a) & 0xFF)
                continue
            spec = SPECS_BY_NAME[cmd.name]
            out.append(spec.code)
            for pt, arg in zip(spec.params, cmd.args, strict=True):
                val = (rom_base + abs_offsets[arg]) if isinstance(arg, str) else int(arg)
                out.extend(struct.pack(_FMT[pt], val))
            if spec.var_i16:
                out.append(len(cmd.var_args))
                for v in cmd.var_args:
                    out.extend(struct.pack("<h", v))

    payload = bytes(out)
    patched: bytes | None = None
    ops: dict | None = None
    if base_rom is not None:
        buf = bytearray(base_rom)
        buf[base_offset : base_offset + total] = payload
        patched = bytes(buf)
        if patched != bytes(base_rom):
            ops = operations_from_diff(bytes(base_rom), patched)

    return CompiledBattleAnim(
        entry_offset=abs_offsets[prog.entry_label],
        total_bytes=total,
        block_offsets=abs_offsets,
        payload=payload,
        patched_rom=patched,
        operations_spec=ops,
    )


def analyze_battle_anim(program: BattleAnimProgram) -> BattleAnimTimeline:
    """Compute a deterministic frame timeline and lint resource leaks on ``program``."""
    bmap = program.block_map()
    events: list[TimelineEvent] = []
    findings: list[AnimFinding] = []
    active_gfx: set[int] = set()
    all_gfx: list[int] = []
    active_monbg: set[int] = set()
    sounds: list[int] = []
    frame = 0
    active_stack: list[str] = []
    reported_cycles: set[str] = set()

    def walk(label: str, depth: int = 0) -> bool:
        nonlocal frame
        if label not in bmap:
            return False
        if label in active_stack:
            if label not in reported_cycles:
                reported_cycles.add(label)
                cycle_path = " -> ".join([*active_stack, label])
                findings.append(AnimFinding("RED", "cycle", f"Cycle detected in battle animation: {cycle_path}"))
            return False
        if depth > 16:
            return False

        active_stack.append(label)
        try:
            blk = bmap[label]
            for cmd in blk.commands:
                if cmd.name == "delay" and cmd.args:
                    d = int(cmd.args[0])
                    events.append(TimelineEvent(frame, label, "delay", f"+{d} frames"))
                    frame += d
                elif cmd.name == "loadspritegfx" and cmd.args:
                    tag = int(cmd.args[0])
                    active_gfx.add(tag)
                    if tag not in all_gfx:
                        all_gfx.append(tag)
                    events.append(TimelineEvent(frame, label, "loadspritegfx", f"tag=0x{tag:04X}"))
                elif cmd.name == "unloadspritegfx" and cmd.args:
                    tag = int(cmd.args[0])
                    active_gfx.discard(tag)
                    events.append(TimelineEvent(frame, label, "unloadspritegfx", f"tag=0x{tag:04X}"))
                elif cmd.name in ("playse", "playsewithpan", "panse", "loopsewithpan", "waitplaysewithpan") and cmd.args:
                    se = int(cmd.args[0])
                    sounds.append(se)
                    events.append(TimelineEvent(frame, label, cmd.name, f"se=0x{se:04X}"))
                elif cmd.name == "monbg" and cmd.args:
                    b = int(cmd.args[0])
                    active_monbg.add(b)
                    events.append(TimelineEvent(frame, label, "monbg", f"battler={b}"))
                elif cmd.name == "clearmonbg" and cmd.args:
                    b = int(cmd.args[0])
                    active_monbg.discard(b)
                    events.append(TimelineEvent(frame, label, "clearmonbg", f"battler={b}"))
                elif cmd.name in ("createsprite", "createvisualtask", "waitforvisualfinish"):
                    events.append(TimelineEvent(frame, label, cmd.name, f"args={list(cmd.var_args)}"))
                elif cmd.name == "call" and cmd.args and isinstance(cmd.args[0], str):
                    # Subroutine return does not terminate the caller path.
                    walk(cmd.args[0], depth + 1)
                elif cmd.name == "goto" and cmd.args and isinstance(cmd.args[0], str):
                    return walk(cmd.args[0], depth + 1)
                elif cmd.name == "end":
                    events.append(TimelineEvent(frame, label, "end", "stop"))
                    return True
                elif cmd.name == "return":
                    return False
            return False
        finally:
            active_stack.pop()

    terminated = walk(program.entry_label)

    for tag in sorted(active_gfx):
        findings.append(
            AnimFinding("RED", "leaked_sprite_gfx", f"Sprite GFX tag 0x{tag:04X} loaded without unloadspritegfx")
        )
    for b in sorted(active_monbg):
        findings.append(
            AnimFinding("YELLOW", "uncleared_monbg", f"monbg({b}) enabled without matching clearmonbg({b})")
        )
    if not terminated:
        findings.append(AnimFinding("RED", "missing_terminator", "Animation entry path never reaches 'end'"))

    return BattleAnimTimeline(
        min_frames=frame,
        sound_effects=tuple(sounds),
        loaded_gfx_tags=tuple(all_gfx),
        events=tuple(events),
        findings=tuple(findings),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.rom.battle_anim")
    parser.add_argument("source", type=Path, help="Battle animation DSL file")
    args = parser.parse_args(argv)
    prog = parse_battle_anim(args.source.read_text(encoding="utf-8"))
    tl = analyze_battle_anim(prog)
    print(
        json.dumps(
            {
                "min_frames": tl.min_frames,
                "sound_effects": [f"0x{s:04X}" for s in tl.sound_effects],
                "loaded_gfx_tags": [f"0x{t:04X}" for t in tl.loaded_gfx_tags],
                "findings": [asdict(f) for f in tl.findings],
            },
            indent=2,
        )
    )
    return 1 if any(f.severity == "RED" for f in tl.findings) else 0


if __name__ == "__main__":
    sys.exit(main())
