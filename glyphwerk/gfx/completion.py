"""Join the graphics audit reports into one verdict.

A "we are done" claim about a ROM's graphics is only worth something if it can
be recomputed. The evidence is spread over several reports, each produced by a
different pass: the LZ77 inventory, the coverage audit (which streams were OCR'd
and which still held a readable word), the uncompressed OBJ-frame screen, the
asset gate (base build against patched build) and a hand-maintained status
manifest for the text sheets.

This module joins them by key instead of by guesswork: same inputs, same
verdict. It copies counts, offsets and flags only - no ROM bytes, no decoded
pixels, no OCR text beyond the note a manifest already carries.

Every payload names the ROM it was measured on, so a report set that mixes two
builds is visible in ``sources`` rather than silently averaged. The asset gate
lets the coverage numbers carry over to the patched build: if no stream was
dropped or added, the audited set is the shipped set.

Usage (paths are explicit on purpose - a hard-coded file name turns a report
set into a coincidence)::

    glyphwerk gfx completion \
        --inventory reports/inventory.json --coverage reports/coverage.json \
        --objects reports/objframes.json --gate reports/assetdiff.json \
        --status reports/status.json \
        --out reports/completion.json --report reports/completion.md

Exit code is ``0`` and ``--strict`` makes an incomplete verdict exit ``1``, so a
release script can stop on it.
"""

from __future__ import annotations

import json
from pathlib import Path

#: Payloads are versioned; a report from another schema is not read as if the
#: keys still meant the same thing.
SCHEMA_VERSION = 1

#: The reports carry their own versioning. The status manifest is typed by hand
#: and went from 1 to 2 without changing the ``assets`` shape, so both are read;
#: every other payload is machine-written at version 1. A version outside these
#: sets is refused rather than guessed.
ACCEPTED_VERSIONS = {
    "inventory": (1,),
    "coverage": (1,),
    "objects": (1,),
    "gate": (1,),
    "status": (1, 2),
}

#: Keys every payload must carry, with the report that owns them. A missing key
#: is reported by name instead of showing up later as a zero.
#: The version is checked by :func:`_check`, not repeated here.
REQUIRED = {
    "inventory": (
        "referenced_lz77_assets",
        "pointer_sites",
        "compressed_bytes",
        "unpacked_bytes",
        "rom_sha256",
        "rom_size",
    ),
    "coverage": (
        "earlier_ocr_window",
        "covered_by_earlier_run",
        "outside_earlier_run",
        "outside_rendered_by_second_pass",
        "outside_with_word_sized_area",
        "outside_readable_as_words",
        "rom_sha256",
    ),
    "objects": ("tables", "frames", "bytes", "tiles_4bpp", "rom_sha256"),
    "gate": ("base", "other", "sites", "counts", "payload_changed_streams"),
    "status": ("assets",),
}

GATE_COUNTS = ("identical", "moved", "repainted", "rewritten", "dropped", "added")


def _check(name: str, payload: dict) -> None:
    """Refuse a report that is not this schema.

    A payload without a ``schema_version`` predates the field and is read as
    version 1, which is what it is; an explicit other version is refused,
    because its keys may no longer mean the same thing.
    """
    if not isinstance(payload, dict):
        raise ValueError(f"{name} report is not a JSON object")
    version = payload.get("schema_version", SCHEMA_VERSION)
    accepted = ACCEPTED_VERSIONS[name]
    if version not in accepted:
        expected = ", ".join(str(value) for value in accepted)
        raise ValueError(f"{name} report has schema_version {version!r}, expected {expected}")
    for key in REQUIRED[name]:
        if key not in payload:
            raise ValueError(f"{name} report has no {key!r}")
    if name == "gate":
        missing = [key for key in GATE_COUNTS if key not in payload["counts"]]
        if missing:
            raise ValueError(f"gate report counts have no {', '.join(missing)}")


def build(
    *,
    inventory: dict,
    coverage: dict,
    objects: dict,
    gate: dict,
    status: dict,
) -> dict:
    """Return the completion record for one report set.

    The five payloads are the parsed JSON reports; nothing is read from disk, so
    the same call works in a test and in the CLI.
    """
    _check("inventory", inventory)
    _check("coverage", coverage)
    _check("objects", objects)
    _check("gate", gate)
    _check("status", status)

    sheets = [
        {
            "offset": asset["offset"],
            "status": asset.get("status"),
            # A sheet counts as screen-checked only when the manifest says so
            # positively; a missing field is "no", never "probably".
            "verified_on_screen": asset.get("verified") is True,
            "note": str(asset.get("note", "")).split(" | ")[0],
        }
        for asset in status["assets"]
    ]
    text_sheets = [sheet for sheet in sheets if sheet["status"] == "done"]
    verified = [s["offset"] for s in text_sheets if s["verified_on_screen"]]
    offline = [s["offset"] for s in text_sheets if not s["verified_on_screen"]]

    readable_left = int(coverage["outside_readable_as_words"])
    # The readable-word count for OBJ frames lives in the coverage audit; the
    # frame screen report only knows "label-like" and "any text".
    obj_class = coverage.get("obj_frame_class", {})
    obj_readable = int(obj_class.get("frames_readable_as_words", 0))
    lz77 = {
        "referenced_assets": inventory["referenced_lz77_assets"],
        "pointer_sites": inventory["pointer_sites"],
        "compressed_bytes": inventory["compressed_bytes"],
        "unpacked_bytes": inventory["unpacked_bytes"],
        "ocr_window_bytes": [
            coverage["earlier_ocr_window"]["min_bytes"],
            coverage["earlier_ocr_window"]["max_bytes"],
        ],
        "covered_by_first_pass": coverage["covered_by_earlier_run"],
        "outside_first_pass": coverage["outside_earlier_run"],
        "outside_rendered_second_pass": coverage["outside_rendered_by_second_pass"],
        "outside_second_pass_left_over": coverage.get("second_pass_left_over", 0),
        "outside_word_sized_area": coverage["outside_with_word_sized_area"],
        "outside_readable_as_words": readable_left,
    }
    obj_frames = {
        "tables": obj_class.get("tables", objects["tables"]),
        "frames": objects["frames"],
        "bytes": objects["bytes"],
        "tiles_4bpp": objects["tiles_4bpp"],
        "species_frames_excluded": obj_class.get("skipped_species_frames", 0),
        "small_frames_screened": obj_class.get("screened_frames", 0),
        "label_like": obj_class.get("frames_label_like", 0),
        "readable_as_words": obj_readable,
    }
    gate_counts = {key: gate["counts"][key] for key in GATE_COUNTS}
    unexpected = list(gate.get("unexpected_changes") or [])
    gate_summary = {
        "sites": gate["sites"],
        **gate_counts,
        "payload_changed_streams": gate["payload_changed_streams"],
        "unexpected_changes": unexpected,
    }
    asset_set_carries_over = gate_counts["dropped"] == 0 and gate_counts["added"] == 0

    # Every count below is only evidence for the build it was measured on. The
    # gate names the digest of the pair it compared, so the expected chain can
    # be checked instead of assumed: the inventory and the frame screen see the
    # base build, the OCR audit may see either (it renders the shipped one). A
    # third digest is a report about a ROM nobody can name any more.
    gated = [digest for digest in (gate.get("base_sha256"), gate.get("other_sha256")) if digest]
    unproven = [
        {"report": name, "rom_sha256": digest}
        for name, digest in (
            ("inventory", inventory["rom_sha256"]),
            ("coverage", coverage["rom_sha256"]),
            ("objects", objects["rom_sha256"]),
        )
        if gated and digest not in gated
    ]
    provenance = {
        "gate_base_sha256": gate.get("base_sha256"),
        "gate_other_sha256": gate.get("other_sha256"),
        "gate_names_the_pair": bool(gated),
        "not_measured_on_the_gated_pair": unproven,
    }

    graphics_complete = (
        readable_left == 0
        and obj_readable == 0
        and gate_counts["dropped"] == 0
        and gate_counts["added"] == 0
        and not unexpected
        and not offline
        and not unproven
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "note": ("counts, offsets and flags from the audit reports; no ROM bytes, no decoded pixels"),
        "rom_sha256": inventory["rom_sha256"],
        "rom_size": inventory["rom_size"],
        "sources": {
            "inventory": inventory["rom_sha256"],
            "coverage": coverage["rom_sha256"],
            "objects": objects["rom_sha256"],
            "gate": {"base": gate["base"], "other": gate["other"]},
        },
        # Reports written before the field existed carry no version; they are
        # read as version 1 and named here, so a mixed set stays visible.
        "report_versions": {
            name: payload.get("schema_version", "unversioned (read as 1)")
            for name, payload in (
                ("inventory", inventory),
                ("coverage", coverage),
                ("objects", objects),
                ("gate", gate),
                ("status", status),
            )
        },
        # The coverage pass runs on the base asset set. If the gate proves the
        # patched build references exactly that set, the counts carry over.
        "asset_set_carries_over": asset_set_carries_over,
        "provenance": provenance,
        "lz77": lz77,
        "obj_frames": obj_frames,
        "text_sheets": {
            "candidates": len(sheets),
            "non_text_skipped": len(sheets) - len(text_sheets),
            "translated": len(text_sheets),
            "verified_on_screen": len(verified),
            "verified_offline_only": len(offline),
            "verified_on_screen_offsets": verified,
            "offline_only_offsets": offline,
            "sheets": sheets,
        },
        "asset_gate": gate_summary,
        "readable_text_open": readable_left + obj_readable,
        "all_sheets_live_verified": not offline,
        "graphics_complete": graphics_complete,
    }


def verdict(data: dict) -> list[str]:
    """Return the reasons the verdict is not "complete", longest cause first.

    An empty list means nothing readable is left and no sheet is unproven; the
    caller can print it as-is instead of repeating the checks by hand.
    """
    reasons: list[str] = []
    if data["readable_text_open"]:
        reasons.append(f"{data['readable_text_open']} readable word(s) left in unread streams")
    if data["text_sheets"]["verified_offline_only"]:
        reasons.append(
            f"{data['text_sheets']['verified_offline_only']} of "
            f"{data['text_sheets']['translated']} text sheets are only proven offline"
        )
    gate = data["asset_gate"]
    if gate["dropped"] or gate["added"]:
        reasons.append(f"asset gate: {gate['dropped']} site(s) dropped, {gate['added']} added")
    if gate["unexpected_changes"]:
        reasons.append(f"asset gate: {len(gate['unexpected_changes'])} unexpected change(s)")
    for item in data["provenance"]["not_measured_on_the_gated_pair"]:
        reasons.append(
            f"the {item['report']} report was measured on ROM {item['rom_sha256'][:12]}…,"
            " which the asset gate did not compare"
        )
    return reasons


def _coverage_basis(data: dict) -> str:
    """Say which build the OCR counts describe, in the terms the digests allow.

    Four cases, and the sentence must not blur them: the pass ran on the shipped
    build itself; it ran on the base build the gate compared; it ran on some other
    build; or the gate names no digests at all.
    """
    coverage, prov = data["sources"]["coverage"], data["provenance"]
    base, patched = prov["gate_base_sha256"], prov["gate_other_sha256"]
    carries = data["asset_set_carries_over"]
    if coverage and coverage == patched:
        return (
            f"The OCR pass ran on the shipped build (`{coverage[:16]}`), so these counts"
            " are measured on the binary the gate compares as patched."
        )
    if not (base or patched):
        if carries:
            return (
                f"The OCR pass ran on `{coverage[:16]}`, the build the inventory was read"
                " from; the gate names no digests, so the counts carry over only as far as"
                " \"no stream dropped or added\" carries them."
            )
        return (
            "**The gate reports a changed set**, so the OCR counts below describe a build"
            " that is not proven to be the shipped one."
        )
    if carries and coverage in (base, patched):
        return (
            f"The OCR pass ran on `{coverage[:16]}`, which the gate compares, and no stream"
            " was dropped or added, so the audited set is the shipped set."
        )
    return (
        "**The gate does not prove the audited set is the shipped set**, so the OCR"
        " counts below are not a statement about the patched build."
    )


def markdown(data: dict) -> str:
    """Render the record as a readable table set for a review page or a release note."""
    lz = data["lz77"]
    ob = data["obj_frames"]
    ts = data["text_sheets"]
    gt = data["asset_gate"]
    lines = [
        "# Graphic end state",
        "",
        f"Source ROM `{data['rom_sha256']}` ({data['rom_size']} bytes). Every number below is",
        "read from the audit reports, none is estimated.",
        "",
        "Measurement bases (each report names the ROM it was measured on):",
        "",
        f"- inventory: `{data['sources']['inventory'][:16]}`",
        f"- LZ77 OCR audit: `{data['sources']['coverage'][:16]}`",
        f"- OBJ frame screen: `{data['sources']['objects'][:16]}`",
        (
            f"- asset gate: base `{data['provenance']['gate_base_sha256'][:16]}` against patched"
            f" `{data['provenance']['gate_other_sha256'][:16]}`"
            if data["provenance"]["gate_base_sha256"] and data["provenance"]["gate_other_sha256"]
            else "- asset gate: base build against patched build (the report names no digests)"
        ),
        "",
        *(
            [
                "**Not every report was measured on the gated pair**: "
                + ", ".join(
                    f"{item['report']} on `{item['rom_sha256'][:16]}`"
                    for item in data["provenance"]["not_measured_on_the_gated_pair"]
                )
                + " - those counts describe a ROM the gate never compared.",
                "",
            ]
            if data["provenance"]["not_measured_on_the_gated_pair"]
            else []
        ),
        _coverage_basis(data),
        "",
        "## Readable text outside the translation",
        "",
        f"- referenced LZ77 streams: **{lz['referenced_assets']}** at **{lz['pointer_sites']}** pointer sites",
        f"  ({lz['compressed_bytes']} B compressed, {lz['unpacked_bytes']} B unpacked).",
        f"- first OCR window {lz['ocr_window_bytes'][0]}..{lz['ocr_window_bytes'][1]} B: {lz['covered_by_first_pass']} covered,",
        f"  {lz['outside_first_pass']} outside, of which {lz['outside_rendered_second_pass']} were rendered in the second pass.",
        f"- word-sized areas outside: {lz['outside_word_sized_area']}; **readable as a word: {lz['outside_readable_as_words']}**",
        f"  (left over after the second pass: {lz['outside_second_pass_left_over']}).",
        "",
        "## OBJ frames (uncompressed, invisible to the LZ77 search)",
        "",
        f"- {ob['frames']} frames in {ob['tables']} tables ({ob['bytes']} B, {ob['tiles_4bpp']} 4bpp tiles).",
        f"- {ob['species_frames_excluded']} 64x64 artwork frames with all 16 shades: no label palette,",
        "  excluded deterministically.",
        f"- {ob['small_frames_screened']} small frames rendered and OCR'd: {ob['label_like']} label-like",
        f"  (plates, corners, cursor), **readable as a word: {ob['readable_as_words']}**.",
        "",
        "## Text graphics",
        "",
        f"- candidates from the OCR pass: {ts['candidates']}, of which {ts['non_text_skipped']} skipped as layout-only.",
        f"- translated: {ts['translated']}.",
        f"- proven on a real screen: {ts['verified_on_screen']}"
        + (f" ({', '.join(ts['verified_on_screen_offsets'])})" if ts["verified_on_screen_offsets"] else "")
        + ".",
        f"- proven offline only: {ts['verified_offline_only']}"
        + (f" ({', '.join(ts['offline_only_offsets'])})" if ts["offline_only_offsets"] else "")
        + ".",
        "",
        "## Asset gate",
        "",
        f"- {gt['sites']} sites: {gt['identical']} identical, {gt['moved']} moved,",
        f"  {gt['repainted']} repainted, {gt['rewritten']} rewritten, {gt['dropped']} dropped,",
        f"  {gt['added']} added.",
        f"- payload changed: {gt['payload_changed_streams']}; unexpected changes: {gt['unexpected_changes']}.",
        "",
        "## Verdict",
        "",
    ]
    reasons = verdict(data)
    if not reasons:
        lines.append("**Complete: no readable graphic text left, every text sheet proven on screen.**")
    else:
        lines.append(f"**{len(reasons)} open point(s):**")
        lines.extend(f"- {reason}" for reason in reasons)
    lines += [
        "",
        "Limits of the method: a tileset read as a 16-tile grid does not read as text even",
        "when it holds letter tiles, and a stream with dithering or a dark palette can read",
        "as nothing. Both are documented as limits, not as a clearance.",
        "",
    ]
    offline_sheets = [s for s in ts["sheets"] if s["status"] == "done" and not s["verified_on_screen"]]
    if offline_sheets:
        lines.append("## Sheets proven offline only")
        lines.append("")
        for sheet in offline_sheets:
            lines.append(f"- `{sheet['offset']}`: {sheet['note'].replace('|', '/')}")
        lines.append("")
    return "\n".join(lines)


def _load(path: Path) -> dict:
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def main(args) -> int:
    """Read the five reports, write the record, and honour ``--strict``."""
    data = build(
        inventory=_load(args.inventory),
        coverage=_load(args.coverage),
        objects=_load(args.objects),
        gate=_load(args.gate),
        status=_load(args.status),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.report:
        report = Path(args.report)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown(data), encoding="utf-8")
    print(
        f"graphics_complete={data['graphics_complete']} "
        f"readable_text_open={data['readable_text_open']} "
        f"text_sheets={data['text_sheets']['translated']} "
        f"offline_only={data['text_sheets']['verified_offline_only']}"
    )
    if args.strict and not data["graphics_complete"]:
        for reason in verdict(data):
            print(f"open: {reason}")
        return 1
    return 0
