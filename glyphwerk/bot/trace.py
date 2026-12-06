"""Turn raw runtime text traces into catalog coverage evidence.

The bot harness records what the game actually put on screen. Two instrument
formats are understood:

``mgba_texttrace``  frame <tab> bank <tab> map <tab> x <tab> y <tab> HEX
``mgba_textscan``   frame <tab> address <tab> HEX

Both instruments write PCS (Gen-3) bytes, not decoded text, and deduplicate
repeated strings. ``parse_traces`` decodes them, and ``measure_coverage``
matches the visible strings against a localization catalog.

A catalog entry counts as *seen* when one of its pages (the text between
``\\p`` / ``\\l`` / ``\\n`` breaks) appears on screen. Placeholders such as
``[#FD01]`` (player name) are wildcards, because the runtime substitutes them
before drawing. This keeps the report honest: a page that was only partially
filled by a truncated buffer is not counted as covered.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk.codec.pcs import decode

PAGE_BREAKS = ("\\p", "\\l", "\\n")
CONTROL_TOKEN = re.compile(r"\[#[0-9A-Fa-f]{2,}\]")
PLACEHOLDER_TOKEN = re.compile(r"\[#(?:FD[0-9A-Fa-f]{2}|FC[0-9A-Fa-f]{2}(?:[0-9A-Fa-f]{2})?)\]")
ANY_BRACKET_MACRO = re.compile(r"\{(?:PLAYER|RIVAL|BUFFER[123])\}|\[(?:player|rival|buffer[123])\]")
SENTINEL = "\x00"
SEGMENT_SPLIT = re.compile(r"\\[pln]")


@dataclass(frozen=True)
class TraceString:
    """One decoded string that the runtime held in memory."""

    text: str
    frame: int | None = None
    address: int | None = None
    bank: int | None = None
    map_id: int | None = None
    x: int | None = None
    y: int | None = None
    hex_bytes: str = ""

    @property
    def location(self) -> str:
        if self.address is not None:
            return f"0x{self.address:08X}"
        if self.bank is not None and self.map_id is not None:
            return f"bank {self.bank} map {self.map_id} ({self.x},{self.y})"
        return "?"


@dataclass
class TraceFile:
    path: str
    format: str
    strings: list[TraceString] = field(default_factory=list)


@dataclass(frozen=True)
class UnmatchedString:
    text: str
    location: str


@dataclass
class EntryMatch:
    entry_id: str
    category: str
    needle: str
    traced: str
    location: str


@dataclass
class CoverageReport:
    traces: int
    strings_seen: int
    entries_total: int
    covered: list[EntryMatch]
    by_category: dict[str, dict[str, float | int]]
    missing_ids: list[str]
    unmatched: list[UnmatchedString]

    @property
    def percent(self) -> float:
        if not self.entries_total:
            return 0.0
        return 100.0 * len(self.covered) / self.entries_total

    def as_dict(self) -> dict:
        return {
            "schema_version": 1,
            "traces": self.traces,
            "strings_seen": self.strings_seen,
            "entries_total": self.entries_total,
            "entries_covered": len(self.covered),
            "percent": round(self.percent, 2),
            "by_category": self.by_category,
            "missing_ids": self.missing_ids,
            "covered": [
                {
                    "id": m.entry_id,
                    "category": m.category,
                    "needle": m.needle,
                    "traced": m.traced,
                    "location": m.location,
                }
                for m in self.covered
            ],
            "unmatched": [
                {"text": t.text, "location": t.location}
                for t in self.unmatched
            ],
        }


def _looks_like_text(value: str) -> bool:
    letters = sum(1 for ch in value if ch.isalpha())
    if letters < 3:
        return False
    if len(value) < 6:
        return False
    return letters * 2 >= len(value.replace(" ", ""))


def parse_trace(path: str | Path) -> TraceFile:
    """Parse one TSV trace and decode its PCS bytes."""
    path = Path(path)
    fmt = "unknown"
    strings: list[TraceString] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        if not raw_line or raw_line.startswith("#"):
            continue
        cols = raw_line.split("\t")
        if len(cols) == 6:
            fmt = "texttrace"
            frame_s, bank_s, map_s, x_s, y_s, hex_bytes = cols
            frame = int(frame_s)
            entry = TraceString(
                text="",
                frame=frame,
                bank=int(bank_s),
                map_id=int(map_s),
                x=int(x_s),
                y=int(y_s),
                hex_bytes=hex_bytes,
            )
        elif len(cols) == 3:
            fmt = "textscan"
            frame_s, addr_s, hex_bytes = cols
            entry = TraceString(
                text="",
                frame=int(frame_s),
                address=int(addr_s, 16),
                hex_bytes=hex_bytes,
            )
        else:
            raise ValueError(f"{path}: unsupported trace row: {raw_line!r}")
        text = decode(bytes.fromhex(entry.hex_bytes))
        strings.append(
            TraceString(
                text=text,
                frame=entry.frame,
                address=entry.address,
                bank=entry.bank,
                map_id=entry.map_id,
                x=entry.x,
                y=entry.y,
                hex_bytes=entry.hex_bytes,
            )
        )
    return TraceFile(path=str(path), format=fmt, strings=strings)


def parse_traces(paths: Iterable[str | Path]) -> list[TraceFile]:
    return [parse_trace(p) for p in paths]


def normalize(text: str) -> str:
    """Visible text with control codes reduced to wildcards / removed.

    Page breaks become ``\\n`` so callers can split pages first. Placeholders
    become ``SENTINEL``. Raw colour/font codes disappear.
    """
    text = PLACEHOLDER_TOKEN.sub(SENTINEL, text)
    text = ANY_BRACKET_MACRO.sub(SENTINEL, text)
    text = CONTROL_TOKEN.sub("", text)
    text = text.replace(SENTINEL, SENTINEL)
    text = re.sub(r"[ \t\u00a0]+", " ", text).strip()
    return text


def pages(text: str) -> list[str]:
    """Split a catalog string into the pages the game can display at once."""
    return [part for part in SEGMENT_SPLIT.split(text) if part.strip()]


def needs_wildcard(needle: str) -> bool:
    return SENTINEL in needle


def needle_regex(needle: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in needle.split(SENTINEL)]
    return re.compile(".+?".join(parts), re.IGNORECASE)


def build_needles(entries: Iterable[dict]) -> list[tuple[str, str, str]]:
    """Return ``(needle, entry_id, category)`` for every matchable page."""
    out: list[tuple[str, str, str]] = []
    for entry in entries:
        for source_key in ("target", "source"):
            value = entry.get(source_key)
            if not isinstance(value, str):
                continue
            for page in pages(value):
                needle = normalize(page)
                if not needle:
                    continue
                out.append((needle, str(entry.get("id", "")), str(entry.get("category", ""))))
    return out


def measure_coverage(
    traces: list[TraceFile],
    entries: list[dict],
    *,
    unmatched_limit: int = 200,
) -> CoverageReport:
    needles = build_needles(entries)
    entries_by_id = {str(e.get("id", "")): e for e in entries}
    categories = sorted({str(e.get("category", "")) for e in entries})

    # One haystack per visible line. A wildcard page is matched against a
    # whole line, never against the middle of a longer word: the runtime may
    # have substituted a player name, but it never merges two lines.
    haystacks: list[tuple[str, str, str]] = []
    seen_hay: set[str] = set()
    for trace in traces:
        for item in trace.strings:
            for page in pages(item.text):
                hay = normalize(page)
                if not hay or hay.lower() in seen_hay:
                    continue
                seen_hay.add(hay.lower())
                haystacks.append((hay, item.text, item.location))

    covered_ids: set[str] = set()
    matched_needle: dict[str, str] = {}
    used_traced: set[int] = set()

    by_length = sorted(range(len(needles)), key=lambda i: len(needles[i][0]), reverse=True)
    for idx in by_length:
        needle, entry_id, _category = needles[idx]
        if entry_id in covered_ids:
            continue
        if not needle:
            continue
        wildcard = needs_wildcard(needle)
        literal = needle.replace(SENTINEL, "")
        literal_letters = sum(1 for ch in literal if ch.isalpha())
        if wildcard:
            # A wildcard page such as "[#FD01]!" would otherwise match nearly
            # every buffer. Require enough literal context around the variable.
            if len(literal) < 10 or literal_letters < 4:
                continue
            pattern = needle_regex(needle)
            for pos, (hay, _raw, _loc) in enumerate(haystacks):
                if pattern.search(hay):
                    covered_ids.add(entry_id)
                    matched_needle[entry_id] = needle
                    used_traced.add(pos)
                    break
        elif len(literal) >= 8 and literal_letters >= 3:
            low = literal.lower()
            for pos, (hay, _raw, _loc) in enumerate(haystacks):
                start = hay.lower().find(low)
                while start >= 0:
                    end = start + len(low)
                    if (start == 0 or hay[start - 1].isspace()) and (
                        end == len(hay) or hay[end].isspace()
                    ):
                        covered_ids.add(entry_id)
                        matched_needle[entry_id] = needle
                        used_traced.add(pos)
                        break
                    start = hay.lower().find(low, start + 1)
                if entry_id in covered_ids:
                    break
        else:
            # Short labels ("Yes", "No", "PP") must be the whole visible line.
            for pos, (hay, _raw, _loc) in enumerate(haystacks):
                if hay.lower() == literal.lower():
                    covered_ids.add(entry_id)
                    matched_needle[entry_id] = needle
                    used_traced.add(pos)
                    break

    covered: list[EntryMatch] = []
    for entry_id in covered_ids:
        entry = entries_by_id[entry_id]
        needle = matched_needle[entry_id]
        literal = needle.replace(SENTINEL, "")
        found_text = ""
        found_loc = ""
        for hay, raw, loc in haystacks:
            if literal and literal.lower() in hay.lower():
                found_text, found_loc = raw, loc
                break
        covered.append(
            EntryMatch(
                entry_id=entry_id,
                category=str(entry.get("category", "")),
                needle=needle,
                traced=found_text,
                location=found_loc,
            )
        )
    covered.sort(key=lambda m: (m.category, m.entry_id))

    totals = {cat: 0 for cat in categories}
    seen = {cat: 0 for cat in categories}
    for entry in entries:
        cat = str(entry.get("category", ""))
        totals[cat] = totals.get(cat, 0) + 1
        if str(entry.get("id", "")) in covered_ids:
            seen[cat] = seen.get(cat, 0) + 1
    by_category: dict[str, dict[str, float | int]] = {}
    for cat in categories:
        total = totals.get(cat, 0)
        got = seen.get(cat, 0)
        by_category[cat] = {
            "total": total,
            "covered": got,
            "percent": round(100.0 * got / total, 2) if total else 0.0,
        }

    missing_ids = [
        str(e.get("id", ""))
        for e in entries
        if str(e.get("id", "")) not in covered_ids
    ]

    unmatched: list[UnmatchedString] = []
    seen_unmatched: set[str] = set()
    for pos, (hay, raw, loc) in enumerate(haystacks):
        if pos in used_traced or not _looks_like_text(hay):
            continue
        key = hay.lower()
        if key in seen_unmatched:
            continue
        seen_unmatched.add(key)
        unmatched.append(UnmatchedString(text=raw, location=loc))
        if len(unmatched) >= unmatched_limit:
            break

    return CoverageReport(
        traces=len(traces),
        strings_seen=sum(len(t.strings) for t in traces),
        entries_total=len(entries),
        covered=covered,
        by_category=by_category,
        missing_ids=missing_ids,
        unmatched=unmatched,
    )


def _load_catalog(path: str | Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "entries" in data:
        return list(data["entries"])
    if isinstance(data, list):
        return list(data)
    raise ValueError(f"{path}: catalog must be a JSON list or an object with 'entries'")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure bot text coverage against a catalog")
    parser.add_argument("--catalog", required=True, help="localization catalog JSON")
    parser.add_argument("--trace", action="append", required=True, help="TSV trace (repeatable)")
    parser.add_argument("--json", help="write the full report to this file")
    parser.add_argument("--show-missing", action="store_true", help="print missing entry ids")
    parser.add_argument("--show-unmatched", action="store_true", help="print unmatched strings")
    args = parser.parse_args(argv)

    report = measure_coverage(parse_traces(args.trace), _load_catalog(args.catalog))
    print(f"traces: {report.traces}  strings: {report.strings_seen}")
    print(
        f"covered: {len(report.covered)}/{report.entries_total} "
        f"({report.percent:.2f} %)"
    )
    for cat, stats in sorted(report.by_category.items()):
        print(f"  {cat:24s} {stats['covered']:5d}/{stats['total']:5d}  {stats['percent']:6.2f} %")
    if args.show_missing:
        for entry_id in report.missing_ids:
            print(f"missing\t{entry_id}")
    if args.show_unmatched:
        for item in report.unmatched:
            print(f"unmatched\t{item.location}\t{item.text}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(report.as_dict(), ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        print(f"report: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
