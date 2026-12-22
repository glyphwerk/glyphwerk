"""Game profile loader and schema validator."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from glyphwerk.script.opcodes import CALLSTD_KIND_TO_CODE, OPCODES_BY_NAME


def _parse_int(val: Any) -> int:
    if isinstance(val, bool):
        raise ValueError(f"Expected integer or hex string, got {val!r}")
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return int(val, 0)
    raise ValueError(f"Expected integer or hex string, got {val!r}")


_PLACEHOLDER_CODE = re.compile(r"FD[0-9A-F]{2}")


@dataclass(frozen=True)
class PlaceholderSpec:
    """Worst-case size of one runtime placeholder (``FDxx``) in a window.

    ``max_px`` is a measured maximum, ``max_chars`` a length limit that is
    multiplied by ``char_px`` (default: the widest glyph of the font); when
    both are given the larger result counts. ``prefix_px`` adds the widest
    prefix the game puts in front (for example a wild/foe prefix before a
    name), ``reserve_px`` extra room.
    """

    max_px: int | None = None
    max_chars: int | None = None
    char_px: int | None = None
    prefix_px: int = 0
    reserve_px: int = 0

    def worst_px(self, widest_glyph_px: int) -> int:
        per_char = self.char_px if self.char_px is not None else widest_glyph_px
        base = max(self.max_px or 0, (self.max_chars or 0) * per_char)
        return base + self.prefix_px + self.reserve_px


@dataclass(frozen=True)
class WindowSpec:
    max_line_px: int
    max_lines: int = 2
    reserve_px: int = 0
    placeholders: str | None = None

    @property
    def limit_px(self) -> int:
        """Usable pixels per line: the window width minus the reserve."""
        return self.max_line_px - self.reserve_px


def _non_negative(value: Any, where: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{where} must be an integer >= {minimum}")
    return value


def _validate_ranges(ranges: tuple[tuple[int, int], ...], where: str, limit: int) -> None:
    """Reject inverted, out-of-bounds and overlapping half-open ranges.

    A silently inverted range (``[0x900000, 0x100000]``) makes a whole bank
    invisible to the allocator, and overlapping reserved ranges hide free
    space from the pool. Both are configuration errors that must fail at load
    time, not produce a ROM that looks fine until it is played.
    """
    ordered = sorted(ranges)
    for lo, hi in ordered:
        if not 0 <= lo < hi:
            raise ValueError(f"{where}: range {lo:#x}..{hi:#x} must satisfy 0 <= lo < hi")
        if hi > limit:
            raise ValueError(f"{where}: range {lo:#x}..{hi:#x} exceeds rom_max_size {limit:#x}")
    for (lo1, hi1), (lo2, hi2) in zip(ordered, ordered[1:], strict=False):
        if lo2 < hi1:
            raise ValueError(
                f"{where}: ranges {lo1:#x}..{hi1:#x} and {lo2:#x}..{hi2:#x} overlap"
            )


def _placeholder_sets(raw: Any) -> dict[str, dict[str, PlaceholderSpec]]:
    if not isinstance(raw, dict):
        raise ValueError("placeholders must be an object of named sets")
    sets: dict[str, dict[str, PlaceholderSpec]] = {}
    for name, codes in raw.items():
        if not isinstance(codes, dict) or not codes:
            raise ValueError(f"placeholders.{name} must be a non-empty object")
        specs = {}
        for code, spec in codes.items():
            where = f"placeholders.{name}.{code}"
            if not _PLACEHOLDER_CODE.fullmatch(code):
                raise ValueError(f"{where}: codes look like FD0F (uppercase hex)")
            if not isinstance(spec, dict) or not ({"max_px", "max_chars"} & set(spec)):
                raise ValueError(f"{where} needs max_px or max_chars")
            unknown = set(spec) - {"max_px", "max_chars", "char_px", "prefix_px", "reserve_px"}
            if unknown:
                raise ValueError(f"{where}: unknown fields {sorted(unknown)}")
            specs[code] = PlaceholderSpec(
                max_px=_non_negative(spec["max_px"], f"{where}.max_px", minimum=1) if "max_px" in spec else None,
                max_chars=(_non_negative(spec["max_chars"], f"{where}.max_chars", minimum=1)
                           if "max_chars" in spec else None),
                char_px=_non_negative(spec["char_px"], f"{where}.char_px", minimum=1) if "char_px" in spec else None,
                prefix_px=_non_negative(spec.get("prefix_px", 0), f"{where}.prefix_px"),
                reserve_px=_non_negative(spec.get("reserve_px", 0), f"{where}.reserve_px"),
            )
        sets[str(name)] = specs
    return sets


@dataclass(frozen=True)
class TourSpec:
    """Profile-driven event script opcodes and window settings for ``glyphwerk tour``."""

    loadpointer_opcode: int = OPCODES_BY_NAME["loadpointer"].code
    loadpointer_bank: int = 0x00
    msgbox_opcode: int = OPCODES_BY_NAME["preparemsg"].code
    callstd_opcode: int = OPCODES_BY_NAME["callstd"].code
    callstd_kind: int = CALLSTD_KIND_TO_CODE["default"]
    end_opcode: int = OPCODES_BY_NAME["end"].code
    window: str = "msgbox_standard"
    min_free_space_offset: int = 0


def _byte_value(val: Any, where: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, str)):
        raise ValueError(f"{where} must be an integer or hex string in 0x00..0xFF")
    try:
        parsed = val if isinstance(val, int) else int(val, 0)
    except ValueError as exc:
        raise ValueError(f"{where} is not a valid byte value: {val!r}") from exc
    if not 0 <= parsed <= 0xFF:
        raise ValueError(f"{where} must be in 0x00..0xFF, got {parsed:#x}")
    return parsed


def _tour_spec(raw: Any, rom_max_size: int) -> TourSpec:
    if not isinstance(raw, dict):
        raise ValueError("tour must be an object")
    allowed = {
        "loadpointer_opcode",
        "loadpointer_bank",
        "msgbox_opcode",
        "callstd_opcode",
        "callstd_kind",
        "end_opcode",
        "window",
        "min_free_space_offset",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"tour: unknown fields {sorted(unknown)}")
    defaults = TourSpec()
    window = raw.get("window", defaults.window)
    if not isinstance(window, str) or not window.strip():
        raise ValueError("tour.window must be a non-empty string")
    raw_floor = raw.get("min_free_space_offset", defaults.min_free_space_offset)
    if isinstance(raw_floor, bool) or not isinstance(raw_floor, (int, str)):
        raise ValueError("tour.min_free_space_offset must be an integer or hex string")
    floor = _parse_int(raw_floor)
    if not 0 <= floor < rom_max_size:
        raise ValueError(
            f"tour.min_free_space_offset {floor:#x} must satisfy 0 <= offset < {rom_max_size:#x}"
        )
    return TourSpec(
        loadpointer_opcode=(
            _byte_value(raw["loadpointer_opcode"], "tour.loadpointer_opcode")
            if "loadpointer_opcode" in raw
            else defaults.loadpointer_opcode
        ),
        loadpointer_bank=(
            _byte_value(raw["loadpointer_bank"], "tour.loadpointer_bank")
            if "loadpointer_bank" in raw
            else defaults.loadpointer_bank
        ),
        msgbox_opcode=(
            _byte_value(raw["msgbox_opcode"], "tour.msgbox_opcode")
            if "msgbox_opcode" in raw
            else defaults.msgbox_opcode
        ),
        callstd_opcode=(
            _byte_value(raw["callstd_opcode"], "tour.callstd_opcode")
            if "callstd_opcode" in raw
            else defaults.callstd_opcode
        ),
        callstd_kind=(
            _byte_value(raw["callstd_kind"], "tour.callstd_kind")
            if "callstd_kind" in raw
            else defaults.callstd_kind
        ),
        end_opcode=(
            _byte_value(raw["end_opcode"], "tour.end_opcode")
            if "end_opcode" in raw
            else defaults.end_opcode
        ),
        window=window.strip(),
        min_free_space_offset=floor,
    )


@dataclass(frozen=True)
class BufferOpcodesSpec:
    """Script opcodes used to locate dialog calls and buffered names."""

    buffer_item: int = 0x80
    buffer_string: int = 0x85
    load_pointer: int = 0x0F
    callstd: int = 0x09
    lookback_bytes: int = 96


@dataclass(frozen=True)
class RealWidthSpec:
    """Optional configuration for the real-width dialog gate."""

    window: str | None = None
    item_table_offset: int | None = None
    item_entry_size: int = 44
    item_name_offset: int = 0
    item_name_max_len: int = 14
    item_count: int | None = None
    item_name_pointer: bool | str = "auto"
    buffer_opcodes: BufferOpcodesSpec = field(default_factory=BufferOpcodesSpec)


def _parse_opcode(raw: Any, where: str) -> int:
    value = _parse_int(raw)
    if not 0 <= value <= 0xFF:
        raise ValueError(f"{where} must be a byte value in 0..255")
    return value


def _parse_real_width(
    raw: Any,
    *,
    rom_max_size: int,
    windows: dict[str, WindowSpec],
) -> RealWidthSpec | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("real_width must be an object")
    allowed = {
        "window",
        "item_table_offset",
        "item_entry_size",
        "item_name_offset",
        "item_name_max_len",
        "item_count",
        "item_name_pointer",
        "buffer_opcodes",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"real_width: unknown fields {sorted(unknown)}")

    window = raw.get("window")
    if window is not None:
        if not isinstance(window, str) or not window:
            raise ValueError("real_width.window must be a non-empty string")
        if window not in windows:
            raise ValueError(f"real_width.window: unknown window {window!r}")

    item_table_offset: int | None = None
    if raw.get("item_table_offset") is not None:
        item_table_offset = _parse_int(raw["item_table_offset"])
        if not 0 <= item_table_offset < rom_max_size:
            raise ValueError(
                f"real_width.item_table_offset {item_table_offset:#x} must be in 0..{rom_max_size:#x}"
            )

    item_entry_size = _non_negative(raw.get("item_entry_size", 44), "real_width.item_entry_size", minimum=1)
    item_name_offset = _non_negative(raw.get("item_name_offset", 0), "real_width.item_name_offset")
    if item_name_offset >= item_entry_size:
        raise ValueError("real_width.item_name_offset must be smaller than item_entry_size")
    item_name_max_len = _non_negative(
        raw.get("item_name_max_len", 14),
        "real_width.item_name_max_len",
        minimum=1,
    )

    item_count: int | None = None
    if raw.get("item_count") is not None:
        item_count = _non_negative(raw["item_count"], "real_width.item_count", minimum=1)

    item_name_pointer = raw.get("item_name_pointer", "auto")
    if not (isinstance(item_name_pointer, bool) or item_name_pointer == "auto"):
        raise ValueError("real_width.item_name_pointer must be true, false, or 'auto'")

    op_raw = raw.get("buffer_opcodes")
    if op_raw is None:
        opcodes = BufferOpcodesSpec()
    else:
        if not isinstance(op_raw, dict):
            raise ValueError("real_width.buffer_opcodes must be an object")
        op_allowed = {"buffer_item", "buffer_string", "load_pointer", "callstd", "lookback_bytes"}
        op_unknown = set(op_raw) - op_allowed
        if op_unknown:
            raise ValueError(f"real_width.buffer_opcodes: unknown fields {sorted(op_unknown)}")
        opcodes = BufferOpcodesSpec(
            buffer_item=_parse_opcode(op_raw.get("buffer_item", 0x80), "real_width.buffer_opcodes.buffer_item"),
            buffer_string=_parse_opcode(op_raw.get("buffer_string", 0x85), "real_width.buffer_opcodes.buffer_string"),
            load_pointer=_parse_opcode(op_raw.get("load_pointer", 0x0F), "real_width.buffer_opcodes.load_pointer"),
            callstd=_parse_opcode(op_raw.get("callstd", 0x09), "real_width.buffer_opcodes.callstd"),
            lookback_bytes=_non_negative(
                op_raw.get("lookback_bytes", 96),
                "real_width.buffer_opcodes.lookback_bytes",
                minimum=1,
            ),
        )

    return RealWidthSpec(
        window=window,
        item_table_offset=item_table_offset,
        item_entry_size=item_entry_size,
        item_name_offset=item_name_offset,
        item_name_max_len=item_name_max_len,
        item_count=item_count,
        item_name_pointer=item_name_pointer,
        buffer_opcodes=opcodes,
    )


@dataclass(frozen=True)
class GameProfile:
    profile_id: str
    title: str
    rom_base_addr: int = 0x08000000
    rom_max_size: int = 0x02000000
    header_guard_end: int = 0x200
    strcpy_addr: int | None = None
    font_widths_table: int | None = None
    fill_byte: int = 0xFF
    min_run_bytes: int = 64
    terminator_guard_bytes: int = 2
    reserved_ranges: tuple[tuple[int, int], ...] = ()
    script_banks: tuple[tuple[int, int], ...] = ()
    windows: dict[str, WindowSpec] = field(default_factory=dict)
    buffer_max_px: dict[str, int] = field(default_factory=lambda: {"FD01": 42, "FD06": 42, "default": 60})
    placeholder_sets: dict[str, dict[str, PlaceholderSpec]] = field(default_factory=dict)
    wram_bpre: dict[str, Any] = field(default_factory=dict)
    tour: TourSpec = field(default_factory=TourSpec)
    status: str = "verified"
    character_table: str = "gen3_pcs_western"
    pointer_kinds: tuple[str, ...] = ("aligned_4b", "xse_script", "thumb_literal")
    rom_game_code: str | None = None
    real_width: RealWidthSpec | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GameProfile:
        if data.get("schema_version") != 1:
            raise ValueError(f"Unsupported profile schema_version: {data.get('schema_version')!r}")
        status = data.get("status", "verified")
        if status not in ("verified", "planning"):
            raise ValueError(f"Unknown game profile status: {status!r}")
        game_code = data.get("rom_game_code")
        if game_code is not None and (not isinstance(game_code, str) or not re.fullmatch(r"[A-Z0-9]{4}", game_code)):
            raise ValueError("ROM game code must be four uppercase ASCII characters")
        kinds = data.get("pointer_kinds", ["aligned_4b", "xse_script", "thumb_literal"])
        if not isinstance(kinds, list) or not kinds or any(kind not in ("aligned_4b", "xse_script", "thumb_literal") for kind in kinds):
            raise ValueError("Unknown or empty pointer kind list")
        fs = data.get("free_space", {})
        rom_max_size = _parse_int(data.get("rom_max_size", 0x02000000))
        reserved = tuple(
            (_parse_int(lo), _parse_int(hi)) for lo, hi in fs.get("reserved_ranges", [])
        )
        _validate_ranges(reserved, "free_space.reserved_ranges", rom_max_size)
        banks = tuple(
            (_parse_int(lo), _parse_int(hi)) for lo, hi in data.get("script_banks", [])
        )
        _validate_ranges(banks, "script_banks", rom_max_size)
        placeholder_sets = _placeholder_sets(data.get("placeholders", {}))
        windows = {}
        for name, spec in data.get("windows", {}).items():
            if not isinstance(spec, dict):
                raise ValueError(f"windows.{name} must be an object")
            if "max_line_px" not in spec:
                raise ValueError(f"windows.{name} needs max_line_px")
            window = WindowSpec(
                max_line_px=_non_negative(spec["max_line_px"], f"windows.{name}.max_line_px", minimum=1),
                max_lines=_non_negative(spec.get("max_lines", 2), f"windows.{name}.max_lines", minimum=1),
                reserve_px=_non_negative(spec.get("reserve_px", 0), f"windows.{name}.reserve_px"),
                placeholders=spec.get("placeholders"),
            )
            if window.max_line_px > 240:
                raise ValueError(f"windows.{name}: max_line_px exceeds the 240 px screen width")
            if window.max_lines > 8:
                raise ValueError(f"windows.{name}: max_lines {window.max_lines} exceeds 8")
            if window.reserve_px >= window.max_line_px:
                raise ValueError(f"windows.{name}: reserve_px must be smaller than max_line_px")
            if window.placeholders is not None and window.placeholders not in placeholder_sets:
                raise ValueError(f"windows.{name}: unknown placeholder set {window.placeholders!r}")
            windows[name] = window
        buf_px = {
            str(k): _non_negative(v, f"buffer_max_px.{k}", minimum=1)
            for k, v in data.get("buffer_max_px", {"default": 60}).items()
        }
        tour = _tour_spec(data["tour"], rom_max_size) if "tour" in data else TourSpec()
        return cls(
            profile_id=str(data["profile_id"]),
            title=str(data.get("title", data["profile_id"])),
            rom_base_addr=_parse_int(data.get("rom_base_addr", 0x08000000)),
            rom_max_size=rom_max_size,
            header_guard_end=_parse_int(data.get("header_guard_end", 0x200)),
            strcpy_addr=_parse_int(data["strcpy_addr"]) if data.get("strcpy_addr") is not None else None,
            font_widths_table=_parse_int(data["font_widths_table"]) if data.get("font_widths_table") is not None else None,
            fill_byte=_parse_int(fs.get("fill_byte", 0xFF)),
            min_run_bytes=int(fs.get("min_run_bytes", 64)),
            terminator_guard_bytes=int(fs.get("terminator_guard_bytes", 2)),
            reserved_ranges=reserved,
            script_banks=banks,
            windows=windows,
            buffer_max_px=buf_px,
            placeholder_sets=placeholder_sets,
            wram_bpre=dict(data.get("wram_bpre", {})),
            tour=tour,
            status=status,
            character_table=data.get("character_table", "gen3_pcs_western"),
            pointer_kinds=tuple(kinds),
            rom_game_code=game_code,
            real_width=_parse_real_width(data.get("real_width"), rom_max_size=rom_max_size, windows=windows),
        )

    def require_verified_rom(self, rom: bytes) -> None:
        if self.status != "verified":
            raise ValueError(f"{self.profile_id} is a planning profile")
        if len(rom) > self.rom_max_size:
            raise ValueError("ROM exceeds the profile's size limit")
        if self.rom_game_code is not None and rom[0xAC:0xB0] != self.rom_game_code.encode("ascii"):
            raise ValueError("ROM game code differs from the profile")


def load_profile(path: str | Path) -> GameProfile:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return GameProfile.from_dict(raw)
