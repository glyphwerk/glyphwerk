"""Build and delta text tours that show every script text in the real message box.

A tour scans the event script banks declared in a :class:`~glyphwerk.profile.GameProfile`
for message box commands, builds a compact setup script in verified free space via
:class:`~glyphwerk.rom.relocate.PoolAllocator`, and emits both a bot-harness Lua header
(from :mod:`glyphwerk.bot.harness`) and a structured table mapping each text id and ROM
pointer to its screenshot slot and width-overflow status.
"""
from __future__ import annotations

import json
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.bot import harness as bot_harness
from glyphwerk.codec.pcs import encode as pcs_encode
from glyphwerk.codec.width import FontWidths
from glyphwerk.extract import read_strict_pcs
from glyphwerk.l10n import window_fonts
from glyphwerk.profile import GameProfile, TourSpec, WindowSpec
from glyphwerk.rom.relocate import PoolAllocator
from glyphwerk.script.opcodes import CALLSTD_KIND_TO_CODE, bus_to_offset, offset_to_bus

MESSAGE_CALLSTD_KINDS: frozenset[int] = frozenset(
    {
        CALLSTD_KIND_TO_CODE["npc"],
        CALLSTD_KIND_TO_CODE["sign"],
        CALLSTD_KIND_TO_CODE["default"],
        CALLSTD_KIND_TO_CODE["yesno"],
        CALLSTD_KIND_TO_CODE["autoclose"],
    }
)


@dataclass(frozen=True)
class ScriptText:
    """One script text string discovered by scanning message box commands."""

    target_offset: int
    pointer: int
    source_site: int
    kind: str  # "loadpointer" | "msgbox"
    text: str
    raw_bytes: bytes  # exact ROM bytes including 0xFF terminator


@dataclass(frozen=True)
class TourEntry:
    """One row of a text tour output table."""

    text_id: str
    pointer: int
    offset: int
    source_site: int
    kind: str
    image: str
    byte_length: int
    text: str
    line_widths: list[list[int]]
    max_line_px: int
    line_count: int
    overflow: bool
    overflow_lines: list[dict[str, int]]
    change: str = "all"  # "all" | "modified" | "added"

    def to_dict(self) -> dict:
        return {
            "text_id": self.text_id,
            "pointer": f"0x{self.pointer:08X}",
            "offset": f"0x{self.offset:06X}",
            "source_site": f"0x{self.source_site:06X}",
            "kind": self.kind,
            "image": self.image,
            "byte_length": self.byte_length,
            "text": self.text,
            "line_widths": self.line_widths,
            "max_line_px": self.max_line_px,
            "line_count": self.line_count,
            "overflow": self.overflow,
            "overflow_lines": self.overflow_lines,
            "change": self.change,
        }


@dataclass(frozen=True)
class TourResult:
    """Complete output of ``build_tour`` or ``delta_tour``."""

    mode: str  # "build" | "delta"
    profile_id: str
    window: str
    limit_px: int
    max_lines: int
    script_offset: int | None
    script_pointer: int | None
    script_bytes: int
    free_space_bytes: int
    entries: tuple[TourEntry, ...]
    patched_rom: bytes | None
    bot_header: str
    bot_plan_lua: str

    @property
    def overflow_count(self) -> int:
        return sum(1 for entry in self.entries if entry.overflow)

    def summary(self) -> dict:
        return {
            "ok": True,
            "mode": self.mode,
            "profile_id": self.profile_id,
            "window": self.window,
            "entries": len(self.entries),
            "overflow": self.overflow_count,
            "script_offset": f"0x{self.script_offset:06X}" if self.script_offset is not None else None,
            "script_pointer": f"0x{self.script_pointer:08X}" if self.script_pointer is not None else None,
            "script_bytes": self.script_bytes,
            "free_space_bytes": self.free_space_bytes,
        }

    def table_dict(self) -> dict:
        return {
            "schema_version": 1,
            "mode": self.mode,
            "profile_id": self.profile_id,
            "window": self.window,
            "limit_px": self.limit_px,
            "max_lines": self.max_lines,
            "script_offset": f"0x{self.script_offset:06X}" if self.script_offset is not None else None,
            "script_pointer": f"0x{self.script_pointer:08X}" if self.script_pointer is not None else None,
            "script_bytes": self.script_bytes,
            "free_space_bytes": self.free_space_bytes,
            "summary": {
                "entries": len(self.entries),
                "overflow": self.overflow_count,
            },
            "entries": [entry.to_dict() for entry in self.entries],
        }

    def to_tsv(self) -> str:
        header = "text_id\tpointer\timage\toverflow\tmax_line_px\tline_count\tchange\ttext"
        lines = [header]
        for entry in self.entries:
            safe_text = entry.text.replace("\t", " ").replace("\r", " ").replace("\n", "\\n")
            lines.append(
                "\t".join(
                    [
                        entry.text_id,
                        f"0x{entry.pointer:08X}",
                        entry.image,
                        "true" if entry.overflow else "false",
                        str(entry.max_line_px),
                        str(entry.line_count),
                        entry.change,
                        safe_text,
                    ]
                )
            )
        return "\n".join(lines) + "\n"


def _resolve_window(profile: GameProfile, window_name: str | None) -> tuple[str, WindowSpec]:
    name = window_name or profile.tour.window
    spec = profile.windows.get(name)
    if spec is None:
        raise ValueError(f"Window {name!r} is not defined in profile {profile.profile_id!r}")
    return name, spec


def _lua_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def collect_script_texts(
    rom: bytes | bytearray,
    profile: GameProfile,
    *,
    min_letters: int = 1,
    min_core_share: float = 0.70,
    max_bytes: int = 2048,
) -> list[ScriptText]:
    """Scan ``rom`` for message box script commands using opcodes from ``profile.tour``.

    Supports both:
    - ``<loadpointer_opcode> <loadpointer_bank> <ptr:u32le> <callstd_opcode> <kind>``
    - ``<msgbox_opcode> <ptr:u32le>``

    Results are deduplicated by target ROM offset and sorted ascending.
    """
    data = bytes(rom)
    size = len(data)
    tour = profile.tour
    rom_base = profile.rom_base_addr
    ranges = list(profile.script_banks) if profile.script_banks else [(0, size)]
    allowed_kinds = MESSAGE_CALLSTD_KINDS | {tour.callstd_kind}
    load_needle = bytes((tour.loadpointer_opcode, tour.loadpointer_bank))
    msgbox_needle = bytes((tour.msgbox_opcode,))

    found: dict[int, ScriptText] = {}

    def record(target_off: int, bus_ptr: int, site_off: int, kind: str) -> None:
        if target_off in found:
            return
        parsed = read_strict_pcs(
            data,
            target_off,
            min_letters=min_letters,
            min_core_share=min_core_share,
            max_bytes=max_bytes,
        )
        if parsed is None:
            return
        text, byte_len = parsed
        raw_bytes = data[target_off : target_off + byte_len]
        found[target_off] = ScriptText(
            target_offset=target_off,
            pointer=bus_ptr,
            source_site=site_off,
            kind=kind,
            text=text,
            raw_bytes=raw_bytes,
        )

    for lo, hi in ranges:
        lo_c = max(0, lo)
        hi_c = min(size, hi)
        if lo_c >= hi_c:
            continue

        # Pattern 1: loadpointer <bank>, <ptr> + callstd <message-kind>
        pos = lo_c
        while True:
            idx = data.find(load_needle, pos, hi_c)
            if idx < 0 or idx + 8 > hi_c:
                break
            if data[idx + 6] == tour.callstd_opcode and data[idx + 7] in allowed_kinds:
                (bus_ptr,) = struct.unpack_from("<I", data, idx + 2)
                target_off = bus_to_offset(bus_ptr, size, rom_base=rom_base)
                if target_off is not None:
                    record(target_off, bus_ptr, idx + 2, "loadpointer")
            pos = idx + 1

        # Pattern 2: single-pointer msgbox / preparemsg <ptr>
        pos = lo_c
        while True:
            idx = data.find(msgbox_needle, pos, hi_c)
            if idx < 0 or idx + 5 > hi_c:
                break
            (bus_ptr,) = struct.unpack_from("<I", data, idx + 1)
            target_off = bus_to_offset(bus_ptr, size, rom_base=rom_base)
            if target_off is not None:
                record(target_off, bus_ptr, idx + 1, "msgbox")
            pos = idx + 1

    return [found[off] for off in sorted(found)]


def measure_text_overflow(
    text: str,
    *,
    window: WindowSpec,
    fonts: FontWidths,
) -> tuple[list[list[int]], int, int, bool, list[dict[str, int]]]:
    """Encode ``text`` through :mod:`glyphwerk.codec.pcs` and check box fit per page."""
    raw, bad = pcs_encode(text, terminate=False)
    if bad:
        raise ValueError(f"Unencodable PCS characters {bad!r} in {text!r}")
    pages = fonts.measure_pages(raw, expand_buffers=True, paginate=True)
    limit = window.limit_px
    overflow_lines: list[dict[str, int]] = []
    max_px = 0
    total_lines = 0
    page_overflow = False
    for page_idx, line_widths in enumerate(pages, start=1):
        total_lines += len(line_widths)
        if len(line_widths) > window.max_lines:
            page_overflow = True
        for line_idx, px in enumerate(line_widths, start=1):
            if px > max_px:
                max_px = px
            if px > limit:
                overflow_lines.append({"page": page_idx, "line": line_idx, "px": px})
    overflow = bool(overflow_lines) or page_overflow
    return pages, max_px, total_lines, overflow, overflow_lines


def build_setup_script(pointers: Sequence[int], tour: TourSpec) -> bytes:
    """Emit a linear Gen-3 event script that displays each pointer in order."""
    out = bytearray()
    for ptr in pointers:
        if not 0 <= ptr <= 0xFFFFFFFF:
            raise ValueError(f"Script text pointer out of 32-bit range: {ptr:#x}")
        out.append(tour.loadpointer_opcode)
        out.append(tour.loadpointer_bank)
        out.extend(struct.pack("<I", ptr))
        out.append(tour.callstd_opcode)
        out.append(tour.callstd_kind)
    out.append(tour.end_opcode)
    return bytes(out)


def allocate_and_write_script(
    rom: bytes | bytearray,
    script_bytes: bytes,
    profile: GameProfile,
) -> tuple[bytes, int, int]:
    """Find verified free space with :class:`PoolAllocator` and write ``script_bytes`` into a copy."""
    reserved = list(profile.reserved_ranges)
    floor = max(profile.header_guard_end, profile.tour.min_free_space_offset)
    if floor > 0:
        reserved.append((0, min(floor, len(rom))))
    allocator = PoolAllocator(
        rom,
        min_run=profile.min_run_bytes,
        fill_byte=profile.fill_byte,
        terminator_guard=profile.terminator_guard_bytes,
        reserved_ranges=reserved,
    )
    free_before = allocator.free_bytes
    script_offset = allocator.alloc(len(script_bytes), align=4)
    patched = bytearray(rom)
    patched[script_offset : script_offset + len(script_bytes)] = script_bytes
    return bytes(patched), script_offset, free_before


def build_tour_plan_lua(
    entries: Sequence[TourEntry],
    *,
    profile_id: str,
    script_offset: int | None,
    script_pointer: int | None,
) -> str:
    """Render the companion Lua tour plan consumed alongside the bot header."""
    lines = [
        f"-- Generated by Glyphwerk text tour from profile {profile_id}.",
        "BOT_TOUR = {",
        f"  script_offset = {f'0x{script_offset:06X}' if script_offset is not None else 'nil'},",
        f"  script_pointer = {f'0x{script_pointer:08X}' if script_pointer is not None else 'nil'},",
        f"  count = {len(entries)},",
        "  entries = {",
    ]
    for entry in entries:
        lines.append(
            "    {"
            f" id = {_lua_string(entry.text_id)},"
            f" ptr = 0x{entry.pointer:08X},"
            f" image = {_lua_string(entry.image)},"
            f" overflow = {'true' if entry.overflow else 'false'}"
            " },"
        )
    lines.append("  },")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _make_result(
    mode: str,
    rom: bytes,
    selected: Sequence[tuple[ScriptText, str]],
    profile: GameProfile,
    *,
    out_dir: str,
    window: str | None,
    fonts: FontWidths | None,
    frames: int,
    seconds: int,
    start: str | None,
) -> TourResult:
    win_name, win_spec = _resolve_window(profile, window)
    base_fonts = fonts or FontWidths.load()
    win_fonts = window_fonts(profile, win_spec, base_fonts)

    entries: list[TourEntry] = []
    for item, change in selected:
        text_id = f"text_{item.target_offset:06X}"
        image = f"slots/{text_id}.png"
        line_widths, max_px, line_count, overflow, overflow_lines = measure_text_overflow(
            item.text,
            window=win_spec,
            fonts=win_fonts,
        )
        entries.append(
            TourEntry(
                text_id=text_id,
                pointer=item.pointer,
                offset=item.target_offset,
                source_site=item.source_site,
                kind=item.kind,
                image=image,
                byte_length=len(item.raw_bytes),
                text=item.text,
                line_widths=line_widths,
                max_line_px=max_px,
                line_count=line_count,
                overflow=overflow,
                overflow_lines=overflow_lines,
                change=change,
            )
        )

    if entries:
        script_bytes = build_setup_script([entry.pointer for entry in entries], profile.tour)
        patched_rom, script_offset, free_before = allocate_and_write_script(rom, script_bytes, profile)
        script_pointer = offset_to_bus(script_offset, rom_base=profile.rom_base_addr)
        script_len = len(script_bytes)
    else:
        patched_rom = None
        script_offset = None
        script_pointer = None
        script_len = 0
        free_before = 0

    header = bot_harness.build_header(
        profile,
        out_dir=out_dir,
        frames=frames,
        seconds=seconds,
        start=start,
    )
    plan_lua = build_tour_plan_lua(
        entries,
        profile_id=profile.profile_id,
        script_offset=script_offset,
        script_pointer=script_pointer,
    )
    return TourResult(
        mode=mode,
        profile_id=profile.profile_id,
        window=win_name,
        limit_px=win_spec.limit_px,
        max_lines=win_spec.max_lines,
        script_offset=script_offset,
        script_pointer=script_pointer,
        script_bytes=script_len,
        free_space_bytes=free_before,
        entries=tuple(entries),
        patched_rom=patched_rom,
        bot_header=header,
        bot_plan_lua=plan_lua,
    )


def build_tour(
    rom: bytes | bytearray,
    profile: GameProfile,
    *,
    out_dir: str = "tour-out/",
    window: str | None = None,
    fonts: FontWidths | None = None,
    frames: int = 18000,
    seconds: int = 300,
    start: str | None = None,
    min_letters: int = 1,
    min_core_share: float = 0.70,
    max_bytes: int = 2048,
) -> TourResult:
    """Build a text tour covering every script message box text in ``rom``."""
    data = bytes(rom)
    collected = collect_script_texts(
        data,
        profile,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
    )
    selected = [(item, "all") for item in collected]
    return _make_result(
        "build",
        data,
        selected,
        profile,
        out_dir=out_dir,
        window=window,
        fonts=fonts,
        frames=frames,
        seconds=seconds,
        start=start,
    )


def delta_tour(
    old_rom: bytes | bytearray,
    new_rom: bytes | bytearray,
    profile: GameProfile,
    *,
    out_dir: str = "tour-out/",
    window: str | None = None,
    fonts: FontWidths | None = None,
    frames: int = 18000,
    seconds: int = 300,
    start: str | None = None,
    min_letters: int = 1,
    min_core_share: float = 0.70,
    max_bytes: int = 2048,
) -> TourResult:
    """Build a delta text tour containing only script texts whose bytes differ from ``old_rom``."""
    old_data = bytes(old_rom)
    new_data = bytes(new_rom)
    old_texts = collect_script_texts(
        old_data,
        profile,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
    )
    new_texts = collect_script_texts(
        new_data,
        profile,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
    )
    old_by_offset = {item.target_offset: item.raw_bytes for item in old_texts}
    selected: list[tuple[ScriptText, str]] = []
    for item in new_texts:
        prev = old_by_offset.get(item.target_offset)
        if prev is None:
            selected.append((item, "added"))
        elif prev != item.raw_bytes:
            selected.append((item, "modified"))
    return _make_result(
        "delta",
        new_data,
        selected,
        profile,
        out_dir=out_dir,
        window=window,
        fonts=fonts,
        frames=frames,
        seconds=seconds,
        start=start,
    )


def write_tour_outputs(
    result: TourResult,
    out_dir: str | Path,
    *,
    out_rom: str | Path | None = None,
) -> dict[str, str]:
    """Write tour artifacts (table JSON/TSV, bot header/plan, slots dir, optional patched ROM)."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    slots_dir = target / "slots"
    slots_dir.mkdir(parents=True, exist_ok=True)

    table_json_path = target / "tour.json"
    table_tsv_path = target / "tour.tsv"
    header_path = target / "header.lua"
    plan_path = target / "tour_plan.lua"

    table_json_path.write_text(
        json.dumps(result.table_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    table_tsv_path.write_text(result.to_tsv(), encoding="utf-8", newline="\n")
    header_path.write_text(result.bot_header, encoding="utf-8", newline="\n")
    plan_path.write_text(result.bot_plan_lua, encoding="utf-8", newline="\n")

    written = {
        "out_dir": str(target),
        "slots_dir": str(slots_dir),
        "table_json": str(table_json_path),
        "table_tsv": str(table_tsv_path),
        "header_lua": str(header_path),
        "tour_plan_lua": str(plan_path),
    }
    if result.patched_rom is not None:
        rom_path = Path(out_rom) if out_rom is not None else (target / "tour.gba")
        rom_path.parent.mkdir(parents=True, exist_ok=True)
        rom_path.write_bytes(result.patched_rom)
        written["rom"] = str(rom_path)
    return written
