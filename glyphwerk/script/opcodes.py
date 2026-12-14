"""Clean-room GBA Gen-3 event script opcode specifications and binary helpers.

Covers standard GBA Gen-3 event script commands (control flow, dialogue, flags,
variables, item rewards, movement lists, and trainer encounters) without any
game-specific hardcoded ROM offsets. Custom hack opcodes can be registered via
``extra_opcodes`` from a game profile.
"""
from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

ROM_BASE = 0x08000000
MOVEMENT_END = 0xFE
LASTRESULT_VAR = 0x800D


@dataclass(frozen=True)
class OpcodeSpec:
    """Binary format of one event script instruction.

    Parameter tokens:
      - ``"u8"``: 1-byte unsigned int
      - ``"u16"``: 2-byte little-endian unsigned int
      - ``"u32"``: 4-byte little-endian unsigned int
      - ``"ptr"``: 4-byte GBA bus pointer (generic; bank-dependent in ``loadpointer``)
      - ``"sptr"``: 4-byte GBA bus pointer targeting another script block
      - ``"tptr"``: 4-byte GBA bus pointer targeting a PCS text string
      - ``"mptr"``: 4-byte GBA bus pointer targeting a ``0xFE``-terminated movement list
    """

    code: int
    name: str
    params: tuple[str, ...] = ()
    terminates: bool = False
    branches: bool = False


COND_CODE_TO_OP: dict[int, str] = {
    0x00: "<",
    0x01: "==",
    0x02: ">",
    0x03: "<=",
    0x04: ">=",
    0x05: "!=",
}
COND_OP_TO_CODE: dict[str, int] = {v: k for k, v in COND_CODE_TO_OP.items()}

CALLSTD_CODE_TO_KIND: dict[int, str] = {
    0x00: "obtain_item",
    0x01: "find_item",
    0x02: "npc",
    0x03: "sign",
    0x04: "default",
    0x05: "yesno",
    0x06: "autoclose",
}
CALLSTD_KIND_TO_CODE: dict[str, int] = {v: k for k, v in CALLSTD_CODE_TO_KIND.items()}

MOVEMENT_BYTE_TO_NAME: dict[int, str] = {
    0x00: "face_down",
    0x01: "face_up",
    0x02: "face_left",
    0x03: "face_right",
    0x08: "step_down_slow",
    0x09: "step_up_slow",
    0x0A: "step_left_slow",
    0x0B: "step_right_slow",
    0x10: "walk_down",
    0x11: "walk_up",
    0x12: "walk_left",
    0x13: "walk_right",
    0x1D: "run_down",
    0x1E: "run_up",
    0x1F: "run_left",
    0x20: "run_right",
    0x62: "exclamation",
    0x63: "question",
    0x64: "heart",
    0xFE: "end",
}
MOVEMENT_NAME_TO_BYTE: dict[str, int] = {v: k for k, v in MOVEMENT_BYTE_TO_NAME.items()}

# Format facts of the Gen-3 engine, compiled from public command references; no code copied.
# Trainer battle opcode (0x5C) has variable trailing pointers selected by sub-kind.
TRAINER_BATTLE_OPCODE = 0x5C

# Trainer battle sub-kinds (opcode 0x5C): trailing pointer layout after (kind:u8, id:u16, local_id:u16).
TRAINER_BATTLE_LAYOUTS: dict[int, tuple[str, ...]] = {
    0x00: ("tptr", "tptr"),
    0x01: ("tptr", "tptr", "sptr"),
    0x02: ("tptr", "tptr", "sptr"),
    0x03: ("tptr",),
    0x04: ("tptr", "tptr", "tptr"),
    0x05: ("tptr", "tptr"),
    0x06: ("tptr", "tptr", "tptr", "sptr"),
    0x07: ("tptr", "tptr", "tptr", "sptr"),
    0x08: ("tptr", "tptr", "tptr", "sptr"),
    0x09: ("tptr", "tptr"),
}

# Fixed-layout standard Gen-3 event script opcodes (variable-length 0x5C trainerbattle
# is handled via TRAINER_BATTLE_OPCODE / TRAINER_BATTLE_LAYOUTS above).
STANDARD_OPCODES: tuple[OpcodeSpec, ...] = (
    OpcodeSpec(0x00, "nop"),
    OpcodeSpec(0x01, "nop1"),
    OpcodeSpec(0x02, "end", terminates=True),
    OpcodeSpec(0x03, "return", terminates=True),
    OpcodeSpec(0x04, "call", ("sptr",), branches=True),
    OpcodeSpec(0x05, "goto", ("sptr",), terminates=True, branches=True),
    OpcodeSpec(0x06, "if_goto", ("u8", "sptr"), branches=True),
    OpcodeSpec(0x07, "if_call", ("u8", "sptr"), branches=True),
    OpcodeSpec(0x08, "gotostd", ("u8",), terminates=True),
    OpcodeSpec(0x09, "callstd", ("u8",)),
    OpcodeSpec(0x0A, "gotostdif", ("u8", "u8")),
    OpcodeSpec(0x0B, "callstdif", ("u8", "u8")),
    OpcodeSpec(0x0F, "loadpointer", ("u8", "ptr")),
    OpcodeSpec(0x12, "loadbytefrompointer", ("u8", "ptr")),
    OpcodeSpec(0x16, "setvar", ("u16", "u16")),
    OpcodeSpec(0x17, "addvar", ("u16", "u16")),
    OpcodeSpec(0x18, "subvar", ("u16", "u16")),
    OpcodeSpec(0x19, "copyvar", ("u16", "u16")),
    OpcodeSpec(0x1A, "copyvarifnotzero", ("u16", "u16")),
    OpcodeSpec(0x21, "compare", ("u16", "u16")),
    OpcodeSpec(0x22, "comparevars", ("u16", "u16")),
    OpcodeSpec(0x25, "special", ("u16",)),
    OpcodeSpec(0x26, "specialvar", ("u16", "u16")),
    OpcodeSpec(0x27, "waitstate"),
    OpcodeSpec(0x28, "pause", ("u16",)),
    OpcodeSpec(0x29, "setflag", ("u16",)),
    OpcodeSpec(0x2A, "clearflag", ("u16",)),
    OpcodeSpec(0x2B, "checkflag", ("u16",)),
    OpcodeSpec(0x2F, "playse", ("u16",)),
    OpcodeSpec(0x30, "waitse"),
    OpcodeSpec(0x31, "playfanfare", ("u16",)),
    OpcodeSpec(0x32, "waitfanfare"),
    OpcodeSpec(0x33, "playbgm", ("u16", "u8")),
    OpcodeSpec(0x38, "fadedefaultbgm"),
    OpcodeSpec(0x39, "warp", ("u8", "u8", "u8", "u16", "u16")),
    OpcodeSpec(0x3E, "warpsilent", ("u8", "u8", "u8", "u16", "u16")),
    OpcodeSpec(0x43, "getplayerxy", ("u16", "u16")),
    OpcodeSpec(0x4F, "applymovement", ("u16", "mptr")),
    OpcodeSpec(0x51, "waitmovement", ("u16",)),
    OpcodeSpec(0x53, "removeobject", ("u16",)),
    OpcodeSpec(0x54, "addobject", ("u16",)),
    OpcodeSpec(0x5A, "faceplayer"),
    OpcodeSpec(0x66, "waitmsg"),
    OpcodeSpec(0x67, "preparemsg", ("tptr",)),
    OpcodeSpec(0x68, "closeonkeypress"),
    OpcodeSpec(0x6A, "lock"),
    OpcodeSpec(0x6B, "lockall"),
    OpcodeSpec(0x6C, "release"),
    OpcodeSpec(0x6D, "releaseall"),
    OpcodeSpec(0x6E, "waitkeypress"),
    OpcodeSpec(0x6F, "yesnobox", ("u8", "u8")),
    OpcodeSpec(0x70, "multichoice", ("u8", "u8", "u8", "u8")),
    OpcodeSpec(0x79, "givemon", ("u16", "u8", "u16", "u32", "u32", "u8")),
    OpcodeSpec(0x83, "buffernumber", ("u8", "u16")),
    OpcodeSpec(0x85, "bufferstring", ("u8", "tptr")),
    OpcodeSpec(0x97, "fadescreen", ("u8",)),
)

OPCODES_BY_CODE: dict[int, OpcodeSpec] = {spec.code: spec for spec in STANDARD_OPCODES}
OPCODES_BY_NAME: dict[str, OpcodeSpec] = {spec.name: spec for spec in STANDARD_OPCODES}

PARAM_BYTE_WIDTH: dict[str, int] = {
    "u8": 1,
    "u16": 2,
    "u32": 4,
    "ptr": 4,
    "sptr": 4,
    "tptr": 4,
    "mptr": 4,
}


def build_opcode_tables(
    extra_opcodes: Mapping[int, OpcodeSpec] | None = None,
) -> tuple[dict[int, OpcodeSpec], dict[str, OpcodeSpec]]:
    """Merge standard Gen-3 opcodes with optional profile-supplied extensions."""
    by_code = dict(OPCODES_BY_CODE)
    if extra_opcodes:
        by_code.update(extra_opcodes)
    by_name = {spec.name: spec for spec in by_code.values()}
    return by_code, by_name


def bus_to_offset(word: int, rom_len: int, *, rom_base: int = ROM_BASE) -> int | None:
    """Convert a 32-bit GBA ROM bus pointer to a file offset, or ``None`` if outside ROM."""
    off = word - rom_base
    if 0 <= off < rom_len:
        return off
    return None


def offset_to_bus(offset: int, *, rom_base: int = ROM_BASE) -> int:
    """Convert a file offset to a 32-bit GBA ROM bus pointer."""
    if offset < 0:
        raise ValueError(f"Negative ROM offset: {offset}")
    return (rom_base + offset) & 0xFFFFFFFF


def read_movement_at(rom: bytes | bytearray, offset: int, *, max_steps: int = 256) -> tuple[tuple[str, ...], int]:
    """Decode a ``0xFE``-terminated movement list at ``offset`` into step names + byte length."""
    steps: list[str] = []
    pos = offset
    limit = min(len(rom), offset + max_steps)
    while pos < limit:
        b = rom[pos]
        pos += 1
        if b == MOVEMENT_END:
            return tuple(steps), pos - offset
        steps.append(MOVEMENT_BYTE_TO_NAME.get(b, f"0x{b:02X}"))
    raise ValueError(f"Unterminated movement list at 0x{offset:07X}")


def encode_movement(steps: tuple[str, ...] | list[str]) -> bytes:
    """Encode movement step names (or hex literals) into a ``0xFE``-terminated byte sequence."""
    out = bytearray()
    for step in steps:
        token = step.strip().lower()
        if not token or token == "end":
            continue
        if token in MOVEMENT_NAME_TO_BYTE:
            out.append(MOVEMENT_NAME_TO_BYTE[token])
        else:
            val = int(token, 0)
            if not (0 <= val <= 0xFD):
                raise ValueError(f"Movement byte out of range (0x00..0xFD): {step!r}")
            out.append(val)
    out.append(MOVEMENT_END)
    return bytes(out)


def unpack_param(rom: bytes | bytearray, pos: int, ptype: str) -> tuple[int, int]:
    """Read one instruction operand of ``ptype`` at ``pos`` -> ``(value, next_pos)``."""
    width = PARAM_BYTE_WIDTH[ptype]
    if pos + width > len(rom):
        raise ValueError(f"Truncated script operand {ptype} at 0x{pos:07X}")
    if width == 1:
        return rom[pos], pos + 1
    if width == 2:
        return struct.unpack_from("<H", rom, pos)[0], pos + 2
    return struct.unpack_from("<I", rom, pos)[0], pos + 4


def pack_param(ptype: str, value: int) -> bytes:
    """Pack one integer operand according to ``ptype``."""
    width = PARAM_BYTE_WIDTH[ptype]
    if width == 1:
        if not (0 <= value <= 0xFF):
            raise ValueError(f"u8 operand out of range: {value}")
        return bytes([value])
    if width == 2:
        if not (0 <= value <= 0xFFFF):
            raise ValueError(f"u16 operand out of range: {value}")
        return struct.pack("<H", value)
    if not (0 <= value <= 0xFFFFFFFF):
        raise ValueError(f"u32/ptr operand out of range: {value}")
    return struct.pack("<I", value)
