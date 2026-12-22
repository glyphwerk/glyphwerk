"""Hard gate: measure dialog line widths with resolved runtime buffer names.

Replaces fixed worst-case placeholder estimates for live script dialogs by
looking back before each text pointer slot for ``buffer_item`` and
``buffer_string`` commands, resolving the actual ROM bytes, and measuring the
exact pixel width with ``FontWidths``.

Every visual line of every checked dialog is measured, including lines without
buffer placeholders. Only lines containing a buffer placeholder whose runtime
value could not be resolved are skipped.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, replace
from typing import Any

from glyphwerk.codec.pcs import FC_ARGS, TERMINATOR, decode
from glyphwerk.codec.width import FontWidths
from glyphwerk.extract import discover_pointer_targets, read_strict_pcs
from glyphwerk.l10n import window_fonts
from glyphwerk.profile import BufferOpcodesSpec, GameProfile, RealWidthSpec

DEFAULT_MAX_PX = 208
_MAX_STRING_BYTES = 2048
_MAX_NAME_BYTES = 64
_BUFFER_SLOT_BASE = 0x02  # buffer arg 0..2 maps to FD02..FD04


@dataclass(frozen=True)
class RealWidthFinding:
    """One dialog line exceeding the configured window width."""

    text_offset: int
    site_offset: int
    line_index: int
    width_px: int
    max_px: int
    resolved_names: tuple[str, ...]
    resolved_widths: dict[int, int]
    text: str
    is_dialog_call: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "text_offset": f"0x{self.text_offset:X}",
            "site_offset": f"0x{self.site_offset:X}",
            "line_index": self.line_index,
            "width_px": self.width_px,
            "max_px": self.max_px,
            "overflow_px": self.width_px - self.max_px,
            "resolved_names": list(self.resolved_names),
            "resolved_widths": {
                f"FD{slot:02X}": px for slot, px in sorted(self.resolved_widths.items())
            },
            "is_dialog_call": self.is_dialog_call,
            "text": self.text,
        }


@dataclass(frozen=True)
class RealWidthReport:
    """Structured result for the real-width dialog gate."""

    checked_dialogs: int
    with_resolved_names: int
    skipped_unresolved_lines: int
    max_px: int
    window: str | None
    findings: tuple[RealWidthFinding, ...]

    @property
    def ok(self) -> bool:
        """Hard gate: passes only when zero lines overflow."""
        return len(self.findings) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate": "real_width",
            "ok": self.ok,
            "window": self.window,
            "max_px": self.max_px,
            "checked_dialogs": self.checked_dialogs,
            "with_resolved_names": self.with_resolved_names,
            "skipped_unresolved_lines": self.skipped_unresolved_lines,
            "finding_count": len(self.findings),
            "findings": [finding.to_dict() for finding in self.findings],
        }

    def format_report(self) -> str:
        lines: list[str] = []
        for finding in self.findings:
            names = f" names={list(finding.resolved_names)}" if finding.resolved_names else ""
            preview = finding.text.replace("\n", "/").replace("\\n", "/").replace("\\l", "/")[:170]
            lines.append(
                f"OVERFLOW {finding.width_px}px>{finding.max_px}px "
                f"text=0x{finding.text_offset:X} site=0x{finding.site_offset:X} "
                f"line={finding.line_index}{names} | {preview}"
            )
        status = "GREEN" if self.ok else "RED"
        lines.append(
            f"[gate:real_width] dialogs={self.checked_dialogs} "
            f"with_names={self.with_resolved_names} "
            f"skipped_lines={self.skipped_unresolved_lines} "
            f"max_px={self.max_px} findings={len(self.findings)} -> {status}"
        )
        return "\n".join(lines)


def _read_terminated(rom: bytes, offset: int, max_bytes: int) -> bytes:
    """Return bytes from ``offset`` through the first ``0xFF`` within ``max_bytes``."""
    if not (0 <= offset < len(rom)) or max_bytes < 2:
        return b""
    end = rom.find(b"\xff", offset, min(len(rom), offset + max_bytes))
    if end <= offset:
        return b""
    return rom[offset : end + 1]


def _is_plausible_name(raw: bytes) -> bool:
    if len(raw) < 2 or raw[-1] != TERMINATOR:
        return False
    return read_strict_pcs(raw, 0, min_letters=1, min_core_share=0.50, max_bytes=len(raw)) is not None


def _read_item_name(rom: bytes, item_id: int, spec: RealWidthSpec, rom_base: int) -> bytes:
    """Read an item name (inline PCS bytes or ROM pointer) from ``rom``."""
    if spec.item_table_offset is None or item_id <= 0:
        return b""
    if spec.item_count is not None and item_id >= spec.item_count:
        return b""
    entry_off = spec.item_table_offset + spec.item_entry_size * item_id
    name_off = entry_off + spec.item_name_offset
    if entry_off < 0 or entry_off + spec.item_entry_size > len(rom):
        return b""
    mode = spec.item_name_pointer
    rom_end = rom_base + len(rom)
    if mode is True or mode == "auto":
        if name_off + 4 <= len(rom):
            (ptr,) = struct.unpack_from("<I", rom, name_off)
            if rom_base <= ptr < rom_end:
                deref = _read_terminated(rom, ptr - rom_base, _MAX_NAME_BYTES)
                if _is_plausible_name(deref):
                    return deref
                if mode is True:
                    return b""
        elif mode is True:
            return b""
        if mode is True:
            return b""
    raw = _read_terminated(rom, name_off, spec.item_name_max_len)
    return raw if _is_plausible_name(raw) else b""


def _resolve_buffers(
    rom: bytes,
    site_offset: int,
    spec: RealWidthSpec,
    rom_base: int,
    fonts: FontWidths,
) -> tuple[dict[int, int], dict[int, str], dict[int, bytes]]:
    """Scan backward from ``site_offset`` for buffer writes; last write per slot wins."""
    opcodes = spec.buffer_opcodes
    widths: dict[int, int] = {}
    names: dict[int, str] = {}
    raw_names: dict[int, bytes] = {}
    rom_end = rom_base + len(rom)
    start = max(0, site_offset - opcodes.lookback_bytes)
    for pos in range(start, site_offset):
        op = rom[pos]
        if pos + 1 >= site_offset:
            break
        buf_arg = rom[pos + 1]
        if buf_arg > 2:
            continue
        name_bytes = b""
        if op == opcodes.buffer_item:
            if pos + 4 > site_offset:
                continue
            (item_id,) = struct.unpack_from("<H", rom, pos + 2)
            name_bytes = _read_item_name(rom, item_id, spec, rom_base)
        elif op == opcodes.buffer_string:
            if pos + 6 > site_offset:
                continue
            (ptr,) = struct.unpack_from("<I", rom, pos + 2)
            if rom_base <= ptr < rom_end:
                cand = _read_terminated(rom, ptr - rom_base, _MAX_NAME_BYTES)
                if _is_plausible_name(cand):
                    name_bytes = cand
        else:
            continue
        if not name_bytes:
            continue
        fd_slot = _BUFFER_SLOT_BASE + buf_arg
        widths[fd_slot] = fonts.measure_bytes(name_bytes, expand_buffers=False)[0]
        names[fd_slot] = decode(name_bytes)
        raw_names[fd_slot] = name_bytes
    return widths, names, raw_names


def _split_visual_lines(raw: bytes | bytearray) -> list[tuple[bytes, tuple[int, ...]]]:
    """Split PCS bytes into ``(line_bytes, buffer_ids)`` respecting control-code lengths."""
    lines: list[tuple[bytes, tuple[int, ...]]] = []
    start = 0
    buf_ids: list[int] = []
    i = 0
    n = len(raw)
    while i < n:
        byte = raw[i]
        if byte == TERMINATOR:
            break
        if byte in (0xFA, 0xFB, 0xFE):
            lines.append((bytes(raw[start:i]), tuple(buf_ids)))
            start = i + 1
            buf_ids = []
            i += 1
        elif byte == 0xFC:
            sub = raw[i + 1] if i + 1 < n else 0
            i += 2 + FC_ARGS.get(sub, 1)
        elif byte == 0xFD:
            if i + 1 < n:
                buf_ids.append(raw[i + 1])
                i += 2
            else:
                i += 1
        elif byte in (0xF7, 0xF8, 0xF9):
            i += 2
        else:
            i += 1
    lines.append((bytes(raw[start:i]), tuple(buf_ids)))
    return lines


def _in_ranges(offset: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= offset < hi for lo, hi in ranges)


def _iter_dialog_sites(
    rom: bytes,
    rom_base: int,
    script_banks: tuple[tuple[int, int], ...],
    opcodes: BufferOpcodesSpec,
) -> list[tuple[int, int, str]]:
    """Return sorted ``(text_offset, site_offset, kind)`` candidates."""
    targets = discover_pointer_targets(rom, rom_base=rom_base)
    sites: dict[tuple[int, int], str] = {}
    for target, site_list in targets.items():
        for site in site_list:
            if script_banks and not _in_ranges(site.offset, script_banks):
                continue
            if site.kind == "aligned":
                continue
            sites[(target, site.offset)] = site.kind

    # Support custom load_pointer opcodes when different from default 0x0F.
    if opcodes.load_pointer != 0x0F:
        needle = bytes((opcodes.load_pointer, 0x00))
        search_ranges = script_banks or ((0, len(rom)),)
        rom_end = rom_base + len(rom)
        for lo, hi in search_ranges:
            pos = lo
            limit = min(hi, len(rom))
            while True:
                found = rom.find(needle, pos, limit)
                if found < 0 or found + 6 > len(rom):
                    break
                (ptr,) = struct.unpack_from("<I", rom, found + 2)
                if rom_base <= ptr < rom_end:
                    sites[(ptr - rom_base, found + 2)] = "xse_loadpointer"
                pos = found + 1

    return [(target, site_off, kind) for (target, site_off), kind in sorted(sites.items())]


def _effective_spec(
    profile: GameProfile,
    *,
    item_table_offset: int | None = None,
    item_entry_size: int | None = None,
    item_name_offset: int | None = None,
    item_name_max_len: int | None = None,
    item_count: int | None = None,
    item_name_pointer: bool | str | None = None,
) -> RealWidthSpec:
    spec = profile.real_width or RealWidthSpec()
    updates: dict[str, Any] = {}
    if item_table_offset is not None:
        if item_table_offset < 0:
            raise ValueError("item_table_offset must be >= 0")
        updates["item_table_offset"] = item_table_offset
    if item_entry_size is not None:
        if item_entry_size < 1:
            raise ValueError("item_entry_size must be >= 1")
        updates["item_entry_size"] = item_entry_size
    if item_name_offset is not None:
        if item_name_offset < 0:
            raise ValueError("item_name_offset must be >= 0")
        updates["item_name_offset"] = item_name_offset
    if item_name_max_len is not None:
        if item_name_max_len < 1:
            raise ValueError("item_name_max_len must be >= 1")
        updates["item_name_max_len"] = item_name_max_len
    if item_count is not None:
        if item_count < 1:
            raise ValueError("item_count must be >= 1")
        updates["item_count"] = item_count
    if item_name_pointer is not None:
        if not (isinstance(item_name_pointer, bool) or item_name_pointer == "auto"):
            raise ValueError("item_name_pointer must be true, false, or 'auto'")
        updates["item_name_pointer"] = item_name_pointer
    merged = replace(spec, **updates) if updates else spec
    if merged.item_name_offset >= merged.item_entry_size:
        raise ValueError("item_name_offset must be smaller than item_entry_size")
    return merged


def _dialog_changed(
    base_rom: bytes,
    rom: bytes,
    text_offset: int,
    site_offset: int,
    raw_text: bytes,
    spec: RealWidthSpec,
    rom_base: int,
    fonts: FontWidths,
    used_raw_names: dict[int, bytes],
) -> bool:
    if site_offset + 4 > len(base_rom) or base_rom[site_offset : site_offset + 4] != rom[site_offset : site_offset + 4]:
        return True
    if text_offset + len(raw_text) > len(base_rom) or base_rom[text_offset : text_offset + len(raw_text)] != raw_text:
        return True
    if used_raw_names:
        _w, _n, base_raw_names = _resolve_buffers(base_rom, site_offset, spec, rom_base, fonts)
        for slot, cur_bytes in used_raw_names.items():
            if base_raw_names.get(slot) != cur_bytes:
                return True
    return False


def check_real_width(
    rom: bytes | bytearray,
    profile: GameProfile,
    *,
    window: str | None = None,
    max_px: int | None = None,
    item_table_offset: int | None = None,
    item_entry_size: int | None = None,
    item_name_offset: int | None = None,
    item_name_max_len: int | None = None,
    item_count: int | None = None,
    item_name_pointer: bool | str | None = None,
    fonts: FontWidths | None = None,
    base_rom: bytes | bytearray | None = None,
) -> RealWidthReport:
    """Scan live script dialogs and verify every resolved line fits ``max_px``."""
    data = bytes(rom)
    base_data = bytes(base_rom) if base_rom is not None else None
    spec = _effective_spec(
        profile,
        item_table_offset=item_table_offset,
        item_entry_size=item_entry_size,
        item_name_offset=item_name_offset,
        item_name_max_len=item_name_max_len,
        item_count=item_count,
        item_name_pointer=item_name_pointer,
    )
    loaded_fonts = fonts or FontWidths.load()

    chosen_window = window if window is not None else spec.window
    if chosen_window is not None:
        win_spec = profile.windows.get(chosen_window)
        if win_spec is None:
            raise ValueError(f"Window {chosen_window!r} is not in profile {profile.profile_id!r}")
        effective_max_px = win_spec.limit_px
        effective_fonts = window_fonts(profile, win_spec, loaded_fonts)
    else:
        effective_max_px = DEFAULT_MAX_PX
        effective_fonts = FontWidths(
            loaded_fonts.width_by_byte,
            {**loaded_fonts.buffer_max_px, **profile.buffer_max_px},
        )

    if max_px is not None:
        if max_px < 1:
            raise ValueError("max_px must be >= 1")
        effective_max_px = max_px

    opcodes = spec.buffer_opcodes
    load_prefix = bytes((opcodes.load_pointer, 0x00))
    checked_dialogs = 0
    with_resolved_names = 0
    skipped_lines = 0
    findings: list[RealWidthFinding] = []

    for text_offset, site_offset, _kind in _iter_dialog_sites(
        data, profile.rom_base_addr, profile.script_banks, opcodes
    ):
        is_dialog_call = (
            site_offset >= 2
            and site_offset + 4 < len(data)
            and data[site_offset - 2 : site_offset] == load_prefix
            and data[site_offset + 4] == opcodes.callstd
        )
        parsed = read_strict_pcs(
            data,
            text_offset,
            min_letters=2,
            min_core_share=0.70,
            max_bytes=_MAX_STRING_BYTES,
        )
        if parsed is None:
            continue
        decoded_text, byte_len = parsed
        raw_text = data[text_offset : text_offset + byte_len]
        visual_lines = _split_visual_lines(raw_text)
        text_buf_ids = {buf_id for _lb, buf_ids in visual_lines for buf_id in buf_ids}

        if text_buf_ids:
            resolved_widths, resolved_names, resolved_raw = _resolve_buffers(
                data, site_offset, spec, profile.rom_base_addr, effective_fonts
            )
            used_slots = text_buf_ids & set(resolved_widths)
        else:
            resolved_widths, resolved_names, resolved_raw = {}, {}, {}
            used_slots = set()

        if not (is_dialog_call or used_slots):
            continue

        if base_data is not None:
            used_raw = {slot: resolved_raw[slot] for slot in used_slots}
            if not _dialog_changed(
                base_data,
                data,
                text_offset,
                site_offset,
                raw_text,
                spec,
                profile.rom_base_addr,
                effective_fonts,
                used_raw,
            ):
                continue

        checked_dialogs += 1
        if used_slots:
            with_resolved_names += 1

        for line_index, (line_bytes, line_buf_ids) in enumerate(visual_lines):
            if any(buf_id not in resolved_widths for buf_id in line_buf_ids):
                skipped_lines += 1
                continue
            if line_buf_ids:
                overrides = {f"FD{buf_id:02X}": resolved_widths[buf_id] for buf_id in line_buf_ids}
                line_fonts = FontWidths(
                    effective_fonts.width_by_byte,
                    {**effective_fonts.buffer_max_px, **overrides},
                )
                width_px = line_fonts.measure_bytes(line_bytes, expand_buffers=True)[0]
                line_names = tuple(sorted({resolved_names[buf_id] for buf_id in line_buf_ids}))
                line_widths = {buf_id: resolved_widths[buf_id] for buf_id in set(line_buf_ids)}
            else:
                width_px = effective_fonts.measure_bytes(line_bytes, expand_buffers=False)[0]
                line_names = ()
                line_widths = {}
            if width_px > effective_max_px:
                findings.append(
                    RealWidthFinding(
                        text_offset=text_offset,
                        site_offset=site_offset,
                        line_index=line_index,
                        width_px=width_px,
                        max_px=effective_max_px,
                        resolved_names=line_names,
                        resolved_widths=line_widths,
                        text=decoded_text,
                        is_dialog_call=is_dialog_call,
                    )
                )

    return RealWidthReport(
        checked_dialogs=checked_dialogs,
        with_resolved_names=with_resolved_names,
        skipped_unresolved_lines=skipped_lines,
        max_px=effective_max_px,
        window=chosen_window,
        findings=tuple(findings),
    )
