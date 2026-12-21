"""Inventory of every byte change between two ROM builds, grouped and classified as text or data."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from glyphwerk.codec.pcs import TERMINATOR, decode, encode
from glyphwerk.rom.operations import offset as parse_offset

DEFAULT_MERGE_DISTANCE = 32
MAX_STRING_LEN = 512
HEX_PREVIEW_BYTES = 16
_CHUNK = 0x10000
_UNKNOWN_BYTE = re.compile(r"\[#[0-9A-F]{2}\]")


@dataclass
class Region:
    offset: int
    length: int
    kind: str  # "TEXT" or "DATA"
    changed_bytes: int
    old_text: str | None = None
    new_text: str | None = None
    old_hex: str = ""
    new_hex: str = ""
    tail: str | None = None  # "added" / "removed" when the ROM sizes differ
    coverage: str | None = None  # "covered" / "partial" / "uncovered" when an operations file is given
    runs: list[tuple[int, int]] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict:
        row = {"offset": f"0x{self.offset:X}", "length": self.length, "kind": self.kind,
               "changed_bytes": self.changed_bytes}
        if self.kind == "TEXT":
            row["old_text"] = self.old_text
            row["new_text"] = self.new_text
        else:
            row["old_hex"] = self.old_hex
            row["new_hex"] = self.new_hex
        if self.tail:
            row["tail"] = self.tail
        if self.coverage:
            row["coverage"] = self.coverage
        return row


def changed_runs(old: bytes, new: bytes) -> list[tuple[int, int]]:
    """Half-open ``(start, end)`` runs of differing bytes in the common prefix of both ROMs."""
    size = min(len(old), len(new))
    runs: list[list[int]] = []
    for start in range(0, size, _CHUNK):
        stop = min(start + _CHUNK, size)
        if old[start:stop] == new[start:stop]:
            continue
        for index in range(start, stop):
            if old[index] == new[index]:
                continue
            if runs and runs[-1][1] == index:
                runs[-1][1] = index + 1
            else:
                runs.append([index, index + 1])
    return [(a, b) for a, b in runs]


def group_runs(runs: list[tuple[int, int]], merge_distance: int) -> list[list[tuple[int, int]]]:
    """Group runs separated by at most ``merge_distance`` unchanged bytes."""
    groups: list[list[tuple[int, int]]] = []
    for run in runs:
        if groups and run[0] - groups[-1][-1][1] <= merge_distance:
            groups[-1].append(run)
        else:
            groups.append([run])
    return groups


def _string_bounds(rom: bytes, start: int, end: int) -> tuple[int, int] | None:
    """``[first, last_exclusive)`` of the terminated string holding ``[start, end)``, or ``None``."""
    first = start
    floor = max(0, start - MAX_STRING_LEN)
    while first > floor and rom[first - 1] != TERMINATOR:
        first -= 1
    if first > 0 and rom[first - 1] != TERMINATOR:
        return None
    stop = rom.find(bytes([TERMINATOR]), start, min(len(rom), start + MAX_STRING_LEN))
    if stop < 0 or stop < end - 1:
        return None
    return first, stop + 1


def _clean_text(raw: bytes) -> str | None:
    """Decoded text when ``raw`` (without terminator) is plausible PCS text, else ``None``."""
    text = decode(raw)
    if not any(ch.isalnum() for ch in text) or _UNKNOWN_BYTE.search(text):
        return None
    again, bad = encode(text)
    return text if not bad and again == raw else None


def _text_pair(old: bytes, new: bytes, start: int, end: int) -> tuple[int, int, str, str] | None:
    before = _string_bounds(old, start, end)
    after = _string_bounds(new, start, end)
    if before is None or before != after:
        return None
    first, stop = before
    old_text = _clean_text(old[first:stop - 1])
    new_text = _clean_text(new[first:stop - 1])
    if old_text is None or new_text is None:
        return None
    return first, stop, old_text, new_text


def _hex_preview(data: bytes) -> str:
    shown = data[:HEX_PREVIEW_BYTES].hex(" ").upper()
    return shown + (" ..." if len(data) > HEX_PREVIEW_BYTES else "")


def _coverage(runs: list[tuple[int, int]], ranges: list[tuple[int, int]]) -> str:
    covered = total = 0
    for start, end in runs:
        for index in range(start, end):
            total += 1
            if any(a <= index < b for a, b in ranges):
                covered += 1
    if total and covered == total:
        return "covered"
    return "partial" if covered else "uncovered"


def operation_ranges(spec: Mapping) -> list[tuple[int, int]]:
    """Half-open byte ranges written by an operations file (the ``rom.operations`` format)."""
    rows = spec.get("ops")
    if not isinstance(rows, list):
        raise ValueError("operations file must contain an ops list")
    ranges = []
    for row in rows:
        at = parse_offset(row["offset"])
        ranges.append((at, at + len(bytes.fromhex(row["replace_hex"]))))
    return sorted(ranges)


def _split_at_terminator(group: list[tuple[int, int]], rom: bytes) -> list[list[tuple[int, int]]]:
    """Split a group of changed runs wherever the unchanged gap between them holds a 0xFF terminator."""
    parts: list[list[tuple[int, int]]] = [[group[0]]]
    for run in group[1:]:
        gap_start = parts[-1][-1][1]
        if TERMINATOR in rom[gap_start:run[0]]:
            parts.append([run])
        else:
            parts[-1].append(run)
    return parts


def _append_text(regions: list[Region], text: tuple[int, int, str, str], group: list[tuple[int, int]]) -> None:
    first, stop, old_text, new_text = text
    if regions and regions[-1].kind == "TEXT" and regions[-1].offset == first:
        regions[-1].runs.extend(group)  # a second change inside the same string
        regions[-1].changed_bytes = sum(b - a for a, b in regions[-1].runs)
        return
    regions.append(Region(first, stop - first, "TEXT", sum(b - a for a, b in group),
                          old_text=old_text, new_text=new_text, runs=list(group)))


def _append_data(regions: list[Region], old: bytes, new: bytes, group: list[tuple[int, int]]) -> None:
    start, end = group[0][0], group[-1][1]
    regions.append(Region(start, end - start, "DATA", sum(b - a for a, b in group),
                          old_hex=_hex_preview(old[start:end]), new_hex=_hex_preview(new[start:end]),
                          runs=list(group)))


def diff_inventory(
    old: bytes,
    new: bytes,
    *,
    merge_distance: int = DEFAULT_MERGE_DISTANCE,
    operations: Mapping | None = None,
) -> dict:
    """List every changed region between ``old`` and ``new``.

    Changed bytes separated by at most ``merge_distance`` unchanged bytes form one region. When a merged
    region spans one or more ``0xFF`` terminators, it is split at those terminators before classifying so
    adjacent string changes stay individual TEXT regions. A region is TEXT when it lies inside one
    0xFF-terminated string that decodes cleanly with the PCS codec in both ROMs; otherwise it is DATA.
    Bytes past the end of the shorter ROM form one trailing DATA region."""
    if merge_distance < 0:
        raise ValueError("merge_distance must be >= 0")
    ranges = operation_ranges(operations) if operations is not None else None
    regions: list[Region] = []
    for group in group_runs(changed_runs(old, new), merge_distance):
        text = _text_pair(old, new, group[0][0], group[-1][1])
        if text is not None:
            _append_text(regions, text, group)
            continue
        parts = _split_at_terminator(group, old)
        if len(parts) == 1:
            _append_data(regions, old, new, group)
            continue
        pending_data: list[tuple[int, int]] = []
        for part in parts:
            part_text = _text_pair(old, new, part[0][0], part[-1][1])
            if part_text is not None:
                if pending_data:
                    _append_data(regions, old, new, pending_data)
                    pending_data = []
                _append_text(regions, part_text, part)
            else:
                pending_data.extend(part)
        if pending_data:
            _append_data(regions, old, new, pending_data)
    if len(old) != len(new):
        common = min(len(old), len(new))
        longer = old if len(old) > len(new) else new
        regions.append(Region(common, len(longer) - common, "DATA", len(longer) - common,
                              old_hex=_hex_preview(old[common:]), new_hex=_hex_preview(new[common:]),
                              tail="removed" if len(old) > len(new) else "added",
                              runs=[(common, len(longer))]))
    if ranges is not None:
        for region in regions:
            region.coverage = _coverage(region.runs, ranges)
    summary = {"regions": len(regions),
               "text": sum(r.kind == "TEXT" for r in regions),
               "data": sum(r.kind == "DATA" for r in regions),
               "changed_bytes": sum(r.changed_bytes for r in regions)}
    if ranges is not None:
        summary["uncovered"] = sum(r.coverage == "uncovered" for r in regions)
        summary["partial"] = sum(r.coverage == "partial" for r in regions)
        summary["operations_without_change"] = sum(
            not any(a < end and start < b for r in regions for a, b in r.runs) for start, end in ranges)
    return {"old_size": len(old), "new_size": len(new), "merge_distance": merge_distance,
            "summary": summary, "regions": [region.to_dict() for region in regions]}


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(inventory: dict) -> str:
    """The inventory as a Markdown report with one table row per region."""
    summary = inventory["summary"]
    with_ops = "coverage" in {key for row in inventory["regions"] for key in row}
    lines = ["# ROM diff inventory", "",
             f"- Old size: {inventory['old_size']} bytes, new size: {inventory['new_size']} bytes",
             f"- Merge distance: {inventory['merge_distance']}",
             f"- Regions: {summary['regions']} ({summary['text']} text, {summary['data']} data), "
             f"{summary['changed_bytes']} changed bytes"]
    if "uncovered" in summary:
        lines.append(f"- Not covered by operations: {summary['uncovered']}, partly covered: {summary['partial']}, "
                     f"operations without a change: {summary['operations_without_change']}")
    lines += ["", "| Offset | Length | Kind | Old | New |" + (" Operations |" if with_ops else ""),
              "|---|---|---|---|---|" + ("---|" if with_ops else "")]
    for row in inventory["regions"]:
        if row["kind"] == "TEXT":
            before, after = row["old_text"], row["new_text"]
        else:
            before, after = row["old_hex"], row["new_hex"]
        kind = row["kind"] + (f" (tail {row['tail']})" if row.get("tail") else "")
        cells = [row["offset"], row["length"], kind, f"`{_cell(before)}`", f"`{_cell(after)}`"]
        if with_ops:
            cells.append(row.get("coverage", ""))
        lines.append("| " + " | ".join(_cell(c) if i < 3 else str(c) for i, c in enumerate(cells)) + " |")
    return "\n".join(lines) + "\n"
