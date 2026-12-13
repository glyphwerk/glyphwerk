"""High-level GBA Gen-3 Story/Event Script decompiler & compiler (Ember-Gold E27).

Clean-room MIT implementation converting between raw Gen-3 XSE script bytecode
and a human-readable, diff-friendly high-level script DSL:
  - Collapses multi-instruction idioms into structured statements (``say``,
    ``if flag(...)``, ``if var(...)``, ``if last_result``, ``giveitem``,
    ``move``, ``trainerbattle``).
  - Enforces proportional pixel-width and line-count gates on dialogue literals
    at compile time via ``glyphwerk.codec.width.lint_text``.
  - Compiles back to binary ROM layouts or SHA-256-guarded Glyphwerk operation
    specs via ``glyphwerk.rom.operations.operations_from_diff``.
"""
from __future__ import annotations

import re
import struct
from collections.abc import Mapping
from dataclasses import dataclass, field

from glyphwerk.codec.pcs import encode as pcs_encode
from glyphwerk.codec.width import FontWidths, lint_text
from glyphwerk.rom.byte_scan import find_free_runs, read_pcs_at
from glyphwerk.rom.operations import operations_from_diff
from glyphwerk.script.opcodes import (
    CALLSTD_CODE_TO_KIND,
    CALLSTD_KIND_TO_CODE,
    COND_CODE_TO_OP,
    COND_OP_TO_CODE,
    LASTRESULT_VAR,
    PARAM_BYTE_WIDTH,
    ROM_BASE,
    TRAINER_BATTLE_LAYOUTS,
    OpcodeSpec,
    build_opcode_tables,
    bus_to_offset,
    encode_movement,
    offset_to_bus,
    pack_param,
    read_movement_at,
    unpack_param,
)


class ScriptError(ValueError):
    """Base error for script decompilation, parsing, or compilation failures."""


class ScriptCompileError(ScriptError):
    """Raised when a script violates syntax, label, width, or byte-budget rules."""


@dataclass(frozen=True)
class RawInstruction:
    offset: int
    opcode: int
    name: str
    params: tuple[tuple[str, int], ...]
    size: int
    terminates: bool = False
    branches: bool = False


@dataclass(frozen=True)
class SayStmt:
    text: str
    message_kind: str = "npc"
    speaker: str | None = None


@dataclass(frozen=True)
class BufferTextStmt:
    slot: int
    text: str


@dataclass(frozen=True)
class IfCondStmt:
    subject_kind: str  # "flag" | "var" | "vars"
    subject: int
    op: str  # "==" | "!=" | "<" | "<=" | ">" | ">="
    rhs: int
    action: str  # "goto" | "call"
    target_label: str


@dataclass(frozen=True)
class GiveItemStmt:
    item_id: int
    quantity: int = 1
    mode: str = "obtain_item"  # "obtain_item" | "find_item"


@dataclass(frozen=True)
class MoveStmt:
    object_id: int
    steps: tuple[str, ...]
    wait: bool = True


@dataclass(frozen=True)
class TrainerBattleStmt:
    battle_kind: int
    trainer_id: int
    local_id: int
    intro_text: str
    defeat_text: str | None = None
    extra_text: str | None = None
    after_label: str | None = None


@dataclass(frozen=True)
class CommandStmt:
    name: str
    args: tuple[int | str, ...] = ()


Statement = SayStmt | BufferTextStmt | IfCondStmt | GiveItemStmt | MoveStmt | TrainerBattleStmt | CommandStmt


@dataclass
class ScriptBlock:
    label: str
    statements: list[Statement] = field(default_factory=list)
    origin_offset: int | None = None


@dataclass
class ScriptProgram:
    entry_label: str
    blocks: list[ScriptBlock]

    def block_map(self) -> dict[str, ScriptBlock]:
        return {b.label: b for b in self.blocks}


@dataclass(frozen=True)
class CompiledScript:
    entry_offset: int
    total_bytes: int
    block_offsets: dict[str, int]
    string_offsets: dict[str, int]
    movement_offsets: dict[tuple[str, ...], int]
    payload: bytes
    patched_rom: bytes | None = None
    operations_spec: dict | None = None


def _decode_one_instruction(
    rom: bytes | bytearray,
    pos: int,
    by_code: Mapping[int, OpcodeSpec],
) -> RawInstruction:
    if pos >= len(rom):
        raise ScriptError(f"Script offset out of range: 0x{pos:07X}")
    code = rom[pos]
    if code == 0x5C:
        if pos + 6 > len(rom):
            raise ScriptError(f"Truncated trainerbattle at 0x{pos:07X}")
        bkind = rom[pos + 1]
        tid = struct.unpack_from("<H", rom, pos + 2)[0]
        lid = struct.unpack_from("<H", rom, pos + 4)[0]
        ptypes = TRAINER_BATTLE_LAYOUTS.get(bkind, ("tptr", "tptr"))
        cur = pos + 6
        params: list[tuple[str, int]] = [("u8", bkind), ("u16", tid), ("u16", lid)]
        for pt in ptypes:
            val, cur = unpack_param(rom, cur, pt)
            params.append((pt, val))
        return RawInstruction(
            offset=pos,
            opcode=0x5C,
            name="trainerbattle",
            params=tuple(params),
            size=cur - pos,
            branches="sptr" in ptypes,
        )

    spec = by_code.get(code)
    if spec is None:
        return RawInstruction(
            offset=pos,
            opcode=code,
            name="raw_byte",
            params=(("u8", code),),
            size=1,
            terminates=True,
        )

    cur = pos + 1
    params = []
    for pt in spec.params:
        val, cur = unpack_param(rom, cur, pt)
        params.append((pt, val))
    return RawInstruction(
        offset=pos,
        opcode=code,
        name=spec.name,
        params=tuple(params),
        size=cur - pos,
        terminates=spec.terminates,
        branches=spec.branches,
    )


def decompile_script(
    rom: bytes | bytearray,
    entry_offset: int,
    *,
    rom_base: int = ROM_BASE,
    extra_opcodes: Mapping[int, OpcodeSpec] | None = None,
    max_blocks: int = 128,
) -> ScriptProgram:
    """Decompile a Gen-3 event script graph starting at ``entry_offset`` into a :class:`ScriptProgram`."""
    if not (0 <= entry_offset < len(rom)):
        raise ScriptError(f"Entry offset outside ROM: 0x{entry_offset:07X}")
    by_code, _ = build_opcode_tables(extra_opcodes)

    # First pass: discover reachable script targets and decode raw instructions linearly per target.
    labels: dict[int, str] = {entry_offset: "@entry"}
    queue: list[int] = [entry_offset]
    decoded_at: dict[int, RawInstruction] = {}
    visited_starts: set[int] = set()

    def ensure_label(target_off: int) -> str:
        if target_off not in labels:
            labels[target_off] = f"@sub_{target_off:06X}"
            if len(labels) <= max_blocks:
                queue.append(target_off)
        return labels[target_off]

    while queue:
        start = queue.pop(0)
        if start in visited_starts:
            continue
        visited_starts.add(start)
        pos = start
        steps = 0
        while pos < len(rom) and steps < 512:
            steps += 1
            if pos != start and pos in labels and pos in decoded_at:
                break
            ins = _decode_one_instruction(rom, pos, by_code)
            decoded_at[pos] = ins
            for ptype, val in ins.params:
                if ptype == "sptr":
                    toff = bus_to_offset(val, len(rom), rom_base=rom_base)
                    if toff is not None:
                        ensure_label(toff)
            pos += ins.size
            if ins.terminates:
                break

    # Split into basic blocks at every discovered label boundary in offset order.
    sorted_starts = [off for off in sorted(labels) if off in decoded_at or off == entry_offset]
    start_set = set(sorted_starts)

    raw_blocks: list[tuple[int, str, list[RawInstruction]]] = []
    for b_off in sorted_starts:
        b_label = labels[b_off]
        ins_list: list[RawInstruction] = []
        pos = b_off
        while pos in decoded_at:
            if pos != b_off and pos in start_set:
                # Explicit fallthrough into next labeled block: preserve control flow with synthetic goto.
                ins_list.append(
                    RawInstruction(
                        offset=pos,
                        opcode=0x05,
                        name="goto",
                        params=(("sptr", offset_to_bus(pos, rom_base=rom_base)),),
                        size=0,
                        terminates=True,
                        branches=True,
                    )
                )
                break
            ins = decoded_at[pos]
            ins_list.append(ins)
            pos += ins.size
            if ins.terminates or ins.size == 0:
                break
        raw_blocks.append((b_off, b_label, ins_list))

    # Order blocks with @entry first, then remaining in ascending ROM offset.
    raw_blocks.sort(key=lambda item: (0 if item[0] == entry_offset else 1, item[0]))

    def read_text_ptr(bus_ptr: int) -> str:
        toff = bus_to_offset(bus_ptr, len(rom), rom_base=rom_base)
        if toff is None:
            raise ScriptError(f"Invalid text pointer 0x{bus_ptr:08X}")
        txt, _ = read_pcs_at(rom, toff)
        return txt

    blocks: list[ScriptBlock] = []
    for b_off, b_label, ins_list in raw_blocks:
        stmts: list[Statement] = []
        i = 0
        n = len(ins_list)
        while i < n:
            cur = ins_list[i]

            # Idiom 1: copyvarifnotzero 0x8000, item + copyvarifnotzero 0x8001, qty + callstd (0 or 1)
            if (
                i + 2 < n
                and cur.name in ("copyvarifnotzero", "setvar")
                and cur.params[0][1] == 0x8000
                and ins_list[i + 1].name in ("copyvarifnotzero", "setvar")
                and ins_list[i + 1].params[0][1] == 0x8001
                and ins_list[i + 2].name == "callstd"
                and ins_list[i + 2].params[0][1] in (0x00, 0x01)
            ):
                item_id = cur.params[1][1]
                qty = ins_list[i + 1].params[1][1]
                mode = CALLSTD_CODE_TO_KIND[ins_list[i + 2].params[0][1]]
                stmts.append(GiveItemStmt(item_id=item_id, quantity=qty, mode=mode))
                i += 3
                continue

            # Idiom 2: loadpointer 0, <tptr> + callstd <kind>
            if (
                i + 1 < n
                and cur.name == "loadpointer"
                and cur.params[0][1] == 0x00
                and ins_list[i + 1].name == "callstd"
                and ins_list[i + 1].params[0][1] in CALLSTD_CODE_TO_KIND
            ):
                bus_ptr = cur.params[1][1]
                toff = bus_to_offset(bus_ptr, len(rom), rom_base=rom_base)
                if toff is not None:
                    kind_code = ins_list[i + 1].params[0][1]
                    stmts.append(SayStmt(text=read_text_ptr(bus_ptr), message_kind=CALLSTD_CODE_TO_KIND[kind_code]))
                    i += 2
                    continue

            # Idiom 2b: preparemsg <tptr> + waitmsg + (waitkeypress | yesnobox)
            if (
                i + 2 < n
                and cur.name == "preparemsg"
                and ins_list[i + 1].name == "waitmsg"
                and ins_list[i + 2].name == "waitkeypress"
            ):
                bus_ptr = cur.params[0][1]
                if bus_to_offset(bus_ptr, len(rom), rom_base=rom_base) is not None:
                    stmts.append(SayStmt(text=read_text_ptr(bus_ptr), message_kind="prepare"))
                    i += 3
                    continue

            # Idiom 3: checkflag <flag> + if_goto/if_call <cond>, <sptr>
            if i + 1 < n and cur.name == "checkflag" and ins_list[i + 1].name in ("if_goto", "if_call"):
                nxt = ins_list[i + 1]
                cond = nxt.params[0][1]
                toff = bus_to_offset(nxt.params[1][1], len(rom), rom_base=rom_base)
                if cond in COND_CODE_TO_OP and toff is not None and toff in labels:
                    action = "goto" if nxt.name == "if_goto" else "call"
                    stmts.append(
                        IfCondStmt(
                            subject_kind="flag",
                            subject=cur.params[0][1],
                            op=COND_CODE_TO_OP[cond],
                            rhs=1,
                            action=action,
                            target_label=labels[toff],
                        )
                    )
                    i += 2
                    continue

            # Idiom 4: compare/comparevars + if_goto/if_call <cond>, <sptr>
            if i + 1 < n and cur.name in ("compare", "comparevars") and ins_list[i + 1].name in ("if_goto", "if_call"):
                nxt = ins_list[i + 1]
                cond = nxt.params[0][1]
                toff = bus_to_offset(nxt.params[1][1], len(rom), rom_base=rom_base)
                if cond in COND_CODE_TO_OP and toff is not None and toff in labels:
                    action = "goto" if nxt.name == "if_goto" else "call"
                    skind = "var" if cur.name == "compare" else "vars"
                    stmts.append(
                        IfCondStmt(
                            subject_kind=skind,
                            subject=cur.params[0][1],
                            op=COND_CODE_TO_OP[cond],
                            rhs=cur.params[1][1],
                            action=action,
                            target_label=labels[toff],
                        )
                    )
                    i += 2
                    continue

            # Idiom 5: applymovement <obj>, <mptr> [+ waitmovement <obj|0>]
            if cur.name == "applymovement":
                obj_id = cur.params[0][1]
                moff = bus_to_offset(cur.params[1][1], len(rom), rom_base=rom_base)
                if moff is not None:
                    steps, _ = read_movement_at(rom, moff)
                    wait = False
                    if (
                        i + 1 < n
                        and ins_list[i + 1].name == "waitmovement"
                        and ins_list[i + 1].params[0][1] in (obj_id, 0)
                    ):
                        wait = True
                        i += 1
                    stmts.append(MoveStmt(object_id=obj_id, steps=steps, wait=wait))
                    i += 1
                    continue

            # Idiom 6: bufferstring <slot>, <tptr>
            if cur.name == "bufferstring":
                toff = bus_to_offset(cur.params[1][1], len(rom), rom_base=rom_base)
                if toff is not None:
                    stmts.append(BufferTextStmt(slot=cur.params[0][1], text=read_text_ptr(cur.params[1][1])))
                    i += 1
                    continue

            # Idiom 7: trainerbattle
            if cur.name == "trainerbattle":
                bkind = cur.params[0][1]
                tid = cur.params[1][1]
                lid = cur.params[2][1]
                tail = cur.params[3:]
                texts: list[str] = []
                after_lbl: str | None = None
                for ptype, val in tail:
                    if ptype == "tptr":
                        texts.append(read_text_ptr(val))
                    elif ptype == "sptr":
                        toff = bus_to_offset(val, len(rom), rom_base=rom_base)
                        after_lbl = labels[toff] if (toff is not None and toff in labels) else f"0x{val:08X}"
                intro = texts[0] if len(texts) >= 1 else ""
                defeat = texts[1] if len(texts) >= 2 else None
                extra = texts[2] if len(texts) >= 3 else None
                stmts.append(
                    TrainerBattleStmt(
                        battle_kind=bkind,
                        trainer_id=tid,
                        local_id=lid,
                        intro_text=intro,
                        defeat_text=defeat,
                        extra_text=extra,
                        after_label=after_lbl,
                    )
                )
                i += 1
                continue

            # Generic command (resolve sptr to @label when known)
            if cur.name == "raw_byte":
                stmts.append(CommandStmt("raw", (cur.params[0][1],)))
            else:
                args: list[int | str] = []
                for ptype, val in cur.params:
                    if ptype == "sptr":
                        toff = bus_to_offset(val, len(rom), rom_base=rom_base)
                        args.append(labels[toff] if (toff is not None and toff in labels) else val)
                    else:
                        args.append(val)
                stmts.append(CommandStmt(cur.name, tuple(args)))
            i += 1

        blocks.append(ScriptBlock(label=b_label, statements=stmts, origin_offset=b_off))

    return ScriptProgram(entry_label="@entry", blocks=blocks)


def _fmt_hex(val: int, width: int = 4) -> str:
    return f"0x{val:0{width}X}"


def _quote(text: str) -> str:
    escaped = text.replace('"', '\\"')
    return f'"{escaped}"'


def _unquote(quoted: str) -> str:
    if not (len(quoted) >= 2 and quoted[0] == '"' and quoted[-1] == '"'):
        raise ScriptCompileError(f"Expected quoted string, got {quoted!r}")
    inner = quoted[1:-1]
    return inner.replace('\\"', '"').replace("\r\n", "\\n").replace("\n", "\\n")


def format_script(program: ScriptProgram) -> str:
    """Format a :class:`ScriptProgram` into the human-readable Glyphwerk Script DSL."""
    lines: list[str] = []
    for idx, block in enumerate(program.blocks):
        if idx > 0:
            lines.append("")
        lines.append(f"{block.label}:")
        for st in block.statements:
            if isinstance(st, SayStmt):
                spk = f" [speaker={_quote(st.speaker)}]" if st.speaker else ""
                lines.append(f"  say {_quote(st.text)} (kind={st.message_kind}){spk}")
            elif isinstance(st, BufferTextStmt):
                lines.append(f"  bufferstring {st.slot}, {_quote(st.text)}")
            elif isinstance(st, IfCondStmt):
                if st.subject_kind == "flag":
                    lhs = f"flag({_fmt_hex(st.subject)})"
                    rhs = str(st.rhs)
                elif st.subject_kind == "var":
                    lhs = "last_result" if st.subject == LASTRESULT_VAR else f"var({_fmt_hex(st.subject)})"
                    rhs = _fmt_hex(st.rhs) if st.rhs > 9 else str(st.rhs)
                else:
                    lhs = f"vars({_fmt_hex(st.subject)})"
                    rhs = f"var({_fmt_hex(st.rhs)})"
                lines.append(f"  if {lhs} {st.op} {rhs} {st.action} {st.target_label}")
            elif isinstance(st, GiveItemStmt):
                lines.append(f"  giveitem {_fmt_hex(st.item_id)}, {st.quantity}, {st.mode}")
            elif isinstance(st, MoveStmt):
                step_str = ", ".join(st.steps)
                suffix = " wait" if st.wait else " nowait"
                lines.append(f"  move {_fmt_hex(st.object_id)}, [{step_str}]{suffix}")
            elif isinstance(st, TrainerBattleStmt):
                parts = [
                    f"kind={st.battle_kind}",
                    f"id={_fmt_hex(st.trainer_id)}",
                    f"local={st.local_id}",
                    f"intro={_quote(st.intro_text)}",
                ]
                if st.defeat_text is not None:
                    parts.append(f"defeat={_quote(st.defeat_text)}")
                if st.extra_text is not None:
                    parts.append(f"extra={_quote(st.extra_text)}")
                if st.after_label is not None:
                    parts.append(f"after={st.after_label}")
                lines.append(f"  trainerbattle {', '.join(parts)}")
            elif isinstance(st, CommandStmt):
                if not st.args:
                    lines.append(f"  {st.name}")
                else:
                    fmt_args = [a if isinstance(a, str) else (str(a) if a < 10 else f"0x{a:X}") for a in st.args]
                    lines.append(f"  {st.name} {', '.join(fmt_args)}")
    return "\n".join(lines) + "\n"


_SAY_RE = re.compile(
    r'^say\s+("(?:[^"\\]|\\.)*")(?:\s*\(kind=([A-Za-z0-9_]+)\))?(?:\s*\[speaker=("(?:[^"\\]|\\.)*")\])?$'
)
_BUF_RE = re.compile(r'^bufferstring\s+([^,]+),\s*("(?:[^"\\]|\\.)*")$')
_IF_RE = re.compile(
    r"^if\s+(flag\([^)]+\)|var\([^)]+\)|vars\([^)]+\)|last_result)\s*(==|!=|<=|>=|<|>)\s*([^\s]+)\s+(goto|call)\s+(@[A-Za-z0-9_]+)$"
)
_GIVE_RE = re.compile(r"^giveitem\s+([^,]+)(?:,\s*([^,]+))?(?:,\s*([A-Za-z0-9_]+))?$")
_MOVE_RE = re.compile(r"^move\s+([^,]+),\s*\[([^\]]*)\](?:\s+(wait|nowait))?$")


def _parse_int(token: str) -> int:
    return int(token.strip(), 0)


def _parse_kv_pairs(rest: str) -> dict[str, str]:
    """Parse ``key=value, ...`` where values may be JSON-quoted strings."""
    out: dict[str, str] = {}
    i = 0
    n = len(rest)
    while i < n:
        while i < n and rest[i] in " \t,":
            i += 1
        if i >= n:
            break
        eq = rest.find("=", i)
        if eq < 0:
            raise ScriptCompileError(f"Expected key=value in trainerbattle: {rest!r}")
        key = rest[i:eq].strip()
        i = eq + 1
        while i < n and rest[i] in " \t":
            i += 1
        if i < n and rest[i] == '"':
            end = i + 1
            while end < n:
                if rest[end] == "\\":
                    end += 2
                    continue
                if rest[end] == '"':
                    end += 1
                    break
                end += 1
            out[key] = rest[i:end]
            i = end
        else:
            comma = rest.find(",", i)
            if comma < 0:
                out[key] = rest[i:].strip()
                i = n
            else:
                out[key] = rest[i:comma].strip()
                i = comma + 1
    return out


def parse_script(source: str) -> ScriptProgram:
    """Parse Glyphwerk Script DSL text into a :class:`ScriptProgram`."""
    blocks: list[ScriptBlock] = []
    current: ScriptBlock | None = None

    for lineno, raw_line in enumerate(source.splitlines(), 1):
        # Strip full-line or trailing '#' comments outside quotes
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if line.startswith("@") and line.endswith(":"):
            lbl = line[:-1].strip()
            if not re.fullmatch(r"@[A-Za-z0-9_]+", lbl):
                raise ScriptCompileError(f"Line {lineno}: invalid label {lbl!r}")
            if any(b.label == lbl for b in blocks):
                raise ScriptCompileError(f"Line {lineno}: duplicate label {lbl!r}")
            current = ScriptBlock(label=lbl)
            blocks.append(current)
            continue

        if current is None:
            current = ScriptBlock(label="@entry")
            blocks.append(current)

        m = _SAY_RE.match(line)
        if m:
            txt = _unquote(m.group(1))
            kind = m.group(2) or "npc"
            if kind != "prepare" and kind not in CALLSTD_KIND_TO_CODE:
                raise ScriptCompileError(f"Line {lineno}: unknown message kind {kind!r}")
            spk = _unquote(m.group(3)) if m.group(3) else None
            current.statements.append(SayStmt(text=txt, message_kind=kind, speaker=spk))
            continue

        m = _BUF_RE.match(line)
        if m:
            slot = _parse_int(m.group(1))
            txt = _unquote(m.group(2))
            current.statements.append(BufferTextStmt(slot=slot, text=txt))
            continue

        m = _IF_RE.match(line)
        if m:
            lhs_tok, op, rhs_tok, action, target = m.groups()
            if lhs_tok == "last_result":
                skind, subj = "var", LASTRESULT_VAR
            elif lhs_tok.startswith("flag("):
                skind, subj = "flag", _parse_int(lhs_tok[5:-1])
            elif lhs_tok.startswith("var("):
                skind, subj = "var", _parse_int(lhs_tok[4:-1])
            else:
                skind, subj = "vars", _parse_int(lhs_tok[5:-1])

            if rhs_tok.startswith("var(") and rhs_tok.endswith(")"):
                rhs = _parse_int(rhs_tok[4:-1])
            else:
                rhs = _parse_int(rhs_tok)
            current.statements.append(
                IfCondStmt(
                    subject_kind=skind,
                    subject=subj,
                    op=op,
                    rhs=rhs,
                    action=action,
                    target_label=target,
                )
            )
            continue

        m = _GIVE_RE.match(line)
        if m:
            item_id = _parse_int(m.group(1))
            qty = _parse_int(m.group(2)) if m.group(2) else 1
            mode = m.group(3) or "obtain_item"
            if mode == "obtain":
                mode = "obtain_item"
            elif mode == "find":
                mode = "find_item"
            if mode not in ("obtain_item", "find_item"):
                raise ScriptCompileError(f"Line {lineno}: unknown giveitem mode {mode!r}")
            current.statements.append(GiveItemStmt(item_id=item_id, quantity=qty, mode=mode))
            continue

        m = _MOVE_RE.match(line)
        if m:
            obj_id = _parse_int(m.group(1))
            raw_steps = [s.strip() for s in m.group(2).split(",") if s.strip()]
            wait = (m.group(3) or "wait") == "wait"
            current.statements.append(MoveStmt(object_id=obj_id, steps=tuple(raw_steps), wait=wait))
            continue

        if line.startswith("trainerbattle "):
            kv = _parse_kv_pairs(line[len("trainerbattle ") :])
            bkind = _parse_int(kv["kind"])
            tid = _parse_int(kv["id"])
            lid = _parse_int(kv.get("local", "0"))
            intro = _unquote(kv["intro"])
            defeat = _unquote(kv["defeat"]) if "defeat" in kv else None
            extra = _unquote(kv["extra"]) if "extra" in kv else None
            after = kv.get("after")
            current.statements.append(
                TrainerBattleStmt(
                    battle_kind=bkind,
                    trainer_id=tid,
                    local_id=lid,
                    intro_text=intro,
                    defeat_text=defeat,
                    extra_text=extra,
                    after_label=after,
                )
            )
            continue

        parts = line.split(None, 1)
        cmd_name = parts[0]
        args: list[int | str] = []
        if len(parts) > 1:
            for tok in parts[1].split(","):
                t = tok.strip()
                if not t:
                    continue
                if t.startswith("@"):
                    args.append(t)
                else:
                    args.append(_parse_int(t))
        current.statements.append(CommandStmt(name=cmd_name, args=tuple(args)))

    if not blocks:
        raise ScriptCompileError("Script program has no statements or blocks")
    return ScriptProgram(entry_label=blocks[0].label, blocks=blocks)


def compile_script(
    program: ScriptProgram | str,
    *,
    base_offset: int | None = None,
    base_rom: bytes | bytearray | None = None,
    rom_base: int = ROM_BASE,
    max_line_px: int | None = 208,
    max_lines: int | None = 2,
    fonts: FontWidths | None = None,
    max_bytes: int | None = None,
    extra_opcodes: Mapping[int, OpcodeSpec] | None = None,
) -> CompiledScript:
    """Compile a :class:`ScriptProgram` (or DSL string) into binary GBA script + PCS + movement bytes.

    If ``base_rom`` is provided and ``base_offset`` is ``None``, automatically allocates space from
    the first free ``0xFF`` run in ``base_rom`` (starting at ``>= 0x200``) that fits the compiled
    payload, applies the bytes, and builds a SHA-256-guarded operation spec.
    """
    prog = parse_script(program) if isinstance(program, str) else program
    _, by_name = build_opcode_tables(extra_opcodes)
    known_labels = {b.label for b in prog.blocks}

    # Collect unique PCS strings and movement sequences in deterministic first-seen order.
    unique_strings: list[str] = []
    encoded_strings: dict[str, bytes] = {}
    unique_moves: list[tuple[str, ...]] = []
    encoded_moves: dict[tuple[str, ...], bytes] = {}

    def register_text(txt: str, *, check_box: bool = True) -> None:
        if txt in encoded_strings:
            return
        raw, bad = pcs_encode(txt, terminate=True)
        if bad:
            raise ScriptCompileError(f"Unencodable PCS characters {bad!r} in {txt!r}")
        if check_box and max_line_px is not None:
            rep = lint_text(txt, fonts=fonts, max_line_px=max_line_px, max_lines=max_lines)
            if not rep.ok:
                raise ScriptCompileError(
                    f"Dialogue width gate failed ({rep.max_line_px}px > {max_line_px}px or lines overflow) for {txt!r}"
                )
        unique_strings.append(txt)
        encoded_strings[txt] = raw

    def register_move(steps: tuple[str, ...]) -> None:
        if steps not in encoded_moves:
            encoded_moves[steps] = encode_movement(steps)
            unique_moves.append(steps)

    # First pass: compute exact byte size of every script block and validate all labels & strings.
    block_rel_offsets: dict[str, int] = {}
    cursor = 0

    for block in prog.blocks:
        block_rel_offsets[block.label] = cursor
        for st in block.statements:
            if isinstance(st, SayStmt):
                register_text(st.text, check_box=(st.message_kind != "sign"))
                cursor += 9 if st.message_kind == "prepare" else 8  # preparemsg(5)+waitmsg(1)+waitkeypress(1)? 7!
                if st.message_kind == "prepare":
                    cursor -= 2  # 5 + 1 + 1 = 7 bytes
            elif isinstance(st, BufferTextStmt):
                register_text(st.text, check_box=False)
                cursor += 6
            elif isinstance(st, IfCondStmt):
                if st.op not in COND_OP_TO_CODE:
                    raise ScriptCompileError(f"Unknown comparison operator: {st.op!r}")
                if st.target_label not in known_labels:
                    raise ScriptCompileError(f"Undefined target label: {st.target_label!r}")
                cond_prefix = 3 if st.subject_kind == "flag" else 5
                cursor += cond_prefix + 6
            elif isinstance(st, GiveItemStmt):
                cursor += 5 + 5 + 2
            elif isinstance(st, MoveStmt):
                register_move(st.steps)
                cursor += 7 + (3 if st.wait else 0)
            elif isinstance(st, TrainerBattleStmt):
                ptypes = TRAINER_BATTLE_LAYOUTS.get(st.battle_kind, ("tptr", "tptr"))
                register_text(st.intro_text)
                if "tptr" in ptypes[1:] and st.defeat_text is not None:
                    register_text(st.defeat_text)
                if ptypes.count("tptr") >= 3 and st.extra_text is not None:
                    register_text(st.extra_text)
                if "sptr" in ptypes and st.after_label and st.after_label.startswith("@"):
                    if st.after_label not in known_labels:
                        raise ScriptCompileError(f"Undefined trainerbattle after-label: {st.after_label!r}")
                cursor += 6 + 4 * len(ptypes)
            elif isinstance(st, CommandStmt):
                if st.name == "raw":
                    cursor += len(st.args)
                else:
                    spec = by_name.get(st.name)
                    if spec is None:
                        raise ScriptCompileError(f"Unknown script command: {st.name!r}")
                    if len(st.args) != len(spec.params):
                        raise ScriptCompileError(
                            f"Command {st.name!r} expects {len(spec.params)} args, got {len(st.args)}"
                        )
                    for pt, arg in zip(spec.params, st.args, strict=True):
                        if isinstance(arg, str):
                            if pt != "sptr" or arg not in known_labels:
                                raise ScriptCompileError(f"Invalid label argument {arg!r} for {st.name!r}")
                        cursor += PARAM_BYTE_WIDTH[pt]
                    cursor += 1

    # Lay out movement blocks, then PCS string pool right after script bytecode.
    move_rel_offsets: dict[tuple[str, ...], int] = {}
    for steps in unique_moves:
        move_rel_offsets[steps] = cursor
        cursor += len(encoded_moves[steps])

    str_rel_offsets: dict[str, int] = {}
    for txt in unique_strings:
        str_rel_offsets[txt] = cursor
        cursor += len(encoded_strings[txt])

    total_bytes = cursor
    if max_bytes is not None and total_bytes > max_bytes:
        raise ScriptCompileError(f"Compiled script requires {total_bytes} B, exceeding max_bytes={max_bytes} B")

    # Resolve target base offset (explicit or allocated from base_rom free 0xFF pool).
    if base_offset is None:
        if base_rom is None:
            base_offset = 0x001000
        else:
            chosen: int | None = None
            for lo, hi in find_free_runs(base_rom, fill_byte=0xFF, min_len=total_bytes + 4):
                aligned_lo = max(0x200, (lo + 3) & ~3)
                if hi - aligned_lo >= total_bytes:
                    chosen = aligned_lo
                    break
            if chosen is None:
                raise ScriptCompileError(f"No free 0xFF run in base_rom large enough for {total_bytes} B")
            base_offset = chosen

    block_abs = {lbl: base_offset + rel for lbl, rel in block_rel_offsets.items()}
    move_abs = {steps: base_offset + rel for steps, rel in move_rel_offsets.items()}
    str_abs = {txt: base_offset + rel for txt, rel in str_rel_offsets.items()}

    # Second pass: emit linked bytecode + movement bytes + PCS strings.
    out = bytearray()
    for block in prog.blocks:
        for st in block.statements:
            if isinstance(st, SayStmt):
                tbus = offset_to_bus(str_abs[st.text], rom_base=rom_base)
                if st.message_kind == "prepare":
                    out.append(0x67)
                    out.extend(struct.pack("<I", tbus))
                    out.append(0x66)
                    out.append(0x6E)
                else:
                    out.append(0x0F)
                    out.append(0x00)
                    out.extend(struct.pack("<I", tbus))
                    out.append(0x09)
                    out.append(CALLSTD_KIND_TO_CODE[st.message_kind])
            elif isinstance(st, BufferTextStmt):
                tbus = offset_to_bus(str_abs[st.text], rom_base=rom_base)
                out.append(0x85)
                out.extend(pack_param("u8", st.slot))
                out.extend(struct.pack("<I", tbus))
            elif isinstance(st, IfCondStmt):
                if st.subject_kind == "flag":
                    out.append(0x2B)
                    out.extend(pack_param("u16", st.subject))
                elif st.subject_kind == "var":
                    out.append(0x21)
                    out.extend(pack_param("u16", st.subject))
                    out.extend(pack_param("u16", st.rhs))
                else:
                    out.append(0x22)
                    out.extend(pack_param("u16", st.subject))
                    out.extend(pack_param("u16", st.rhs))
                out.append(0x06 if st.action == "goto" else 0x07)
                out.append(COND_OP_TO_CODE[st.op])
                out.extend(struct.pack("<I", offset_to_bus(block_abs[st.target_label], rom_base=rom_base)))
            elif isinstance(st, GiveItemStmt):
                out.append(0x1A)
                out.extend(struct.pack("<HH", 0x8000, st.item_id))
                out.append(0x1A)
                out.extend(struct.pack("<HH", 0x8001, st.quantity))
                out.append(0x09)
                out.append(CALLSTD_KIND_TO_CODE[st.mode])
            elif isinstance(st, MoveStmt):
                out.append(0x4F)
                out.extend(pack_param("u16", st.object_id))
                out.extend(struct.pack("<I", offset_to_bus(move_abs[st.steps], rom_base=rom_base)))
                if st.wait:
                    out.append(0x51)
                    out.extend(pack_param("u16", st.object_id))
            elif isinstance(st, TrainerBattleStmt):
                ptypes = TRAINER_BATTLE_LAYOUTS.get(st.battle_kind, ("tptr", "tptr"))
                out.append(0x5C)
                out.extend(pack_param("u8", st.battle_kind))
                out.extend(pack_param("u16", st.trainer_id))
                out.extend(pack_param("u16", st.local_id))
                texts = [st.intro_text, st.defeat_text or st.intro_text, st.extra_text or st.intro_text]
                t_idx = 0
                for pt in ptypes:
                    if pt == "tptr":
                        txt = texts[t_idx]
                        register_text(txt)
                        out.extend(struct.pack("<I", offset_to_bus(str_abs[txt], rom_base=rom_base)))
                        t_idx += 1
                    else:
                        if st.after_label and st.after_label.startswith("@"):
                            abus = offset_to_bus(block_abs[st.after_label], rom_base=rom_base)
                        elif st.after_label:
                            abus = int(st.after_label, 0)
                        else:
                            abus = offset_to_bus(block_abs[prog.entry_label], rom_base=rom_base)
                        out.extend(struct.pack("<I", abus))
            elif isinstance(st, CommandStmt):
                if st.name == "raw":
                    for arg in st.args:
                        out.extend(pack_param("u8", int(arg)))
                else:
                    spec = by_name[st.name]
                    out.append(spec.code)
                    for pt, arg in zip(spec.params, st.args, strict=True):
                        if isinstance(arg, str):
                            val = offset_to_bus(block_abs[arg], rom_base=rom_base)
                        else:
                            val = arg
                        out.extend(pack_param(pt, val))

    for steps in unique_moves:
        out.extend(encoded_moves[steps])
    for txt in unique_strings:
        out.extend(encoded_strings[txt])

    payload = bytes(out)
    assert len(payload) == total_bytes

    patched_bytes: bytes | None = None
    ops_spec: dict | None = None
    if base_rom is not None:
        if base_offset < 0xC0 or base_offset + total_bytes > len(base_rom):
            raise ScriptCompileError(
                f"Target range [0x{base_offset:X}, 0x{base_offset + total_bytes:X}) outside writable base_rom"
            )
        buf = bytearray(base_rom)
        buf[base_offset : base_offset + total_bytes] = payload
        patched_bytes = bytes(buf)
        if patched_bytes != bytes(base_rom):
            ops_spec = operations_from_diff(bytes(base_rom), patched_bytes)

    return CompiledScript(
        entry_offset=block_abs[prog.entry_label],
        total_bytes=total_bytes,
        block_offsets=block_abs,
        string_offsets=str_abs,
        movement_offsets=move_abs,
        payload=payload,
        patched_rom=patched_bytes,
        operations_spec=ops_spec,
    )
