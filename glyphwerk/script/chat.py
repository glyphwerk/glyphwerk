"""Branching chat-thread projection and editor for event scripts (Ember-Gold E5).

Projects a :class:`~glyphwerk.script.lang.ScriptProgram` into a clean, branching
conversation graph (:class:`ChatGraph`) suitable for a Studio chat view or
Markdown review, and writes bubble text edits back into the underlying script
AST without disturbing flags, variables, item rewards, or movements.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass

from glyphwerk.codec.pcs import encode as pcs_encode
from glyphwerk.codec.width import FontWidths, lint_text
from glyphwerk.script.lang import (
    BufferTextStmt,
    CommandStmt,
    GiveItemStmt,
    IfCondStmt,
    MoveStmt,
    SayStmt,
    ScriptBlock,
    ScriptCompileError,
    ScriptProgram,
    Statement,
    TrainerBattleStmt,
)
from glyphwerk.script.opcodes import LASTRESULT_VAR

_SPEAKER_PREFIX_RE = re.compile(r"^([A-ZÄÖÜ][A-Za-zÄÖÜäöüß0-9_ .-]{1,24}):\s+(.*)$", re.S)


@dataclass(frozen=True)
class ChatNode:
    node_id: str
    block_label: str
    stmt_index: int
    kind: str  # "dialogue" | "question" | "choice" | "battle" | "condition" | "end"
    speaker: str
    text: str | None
    defeat_text: str | None = None
    message_kind: str | None = None
    effects: tuple[str, ...] = ()
    line_widths: tuple[int, ...] = ()
    max_line_px: int = 0
    overflow: bool = False


@dataclass(frozen=True)
class ChatEdge:
    source: str
    target: str
    label: str


@dataclass(frozen=True)
class ChatGraph:
    entry_node_id: str | None
    nodes: tuple[ChatNode, ...]
    edges: tuple[ChatEdge, ...]

    def node_by_id(self) -> dict[str, ChatNode]:
        return {n.node_id: n for n in self.nodes}


def _summarize_effect(st: Statement) -> str | None:
    if isinstance(st, GiveItemStmt):
        return f"giveitem 0x{st.item_id:04X} x{st.quantity} ({st.mode})"
    if isinstance(st, MoveStmt):
        return f"move 0x{st.object_id:04X} [{', '.join(st.steps)}]"
    if isinstance(st, BufferTextStmt):
        return f"buffer[{st.slot}]={st.text!r}"
    if isinstance(st, CommandStmt):
        if st.name in ("setflag", "clearflag") and st.args:
            return f"{st.name} 0x{int(st.args[0]):04X}"
        if st.name in ("setvar", "addvar", "subvar") and len(st.args) >= 2:
            return f"{st.name} 0x{int(st.args[0]):04X}, {st.args[1]}"
        if st.name in ("warp", "warpsilent") and len(st.args) >= 5:
            return f"{st.name} {st.args[0]}.{st.args[1]} ({st.args[3]},{st.args[4]})"
    return None


def _cond_label(st: IfCondStmt) -> str:
    if st.subject_kind == "flag":
        return f"flag(0x{st.subject:04X}) {st.op} {st.rhs}"
    if st.subject_kind == "var" and st.subject == LASTRESULT_VAR:
        return f"result {st.op} {st.rhs}"
    if st.subject_kind == "var":
        return f"var(0x{st.subject:04X}) {st.op} {st.rhs}"
    return f"vars(0x{st.subject:04X}) {st.op} var(0x{st.rhs:04X})"


def _negate_op(op: str) -> str:
    return {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}.get(op, f"not({op})")


def build_chat_graph(
    program: ScriptProgram,
    *,
    default_speaker: str = "NPC",
    speakers: Mapping[str, str] | None = None,
    detect_speaker_prefix: bool = False,
    max_line_px: int = 208,
    max_lines: int = 2,
    fonts: FontWidths | None = None,
) -> ChatGraph:
    """Project a :class:`ScriptProgram` into a branching :class:`ChatGraph`."""
    nodes: list[ChatNode] = []
    block_first_node: dict[str, str] = {}
    pending_edges: list[tuple[str, str, str]] = []  # (src_node_id, target_block_or_node, edge_label)

    def measure(txt: str | None, mkind: str | None) -> tuple[tuple[int, ...], int, bool]:
        if not txt:
            return (), 0, False
        limit_lines = None if mkind == "sign" else max_lines
        rep = lint_text(txt, fonts=fonts, max_line_px=max_line_px, max_lines=limit_lines)
        return tuple(rep.line_widths), rep.max_line_px, not rep.ok

    def resolve_speaker(block_lbl: str, explicit: str | None, text: str | None) -> str:
        if explicit:
            return explicit
        if speakers and block_lbl in speakers:
            return speakers[block_lbl]
        if detect_speaker_prefix and text:
            m = _SPEAKER_PREFIX_RE.match(text)
            if m:
                return m.group(1)
        return default_speaker

    for block in program.blocks:
        stmts = block.statements
        effects_buf: list[str] = []
        prev_in_block: tuple[str, str] | None = None  # (node_id, edge_label)
        prompt_context: str | None = None  # "yesno" | "choice" | None
        i = 0
        n = len(stmts)

        def attach_node(node: ChatNode, next_edge_label: str | None = "next") -> None:
            nonlocal prev_in_block
            nodes.append(node)
            if node.block_label not in block_first_node:
                block_first_node[node.block_label] = node.node_id
            if prev_in_block is not None:
                pending_edges.append((prev_in_block[0], f"node:{node.node_id}", prev_in_block[1]))
            prev_in_block = (node.node_id, next_edge_label) if next_edge_label is not None else None

        while i < n:
            st = stmts[i]
            eff = _summarize_effect(st)
            if eff is not None:
                effects_buf.append(eff)
                i += 1
                continue

            if isinstance(st, SayStmt):
                is_q = st.message_kind == "yesno"
                if (
                    not is_q
                    and i + 1 < n
                    and isinstance(stmts[i + 1], CommandStmt)
                    and stmts[i + 1].name == "yesnobox"
                ):
                    is_q = True
                lw, mpx, ovf = measure(st.text, st.message_kind)
                nid = f"{block.label[1:]}_{i}"
                node = ChatNode(
                    node_id=nid,
                    block_label=block.label,
                    stmt_index=i,
                    kind="question" if is_q else "dialogue",
                    speaker=resolve_speaker(block.label, st.speaker, st.text),
                    text=st.text,
                    message_kind=st.message_kind,
                    effects=tuple(effects_buf),
                    line_widths=lw,
                    max_line_px=mpx,
                    overflow=ovf,
                )
                effects_buf.clear()
                prompt_context = "yesno" if is_q else None
                attach_node(node, "next")
                if is_q and i + 1 < n and isinstance(stmts[i + 1], CommandStmt) and stmts[i + 1].name == "yesnobox":
                    i += 2
                else:
                    i += 1
                continue

            if isinstance(st, CommandStmt) and st.name in ("yesnobox", "multichoice"):
                is_mc = st.name == "multichoice"
                nid = f"{block.label[1:]}_{i}"
                choice_desc = f"multichoice(id={st.args[2]})" if (is_mc and len(st.args) >= 3) else "yesnobox"
                node = ChatNode(
                    node_id=nid,
                    block_label=block.label,
                    stmt_index=i,
                    kind="choice" if is_mc else "question",
                    speaker="Player",
                    text=choice_desc,
                    effects=tuple(effects_buf),
                )
                effects_buf.clear()
                prompt_context = "choice" if is_mc else "yesno"
                attach_node(node, "next")
                i += 1
                continue

            if isinstance(st, TrainerBattleStmt):
                lw, mpx, ovf = measure(st.intro_text, "npc")
                dlw, dmpx, dovf = measure(st.defeat_text, "npc")
                nid = f"{block.label[1:]}_{i}"
                node = ChatNode(
                    node_id=nid,
                    block_label=block.label,
                    stmt_index=i,
                    kind="battle",
                    speaker=resolve_speaker(block.label, None, st.intro_text),
                    text=st.intro_text,
                    defeat_text=st.defeat_text,
                    message_kind=f"trainer_0x{st.trainer_id:04X}",
                    effects=tuple(effects_buf),
                    line_widths=lw or dlw,
                    max_line_px=max(mpx, dmpx),
                    overflow=ovf or dovf,
                )
                effects_buf.clear()
                attach_node(node, "win")
                if st.after_label and st.after_label.startswith("@"):
                    pending_edges.append((nid, f"block:{st.after_label}", "after_battle"))
                prompt_context = None
                i += 1
                continue

            if isinstance(st, IfCondStmt):
                # When immediately following a Yes/No or Multichoice prompt on LASTRESULT, attach labeled edges directly!
                if (
                    prompt_context in ("yesno", "choice")
                    and prev_in_block is not None
                    and st.subject_kind == "var"
                    and st.subject == LASTRESULT_VAR
                ):
                    q_nid = prev_in_block[0]
                    if prompt_context == "yesno" and st.op in ("==", "!=") and st.rhs in (0, 1):
                        taken_yes = (st.op == "==" and st.rhs == 1) or (st.op == "!=" and st.rhs == 0)
                        taken_lbl = "Yes" if taken_yes else "No"
                        fall_lbl = "No" if taken_yes else "Yes"
                        pending_edges.append((q_nid, f"block:{st.target_label}", taken_lbl))
                        prev_in_block = (q_nid, fall_lbl)
                        prompt_context = None
                        i += 1
                        continue
                    if prompt_context == "choice" and st.op == "==":
                        pending_edges.append((q_nid, f"block:{st.target_label}", f"Choice {st.rhs}"))
                        prev_in_block = (q_nid, "Default")
                        i += 1
                        continue

                # General state condition node (flag or variable check).
                nid = f"{block.label[1:]}_{i}"
                clbl = _cond_label(st)
                node = ChatNode(
                    node_id=nid,
                    block_label=block.label,
                    stmt_index=i,
                    kind="condition",
                    speaker="System",
                    text=clbl,
                    effects=tuple(effects_buf),
                )
                effects_buf.clear()
                edge_prefix = "call: " if st.action == "call" else ""
                fall_lbl = "after_call" if st.action == "call" else f"else ({_negate_op(st.op)})"
                attach_node(node, fall_lbl)
                pending_edges.append((nid, f"block:{st.target_label}", f"{edge_prefix}{clbl}"))
                prompt_context = None
                i += 1
                continue

            if isinstance(st, CommandStmt) and st.name in ("goto", "call") and st.args and isinstance(st.args[0], str):
                target_lbl = st.args[0]
                if prev_in_block is None:
                    nid = f"{block.label[1:]}_{i}"
                    node = ChatNode(
                        node_id=nid,
                        block_label=block.label,
                        stmt_index=i,
                        kind="action",
                        speaker="System",
                        text=f"{st.name} {target_lbl}",
                        effects=tuple(effects_buf),
                    )
                    effects_buf.clear()
                    attach_node(node, None)
                    src_nid = nid
                    elbl = st.name
                else:
                    src_nid, elbl = prev_in_block
                    if st.name == "call":
                        elbl = f"call ({elbl})"
                pending_edges.append((src_nid, f"block:{target_lbl}", elbl))
                if st.name == "goto":
                    prev_in_block = None
                else:
                    prev_in_block = (src_nid, "next")
                prompt_context = None
                i += 1
                continue

            if isinstance(st, CommandStmt) and st.name in ("end", "return", "gotostd"):
                if effects_buf or block.label not in block_first_node:
                    nid = f"{block.label[1:]}_{i}"
                    node = ChatNode(
                        node_id=nid,
                        block_label=block.label,
                        stmt_index=i,
                        kind="end",
                        speaker="System",
                        text=st.name,
                        effects=tuple(effects_buf),
                    )
                    effects_buf.clear()
                    attach_node(node, None)
                else:
                    prev_in_block = None
                prompt_context = None
                i += 1
                continue

            i += 1

    # Resolve block targets to first node IDs.
    resolved_edges: list[ChatEdge] = []
    seen_edges: set[tuple[str, str, str]] = set()
    for src, dst_spec, elbl in pending_edges:
        if dst_spec.startswith("node:"):
            dst = dst_spec[5:]
        elif dst_spec.startswith("block:"):
            blbl = dst_spec[6:]
            if blbl not in block_first_node:
                continue
            dst = block_first_node[blbl]
        else:
            continue
        key = (src, dst, elbl)
        if key not in seen_edges:
            seen_edges.add(key)
            resolved_edges.append(ChatEdge(source=src, target=dst, label=elbl))

    entry_nid = block_first_node.get(program.entry_label) or (nodes[0].node_id if nodes else None)
    return ChatGraph(entry_node_id=entry_nid, nodes=tuple(nodes), edges=tuple(resolved_edges))


def apply_chat_edits(
    program: ScriptProgram,
    edits: Mapping[str, str],
    *,
    max_line_px: int | None = 208,
    max_lines: int | None = 2,
    fonts: FontWidths | None = None,
) -> ScriptProgram:
    """Apply chat bubble edits keyed by ``node_id`` (or ``node_id:defeat``) back to a :class:`ScriptProgram`.

    Validates PCS encodability and proportional pixel width before mutating a cloned program.
    """
    cloned = ScriptProgram(
        entry_label=program.entry_label,
        blocks=[ScriptBlock(label=b.label, statements=copy.deepcopy(b.statements), origin_offset=b.origin_offset) for b in program.blocks],
    )
    by_label = cloned.block_map()

    def validate_text(txt: str, mkind: str | None) -> None:
        _, bad = pcs_encode(txt, terminate=True)
        if bad:
            raise ScriptCompileError(f"Unencodable PCS characters {bad!r} in chat edit {txt!r}")
        if max_line_px is not None and mkind != "sign":
            rep = lint_text(txt, fonts=fonts, max_line_px=max_line_px, max_lines=max_lines)
            if not rep.ok:
                raise ScriptCompileError(
                    f"Chat bubble exceeds box limits ({rep.max_line_px}px > {max_line_px}px or line count) for {txt!r}"
                )

    for raw_key, new_text in edits.items():
        is_defeat = raw_key.endswith(":defeat")
        nid = raw_key[: -len(":defeat")] if is_defeat else raw_key
        if "_" not in nid:
            raise ScriptCompileError(f"Invalid chat node_id: {raw_key!r}")
        lbl_body, idx_str = nid.rsplit("_", 1)
        blbl = f"@{lbl_body}"
        if blbl not in by_label:
            raise ScriptCompileError(f"Unknown block in chat node_id: {raw_key!r}")
        block = by_label[blbl]
        idx = int(idx_str)
        if not (0 <= idx < len(block.statements)):
            raise ScriptCompileError(f"Statement index out of range in chat node_id: {raw_key!r}")
        st = block.statements[idx]
        if isinstance(st, SayStmt):
            if is_defeat:
                raise ScriptCompileError(f"Node {nid!r} is a SayStmt, not a trainerbattle with :defeat")
            validate_text(new_text, st.message_kind)
            block.statements[idx] = SayStmt(text=new_text, message_kind=st.message_kind, speaker=st.speaker)
        elif isinstance(st, TrainerBattleStmt):
            validate_text(new_text, "npc")
            if is_defeat:
                block.statements[idx] = TrainerBattleStmt(
                    battle_kind=st.battle_kind,
                    trainer_id=st.trainer_id,
                    local_id=st.local_id,
                    intro_text=st.intro_text,
                    defeat_text=new_text,
                    extra_text=st.extra_text,
                    after_label=st.after_label,
                )
            else:
                block.statements[idx] = TrainerBattleStmt(
                    battle_kind=st.battle_kind,
                    trainer_id=st.trainer_id,
                    local_id=st.local_id,
                    intro_text=new_text,
                    defeat_text=st.defeat_text,
                    extra_text=st.extra_text,
                    after_label=st.after_label,
                )
        else:
            raise ScriptCompileError(f"Chat node {nid!r} is not an editable dialogue or battle node")

    return cloned


def chat_to_dict(graph: ChatGraph) -> dict:
    """Serialize a :class:`ChatGraph` to a JSON-compatible dictionary for Studio / web views."""
    return {
        "entry_node_id": graph.entry_node_id,
        "nodes": [asdict(n) for n in graph.nodes],
        "edges": [asdict(e) for e in graph.edges],
    }


def render_chat_markdown(graph: ChatGraph) -> str:
    """Render a :class:`ChatGraph` as a readable chat transcript with branch arrows."""
    outgoing: dict[str, list[ChatEdge]] = {}
    for e in graph.edges:
        outgoing.setdefault(e.source, []).append(e)

    lines: list[str] = ["# Conversation Chat View", ""]
    for node in graph.nodes:
        badge = f" `{node.max_line_px}px`" if node.max_line_px else ""
        warn = " **[OVERFLOW]**" if node.overflow else ""
        lines.append(f"- **`[{node.node_id}]` {node.speaker}** (*{node.kind}*{badge}{warn})")
        for fx in node.effects:
            lines.append(f"  - *Effect:* `{fx}`")
        if node.text is not None:
            formatted = node.text.replace("\\n", " / ").replace("\n", " / ")
            lines.append(f"  - > {formatted}")
        if node.defeat_text is not None:
            formatted_def = node.defeat_text.replace("\\n", " / ").replace("\n", " / ")
            lines.append(f"  - > *(Defeat)* {formatted_def}")
        for e in outgoing.get(node.node_id, []):
            lines.append(f"  - -> **{e.label}**: `{e.target}`")
    return "\n".join(lines) + "\n"
