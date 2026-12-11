"""Diff two ROM builds by the graphics their pointer sites resolve to.

A translated build is allowed to move and repaint graphics, but not to lose
them. This module answers that question without keeping any game content: it
records, per 4-byte pointer site, which LZ77 stream the site resolves to and
the SHA-256 of the decoded bytes. Nothing but offsets, sizes and hashes is
written to the report.

Classification per site (the site byte position never changes in a text build):

* ``identical`` -- same stream, same decoded bytes,
* ``moved`` -- the site points to a different offset, decoded bytes equal,
* ``repainted`` -- the site points to a different offset, decoded bytes differ,
* ``rewritten`` -- same offset, decoded bytes differ,
* ``dropped`` / ``added`` -- the site exists in only one of the two builds.

A changed payload cannot be told apart from corruption by itself, and an
in-place repaint keeps its offset. Two gates cover that:

* losing a pointer (``dropped``) always fails,
* ``--strict`` additionally fails on every stream whose payload changed and
  whose base-ROM offset is not named with ``--expect-change``. Listing the
  sheets a job file owns turns "nothing else was touched" into a checked claim.

Usage::

    python -m glyphwerk.gfx.assetdiff --base EN.gba --other DE.gba \
        --strict --expect-change 0xE991F8 --out diff.json
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.gfx.lz77 import decompress_lz77
from glyphwerk.rom.relocate import ROM_BASE, graphic_lock_ranges, lz77_stream_length

KINDS = ("identical", "moved", "repainted", "rewritten", "dropped", "added")


@dataclass(frozen=True)
class Asset:
    """One referenced LZ77 stream, identified by what it decodes to."""

    offset: int
    unpacked_bytes: int
    sha256: str


def _inside(position: int, starts: list[int], ranges: list[tuple[int, int]]) -> bool:
    index = bisect.bisect_right(starts, position) - 1
    return index >= 0 and position < ranges[index][1]


def asset_map(rom: bytes | bytearray, *, rom_base: int = ROM_BASE) -> dict[int, Asset]:
    """Map every 4-byte aligned pointer site to the LZ77 stream it references.

    A site inside another compressed stream is skipped: those bytes are tile
    payload, not a pointer table, even when a word happens to look like one.
    """
    locks = graphic_lock_ranges(rom, rom_base=rom_base)
    starts = [start for start, _end in locks]
    limit = rom_base + len(rom)
    decoded: dict[int, Asset] = {}
    sites: dict[int, Asset] = {}

    for position in range(0, len(rom) - 3, 4):
        (value,) = struct.unpack_from("<I", rom, position)
        if not rom_base <= value < limit:
            continue
        if _inside(position, starts, locks):
            continue
        target = value - rom_base
        if target not in decoded:
            length = lz77_stream_length(rom, target)
            if length is None:
                continue
            raw, _consumed = decompress_lz77(rom, target)
            decoded[target] = Asset(
                offset=target,
                unpacked_bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        sites[position] = decoded[target]
    return sites


def _classify(before: Asset | None, after: Asset | None) -> str:
    if before is None:
        return "added"
    if after is None:
        return "dropped"
    same_payload = before.sha256 == after.sha256
    if before.offset == after.offset:
        return "identical" if same_payload else "rewritten"
    return "moved" if same_payload else "repainted"


def compare(base: bytes | bytearray, other: bytes | bytearray, *,
            rom_base: int = ROM_BASE, limit: int = 25,
            expect: Iterable[int] = (), strict: bool = False) -> dict:
    """Return per-kind counts plus the sites of every failing class.

    ``expect`` lists base-ROM offsets whose payload a job file may change, no
    matter whether the stream stays in place or moves; ``strict`` makes any
    other payload change fail.
    """
    allowed = {int(offset) for offset in expect}
    before = asset_map(base, rom_base=rom_base)
    after = asset_map(other, rom_base=rom_base)
    counts = dict.fromkeys(KINDS, 0)
    sites: dict[str, list[dict]] = {kind: [] for kind in KINDS}
    unexpected: list[int] = []

    for position in sorted(set(before) | set(after)):
        old, new = before.get(position), after.get(position)
        kind = _classify(old, new)
        counts[kind] += 1
        if old is not None and new is not None and old.sha256 != new.sha256 \
                and old.offset not in allowed:
            unexpected.append(old.offset)
        if len(sites[kind]) < limit:
            row = {
                "site": hex(position),
                "from": hex(old.offset) if old else None,
                "to": hex(new.offset) if new else None,
                "unpacked_bytes": (new or old).unpacked_bytes,
            }
            if old is not None and new is not None and old.sha256 != new.sha256:
                row["declared"] = old.offset in allowed
            sites[kind].append(row)

    repainted = {
        after[position].offset
        for position in after
        if position in before and before[position].sha256 != after[position].sha256
    }
    return {
        "ok": counts["dropped"] == 0 and not (strict and unexpected),
        "strict": strict,
        "sites": sum(counts.values()),
        "streams": {"base": len({a.offset for a in before.values()}),
                    "other": len({a.offset for a in after.values()})},
        "counts": counts,
        "payload_changed_streams": len(repainted),
        "unexpected_changes": [hex(offset) for offset in sorted(set(unexpected))],
        "samples": sites,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, required=True, help="untranslated ROM")
    parser.add_argument("--other", type=Path, required=True, help="patched ROM")
    parser.add_argument("--out", type=Path, help="write the full report as JSON")
    parser.add_argument("--limit", type=int, default=25, help="samples kept per kind")
    parser.add_argument("--expect-change", action="append", default=[], type=lambda v: int(v, 0),
                        metavar="OFFSET", help="base-ROM stream offset a job may repaint")
    parser.add_argument("--strict", action="store_true",
                        help="fail on payload changes that were not declared")
    parser.add_argument("--quiet", action="store_true", help="print nothing, only set the exit code")
    args = parser.parse_args(argv)

    base_bytes = args.base.read_bytes()
    other_bytes = args.other.read_bytes()
    report = compare(base_bytes, other_bytes, limit=args.limit,
                     expect=args.expect_change, strict=args.strict)
    # The file names move, the bytes do not: a later pass that joins this report
    # with others can only check that they all describe the same pair when the
    # digests are in the record.
    report = {
        "base": args.base.name,
        "other": args.other.name,
        "base_sha256": hashlib.sha256(base_bytes).hexdigest(),
        "other_sha256": hashlib.sha256(other_bytes).hexdigest(),
        **report,
    }
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    if not args.quiet:
        print(json.dumps({key: report[key] for key in
                          ("ok", "strict", "sites", "streams", "counts",
                           "payload_changed_streams", "unexpected_changes")},
                         indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
